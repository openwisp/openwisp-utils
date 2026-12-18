import logging
import os
import re
import shutil
import subprocess
import tempfile
from unittest.mock import MagicMock, call, mock_open, patch

import pytest
from docutils import nodes
from docutils.core import publish_doctree
from openwisp_utils.releaser.changelog import (
    _get_latest_feature_release_tag,
    _get_stable_branch_ref,
    find_cliff_config,
    format_rst_block,
    get_backported_commits,
    get_release_block_from_file,
    process_changelog,
    run_git_cliff,
    start_unreleased_section,
)
from openwisp_utils.releaser.config import detect_changelog_style
from openwisp_utils.releaser.release import main as run_release
from openwisp_utils.releaser.release import update_changelog_file
from openwisp_utils.releaser.utils import _call_docstrfmt
from openwisp_utils.tests import capture_stderr


def find_changelog_test_cases():
    # Scans the samples directory to find matching pairs of commit
    # and changelog files to be used as test cases
    SAMPLES_DIR = "openwisp_utils/releaser/tests/samples"
    COMMIT_SAMPLES_DIR = os.path.join(SAMPLES_DIR, "commits")
    CHANGELOG_SAMPLES_DIR = os.path.join(SAMPLES_DIR, "changelogs")

    test_cases = []

    if not os.path.isdir(COMMIT_SAMPLES_DIR):
        return []

    for commit_filename in os.listdir(COMMIT_SAMPLES_DIR):
        if not commit_filename.endswith(".txt"):
            continue

        base_name = os.path.splitext(commit_filename)[0]
        changelog_filename = f"{base_name}.rst"

        commit_filepath = os.path.join(COMMIT_SAMPLES_DIR, commit_filename)
        changelog_filepath = os.path.join(CHANGELOG_SAMPLES_DIR, changelog_filename)

        if os.path.exists(changelog_filepath):
            # The 'id' gives a nice name to the test case when it runs
            test_cases.append(
                pytest.param(commit_filepath, changelog_filepath, id=base_name)
            )

    return test_cases


@pytest.fixture(autouse=True)
def enable_changelog_logger():
    # importing commitizen configures logging with disable_existing_loggers=True
    logger = logging.getLogger("openwisp_utils.releaser.changelog")
    was_disabled = logger.disabled
    logger.disabled = False
    yield
    logger.disabled = was_disabled


@pytest.fixture
def git_repo():
    # Sets up a temporary directory with a clean Git repository
    # and copies the cliff.toml file into it. It changes the current
    # working directory to the temp directory and cleans up everything
    # after the test is done.
    original_dir = os.getcwd()
    test_dir = tempfile.mkdtemp()

    # Copy the cliff.toml to the test directory
    cliff_toml_path = os.path.join(original_dir, "cliff.toml")
    if os.path.exists(cliff_toml_path):
        shutil.copy(cliff_toml_path, test_dir)

    os.chdir(test_dir)

    # Initialize Git repository
    subprocess.run(
        ["git", "init", "--initial-branch=main"], check=True, capture_output=True
    )
    subprocess.run(["git", "config", "user.name", "Test User"], check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "config", "commit.gpgSign", "false"], check=True)
    subprocess.run(["git", "config", "tag.gpgSign", "false"], check=True)

    # Yield control to the test function
    yield original_dir

    # Teardown: clean up after the test
    os.chdir(original_dir)
    shutil.rmtree(test_dir)


def _run_git_cliff_with_expected_warning(version=None):
    raw_changelog = None

    @capture_stderr()
    def _run(captured_error):
        nonlocal raw_changelog
        raw_changelog = run_git_cliff(version=version)
        assert captured_error.getvalue().startswith("Warning: Failed to pull tags:")

    _run()
    return raw_changelog


@pytest.mark.parametrize(
    "commit_file, expected_changelog_file", find_changelog_test_cases()
)
def test_changelog_generation(git_repo, commit_file, expected_changelog_file):
    """Tests changelog generation for all discovered sample files"""
    original_dir = git_repo
    commit_count = 0

    # Helper to create a file and commit it
    def _git_commit(message):
        nonlocal commit_count
        with open(f"file_{commit_count}.txt", "w") as f:
            f.write(f"This is file number {commit_count}")
        subprocess.run(["git", "add", "."], check=True, capture_output=True)
        subprocess.run(
            ["git", "commit", "--file=-"],
            input=message.encode("utf-8"),
            check=True,
            capture_output=True,
        )
        commit_count += 1

    # Construct full paths to sample files from the original directory
    commit_file_path = os.path.join(original_dir, commit_file)
    expected_changelog_path = os.path.join(original_dir, expected_changelog_file)

    # Create commits from the provided sample file
    with open(commit_file_path, "r") as f:
        content = f.read()

    commit_messages = re.split(r"\n=======================================\n", content)
    commit_messages = [msg.strip() for msg in commit_messages if msg.strip()]

    for message in commit_messages:
        if message:
            _git_commit(message)

    # Read the expected output from the sample file
    with open(expected_changelog_path, "r") as f:
        expected_output = f.read().strip()

    # Generate the changelog and get the actual output
    raw_changelog = _run_git_cliff_with_expected_warning()
    processed_changelog = process_changelog(raw_changelog)
    processed_changelog = "Changelog\n=========\n\n" + processed_changelog
    actual_output = format_rst_block(processed_changelog)

    assert actual_output == expected_output


def _generate_changelog_for_messages(git_repo, messages):
    commit_count = 0
    for message in messages:
        with open(f"file_{commit_count}.txt", "w") as f:
            f.write(f"This is file number {commit_count}")
        subprocess.run(["git", "add", "."], check=True, capture_output=True)
        subprocess.run(
            ["git", "commit", "--file=-"],
            input=message.encode("utf-8"),
            check=True,
            capture_output=True,
        )
        commit_count += 1
    raw_changelog = _run_git_cliff_with_expected_warning()
    processed_changelog = process_changelog(raw_changelog)
    processed_changelog = "Changelog\n=========\n\n" + processed_changelog
    return format_rst_block(processed_changelog)


def test_changelog_generation_includes_commit_body_without_git_trailers(git_repo):
    commit_message = """[fix] Fixed admin subnet export multitenancy security issue

Before this patch, if a specific subnet ID was known,
any staff user with permissions to operate on subnet
objects was allowed to export the subnet contents,
regardless of whether they managed the organization
of the subnet or not. This patch fixes it.

(cherry picked from commit a4b272461bfa7a1762baf0b1fd76b4f5b681586b)
Signed-off-by: Test User <test@example.com>
Co-authored-by: Test User <test@example.com>
"""
    actual_output = _generate_changelog_for_messages(git_repo, [commit_message])
    assert "- Fixed admin subnet export multitenancy security issue" in actual_output
    assert "Before this patch" in actual_output
    assert "specific subnet ID was known" in actual_output
    assert "staff user" in actual_output
    assert "permissions" in actual_output
    assert "operate on subnet" in actual_output
    assert "regardless of whether they managed the organization" in actual_output
    assert "This patch fixes it." in actual_output
    assert "cherry picked from commit" not in actual_output
    assert "Signed-off-by:" not in actual_output
    assert "Co-authored-by:" not in actual_output


def test_changelog_generation_for_old_stable_branch_uses_latest_branch_tag(git_repo):
    """Tests that releases on old stable branches exclude prior stable releases."""

    def _git_commit(message):
        filename = f"{message.replace(' ', '_')}.txt"
        with open(filename, "w") as f:
            f.write(message)
        subprocess.run(["git", "add", filename], check=True, capture_output=True)
        subprocess.run(
            ["git", "commit", "-m", message], check=True, capture_output=True
        )

    _git_commit("[fix] Fixed initial 1.2 release")
    subprocess.run(["git", "tag", "1.2.0"], check=True, capture_output=True)
    subprocess.run(["git", "branch", "1.2"], check=True, capture_output=True)
    _git_commit("[fix] Fixed 1.3 release")
    subprocess.run(["git", "tag", "1.3.0"], check=True, capture_output=True)
    subprocess.run(["git", "checkout", "1.2"], check=True, capture_output=True)
    _git_commit("[fix] Fixed 1.2.1 release")
    subprocess.run(["git", "tag", "1.2.1"], check=True, capture_output=True)
    _git_commit("[fix] Fixed 1.2.2 release")
    subprocess.run(["git", "tag", "1.2.2"], check=True, capture_output=True)
    _git_commit("[fix] Fixed expected 1.2.3 release")
    raw_changelog = _run_git_cliff_with_expected_warning(version="1.2.3")
    assert "Fixed expected 1.2.3 release" in raw_changelog
    assert (
        "Fixed 1.2.2 release" not in raw_changelog
    ), "The changelog must include only commits newer than the latest 1.2 tag."
    assert (
        "Fixed 1.2.1 release" not in raw_changelog
    ), "The changelog must include only commits newer than the latest 1.2 tag."


