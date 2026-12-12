"""Start the next development cycle after a feature release."""

import os
import re
import subprocess

from .changelog import start_unreleased_section
from .config import load_config
from .recovery import Recovery, ReleaseCheckout
from .utils import format_file_with_docstrfmt
from .version import bump_version_files, get_current_version, supports_alpha


def start_next_alpha(gh, base, released_version, next_version, *, checkout=None):
    """Start the next cycle on the checked-out release base, using a PR if required."""
    validate_alpha_version(released_version, next_version)

    checkout = checkout or ReleaseCheckout(Recovery())
    state = checkout.recovery
    base_tip = checkout.sync_branch("Update the alpha bump base", base)
    branch = f"chore/bump-version-{next_version}"
    title = f"[bump] Bumped version to {next_version} alpha"
    checkout.create_branch("Create the alpha bump branch", branch)

    def edit():
        config = load_config(open_file=checkout.tracked_file)
        if not supports_alpha(config) or get_current_version(config) != (
            released_version,
            "final",
        ):
            raise RuntimeError(
                f"Could not verify the final {released_version} version on '{base}'. "
                "Review the branch before bumping to alpha."
            )
        start_unreleased_section(config, next_version)
        version_paths = bump_version_files(config, next_version, alpha=True)
        if not version_paths:
            raise RuntimeError("Could not locate the version file for the alpha bump.")
        if config["changelog_format"] == "rst":
            format_file_with_docstrfmt(config["changelog_path"], interactive=False)

    _, fingerprint = checkout.edit("Apply alpha bump edits", edit)
    commit = checkout.commit("Commit the alpha bump", title, fingerprint)

    def push_directly():
        checkout.require_position()
        remote = checkout.remote_ref(f"refs/heads/{base}")
        if remote == commit:
            return True
        if remote != base_tip:
            if remote and checkout.is_ancestor(
                commit, checkout.fetch_branch(base, from_push_destination=True)
            ):
                return True
            raise RuntimeError(
                f"Origin '{base}' changed before pushing the alpha bump."
            )
        return _push_alpha_to_base(base, base_tip, commit)

    pushed_directly = state.run("Push the alpha bump to the base branch", push_directly)
    if not pushed_directly:
        print(
            f"Origin rejected the update to '{base}'. Opening a pull request instead."
        )
        checkout.push("Push the alpha bump branch", f"refs/heads/{branch}", commit)
        url = state.run(
            "Open the alpha bump pull request",
            lambda: checkout.open_pr(gh, branch, base, title, commit),
        )
        print(f"✅ Alpha bump pull request created: {url}")
    checkout.checkout("Return to the release base after the alpha bump", base, base_tip)
    if pushed_directly:
        print(f"✅ Pushed the alpha bump to '{base}'.")
        checkout.sync_branch(
            "Apply the pushed alpha bump to the local base", base, target=commit
        )


def _push_alpha_to_base(base, expected, commit):
    """Return False only if the remote rejects the update to the base branch."""
    destination = f"refs/heads/{base}"
    push = subprocess.run(
        [
            "git",
            "push",
            "--porcelain",
            "--no-follow-tags",
            f"--force-with-lease={destination}:{expected}",
            "origin",
            f"{commit}:{destination}",
        ],
        capture_output=True,
        text=True,
        env={**os.environ, "LC_ALL": "C"},
    )
    if push.returncode == 0:
        return True
    # Git's porcelain status distinguishes a server refusal from a local hook,
    # non-fast-forward rejection, or network failure. Only the server refusal
    # warrants trying a PR with the same commit.
    for line in push.stdout.splitlines():
        fields = line.split("\t")
        if (
            len(fields) == 3
            and fields[0] == "!"
            and fields[1].endswith(f":{destination}")
            and fields[2].startswith("[remote rejected]")
        ):
            return False
    push.check_returncode()


def validate_alpha_version(released_version, next_version):
    component = r"(?:0|[1-9][0-9]*)"
    if not re.fullmatch(rf"{component}\.{component}\.{component}", next_version) or (
        tuple(map(int, next_version.split(".")))
        <= tuple(map(int, released_version.split(".")))
    ):
        raise RuntimeError(
            f"The alpha version must be an X.Y.Z version greater than {released_version}."
        )
