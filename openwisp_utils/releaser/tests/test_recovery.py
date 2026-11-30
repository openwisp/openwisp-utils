"""Exercise release recovery against real Git repositories and a fake GitHub API."""

import json
import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from openwisp_utils.releaser import recovery, release, utils


def git(*args):
    return subprocess.run(
        ["git", *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def repository(project_dir, monkeypatch, mocker, request):
    if not shutil.which("ssh-keygen"):
        pytest.skip("ssh-keygen is required to test signed release tags")
    base = getattr(request, "param", "main")
    origin = project_dir / "origin.git"
    git("init", "--bare", str(origin))
    checkout = project_dir / "checkout"
    checkout.mkdir()
    monkeypatch.chdir(checkout)
    state_dir = project_dir / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state_dir))
    monkeypatch.setenv("OW_GITHUB_TOKEN", "test-token-not-for-storage")
    git("init", "-b", "main")
    git("config", "user.name", "Release Test")
    git("config", "user.email", "release@example.com")
    git("config", "commit.gpgsign", "false")
    git("config", "core.hooksPath", "/dev/null")
    key = project_dir / "signing-key"
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)],
        check=True,
        capture_output=True,
    )
    signers = project_dir / "allowed-signers"
    signers.write_text("release@example.com " + key.with_suffix(".pub").read_text())
    git("config", "gpg.format", "ssh")
    git("config", "user.signingkey", str(key))
    git("config", "gpg.ssh.allowedSignersFile", str(signers))
    git("remote", "add", "origin", str(origin))
    Path("package.json").write_text('{"name": "example", "version": "1.2.0"}\n')
    Path("package-lock.json").write_text('{"version": "1.2.0"}\n')
    Path("CHANGES.md").write_text(
        "# Changelog\n\n## Version 1.2.0 [2025-08-11]\n\n- Previous release.\n"
    )
    git("add", ".")
    git("commit", "-m", "Initial commit")
    git("push", "origin", "main")
    if base != "main":
        git("checkout", "-b", base)
        git("push", "origin", base)

    class GitHub:
        prs = {}
        releases = {}
        interrupt_pr = False
        wait = False
        port = False
        alpha = False
        separate_push_destination = False

        def find_pr(self, head, base, commit):
            return self.prs.get((head, base))

        def create_pr(self, head, base, title, **kwargs):
            assert (head, base) not in self.prs, "Duplicate pull request"
            url = f"https://github.com/test/repo/pull/{len(self.prs) + 1}"
            self.prs[head, base] = url
            if self.interrupt_pr:
                self.interrupt_pr = False
                raise KeyboardInterrupt
            return url

        def merged_commit(self, url, branch, commit):
            if self.wait:
                raise KeyboardInterrupt
            assert branch == base
            assert self.prs[git("branch", "--show-current"), base] == url
            git("push", "origin", f"{commit}:refs/heads/{base}")
            if self.separate_push_destination:
                # Simulate GitHub's merge appearing in the read mirror too.
                git("push", str(origin), f"{commit}:refs/heads/{base}")
            return commit

        def find_release(self, tag, title, body):
            if tag in self.releases:
                assert self.releases[tag] == body
                return f"https://github.com/test/repo/releases/tag/{tag}"

        def tag_object(self, tag):
            # The bare push destination stands in for GitHub's API repository.
            destination = (
                origin.parent / "push.git" if self.separate_push_destination else origin
            )
            return (
                git("ls-remote", "--refs", str(destination), f"refs/tags/{tag}").split(
                    "\t"
                )[0]
                or None
            )

        def create_release(self, tag, title, body, **kwargs):
            assert tag not in self.releases, "Duplicate GitHub release"
            self.releases[tag] = body
            return f"https://github.com/test/repo/releases/tag/{tag}"

    gh = GitHub()
    mocker.patch.object(
        release,
        "check_prerequisites",
        side_effect=lambda config=None: (config or release.load_config(), gh),
    )
    mocker.patch.object(release, "run_git_cliff", return_value="- A new feature.")
    mocker.patch.object(release, "rst_to_markdown", return_value="- A new feature.")
    mocker.patch.object(release, "normalize_markdown", side_effect=lambda body: body)

    def confirm(message, **kwargs):
        answer = True
        if message.startswith("Start the next alpha"):
            answer = gh.alpha
        if message.startswith("Do you want to create a PR to port"):
            answer = gh.port
        if message.startswith("Press Enter when you have finished editing"):
            path = Path("CHANGES.md")
            path.write_text(path.read_text().replace("A new feature", "Reviewed notes"))
        return mocker.Mock(ask=lambda: answer)

    mocker.patch.object(release.questionary, "confirm", side_effect=confirm)
    return gh, state_dir


def test_resume_partial_file_edits_and_reject_conflicts(capsys, repository):
    gh, state_dir = repository
    write = recovery._replace_file

    def interrupt(path, *args, **kwargs):
        if path.name == "package-lock.json":
            raise KeyboardInterrupt
        return write(path, *args, **kwargs)

    with patch.object(recovery, "_replace_file", side_effect=interrupt):
        with pytest.raises(KeyboardInterrupt):
            release.main()
    assert "1.3.0" in Path("CHANGES.md").read_text()
    assert "1.2.0" in Path("package.json").read_text()
    lock = Path("package-lock.json")
    before = lock.read_text()
    lock.write_text('{"version": "9.9.9"}\n')
    with pytest.raises(RuntimeError, match="package-lock.json"):
        release.main()
    assert "1.2.0" in Path("package.json").read_text()
    lock.write_text(before)

    release.main()
    assert "Reviewed notes" in gh.releases["1.3.0"]
    assert "Apply release file edits" in capsys.readouterr().out
    assert Path("CHANGES.md").read_text().count("Version 1.3.0") == 1
    assert len(gh.prs) == 1
    path = next(state_dir.rglob("state.json"))
    raw_state = path.read_text()
    assert "test-token-not-for-storage" not in raw_state
    state = json.loads(raw_state)
    assert state["complete"]
    assert state["checkout"] == str(Path.cwd())
    assert path.stat().st_mode & 0o777 == 0o600


