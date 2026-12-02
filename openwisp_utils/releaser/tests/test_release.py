import json
import subprocess
from unittest.mock import MagicMock, patch

import pytest
from openwisp_utils.releaser.bump import _push_alpha_to_base, start_next_alpha
from openwisp_utils.releaser.release import check_prerequisites
from openwisp_utils.releaser.release import main as run_release
from openwisp_utils.releaser.release import port_changelog_to_main
from openwisp_utils.releaser.utils import SkipSignal
from openwisp_utils.tests import capture_stdout


def test_feature_release_flow_markdown(mock_all, mocker):
    """Tests the full release flow for a project using a Markdown changelog."""
    mock_config, mock_gh = mock_all["check_prerequisites"].return_value
    mock_config["changelog_path"] = "CHANGES.md"
    mock_config["changelog_format"] = "md"

    mock_all["get_release_block_from_file"].return_value = (
        "## Version 1.3.0 [2025-08-11]\n\n## Reviewed Markdown Changelog"
    )

    mocker.patch(
        "openwisp_utils.releaser.release.rst_to_markdown",
        return_value="## Version 1.2.1\n## Markdown Changelog",
    )

    run_release()

    mock_all["update_changelog"].assert_called_once()
    mock_all["format_file"].assert_not_called()

    release_call_args = mock_gh.create_release.call_args.args
    assert "## Reviewed Markdown Changelog" in release_call_args[2]


@pytest.mark.parametrize(
    ("changelog_format", "latest_block", "converted_body"),
    [
        (
            "md",
            "## Version 1.2.1 [2025-08-11]\n\n### Features\n\n- A wrapped\n" "  item.",
            None,
        ),
        (
            "rst",
            "Version 1.2.1 [2025-08-11]\n"
            "--------------------------\n\n"
            "Features\n~~~~~~~~\n\n"
            "- A wrapped\n  item.",
            "# Features\n\n- A wrapped item.",
        ),
    ],
)
def test_release_body_is_normalized(
    mock_all, mocker, changelog_format, latest_block, converted_body
):
    """Tests that both changelog formats pass a normalized body to GitHub."""
    mock_config, mock_gh = mock_all["check_prerequisites"].return_value
    mock_config["changelog_format"] = changelog_format
    mock_config["changelog_path"] = f"CHANGES.{changelog_format}"
    mock_all["get_release_block_from_file"].return_value = latest_block
    if converted_body:
        mocker.patch(
            "openwisp_utils.releaser.release.rst_to_markdown",
            return_value=converted_body,
        )
    normalizer = mocker.patch(
        "openwisp_utils.releaser.release.normalize_markdown",
        side_effect=lambda value: f"normalized: {value}",
    )
    changelog = MagicMock()
    changelog.attach_mock(mock_all["format_file"], "format_file")
    changelog.attach_mock(mock_all["format_review"], "format_review")
    changelog.attach_mock(mock_all["get_release_block_from_file"], "read_notes")
    run_release()
    if changelog_format == "rst":
        assert [call[0] for call in changelog.mock_calls] == [
            "format_review",
            "read_notes",
        ]
    expected_body = "# Features\n\n- A wrapped\n  item."
    if converted_body:
        expected_body = converted_body
    normalizer.assert_called_once_with(expected_body)
    assert mock_gh.create_release.call_args.args == (
        "1.3.0",
        "1.3.0 [2025-08-11]",
        f"normalized: {expected_body}",
    )


def test_release_flow_manual_bump(mock_all):
    """Tests the flow where automatic version bumping fails and the user is prompted to do it manually."""
    mock_all["bump_version"].return_value = False
    run_release()
    all_print_calls = "".join(str(c) for c in mock_all["print"].call_args_list)
    assert "The version number could not be bumped automatically" in all_print_calls
    mock_all["questionary_confirm"].assert_any_call(
        "Press Enter when you have bumped the version number..."
    )


