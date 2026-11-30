"""Persist release progress and reconcile Git and file operations after interruption."""

import base64
import fcntl
import json
import os
import stat
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from urllib.parse import urlsplit
from uuid import uuid4

import questionary

from .utils import SkipSignal


def git(*args, cwd=None, text=True, check=True, env=None):
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=text, check=check, env=env
    )


def _output(*args, **kwargs):
    return git(*args, **kwargs).stdout.rstrip("\n")


def _replace_file(path, content, mode):
    # Readers see either the old file or the complete replacement after a crash.
    with NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            os.fchmod(file.fileno(), mode)
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    _sync_directory(path.parent)


def _sync_directory(path):
    directory = os.open(path, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def _make_state_directory(path):
    missing = []
    current = path
    while not current.exists():
        missing.append(current)
        current = current.parent
    for directory in reversed(missing):
        directory.mkdir(mode=0o700, exist_ok=True)
        _sync_directory(directory.parent)


@contextmanager
def _in_directory(path):
    previous = Path.cwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(previous)


@contextmanager
def _scratch_git_environment():
    # Git location overrides would redirect scratch operations into the caller's
    # checkout, including subprocesses launched by the edit generator.
    names = (
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_COMMON_DIR",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    )
    saved = {name: os.environ.pop(name) for name in names if name in os.environ}
    try:
        yield
    finally:
        os.environ.update(saved)


def _origin():
    # Compare destinations without storing credentials or even the raw URLs.
    destinations = []
    for remote in (_output("remote", "get-url", "origin"), _push_url()):
        if "://" in remote:
            url = urlsplit(remote)
            remote = (url.scheme, url.hostname, url.port, url.path)
        elif "@" in remote and ":" in remote:
            remote = remote.split("@", 1)[1]
        destinations.append(remote)
    return sha256(json.dumps(destinations).encode()).hexdigest()


def _push_url():
    urls = _output("remote", "get-url", "--push", "--all", "origin").splitlines()
    if len(urls) != 1:
        raise RuntimeError(
            "Release recovery requires exactly one push URL for 'origin'."
        )
    return urls[0]


def _read_push_destination(command, *options, ref):
    # Git reads from the fetch URL when given a remote name. Use a temporary
    # alias to read the push URL without exposing credentials in arguments.
    remote = f"openwisp-releaser-{uuid4().hex}"
    variable = "OPENWISP_RELEASER_PUSH_URL"
    resolved = _push_url()
    raw = git("config", "--get", "remote.origin.pushurl", check=False)
    if raw.returncode not in (0, 1):
        raw.check_returncode()
    # An explicit push URL must be rewritten only once, when Git uses the alias.
    destination = raw.stdout.rstrip("\n") if raw.returncode == 0 else resolved
    return _output(
        f"--config-env=remote.{remote}.url={variable}",
        command,
        *options,
        remote,
        ref,
        env={**os.environ, variable: destination},
    )


@dataclass(frozen=True)
class ReleaseDetails:
    base: str
    version: str
    config: dict
    approved_block: str
    date: str
    tag_date: str


class Recovery:
    """Own one release's state; save each result before the next step runs."""

    def __init__(self, path=None, data=None):
        self.path = path
        self.data = data or {"steps": {}, "pending": None}
        self.confirm_resume = bool(data)

    @property
    def release(self):
        if self.path is None:
            return None
        return ReleaseDetails(
            base=self.data["base"],
            version=self.data["version"],
            config=self.data["config"],
            approved_block=self.data["approved_block"],
            date=self.data["date"],
            tag_date=self.data["tag_date"],
        )

    @classmethod
    def find(cls, directory, repo, branch):
        matches = []
        for path in directory.glob("*/state.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("recovery state must be an object")
                if data["schema"] != 1:
                    raise ValueError("unsupported recovery state format")
                for key in ("complete", "checkout", "repo", "base", "origin"):
                    if key not in data:
                        raise ValueError(f"missing {key}")
                if not data["complete"] and (
                    data["checkout"] == str(Path.cwd())
                    or (data["repo"], data["base"]) == (repo, branch)
                ):
                    matches.append(cls(path, data))
            except (ValueError, KeyError) as error:
                raise RuntimeError(
                    f"Cannot read recovery state at {path}: {error}"
                ) from error
        if len(matches) > 1:
            raise RuntimeError("Multiple unfinished releases match this checkout.")
        if matches:
            state = matches[0]
            for key in (
                "version",
                "config",
                "approved_block",
                "date",
                "tag_date",
                "steps",
                "pending",
            ):
                if key not in state.data:
                    raise RuntimeError(
                        f"Cannot read recovery state at {state.path}: missing {key}"
                    )
            if (
                state.data["repo"] != repo
                or state.data["checkout"] != str(Path.cwd())
                or state.data["origin"] != _origin()
            ):
                raise RuntimeError(
                    f"Recovery requires checkout '{state.data['checkout']}' "
                    f"with the original remote for '{state.data['repo']}'."
                )
            return state
        return cls()

    def start(self, directory, repo, base, version, **details):
        key = sha256(json.dumps([repo, base, version]).encode()).hexdigest()
        path = directory / key / "state.json"
        if path.exists():
            raise RuntimeError(
                f"Recovery state already exists for {repo} {base} {version}: {path}"
            )
        _make_state_directory(path.parent)
        self.path = path
        self.data.update(
            schema=1,
            checkout=str(Path.cwd()),
            repo=repo,
            origin=_origin(),
            base=base,
            version=version,
            complete=False,
            **details,
        )
        self._save()

    def _save(self):
        if self.path is not None:
            content = json.dumps(self.data, ensure_ascii=True, indent=2) + "\n"
            _replace_file(self.path, content.encode(), 0o600)

    def offer_resume(self, next_step):
        if self.confirm_resume:
            print(
                f"Unfinished release {self.data['version']} on '{self.data['base']}'."
            )
            print(f"Next step: {next_step}.")
            print(
                "If a pull request is already open, continuing is recommended. "
                "Before starting from scratch, review any existing branches, "
                "pull requests, and tags and remove them if needed."
            )
            answer = questionary.confirm(
                "Resume this release? Select no to start from scratch.",
                default=True,
            ).ask()
            if answer is None:
                raise KeyboardInterrupt
            if not answer:
                return False
            self.confirm_resume = False
        return True

    def restart(self):
        # Keep the old journal for reference without finding it as an active release.
        archived = self.path.with_name(f"state.{uuid4().hex}.json")
        os.replace(self.path, archived)
        _sync_directory(archived.parent)
        print(f"Previous recovery record saved at {archived}.")

    def discarded_before_review(self, checkout):
        pending = self.data["pending"]
        branch = self.data["steps"].get("Create the release branch")
        if (
            not pending
            or pending["step"] != "Review and save the release notes"
            or not branch
            or "Push the release branch" in self.data["steps"]
            or "Open the release pull request" in self.data["steps"]
            or checkout.position()[0] != self.data["base"]
        ):
            return False
        ref = f"refs/heads/{branch[0]}"
        if checkout.local_ref(ref) or checkout.remote_ref(ref):
            return False
        checkout.require_clean()
        return True

    def offer_pending_step(self):
        pending = self.data["pending"]
        if pending:
            self.offer_resume(pending["step"])

    def run(self, step, action):
        # Step names also identify saved checkpoints in schema version 1.
        if step in self.data["steps"]:
            return self.data["steps"][step]
        pending = self.data["pending"]
        if pending and pending["step"] != step:
            raise RuntimeError(f"Cannot resume recorded step: {pending['step']}.")
        self.offer_resume(step)
        if not pending:
            self.data["pending"] = {"step": step}
            self._save()
        result = action()
        self.data["steps"][step] = result
        self.data["pending"] = None
        self._save()
        return result

    def has_intent(self):
        return "intent" in self.data["pending"]

    def plan(self, build):
        pending = self.data["pending"]
        if not self.has_intent():
            pending["intent"] = build()
            self._save()
        return pending["intent"]

    def finish(self):
        self.offer_resume("Mark the release complete")
        self.data["complete"] = True
        self._save()

    def skip_optional(self, checkout, *, resumed=False):
        pending = self.data["pending"]
        steps = {
            "Apply alpha bump edits": ("Create the alpha bump branch", "alpha"),
            "Apply changelog port edits": ("Create the changelog port branch", "port"),
            "Create the alpha bump branch": (None, "alpha"),
            "Create the changelog port branch": (None, "port"),
            "Update the alpha bump base": (None, "alpha"),
            "Choose the changelog port destination": (None, "port"),
            "Check out the changelog port destination": (None, "port"),
            "Update the changelog port destination": (None, "port"),
        }
        if (
            not (self.confirm_resume or resumed)
            or not pending
            or pending["step"] not in steps
        ):
            return
        branch_step, label = steps[pending["step"]]
        moves = {
            "Update the alpha bump base",
            "Check out the changelog port destination",
            "Update the changelog port destination",
        }
        # Only abandon a planned move if the checkout is still at its old position.
        if ("intent" in pending and pending["step"] not in moves) or (
            branch_step is not None and branch_step not in self.data["steps"]
        ):
            return
        self.offer_resume(pending["step"])
        choice = questionary.select(
            f"The optional {label} step was interrupted. What would you like to do?",
            choices=["Resume the optional step", "Skip the optional step"],
        ).ask()
        if choice is None:
            raise KeyboardInterrupt
        if choice != "Skip the optional step":
            return
        checkout.require_position()
        if branch_step is not None:
            branch, tip = self.data["steps"][branch_step]
            if checkout.position() != [branch, tip]:
                raise RuntimeError(f"Expected optional branch '{branch}' at {tip}.")
        if checkout.local_ref(f"refs/heads/{self.data['base']}") is None:
            raise RuntimeError(f"Release base '{self.data['base']}' is missing.")
        self.data["pending"] = {"step": "Return to the release base after skipping"}
        self.data["skipped_optional"] = label
        self._save()

    def finish_skipped_optional(self, checkout):
        if not self.data.get("skipped_optional"):
            return False
        checkout.checkout(
            "Return to the release base after skipping", self.data["base"]
        )
        print(
            f"Skipped the optional {self.data['skipped_optional']} step. "
            "Complete it manually if needed."
        )
        return True

    @staticmethod
    @contextmanager
    def lock(directory, repo):
        # A process lock is released even if the releaser is killed. Hold it
        # across discovery, without blocking releases in other repositories.
        _make_state_directory(directory)
        # The releaser assumes a trusted maintainer workstation, not a hostile
        # shared host, but rejects a state directory other users can write.
        info = directory.stat()
        if info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise RuntimeError(
                f"Recovery directory must be owned by the current user and "
                f"not writable by others: {directory}"
            )
        key = sha256(repo.encode()).hexdigest()
        with open(directory / f"{key}.lock", "a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise RuntimeError(
                    f"Another releaser process is running for '{repo}'."
                ) from error
            yield


def state_directory():
    root = Path(os.environ.get("XDG_STATE_HOME") or "~/.local/state").expanduser()
    if not root.is_absolute():
        root = Path.home() / ".local/state"
    directory = (root / "openwisp-releaser").resolve()
    if directory.is_relative_to(Path.cwd()):
        raise RuntimeError("The release state directory must be outside the checkout.")
    return directory


def _file(path):
    if path.resolve() != path or not path.is_file():
        raise RuntimeError(f"{path.name} must be a regular file inside the checkout.")
    return path.read_bytes(), stat.S_IMODE(path.stat().st_mode)


def _signature(content, mode):
    return [sha256(content).hexdigest(), mode]


def _edit(before, after):
    return {
        "before": _signature(*before),
        "after": base64.b64encode(after[0]).decode("ascii"),
        "mode": (before[1] & ~0o111) | (after[1] & 0o111),
    }


class ReleaseCheckout:
    """Check Git preconditions and record results with the expected checkout position."""

    def __init__(self, recovery):
        self.recovery = recovery
        if "position" not in recovery.data:
            recovery.data["position"] = self.position()

    @property
    def expected(self):
        return self.recovery.data["position"]

    @staticmethod
    def position():
        operations = (
            "MERGE_HEAD",
            "CHERRY_PICK_HEAD",
            "REVERT_HEAD",
            "rebase-merge",
            "rebase-apply",
        )
        paths = _output(
            "rev-parse", *(arg for name in operations for arg in ("--git-path", name))
        )
        if any(Path(path).exists() for path in paths.splitlines()):
            raise RuntimeError(
                "Finish the in-progress Git operation before resuming the release."
            )
        return [_output("branch", "--show-current"), _output("rev-parse", "HEAD")]

    @staticmethod
    def root():
        return Path(_output("rev-parse", "--show-toplevel")).resolve()

    @staticmethod
    def require_clean():
        if _output("status", "--porcelain", "--untracked-files=no"):
            raise RuntimeError("Unexpected tracked changes in the release checkout.")

    def require_position(self, *, clean=True):
        if self.position() != self.expected:
            branch, commit = self.expected
            raise RuntimeError(f"Expected checkout of '{branch}' at {commit}.")
        if clean:
            self.require_clean()

    @staticmethod
    def tracked_file(name, *args, **kwargs):
        path = Path.cwd() / name
        if (
            not path.is_relative_to(Path.cwd())
            or path.resolve() != path
            or not path.is_file()
        ):
            raise RuntimeError(f"{name} must be a regular file inside the checkout.")
        if git(
            "--literal-pathspecs",
            "ls-files",
            "--error-unmatch",
            "--",
            name,
            check=False,
        ).returncode:
            raise RuntimeError(f"{name} must be tracked by Git.")
        if args or kwargs:
            return open(path, *args, **kwargs)
        return path

    def _move(self, step, destination, move):
        def perform():
            # Before recording intent, a matching ref may belong to a different
            # operation. Afterward, Git may already have finished the move.
            def prepare():
                self.require_position()
                return destination()

            target = self.recovery.plan(prepare)
            if self.position() != target:
                self.require_position()
                move(*target)
            if self.position() != target:
                raise RuntimeError(f"Git did not reach '{target[0]}' at {target[1]}.")
            self.require_clean()
            self.recovery.data["position"] = target
            return target

        return self.recovery.run(step, perform)

    @staticmethod
    def local_ref(ref):
        result = git("rev-parse", "--verify", "--quiet", ref, check=False)
        if result.returncode == 1:
            return None
        result.check_returncode()
        return result.stdout.strip()

    @staticmethod
    def remote_ref(ref):
        output = _read_push_destination("ls-remote", "--refs", ref=ref)
        for line in output.splitlines():
            object_id, name = line.split("\t", 1)
            if name == ref:
                return object_id
        return None

    def create_branch(self, step, branch):
        def destination():
            if self.local_ref(f"refs/heads/{branch}") or self.remote_ref(
                f"refs/heads/{branch}"
            ):
                raise RuntimeError(f"Release branch '{branch}' already exists.")
            return [branch, self.expected[1]]

        def move(name, commit):
            tip = self.local_ref(f"refs/heads/{name}")
            if tip == commit:
                git("checkout", name)
            elif tip is None:
                git("checkout", "-b", name, commit)
            else:
                raise RuntimeError(
                    f"Release branch '{name}' does not point to {commit}."
                )

        return self._move(step, destination, move)

    def checkout(self, step, branch, commit=None):
        def destination():
            tip = self.local_ref(f"refs/heads/{branch}")
            if not tip or (commit and tip != commit):
                raise RuntimeError(f"Local branch '{branch}' has moved or is missing.")
            return [branch, tip]

        def move(name, tip):
            if self.local_ref(f"refs/heads/{name}") != tip:
                raise RuntimeError(f"Local branch '{name}' no longer points to {tip}.")
            git("checkout", name)

        return self._move(step, destination, move)

    @staticmethod
    def fetch_branch(branch, *, from_push_destination=False, tags=False):
        ref = f"refs/heads/{branch}"
        temporary_ref = f"refs/openwisp-releaser/{uuid4().hex}"
        refspec = f"{ref}:{temporary_ref}"
        option = "--tags" if tags else "--no-tags"
        # Other fetches may replace FETCH_HEAD before this process reads it.
        try:
            if from_push_destination:
                _read_push_destination("fetch", option, ref=refspec)
            else:
                git("fetch", option, "origin", refspec)
            return _output("rev-parse", temporary_ref)
        finally:
            git("update-ref", "-d", temporary_ref)

    @staticmethod
    def is_ancestor(commit, tip):
        result = git("merge-base", "--is-ancestor", commit, tip, check=False)
        if result.returncode == 1:
            return False
        result.check_returncode()
        return True

    def sync_branch(self, step, branch, *, contains=None, target=None, tags=False):
        def destination():
            tip = target or self.fetch_branch(branch, tags=tags)
            if self.expected[0] != branch or not self.is_ancestor(
                self.expected[1], tip
            ):
                raise RuntimeError(f"Local '{branch}' cannot fast-forward to {tip}.")
            if contains and not self.is_ancestor(contains, tip):
                raise RuntimeError(
                    f"Origin '{branch}' does not contain the merged release {contains}."
                )
            return [branch, tip]

        return self._move(
            step, destination, lambda _, tip: git("merge", "--ff-only", tip)
        )[1]

    @staticmethod
    def fingerprint(*paths):
        diff = git(
            "diff",
            "--binary",
            "--no-ext-diff",
            "--no-textconv",
            "--ignore-submodules=none",
            "--no-renames",
            "HEAD",
            "--",
            *paths,
            text=False,
        ).stdout
        return sha256(diff).hexdigest()

    def require_unstaged(self):
        if git("diff", "--cached", "--quiet", check=False).returncode:
            raise RuntimeError("Unexpected staged changes in the release checkout.")

    def _plan_edits(self, edit_files, correction=None):
        self.require_position(clean=correction is None)
        self.require_unstaged()
        if correction is not None:
            changes = set(
                filter(
                    None,
                    _output("diff", "--name-only", "-z", "--no-renames", "HEAD").split(
                        "\0"
                    ),
                )
            )
            if changes - correction:
                raise RuntimeError(
                    "Unexpected tracked changes in the release checkout."
                )
            original = {name: _file(self.tracked_file(name)) for name in changes}
        # Run existing generators (including Docker's Make target) in a
        # disposable checkout. A failed generator cannot leave real edits.
        root = Path.cwd()
        with TemporaryDirectory(prefix="openwisp-release-") as scratch:
            scratch = Path(scratch).resolve()
            with _scratch_git_environment():
                git("clone", "--quiet", "--shared", "--no-checkout", str(root), scratch)
                # Planning must not run hooks or monitors disabled in the real checkout.
                git("config", "core.hooksPath", "/dev/null", cwd=scratch)
                git("config", "core.fsmonitor", "false", cwd=scratch)
                # Conditional includes may apply to the original checkout only.
                filters = git(
                    "config",
                    "--null",
                    "--get-regexp",
                    r"^filter\.",
                    check=False,
                )
                if filters.returncode not in (0, 1):
                    filters.check_returncode()
                for entry in filter(None, filters.stdout.split("\0")):
                    key, separator, value = entry.partition("\n")
                    if not separator:
                        value = "true"
                    git("config", "--add", key, value, cwd=scratch)
                attributes_file = git(
                    "config", "--path", "--get", "core.attributesFile", check=False
                )
                if attributes_file.returncode not in (0, 1):
                    attributes_file.check_returncode()
                if attributes_file.returncode == 0:
                    path = Path(attributes_file.stdout.rstrip("\n")).resolve()
                    git("config", "core.attributesFile", str(path), cwd=scratch)
                # Clone omits repository-local attributes, which take priority
                # over tracked attributes when selecting content filters.
                attributes = Path(_output("rev-parse", "--git-path", "info/attributes"))
                if attributes.is_file():
                    (scratch / ".git/info/attributes").write_bytes(
                        attributes.read_bytes()
                    )
                git("checkout", "--detach", self.expected[1], cwd=scratch)
                with _in_directory(scratch):
                    if correction is not None:
                        for name, content in original.items():
                            _replace_file(Path.cwd() / name, *content)
                    result = edit_files()
                    names = _output(
                        "diff", "--name-only", "--no-renames", "-z", "HEAD"
                    ).split("\0")
            self.require_position(clean=correction is None)
            edits = {}
            for name in filter(None, names):
                flags = _output("ls-files", "-v", "--", name)
                if flags and (flags[0].islower() or flags[0] == "S"):
                    raise RuntimeError(
                        f"{name} has assume-unchanged or skip-worktree set; "
                        "clear the flag before resuming."
                    )
                before = _file(root / name)
                committed = _output("rev-parse", f"HEAD:{name}")
                # Git applies clean filters and line-ending conversion before
                # comparing a worktree file with the committed blob.
                actual = _output("hash-object", f"--path={name}", "--", name)
                if (
                    name not in (original if correction is not None else ())
                    and actual != committed
                ):
                    raise RuntimeError(
                        f"{name} changed before release edits were planned."
                    )
                if (
                    correction is not None
                    and name in original
                    and before != original[name]
                ):
                    raise RuntimeError(f"{name} changed while planning release edits.")
                edits[name] = _edit(before, _file(scratch / name))
            return [edits, result]

    def _apply(self, edits):
        pending = []
        for name, edit in edits.items():
            path = self.tracked_file(name)
            current = _signature(*_file(path))
            after = base64.b64decode(edit["after"])
            if current == _signature(after, edit["mode"]):
                continue
            if current != edit["before"]:
                raise RuntimeError(f"{name} conflicts with the recorded release edits.")
            pending.append((path, after, edit["mode"]))
        # Concurrent edits after validation may be overwritten; preventing that
        # rare case would complicate the release workflow.
        for path, content, mode in pending:
            _replace_file(path, content, mode)

    def edit(self, step, edit_files, *, correction=None):
        def perform():
            self.require_position(clean=False)
            edits, result = self.recovery.plan(
                lambda: self._plan_edits(edit_files, correction=correction)
            )
            changes = set(
                filter(
                    None,
                    _output("diff", "--name-only", "-z", "--no-renames", "HEAD").split(
                        "\0"
                    ),
                )
            )
            self.require_unstaged()
            if changes - edits.keys():
                raise RuntimeError(
                    "Unexpected tracked changes in the release checkout."
                )
            self._apply(edits)
            return [result, self.fingerprint()]

        return self.recovery.run(step, perform)

    def review(self, step, changelog, review_files, format_changelog, read_notes):
        def perform():
            self.require_position(clean=False)
            other_paths = (f":(exclude,literal){changelog}",)

            def prepare():
                review_files()
                path = self.tracked_file(changelog)
                before = _file(path)
                formatted = format_changelog(changelog)
                after = (formatted.encode(), before[1]) if formatted else before
                return [_edit(before, after), self.fingerprint(*other_paths)]

            edit, other_changes = self.recovery.plan(prepare)
            self.require_unstaged()
            if self.fingerprint(*other_paths) != other_changes:
                raise RuntimeError("Files changed after release review.")
            self._apply({changelog: edit})
            try:
                return [read_notes(), self.fingerprint()]
            except RuntimeError:
                # Allow the maintainer to fix a reviewed heading and try again.
                self.recovery.data["pending"].pop("intent")
                self.recovery._save()
                raise

        return self.recovery.run(step, perform)

    def commit(self, step, title, fingerprint):
        def perform():
            branch, parent = self.expected

            def prepare():
                self.require_position(clean=False)
                self.require_unstaged()
                if self.fingerprint() != fingerprint:
                    raise RuntimeError("Files changed before the release commit.")
                # Save the planned tree before changing the checkout's index.
                with TemporaryDirectory(prefix="openwisp-release-index-") as scratch:
                    env = {**os.environ, "GIT_INDEX_FILE": str(Path(scratch) / "index")}
                    git("read-tree", parent, env=env)
                    git("add", "-u", env=env)
                    return _output("write-tree", env=env)

            tree = self.recovery.plan(prepare)
            current, head = self.position()
            if current != branch:
                raise RuntimeError(f"Expected release branch '{branch}'.")
            if head == parent:
                index = _output("write-tree")
                if self.fingerprint() != fingerprint or index not in (
                    tree,
                    _output("rev-parse", f"{parent}^{{tree}}"),
                ):
                    raise RuntimeError(
                        "Files or index changed before the release commit."
                    )
                if index != tree:
                    git("add", "-u")
                    if _output("write-tree") != tree:
                        raise RuntimeError(
                            "Staged files do not match the planned release commit."
                        )
                git("commit", "-m", title)
                head = self.position()[1]
            if (
                _output("show", "-s", "--format=%P%x00%T%x00%s", head)
                != f"{parent}\0{tree}\0{title}"
            ):
                raise RuntimeError(f"Unexpected commit on release branch '{branch}'.")
            self.require_clean()
            self.recovery.data["position"] = [branch, head]
            return head

        return self.recovery.run(step, perform)

    def push(self, step, ref, object_id):
        def perform():
            self.require_position()
            if self.local_ref(ref) != object_id:
                raise RuntimeError(f"Local ref '{ref}' changed before pushing.")
            remote = self.remote_ref(ref)
            if remote == object_id:
                return object_id
            if remote:
                raise RuntimeError(f"Origin already has a different '{ref}'.")
            # An empty lease requires the ref to still be absent when Git pushes.
            git(
                "push",
                "--no-follow-tags",
                f"--force-with-lease={ref}:",
                "origin",
                f"{object_id}:{ref}",
            )
            return object_id

        return self.recovery.run(step, perform)

    def tag(self, step, tag, title, commit):
        def perform():
            self.require_position()
            ref = f"refs/tags/{tag}"

            def prepare():
                self.require_new_tag(tag)
                return commit

            target = self.recovery.plan(prepare)
            reused = self.local_ref(ref) is not None
            if not reused:
                git("tag", "-s", tag, target, "-m", title)
            object_id = self.local_ref(ref)
            header, _, message = _output("cat-file", "tag", object_id).partition("\n\n")
            note, _, signature = message.partition("\n-----BEGIN ")
            if (
                not header.startswith(f"object {target}\ntype commit\ntag {tag}\n")
                or note.rstrip() != title
                or not signature.startswith(
                    ("PGP SIGNATURE-----", "SSH SIGNATURE-----", "SIGNED MESSAGE-----")
                )
            ):
                raise RuntimeError(
                    f"Tag '{tag}' does not match the planned signed tag."
                )
            if reused and git("verify-tag", object_id, check=False).returncode:
                raise RuntimeError(
                    f"Could not verify the signature of reused tag '{tag}'. "
                    "Configure Git to trust the signing key before resuming."
                )
            return object_id

        return self.recovery.run(step, perform)

    def require_new_tag(self, tag):
        ref = f"refs/tags/{tag}"
        if self.local_ref(ref) or self.remote_ref(ref):
            raise RuntimeError(f"Tag '{tag}' already exists.")

    def open_pr(self, gh, branch, base, title, commit):
        self.require_position()
        try:
            existing = gh.find_pr(branch, base, commit)
            if existing:
                return existing
            if self.remote_ref(f"refs/heads/{branch}") != commit:
                raise RuntimeError(
                    f"Origin branch '{branch}' changed before opening its PR."
                )
            return gh.create_pr(branch, base, title, commit=commit)
        except SkipSignal:
            print(
                "\nPlease create the pull request manually."
                f"\n  Branch: {branch}\n  Base: {base}\n  Title: {title}"
            )
            if not questionary.confirm(
                "Press Enter when you have created the PR manually."
            ).ask():
                raise SystemExit(0)
            url = gh.find_pr(branch, base, commit)
            if not url:
                raise RuntimeError(
                    f"No pull request found for '{branch}' into '{base}'."
                )
            return url
