import os
import re
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

import questionary
from openwisp_utils.releaser.bump import start_next_alpha, validate_alpha_version
from openwisp_utils.releaser.changelog import (
    format_rst_block,
    get_release_block_from_file,
    process_changelog,
    run_git_cliff,
    update_changelog_file,
)
from openwisp_utils.releaser.config import get_origin_repo, load_config
from openwisp_utils.releaser.constants import MAIN_BRANCHES
from openwisp_utils.releaser.github import GitHub
from openwisp_utils.releaser.recovery import Recovery, ReleaseCheckout, state_directory
from openwisp_utils.releaser.utils import (
    SkipSignal,
    _call_docstrfmt,
    adjust_markdown_headings,
    branch_exists,
    demote_markdown_headings,
    format_file_with_docstrfmt,
    get_current_branch,
    normalize_markdown,
    remote_branch_exists,
    rst_to_markdown,
)
from openwisp_utils.releaser.version import (
    bump_version,
    determine_new_version,
    get_current_version,
    supports_alpha,
)


def check_prerequisites(config=None):
    """Checks for all required prerequisite."""
    print("🔎 Checking prerequisites...")
    checks = []
    gh = None

    tools = ["git", "git-cliff", "docstrfmt"]
    for tool in tools:
        is_installed = shutil.which(tool) is not None
        checks.append((is_installed, f"Tool `{tool}` is installed."))

    token = os.environ.get("OW_GITHUB_TOKEN")
    checks.append((token is not None, "OW_GITHUB_TOKEN environment variable is set."))

    try:
        if config is None:
            config = load_config()
        checks.append((True, "Configuration loaded successfully."))
    except FileNotFoundError as e:
        checks.append((False, f"Failed to load configuration | {str(e)}"))

    if config and config.get("repo"):
        checks.append((True, f"Repository '{config['repo']}' is found from origin."))
    else:
        checks.append(
            (
                False,
                "Repository was not found with git. Please set git remote repository on origin.",
            )
        )

    if token and config and config.get("repo"):
        gh = GitHub(token, repo=config["repo"])
        has_permission, reason = gh.check_pr_creation_permission()
        if has_permission:
            checks.append(
                (True, f"GitHub token has access to the '{config['repo']}' repository.")
            )
        else:
            checks.append((False, reason))

    all_passed = True
    for passed, message in checks:
        if passed:
            print(f"✅ {message}")
        else:
            print(f"❌ {message}")
            all_passed = False

    if not all_passed:
        print("\nPlease fix the missing prerequisites and try again.")
        sys.exit(1)

    return config, gh


def port_changelog_to_main(
    gh, config, version, changelog_body, original_branch, *, checkout=None, date=None
):
    """Checks out the main branch, updates the changelog, and creates a new PR."""
    checkout = checkout or ReleaseCheckout(Recovery())
    is_md = config["changelog_path"].endswith(".md")
    date = date or datetime.now().strftime("%Y-%m-%d")
    prefix = "Version " if config.get("changelog_uses_version_prefix", True) else ""
    version_header = f"{prefix}{version} [{date}]"
    if is_md:
        full_block_to_port = f"## {version_header}\n\n{changelog_body}"
    else:
        full_block_to_port = (
            f"{version_header}\n{'-' * len(version_header)}\n\n{changelog_body}"
        )

    def choose_destination():
        checkout.require_position()
        branches = [branch for branch in MAIN_BRANCHES if branch_exists(branch)]
        if len(branches) == 2:
            main_branch = questionary.select(
                "Which branch should the changelog be ported to?",
                choices=branches,
            ).ask()
            if main_branch is None:
                raise KeyboardInterrupt
        elif branches:
            main_branch = branches[0]
        else:
            print(
                "Neither 'master' nor 'main' branches were found locally. "
                "Skipping changelog porting."
            )
            return
        return [main_branch, checkout.expected[1]]

    destination = checkout.recovery.run(
        "Choose the changelog port destination", choose_destination
    )
    if destination is None:
        return
    main_branch, original_tip = destination
    port_branch = f"chore/port-changelog-{version}"
    checkout.checkout("Check out the changelog port destination", main_branch)
    checkout.sync_branch("Update the changelog port destination", main_branch)
    checkout.create_branch("Create the changelog port branch", port_branch)

    def edit():
        path = config["changelog_path"]
        checkout.tracked_file(path)
        update_changelog_file(path, full_block_to_port, is_port=True)
        if not is_md:
            format_file_with_docstrfmt(path, interactive=False)

    _, fingerprint = checkout.edit("Apply changelog port edits", edit)
    commit = checkout.commit(
        "Commit the changelog port", f"[docs] Port changelog for {version}", fingerprint
    )
    checkout.push("Push the changelog port branch", f"refs/heads/{port_branch}", commit)
    url = checkout.recovery.run(
        "Open the changelog port pull request",
        lambda: checkout.open_pr(
            gh,
            port_branch,
            main_branch,
            f"[docs] Port changelog for release {version}",
            commit,
        ),
    )
    print(f"✅ Changelog port pull request: {url}")
    checkout.checkout(
        "Return to the release base after changelog porting",
        original_branch,
        original_tip,
    )