def test_prerequisite_check_failure(mocker):
    """Tests that the script exits if the prerequisite check fails."""
    mocker.patch("openwisp_utils.releaser.release.shutil.which", return_value=None)
    mocker.patch(
        "openwisp_utils.releaser.release.load_config",
        return_value={"repo": "test/repo"},
    )
    mocker.patch(
        "openwisp_utils.releaser.release.GitHub.check_pr_creation_permission",
        return_value=(True, "Permissions OK"),
    )

    with pytest.raises(SystemExit):
        from openwisp_utils.releaser.release import check_prerequisites

        check_prerequisites()


def test_main_flow_user_cancels_version(mock_all):
    """Tests the flow where the user cancels when asked for a version."""
    mock_all["get_current_version"].return_value = (None, None)
    mock_all["questionary_text"].return_value.ask.return_value = (
        ""  # User presses enter
    )
    with pytest.raises(SystemExit):
        run_release()


def test_main_flow_user_rejects_changelog(mock_all):
    """Tests the flow where the user rejects the generated changelog."""
    mock_all["questionary_confirm"].return_value.ask.side_effect = [
        True,  # Use suggested version
        False,  # Reject changelog block
    ]
    with pytest.raises(SystemExit):
        run_release()


def test_main_aborts_when_remote_base_branch_is_missing(mock_all, mocker):
    """Release stops before modifying files when its remote base branch is deleted."""
    mocker.patch(
        "openwisp_utils.releaser.release.remote_branch_exists", return_value=False
    )

    with pytest.raises(SystemExit) as excinfo:
        run_release()

    assert excinfo.value.code == 1
    mock_all["run_git_cliff"].assert_not_called()
    mock_all["update_changelog"].assert_not_called()
    mock_all["bump_version"].assert_not_called()
    output = "".join(str(call) for call in mock_all["print"].call_args_list)
    assert "Remote branch 'main' does not exist on origin" in output


def test_bugfix_flow_skip_porting(mock_all):
    """Tests a full bugfix release but declines the final changelog porting step."""
    mock_all["current_branch"].return_value = "1.1.x"
    mock_all["questionary_confirm"].return_value.ask.side_effect = [
        True,  # Use suggested version
        True,  # Accept changelog block
        True,  # Finished editing
        False,  # Decline porting
    ]
    run_release()
    mock_gh = mock_all["GitHub"].return_value
    assert mock_gh.create_pr.call_count == 1
    mock_all["remote_branch_exists"].assert_called_with("1.1.x")


def test_check_prerequisites_config_load_error(mocker):
    """Tests the FileNotFoundError when loading config."""
    mocker.patch("openwisp_utils.releaser.release.shutil.which", return_value=True)
    mocker.patch("os.environ.get", return_value="fake-token")
    mocker.patch(
        "openwisp_utils.releaser.release.load_config", side_effect=FileNotFoundError
    )
    with pytest.raises(SystemExit):
        check_prerequisites()


def test_check_prerequisites_github_permission_error(mocker):
    """Tests when the GitHub token does not have PR creation permissions."""
    mocker.patch("openwisp_utils.releaser.release.shutil.which", return_value=True)
    mocker.patch("os.environ.get", return_value="fake-token")
    mocker.patch(
        "openwisp_utils.releaser.release.load_config",
        return_value={"repo": "owner/repo"},
    )
    mock_gh = MagicMock()
    mock_gh.check_pr_creation_permission.return_value = (
        False,
        "Permission denied.",
    )
    mocker.patch("openwisp_utils.releaser.release.GitHub", return_value=mock_gh)
    with pytest.raises(SystemExit):
        check_prerequisites()


