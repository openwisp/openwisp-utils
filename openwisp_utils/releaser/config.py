import ast
import json
import os
import re
import subprocess
from urllib.parse import urlsplit

from setuptools import find_packages

from .constants import MARKDOWN_HEADING


def get_package_name_from_setup(*, open_file=None):
    """Parses setup.py to find the package name without raising an error."""
    if not os.path.exists("setup.py"):
        return None

    with (open_file or open)("setup.py", "r") as f:
        content = f.read()
        match = re.search(r"name\s*=\s*['\"]([^'\"]+)['\"]", content)
        if match:
            return match.group(1)
    return None


def get_package_type_from_setup():
    """Detects package type based on config files present in the project."""
    package_type_files = {
        "setup.py": "python",
        "package.json": "npm",
        "docker-compose.yml": "docker",
        ".ansible-lint": "ansible",
        # The VERSION file check should be last to avoid false positives
        # with other package types
        "VERSION": "generic",
    }
    for filename, package_type in package_type_files.items():
        if os.path.exists(filename):
            return package_type
    return None


def detect_changelog_style(changelog_path, *, open_file=None):
    # Detects if the changelog uses the 'Version ' prefix for its entries
    if not os.path.exists(changelog_path):
        return True
    with (open_file or open)(changelog_path, "r", encoding="utf-8") as f:
        content = f.read()
    heading = MARKDOWN_HEADING if changelog_path.endswith(".md") else ""
    if re.search(rf"^{heading}Version[ \t]+\d+\.\d+\.\d+", content, re.MULTILINE):
        return True
    if re.search(rf"^{heading}\d+\.\d+\.\d+", content, re.MULTILINE):
        return False
    # Default to True if no version entries are found yet
    return True


def _handle_python_version(config, open_file):
    """Handles version detection for Python packages.

    Checks __init__.py first, then falls back to version.py (eg:
    netjsonconfig, netdiff).
    """
    project_name = get_package_name_from_setup(open_file=open_file)
    if not project_name:
        return
    package_directories = [project_name.replace("-", "_")]
    package_directories.extend(
        package.replace(".", os.sep)
        for package in find_packages()
        if package.replace(".", os.sep) not in package_directories
    )
    for package_directory in package_directories:
        candidate_files = [
            os.path.join(package_directory, "__init__.py"),
            os.path.join(package_directory, "version.py"),
        ]
        for version_path in candidate_files:
            if not os.path.exists(version_path):
                continue
            with open_file(version_path, "r") as f:
                content = f.read()
                version_match = re.search(r"^VERSION\s*=\s*\((.*)\)", content, re.M)
                if version_match:
                    try:
                        version_tuple = ast.literal_eval(f"({version_match.group(1)})")
                    except (ValueError, SyntaxError, TypeError):
                        continue
                    if not isinstance(version_tuple, tuple) or len(version_tuple) < 3:
                        continue
                    config["version_path"] = version_path
                    config["CURRENT_VERSION"] = list(version_tuple)
                    return


def _handle_npm_version(config, open_file):
    """Handles version detection for NPM packages."""
    if not os.path.exists("package.json"):
        return
    with open_file("package.json", "r") as f:
        content = json.load(f)
        version_str = content.get("version")
        if not version_str:
            return
        config["version_path"] = "package.json"
        try:
            if "-" in version_str:
                version_tuple, version_type = version_str.split("-", 1)
            elif "_" in version_str:
                version_tuple, version_type = version_str.split("_", 1)
            else:
                version_tuple, version_type = version_str, "final"
            parts = version_tuple.split(".")
            if len(parts) != 3:
                raise ValueError(
                    f"Version '{version_str}' does not have expected 3 parts (X.Y.Z)"
                )
            config["CURRENT_VERSION"] = [
                int(parts[0]),
                int(parts[1]),
                int(parts[2]),
                version_type,
            ]
        except (ValueError, SyntaxError):
            config["CURRENT_VERSION"] = None