def test_resume_when_pr_was_created_and_while_waiting_for_merge(capsys, repository):
    gh, _ = repository
    gh.interrupt_pr = True
    gh.wait = True
    with pytest.raises(KeyboardInterrupt):
        release.main()
    with pytest.raises(KeyboardInterrupt):
        release.main()
    gh.wait = False
    tip = git("rev-parse", "HEAD")
    release.main()
    assert git("rev-parse", "1.3.0^{}") == tip
    assert git("rev-list", "--count", "HEAD") == "2"
    assert len(gh.prs) == 1
    assert "Wait for the release pull request to merge" in capsys.readouterr().out


def interrupt_before_saving(step):
    save = recovery.Recovery._save

    def interrupt(state):
        if step in state.data["steps"]:
            raise KeyboardInterrupt
        return save(state)

    return patch.object(recovery.Recovery, "_save", interrupt)


def test_resume_after_pushing_tag_and_publishing_release(capsys, repository, mocker):
    gh, state_dir = repository
    with interrupt_before_saving("Push the signed release tag"):
        with pytest.raises(KeyboardInterrupt):
            release.main()
    signed_tag = git("rev-parse", "refs/tags/1.3.0")
    git("verify-tag", "1.3.0")
    assert (
        git("ls-remote", "--refs", "origin", "refs/tags/1.3.0").split()[0] == signed_tag
    )
    assert not gh.releases

    with interrupt_before_saving("Publish the GitHub release"):
        with pytest.raises(KeyboardInterrupt):
            release.main()
    assert "Reviewed notes" in gh.releases["1.3.0"]
    revision = git("rev-parse", "HEAD")
    git("checkout", "--detach", revision)
    with pytest.raises(RuntimeError, match="Expected checkout of 'main'"):
        release.main()
    git("checkout", "main")

    def unexpected_review(*args):
        raise AssertionError("Resuming must use the saved, reviewed notes")

    mocker.patch.object(
        release, "get_release_block_from_file", side_effect=unexpected_review
    )
    release.main()
    assert git("rev-parse", "refs/tags/1.3.0") == signed_tag
    assert git("rev-list", "--count", "HEAD") == "2"
    assert len(gh.prs) == len(gh.releases) == 1
    state = json.loads(next(state_dir.rglob("state.json")).read_text())
    assert state["steps"]["Publish the GitHub release"].endswith("/releases/tag/1.3.0")
    assert "Next step: Publish the GitHub release" in capsys.readouterr().out


@pytest.mark.parametrize("repository", ["1.2"], indirect=True)
def test_resume_changelog_port_after_commit(capsys, repository):
    gh, _ = repository
    gh.port = True
    topic = "chore/port-changelog-1.2.1"
    with interrupt_before_saving("Commit the changelog port"):
        with pytest.raises(KeyboardInterrupt):
            release.main()
    port_commit = git("rev-parse", "HEAD")
    assert git("branch", "--show-current") == topic
    assert git("ls-remote", "origin", f"refs/heads/{topic}") == ""

    release.main()
    assert git("rev-parse", topic) == port_commit
    changelog = git("show", f"{topic}:CHANGES.md")
    assert changelog.count("Reviewed notes") == 1
    assert changelog.count("Version 1.2.1") == 1
    assert (topic, "main") in gh.prs
    assert list(gh.releases) == ["1.2.1"]
    assert git("branch", "--show-current") == "1.2"
    assert "Next step: Commit the changelog port" in capsys.readouterr().out


def test_resume_alpha_after_direct_push(capsys, repository):
    gh, _ = repository
    gh.alpha = True
    with interrupt_before_saving("Push the alpha bump to the base branch"):
        with pytest.raises(KeyboardInterrupt):
            release.main()
    commit = git("rev-parse", "HEAD")
    assert git("branch", "--show-current") == "chore/bump-version-1.4.0"
    assert git("ls-remote", "origin", "refs/heads/main").split()[0] == commit

    release.main()
    assert git("branch", "--show-current") == "main"
    assert git("rev-parse", "HEAD") == commit
    assert git("rev-list", "--count", "HEAD") == "3"
    assert len(gh.releases) == len(gh.prs) == 1
    assert Path("CHANGES.md").read_text().count("1.4.0 [unreleased]") == 1
    assert json.loads(Path("package-lock.json").read_text())["version"] == "1.4.0-alpha"
    assert (
        "Next step: Push the alpha bump to the base branch" in capsys.readouterr().out
    )


def test_resume_with_release_files_already_staged(capsys, repository):
    gh, _ = repository
    run_git = recovery.git

    def interrupt(*args, **kwargs):
        result = run_git(*args, **kwargs)
        if args == ("add", "-u") and kwargs.get("env") is None:
            raise KeyboardInterrupt
        return result

    with patch.object(recovery, "git", side_effect=interrupt):
        with pytest.raises(KeyboardInterrupt):
            release.main()
    assert "CHANGES.md" in git("diff", "--cached", "--name-only").splitlines()
    assert git("rev-list", "--count", "HEAD") == "1"

    release.main()
    assert git("rev-list", "--count", "HEAD") == "2"
    assert "Reviewed notes" in gh.releases["1.3.0"]
    assert "Next step: Commit the release files" in capsys.readouterr().out