def test_check_prerequisites_success(mocker):
    """Tests the successful execution path of `check_prerequisites`."""
    mocker.patch("openwisp_utils.releaser.release.shutil.which", return_value=True)
    mocker.patch("os.environ.get", return_value="fake-token")
    mocker.patch(
        "openwisp_utils.releaser.release.load_config",
        return_value={"repo": "owner/repo"},
    )
    mock_gh = MagicMock()
    mock_gh.check_pr_creation_permission.return_value = (
        True,
        "Permissions verified.",
    )
    mocker.patch("openwisp_utils.releaser.release.GitHub", return_value=mock_gh)
    config, gh = check_prerequisites()
    assert config is not None and gh is not None


def test_main_flow_pr_merge_wait(mock_all):
    """Tests the `while` loop that waits for a PR to be merged."""
    mock_gh_instance = mock_all["GitHub"].return_value
    mock_gh_instance.merged_commit.side_effect = [None, "merge-commit"]
    run_release()
    mock_all["time"].assert_called_once_with(20)
    assert mock_gh_instance.merged_commit.call_count == 2


@patch("openwisp_utils.releaser.release.update_changelog_file")
@patch("openwisp_utils.releaser.release.format_file_with_docstrfmt")
@patch("openwisp_utils.releaser.release.branch_exists")
@patch("openwisp_utils.releaser.release.questionary")
def test_port_changelog_to_main_flow(
    mock_questionary,
    mock_branch_exists,
    mock_format_file,
    mock_update_changelog,
    mock_checkout,
):
    """Tests the changelog porting process for RST files."""
    mock_gh = MagicMock()
    mock_gh.find_pr.return_value = None
    mock_config_rst = {"changelog_path": "CHANGES.rst"}
    # Both branches exist: user is asked
    mock_branch_exists.return_value = True
    mock_questionary.select.return_value.ask.return_value = "main"
    port_changelog_to_main(mock_gh, mock_config_rst, "1.1.1", "- fix", "1.1.x")
    mock_gh.create_pr.assert_called_once()
    mock_format_file.assert_called_once_with("CHANGES.rst", interactive=False)


@patch("openwisp_utils.releaser.release.update_changelog_file")
@patch("openwisp_utils.releaser.release.format_file_with_docstrfmt")
@patch("openwisp_utils.releaser.release.branch_exists")
def test_port_changelog_only_master_exists(
    mock_branch_exists, mock_format_file, mock_update_changelog, mock_checkout
):
    """`master` is auto-selected when `main` does not exist locally."""
    mock_gh = MagicMock()
    mock_gh.find_pr.return_value = None
    mock_config = {"changelog_path": "CHANGES.rst"}
    # Simulate: main=False, master=True
    mock_branch_exists.side_effect = lambda name: name == "master"
    port_changelog_to_main(mock_gh, mock_config, "1.1.1", "- fix", "1.1.x")
    mock_gh.create_pr.assert_called_once()
    # Verify PR was opened against master
    assert mock_gh.create_pr.call_args[0][1] == "master"


@patch("openwisp_utils.releaser.release.update_changelog_file")
@patch("openwisp_utils.releaser.release.format_file_with_docstrfmt")
@patch("openwisp_utils.releaser.release.branch_exists")
def test_port_changelog_only_main_exists(
    mock_branch_exists, mock_format_file, mock_update_changelog, mock_checkout
):
    """`main` is auto-selected when it exists and `master` does not."""
    mock_gh = MagicMock()
    mock_gh.find_pr.return_value = None
    mock_config = {"changelog_path": "CHANGES.rst"}
    # Simulate: main=True, master=False
    mock_branch_exists.side_effect = lambda name: name == "main"
    port_changelog_to_main(mock_gh, mock_config, "1.1.1", "- fix", "1.1.x")
    mock_gh.create_pr.assert_called_once()
    # Verify PR was opened against main
    assert mock_gh.create_pr.call_args[0][1] == "main"


