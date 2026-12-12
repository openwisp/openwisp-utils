import subprocess
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from openwisp_utils.releaser.recovery import Recovery, ReleaseCheckout


@pytest.fixture
def project_dir(tmp_path, monkeypatch):
    # Tests create real Git repositories and must not inherit a caller's
    # repository overrides, such as those present in a Git hook.
    for name in (
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_COMMON_DIR",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def mock_config():
    return {"version_path": "path/__init__.py"}


def _create_setup_py(path: Path, name="my-test-package"):
    (path / "setup.py").write_text(
        f'from setuptools import setup\nsetup(name="{name}")'
    )


@pytest.fixture
def create_setup_py():
    return _create_setup_py


def _create_package_dir_with_version(
    path: Path, name="my-test-package", version_str="VERSION = (1, 2, 3, 'final')"
):
    pkg_dir = path / name.replace("-", "_")
    pkg_dir.mkdir(exist_ok=True)
    (pkg_dir / "__init__.py").write_text(version_str)


@pytest.fixture
def create_package_dir_with_version():
    return _create_package_dir_with_version


def _create_package_dir_with_version_in_version_py(
    path: Path, name="my-test-package", version_str="VERSION = (1, 2, 3, 'final')"
):
    """Create a package using the netjsonconfig/netdiff version layout.

    Unlike the standard layout, the VERSION tuple is defined in
    ``version.py`` instead of ``__init__.py``.
    """
    pkg_dir = path / name.replace("-", "_")
    pkg_dir.mkdir(exist_ok=True)
    (pkg_dir / "version.py").write_text(version_str)


@pytest.fixture
def create_package_dir_with_version_in_version_py():
    return _create_package_dir_with_version_in_version_py


def _create_changelog(path: Path, ext="rst"):
    (path / f"CHANGES.{ext}").write_text("Changelog")


@pytest.fixture
def create_changelog():
    return _create_changelog


def _init_git_repo(
    path: Path, remote_url="https://github.com/my-org/my-test-package.git"
):
    subprocess.run(["git", "init"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "remote", "add", "origin", remote_url], cwd=path, check=True)


@pytest.fixture
def init_git_repo():
    return _init_git_repo


def _create_package_json(path: Path, version="1.2.3"):
    """Helper to create a package.json file for npm projects."""
    import json

    package_json_content = {
        "name": "my-npm-package",
        "version": version,
        "description": "Test npm package",
    }
    (path / "package.json").write_text(json.dumps(package_json_content, indent=2))


@pytest.fixture
def create_package_json():
    return _create_package_json


def _create_docker_compose(path: Path):
    """Helper to create a docker-compose.yml file."""
    (path / "docker-compose.yml").write_text(
        "version: '3'\nservices:\n  app:\n    image: test"
    )


@pytest.fixture
def create_docker_compose():
    return _create_docker_compose


def _create_docker_version_file(path: Path, version="1.2.3"):
    """Helper to create images/common/openwisp/VERSION for docker-openwisp."""
    version_dir = path / "images" / "common" / "openwisp"
    version_dir.mkdir(parents=True, exist_ok=True)
    (version_dir / "VERSION").write_text(f"{version}\n")


@pytest.fixture
def create_docker_version_file():
    return _create_docker_version_file


def _create_ansible_lint(path: Path):
    """Helper to create .ansible-lint file."""
    (path / ".ansible-lint").write_text("skip_list:\n  - '106'")


@pytest.fixture
def create_ansible_lint():
    return _create_ansible_lint


def _create_luacheckrc(path: Path):
    """Helper to create .luacheckrc file."""
    (path / ".luacheckrc").write_text("std = 'min'")


@pytest.fixture
def create_luacheckrc():
    return _create_luacheckrc


def _create_ansible_version_file(path: Path, version="1.2.3"):
    """Helper to create templates/openwisp2/version.py for ansible projects."""
    templates_dir = path / "templates" / "openwisp2"
    templates_dir.mkdir(parents=True, exist_ok=True)
    (templates_dir / "version.py").write_text(f'__openwisp_version__ = "{version}"')


@pytest.fixture
def create_ansible_version_file():
    return _create_ansible_version_file


def _create_version_file(path: Path, version="1.2.3"):
    """Helper to create VERSION file for generic package type."""
    (path / "VERSION").write_text(version)


@pytest.fixture
def create_version_file():
    return _create_version_file


@pytest.fixture
def mock_checkout(mocker):
    checkout_class = mocker.patch("openwisp_utils.releaser.release.ReleaseCheckout")
    checkout_class.root.return_value = Path.cwd()
    checkout = checkout_class.return_value
    checkout.expected = ["main", "base-tip"]
    checkout.sync_branch.return_value = "base-tip"
    checkout.recovery = Recovery()
    checkout.edit.side_effect = lambda step, edit, **kwargs: (edit(), "file-diff")
    checkout.fingerprint.return_value = "file-diff"
    checkout.create_branch.return_value = ["release/1.3.0", "base-tip"]
    checkout.commit.return_value = "release-commit"
    checkout.tag.return_value = checkout.local_ref.return_value = "tag-object"
    checkout.remote_ref.side_effect = lambda ref: (
        "tag-object" if ref.startswith("refs/tags/") else "release-commit"
    )

    def review(step, path, review_files, format_changelog, read_notes):
        review_files()
        format_changelog(path)
        return read_notes(), "reviewed-diff"

    checkout.review.side_effect = review
    checkout.open_pr.side_effect = lambda *args: ReleaseCheckout.open_pr(
        checkout, *args
    )
    return checkout


@pytest.fixture
def mock_all(mocker, mock_checkout, tmp_path, monkeypatch):
    """A master fixture to mock all external dependencies of the release script."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    mocker.patch("openwisp_utils.releaser.recovery._origin", return_value="remote")
    mocker.patch(
        "openwisp_utils.releaser.release.get_origin_repo", return_value="test/repo"
    )
    mocker.patch(
        "openwisp_utils.releaser.release.Recovery.find",
        return_value=mock_checkout.recovery,
    )

    mock_q_confirm = mocker.patch("openwisp_utils.releaser.release.questionary.confirm")
    mock_q_confirm.return_value.ask.return_value = True
    mocker.patch(
        "openwisp_utils.releaser.version.questionary.confirm", new=mock_q_confirm
    )

    mock_q_text = mocker.patch("openwisp_utils.releaser.release.questionary.text")
    mock_q_text.return_value.ask.return_value = "1.2.1"
    mocker.patch("openwisp_utils.releaser.version.questionary.text", new=mock_q_text)

    mock_q_select = mocker.patch("openwisp_utils.releaser.release.questionary.select")
    mock_q_select.return_value.ask.return_value = "main"
    mocker.patch(
        "openwisp_utils.releaser.version.questionary.select", new=mock_q_select
    )

    mocks = {
        "current_branch": mocker.patch(
            "openwisp_utils.releaser.release.get_current_branch",
            return_value="main",
        ),
        "GitHub": mocker.patch("openwisp_utils.releaser.release.GitHub"),
        "time": mocker.patch("openwisp_utils.releaser.release.time.sleep"),
        "print": mocker.patch("builtins.print"),
        "load_config": mocker.patch("openwisp_utils.releaser.release.load_config"),
        "get_current_version": mocker.patch(
            "openwisp_utils.releaser.release.get_current_version",
            return_value=("1.2.0", "final"),
        ),
        "bump_version": mocker.patch(
            "openwisp_utils.releaser.release.bump_version", return_value=True
        ),
        "update_changelog": mocker.patch(
            "openwisp_utils.releaser.release.update_changelog_file"
        ),
        "format_rst_block": mocker.patch(
            "openwisp_utils.releaser.release.format_rst_block", side_effect=lambda x: x
        ),
        "format_file": mocker.patch(
            "openwisp_utils.releaser.release.format_file_with_docstrfmt"
        ),
        "format_review": mocker.patch(
            "openwisp_utils.releaser.release._call_docstrfmt"
        ),
        "check_prerequisites": mocker.patch(
            "openwisp_utils.releaser.release.check_prerequisites"
        ),
        "remote_branch_exists": mocker.patch(
            "openwisp_utils.releaser.release.remote_branch_exists", return_value=True
        ),
        "run_git_cliff": mocker.patch(
            "openwisp_utils.releaser.release.run_git_cliff",
            return_value="[unreleased]\n----\n- A new feature.",
        ),
        "get_release_block_from_file": mocker.patch(
            "openwisp_utils.releaser.release.get_release_block_from_file"
        ),
        "questionary_confirm": mock_q_confirm,
        "questionary_text": mock_q_text,
        "questionary_select": mock_q_select,
    }

    mock_dt = MagicMock()
    mock_dt.now.return_value = datetime(2025, 8, 11)
    mocker.patch("openwisp_utils.releaser.release.datetime", mock_dt)

    mock_gh_instance = mocks["GitHub"].return_value
    mock_gh_instance.create_pr.side_effect = ["http://pr.url/1", "http://pr.url/2"]
    mock_gh_instance.find_pr.return_value = None
    mock_gh_instance.find_release.return_value = None
    mock_gh_instance.tag_object.return_value = "tag-object"
    mock_gh_instance.merged_commit.return_value = "merge-commit"
    mock_gh_instance.create_release.return_value = "http://release.url/1"

    mock_config = {
        "repo": "test/repo",
        "changelog_path": "CHANGES.rst",
        "changelog_format": "rst",
        "changelog_uses_version_prefix": True,
    }
    mocks["check_prerequisites"].return_value = (mock_config, mock_gh_instance)
    mocks["load_config"].return_value = mock_config
    return mocks