def test_resume_after_an_invalid_alpha_version(capsys, repository, mocker):
    gh, state_dir = repository
    gh.alpha = True
    choose_version = mocker.patch.object(
        release, "determine_new_version", side_effect=["1.3.0", "1.3.0", "1.4.0"]
    )
    with pytest.raises(RuntimeError, match="greater than 1.3.0"):
        release.main()

    state = json.loads(next(state_dir.rglob("state.json")).read_text())
    assert "Choose the next alpha version" not in state["steps"]
    assert git("branch", "--list", "chore/bump-version-*") == ""

    release.main()
    assert choose_version.call_count == 3
    assert json.loads(Path("package.json").read_text())["version"] == "1.4.0-alpha"
    assert len(gh.releases) == 1
    assert "Next step: Choose the next alpha version" in capsys.readouterr().out


def test_resume_after_pushing_tag_with_separate_push_url(capsys, repository):
    gh, _ = repository
    gh.separate_push_destination = True
    push_destination = Path.cwd().parent / "push.git"
    git("clone", "--bare", str(Path.cwd().parent / "origin.git"), str(push_destination))
    git("remote", "set-url", "--push", "origin", str(push_destination))

    with interrupt_before_saving("Push the signed release tag"):
        with pytest.raises(KeyboardInterrupt):
            release.main()
    assert git("ls-remote", "--refs", "origin", "refs/tags/1.3.0") == ""
    tag = git("ls-remote", "--refs", str(push_destination), "refs/tags/1.3.0")
    assert tag.split()[0] == git("rev-parse", "refs/tags/1.3.0")

    release.main()
    assert git("ls-remote", "--refs", str(push_destination), "refs/tags/1.3.0") == tag
    assert "Reviewed notes" in gh.releases["1.3.0"]
    assert len(gh.prs) == 1
    assert "Next step: Push the signed release tag" in capsys.readouterr().out


def test_release_selects_version_after_fast_forward(capsys, repository, mocker):
    gh, _ = repository
    tip = git("rev-parse", "HEAD")
    Path("package.json").write_text('{"name": "example", "version": "1.3.0"}\n')
    git("commit", "-am", "Upstream release")
    git("push", "origin", "main")
    git("reset", "--hard", tip)

    generate = mocker.Mock(return_value="- A new feature.")
    mocker.patch.object(release, "run_git_cliff", generate)
    release.main()

    generate.assert_called_once_with("1.4.0", pull=False)
    assert list(gh.releases) == ["1.4.0"]
    assert "1.4.0" in capsys.readouterr().out


def test_formatter_failure_in_plan_does_not_prompt_to_edit_real_file(
    repository, mocker
):
    path = Path("CHANGES.md")
    before = path.read_bytes()
    mocker.patch.object(
        utils,
        "_call_docstrfmt",
        side_effect=subprocess.CalledProcessError(
            1, "docstrfmt", stderr="syntax error"
        ),
    )
    select = mocker.patch.object(utils.questionary, "select")
    select.return_value.ask.return_value = "Abort the release process."
    checkout = recovery.ReleaseCheckout(recovery.Recovery())
    with pytest.raises(RuntimeError, match="syntax error"):
        checkout.edit(
            "Plan formatting",
            lambda: utils.format_file_with_docstrfmt(str(path), interactive=False),
        )
    select.assert_not_called()
    assert path.read_bytes() == before


def test_skip_optional_alpha_after_plan_failure(capsys, repository, mocker):
    gh, state_dir = repository
    gh.alpha = True
    formatter = mocker.patch(
        "openwisp_utils.releaser.bump.start_unreleased_section",
        side_effect=RuntimeError("Cannot plan alpha edits"),
    )
    with pytest.raises(RuntimeError, match="Cannot plan alpha edits"):
        release.main()
    formatter.assert_called_once()
    mocker.patch.object(
        release.questionary,
        "select",
        return_value=mocker.Mock(ask=lambda: "Skip the optional step"),
    )
    release.main()
    state = json.loads(next(state_dir.rglob("state.json")).read_text())
    assert state["complete"]
    assert git("branch", "--show-current") == "main"
    assert len(gh.releases) == 1
    assert "Next step: Apply alpha bump edits" in capsys.readouterr().out


def test_alpha_push_does_not_restore_deleted_base(repository, mocker):
    from openwisp_utils.releaser import bump

    gh, _ = repository
    push = bump._push_alpha_to_base

    def remove_base(base, expected, commit):
        git("push", "origin", "--delete", base)
        return push(base, expected, commit)

    mocker.patch.object(bump, "_push_alpha_to_base", side_effect=remove_base)
    with pytest.raises(subprocess.CalledProcessError):
        bump.start_next_alpha(gh, "main", "1.2.0", "1.3.0")
    assert not git("ls-remote", "--refs", "origin", "refs/heads/main")


@pytest.mark.parametrize("repository", ["1.2"], indirect=True)
def test_skip_changelog_port_after_plan_failure(repository, mocker, capsys):
    gh, state_dir = repository
    gh.port = True
    update = release.update_changelog_file

    def fail_port(*args, **kwargs):
        if kwargs.get("is_port"):
            raise RuntimeError("Cannot plan port edits")
        return update(*args, **kwargs)

    mocker.patch.object(release, "update_changelog_file", side_effect=fail_port)
    with pytest.raises(RuntimeError, match="Cannot plan port edits"):
        release.main()
    mocker.patch.object(
        release.questionary,
        "select",
        return_value=mocker.Mock(ask=lambda: "Skip the optional step"),
    )
    release.main()
    assert "Skipped the optional port step. Complete it manually if needed." in (
        capsys.readouterr().out
    )
    state = json.loads(next(state_dir.rglob("state.json")).read_text())
    assert state["complete"]
    assert git("branch", "--show-current") == "1.2"
    assert list(gh.releases) == ["1.2.1"]


def test_remote_ref_requires_exact_match(repository):
    git("tag", "archive/refs/tags/1.3.0")
    git("push", "origin", "refs/tags/archive/refs/tags/1.3.0")
    assert recovery.ReleaseCheckout.remote_ref("refs/tags/1.3.0") is None