@patch("openwisp_utils.releaser.release.update_changelog_file")
@patch("openwisp_utils.releaser.release.format_file_with_docstrfmt")
@patch("openwisp_utils.releaser.release.branch_exists")
@patch("openwisp_utils.releaser.release.questionary")
def test_port_changelog_both_branches_prompts_user(
    mock_questionary,
    mock_branch_exists,
    mock_format_file,
    mock_update_changelog,
    mock_checkout,
):
    """User is prompted to choose when both `main` and `master` exist."""
    mock_gh = MagicMock()
    mock_gh.find_pr.return_value = None
    mock_config = {"changelog_path": "CHANGES.rst"}
    # Both branches exist
    mock_branch_exists.return_value = True
    mock_questionary.select.return_value.ask.return_value = "master"
    port_changelog_to_main(mock_gh, mock_config, "1.1.1", "- fix", "1.1.x")
    mock_questionary.select.assert_called_once()
    mock_gh.create_pr.assert_called_once()
    assert mock_gh.create_pr.call_args[0][1] == "master"


@patch("openwisp_utils.releaser.release.update_changelog_file")
@patch("openwisp_utils.releaser.release.format_file_with_docstrfmt")
@patch("openwisp_utils.releaser.release.branch_exists")
def test_port_changelog_neither_branch_exists(
    mock_branch_exists, mock_format_file, mock_update_changelog, mock_checkout
):
    """Porting is skipped with a message if neither branch exists."""
    mock_gh = MagicMock()
    mock_config = {"changelog_path": "CHANGES.rst"}
    # Neither exists
    mock_branch_exists.return_value = False
    port_changelog_to_main(mock_gh, mock_config, "1.1.1", "- fix", "1.1.x")
    # Verify no PR was created
    mock_gh.create_pr.assert_not_called()
    # Verify no file update was attempted
    mock_update_changelog.assert_not_called()


@patch("openwisp_utils.releaser.release.update_changelog_file")
@patch("openwisp_utils.releaser.release.format_file_with_docstrfmt")
@patch("openwisp_utils.releaser.release.branch_exists")
@patch("openwisp_utils.releaser.release.questionary")
def test_port_changelog_cancelled(
    mock_questionary,
    mock_branch_exists,
    mock_format_file,
    mock_update_changelog,
    mock_checkout,
):
    """Porting is cancelled if user doesn't select a branch."""
    mock_gh = MagicMock()
    mock_config = {"changelog_path": "CHANGES.rst"}
    # Both exist to trigger prompt
    mock_branch_exists.return_value = True
    # User cancels (Ctrl+C or Esc)
    mock_questionary.select.return_value.ask.return_value = None
    with pytest.raises(KeyboardInterrupt):
        port_changelog_to_main(mock_gh, mock_config, "1.1.1", "- fix", "1.1.x")
    # Verify no PR was created
    mock_gh.create_pr.assert_not_called()


def test_main_bugfix_flow_with_porting(mock_all, mocker):
    """Tests the main release flow for a bugfix, including accepting the changelog port."""
    mock_all["current_branch"].return_value = "1.1.x"
    mock_all["questionary_confirm"].return_value.ask.return_value = True
    mock_porting_func = mocker.patch(
        "openwisp_utils.releaser.release.port_changelog_to_main"
    )
    run_release()
    mock_porting_func.assert_called_once()


def test_main_flow_no_version_prefix_style(mock_all):
    """Tests the release flow for a changelog that does NOT use the 'Version ' prefix."""
    # Config where the "Version" prefix is not used
    mock_config, _ = mock_all["check_prerequisites"].return_value
    mock_config["changelog_uses_version_prefix"] = False

    run_release()

    # Check that the block written to the file does NOT have the "Version" prefix
    update_call_args = mock_all["update_changelog"].call_args[0]
    written_block = update_call_args[1]
    assert written_block.startswith("1.3.0")
    assert not written_block.startswith("Version 1.3.0")

    # Check that the user is shown the FULL block for approval
    full_print_output = "".join(str(call) for call in mock_all["print"].call_args_list)
    assert "The following block will be added to the changelog" in full_print_output
    # Verify the header shown to the user is also in the correct style
    assert "1.3.0 [2025-08-11]" in full_print_output
    assert "Version 1.3.0" not in full_print_output


