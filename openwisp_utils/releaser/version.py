import json
import os
import re
import subprocess
import sys

import questionary


def get_current_version(config):
    # Parses the CURRENT_VERSION which comes from the version_path file
    # Returns the version string (e.g., "1.2.0") or None if CURRENT_VERSION is not set.
    current_version = config.get("CURRENT_VERSION")
    if not current_version:
        # Return None if CURRENT_VERSION is missing, allowing the main script to handle it
        return None, None
    try:
        major, minor, patch = (
            current_version[0],
            current_version[1],
            current_version[2],
        )
        version_type = current_version[3] if len(current_version) > 3 else "final"
        return f"{major}.{minor}.{patch}", version_type
    except IndexError:
        raise RuntimeError(
            f"The VERSION tuple {current_version} does not appear to have at least three elements."
        )


def _bump_with_regex(content, pattern, replacement, version_path, error_msg):
    """Helper to bump version using regex substitution."""
    new_content, count = re.subn(
        pattern,
        replacement,
        content,
        count=1,
        flags=re.MULTILINE,
    )
    if count == 0:
        raise RuntimeError(f"Failed to find and bump {error_msg} in {version_path}.")
    return new_content


def _bump_python_version(content, new_version, version_path, version_type="final"):
    """Handles version bumping for Python packages."""
    major, minor, patch = new_version.split(".")
    new_tuple_string = f'({major}, {minor}, {patch}, "{version_type}")'
    return _bump_with_regex(
        content,
        r"^VERSION\s*=\s*\(.*\)",
        f"VERSION = {new_tuple_string}",
        version_path,
        "VERSION tuple",
    )


def _bump_npm_version(content, new_version, version_path, version_type="final"):
    """Handles version bumping for NPM packages."""
    try:
        data = json.loads(content)
    except json.JSONDecodeError as e:
        raise ValueError(f"Malformed JSON in {version_path}: {e}") from e
    data["version"] = (
        new_version if version_type == "final" else f"{new_version}-{version_type}"
    )
    return json.dumps(data, indent=2) + "\n"


def _bump_docker_version(content, new_version, version_path):
    """Handles version bumping for docker-openwisp.

    Delegates to docker-openwisp's canonical ``make bump`` target so the
    releaser does not need to know how the version is stored on disk.
    Verifies the canonical VERSION file was updated, then returns ``None``
    so the caller skips the write-back (``make bump`` already wrote it).
    """
    try:
        subprocess.run(
            ["make", "bump", f"VERSION={new_version}"],
            check=True,
            capture_output=True,
            text=True,
        )
    except subprocess.CalledProcessError as e:
        # Surface Make's output so the failure is diagnosable.
        raise RuntimeError(
            f"`make bump VERSION={new_version}` failed:\n{e.stdout}{e.stderr}"
        ) from e
    except FileNotFoundError as e:
        raise RuntimeError(
            "`make` is required to bump docker-openwisp but was not found on PATH."
        ) from e
    # A zero-exit ``make bump`` does not guarantee the file changed; verify it
    # so a no-op target cannot silently produce a stale release.
    with open(version_path, "r") as f:
        bumped_version = f.read().strip()
    if bumped_version != new_version:
        raise RuntimeError(
            f"`make bump VERSION={new_version}` completed but {version_path} "
            f"contains {bumped_version!r}."
        )
    return None


def _bump_ansible_version(content, new_version, version_path):
    """Handles version bumping for Ansible packages."""
    return _bump_with_regex(
        content,
        r'^__openwisp_version__\s*=\s*["\']([^"\']+)["\']',
        f'__openwisp_version__ = "{new_version}"',
        version_path,
        "__openwisp_version__",
    )


def _bump_generic_version(content, new_version, version_path):
    """Handles version bumping for packages using a root VERSION file."""
    return f"{new_version}\n"


# Maps package types to their version bump handlers
VERSION_BUMP_HANDLERS = {
    "python": _bump_python_version,
    "npm": _bump_npm_version,
    "docker": _bump_docker_version,
    "ansible": _bump_ansible_version,
    "generic": _bump_generic_version,
}