def test_release_does_not_overwrite_assume_unchanged_file(repository):
    git("update-index", "--assume-unchanged", "CHANGES.md")
    path = Path("CHANGES.md")
    path.write_text(path.read_text() + "\nLocal notes.\n")
    with pytest.raises(RuntimeError, match="CHANGES.md"):
        release.main()
    assert "Local notes." in path.read_text()


def test_skip_optional_alpha_when_branch_already_exists(repository, mocker):
    gh, state_dir = repository
    gh.alpha = True
    git("branch", "chore/bump-version-1.4.0")
    with pytest.raises(RuntimeError, match="already exists"):
        release.main()
    mocker.patch.object(
        release.questionary,
        "select",
        return_value=mocker.Mock(ask=lambda: "Skip the optional step"),
    )
    release.main()
    state = json.loads(next(state_dir.rglob("state.json")).read_text())
    assert state["complete"]
    assert git("branch", "--show-current") == "main"
    assert git("rev-parse", "chore/bump-version-1.4.0") != git("rev-parse", "HEAD")


def test_scratch_plan_ignores_git_work_tree(repository, monkeypatch):
    checkout = recovery.ReleaseCheckout(recovery.Recovery())
    original = Path("CHANGES.md").read_bytes()
    monkeypatch.setenv("GIT_WORK_TREE", str(Path.cwd()))

    def edit():
        path = Path("CHANGES.md")
        path.write_text(path.read_text() + "\nPlanned notes.\n")

    checkout.edit("Edit test file", edit)
    assert Path("CHANGES.md").read_bytes() != original
    assert "Planned notes." in Path("CHANGES.md").read_text()


def test_state_creation_syncs_parent_directory(repository, mocker):
    _, state_dir = repository
    sync = mocker.spy(recovery, "_sync_directory")
    directory = state_dir / "new"
    with recovery.Recovery.lock(directory, "test/repo"):
        state = recovery.Recovery()
        state.start(directory, "test/repo", "main", "9.0.0")
    synced = [call.args[0] for call in sync.call_args_list]
    assert state_dir in synced
    assert directory in synced


def test_reused_release_tag_must_have_valid_signature(repository):
    state_dir = Path.cwd().parent / "journal"
    state_dir.mkdir()
    state = recovery.Recovery()
    checkout = recovery.ReleaseCheckout(state)
    state.start(state_dir, "test/repo", "main", "1.3.0")
    state.data["pending"] = {
        "step": "Sign tag",
        "intent": checkout.expected[1],
    }
    state._save()
    payload = (
        f"object {checkout.expected[1]}\ntype commit\ntag 1.3.0\n"
        "tagger Test <test@example.com> 1730000000 +0000\n\n"
        "Version 1.3.0\n-----BEGIN PGP SIGNATURE-----\nforged\n"
    )
    object_id = subprocess.run(
        ["git", "hash-object", "-t", "tag", "-w", "--stdin"],
        input=payload,
        text=True,
        check=True,
        capture_output=True,
    ).stdout.strip()
    git("update-ref", "refs/tags/1.3.0", object_id)
    with pytest.raises(RuntimeError, match="signature"):
        checkout.tag("Sign tag", "1.3.0", "Version 1.3.0", checkout.expected[1])


def test_correct_changelog_after_release_plan_failure(repository):
    path = Path("CHANGES.md")
    original = path.read_text()
    path.write_text(original + "\n```python\nprint(1)\n```\n")
    git("commit", "-am", "Add example")
    git("push", "origin", "main")
    with pytest.raises(RuntimeError, match="contains fenced code"):
        release.main()
    path.write_text(original)
    with patch.object(
        recovery.ReleaseCheckout, "review", side_effect=KeyboardInterrupt
    ):
        with pytest.raises(KeyboardInterrupt):
            release.main()
    assert "1.3.0" in path.read_text()


def test_publish_requires_signed_tag_in_github_repository(repository, mocker):
    gh, _ = repository
    mocker.patch.object(gh, "tag_object", return_value=None)
    with pytest.raises(RuntimeError, match="Tag '1.3.0' changed"):
        release.main()
    assert not gh.releases
    assert git("ls-remote", "--refs", "origin", "refs/tags/1.3.0")


def test_release_plan_accepts_clean_crlf_version_file(repository):
    Path(".gitattributes").write_text("package.json text eol=crlf\n")
    git("add", ".gitattributes")
    git("commit", "-m", "Use CRLF for version file")
    git("push", "origin", "main")
    Path("package.json").unlink()
    git("checkout", "--", "package.json")
    assert b"\r\n" in Path("package.json").read_bytes()
    with patch.object(
        recovery.ReleaseCheckout, "review", side_effect=KeyboardInterrupt
    ):
        with pytest.raises(KeyboardInterrupt):
            release.main()


@pytest.mark.parametrize("repository", ["1.2"], indirect=True)
@pytest.mark.parametrize("planned", [False, True])
def test_skip_port_when_destination_update_fails(repository, mocker, planned):
    gh, state_dir = repository
    gh.port = True
    sync = recovery.ReleaseCheckout.sync_branch

    def fail_port(checkout, step, *args, **kwargs):
        if step == "Update the changelog port destination":

            def fail():
                if planned:
                    checkout.recovery.plan(checkout.position)
                raise RuntimeError("Destination update failed")

            return checkout.recovery.run(step, fail)
        return sync(checkout, step, *args, **kwargs)

    with patch.object(recovery.ReleaseCheckout, "sync_branch", fail_port):
        with pytest.raises(RuntimeError, match="Destination update failed"):
            release.main()
    select = mocker.patch.object(
        release.questionary,
        "select",
        return_value=mocker.Mock(ask=lambda: "Skip the optional step"),
    )
    release.main()
    state = json.loads(next(state_dir.rglob("state.json")).read_text())
    assert state["complete"]
    assert git("branch", "--show-current") == "1.2"
    select.assert_called_once()
    assert ("chore/port-changelog-1.2.1", "main") not in gh.prs