def test_main_flow_skip_pr_creation(mock_all):
    """Tests the flow where user skips PR creation."""
    mock_gh = mock_all["GitHub"].return_value
    mock_gh.create_pr.side_effect = SkipSignal
    mock_gh.find_pr.side_effect = [None, "http://pr.url/1"]

    run_release()

    # Ensure the user is prompted to complete the step manually
    mock_all["questionary_confirm"].assert_any_call(
        "Press Enter when you have created the PR manually."
    )
    # The rest of the flow should continue, so release creation should be attempted
    mock_gh.create_release.assert_called_once()


def test_main_flow_skip_release_creation(mock_all):
    """Tests the flow where user skips GitHub release creation."""
    mock_gh = mock_all["GitHub"].return_value
    mock_gh.create_release.side_effect = SkipSignal
    mock_gh.find_release.side_effect = [None, "http://release.url/1"]

    run_release()

    mock_gh.create_pr.assert_called_once()
    mock_all["questionary_confirm"].assert_any_call(
        "Press Enter when you have created the release manually."
    )


@patch("openwisp_utils.releaser.release.branch_exists")
def test_port_changelog_to_main_flow_markdown(mock_branch_exists, mock_all):
    """Tests the changelog porting process for a Markdown file."""
    mock_gh = MagicMock()
    mock_config_md = {"changelog_path": "CHANGES.md"}
    mock_branch_exists.return_value = True
    mock_all["questionary_select"].return_value.ask.return_value = "main"

    with patch("openwisp_utils.releaser.release.update_changelog_file") as mock_update:
        port_changelog_to_main(mock_gh, mock_config_md, "1.1.1", "- fix", "1.1.x")
        # Check that the header for markdown is correctly formatted
        called_with_content = mock_update.call_args[0][1]
        assert "## Version 1.1.1" in called_with_content


@patch("openwisp_utils.releaser.release.branch_exists")
def test_port_changelog_skip_pr_creation(mock_branch_exists, mock_all):
    """Tests skipping PR creation during changelog porting."""
    mock_gh = MagicMock()
    mock_gh.create_pr.side_effect = SkipSignal
    mock_gh.find_pr.side_effect = [None, "http://pr.url/1"]
    mock_config = {"changelog_path": "CHANGES.rst"}
    mock_branch_exists.return_value = True
    mock_all["questionary_select"].return_value.ask.return_value = "main"

    with patch("openwisp_utils.releaser.release.update_changelog_file"):
        port_changelog_to_main(mock_gh, mock_config, "1.1.1", "- fix", "1.1.x")
        mock_all["questionary_confirm"].assert_any_call(
            "Press Enter when you have created the PR manually."
        )


