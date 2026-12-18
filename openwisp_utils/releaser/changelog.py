import importlib.resources as pkg_resources
import logging
import os
import re
import string
import subprocess
import sys
import tempfile

import questionary

from .constants import ISSUE_REFERENCE_KEYWORDS, MAIN_BRANCHES, MARKDOWN_HEADING
from .utils import (
    _call_docstrfmt,
    branch_exists,
    get_current_branch,
    remote_branch_exists,
)

logger = logging.getLogger(__name__)
CHANGELOG_BODY_MARKER = "OW_CHANGELOG_BODY:"
BACKPORT_MARKER_PATTERN = re.compile(r"\s*\[backport\s+\d+(?:\.\d+)*\]")
FEATURE_TAG_PATTERN = re.compile(r"v?(\d+)\.(\d+)\.0")
CHERRY_PICK_PATTERN = re.compile(
    r"^\(cherry picked from commit ([0-9a-f]{7,40})\)$",
    re.IGNORECASE | re.MULTILINE,
)
# After docstrfmt, '=' starts a parent-level section and '-' starts a sibling
# release-level section. Leave any explicit targets attached to their heading.
RST_HEADING_START = r"\n\n(?:\.\. _[^\n]+:[ \t]*\n\n)*\S[^\n]*\n"
RST_SECTION_END = rf"(?={RST_HEADING_START}(?:-{{2,}}|={{2,}})$|\Z)"


def _get_changelog_line_content(line):
    stripped_line = line.strip()
    if stripped_line.startswith(CHANGELOG_BODY_MARKER):
        return stripped_line.removeprefix(CHANGELOG_BODY_MARKER).strip()
    return stripped_line


def _convert_markdown_links_to_rst(text):
    return re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"`\1 <\2>`__", text)


def find_cliff_config():
    # Locates the cliff.toml file packaged within 'openwisp_utils'.
    try:
        with pkg_resources.as_file(
            pkg_resources.files("openwisp_utils").joinpath("cliff.toml")
        ) as config_path:
            if os.path.exists(config_path):
                return str(config_path)
            else:
                return None
    except Exception as e:
        print("\n--- FATAL ERROR ---", file=sys.stderr)
        print(
            "Could not locate 'cliff.toml' inside the installed package.",
            file=sys.stderr,
        )
        print(f"The specific error was: {type(e).__name__}: {e}", file=sys.stderr)
        print("\n--- TROUBLESHOOTING ---", file=sys.stderr)
        print(
            "Ensure 'openwisp_utils' was installed correctly with the data file.",
            file=sys.stderr,
        )
        print("--------------------------\n", file=sys.stderr)
        return None