def test_release_commit_accepts_signoff_hook(repository):
    git("config", "core.hooksPath", ".git/hooks")
    hook = Path(".git/hooks/prepare-commit-msg")
    hook.write_text(
        '#!/bin/sh\nprintf "\\nSigned-off-by: Release Test '
        '<release@example.com>\\n" >> "$1"\n'
    )
    hook.chmod(0o755)
    with patch.object(recovery.ReleaseCheckout, "push", side_effect=KeyboardInterrupt):
        with pytest.raises(KeyboardInterrupt):
            release.main()
    assert "Signed-off-by:" in git("show", "-s", "--format=%B", "HEAD")


def test_release_with_required_git_filter(repository):
    git("config", "filter.release-test.clean", "base64")
    git("config", "filter.release-test.smudge", "base64 -d")
    git("config", "filter.release-test.required", "true")
    Path(".gitattributes").write_text("package.json filter=release-test\n")
    git("add", ".gitattributes")
    git("add", "--renormalize", "package.json")
    git("commit", "-m", "Use local filter")
    git("push", "origin", "main")
    with patch.object(
        recovery.ReleaseCheckout, "review", side_effect=KeyboardInterrupt
    ):
        with pytest.raises(KeyboardInterrupt):
            release.main()


def test_release_clean_assume_unchanged_version(repository):
    git("update-index", "--assume-unchanged", "package.json")
    with pytest.raises(RuntimeError, match="assume-unchanged"):
        release.main()
    git("update-index", "--no-assume-unchanged", "package.json")
    release.main()
    assert json.loads(git("show", "HEAD:package.json"))["version"] == "1.3.0"


def test_correct_malformed_lockfile(repository):
    lock = Path("package-lock.json")
    lock.write_text("{invalid\n")
    git("add", "package-lock.json")
    git("commit", "-m", "Introduce invalid lockfile")
    git("push", "origin", "main")
    with pytest.raises(RuntimeError, match="Malformed JSON"):
        release.main()
    lock.write_text('{"version": "1.2.0"}\n')
    with patch.object(
        recovery.ReleaseCheckout, "review", side_effect=KeyboardInterrupt
    ):
        with pytest.raises(KeyboardInterrupt):
            release.main()


def test_release_with_conditionally_included_git_filter(
    repository, monkeypatch, tmp_path
):
    included = tmp_path / "filter-config"
    included.write_text(
        '[filter "release-test"]\n'
        "\tclean = base64\n"
        "\tsmudge = base64 -d\n"
        "\trequired = true\n"
    )
    config = tmp_path / "gitconfig"
    git_dir = git("rev-parse", "--absolute-git-dir")
    config.write_text(f'[includeIf "gitdir:{git_dir}"]\n\tpath = {included}\n')
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    Path(".gitattributes").write_text("package.json filter=release-test\n")
    git("add", ".gitattributes")
    git("add", "--renormalize", "package.json")
    git("commit", "-m", "Use conditionally included filter")
    git("push", "origin", "main")
    assert not git("show", "HEAD:package.json").startswith("{")
    with patch.object(
        recovery.ReleaseCheckout, "review", side_effect=KeyboardInterrupt
    ):
        with pytest.raises(KeyboardInterrupt):
            release.main()


def test_release_with_info_attributes_filter(repository):
    git("config", "filter.release-test.clean", "base64")
    git("config", "filter.release-test.smudge", "base64 -d")
    git("config", "filter.release-test.required", "true")
    Path(".git/info/attributes").write_text("package.json filter=release-test\n")
    git("add", "--renormalize", "package.json")
    git("commit", "-m", "Use local attributes")
    git("push", "origin", "main")
    with patch.object(
        recovery.ReleaseCheckout, "review", side_effect=KeyboardInterrupt
    ):
        with pytest.raises(KeyboardInterrupt):
            release.main()


def test_release_with_core_attributes_file(repository, tmp_path):
    git("config", "filter.release-test.clean", "base64")
    git("config", "filter.release-test.smudge", "base64 -d")
    git("config", "filter.release-test.required", "true")
    attributes = tmp_path / "attributes"
    attributes.write_text("package.json filter=release-test\n")
    git("config", "core.attributesFile", str(attributes))
    git("add", "--renormalize", "package.json")
    git("commit", "-m", "Use attributes file")
    git("push", "origin", "main")
    assert not git("show", "HEAD:package.json").startswith("{")
    with patch.object(
        recovery.ReleaseCheckout, "review", side_effect=KeyboardInterrupt
    ):
        with pytest.raises(KeyboardInterrupt):
            release.main()


def test_reject_shared_state_directory(tmp_path):
    directory = tmp_path / "openwisp-releaser"
    directory.mkdir()
    directory.chmod(0o777)
    with pytest.raises(RuntimeError, match="owned by the current user"):
        with recovery.Recovery.lock(directory, "test/repo"):
            pass