def test_changelog_generation_excludes_dependabot_metadata_block(git_repo):
    commit_message = """[deps] Update django-reversion requirement from <5.2 to >=5.1,<6.1

Updates the requirements on [django-reversion](https://github.com/etianen/django-reversion)
to permit the latest version.
- [Release notes](https://github.com/etianen/django-reversion/releases)
- [Changelog](https://github.com/etianen/django-reversion/blob/master/CHANGELOG.rst)
- [Commits](https://github.com/etianen/django-reversion/compare/v5.1.0...v6.0.0)

---
updated-dependencies:
- dependency-name: django-reversion
  dependency-type: direct:production
...

Signed-off-by: dependabot[bot] <support@github.com>
Co-authored-by: dependabot[bot] <49699333+dependabot[bot]@users.noreply.github.com>
"""
    actual_output = _generate_changelog_for_messages(git_repo, [commit_message])
    assert "- Bumped ``django-reversion<6.1``" in actual_output
    assert "Updates the requirements on" in actual_output
    assert "`django-reversion" in actual_output
    assert "<https://github.com/etianen/django-reversion>`__" in actual_output
    assert "`Release notes" in actual_output
    assert "<https://github.com/etianen/django-reversion/releases>`__" in actual_output
    assert "`Changelog" in actual_output
    assert (
        "<https://github.com/etianen/django-reversion/blob/master/CHANGELOG.rst>`__"
        in actual_output
    )
    assert "`Commits" in actual_output
    assert (
        "<https://github.com/etianen/django-reversion/compare/v5.1.0...v6.0.0>`__"
        in actual_output
    )
    assert (
        "[django-reversion](https://github.com/etianen/django-reversion)"
        not in actual_output
    )
    assert "[Release notes]" not in actual_output
    assert "[Changelog]" not in actual_output
    assert "[Commits]" not in actual_output
    assert "django-reversion" in actual_output
    assert "https://github.com/etianen/django-reversion/releases" in actual_output
    assert (
        "https://github.com/etianen/django-reversion/blob/master/CHANGELOG.rst"
        in actual_output
    )
    assert (
        "https://github.com/etianen/django-reversion/compare/v5.1.0...v6.0.0"
        in actual_output
    )
    assert "\n---\n" not in actual_output
    assert "updated-dependencies:" not in actual_output
    assert "dependency-name:" not in actual_output
    assert "dependency-type:" not in actual_output
    assert "\n...\n" not in actual_output
    assert "Signed-off-by:" not in actual_output
    assert "Co-authored-by:" not in actual_output


def test_changelog_generation_preserves_body_before_dependabot_metadata(git_repo):
    normal_commit_message = """[change] Changed changelog formatting

This body contains a horizontal rule.
---
This body content must be preserved.
"""
    dependabot_commit_message = """[deps] Update django-reversion requirement from <5.2 to >=5.1,<6.1

---
updated-dependencies:
- dependency-name: django-reversion
...
"""
    actual_output = _generate_changelog_for_messages(
        git_repo, [normal_commit_message, dependabot_commit_message]
    )
    assert "This body contains a horizontal rule." in actual_output
    assert "This body content must be" in actual_output


@pytest.mark.parametrize(
    "keyword",
    (
        "Close",
        "Closes",
        "Closed",
        "Fix",
        "Fixes",
        "Fixed",
        "Resolve",
        "Resolves",
        "Resolved",
        "Related to",
    ),
)
def test_process_changelog_excludes_issue_reference_trailers(keyword):
    changelog_text = f"""Changes
~~~~~~~
- Changed changelog formatting `#123 <https://github.com/#REPO#/issues/123>`_

OW_CHANGELOG_BODY:{keyword} `#123 <https://github.com/#REPO#/issues/123>`_
"""
    processed_text = process_changelog(changelog_text)
    assert f"{keyword} `#123" not in processed_text


def test_process_changelog_strips_backport_markers():
    # extra white-space is intentional
    changelog_text = """Changes
~~~~~~~
- Changed changelog formatting [backport 1.2]
- [backport 1.2.3]

OW_CHANGELOG_BODY:Applied the fix [backport 1.2.3.4]
OW_CHANGELOG_BODY:  [backport 1.2.3.4]""" + "  \n"
    processed_text = process_changelog(changelog_text)
    assert "[backport" not in processed_text
    assert "-" not in processed_text.splitlines()
    assert "- Changed changelog formatting" in processed_text
    assert "  Applied the fix" in processed_text


def test_process_changelog_preserves_markdown_links_for_markdown_output():
    changelog_text = """Dependencies
++++++++++++
- Update django-reversion requirement from <5.2 to >=5.1,<6.1

OW_CHANGELOG_BODY:Updates the requirements on [django-reversion](https://github.com/etianen/django-reversion)
OW_CHANGELOG_BODY:to permit the latest version.
OW_CHANGELOG_BODY:- [Release notes](https://github.com/etianen/django-reversion/releases)
OW_CHANGELOG_BODY:- [Changelog](https://github.com/etianen/django-reversion/blob/master/CHANGELOG.rst)
OW_CHANGELOG_BODY:- [Commits](https://github.com/etianen/django-reversion/compare/v5.1.0...v6.0.0)
"""
    processed_text = process_changelog(changelog_text, changelog_format="md")
    assert (
        "[django-reversion](https://github.com/etianen/django-reversion)"
        in processed_text
    )
    assert (
        "[Release notes](https://github.com/etianen/django-reversion/releases)"
        in processed_text
    )
    assert (
        "[Changelog](https://github.com/etianen/django-reversion/blob/master/CHANGELOG.rst)"
        in processed_text
    )
    assert (
        "[Commits](https://github.com/etianen/django-reversion/compare/v5.1.0...v6.0.0)"
        in processed_text
    )
    assert (
        "`Release notes <https://github.com/etianen/django-reversion/releases>`__"
        not in processed_text
    )


@patch("openwisp_utils.releaser.changelog.find_cliff_config", return_value=None)
def test_run_git_cliff_no_config(mock_find_config):
    with pytest.raises(SystemExit):
        run_git_cliff()


@patch("openwisp_utils.releaser.changelog.get_backported_commits", return_value=[])
@patch("openwisp_utils.releaser.changelog.find_cliff_config", return_value="path")
@patch("subprocess.run")
def test_run_git_cliff_file_not_found(
    mock_run, mock_find_config, mock_get_backported_commits
):
    # First call (git pull --tags) succeeds, second call (git cliff) raises FileNotFoundError
    mock_run.side_effect = [
        subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr=""),
        FileNotFoundError,
    ]
    with pytest.raises(SystemExit):
        run_git_cliff()


@patch("openwisp_utils.releaser.changelog.get_backported_commits", return_value=[])
@patch("openwisp_utils.releaser.changelog.find_cliff_config", return_value="path")
@patch("subprocess.run", side_effect=subprocess.CalledProcessError(1, "cmd"))
def test_run_git_cliff_called_process_error(
    mock_run, mock_find_config, mock_get_backported_commits
):
    with pytest.raises(SystemExit):
        run_git_cliff()


@patch("openwisp_utils.releaser.changelog.questionary.confirm")
@patch("openwisp_utils.releaser.changelog.subprocess.run")
def test_format_rst_block_failure_user_continues(mock_subprocess, mock_questionary):
    """Tests that if formatting fails, the user can choose to continue with the unformatted content."""
    # Simulate user choosing to continue
    mock_questionary.return_value.ask.return_value = True
    # Simulate a docstrfmt failure
    mock_subprocess.side_effect = subprocess.CalledProcessError(
        1, "docstrfmt", stderr="Syntax error on line 5."
    )
    original_content = "* a list"

    result = format_rst_block(original_content)

    # The function should return the original, unformatted content
    assert result == original_content
    # The user should have been prompted
    mock_questionary.assert_called_once()


@patch("openwisp_utils.releaser.changelog.questionary.confirm")
@patch("openwisp_utils.releaser.changelog.subprocess.run")
def test_format_rst_block_failure_user_aborts(mock_subprocess, mock_questionary):
    """Tests that if formatting fails, the user can choose to abort the release process."""
    # Simulate user choosing to abort
    mock_questionary.return_value.ask.return_value = False
    # Simulate a docstrfmt failure
    mock_subprocess.side_effect = subprocess.CalledProcessError(
        1, "docstrfmt", stderr="Syntax error on line 5."
    )

    with pytest.raises(SystemExit):
        format_rst_block("* a list")

    # The user should have been prompted
    mock_questionary.assert_called_once()


@patch(
    "builtins.open",
    new_callable=mock_open,
    read_data="""
Changelog
=========

Version 1.2.0 [Unreleased]
--------------------------
- In progress.

Version 1.1.0
-------------
- A feature.
""",
)
def test_get_release_block_with_prefix(mock_file):
    """Test extracting a release block when 'Version ' prefix is used."""
    mock_config = {
        "changelog_path": "CHANGES.rst",
        "changelog_uses_version_prefix": True,
    }
    expected_block = "Version 1.1.0\n-------------\n- A feature."
    result = get_release_block_from_file(mock_config, "1.1.0")
    assert result == expected_block