def main():
    if ReleaseCheckout.root() != Path.cwd():
        raise RuntimeError("Run the releaser from the root of the checkout.")
    directory = state_directory()
    repo = (get_origin_repo() or "").lower()
    with Recovery.lock(directory, repo):
        original_branch = get_current_branch()
        state = Recovery.find(directory, repo, original_branch)
        if state.release:
            if state.discarded_before_review(ReleaseCheckout(state)):
                print("The unfinished release branch was removed. Starting again.")
                state.restart()
                state = Recovery()
        if state.release:
            pending = state.data["pending"]
            next_step = pending["step"] if pending else "Continue the release"
            if not state.offer_resume(next_step):
                if original_branch != state.release.base:
                    raise RuntimeError(
                        f"Check out the release base '{state.release.base}' "
                        "and run the releaser again to start from scratch."
                    )
                state.restart()
                state = Recovery()
        if state.release:
            checkout = ReleaseCheckout(state)
            state.skip_optional(checkout, resumed=True)
            _, gh = check_prerequisites(state.release.config)
        else:
            config, gh = check_prerequisites()
            _start_release(state, directory, config, original_branch)
        _continue_release(state, gh)
        state.finish()
        print("\n🎉 Release process completed successfully!")


def _start_release(state, directory, config, original_branch):
    if not remote_branch_exists(original_branch):
        print(
            f"❌ Remote branch '{original_branch}' does not exist on origin. "
            "Release cancelled."
        )
        sys.exit(1)

    checkout = ReleaseCheckout(state)
    if not checkout.expected[0]:
        raise RuntimeError(
            "Check out the release base branch before running the releaser."
        )
    checkout.require_position()
    # Select the version and generate notes from the same checkout revision.
    old_tip = checkout.expected[1]
    updated_tip = checkout.sync_branch(
        "Update the base before planning the release", original_branch, tags=True
    )
    if updated_tip != old_tip:
        config = load_config()
    is_bugfix = original_branch not in MAIN_BRANCHES
    release_type = "Bugfix" if is_bugfix else "Feature"

    current_version, current_type = get_current_version(config)
    new_version = determine_new_version(current_version, current_type, is_bugfix)

    if not new_version:
        print("No version provided. Release cancelled.")
        sys.exit(0)
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", new_version):
        raise RuntimeError("The release version must be in X.Y.Z format.")
    checkout.require_new_tag(new_version)

    print(
        f"🚀 Starting {release_type} Release Flow "
        f"for version {new_version} on branch '{original_branch}'..."
    )

    raw_changelog_block = run_git_cliff(new_version, pull=False)
    raw_changelog_block = raw_changelog_block.replace("#REPO#", config["repo"])
    if not raw_changelog_block:
        print("No changes found for the new release. Exiting.")
        sys.exit(0)

    processed_block = process_changelog(
        raw_changelog_block, changelog_format=config["changelog_format"]
    )
    formatted_block_rst = format_rst_block(processed_block)

    changelog_content = formatted_block_rst

    # Strip any header
    header_stripping_regex = re.compile(
        r"^(?:Version\s+)?\d+\.\d+\.\d+.*?\n[-~=]{3,}\n*", re.MULTILINE
    )
    changelog_body = header_stripping_regex.sub("", changelog_content).strip()

    changelog_date_str = datetime.now().strftime("%Y-%m-%d")
    tag_date_str = datetime.now().strftime("%d-%m-%Y")
    prefix = "Version " if config.get("changelog_uses_version_prefix", True) else ""
    full_release_block = ""

    if config["changelog_format"] == "md":
        md_body = rst_to_markdown(changelog_body)
        md_body = adjust_markdown_headings(md_body)
        md_body = (
            md_body.replace("\\#", "#")
            .replace("\\[", "[")
            .replace("\\]", "]")
            .replace("# Version", "## Version")
        )
        version_header = f"## {prefix}{new_version} [{changelog_date_str}]"
        full_release_block = f"{version_header}\n\n{md_body}"
    else:  # rst
        version_header = f"{prefix}{new_version} [{changelog_date_str}]"
        underline = "-" * len(version_header)
        full_release_block = f"{version_header}\n{underline}\n\n{changelog_body}"

    print("\n📝 The following block will be added to the changelog:\n")
    print(full_release_block)

    if not questionary.confirm("Accept this block and proceed?").ask():
        print("Release cancelled.")
        sys.exit(0)

    checkout.require_position()
    saved_config = {
        name: config[name]
        for name in (
            "repo",
            "changelog_path",
            "changelog_format",
            "changelog_uses_version_prefix",
            "version_path",
            "package_type",
        )
        if name in config
    }
    state.start(
        directory,
        config["repo"].lower(),
        original_branch,
        new_version,
        config=saved_config,
        approved_block=full_release_block,
        date=changelog_date_str,
        tag_date=tag_date_str,
    )