def test_scratch_disables_hooks(repository, tmp_path, monkeypatch):
    settings = tmp_path / "global-config"
    settings.write_text("[core]\n\thooksPath = .githooks\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(settings))
    git("config", "--local", "core.hooksPath", "/dev/null")
    checkout = recovery.ReleaseCheckout(recovery.Recovery())

    def check_policy():
        assert git("config", "--get", "core.hooksPath") == "/dev/null"

    checkout.edit("Check hook policy", check_policy)


def test_scratch_disables_external_fsmonitor(repository, tmp_path, monkeypatch):
    settings = tmp_path / "global-config"
    settings.write_text("[core]\n\tfsmonitor = ./tools/repo-monitor\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(settings))
    git("config", "--local", "core.fsmonitor", "false")
    checkout = recovery.ReleaseCheckout(recovery.Recovery())

    def check_policy():
        assert git("config", "--get", "core.fsmonitor") == "false"

    checkout.edit("Check monitor policy", check_policy)


def test_fingerprint_detects_changes_hidden_by_textconv(repository):
    git("config", "diff.preview.textconv", "cut -c1")
    Path(".gitattributes").write_text("package.json diff=preview\n")
    git("add", ".gitattributes")
    git("commit", "-m", "Configure preview")
    path = Path("package.json")
    path.write_text('{"version": "1.3.0"}\n')
    reviewed = recovery.ReleaseCheckout.fingerprint()
    path.write_text('{"version": "1.4.0"}\n')
    assert recovery.ReleaseCheckout.fingerprint() != reviewed


def test_alpha_push_uses_recorded_commit(repository, mocker):
    from openwisp_utils.releaser import bump

    gh, _ = repository
    old_tip = git("rev-parse", "HEAD")
    git("commit", "--allow-empty", "-m", "Base update")
    git("push", "origin", "main")
    checkout = recovery.ReleaseCheckout(recovery.Recovery())
    lookup = checkout.remote_ref
    push = bump._push_alpha_to_base

    def observe(ref):
        remote = lookup(ref)
        if ref == "refs/heads/main":
            git("checkout", "--detach", old_tip)
        return remote

    def stop_after_push(*args):
        assert push(*args)
        assert lookup("refs/heads/main") == checkout.expected[1]
        raise KeyboardInterrupt

    mocker.patch.object(checkout, "remote_ref", side_effect=observe)
    mocker.patch.object(bump, "_push_alpha_to_base", side_effect=stop_after_push)
    with pytest.raises(KeyboardInterrupt):
        bump.start_next_alpha(gh, "main", "1.2.0", "1.3.0", checkout=checkout)


def test_review_pins_dependency_revision(repository):
    git(
        "-c",
        "protocol.file.allow=always",
        "submodule",
        "add",
        "-b",
        "main",
        str(Path.cwd().parent / "origin.git"),
        "dep",
    )
    git("commit", "-m", "Pin dependency")
    git("config", "diff.ignoreSubmodules", "all")
    checkout = recovery.ReleaseCheckout(recovery.Recovery())
    Path("CHANGES.md").write_text("Reviewed notes\n")
    reviewed = checkout.fingerprint()
    pinned = git("rev-parse", "HEAD:dep")
    git(
        "-C",
        "dep",
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.com",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "--allow-empty",
        "-m",
        "Other revision",
    )
    with pytest.raises(RuntimeError, match="Files changed"):
        checkout.commit("Commit release", "Release", reviewed)
    assert git("rev-parse", "HEAD:dep") == pinned


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        "[]",
        '{"schema": 2}',
        '{"schema": 1}',
        '{"schema": 1, "complete": false, "checkout": "elsewhere", '
        '"repo": "test/repo", "base": "main"}',
    ],
)
def test_find_rejects_unreadable_state(tmp_path, content):
    state = tmp_path / "release" / "state.json"
    state.parent.mkdir()
    state.write_text(content)
    with pytest.raises(RuntimeError, match="Cannot read recovery state"):
        recovery.Recovery.find(tmp_path, "test/repo", "main")


def test_find_rejects_ambiguous_state(repository):
    _, directory = repository
    directory.mkdir()
    first = recovery.Recovery()
    first.start(directory, "test/repo", "main", "1.2.0")
    second = recovery.Recovery()
    second.start(directory, "test/repo", "main", "1.3.0")
    with pytest.raises(RuntimeError, match="Multiple unfinished releases"):
        recovery.Recovery.find(directory, "test/repo", "main")


def test_start_rejects_existing_state(repository):
    _, directory = repository
    directory.mkdir()
    recovery.Recovery().start(directory, "test/repo", "main", "1.2.0")
    with pytest.raises(RuntimeError, match="Recovery state already exists"):
        recovery.Recovery().start(directory, "test/repo", "main", "1.2.0")


def test_run_rejects_different_pending_step():
    state = recovery.Recovery(data={"steps": {}, "pending": {"step": "first"}})
    with pytest.raises(RuntimeError, match="Cannot resume recorded step: first"):
        state.run("second", lambda: pytest.fail("Unexpected step ran"))


def test_release_with_implicit_required_filter(repository):
    git("config", "filter.release-test.clean", "base64")
    git("config", "filter.release-test.smudge", "base64 -d")
    with Path(".git/config").open("a") as config:
        config.write('\n[filter "release-test"]\n\trequired\n')
    Path(".gitattributes").write_text("package.json filter=release-test\n")
    git("add", ".gitattributes")
    git("add", "--renormalize", "package.json")
    git("commit", "-m", "Use required filter")
    git("push", "origin", "main")
    with patch.object(
        recovery.ReleaseCheckout, "review", side_effect=KeyboardInterrupt
    ):
        with pytest.raises(KeyboardInterrupt):
            release.main()


def test_declining_resume_starts_fresh_without_deleting_resources(repository, mocker):
    gh, state_root = repository
    directory = state_root / "openwisp-releaser"
    state = recovery.Recovery()
    state.start(
        directory,
        release.get_origin_repo().lower(),
        "main",
        "1.3.0",
        config={},
        approved_block="Reviewed notes",
        date="2025-08-11",
        tag_date="2025-08-11",
    )
    state.data["pending"] = {"step": "Open the release pull request"}
    state._save()
    gh.prs["release/1.3.0", "main"] = "https://github.com/test/repo/pull/1"
    git("branch", "release/1.3.0")
    confirm = mocker.patch.object(release.questionary, "confirm")
    confirm.return_value.ask.return_value = False
    start = mocker.patch.object(
        release, "_start_release", side_effect=KeyboardInterrupt
    )
    with pytest.raises(KeyboardInterrupt):
        release.main()
    start.assert_called_once()
    assert gh.prs["release/1.3.0", "main"].endswith("/1")
    assert git("branch", "--list", "release/1.3.0")
    assert not state.path.exists()
    assert list(state.path.parent.glob("state.*.json"))
    assert "start from scratch" in confirm.call_args.args[0].lower()


