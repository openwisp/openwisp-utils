"""Check the full coverage runner's entry points."""

import contextlib
import io
import runpy
import subprocess
import sys
import unittest
from unittest.mock import patch


class TestFullSuite(unittest.TestCase):
    def test_coverage_commands_use_the_single_runner(self):
        runner = runpy.run_path("runtests")
        with patch.object(sys, "argv", ["runtests"]):
            with patch("subprocess.run") as run:
                run.return_value.returncode = 0
                self.assertEqual(runner["main"](), 0)
        calls = run.call_args_list
        self.assertEqual(len(calls), 5)
        self.assertEqual(
            calls[1].args[0],
            [
                "coverage",
                "run",
                "./runtests",
                "--suite",
                "--parallel",
                "--exclude-tag=selenium_tests",
            ],
        )
        self.assertEqual(
            calls[2].args[0],
            ["coverage", "run", "./runtests", "--suite", "--tag=selenium_tests"],
        )

    def test_suite_dispatches_django_and_releaser_tests(self):
        runner = runpy.run_path("runtests")
        for flags, runs_pytest in (
            (["--parallel"], True),
            (["--parallel", "--exclude-tag=selenium_tests"], True),
            (["--tag=selenium_tests"], False),
        ):
            with self.subTest(flags=flags):
                with patch.object(sys, "argv", ["runtests", "--suite", *flags]):
                    with patch.dict("os.environ"):
                        with patch(
                            "django.core.management.execute_from_command_line"
                        ) as django:
                            with patch("pytest.main", return_value=0) as pytest:
                                self.assertEqual(runner["main"](), 0)
                self.assertEqual(
                    django.call_args.args[0],
                    [
                        "runtests",
                        "test",
                        "test_project",
                        "openwisp_utils.metric_collection",
                        "openwisp_utils.tests",
                        *flags,
                    ],
                )
                self.assertEqual(pytest.called, runs_pytest)
                if runs_pytest:
                    pytest.assert_called_once_with(["openwisp_utils/releaser/tests"])

    def test_suite_rejects_unsupported_arguments(self):
        runner = runpy.run_path("runtests")
        with patch.object(sys, "argv", ["runtests", "--suite", "--settings=other"]):
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(runner["main"](), 2)

    def test_suite_propagates_django_failure(self):
        runner = runpy.run_path("runtests")
        with patch.object(sys, "argv", ["runtests", "--suite", "--parallel"]):
            with patch.dict("os.environ"):
                with patch(
                    "django.core.management.execute_from_command_line",
                    side_effect=SystemExit(1),
                ):
                    with patch("pytest.main") as pytest:
                        with self.assertRaises(SystemExit) as error:
                            runner["main"]()
        self.assertEqual(error.exception.code, 1)
        pytest.assert_not_called()

    def test_suite_returns_pytest_failure(self):
        runner = runpy.run_path("runtests")
        with patch.object(sys, "argv", ["runtests", "--suite", "--parallel"]):
            with patch.dict("os.environ"):
                with patch("django.core.management.execute_from_command_line"):
                    with patch("pytest.main", return_value=1):
                        self.assertEqual(runner["main"](), 1)

    def test_full_entrypoint_runs_runner_tests(self):
        with patch.object(sys, "argv", ["runtests"]):
            with patch("subprocess.run") as run:
                run.return_value.returncode = 0
                with self.assertRaises(SystemExit) as result:
                    runpy.run_path("runtests", run_name="__main__")
        self.assertEqual(result.exception.code, 0)
        self.assertEqual(
            run.call_args_list[0].args[0],
            [
                sys.executable,
                "-m",
                "unittest",
                "discover",
                "-s",
                "tests",
                "-p",
                "test_runner.py",
            ],
        )

    def test_focused_runner_tests_do_not_run_full_suite(self):
        with patch.object(sys, "argv", ["runtests", "tests/test_runner.py"]):
            with patch("subprocess.run") as run:
                run.return_value.returncode = 0
                with self.assertRaises(SystemExit) as result:
                    runpy.run_path("runtests", run_name="__main__")
        self.assertEqual(result.exception.code, 0)
        run.assert_called_once()

    def test_failing_runner_tests_stop_full_suite(self):
        failure = subprocess.CalledProcessError(1, "unittest")
        with patch.object(sys, "argv", ["runtests"]):
            with patch("subprocess.run", side_effect=failure) as run:
                with self.assertRaises(SystemExit) as result:
                    runpy.run_path("runtests", run_name="__main__")
        self.assertEqual(result.exception.code, 1)
        run.assert_called_once()