def _continue_release(state, gh):
    checkout = ReleaseCheckout(state)
    release = state.release
    config = release.config
    original_branch = release.base
    new_version = release.version
    release_branch = f"release/{new_version}"
    changelog_path = config["changelog_path"]
    is_rst = config["changelog_format"] == "rst"
    date = release.date
    release_title = f"{new_version} [{date}]"
    title = f"[release] Version {new_version}"
    _, original_tip = checkout.create_branch(
        "Create the release branch", release_branch
    )

    def edit():
        checkout.tracked_file(changelog_path)
        if config.get("version_path"):
            checkout.tracked_file(config["version_path"])
        update_changelog_file(changelog_path, release.approved_block)
        return bump_version(config, new_version)

    pending = state.data["pending"]
    correction = (
        {changelog_path, config.get("version_path")}
        if pending
        and pending["step"] == "Apply release file edits"
        and "intent" not in pending
        else None
    )
    if correction is not None:
        correction.discard(None)
        if config.get("package_type") == "npm":
            correction.update(("package-lock.json", "npm-shrinkwrap.json"))
    was_bumped, automatic_edits = checkout.edit(
        "Apply release file edits", edit, correction=correction
    )

    def begin_review():
        checkout.require_position(clean=False)
        checkout.require_unstaged()
        if checkout.fingerprint() != automatic_edits:
            raise RuntimeError("Release files changed before the review step.")

    state.run("Check the release files before review", begin_review)

    def review_files():
        if not was_bumped:
            print("⚠️  The version number could not be bumped automatically.")
            print("Please bump it manually before the changelog is committed.")
            _confirm_or_stop("Press Enter when you have bumped the version number...")
        print(
            f"\n👀 Please review the updated '{changelog_path}' and any version files, making final edits."
        )
        _confirm_or_stop("Press Enter when you have finished editing...")

    def read_notes():
        block = get_release_block_from_file(config, new_version)
        if not block:
            raise RuntimeError(
                f"Could not find the reviewed {config['changelog_format'].upper()} heading for "
                f"{new_version} in {changelog_path}. Correct the heading before publishing."
            )
        heading_lines = 2 if is_rst else 1
        body = "\n".join(block.splitlines()[heading_lines:]).strip()
        markdown = rst_to_markdown(body) if is_rst else demote_markdown_headings(body)
        return [body, normalize_markdown(markdown)]

    (port_body, release_body), fingerprint = checkout.review(
        "Review and save the release notes",
        changelog_path,
        review_files,
        lambda path: _call_docstrfmt(path, raw_output=True).stdout if is_rst else None,
        read_notes,
    )
    commit = checkout.commit("Commit the release files", title, fingerprint)
    checkout.push("Push the release branch", f"refs/heads/{release_branch}", commit)
    pr_url = state.run(
        "Open the release pull request",
        lambda: checkout.open_pr(gh, release_branch, original_branch, title, commit),
    )
    print(f"✅ Release pull request: {pr_url}")

    def wait_for_merge():
        checkout.require_position()
        print("⏳ Waiting for PR to be merged... (checking every 20s)")
        try:
            while not (merged := gh.merged_commit(pr_url, original_branch, commit)):
                time.sleep(20)
        except SkipSignal:
            _confirm_or_stop("Press Enter when you have merged the PR manually.")
            merged = gh.merged_commit(pr_url, original_branch, commit)
            if not merged:
                raise RuntimeError(f"Pull request {pr_url} has not been merged.")
        return merged

    merged = state.run("Wait for the release pull request to merge", wait_for_merge)
    checkout.checkout("Return to the release base", original_branch, original_tip)
    checkout.sync_branch("Update the release base", original_branch, contains=merged)
    tag_ref = f"refs/tags/{new_version}"
    tag_object = checkout.tag(
        "Create the signed release tag",
        new_version,
        f"Version {new_version} [{release.tag_date}]",
        merged,
    )
    checkout.push("Push the signed release tag", tag_ref, tag_object)

    def publish():
        checkout.require_position()
        if (
            checkout.remote_ref(tag_ref) != tag_object
            or checkout.local_ref(tag_ref) != tag_object
        ):
            raise RuntimeError(f"Tag '{new_version}' changed before publishing.")
        try:
            existing = gh.find_release(new_version, release_title, release_body)
            # The lookup can wait for a retry, during which the tag may change.
            if gh.tag_object(new_version) != tag_object:
                raise RuntimeError(f"Tag '{new_version}' changed before publishing.")
            return existing or gh.create_release(
                new_version,
                release_title,
                release_body,
                reconcile=True,
                tag_object=tag_object,
            )
        except SkipSignal:
            print(
                "\nPlease create the GitHub release manually using these notes:"
                f"\n  Tag: {new_version}\n  Title: {release_title}\n\n{release_body}"
            )
            _confirm_or_stop("Press Enter when you have created the release manually.")
            url = gh.find_release(new_version, release_title, release_body)
            if not url:
                raise RuntimeError(
                    f"GitHub release '{new_version}' has not been published."
                )
            if gh.tag_object(new_version) != tag_object:
                raise RuntimeError(f"Tag '{new_version}' changed before publishing.")
            return url

    url = state.run("Publish the GitHub release", publish)
    print(f"📦 Release published on GitHub: {url}")

    if state.finish_skipped_optional(checkout):
        return

    def confirm_on_base(message, **kwargs):
        checkout.require_position()
        return _confirm(message, **kwargs)

    if original_branch not in MAIN_BRANCHES:
        if state.run(
            "Decide whether to port the changelog",
            lambda: confirm_on_base(
                "Do you want to create a PR to port the changelog to the main branch now?"
            ),
        ):
            port_changelog_to_main(
                gh,
                config,
                new_version,
                port_body,
                original_branch,
                checkout=checkout,
                date=date,
            )
        else:
            print("Skipping changelog port. Please remember to do it manually.")
    elif supports_alpha(config) and state.run(
        "Decide whether to start the next alpha cycle",
        lambda: confirm_on_base(
            f"Start the next alpha cycle on '{original_branch}' now?", default=True
        ),
    ):

        def choose_alpha_version():
            version = determine_new_version(new_version, "final", is_bugfix=False)
            if version is None:
                raise KeyboardInterrupt
            if version:
                validate_alpha_version(new_version, version)
            return version

        next_version = state.run("Choose the next alpha version", choose_alpha_version)
        if next_version:
            start_next_alpha(
                gh, original_branch, new_version, next_version, checkout=checkout
            )
    checkout.require_position()


def _confirm(message, **kwargs):
    answer = questionary.confirm(message, **kwargs).ask()
    if answer is None:
        raise KeyboardInterrupt
    return answer


def _confirm_or_stop(message):
    if not _confirm(message):
        raise SystemExit(0)