def _handle_docker_version(config, open_file):
    """Handles version detection for docker-openwisp.

    docker-openwisp stores its canonical release version in
    images/common/openwisp/VERSION and bumps it via ``make bump``.
    """
    version_path = os.path.join("images", "common", "openwisp", "VERSION")
    if not os.path.exists(version_path):
        return
    # Record the path even if the file is empty or malformed, so bump_version
    # can still recover via ``make bump`` after a manual version entry.
    config["version_path"] = version_path
    with open_file(version_path, "r") as f:
        version_str = f.read().strip()
    if not version_str:
        return
    try:
        parts = version_str.split(".")
        if len(parts) != 3:
            raise ValueError(
                f"Version '{version_str}' does not have expected 3 parts (X.Y.Z)"
            )
        if not all(part.isdecimal() for part in parts):
            raise ValueError(f"Version '{version_str}' has non-numeric parts")
        # Strings preserve zero-padded components, e.g. "26.09.0"
        config["CURRENT_VERSION"] = [*parts, "final"]
    except (ValueError, SyntaxError):
        config["CURRENT_VERSION"] = None


def _handle_ansible_version(config, open_file):
    """Handles version detection for Ansible packages."""
    version_py_path = os.path.join("templates", "openwisp2", "version.py")
    if not os.path.exists(version_py_path):
        return
    with open_file(version_py_path, "r") as f:
        content = f.read()
        version_match = re.search(
            r"^__openwisp_version__\s*=\s*['\"]([^'\"]+)['\"]",
            content,
            re.MULTILINE,
        )
        if not version_match:
            return
        config["version_path"] = version_py_path
        try:
            version_str = version_match.group(1)
            parts = version_str.split(".")
            if len(parts) != 3:
                raise ValueError(
                    f"Version '{version_str}' does not have expected 3 parts (X.Y.Z)"
                )
            if not all(part.isdecimal() for part in parts):
                raise ValueError(f"Version '{version_str}' has non-numeric parts")
            # Strings preserve zero-padded components, e.g. "26.09.0"
            config["CURRENT_VERSION"] = [*parts, "final"]
        except (ValueError, SyntaxError):
            config["CURRENT_VERSION"] = None


def _handle_generic_version(config, open_file):
    """Handles version detection for packages using a root VERSION file."""
    with open_file("VERSION", "r") as f:
        version_str = f.read().strip()
        if not version_str:
            return
        config["version_path"] = "VERSION"
        try:
            parts = version_str.split(".")
            if len(parts) != 3:
                raise ValueError(
                    f"Version '{version_str}' does not have expected 3 parts (X.Y.Z)"
                )
            config["CURRENT_VERSION"] = [
                int(parts[0]),
                int(parts[1]),
                int(parts[2]),
                "final",
            ]
        except (ValueError, SyntaxError):
            config["CURRENT_VERSION"] = None


# Maps package types to their version detection handlers
PACKAGE_VERSION_HANDLERS = {
    "python": _handle_python_version,
    "npm": _handle_npm_version,
    "docker": _handle_docker_version,
    "ansible": _handle_ansible_version,
    "generic": _handle_generic_version,
}


def get_origin_repo():
    """Return the GitHub repository name without transport credentials."""
    try:
        origin_url = (
            subprocess.check_output(["git", "remote", "get-url", "origin"])
            .decode("utf-8")
            .strip()
        )
        if "://" in origin_url:
            repo_path = urlsplit(origin_url).path
        else:
            repo_path = origin_url.rsplit(":", 1)[-1]
        return "/".join(repo_path.rstrip("/").removesuffix(".git").split("/")[-2:])
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None


def load_config(*, open_file=None):
    """Loads configuration from project files and git."""
    config = {"repo": get_origin_repo()}
    open_file = open_file or open
    config["version_path"] = None
    config["CURRENT_VERSION"] = None
    config["package_type"] = get_package_type_from_setup()
    # Use handler function if available for the detected package type
    handler = PACKAGE_VERSION_HANDLERS.get(config["package_type"])
    if handler:
        handler(config, open_file)

    possible_changelog_names = [
        "CHANGES.rst",
        "CHANGELOG.rst",
        "CHANGES.md",
        "CHANGELOG.md",
    ]
    found_changelog = None
    for name in possible_changelog_names:
        if os.path.exists(name):
            found_changelog = name
            break

    if found_changelog:
        config["changelog_path"] = found_changelog
        config["changelog_format"] = "md" if found_changelog.endswith(".md") else "rst"
    else:
        raise FileNotFoundError(
            "Error: Changelog file is required. Could not find CHANGES.rst, "
            "CHANGELOG.rst, CHANGES.md, or CHANGELOG.md."
        )

    config["changelog_uses_version_prefix"] = detect_changelog_style(
        config["changelog_path"], open_file=open_file
    )

    return config