def _get_latest_feature_release_tag():
    result = subprocess.run(
        ["git", "tag", "--merged", "HEAD"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    latest = None
    for tag in result.stdout.splitlines():
        tag = tag.strip()
        match = FEATURE_TAG_PATTERN.fullmatch(tag)
        if not match:
            continue
        version = (int(match.group(1)), int(match.group(2)))
        if latest is None or version > latest[0]:
            branch = f"{match.group(1)}.{match.group(2)}"
            latest = (version, tag, branch)
    if latest is None:
        return None, None
    return latest[1], latest[2]


def _get_stable_branch_ref(branch_name):
    remote_ref = f"refs/remotes/origin/{branch_name}"
    local_ref = f"refs/heads/{branch_name}"
    origin = subprocess.run(
        ["git", "remote", "get-url", "origin"],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    remote_confirmed_absent = False
    branch_errors = (
        subprocess.CalledProcessError,
        subprocess.TimeoutExpired,
        RuntimeError,
    )
    if origin.returncode == 0:
        try:
            if remote_branch_exists(branch_name):
                try:
                    subprocess.run(
                        [
                            "git",
                            "fetch",
                            "--no-tags",
                            "origin",
                            f"+refs/heads/{branch_name}:{remote_ref}",
                        ],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        timeout=30,
                        check=True,
                    )
                except branch_errors as error:
                    try:
                        remote_confirmed_absent = not remote_branch_exists(branch_name)
                    except branch_errors:
                        remote_confirmed_absent = False
                    if not remote_confirmed_absent:
                        logger.warning(
                            f"Warning: Failed to fetch stable branch "
                            f"'{branch_name}': {error}"
                        )
            else:
                remote_confirmed_absent = True
        except branch_errors as error:
            logger.warning(
                f"Warning: Failed to fetch stable branch '{branch_name}': {error}"
            )
    if not remote_confirmed_absent:
        result = subprocess.run(
            ["git", "show-ref", "--verify", "--quiet", remote_ref],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if result.returncode > 1:
            raise subprocess.CalledProcessError(result.returncode, result.args)
        if result.returncode == 0:
            return remote_ref
    if branch_exists(branch_name):
        return local_ref
    return None


def _resolve_commit_hash(commit_hash):
    disambiguated = subprocess.run(
        ["git", "rev-parse", f"--disambiguate={commit_hash}"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    candidates = [
        line.strip()
        for line in disambiguated.stdout.splitlines()
        if len(line.strip()) == 40
    ]
    if disambiguated.returncode != 0 or not candidates:
        return None
    checked = subprocess.run(
        ["git", "cat-file", "--batch-check=%(objecttype) %(objectname)"],
        input="\n".join(candidates) + "\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if checked.returncode != 0:
        return None
    commits = []
    for line in checked.stdout.splitlines():
        object_type, _, object_name = line.partition(" ")
        if object_type == "commit" and len(object_name) == 40:
            commits.append(object_name.lower())
    if len(commits) == 1:
        return commits[0]
    return None


def get_backported_commits():
    try:
        if get_current_branch() not in MAIN_BRANCHES:
            return []
        latest_tag, stable_branch = _get_latest_feature_release_tag()
        if not latest_tag:
            return []
        stable_ref = _get_stable_branch_ref(stable_branch)
        if not stable_ref:
            return []
        shallow = subprocess.run(
            ["git", "rev-parse", "--is-shallow-repository"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        if shallow.stdout.strip() == "true":
            logger.warning(
                "Warning: Automatic backport exclusion is skipped in shallow "
                "repositories. Check for duplicate fixes during changelog review."
            )
            return []
        result = subprocess.run(
            [
                "git",
                "log",
                "--encoding=UTF-8",
                "--format=%B",
                f"^refs/tags/{latest_tag}",
                stable_ref,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=True,
        )
    except subprocess.CalledProcessError as error:
        logger.warning(f"Warning: Failed to detect backported commits: {error}")
        return []
    commits = []
    for match in CHERRY_PICK_PATTERN.finditer(result.stdout):
        commit_hash = match.group(1).lower()
        if len(commit_hash) < 40:
            resolved_hash = _resolve_commit_hash(commit_hash)
            if not resolved_hash:
                logger.warning(
                    f"Warning: Could not resolve cherry-picked commit '{commit_hash}'."
                )
                continue
            commit_hash = resolved_hash
        if commit_hash not in commits:
            commits.append(commit_hash)
    return commits


def run_git_cliff(version=None, *, pull=True):
    """Runs git-cliff for untagged commits on the current branch."""
    config_path = find_cliff_config()
    if not config_path:
        print(
            "Error: Path to cliff.toml was not found or provided.",
            file=sys.stderr,
        )
        sys.exit(1)
    # Pull latest tags before calculating changelog
    if pull:
        try:
            subprocess.run(
                ["git", "pull", "--tags"],
                capture_output=True,
                text=True,
                check=True,
            )
        except subprocess.CalledProcessError as e:
            print(f"Warning: Failed to pull tags: {e.stderr}", file=sys.stderr)
    # Run git-cliff to calculate changelog
    try:
        cmd = [
            "git",
            "cliff",
            "--unreleased",
            "--use-branch-tags",
            "--config",
            config_path,
        ]
        backported_commits = get_backported_commits()
        if backported_commits:
            skip_commits = []
            configured_skip = os.environ.get("GIT_CLIFF_SKIP_COMMIT")
            if configured_skip:
                skip_commits.append(configured_skip)
            for commit_hash in backported_commits:
                if commit_hash not in skip_commits:
                    skip_commits.append(commit_hash)
            for commit_hash in skip_commits:
                cmd.extend(["--skip-commit", commit_hash])
        if version:
            cmd.extend(["--tag", version])

        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=True,
        )
        return result.stdout
    except FileNotFoundError:
        print("Error: 'git' or 'git-cliff' command not found.", file=sys.stderr)
        sys.exit(1)
    except subprocess.CalledProcessError as e:
        print(f"Error running 'git cliff': {e.stderr}", file=sys.stderr)
        sys.exit(1)


def _clean_commit_metadata(lines):
    cleaned_lines = []
    skip_dependabot_metadata = False
    dependabot_metadata_start = re.compile(r"^\s*---\s*$")
    issue_reference = r"(?:#\d+|`#\d+\s+<[^>]+>`_)"
    issue_reference_pattern = re.compile(
        rf"^\s*(?:{'|'.join(ISSUE_REFERENCE_KEYWORDS)})\s+{issue_reference}"
        rf"(?:\s+{issue_reference})*\s*$",
        re.IGNORECASE,
    )
    trailer_pattern = re.compile(
        r"^\s*(?:Signed-off-by|Co-authored-by):|cherry picked from commit",
        re.IGNORECASE,
    )
    for index, line in enumerate(lines):
        line, backport_marker_count = BACKPORT_MARKER_PATTERN.subn("", line)
        if backport_marker_count:
            line = line.rstrip()
        is_body_line = line.strip().startswith(CHANGELOG_BODY_MARKER)
        stripped_line = _get_changelog_line_content(line)
        if backport_marker_count and stripped_line in ("", "-"):
            continue
        if skip_dependabot_metadata:
            if stripped_line == "...":
                skip_dependabot_metadata = False
            continue
        if is_body_line and stripped_line == "updated-dependencies:":
            skip_dependabot_metadata = True
            continue
        if is_body_line and dependabot_metadata_start.match(stripped_line):
            has_dependabot_metadata = False
            for remaining_line in lines[index + 1 :]:  # noqa: E203
                if not remaining_line.strip().startswith(CHANGELOG_BODY_MARKER):
                    break
                remaining_content = _get_changelog_line_content(remaining_line)
                if remaining_content == "updated-dependencies:":
                    has_dependabot_metadata = True
                    break
                if remaining_content:
                    break
            if has_dependabot_metadata:
                skip_dependabot_metadata = True
                continue
        if is_body_line and len(stripped_line) > 3 and set(stripped_line) == {"-"}:
            continue
        if trailer_pattern.search(stripped_line):
            continue
        if is_body_line and issue_reference_pattern.fullmatch(stripped_line):
            continue
        cleaned_lines.append(line)
    return cleaned_lines


def _format_commit_body_lines(lines, changelog_format="rst"):
    formatted_lines = []
    previous_line_was_body = False
    for line in lines:
        stripped_line = line.strip()
        if stripped_line.startswith(CHANGELOG_BODY_MARKER):
            body_line = stripped_line.removeprefix(CHANGELOG_BODY_MARKER).strip()
            if body_line:
                if changelog_format == "rst":
                    body_line = _convert_markdown_links_to_rst(body_line)
                if not previous_line_was_body and formatted_lines[-1:] != [""]:
                    formatted_lines.append("")
                formatted_lines.append(f"  {body_line}")
                previous_line_was_body = True
            elif previous_line_was_body and formatted_lines[-1:] != [""]:
                formatted_lines.append("")
            continue
        if previous_line_was_body and stripped_line.startswith("- "):
            formatted_lines.append("")
        formatted_lines.append(line)
        previous_line_was_body = False
    return formatted_lines


def process_changelog(changelog_text, changelog_format="rst"):
    """Processes raw changelog text to reorder and clean the Dependencies section."""
    lines = _format_commit_body_lines(
        _clean_commit_metadata(changelog_text.splitlines()), changelog_format
    )

    # Iterate through the lines to find the start and end of the section
    # to isolate it for Dependency processing
    dep_start_index = -1
    dep_end_index = -1
    section_separator = ""

    for i, line in enumerate(lines):
        if line.strip() == "Dependencies":
            dep_start_index = i
            if i + 1 < len(lines):
                section_separator = lines[i + 1]
            continue

        # Dependencies section is over when we find the header for the next section
        if dep_start_index != -1 and i > dep_start_index + 1:
            stripped_line = line.strip()
            # Check if the line is a header section
            if (
                len(stripped_line) > 3
                and len(set(stripped_line)) == 1
                and stripped_line[0] in ["~", "+", "=", "-"]
            ):
                dep_end_index = i - 1
                break

    # If the file ends mid-section, mark the end right to the bottom
    if dep_start_index != -1 and dep_end_index == -1:
        dep_end_index = len(lines)

    # If no Dependencies section was found, just return
    if dep_start_index == -1:
        return "\n".join(lines).strip()

    lines_before_deps = lines[:dep_start_index]
    dependency_lines_start = dep_start_index + 2
    dependency_lines = lines[dependency_lines_start:dep_end_index]
    lines_after_deps = lines[dep_end_index:]

    bumped_dependencies = {}
    other_dependencies = []

    # Regex to match dependency updates
    # 'Update [package] requirement from [old] to [new]'
    dep_update_pattern = re.compile(
        r"-\s*(?:Update|Bump)\s+`?`?([\w-]+)`?`?\s+requirement.*to\s+([~<>=!0-9a-zA-Z.,-]+)"
    )

    current_entry = None
    for line in dependency_lines:
        match = dep_update_pattern.search(line)
        if match:
            package_name = match.group(1)
            version_spec = match.group(2)
            final_version_spec = version_spec.split(",")[-1]
            current_entry = [f"- Bumped ``{package_name}{final_version_spec}``"]
            bumped_dependencies[package_name] = current_entry
        elif line.startswith("- "):
            current_entry = [line]
            other_dependencies.append(current_entry)
        else:
            if current_entry is not None:
                current_entry.append(line)
            elif line.strip():
                other_dependencies.append([line])

    final_lines = lines_before_deps
    final_lines.append(lines[dep_start_index])
    final_lines.append(section_separator)

    for dependency_entry in sorted(bumped_dependencies.values()):
        final_lines.extend(dependency_entry)
    for dependency_entry in other_dependencies:
        final_lines.extend(dependency_entry)

    # new line after Dependencies section
    if lines_after_deps:
        final_lines.append("")

    final_lines.extend(lines_after_deps)

    return "\n".join(final_lines)


def format_rst_block(content):
    """Formats a RST content using a temporary file."""
    temp_file_path = None
    header_for_formatting = "Changelog\n=========\n\n"
    content_with_header = header_for_formatting + content

    try:
        with tempfile.NamedTemporaryFile(mode="w+", delete=False, suffix=".rst") as tf:
            temp_file_path = tf.name
            tf.write(content_with_header)

        _call_docstrfmt(temp_file_path)

        with open(temp_file_path, "r") as tf:
            formatted_full_content = tf.read()

        formatted_block = formatted_full_content.replace(
            header_for_formatting, "", 1
        ).strip()
        return formatted_block

    except subprocess.CalledProcessError as e:
        print(
            "\n❌ ERROR: Could not format changelog content with `docstrfmt`.",
            file=sys.stderr,
        )
        print("Linter output:", file=sys.stderr)
        indented_stderr = "\n".join(
            [f"    {line}" for line in e.stderr.strip().split("\n")]
        )
        print(indented_stderr, file=sys.stderr)
        print(
            "\nThis is likely due to a syntax error in the generated changelog from git-cliff."
        )
        decision = questionary.confirm(
            "Continue with the unformatted changelog? You can fix the syntax manually later.",
            default=True,
        ).ask()

        if decision:
            return content.strip()
        else:
            print("\n❌ Release process aborted by user.")
            sys.exit(1)
    finally:
        if temp_file_path and os.path.exists(temp_file_path):
            os.remove(temp_file_path)


def get_release_block_from_file(config, version):
    """Reads the entire changelog file and extracts the block for a specific version."""
    changelog_path = config["changelog_path"]
    is_md = changelog_path.endswith(".md")
    prefix = "Version " if config.get("changelog_uses_version_prefix", True) else ""
    with open(changelog_path, "r", encoding="utf-8") as f:
        if not is_md:
            match = re.search(
                rf"^{re.escape(prefix + version)}(?=[ \t\n])[^\n]*\n-{{2,}}$"
                rf"(?s:.*?){RST_SECTION_END}",
                f.read(),
                re.MULTILINE,
            )
            return match[0].strip() if match else None
        lines = f.readlines()

    release_lines = []
    in_release_block = False
    start_pattern = re.compile(
        rf"^{MARKDOWN_HEADING}{re.escape(prefix + version)}(?=[ \t\n]|$)"
    )
    # An older entry may use a different prefix from the current release.
    next_version_regex = re.compile(
        rf"^{MARKDOWN_HEADING}(?:Version[ \t]+)?\d+\.\d+\.\d+"
    )

    for line in lines:
        if not in_release_block and start_pattern.match(line):
            in_release_block = True
            release_lines.append(line)
            continue
        # Stop if we are in a block and find the next version header
        if in_release_block and next_version_regex.match(line):
            break
        if in_release_block:
            release_lines.append(line)

    return "".join(release_lines).strip() if release_lines else None


def update_changelog_file(
    changelog_path, new_block, is_port=False, *, start_unreleased=False
):
    # Updates the changelog file for all release types.
    # - For a feature release, it replaces the entire [Unreleased] section with the new content.
    # - For a ported bugfix, it inserts the new block in descending version order.

    is_md = changelog_path.endswith(".md")
    try:
        with open(changelog_path, "r", encoding="utf-8") as f:
            content = f.read()
    except FileNotFoundError:
        content = "# Change log\n\n" if is_md else "Changelog\n=========\n\n"
    else:
        if not is_md and content.strip():
            # Docutils assigns depths in order of first appearance. Normalize
            # existing sections before introducing new heading adornments.
            try:
                content = _call_docstrfmt(changelog_path, raw_output=True).stdout
            except subprocess.CalledProcessError as e:
                raise RuntimeError(
                    f"Could not format {changelog_path} before updating it:\n{e.stderr}"
                ) from e
            if not content.strip():
                raise RuntimeError(
                    f"docstrfmt produced no output for {changelog_path}. "
                    "Check whether the file is excluded from formatting."
                )

    # Fenced examples can look like release headings and be overwritten.
    if is_md and re.search(r"(?m)^ {0,3}(?:`{3,}|~{3,})", content):
        raise RuntimeError(
            f"{changelog_path} contains fenced code. Update the changelog manually."
        )

    # Markdown may escape the brackets to prevent a reference link.
    markdown_marker = r"\\?\[Unreleased\\?\]"
    version_heading = r"(?:Version[ \t]+)?\d+\.\d+\.\d+[^\n]*"
    rst_unreleased_title = r"(?:(?:Version[ \t]+)?\S+[ \t]+)?\[Unreleased\][ \t]*"
    rst_release_heading = rf"{version_heading}\n-{{2,}}[ \t]*$"
    if not is_md:
        punctuation = re.escape(string.punctuation)
        rst_headings = re.compile(
            rf"^(?:{version_heading}|{rst_unreleased_title})\n([{punctuation}])\1+[ \t]*$",
            re.IGNORECASE | re.MULTILINE,
        )
        if any(match[1] != "-" for match in rst_headings.finditer(content)):
            raise RuntimeError(
                f"Release headings in {changelog_path} must be direct subsections "
                "of the changelog title. Update the changelog manually."
            )
    unreleased_block_regex_str = (
        rf"^{MARKDOWN_HEADING}(?:(?:Version[ \t]+)?\S+[ \t]+)?"
        rf"{markdown_marker}(?:.|\n)*?(?=\n{MARKDOWN_HEADING}|\Z)"
        if is_md
        else rf"^{rst_unreleased_title}\n-{{2,}}[ \t]*$(?s:.*?){RST_SECTION_END}"
    )
    unreleased_block_regex = re.compile(
        unreleased_block_regex_str, re.IGNORECASE | re.MULTILINE
    )
    unreleased_match = unreleased_block_regex.search(content)

    if unreleased_match and start_unreleased:
        raise RuntimeError(
            f"{changelog_path} already has an unreleased section. Review it before bumping to alpha."
        )

    release_heading = (
        rf"{MARKDOWN_HEADING}{version_heading}" if is_md else rst_release_heading
    )
    first_release = re.search(
        rf"^{release_heading}", content, re.MULTILINE | re.IGNORECASE
    )
    if start_unreleased and not first_release:
        raise RuntimeError(f"Could not find a release heading in {changelog_path}.")
    if first_release and (
        start_unreleased or (not is_md and not is_port and not unreleased_match)
    ):
        # Keep the preamble outside the block that the next release will replace.
        insertion_point = first_release.start()
        new_content = (
            content[:insertion_point].rstrip()
            + "\n\n"
            + new_block.strip()
            + "\n\n"
            + content[insertion_point:]
        )
    elif not unreleased_match and (not is_port or is_md or not first_release):
        # Fallback if no [Unreleased] section is found: insert after the main title.
        lines = content.splitlines(keepends=True)
        header_end_index = 1
        if len(lines) > 1 and ("===" in lines[1] or "---" in lines[1]):
            header_end_index = 2
        while len(lines) > header_end_index and not lines[header_end_index].strip():
            header_end_index += 1
        lines.insert(header_end_index, new_block.strip() + "\n\n")
        new_content = "".join(lines)
    elif is_port:
        # For a bugfix port, insert the new block before the first lower release version.
        version_header_regex = re.compile(
            (
                rf"^{MARKDOWN_HEADING}(?:Version\s+)?(\d+)\.(\d+)\.(\d+)[^\n]*"
                if is_md
                else r"^(?:Version\s+)?(\d+)\.(\d+)\.(\d+)[^\n]*"
            ),
            re.MULTILINE,
        )
        version_match = version_header_regex.search(new_block)
        if version_match:
            version = tuple(map(int, version_match.groups()))
            history_end = len(content)
            if not is_md:
                history_start = (unreleased_match or first_release).start()
                next_parent = re.compile(
                    rf"{RST_HEADING_START}={{2,}}$", re.MULTILINE
                ).search(content, history_start)
                if next_parent:
                    history_end = next_parent.start()
            release_matches = [
                match
                for match in version_header_regex.finditer(content, 0, history_end)
                if not re.search(markdown_marker, match.group(), re.IGNORECASE)
            ]
            insertion_point = next(
                (
                    match.start()
                    for match in release_matches
                    if tuple(map(int, match.groups())) < version
                ),
                history_end,
            )
        elif unreleased_match:
            insertion_point = unreleased_match.end()
        else:
            insertion_point = first_release.start()
        new_content = (
            content[:insertion_point].rstrip()
            + "\n\n"
            + new_block.strip()
            + "\n\n"
            + content[insertion_point:].lstrip("\n")
        )
    else:
        # For a feature release, REPLACE the entire [Unreleased] block.
        # We add a newline to the replacement to ensure there's a blank line
        # between the new block and the next version.
        replacement = new_block.strip() + "\n"
        start, end = unreleased_match.span()
        new_content = content[:start] + replacement + content[end:]

    # Clean up any triple newlines to ensure clean formatting
    final_content = re.sub(r"\n\n\n+", "\n\n", new_content.strip()) + "\n"

    with open(changelog_path, "w", encoding="utf-8") as f:
        f.write(final_content)


def start_unreleased_section(config, version):
    prefix = "Version " if config.get("changelog_uses_version_prefix", True) else ""
    heading = f"{prefix}{version} [unreleased]"
    if config["changelog_format"] == "md":
        heading = f"## {heading}"
    else:
        heading = f"{heading}\n{'-' * len(heading)}"
    update_changelog_file(
        config["changelog_path"],
        f"{heading}\n\nWork in progress.",
        start_unreleased=True,
    )
