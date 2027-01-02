Quality Assurance Checks
========================

.. include:: ../partials/developer-docs.rst

This package contains some common QA checks that are used in the automated
builds of different OpenWISP modules.

.. contents:: **Table of Contents**:
    :depth: 2
    :local:

``openwisp-qa-format``
----------------------

This shell script automatically formats Python and CSS code according to
the :doc:`OpenWISP coding style conventions </developer/contributing>`.

It runs ``isort`` and ``black`` to format python code (these two
dependencies are required and installed automatically when running ``pip
install openwisp-utils[qa]``).

The ``prettier`` programs is used to perform style checks on CSS and JS
code, but it is optional: if ``prettier`` is not installed, the check(s)
will be skipped.

``openwisp-qa-check``
---------------------

Shell script to run the following quality assurance checks:

- :ref:`checkmigrations <utils_checkmigrations>`
- :ref:`Commit message check <utils_commit_message_checks>`
- :ref:`checkendline <utils_checkendline>`
- :ref:`checkpendingmigrations <utils_checkpendingmigrations>`
- :ref:`checkrst <utils_checkrst>`
- ``flake8`` - Python code linter
- ``isort`` - Sorts python imports alphabetically, and separated into
  sections
- ``black`` - Formats python code using a common standard
- ``csslinter`` - Formats and checks CSS code using prettier common
  standard
- ``jslinter`` - Checks Javascript code using prettier common standard

If a check requires a flag, it can be passed forward in the same way.

Usage example:

.. code-block::

    openwisp-qa-check --migration-path <path> --message <commit-message>

Any unneeded checks can be skipped by passing ``--skip-<check-name>``.

Local virtual environments are excluded from all QA and formatting
commands. The excluded directory names are ``.venv``, ``venv``, ``env``,
and ``.tox``.

The repository-root ``build/`` directory is excluded from all QA and
formatting commands. The blank end-line check also excludes coverage
artifacts: ``.coverage*``, ``coverage.xml``, and the ``htmlcov/``
directory.

Usage example:

.. code-block::

    openwisp-qa-check --skip-isort

For backward compatibility ``csslinter`` and ``jslinter`` are skipped by
default. To run them during QA checks pass arguments as follows.

Usage example:

.. code-block::

    # To activate csslinter
    openwisp-qa-check --csslinter

    # To activate jslinter
    openwisp-qa-check --jslinter

You can do multiple ``checkmigrations`` by passing the arguments with
space-delimited string.

For example, this multiple ``checkmigrations``:

.. code-block::

    checkmigrations --migrations-to-ignore 3 \
            --migration-path ./openwisp_users/migrations/ || exit 1

    checkmigrations --migrations-to-ignore 2 \
            --migration-path ./tests/testapp/migrations/ || exit 1

Can be changed with:

.. code-block::

    openwisp-qa-check --migrations-to-ignore "3 2" \
            --migration-path "./openwisp_users/migrations/ ./tests/testapp/migrations/"

.. _utils_checkmigrations:

``checkmigrations``
-------------------

Ensures the latest migrations created have a human readable name.

We want to avoid having many migrations named like
``0003_auto_20150410_3242.py``.

This way we can reconstruct the evolution of our database schemas faster,
with less efforts and hence less costs.

Usage example:

.. code-block::

    checkmigrations --migration-path ./django_freeradius/migrations/

.. _utils_commit_message_checks:

``Commit message checks``
-------------------------

Ensures the last commit message follows our :ref:`commit message style
guidelines <openwisp_commit_message_style_guidelines>`.

We want to keep the commit log readable, consistent and easy to scan in
order to make it easy to analyze the history of our modules, which is also
a very important activity when performing maintenance.

This check uses `Commitizen
<https://commitizen-tools.github.io/commitizen/>`_ with a custom OpenWISP
Commitizen plugin. After staging changes to git, contributors can use
Commitizen to create commit messages easily.

Instead of using:

.. code-block::

    git commit

Contributors can use the ``openwisp-commit`` shortcut:

.. code-block::

    openwisp-commit

This command interactively prompts for the commit prefix, title
(optionally including the reference to a github issue) and a short
optional description of the changes, and generates a commit message which
follows the OpenWISP commit message conventions.

If you reference an issue in the title (e.g., ``[feature] Add support
#123``) but don't reference it in the body, the tool will automatically
append ``Related to #123`` to the commit message for you.

The following patterns are valid in the body: ``Fixes``, ``Closes``,
``Resolves``, or ``Related to``.

If you need to amend the last commit (e.g., to fix the commit message),
use the ``--amend`` flag:

.. code-block::

    openwisp-commit --amend

To check whether your commit message follows the conventions, use:

.. code-block::

    openwisp-commit --check

This validates the latest commit message against the defined conventions
and reports any formatting issues.

To view the full commit message conventions and the allowed prefixes, use:

.. code-block::

    openwisp-commit --info

For advanced use cases, you can also use Commitizen directly:

.. code-block::

    cz -n cz_openwisp commit
    cz -n cz_openwisp check --rev-range HEAD^!

.. _utils_checkendline:

``checkendline``
----------------

Ensures that a blank line is kept at the end of each file.

.. _utils_checkpendingmigrations:

``checkpendingmigrations``
--------------------------

Ensures there django migrations are up to date and no new migrations need
to be created.

It accepts an optional ``--migration-module`` flag indicating the django
app name that should be passed to ``./manage.py makemigrations``, e.g.:
``./manage.py makemigrations $MIGRATION_MODULE``.

With SQLite and SpatiaLite, the check runs against in-memory databases, so
it is not affected by the migration history of the local development
database. Other database engines are used as configured.

.. _utils_checkrst:

``checkrst``
------------

Checks the syntax of all ReStructuredText files to ensure they can be
published on Pypi or using python-sphinx.

Hidden directories and the ``node_modules`` directory are excluded by
default.
