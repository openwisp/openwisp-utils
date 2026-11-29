The Releaser Tool
=================

.. include:: ../partials/developer-docs.rst

This interactive command-line tool streamlines the entire project release
workflow, from generating a change log to publishing a release on GitHub.
It is designed to be resilient, allowing you to recover from common
failures like network errors without starting over.

Prerequisites
-------------

**1. Installation**
~~~~~~~~~~~~~~~~~~~

Install the releaser and all its Python dependencies from the root of the
``openwisp-utils`` repository:

.. code-block:: shell

    pip install .[releaser]

**2. GitHub Personal Access Token**
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The tool requires a GitHub Fine-grained Personal Access Token to create
pull requests, tags, and releases on your behalf.

1. Navigate to **Settings** > **Developer settings** > **Personal access
   tokens** > **Fine-grained tokens**.
2. Click **Generate new token**.
3. Give it a descriptive name (e.g., "OpenWISP Releaser") and set an
   expiration date.
4. Under **Repository access**, choose either **All repositories** or
   select the specific repositories you want to manage.
5. Under **Permissions**, click on **Add permissions**.
6. Grant the following permissions:

   - **Metadata**: Read-only
   - **Pull requests**: Read & write

7. Generate the token and export it as an environment variable:

.. code-block:: shell

    export OW_GITHUB_TOKEN="github_pat_YourTokenGoesHere"

.. image:: https://raw.githubusercontent.com/openwisp/openwisp-utils/media/docs/releaser/github-access-token.png
    :alt: Screenshot showing the required repository permissions for a new fine-grained GitHub Personal Access Token.

**3. Remote Release Branch**
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The branch from which you run the tool must still exist on ``origin``. The
releaser verifies this before generating the changelog or modifying files
and cancels the release if the branch is missing.

Configure one push destination for ``origin``. If your fetch and push URLs
differ, the releaser checks for pushed branches and tags at the push URL.

Usage
-----

Navigate to the root directory of the project you want to release and run
the following command. Start from the release base branch with no tracked
changes in the working tree or index.

.. code-block:: shell

    python -m openwisp_utils.releaser

The Interactive Workflow
------------------------

The tool will guide you through each step. Here are the key interactions:

**1. Version Confirmation** The tool will detect the current version and
suggest the next one. You can either accept the suggestion or enter a
different version manually.

.. image:: https://raw.githubusercontent.com/openwisp/openwisp-utils/media/docs/releaser/version-confirmation.png
    :alt: Screenshot showing the tool suggesting a new version number and asking for user confirmation.

For Docker and Ansible projects, zero-padded version components are
preserved, except that feature releases reset the patch to a single ``0``.
For example, ``26.09.0`` becomes ``26.09.1`` (bugfix) or ``26.10.0``
(feature).

**2. Change Log Generation & Review** A changelog is generated from your
recent commits. Entries include commit bodies but omit Git trailers and
issue-reference footers. Backport markers in the format ``[backport
<version>]`` are removed, and entries containing only a backport marker
are discarded. You can review the generated notes before the releaser
modifies any files. On an old stable branch, only tags reachable from that
branch determine the changelog range.

If your Markdown changelog contains fenced code, remove the fences or
replace the examples with indented code blocks on the release base before
running the releaser. You can restore the original examples during file
review. If fenced code blocks the alpha bump, open a pull request with the
version, changelog, and any npm lockfile updates. Port release notes
manually if the destination changelog contains fenced code.

**3. Resilient Error Handling** If creating a pull request or publishing a
GitHub release fails, the tool prompts you to **Retry**, **Skip** the step
(with manual instructions), or **Abort**. If the initial GitHub permission
check fails, fix the token or connection and restart.

.. image:: https://raw.githubusercontent.com/openwisp/openwisp-utils/media/docs/releaser/error-handling.png
    :alt: Screenshot of the interactive prompt after a network error, showing Retry, Skip, and Abort options.

Summary of Automated Steps
--------------------------

Once you confirm the change log, the tool automates the rest of the
process:

1. Creates a ``release/<version>`` branch.
2. Updates the version and writes the release notes to ``CHANGES.rst`` or
   ``CHANGES.md``.
3. Lets you make final edits, then saves the reviewed notes and commits
   the changes.
4. Pushes the new branch to GitHub.
5. Creates a pull request and waits for you to merge it.
6. Once merged, it creates and pushes a signed git tag.
7. Publishes the GitHub release with the changelog notes.
8. If releasing a bugfix, it offers to port the changelog to the ``main``
   or ``master`` branch, maintaining descending release-version order.
9. After a Python or npm feature release, it offers to bump the next alpha
   version and start its changelog section. It opens a pull request if the
   release branch rejects the push.

GitHub release descriptions are normalized without paragraph wrapping
before submission. This does not modify the changelog file.

Resuming an Interrupted Release
-------------------------------

Run the same command again from the original checkout, even if the
releaser left you on a release, changelog port, or alpha bump branch. The
releaser offers to resume and shows the next unfinished step. For example,
if it already pushed the signed tag, it can publish the GitHub release
using the saved, reviewed notes.

The releaser stores a record for each repository, release branch, and
version in ``$XDG_STATE_HOME/openwisp-releaser/`` (by default,
``~/.local/state/openwisp-releaser/``). The record includes the checkout
path, notes, and completed steps. Supply your GitHub token as usual;
credentials are not stored.

If the checkout or release files have changed unexpectedly, the releaser
reports the conflict before proceeding. Restore the expected branch or
files and run the command again. If you were interrupted during the review
prompt, resume there to finish editing the notes. Do not independently
edit release files while the releaser is processing them, because
concurrent changes may be overwritten.

If planning the initial release edits fails before a plan is recorded, you
can correct the changelog, version file, or npm lockfiles in the release
branch and rerun the command. Leave other tracked files and the index
unchanged.

If planning the optional changelog port or alpha bump fails before any
planned edits are applied, rerun the command and choose whether to retry
or skip that optional step. After skipping, complete it manually if
needed.

When resuming after a signed tag was created but not recorded, Git must be
able to verify the tag using the configured signing key and trust
settings.