@patch(
    "builtins.open",
    new_callable=mock_open,
    read_data="""
Changelog
=========

1.2.0 [Unreleased]
------------------
- In progress.

1.1.0
-----
- A feature.
""",
)
def test_get_release_block_without_prefix(mock_file):
    """Test extracting a release block when 'Version ' prefix is NOT used."""
    mock_config = {
        "changelog_path": "CHANGES.rst",
        "changelog_uses_version_prefix": False,
    }
    expected_block = "1.1.0\n-----\n- A feature."
    result = get_release_block_from_file(mock_config, "1.1.0")
    assert result == expected_block


SAMPLE_CHANGELOG = """Changelog
=========

Version 1.2.0 [Unreleased]
--------------------------

Work in progress.

Version 1.1.2 [2025-06-18]
--------------------------

- A previous fix.
"""

NEW_RELEASE_BLOCK = """Version 1.1.3 [2025-08-11]
--------------------------

Bugfixes
~~~~~~~~

- A critical bugfix.
"""


def test_update_changelog_bugfix_port_flow(tmp_path):
    """Test that a ported bugfix release inserts content correctly."""
    path = tmp_path / "CHANGES.rst"
    path.write_text(SAMPLE_CHANGELOG)
    update_changelog_file(str(path), NEW_RELEASE_BLOCK, is_port=True)
    written_content = path.read_text()
    assert NEW_RELEASE_BLOCK in written_content
    assert "Version 1.2.0 [Unreleased]" in written_content
    # New block should be after [Unreleased] and before the previous version
    assert written_content.find("Version 1.1.3") > written_content.find(
        "Version 1.2.0 [Unreleased]"
    )
    assert written_content.find("Version 1.1.3") < written_content.find("Version 1.1.2")
    # "Work in progress." text below unreleased header should come before new bugfix block
    assert written_content.find("Work in progress.") < written_content.find(
        "Version 1.1.3"
    )


@pytest.mark.parametrize(
    ("changelog_path", "header", "suffix", "version", "preceding", "following"),
    (
        (
            "CHANGES.rst",
            "Version ",
            "\n--------------------------",
            "1.2.3",
            "1.3.1",
            "1.2.2",
        ),
        ("CHANGES.md", "## Version ", "", "1.2.3", "1.3.1", "1.2.2"),
        (
            "CHANGES.rst",
            "Version ",
            "\n--------------------------",
            "1.4.1",
            "1.4.0 [Unreleased]",
            "1.3.1",
        ),
        (
            "CHANGES.md",
            "## Version ",
            "",
            "1.4.1",
            "1.4.0 [Unreleased]",
            "1.3.1",
        ),
    ),
)
def test_update_changelog_bugfix_port_uses_release_version_order(
    tmp_path, changelog_path, header, suffix, version, preceding, following
):
    """Tests that a ported bugfix is placed with its stable-version series."""
    changelog = f"""Changelog
=========

{header}1.4.0 [Unreleased]{suffix}

Work in progress.

{header}1.3.1 [2026-09-10]{suffix}

- A 1.3 fix.

{header}1.2.2 [2026-09-09]{suffix}

- A 1.2 fix.
"""
    new_block = f"""{header}{version} [2026-09-11]{suffix}

Bugfixes
~~~~~~~~

- Prevented SMS verification bypasses
"""
    path = tmp_path / changelog_path
    path.write_text(changelog)
    update_changelog_file(str(path), new_block, is_port=True)
    written_content = path.read_text()
    assert new_block in written_content
    assert (
        written_content.index(f"{header}{preceding}")
        < written_content.index(f"{header}{version}")
        < written_content.index(f"{header}{following}")
    ), "A ported release must be inserted above its previous stable release."


def test_update_changelog_feature_flow(tmp_path):
    """Test that a feature release REPLACES the unreleased block."""
    feature_release_block = NEW_RELEASE_BLOCK.replace("1.1.3", "1.2.0")
    path = tmp_path / "CHANGES.rst"
    path.write_text(SAMPLE_CHANGELOG)
    update_changelog_file(str(path), feature_release_block, is_port=False)
    written_content = path.read_text()
    assert "Version 1.2.0" in written_content
    assert "Version 1.2.0 [Unreleased]" not in written_content
    assert "Version 1.1.2 [2025-06-18]" in written_content


@patch("openwisp_utils.releaser.changelog.pkg_resources.as_file")
def test_find_cliff_config_generic_exception(mock_as_file):
    """Tests the generic `Exception` block in `find_cliff_config`."""
    mock_as_file.side_effect = Exception("A generic error occurred")
    assert find_cliff_config() is None


@patch("openwisp_utils.releaser.changelog.get_backported_commits", return_value=[])
@patch(
    "openwisp_utils.releaser.changelog.find_cliff_config",
    return_value="path/to/cliff.toml",
)
@patch("openwisp_utils.releaser.changelog.subprocess.run")
def test_run_git_cliff_with_version_tag(
    mock_subprocess_run, mock_find_config, mock_get_backported_commits
):
    """Tests the `--tag` argument extension in `run_git_cliff`."""
    mock_subprocess_run.return_value = subprocess.CompletedProcess(
        args=[], returncode=0, stdout="Changelog content", stderr=""
    )
    run_git_cliff(version="1.0.0")
    executed_cmd = mock_subprocess_run.call_args[0][0]
    assert "--tag" in executed_cmd and "1.0.0" in executed_cmd


@patch("openwisp_utils.releaser.changelog.get_backported_commits", return_value=[])
@patch(
    "openwisp_utils.releaser.changelog.find_cliff_config",
    return_value="path/to/cliff.toml",
)
@patch("openwisp_utils.releaser.changelog.subprocess.run")
def test_run_git_cliff_calls_git_pull_tags(
    mock_subprocess_run, mock_find_config, mock_get_backported_commits
):
    """Tests that `git pull --tags` is executed before running git-cliff."""
    # Mock the subprocess.run to return different results for different calls
    mock_subprocess_run.return_value = subprocess.CompletedProcess(
        args=[], returncode=0, stdout="Changelog content", stderr=""
    )
    run_git_cliff()
    # Verify that subprocess.run was called twice: once for git pull --tags, once for git-cliff
    assert mock_subprocess_run.call_count == 2
    # Check the first call is for git pull --tags
    first_call_args = mock_subprocess_run.call_args_list[0][0][0]
    assert first_call_args == ["git", "pull", "--tags"]
    # Check the second call is for git cliff
    second_call_args = mock_subprocess_run.call_args_list[1][0][0]
    assert (
        "git" in second_call_args
        and "cliff" in second_call_args
        and "--unreleased" in second_call_args
        and "--use-branch-tags" in second_call_args
    )


@patch("openwisp_utils.releaser.changelog.get_backported_commits", return_value=[])
@patch(
    "openwisp_utils.releaser.changelog.find_cliff_config",
    return_value="path/to/cliff.toml",
)
@patch("openwisp_utils.releaser.changelog.subprocess.run")
@patch("builtins.print")
def test_run_git_cliff_git_pull_tags_fails(
    mock_print, mock_subprocess_run, mock_find_config, mock_get_backported_commits
):
    """Tests that `git pull --tags` failure is handled gracefully and git-cliff still runs."""
    # First call (git pull --tags) fails, second call (git cliff) succeeds
    mock_subprocess_run.side_effect = [
        subprocess.CalledProcessError(1, "git pull --tags", stderr="Network error"),
        subprocess.CompletedProcess(
            args=[], returncode=0, stdout="Changelog content", stderr=""
        ),
    ]
    run_git_cliff()
    # Verify that subprocess.run was called twice despite the first failure
    assert mock_subprocess_run.call_count == 2
    # Verify warning message was printed
    mock_print.assert_called_once()
    call_args = mock_print.call_args[0][0]
    assert "Warning: Failed to pull tags:" in call_args
    assert "Network error" in call_args


def _completed_process(returncode=0, stdout=""):
    return subprocess.CompletedProcess(
        args=[], returncode=returncode, stdout=stdout, stderr=""
    )