def test_restart_requires_release_base_without_discarding_state(repository, mocker):
    _, state_root = repository
    state = recovery.Recovery()
    state.start(
        state_root / "openwisp-releaser",
        release.get_origin_repo().lower(),
        "main",
        "1.3.0",
        config={},
        approved_block="Notes",
        date="2025-08-11",
        tag_date="2025-08-11",
    )
    git("checkout", "-b", "release/1.3.0")
    mocker.patch.object(
        release.questionary, "confirm"
    ).return_value.ask.return_value = False
    with pytest.raises(RuntimeError, match="Check out the release base 'main'"):
        release.main()
    assert state.path.exists()
    assert not list(state.path.parent.glob("state.*.json"))


def test_deleted_pre_review_branch_starts_again(repository, mocker):
    _, state_root = repository
    state = recovery.Recovery()
    state.start(
        state_root / "openwisp-releaser",
        release.get_origin_repo().lower(),
        "main",
        "1.3.0",
        config={},
        approved_block="Old notes",
        date="2025-08-11",
        tag_date="2025-08-11",
    )
    state.data["steps"]["Create the release branch"] = [
        "release/1.3.0",
        git("rev-parse", "HEAD"),
    ]
    state.data["pending"] = {"step": "Review and save the release notes"}
    state._save()
    confirm = mocker.patch.object(release.questionary, "confirm")
    start = mocker.patch.object(
        release, "_start_release", side_effect=KeyboardInterrupt
    )
    with pytest.raises(KeyboardInterrupt):
        release.main()
    start.assert_called_once()
    confirm.assert_not_called()
    assert not state.path.exists()
    assert list(state.path.parent.glob("state.*.json"))


def test_deleted_local_branch_with_remote_copy_does_not_restart(repository):
    git("push", "origin", "HEAD:refs/heads/release/1.3.0")
    state = recovery.Recovery()
    state.data.update(
        base="main",
        pending={"step": "Review and save the release notes"},
        steps={
            "Create the release branch": ["release/1.3.0", git("rev-parse", "HEAD")]
        },
    )
    assert not state.discarded_before_review(recovery.ReleaseCheckout(state))


def test_tag_returns_verified_object_when_ref_moves(repository, mocker):
    state = recovery.Recovery()
    checkout = recovery.ReleaseCheckout(state)
    target = checkout.expected[1]
    state.data["pending"] = {"step": "Sign tag", "intent": target}
    git("tag", "-s", "1.3.0", target, "-m", "Version 1.3.0")
    original = git("rev-parse", "refs/tags/1.3.0")
    output = recovery._output

    def move_after_read(*args, **kwargs):
        result = output(*args, **kwargs)
        if args[:2] == ("cat-file", "tag"):
            git("update-ref", "refs/tags/1.3.0", target)
        return result

    mocker.patch.object(recovery, "_output", side_effect=move_after_read)
    assert checkout.tag("Sign tag", "1.3.0", "Version 1.3.0", target) == original
    with pytest.raises(RuntimeError, match="changed before pushing"):
        checkout.push("Push tag", "refs/tags/1.3.0", original)


def test_push_destination_does_not_apply_url_rewrite_twice(repository):
    parent = Path.cwd().parent
    mirror = parent / "mirror"
    mirror.mkdir()
    git("init", "--bare", str(mirror / "origin.git"))
    git("config", f"url.{parent}/.insteadOf", "release-write:")
    git("config", f"url.{mirror}/.insteadOf", f"{parent}/")
    git("remote", "set-url", "--push", "origin", "release-write:origin.git")
    assert recovery.ReleaseCheckout.remote_ref("refs/heads/main") == git(
        "rev-parse", "HEAD"
    )


@pytest.mark.parametrize(
    "missing",
    ["version", "config", "approved_block", "date", "tag_date", "steps", "pending"],
)
def test_find_reports_incomplete_matching_state(repository, missing):
    _, directory = repository
    state = recovery.Recovery()
    state.start(
        directory,
        release.get_origin_repo().lower(),
        "main",
        "1.3.0",
        config={},
        approved_block="Notes",
        date="2025-08-11",
        tag_date="2025-08-11",
    )
    del state.data[missing]
    state._save()
    with pytest.raises(RuntimeError, match="Cannot read recovery state"):
        recovery.Recovery.find(directory, state.data["repo"], "main")


def test_fetch_branch_ignores_concurrent_fetch_head_change(repository, mocker):
    main_tip = git("rev-parse", "HEAD")
    git("checkout", "-b", "other")
    git("commit", "--allow-empty", "-m", "Other branch")
    git("push", "origin", "other")
    git("checkout", "main")
    output = recovery._output

    def concurrent_fetch(*args, **kwargs):
        if args[0] == "rev-parse" and (
            args[1] == "FETCH_HEAD" or args[1].startswith("refs/openwisp-releaser/")
        ):
            git("fetch", "origin", "other")
        return output(*args, **kwargs)

    mocker.patch.object(recovery, "_output", side_effect=concurrent_fetch)
    assert recovery.ReleaseCheckout.fetch_branch("main") == main_tip


def test_origin_fingerprint_ignores_url_credentials(mocker):
    output = mocker.patch.object(recovery, "_output")
    push_url = mocker.patch.object(recovery, "_push_url")
    for first, second in (
        ("https://first:secret@example.com/repo", "https://second@example.com/repo"),
        ("first@example.com:repo", "second@example.com:repo"),
    ):
        output.return_value = first
        push_url.return_value = first
        fingerprint = recovery._origin()
        output.return_value = second
        push_url.return_value = second
        assert recovery._origin() == fingerprint
        push_url.return_value = second + "-different"
        assert recovery._origin() != fingerprint


