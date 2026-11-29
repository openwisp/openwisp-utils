"""Check the full coverage runner's entry points."""

import runpy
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
                self.assertEqual(django.call_args.args[0][1], "test")
                self.assertEqual(pytest.called, runs_pytest)