@pytest.mark.parametrize(
    ("tags", "expected"),
    [
        ("1.1.0\n1.2.0\n2.0.0\n", ("2.0.0", "2.0")),
        ("v1.0.0\nv1.1.0\n", ("v1.1.0", "1.1")),
        ("26.08.0\n26.09.0\n", ("26.09.0", "26.09")),
        ("26.10.0\n26.09.0\n", ("26.10.0", "26.10")),
        ("1.1.0\n1.2.1\n1.2.2\n", ("1.1.0", "1.1")),
        ("1.2.1\n1.2.2\n", (None, None)),
        ("", (None, None)),
    ],
)
@patch("openwisp_utils.releaser.changelog.subprocess.run")
def test_get_latest_feature_release_tag(mock_run, tags, expected):
    mock_run.return_value = _completed_process(stdout=tags)
    assert _get_latest_feature_release_tag() == expected
    mock_run.assert_called_once_with(
        ["git", "tag", "--merged", "HEAD"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )


def test_get_latest_feature_release_tag_tolerates_non_utf8_tag_name():
    raw_tags = b"1.2.0\nbad-\xff-tag\n"

    def run_git(_args, **kwargs):
        return _completed_process(
            stdout=raw_tags.decode(
                kwargs["encoding"], errors=kwargs.get("errors", "strict")
            )
        )

    with patch("openwisp_utils.releaser.changelog.subprocess.run", side_effect=run_git):
        assert _get_latest_feature_release_tag() == ("1.2.0", "1.2")


@patch("openwisp_utils.releaser.changelog.subprocess.run")
@patch("openwisp_utils.releaser.changelog.remote_branch_exists", return_value=True)
@patch("openwisp_utils.releaser.changelog.branch_exists")
def test_get_stable_branch_ref_fetches_and_prefers_remote(
    mock_branch_exists, mock_remote_branch_exists, mock_run
):
    mock_run.side_effect = [
        _completed_process(),
        _completed_process(),
        _completed_process(),
    ]
    assert _get_stable_branch_ref("1.1") == "refs/remotes/origin/1.1"
    mock_remote_branch_exists.assert_called_once_with("1.1")
    mock_branch_exists.assert_not_called()
    assert mock_run.call_args_list == [
        call(
            ["git", "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        ),
        call(
            [
                "git",
                "fetch",
                "--no-tags",
                "origin",
                "+refs/heads/1.1:refs/remotes/origin/1.1",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
            check=True,
        ),
        call(
            ["git", "show-ref", "--verify", "--quiet", "refs/remotes/origin/1.1"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        ),
    ]


@pytest.mark.parametrize(
    ("origin_exists", "local_exists", "expected"),
    [
        (True, True, "refs/heads/1.1"),
        (True, False, None),
        (False, True, "refs/heads/1.1"),
        (False, False, None),
    ],
)
@patch("openwisp_utils.releaser.changelog.subprocess.run")
@patch("openwisp_utils.releaser.changelog.remote_branch_exists", return_value=False)
@patch("openwisp_utils.releaser.changelog.branch_exists")
def test_get_stable_branch_ref_falls_back_to_local(
    mock_branch_exists,
    mock_remote_branch_exists,
    mock_run,
    origin_exists,
    local_exists,
    expected,
):
    mock_branch_exists.return_value = local_exists
    if origin_exists:
        mock_run.side_effect = [_completed_process()]
    else:
        mock_run.side_effect = [
            _completed_process(returncode=1),
            _completed_process(returncode=1),
        ]
    assert _get_stable_branch_ref("1.1") == expected
    if origin_exists:
        mock_remote_branch_exists.assert_called_once_with("1.1")
        assert mock_run.call_count == 1
    else:
        mock_remote_branch_exists.assert_not_called()
        assert mock_run.call_count == 2
    mock_branch_exists.assert_called_once_with("1.1")


@patch("openwisp_utils.releaser.changelog.subprocess.run")
@patch(
    "openwisp_utils.releaser.changelog.remote_branch_exists",
    side_effect=RuntimeError("network down"),
)
@patch("openwisp_utils.releaser.changelog.branch_exists")
def test_get_stable_branch_ref_logs_on_remote_check_error(
    mock_branch_exists, mock_remote_branch_exists, mock_run, caplog
):
    mock_run.side_effect = [
        _completed_process(),
        _completed_process(),
    ]
    with caplog.at_level(logging.WARNING):
        assert _get_stable_branch_ref("1.1") == "refs/remotes/origin/1.1"
    assert len(caplog.records) == 1
    record = caplog.records[0]
    assert record.levelno == logging.WARNING
    assert record.getMessage() == (
        "Warning: Failed to fetch stable branch '1.1': network down"
    )
    mock_branch_exists.assert_not_called()


@pytest.mark.parametrize(
    "error",
    [
        subprocess.CalledProcessError(1, ["git", "fetch"]),
        subprocess.TimeoutExpired(["git", "fetch"], 30),
        RuntimeError("network down"),
    ],
)
@patch("openwisp_utils.releaser.changelog.subprocess.run")
@patch("openwisp_utils.releaser.changelog.remote_branch_exists", return_value=True)
@patch("openwisp_utils.releaser.changelog.branch_exists", return_value=True)
def test_get_stable_branch_ref_logs_on_fetch_error(
    mock_branch_exists, mock_remote_branch_exists, mock_run, error, caplog
):
    mock_run.side_effect = [
        _completed_process(),
        error,
        _completed_process(returncode=1),
    ]
    with caplog.at_level(logging.WARNING):
        assert _get_stable_branch_ref("1.1") == "refs/heads/1.1"
    assert len(caplog.records) == 1
    record = caplog.records[0]
    assert record.levelno == logging.WARNING
    assert record.getMessage().startswith(
        "Warning: Failed to fetch stable branch '1.1':"
    )
    assert str(error) in record.getMessage()
    assert mock_remote_branch_exists.call_args_list == [call("1.1"), call("1.1")]
    mock_branch_exists.assert_called_once_with("1.1")


@patch("openwisp_utils.releaser.changelog.subprocess.run")
@patch(
    "openwisp_utils.releaser.changelog.remote_branch_exists",
    side_effect=[True, False],
)
@patch("openwisp_utils.releaser.changelog.branch_exists", return_value=True)
def test_get_stable_branch_ref_skips_cache_after_fetch_failure_and_deletion(
    mock_branch_exists, mock_remote_branch_exists, mock_run, caplog
):
    mock_run.side_effect = [
        _completed_process(),
        subprocess.CalledProcessError(1, ["git", "fetch"]),
    ]
    with caplog.at_level(logging.WARNING):
        assert _get_stable_branch_ref("1.1") == "refs/heads/1.1"
    assert caplog.records == []
    assert mock_remote_branch_exists.call_args_list == [call("1.1"), call("1.1")]
    assert mock_run.call_count == 2
    mock_branch_exists.assert_called_once_with("1.1")


@patch("openwisp_utils.releaser.changelog.subprocess.run")
@patch(
    "openwisp_utils.releaser.changelog.remote_branch_exists",
    side_effect=[True, RuntimeError("network down")],
)
@patch("openwisp_utils.releaser.changelog.branch_exists")
def test_get_stable_branch_ref_logs_when_fetch_recheck_fails(
    mock_branch_exists, mock_remote_branch_exists, mock_run, caplog
):
    error = subprocess.CalledProcessError(1, ["git", "fetch"])
    mock_run.side_effect = [
        _completed_process(),
        error,
        _completed_process(),
    ]
    with caplog.at_level(logging.WARNING):
        assert _get_stable_branch_ref("1.1") == "refs/remotes/origin/1.1"
    assert len(caplog.records) == 1
    record = caplog.records[0]
    assert record.levelno == logging.WARNING
    assert record.getMessage() == (
        f"Warning: Failed to fetch stable branch '1.1': {error}"
    )
    mock_branch_exists.assert_not_called()


@patch("openwisp_utils.releaser.changelog.subprocess.run")
@patch("openwisp_utils.releaser.changelog.remote_branch_exists", return_value=True)
def test_get_stable_branch_ref_raises_on_show_ref_error(
    mock_remote_branch_exists, mock_run
):
    mock_run.side_effect = [
        _completed_process(),
        _completed_process(),
        _completed_process(returncode=128),
    ]
    with pytest.raises(subprocess.CalledProcessError):
        _get_stable_branch_ref("1.1")


@patch("openwisp_utils.releaser.changelog.subprocess.run")
@patch("openwisp_utils.releaser.changelog.get_current_branch", return_value="1.1")
def test_get_backported_commits_skips_non_main_branch(mock_branch, mock_run):
    assert get_backported_commits() == []
    mock_run.assert_not_called()


@pytest.mark.parametrize(
    ("latest", "stable_ref"),
    [
        ((None, None), "refs/heads/1.1"),
        (("1.1.0", "1.1"), None),
    ],
)
@patch("openwisp_utils.releaser.changelog.subprocess.run")
@patch("openwisp_utils.releaser.changelog._get_stable_branch_ref")
@patch("openwisp_utils.releaser.changelog._get_latest_feature_release_tag")
@patch("openwisp_utils.releaser.changelog.get_current_branch", return_value="main")
def test_get_backported_commits_missing_context(
    mock_branch, mock_tag, mock_ref, mock_run, latest, stable_ref
):
    mock_tag.return_value = latest
    mock_ref.return_value = stable_ref
    assert get_backported_commits() == []
    mock_run.assert_not_called()


@patch("openwisp_utils.releaser.changelog.subprocess.run")
@patch(
    "openwisp_utils.releaser.changelog._get_stable_branch_ref",
    return_value="refs/heads/1.1",
)
@patch(
    "openwisp_utils.releaser.changelog._get_latest_feature_release_tag",
    return_value=("1.1.0", "1.1"),
)
@patch("openwisp_utils.releaser.changelog.get_current_branch", return_value="main")
def test_get_backported_commits_extracts_cherry_picks(
    mock_branch, mock_tag, mock_ref, mock_run, caplog
):
    full_hash = "a" * 40
    resolved_hash = "b" * 40
    tree_hash = "c" * 40
    uppercase_hash = "D" * 40
    inline_hash = "e" * 40
    log_output = f"""[ci] Updated workflow
[fix] Fixed crash
(cherry picked from commit {full_hash})
[fix] Fixed crash with short hash
(cherry picked from commit abc1234)
[fix] Fixed inline mention
Backport uses (cherry picked from commit {inline_hash}) inline.
[fix] Fixed duplicate
(cherry picked from commit {full_hash})
[fix] Fixed uppercase hash
(cherry picked from commit {uppercase_hash})
"""
    mock_run.side_effect = [
        _completed_process(stdout="false\n"),
        _completed_process(stdout=log_output),
        _completed_process(stdout=f"{resolved_hash}\n{tree_hash}\n"),
        _completed_process(stdout=f"commit {resolved_hash}\ntree {tree_hash}\n"),
    ]
    with caplog.at_level(logging.WARNING):
        assert get_backported_commits() == [
            full_hash,
            resolved_hash,
            uppercase_hash.lower(),
        ]
    assert caplog.records == []
    assert mock_run.call_args_list == [
        call(
            ["git", "rev-parse", "--is-shallow-repository"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        ),
        call(
            [
                "git",
                "log",
                "--encoding=UTF-8",
                "--format=%B",
                "^refs/tags/1.1.0",
                "refs/heads/1.1",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=True,
        ),
        call(
            ["git", "rev-parse", "--disambiguate=abc1234"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        ),
        call(
            ["git", "cat-file", "--batch-check=%(objecttype) %(objectname)"],
            input=f"{resolved_hash}\n{tree_hash}\n",
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        ),
    ]


@patch("openwisp_utils.releaser.changelog.subprocess.run")
@patch(
    "openwisp_utils.releaser.changelog._get_stable_branch_ref",
    return_value="refs/heads/1.1",
)
@patch(
    "openwisp_utils.releaser.changelog._get_latest_feature_release_tag",
    return_value=("1.1.0", "1.1"),
)
@patch("openwisp_utils.releaser.changelog.get_current_branch", return_value="main")
def test_get_backported_commits_skips_ambiguous_or_unmatched_prefixes(
    mock_branch, mock_tag, mock_ref, mock_run, caplog
):
    ambiguous_one = "1" * 40
    ambiguous_two = "2" * 40
    tree_hash = "3" * 40
    failed_cat_file_hash = "4" * 40
    log_output = """[fix] Unmatched prefix
(cherry picked from commit abc1234)
[fix] Ambiguous prefix
(cherry picked from commit def5678)
[fix] Non-commit prefix
(cherry picked from commit aaa1111)
[fix] Cat-file failure
(cherry picked from commit bbb2222)
"""
    mock_run.side_effect = [
        _completed_process(stdout="false\n"),
        _completed_process(stdout=log_output),
        _completed_process(stdout=""),
        _completed_process(stdout=f"{ambiguous_one}\n{ambiguous_two}\n"),
        _completed_process(stdout=f"commit {ambiguous_one}\ncommit {ambiguous_two}\n"),
        _completed_process(stdout=f"{tree_hash}\n"),
        _completed_process(stdout=f"tree {tree_hash}\n"),
        _completed_process(stdout=f"{failed_cat_file_hash}\n"),
        _completed_process(returncode=1),
    ]
    with caplog.at_level(logging.WARNING):
        assert get_backported_commits() == []
    assert [record.levelno for record in caplog.records] == [
        logging.WARNING,
        logging.WARNING,
        logging.WARNING,
        logging.WARNING,
    ]
    assert [record.getMessage() for record in caplog.records] == [
        "Warning: Could not resolve cherry-picked commit 'abc1234'.",
        "Warning: Could not resolve cherry-picked commit 'def5678'.",
        "Warning: Could not resolve cherry-picked commit 'aaa1111'.",
        "Warning: Could not resolve cherry-picked commit 'bbb2222'.",
    ]
    assert mock_run.call_args_list[4].kwargs["input"] == (
        f"{ambiguous_one}\n{ambiguous_two}\n"
    )


@patch("openwisp_utils.releaser.changelog.subprocess.run")
@patch(
    "openwisp_utils.releaser.changelog._get_stable_branch_ref",
    return_value="refs/heads/1.1",
)
@patch(
    "openwisp_utils.releaser.changelog._get_latest_feature_release_tag",
    return_value=("1.1.0", "1.1"),
)
@patch("openwisp_utils.releaser.changelog.get_current_branch", return_value="main")
def test_get_backported_commits_handles_git_error(
    mock_branch, mock_tag, mock_ref, mock_run, caplog
):
    mock_run.side_effect = [
        _completed_process(stdout="false\n"),
        subprocess.CalledProcessError(1, "git log"),
    ]
    with caplog.at_level(logging.WARNING):
        assert get_backported_commits() == []
    assert len(caplog.records) == 1
    record = caplog.records[0]
    assert record.levelno == logging.WARNING
    assert record.getMessage().startswith(
        "Warning: Failed to detect backported commits:"
    )


@patch("openwisp_utils.releaser.changelog.subprocess.run")
@patch(
    "openwisp_utils.releaser.changelog._get_stable_branch_ref",
    return_value="refs/heads/1.1",
)
@patch(
    "openwisp_utils.releaser.changelog._get_latest_feature_release_tag",
    return_value=("1.1.0", "1.1"),
)
@patch("openwisp_utils.releaser.changelog.get_current_branch", return_value="main")
def test_get_backported_commits_skips_shallow_repository(
    mock_branch, mock_tag, mock_ref, mock_run, caplog
):
    mock_run.return_value = _completed_process(stdout="true\n")
    with caplog.at_level(logging.WARNING):
        assert get_backported_commits() == []
    assert len(caplog.records) == 1
    record = caplog.records[0]
    assert record.levelno == logging.WARNING
    assert record.getMessage() == (
        "Warning: Automatic backport exclusion is skipped in shallow repositories. "
        "Check for duplicate fixes during changelog review."
    )
    mock_run.assert_called_once_with(
        ["git", "rev-parse", "--is-shallow-repository"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )


@patch(
    "openwisp_utils.releaser.changelog.get_backported_commits",
    return_value=["a" * 40, "b" * 40],
)
@patch(
    "openwisp_utils.releaser.changelog.find_cliff_config",
    return_value="path/to/cliff.toml",
)
@patch("openwisp_utils.releaser.changelog.subprocess.run")
def test_run_git_cliff_skips_backported_commits(
    mock_run, mock_find_config, mock_get_backported_commits
):
    mock_run.return_value = subprocess.CompletedProcess(
        args=[], returncode=0, stdout="Changelog content", stderr=""
    )
    result = run_git_cliff(version="1.2.0", pull=False)
    assert result == "Changelog content"
    cmd = mock_run.call_args[0][0]
    for commit_hash in mock_get_backported_commits.return_value:
        assert cmd[cmd.index(commit_hash) - 1] == "--skip-commit"
    assert cmd.count("--skip-commit") == 2


@pytest.mark.parametrize(
    ("configured_skip", "expected_skips"),
    [
        ("c" * 40, ["c" * 40, "a" * 40, "b" * 40]),
        ("a" * 40, ["a" * 40, "b" * 40]),
    ],
)
@patch(
    "openwisp_utils.releaser.changelog.get_backported_commits",
    return_value=["a" * 40, "b" * 40],
)
@patch(
    "openwisp_utils.releaser.changelog.find_cliff_config",
    return_value="path/to/cliff.toml",
)
@patch("openwisp_utils.releaser.changelog.subprocess.run")
def test_run_git_cliff_preserves_environment_skip_commits(
    mock_run,
    mock_find_config,
    mock_get_backported_commits,
    configured_skip,
    expected_skips,
):
    mock_run.return_value = subprocess.CompletedProcess(
        args=[], returncode=0, stdout="Changelog content", stderr=""
    )
    with patch.dict(os.environ, {"GIT_CLIFF_SKIP_COMMIT": configured_skip}):
        run_git_cliff(version="1.2.0", pull=False)
    cmd = mock_run.call_args[0][0]
    skip_commits = [
        cmd[index + 1]
        for index, argument in enumerate(cmd)
        if argument == "--skip-commit"
    ]
    assert skip_commits == expected_skips


@patch("openwisp_utils.releaser.changelog.get_backported_commits", return_value=[])
@patch(
    "openwisp_utils.releaser.changelog.find_cliff_config",
    return_value="path/to/cliff.toml",
)
@patch("openwisp_utils.releaser.changelog.subprocess.run")
def test_run_git_cliff_leaves_environment_only_skip_setting_untouched(
    mock_run, mock_find_config, mock_get_backported_commits
):
    mock_run.return_value = subprocess.CompletedProcess(
        args=[], returncode=0, stdout="Changelog content", stderr=""
    )
    with patch.dict(os.environ, {"GIT_CLIFF_SKIP_COMMIT": "c" * 40}):
        run_git_cliff(version="1.2.0", pull=False)
    cmd = mock_run.call_args[0][0]
    assert "--skip-commit" not in cmd


def _git(*args):
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True)


def _commit(filename, message):
    with open(filename, "w", encoding="utf-8") as f:
        f.write(message)
    _git("add", ".")
    subprocess.run(
        ["git", "commit", "--file=-"],
        input=message.encode("utf-8"),
        check=True,
        capture_output=True,
    )


def test_feature_release_excludes_backported_fixes(git_repo):
    _commit("base.txt", "[feature] Added base feature")
    _git("tag", "1.1.0")
    _git("branch", "1.1")
    _commit("feature.txt", "[feature] Added new feature")
    _commit("unbackported.txt", "[fix] Fixed unbackported bug")
    _commit("backported1.txt", "[fix] Fixed first backported bug")
    first_fix = _git("rev-parse", "HEAD").stdout.strip()
    _commit("backported2.txt", "[fix] Fixed second backported bug")
    second_fix = _git("rev-parse", "HEAD").stdout.strip()
    _git("checkout", "1.1")
    _git("cherry-pick", "-x", first_fix)
    _git("cherry-pick", "-x", second_fix)
    _git("tag", "1.1.1")
    _git("checkout", "main")
    changelog = run_git_cliff(version="1.2.0", pull=False)
    assert "Added new feature" in changelog
    assert "Fixed unbackported bug" in changelog
    assert (
        "Fixed first backported bug" not in changelog
    ), "A fix cherry-picked onto the stable branch must be excluded."
    assert (
        "Fixed second backported bug" not in changelog
    ), "A fix cherry-picked onto the stable branch must be excluded."
    assert _git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "main"
    assert _git("status", "--porcelain").stdout == ""


def test_feature_release_keeps_cherry_pick_without_trailer(git_repo):
    _commit("base.txt", "[feature] Added base feature")
    _git("tag", "1.1.0")
    _git("branch", "1.1")
    _commit("feature.txt", "[feature] Added new feature")
    _commit("fix.txt", "[fix] Fixed bug without cherry-pick trailer")
    fix_hash = _git("rev-parse", "HEAD").stdout.strip()
    _git("checkout", "1.1")
    _git("cherry-pick", fix_hash)
    _git("checkout", "main")
    changelog = run_git_cliff(version="1.2.0", pull=False)
    assert "Fixed bug without cherry-pick trailer" in changelog


def test_feature_release_uses_remote_stable_branch(git_repo):
    _commit("base.txt", "[feature] Added base feature")
    _git("tag", "1.1.0")
    _commit("feature.txt", "[feature] Added new feature")
    _commit("fix.txt", "[fix] Fixed backported bug")
    fix_hash = _git("rev-parse", "HEAD").stdout.strip()
    _git("checkout", "-b", "stable-tmp", "1.1.0")
    _git("cherry-pick", "-x", fix_hash)
    _git("update-ref", "refs/remotes/origin/1.1", "HEAD")
    _git("checkout", "main")
    _git("branch", "-D", "stable-tmp")
    assert _git("branch", "--list", "1.1").stdout == ""
    changelog = run_git_cliff(version="1.2.0", pull=False)
    assert "Added new feature" in changelog
    assert (
        "Fixed backported bug" not in changelog
    ), "A fix cherry-picked onto the remote stable branch must be excluded."


def test_feature_release_refreshes_remote_stable_branch(git_repo, tmp_path):
    _commit("base.txt", "[feature] Added base feature")
    _git("tag", "1.1.0")
    base_hash = _git("rev-parse", "1.1.0").stdout.strip()
    _commit("feature.txt", "[feature] Added new feature")
    _commit("fix.txt", "[fix] Fixed backported bug")
    fix_hash = _git("rev-parse", "HEAD").stdout.strip()
    origin = tmp_path / "origin.git"
    _git("init", "--bare", str(origin))
    _git("remote", "add", "origin", str(origin))
    _git("push", "origin", "main")
    _git("checkout", "-b", "stable-tmp", "1.1.0")
    _git("cherry-pick", "-x", fix_hash)
    stable_tip = _git("rev-parse", "HEAD").stdout.strip()
    _git("push", "origin", "HEAD:refs/heads/1.1")
    _git("checkout", "main")
    _git("branch", "-D", "stable-tmp")
    _git("update-ref", "refs/remotes/origin/1.1", base_hash)
    assert _git("branch", "--list", "1.1").stdout == ""
    assert _git("rev-parse", "refs/remotes/origin/1.1").stdout.strip() == base_hash
    changelog = run_git_cliff(version="1.2.0", pull=False)
    assert "Added new feature" in changelog
    assert (
        "Fixed backported bug" not in changelog
    ), "A fix backported to the remote stable branch must be excluded."
    assert _git("rev-parse", "refs/remotes/origin/1.1").stdout.strip() == stable_tip
    assert _git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "main"
    assert _git("status", "--porcelain").stdout == ""


def test_feature_release_refreshes_rewound_remote_stable_branch(git_repo, tmp_path):
    _commit("base.txt", "[feature] Added base feature")
    _git("tag", "1.1.0")
    base_hash = _git("rev-parse", "1.1.0").stdout.strip()
    _commit("feature.txt", "[feature] Added new feature")
    _commit("fix.txt", "[fix] Fixed backported bug")
    fix_hash = _git("rev-parse", "HEAD").stdout.strip()
    origin = tmp_path / "origin.git"
    _git("init", "--bare", str(origin))
    _git("remote", "add", "origin", str(origin))
    _git("push", "origin", "main")
    _git("checkout", "-b", "stable-tmp", "1.1.0")
    _git("cherry-pick", "-x", fix_hash)
    stable_tip = _git("rev-parse", "HEAD").stdout.strip()
    _git("push", "origin", "HEAD:refs/heads/1.1")
    _git("checkout", "main")
    _git("branch", "-D", "stable-tmp")
    _git("push", "--force", "origin", f"{base_hash}:refs/heads/1.1")
    _git("update-ref", "refs/remotes/origin/1.1", stable_tip)
    assert _git("rev-parse", "refs/remotes/origin/1.1").stdout.strip() == stable_tip
    changelog = run_git_cliff(version="1.2.0", pull=False)
    assert "Added new feature" in changelog
    assert (
        "Fixed backported bug" in changelog
    ), "A fix removed from the remote stable branch must not be skipped."
    assert _git("rev-parse", "refs/remotes/origin/1.1").stdout.strip() == base_hash
    assert _git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "main"
    assert _git("status", "--porcelain").stdout == ""


def test_feature_release_uses_local_branch_when_remote_deleted(git_repo, tmp_path):
    _commit("base.txt", "[feature] Added base feature")
    _git("tag", "1.1.0")
    base_hash = _git("rev-parse", "HEAD").stdout.strip()
    _git("branch", "1.1")
    _commit("feature.txt", "[feature] Added new feature")
    _commit("fix.txt", "[fix] Fixed backported bug")
    fix_hash = _git("rev-parse", "HEAD").stdout.strip()
    _git("checkout", "1.1")
    _git("cherry-pick", "-x", fix_hash)
    _git("checkout", "main")
    origin = tmp_path / "origin.git"
    _git("init", "--bare", str(origin))
    _git("remote", "add", "origin", str(origin))
    _git("push", "origin", "main")
    _git("update-ref", "refs/remotes/origin/1.1", base_hash)
    assert _git("ls-remote", "--heads", "origin", "refs/heads/1.1").stdout == ""
    changelog = run_git_cliff(version="1.2.0", pull=False)
    assert "Added new feature" in changelog
    assert (
        "Fixed backported bug" not in changelog
    ), "The updated local stable branch must be used when the remote one is gone."


def test_feature_release_uses_local_branch_with_ambiguous_tag(git_repo):
    _commit("base.txt", "[feature] Added base feature")
    _git("tag", "1.1.0")
    _git("branch", "1.1")
    _commit("feature.txt", "[feature] Added new feature")
    _commit("fix.txt", "[fix] Fixed backported bug")
    fix_hash = _git("rev-parse", "HEAD").stdout.strip()
    _git("checkout", "1.1")
    _git("cherry-pick", "-x", fix_hash)
    _git("checkout", "main")
    _git("tag", "1.1", "1.1.0")
    changelog = run_git_cliff(version="1.2.0", pull=False)
    assert "Added new feature" in changelog
    assert (
        "Fixed backported bug" not in changelog
    ), "A tag named like the stable branch must not shadow the local branch."


def test_feature_release_handles_non_utf8_log_output_encoding(git_repo):
    _commit("base.txt", "[feature] Added base feature")
    _git("tag", "1.1.0")
    _git("branch", "1.1")
    _commit("feature.txt", "[feature] Added ASCII feature")
    _commit("fix.txt", "[fix] Fixed café backported bug")
    fix_hash = _git("rev-parse", "HEAD").stdout.strip()
    _git("checkout", "1.1")
    _git("cherry-pick", "-x", fix_hash)
    _git("checkout", "main")
    _git("config", "i18n.logOutputEncoding", "ISO-8859-1")
    changelog = run_git_cliff(version="1.2.0", pull=False)
    assert "Added ASCII feature" in changelog
    assert (
        "Fixed café backported bug" not in changelog
    ), "Non-UTF-8 Git log output must not prevent backport detection."


def test_feature_release_resolves_abbreviated_hash_with_colliding_branch(git_repo):
    _commit("base.txt", "[feature] Added base feature")
    _git("tag", "1.1.0")
    _git("branch", "1.1")
    _commit("feature.txt", "[feature] Added new feature")
    feature_hash = _git("rev-parse", "HEAD").stdout.strip()
    _commit("fix.txt", "[fix] Fixed backported bug")
    fix_hash = _git("rev-parse", "HEAD").stdout.strip()
    short_hash = fix_hash[:7]
    _git("branch", short_hash, feature_hash)
    _git("checkout", "1.1")
    _git("cherry-pick", "-x", fix_hash)
    _git(
        "commit",
        "--amend",
        "-m",
        f"[fix] Fixed backported bug\n\n(cherry picked from commit {short_hash})",
    )
    _git("checkout", "main")
    changelog = run_git_cliff(version="1.2.0", pull=False)
    assert "Added new feature" in changelog
    assert (
        "Fixed backported bug" not in changelog
    ), "An abbreviated hash must resolve to the commit object, not a branch."


def test_bugfix_release_keeps_cherry_picked_fix(git_repo):
    _commit("base.txt", "[feature] Added base feature")
    _git("tag", "1.1.0")
    _git("branch", "1.1")
    _commit("feature.txt", "[feature] Added new feature")
    _commit("fix.txt", "[fix] Fixed backported bug")
    fix_hash = _git("rev-parse", "HEAD").stdout.strip()
    _git("checkout", "1.1")
    _git("cherry-pick", "-x", fix_hash)
    changelog = run_git_cliff(version="1.1.1", pull=False)
    assert (
        "Fixed backported bug" in changelog
    ), "Bugfix releases must not exclude cherry-picked commits."


def test_process_changelog_dependencies_as_last_section():
    """Tests where 'Dependencies' is the last section."""
    changelog_text = (
        "Dependencies\n++++++++++++\n- Update `package-a` requirement to >=1.2.3"
    )
    processed_text = process_changelog(changelog_text)
    assert "- Bumped ``package-a>=1.2.3``" in processed_text


@pytest.mark.parametrize("target", ["", ".. _changes:\n\n"])
def test_update_changelog_no_unreleased_section_fallback(tmp_path, target):
    """Test the fallback logic when the '[Unreleased]' section is missing."""
    initial_content = f"{target}Changelog\n=========\n\nVersion 1.0.0\n-------------\n\n- Initial release."
    new_block = "Version 1.1.0\n-------------\n- New feature."
    path = tmp_path / "CHANGES.rst"
    path.write_text(initial_content)
    update_changelog_file(str(path), new_block)
    assert path.read_text() == (
        f"{target}Changelog\n=========\n\nVersion 1.1.0\n-------------\n- "
        "New feature.\n\nVersion 1.0.0\n-------------\n\n- Initial release.\n"
    )


def test_main_flow_no_changes_found(mock_all):
    """Tests when `git-cliff` returns nothing."""
    mock_all["run_git_cliff"].return_value = ""
    with pytest.raises(SystemExit):
        run_release()
    mock_all["print"].assert_any_call("No changes found for the new release. Exiting.")


@patch("openwisp_utils.releaser.changelog.pkg_resources.as_file")
def test_find_cliff_config_path_does_not_exist(mock_as_file):
    """Tests when the config file path exists in theory but not on disk."""
    mock_context_manager = MagicMock()
    mock_path = "/path/that/does/not/exist"
    mock_context_manager.__enter__.return_value = mock_path
    mock_context_manager.__exit__.return_value = None
    mock_as_file.return_value = mock_context_manager

    # Patch os.path.exists to return False for the simulated path
    with patch("os.path.exists", return_value=False) as mock_exists:
        result = find_cliff_config()
        assert result is None
        mock_exists.assert_called_with(mock_path)


def test_update_changelog_file_not_found():
    """Tests the behavior when the changelog file does not exist."""
    # Use a real temporary file to test the FileNotFoundError path
    temp_dir = tempfile.mkdtemp()
    changelog_path = os.path.join(temp_dir, "CHANGES.rst")
    new_block = "Version 1.0.0\n-------------\n- Initial release."

    # The file does not exist, so opening it for 'r' will fail,
    # triggering the 'except FileNotFoundError' block.
    update_changelog_file(changelog_path, new_block)

    with open(changelog_path, "r") as f:
        content = f.read()

    # Check that the file was created with default headers and the new block
    assert "Changelog\n=========\n\n" in content
    assert new_block in content
    shutil.rmtree(temp_dir)


@pytest.mark.parametrize("heading", ["Version 1.4.0 ", ""])
@pytest.mark.parametrize("marker", ["[unreleased]", r"\[unreleased\]"])
@pytest.mark.parametrize("indent", ["", "   "])
def test_start_unreleased_section_preserves_existing_notes(
    project_dir, heading, marker, indent
):
    changelog = project_dir / "CHANGES.md"
    existing = (
        f"# Changelog\n\n{indent}## {heading}{marker}\n\n- An unreleased fix.\n\n"
        "## Version 1.3.0\n\n- Old.\n"
    )
    changelog.write_text(existing)
    config = {"changelog_path": changelog.name, "changelog_format": "md"}
    with pytest.raises(RuntimeError, match="already has an unreleased section"):
        start_unreleased_section(config, "1.5.0")
    assert changelog.read_text() == existing


@pytest.mark.parametrize(
    ("ext", "title", "released", "next_release"),
    [
        (
            "md",
            "# Changelog",
            "## Version 1.3.0 [2026-01-01]",
            "## Version 1.4.0 [2026-02-01]",
        ),
        (
            "rst",
            "Changelog\n=========",
            "Version 1.3.0 [2026-01-01]\n--------------------------",
            "Version 1.4.0 [2026-02-01]\n--------------------------",
        ),
        (
            "rst",
            "Changelog\n=========",
            "Version 1.3.0\n-------------",
            "Version 1.4.0 [2026-02-01]\n--------------------------",
        ),
    ],
    ids=["markdown", "rst-dated", "rst-undated"],
)
def test_alpha_cycle_preserves_intro_and_release_history(
    project_dir, ext, title, released, next_release
):
    path = project_dir / f"CHANGES.{ext}"
    introduction = f"{title}\n\nSee the release policy."
    history = f"{released}\n\n- Historic entry.\n"
    path.write_text(f"{introduction}\n\n{history}")
    config = {"changelog_path": path.name, "changelog_format": ext}
    start_unreleased_section(config, "1.4.0")
    update_changelog_file(path.name, f"{next_release}\n\n- New entry.")
    assert (
        path.read_text()
        == f"{introduction}\n\n{next_release}\n\n- New entry.\n\n{history}"
    )


def test_alpha_cycle_rejects_fenced_markdown_before_release(project_dir):
    path = project_dir / "CHANGES.md"
    original = "# Changelog\n\n```markdown\n## Version 1.0.0\n```\n\n## Version 1.3.0\n\n- Old entry.\n"
    path.write_text(original)
    config = {"changelog_path": path.name, "changelog_format": "md"}
    with pytest.raises(RuntimeError, match="fenced code"):
        start_unreleased_section(config, "1.4.0")
    assert path.read_text() == original


def test_release_rejects_fenced_unreleased_example(project_dir):
    path = project_dir / "CHANGES.md"
    original = "# Changelog\n\n```markdown\n## [unreleased]\n\nExample.\n```\n\n## 1.3.0\n\n- Old entry.\n"
    path.write_text(original)
    with pytest.raises(RuntimeError, match="fenced code"):
        update_changelog_file(path.name, "## 1.4.0\n\n- New entry.")
    assert path.read_text() == original


def test_alpha_cycle_rejects_unversioned_rst_unreleased(project_dir):
    path = project_dir / "CHANGES.rst"
    original = (
        "Changelog\n=========\n\n[unreleased]\n------------\n\n- Existing.\n\n"
        "Version 1.3.0\n-------------\n\n- Old entry.\n"
    )
    path.write_text(original)
    config = {"changelog_path": path.name, "changelog_format": "rst"}
    with pytest.raises(RuntimeError, match="already has an unreleased section"):
        start_unreleased_section(config, "1.4.0")
    assert path.read_text() == original


@pytest.mark.parametrize("overline", [False, True])
def test_release_replaces_legacy_rst_unreleased_heading(project_dir, overline):
    path = project_dir / "CHANGES.rst"
    old = "Version 1.4.0 [unreleased]"
    historic = "Version 1.3.0"
    old_line = "~" * len(old)
    historic_line = "~" * len(historic)
    heading = f"{old}\n{old_line}"
    historic_heading = f"{historic}\n{historic_line}"
    if overline:
        heading = f"{old_line}\n{heading}"
        historic_heading = f"{historic_line}\n{historic_heading}"
    path.write_text(
        f"Changelog\n=========\n\n{heading}\n\nWork in progress.\n\n"
        f"{historic_heading}\n\n- Old entry.\n"
    )
    new = "Version 1.4.0 [2026-02-01]\n--------------------------\n\n- New entry."
    update_changelog_file(path.name, new)
    assert (
        path.read_text()
        == f"Changelog\n=========\n\n{new}\n\n{historic}\n-------------\n\n- Old entry.\n"
    )


def test_port_preserves_overlined_rst_release(project_dir):
    path = project_dir / "CHANGES.rst"
    old = "Version 1.4.0 [unreleased]"
    old_line = "~" * len(old)
    release = "Version 1.3.0"
    line = "~" * len(release)
    history = f"{line}\n{release}\n{line}\n\n- Old entry.\n"
    path.write_text(
        f"Changelog\n=========\n\n{old_line}\n{old}\n{old_line}\n\nWork in progress.\n\n{history}"
    )
    update_changelog_file(
        path.name,
        "Version 1.3.1 [2026-02-01]\n--------------------------\n\n- Bugfix.",
        is_port=True,
    )
    assert path.read_text() == (
        "Changelog\n=========\n\nVersion 1.4.0 [unreleased]\n--------------------------\n\n"
        "Work in progress.\n\nVersion 1.3.1 [2026-02-01]\n--------------------------\n\n"
        "- Bugfix.\n\nVersion 1.3.0\n-------------\n\n- Old entry.\n"
    )


def test_alpha_rejects_rst_unreleased_with_trailing_spaces(project_dir):
    path = project_dir / "CHANGES.rst"
    original = (
        "Changelog\n=========\n\nVersion 1.4.0 [unreleased]  \n"
        "--------------------------\n\nImportant unfinished notes.\n\n"
        "Version 1.3.0\n-------------\n\n- Old.\n"
    )
    path.write_text(original)
    with pytest.raises(RuntimeError, match="already has an unreleased section"):
        start_unreleased_section(
            {"changelog_path": path.name, "changelog_format": "rst"}, "1.5.0"
        )
    assert path.read_text() == original


@pytest.mark.parametrize(
    ("title_line", "release_line", "overline", "historic_notes"),
    [
        ("=", "-", False, "Historic fixes\n^^^^^^^^^^^^^^\n\n- Old.\n"),
        ("=", "~", False, "- Old.\n"),
        ("+", "~", False, "- Old.\n"),
        ("=", "+", True, "- Old.\n"),
    ],
)
def test_alpha_cycle_preserves_rst_subsections(
    project_dir, title_line, release_line, overline, historic_notes
):
    path = project_dir / "CHANGES.rst"
    old_title = "Version 1.3.0"
    old_underline = release_line * len(old_title)
    old_heading = f"{old_title}\n{old_underline}"
    if overline:
        old_heading = f"{old_underline}\n{old_heading}"
    path.write_text(
        f"Changelog\n{title_line * 9}\n\nSee the release policy.\n\n"
        f"{old_heading}\n\n{historic_notes}"
    )
    start_unreleased_section(
        {"changelog_path": path.name, "changelog_format": "rst"}, "1.4.0"
    )
    assert (
        "Version 1.4.0 [unreleased]\n--------------------------\n" in path.read_text()
    )
    title = "Version 1.4.0 [2026-02-01]"
    update_changelog_file(
        path.name,
        f"{title}\n{'-' * len(title)}\n\nFeatures\n~~~~~~~~\n\n- New.\n\n"
        "Changes\n~~~~~~~\n\nDependencies\n++++++++++++\n\n- Updated.\n",
    )
    _call_docstrfmt(path.name)
    content = path.read_text()
    tree = publish_doctree(content, settings_overrides={"doctitle_xform": False})

    def hierarchy(node):
        return [
            (section[0].astext(), hierarchy(section))
            for section in node.children
            if isinstance(section, nodes.section)
        ]

    assert hierarchy(tree) == [
        (
            "Changelog",
            [
                (title, [("Features", []), ("Changes", [("Dependencies", [])])]),
                (
                    old_title,
                    (
                        [("Historic fixes", [])]
                        if "Historic fixes" in historic_notes
                        else []
                    ),
                ),
            ],
        )
    ]
    assert "See the release policy." in content
    assert "- Old." in content


@pytest.mark.parametrize(
    "body",
    [
        "Version 1.4.0 [unreleased]\n--------------------------\n\n"
        "Work in progress.\n\nVersion 1.3.0\n~~~~~~~~~~~~~",
        "Introduction\n~~~~~~~~~~~~\n\nVersion 1.4.0 [unreleased]\n--------------------------\n\n"
        "Work in progress.\n\nVersion 1.3.0\n-------------",
    ],
)
def test_release_rejects_nested_rst_history_without_writing(project_dir, body):
    path = project_dir / "CHANGES.rst"
    original = f"Changelog\n=========\n\n{body}\n\n- Keep the old notes.\n"
    path.write_text(original)
    with pytest.raises(RuntimeError, match="must be direct subsections"):
        update_changelog_file(path.name, NEW_RELEASE_BLOCK)
    assert path.read_text() == original


@patch("openwisp_utils.releaser.changelog._call_docstrfmt")
def test_release_rejects_empty_formatter_output_without_writing(formatter, project_dir):
    path = project_dir / "CHANGES.rst"
    original = ".. _changes:\n\nChangelog\n=========\n\nVersion 1.3.0\n-------------\n\n- Old.\n"
    path.write_text(original)
    formatter.return_value.stdout = ""
    with pytest.raises(RuntimeError, match="produced no output"):
        update_changelog_file(path.name, NEW_RELEASE_BLOCK)
    assert path.read_text() == original


def test_release_preserves_indented_markdown_history(project_dir):
    path = project_dir / "CHANGES.md"
    history = "   ## Version 1.3.0\n\n- Old.\n"
    path.write_text(f"# Changelog\n\n ## [unreleased]\n\n- In progress.\n\n{history}")
    release = "## Version 1.4.0\n\n- New."
    update_changelog_file(path.name, release)
    assert path.read_text() == f"# Changelog\n\n{release}\n\n{history}"


@pytest.mark.parametrize("target", ["", ".. _release-policy:\n\n"])
def test_release_preserves_rst_sibling_sections(project_dir, target):
    path = project_dir / "CHANGES.rst"
    title = "Changelog\n=========\n\n"
    policy = f"{target}Release policy\n--------------\n\n- Policy text.\n\n"
    history = "Version 1.3.0\n-------------\n\n- Historic entry.\n"
    path.write_text(
        f"{title}[unreleased]\n------------\n\n"
        f"Pending fixes\n~~~~~~~~~~~~~\n\n- Pending.\n\n{policy}{history}"
    )
    release = "Version 1.4.0\n-------------\n\n- New entry."
    update_changelog_file(path.name, release)
    assert path.read_text() == f"{title}{release}\n\n{policy}{history}"
    assert (
        get_release_block_from_file({"changelog_path": path.name}, "1.4.0") == release
    )


@pytest.mark.parametrize("prefix", ["", "Version "])
def test_indented_markdown_release_excludes_history(project_dir, prefix):
    path = project_dir / "CHANGES.md"
    path.write_text(
        "# Changes\n\n## [unreleased]\n\n- Pending.\n\n"
        f"   ## {prefix}1.3.0\n\n- Historical note.\n"
    )
    uses_prefix = detect_changelog_style(str(path))
    assert uses_prefix == bool(prefix)
    update_changelog_file(str(path), f"## {prefix}1.4.0\n\n- New.")
    notes = get_release_block_from_file(
        {"changelog_path": str(path), "changelog_uses_version_prefix": uses_prefix},
        "1.4.0",
    )
    assert notes == f"## {prefix}1.4.0\n\n- New."


def test_port_keeps_rst_release_order_without_unreleased_section(project_dir):
    path = project_dir / "CHANGES.rst"
    newer = "Version 1.4.0\n-------------\n\n- Newer release."
    older = "Version 1.3.0\n-------------\n\n- Older release."
    port = "Version 1.3.1\n-------------\n\n- Bugfix release."
    title = "Changelog\n=========\n\n"
    path.write_text(f"{title}{newer}\n\n{older}\n")
    update_changelog_file(path.name, port, is_port=True)
    assert path.read_text() == f"{title}{newer}\n\n{port}\n\n{older}\n"


def test_oldest_rst_port_stays_in_changelog(project_dir):
    path = project_dir / "CHANGES.rst"
    changelog = "Changelog\n=========\n\nVersion 2.0.0\n-------------\n\n- Latest."
    appendix = "Appendix\n========\n\n- Unrelated."
    port = "Version 1.3.1\n-------------\n\n- Bugfix release."
    path.write_text(f"{changelog}\n\n{appendix}\n")
    update_changelog_file(path.name, port, is_port=True)
    assert path.read_text() == f"{changelog}\n\n{port}\n\n{appendix}\n"
