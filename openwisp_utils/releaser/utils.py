import json
import re
import subprocess
import sys
import time

import pypandoc
import questionary
import requests


class SkipSignal(Exception):
    """Signal that the user has chosen to skip an operation."""

    pass


def retryable_request(*, before_retry=None, allowed_status=(), **kwargs):
    """Executes a requests call and provides a retry/skip/abort prompt on failure."""
    kwargs.setdefault("timeout", 30)
    while True:
        try:
            response = requests.request(**kwargs)
            if allowed_status and response.status_code in allowed_status:
                return response
            response.raise_for_status()
            return response
        except requests.RequestException as e:
            error_message = str(e)
            if e.response is not None:
                try:
                    data = e.response.json()
                    details = data.get("message")
                    if not details:
                        error_obj = data.get("error")
                        if isinstance(error_obj, dict):
                            details = error_obj.get("message")

                    if details:
                        error_message = f"{e}\n      └── Details: {details}"
                except requests.JSONDecodeError:
                    pass

            print(f"\n❌ Network error: {error_message}", file=sys.stderr)
            decision = questionary.select(
                "An error occurred. What would you like to do?",
                choices=["Retry", "Skip", "Abort"],
            ).ask()

            if decision == "Retry":
                time.sleep(1)
                if before_retry:
                    existing = before_retry()
                    if existing:
                        return existing
                continue
            elif decision == "Skip":
                raise SkipSignal("User chose to skip this operation.")
            else:  # Abort
                print("\n❌ Operation aborted by user.")
                sys.exit(1)


def adjust_markdown_headings(markdown_text):
    """Adjusts heading levels for the CHANGES.md file (## -> ###, etc.)."""
    markdown_text = re.sub(
        r"(?m)^### (Other changes|Dependencies|Backward-incompatible changes)",
        r"#### \1",
        markdown_text,
    )
    markdown_text = re.sub(
        r"(?m)^## (Features|Changes|Bugfixes)", r"### \1", markdown_text
    )
    return markdown_text


def demote_markdown_headings(markdown_text):
    """Reduces heading levels for the GitHub release body"""
    markdown_text = re.sub(r"(?m)^### ", "# ", markdown_text)
    markdown_text = re.sub(r"(?m)^#### ", "## ", markdown_text)
    return markdown_text


def get_current_branch():
    """Get the current Git branch name."""
    result = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
        encoding="utf-8",
    )
    return result.stdout.strip()


def branch_exists(branch_name):
    """Check if a Git branch exists locally."""
    result = subprocess.run(
        ["git", "show-ref", "--verify", "--quiet", f"refs/heads/{branch_name}"],
        capture_output=True,
        text=True,
    )
    return result.returncode == 0


def remote_branch_exists(branch_name):
    """Check if a Git branch exists on origin."""
    command = [
        "git",
        "ls-remote",
        "--exit-code",
        "--heads",
        "origin",
        f"refs/heads/{branch_name}",
    ]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except subprocess.TimeoutExpired as e:
        raise RuntimeError(
            "Timed out while checking the remote branch on origin."
        ) from e
    if result.returncode == 2:
        return False
    if result.returncode != 0:
        raise subprocess.CalledProcessError(
            result.returncode,
            command,
            output=result.stdout,
            stderr=result.stderr,
        )
    return True


def rst_to_markdown(text):
    """Convert reStructuredText to Markdown using pypandoc."""
    # Pandoc can misinterpret a version bound such as <3.19 as part of a link
    # target, producing broken links in changelogs and release notes. Repair
    # the parsed JSON document so raw RST literals and links remain untouched.
    document = json.loads(pypandoc.convert_text(text, "json", format="rst"))

    def repair_links(node):
        if isinstance(node, list):
            for item in node:
                repair_links(item)
        elif isinstance(node, dict):
            if node.get("t") == "Link":
                _, label, target = node["c"]
                # Pandoc mistakes the version bound for the link target.
                match = re.fullmatch(
                    r"(=?\d[^\s<>]*)\s*<(https?://[^\s<>]+)", target[0]
                )
                if match:
                    bound = {"t": "Str", "c": f"<{match[1]}"}
                    # Without a prefix, Pandoc uses the broken target as the label.
                    if label == [{"t": "Str", "c": target[0]}]:
                        label[:] = [bound]
                    else:
                        label.append(bound)
                    target[0] = match[2]
            for value in node.values():
                repair_links(value)

    repair_links(document)
    return pypandoc.convert_text(
        json.dumps(document), "gfm", format="json", extra_args=["--wrap=none"]
    ).strip()


def normalize_markdown(text):
    """Normalize GitHub-Flavored Markdown without wrapping paragraphs."""
    return pypandoc.convert_text(
        text, "gfm", format="gfm", extra_args=["--wrap=none"]
    ).strip()


def _call_docstrfmt(file_path, *, raw_output=False):
    return subprocess.run(
        [
            "docstrfmt",
            "--ignore-cache",
            "--section-adornments",
            "=-~+^\"'.:",
            "--line-length",
            "74",
            *(["--raw-output"] if raw_output else []),
            file_path,
        ],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def format_file_with_docstrfmt(file_path, *, interactive=True):
    """Format a file using `docstrfmt`."""
    while True:
        try:
            _call_docstrfmt(file_path)
            print(f"✅ Formatted {file_path} successfully.")
            break
        except subprocess.CalledProcessError as e:
            if not interactive:
                # Planned edits run on a disposable copy. Editing the real
                # file would not fix this run and could invalidate the plan.
                raise RuntimeError(
                    f"Could not format {file_path} while planning release edits:\n{e.stderr}"
                    "\nNo planned edits were applied. Retry after fixing the formatter. "
                    "If an optional step needs manual changes, leave the checkout "
                    "unchanged, rerun the releaser, and skip the optional step first."
                ) from e
            print(
                f"\n❌ ERROR: `docstrfmt` failed to format '{file_path}'.",
                file=sys.stderr,
            )
            print("Linter output:", file=sys.stderr)
            # Indent the error for readability
            indented_stderr = "\n".join(
                [f"    {line}" for line in e.stderr.strip().split("\n")]
            )
            print(indented_stderr, file=sys.stderr)

            print(
                f"\nThis is likely caused by a syntax error in '{file_path}'.\n"
                "Please open the file in another terminal, fix the issue, and save it."
            )
            decision = questionary.select(
                "How would you like to proceed?",
                choices=[
                    "I have fixed the file, try again.",
                    "Skip formatting and continue with the unformatted file.",
                    "Abort the release process.",
                ],
            ).ask()

            if decision == "I have fixed the file, try again.":
                continue
            elif decision == "Skip formatting and continue with the unformatted file.":
                print(f"⚠️  Skipped formatting for '{file_path}'.")
                break
            else:  # Abort or None
                print("\n❌ Release process aborted by user.")
                sys.exit(1)