def test_checkout_rejects_unfinished_git_operation(repository):
    marker = Path(git("rev-parse", "--git-path", "CHERRY_PICK_HEAD"))
    marker.write_text(git("rev-parse", "HEAD") + "\n")
    with pytest.raises(RuntimeError, match="Finish the in-progress Git operation"):
        recovery.ReleaseCheckout.position()


def test_tracked_file_rejects_untracked_and_symlink(repository):
    Path("untracked").write_text("local")
    Path("link").symlink_to("package.json")
    for name, message in (
        ("untracked", "must be tracked by Git"),
        ("link", "must be a regular file"),
    ):
        with pytest.raises(RuntimeError, match=message):
            recovery.ReleaseCheckout.tracked_file(name)


def test_skip_optional_rejects_moved_branch_or_missing_base(repository, mocker):
    state = recovery.Recovery()
    state.data.update(
        {
            "base": "main",
            "pending": {"step": "Apply alpha bump edits"},
            "steps": {"Create the alpha bump branch": ["alpha", "expected"]},
        }
    )
    state.confirm_resume = True
    mocker.patch.object(state, "offer_resume")
    mocker.patch.object(
        recovery.questionary,
        "select",
        return_value=mocker.Mock(ask=lambda: "Skip the optional step"),
    )
    checkout = mocker.Mock()
    checkout.position.return_value = ["alpha", "different"]
    with pytest.raises(RuntimeError, match="Expected optional branch"):
        state.skip_optional(checkout)
    checkout.position.return_value = ["alpha", "expected"]
    checkout.local_ref.return_value = None
    with pytest.raises(RuntimeError, match="Release base 'main' is missing"):
        state.skip_optional(checkout)
    assert state.data["pending"]["step"] == "Apply alpha bump edits"


def test_review_can_retry_after_invalid_notes(repository, mocker):
    state = recovery.Recovery()
    mocker.patch.object(state, "_save")
    checkout = recovery.ReleaseCheckout(state)
    notes = mocker.Mock(side_effect=[RuntimeError("Invalid heading"), "Notes"])
    with pytest.raises(RuntimeError, match="Invalid heading"):
        checkout.review("Review", "CHANGES.md", lambda: None, lambda _: None, notes)
    assert state.data["pending"] == {"step": "Review"}
    result, _ = checkout.review(
        "Review", "CHANGES.md", lambda: None, lambda _: None, notes
    )
    assert result == "Notes"


def test_sync_branch_rejects_non_fast_forward_and_missing_release(repository, mocker):
    state = recovery.Recovery()
    mocker.patch.object(state, "_save")
    checkout = recovery.ReleaseCheckout(state)
    git("checkout", "-b", "other")
    git("commit", "--allow-empty", "-m", "Other branch")
    other = git("rev-parse", "HEAD")
    git("checkout", "main")
    git("commit", "--allow-empty", "-m", "Main branch")
    checkout.recovery.data["position"] = checkout.position()
    before = checkout.position()
    with pytest.raises(RuntimeError, match="cannot fast-forward"):
        checkout.sync_branch("Sync", "main", target=other)
    assert checkout.position() == before
    state.data["pending"] = None
    before = checkout.position()
    with pytest.raises(RuntimeError, match="does not contain the merged release"):
        checkout.sync_branch(
            "Sync", "main", target=git("rev-parse", "HEAD"), contains=other
        )
    assert checkout.position() == before


def test_push_ref_rejects_existing_different_remote(repository, mocker):
    state = recovery.Recovery()
    mocker.patch.object(state, "_save")
    checkout = recovery.ReleaseCheckout(state)
    old = git("rev-parse", "HEAD")
    git("commit", "--allow-empty", "-m", "Local change")
    checkout.recovery.data["position"] = checkout.position()
    with pytest.raises(RuntimeError, match="Origin already has a different"):
        checkout.push("Push", "refs/heads/main", git("rev-parse", "HEAD"))
    assert git("ls-remote", "origin", "refs/heads/main").split()[0] == old


def test_recovery_rejects_changed_remote(repository):
    _, directory = repository
    state = recovery.Recovery()
    state.start(
        directory,
        "test/repo",
        "main",
        "1.3.0",
        config={},
        approved_block="Notes",
        date="2025-08-11",
        tag_date="2025-08-11",
    )
    git("remote", "set-url", "origin", str(Path.cwd().parent / "different.git"))
    with pytest.raises(RuntimeError, match="original remote"):
        recovery.Recovery.find(directory, "test/repo", "main")


def test_recovery_lock_rejects_another_release_process(repository):
    _, directory = repository
    with recovery.Recovery.lock(directory, "test/repo"):
        with pytest.raises(RuntimeError, match="Another releaser process"):
            with recovery.Recovery.lock(directory, "test/repo"):
                pytest.fail("A second lock should not be acquired")


def test_state_directory_rejects_checkout_and_uses_absolute_default(
    repository, monkeypatch
):
    monkeypatch.setenv("XDG_STATE_HOME", str(Path.cwd()))
    with pytest.raises(RuntimeError, match="outside the checkout"):
        recovery.state_directory()
    monkeypatch.setenv("XDG_STATE_HOME", "relative")
    assert recovery.state_directory() == Path.home() / ".local/state/openwisp-releaser"


def test_pending_step_asks_before_resuming(mocker):
    state = recovery.Recovery(data={"pending": {"step": "Push"}, "steps": {}})
    offer = mocker.patch.object(state, "offer_resume")
    state.offer_pending_step()
    offer.assert_called_once_with("Push")


def test_recovery_requires_one_push_url(mocker):
    mocker.patch.object(recovery, "_output", return_value="first\nsecond")
    with pytest.raises(RuntimeError, match="exactly one push URL"):
        recovery._push_url()