@pytest.mark.parametrize(
    (
        "base",
        "protected",
        "changelog",
        "previous",
        "unreleased",
        "version_path",
        "final",
        "alpha",
    ),
    [
        (
            "master",
            False,
            "CHANGES.rst",
            "Changelog\n=========\n\n"
            "Version 1.3.0 [2025-08-11]\n--------------------------\n\n- A feature.\n",
            "Version 1.4.0 [unreleased]\n--------------------------\n\nWork in progress.",
            "example/__init__.py",
            'VERSION = (1, 3, 0, "final")\n',
            'VERSION = (1, 4, 0, "alpha")',
        ),
        (
            "main",
            True,
            "CHANGES.md",
            "# Changelog\n\n## 1.3.0 [2025-08-11]\n\n- A feature.\n",
            "## 1.4.0 [unreleased]\n\nWork in progress.",
            "package.json",
            '{"name": "example", "version": "1.3.0"}\n',
            '"version": "1.4.0-alpha"',
        ),
    ],
    ids=["python-direct-push", "npm-protected-branch"],
)
def test_start_next_alpha(
    project_dir,
    base,
    protected,
    changelog,
    previous,
    unreleased,
    version_path,
    final,
    alpha,
):
    def git(*args):
        return subprocess.run(
            ["git", *args], check=True, capture_output=True, text=True
        ).stdout.strip()

    origin = project_dir / "origin.git"
    git("init", "--bare", str(origin))
    git("init", "-b", base)
    git("config", "user.name", "Releaser Test")
    git("config", "user.email", "releaser@example.com")
    git("config", "commit.gpgsign", "false")
    git("remote", "add", "origin", str(origin))
    version_file = project_dir / version_path
    paths = [changelog, version_path]
    lock = None
    if version_path.endswith(".py"):
        version_file.parent.mkdir()
        (project_dir / "setup.py").write_text(
            'from setuptools import setup\nsetup(name="example")\n'
        )
        paths.append("setup.py")
    else:
        lock = {
            "name": "example",
            "version": "1.3.0",
            "lockfileVersion": 3,
            "packages": {
                "": {"name": "example", "version": "1.3.0"},
                "node_modules/dependency": {"version": "1.3.0"},
            },
        }
        (project_dir / "package-lock.json").write_text(
            json.dumps(lock, indent=2) + "\n"
        )
        paths.append("package-lock.json")
    version_file.write_text(final)
    (project_dir / changelog).write_text(previous)
    git("add", "--", *paths)
    git("commit", "-m", "[release] Version 1.3.0")
    git("tag", "--no-sign", "1.3.0")
    git("push", "origin", base, "1.3.0")
    if protected:
        # Reject only updates to the protected branch, as a Git server would.
        hook = origin / "hooks" / "update"
        hook.write_text(f'#!/bin/sh\ntest "$1" != "refs/heads/{base}"\n')
        hook.chmod(0o755)

    gh = MagicMock()
    gh.find_pr.return_value = None
    gh.create_pr.return_value = "https://github.com/example/example/pull/1"

    @capture_stdout()
    def bump_and_check_output(stdout):
        start_next_alpha(gh, base, "1.3.0", "1.4.0")
        if protected:
            assert gh.create_pr.return_value in stdout.getvalue()
        else:
            assert f"Pushed the alpha bump to '{base}'" in stdout.getvalue()

    bump_and_check_output()
    assert git("branch", "--show-current") == base
    remote_base = git("--git-dir", str(origin), "rev-parse", base)
    if protected:
        source = "chore/bump-version-1.4.0"
        assert remote_base == git("rev-parse", "1.3.0")
        gh.create_pr.assert_called_once_with(
            source,
            base,
            "[bump] Bumped version to 1.4.0 alpha",
            commit=git("rev-parse", source),
        )
    else:
        source = base
        assert remote_base == git("rev-parse", "HEAD")
        gh.create_pr.assert_not_called()
    assert git("rev-parse", f"{source}^") == git("rev-parse", "1.3.0")
    expected_paths = {changelog, version_path}
    if lock:
        expected_paths.add("package-lock.json")
        lock["version"] = lock["packages"][""]["version"] = "1.4.0-alpha"
        assert (
            json.loads(
                git("--git-dir", str(origin), "show", f"{source}:package-lock.json")
            )
            == lock
        )
    assert (
        set(git("diff", "--name-only", "1.3.0", source).splitlines()) == expected_paths
    )
    assert alpha in git("--git-dir", str(origin), "show", f"{source}:{version_path}")
    new_changelog = git("--git-dir", str(origin), "show", f"{source}:{changelog}")
    assert unreleased in new_changelog
    assert new_changelog.index("[unreleased]") < new_changelog.index(
        "1.3.0 [2025-08-11]"
    )
    assert "- A feature." in new_changelog