def bump_version(config, new_version):
    """Return whether the version was updated automatically."""
    return bool(bump_version_files(config, new_version))


def bump_version_files(config, new_version, *, alpha=False):
    """Update the version and return its files for callers that commit selected paths."""
    version_path = config.get("version_path")
    package_type = config.get("package_type")
    if not version_path:
        # version bumping was not performed
        return []
    try:
        new_version_parts = new_version.split(".")
        if len(new_version_parts) != 3:
            raise ValueError("Version must be in the format X.Y.Z")
    except ValueError as e:
        print(f"Error: Invalid version format. {e}", file=sys.stderr)
        sys.exit(1)
    with open(version_path, "r") as f:
        content = f.read()
    handler = VERSION_BUMP_HANDLERS.get(package_type)
    if not handler:
        raise RuntimeError(f"Unknown package type: {package_type}")
    if alpha:
        if not supports_alpha(config):
            raise ValueError(
                f"The {package_type} version file cannot store an alpha version."
            )
        new_content = handler(content, new_version, version_path, version_type="alpha")
    else:
        new_content = handler(content, new_version, version_path)
    paths = [version_path]
    if package_type == "npm":
        paths.extend(_update_npm_lockfiles(json.loads(new_content)["version"]))
    # A handler may return None to signal it already wrote the file itself
    # (e.g. docker-openwisp delegates the write to ``make bump``).
    if new_content is not None:
        with open(version_path, "w") as f:
            f.write(new_content)
    return paths


def _increment(component):
    """Increments a version component, preserving its zero-padded width."""
    return str(int(component) + 1).zfill(len(component))


def determine_new_version(current_version_str, current_type, is_bugfix):
    """Automatically determines the new version based on the current version and branch."""
    if not current_version_str:
        return questionary.text(
            "Could not determine the current version. Please enter the new version:"
        ).ask()

    major, minor, patch = current_version_str.split(".")

    if current_type != "final":
        # If the current version is not final, suggest the same version
        suggested_version = f"{major}.{minor}.{patch}"
    elif is_bugfix:
        # Bump patch for bugfix branches
        suggested_version = f"{major}.{minor}.{_increment(patch)}"
    else:
        # Bump minor for main branches
        suggested_version = f"{major}.{_increment(minor)}.0"

    print(f"\nSuggesting new version: {suggested_version}")
    use_suggested = questionary.confirm(
        "Do you want to use this version?", default=True
    ).ask()

    if use_suggested:
        return suggested_version
    else:
        return questionary.text("Please enter the desired version:").ask()


def supports_alpha(config):
    return config.get("package_type") in {"python", "npm"}


def _update_npm_lockfiles(version):
    names = ("package-lock.json", "npm-shrinkwrap.json")
    tracked = subprocess.run(
        ["git", "ls-files", "--full-name", "-z", "--", *names],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split("\0")
    paths = [name for name in names if name in tracked]
    for path in paths:
        if os.path.islink(path):
            raise RuntimeError(f"{path} is a symlink. Use a regular npm lockfile.")
    for path in paths:
        _update_npm_lock_version(path, version)
    return paths


def _update_npm_lock_version(path, version):
    """Update root metadata without running npm lifecycle scripts or resolving dependencies."""

    # Read and write through one descriptor without following a replaced link.
    def opener(filename, flags):
        return os.open(filename, flags | getattr(os, "O_NOFOLLOW", 0))

    with open(path, "r+", encoding="utf-8", opener=opener) as lockfile:
        try:
            lock = json.load(lockfile)
        except json.JSONDecodeError as e:
            raise RuntimeError(f"Malformed JSON in {path}: {e}") from e
        lock["version"] = version
        # Lockfile versions 2 and 3 record the root package under the empty path.
        if "" in lock.get("packages", {}):
            lock["packages"][""]["version"] = version
        content = json.dumps(lock, indent=2, ensure_ascii=False) + "\n"
        lockfile.seek(0)
        lockfile.write(content)
        lockfile.truncate()
