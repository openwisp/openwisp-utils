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

Usage
-----

Navigate to the root directory of the project you want to release and run
the following command:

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
are discarded. You will be shown the final changelog block and asked to
asked to accept it before the files are modified. On an old stable branch,
only tags reachable from that branch determine the changelog range.

**3. Resilient Error Handling** If creating a pull request or publishing a
GitHub release fails, the tool prompts you to **Retry**, **Skip** the step
(with manual instructions), or **Abort**. If the initial GitHub permission
check fails, fix the token or connection and restart. If a Git push fails
during the alpha bump, retry it manually as described below.

.. image:: https://raw.githubusercontent.com/openwisp/openwisp-utils/media/docs/releaser/error-handling.png
    :alt: Screenshot of the interactive prompt after a network error, showing Retry, Skip, and Abort options.

Summary of Automated Steps
--------------------------

Once you confirm the change log, the tool automates the rest of the
process:

1. Updates the version number in the detected version file.
2. Writes the new release notes to your ``CHANGES.rst`` or ``CHANGES.md``
   file.
3. Creates a ``release/<version>`` branch and commits the changes.
4. Pushes the new branch to GitHub.
5. Creates a pull request and waits for you to merge it.
6. Once merged, it creates and pushes a signed git tag.
7. Publishes the GitHub release with the changelog notes.
8. If releasing a bugfix, it offers to port the changelog to the ``main``
   or ``master`` branch, maintaining descending release-version order.
9. After a feature release in a Python or npm project, it offers to start
   the next alpha cycle on the release branch (``master`` or ``main``).

GitHub release descriptions are normalized without paragraph wrapping
before submission. This does not modify the changelog file.

Starting the Next Alpha Cycle
-----------------------------

After publishing version ``1.3.0``, for example, the releaser suggests
``1.4.0`` for the next cycle. If you accept, it updates the Python version
tuple to ``(1, 4, 0, "alpha")`` or the npm version to ``1.4.0-alpha`` and
adds a ``1.4.0 [unreleased]`` section above the released changelog
entries. Both alpha bumps and final npm releases update the version in
tracked npm lockfiles without changing dependency versions.

For RST changelogs, each release must be a direct subsection of the
changelog title. The releaser uses ``docstrfmt`` to normalize legacy
heading styles before adding notes, so sections such as Features and
Changes stay under their release.

If the Markdown changelog contains fenced code blocks, the releaser stops
before updating it to avoid mistaking an example for a release heading.
For a release, save and temporarily remove each entire fenced block before
restarting, then restore the blocks during the file review. For an alpha
bump, update the version and changelog manually.

After restoring blocks during a release, check the published GitHub
release notes against the changelog and correct them on GitHub if needed.
Headings inside a restored block may truncate the generated notes.

For a bugfix release, the changelog port runs after publication. If the
main-branch Markdown changelog contains fenced code, add the release
section to it manually. Restarting the release does not complete the port.

The releaser first tries to push the alpha commit directly to the release
branch. If the server rejects that update, for example because the branch
is protected, the releaser pushes ``chore/bump-version-1.4.0`` to
``origin`` and opens a pull request for you to merge. Your Git credentials
must allow you to push the topic branch to ``origin``. If neither push
succeeds, the commit remains on the local topic branch so you can retry it
manually.