def test_feature_flow_prompts_for_alpha_after_publishing(
    mock_all, mocker, mock_checkout
):
    config, gh = mock_all["check_prerequisites"].return_value
    config["package_type"] = "python"
    gh.create_release.return_value = (
        "https://github.com/example/example/releases/tag/1.3.0"
    )
    start_next_alpha = mocker.patch("openwisp_utils.releaser.release.start_next_alpha")
    calls = MagicMock()
    calls.attach_mock(gh.create_release, "create_release")
    calls.attach_mock(start_next_alpha, "start_next_alpha")
    run_release()
    start_next_alpha.assert_called_once_with(
        gh, "main", "1.3.0", "1.4.0", checkout=mock_checkout
    )
    assert [entry[0] for entry in calls.mock_calls] == [
        "create_release",
        "start_next_alpha",
    ]


@patch("openwisp_utils.releaser.bump.subprocess.run")
def test_alpha_does_not_fall_back_on_a_non_fast_forward_push(mock_run):
    mock_run.return_value = subprocess.CompletedProcess(
        args=["git", "push"],
        returncode=1,
        stdout="!\tHEAD:refs/heads/master\t[rejected] (fetch first)\n",
        stderr="error: failed to push some refs",
    )
    with pytest.raises(subprocess.CalledProcessError):
        _push_alpha_to_base("master", "base-tip", "alpha-commit")


def test_release_stops_when_reviewed_rst_notes_cannot_be_read(mock_all):
    mock_all["get_release_block_from_file"].return_value = None
    _, github = mock_all["check_prerequisites"].return_value
    with pytest.raises(RuntimeError, match="Could not find the reviewed RST heading"):
        run_release()
    github.create_pr.assert_not_called()
    github.create_release.assert_not_called()


@pytest.mark.parametrize("path_key", ["changelog_path", "version_path"])
def test_alpha_rejects_symlinked_paths_before_editing(
    project_dir, mocker, mock_checkout, path_key
):
    from openwisp_utils.releaser.recovery import ReleaseCheckout

    paths = {"changelog_path": "CHANGES.md", "version_path": "package.json"}
    target = project_dir / "other-file"
    target.write_text('{"version": "1.3.0"}')
    for key, name in paths.items():
        path = project_dir / name
        if key == path_key:
            path.symlink_to(target.name)
        else:
            path.write_text('{"version": "1.3.0"}')
    subprocess.run(["git", "init", "-q"], check=True)
    subprocess.run(["git", "add", "--", *paths.values()], check=True)
    mock_checkout.tracked_file.side_effect = ReleaseCheckout.tracked_file
    update_changelog = mocker.patch(
        "openwisp_utils.releaser.bump.start_unreleased_section",
        side_effect=AssertionError("The changelog writer must not run"),
    )
    update_version = mocker.patch("openwisp_utils.releaser.bump.bump_version_files")
    real_open = open

    def guarded_open(path, *args, **kwargs):
        assert str(path) not in (
            paths[path_key],
            str(project_dir / paths[path_key]),
        ), "Configuration opened the symlink"
        return real_open(path, *args, **kwargs)

    with patch("builtins.open", side_effect=guarded_open):
        with pytest.raises(
            RuntimeError, match="must be a regular file inside the checkout"
        ):
            start_next_alpha(
                MagicMock(), "main", "1.3.0", "1.4.0", checkout=mock_checkout
            )
    update_changelog.assert_not_called()
    update_version.assert_not_called()


def test_missing_tag_after_lookup_does_not_publish(mock_all):
    gh = mock_all["GitHub"].return_value

    def lookup(*args):
        gh.tag_object.return_value = None
        return None

    gh.find_release.side_effect = lookup
    with pytest.raises(RuntimeError, match="Tag .* changed"):
        run_release()
    gh.create_release.assert_not_called()


@pytest.mark.parametrize("tag", [None, SkipSignal])
def test_manual_release_requires_verified_tag(mock_all, tag):
    gh = mock_all["GitHub"].return_value
    gh.create_release.side_effect = SkipSignal
    gh.find_release.side_effect = [None, "http://release.url/1"]
    gh.tag_object.side_effect = ["tag-object", tag]
    with pytest.raises((RuntimeError, SkipSignal)):
        run_release()
