#!/usr/bin/env python3
"""Test suite for scripts/actions_spend_guard.py.

Every fixture is a synthetic workflow file written to a temporary
directory, so the suite runs anywhere python3 does with no network
and no checkout of any real repository. Run it with:

  python3 -m unittest discover -s tests -v
"""

import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from urllib.parse import quote

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "scripts", "actions_spend_guard.py")

spec = importlib.util.spec_from_file_location("actions_spend_guard", SCRIPT)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


CLEAN = """name: clean
on:
  pull_request:
concurrency:
  group: clean-${{ github.ref }}
  cancel-in-progress: true
jobs:
  test:
    runs-on: ubuntu-latest
    timeout-minutes: 15
    steps:
      - uses: actions/checkout@v4
      - run: echo ok
"""

SCHEDULED_NO_CANCEL = """name: watcher
on:
  schedule:
    - cron: "7,22,37,52 * * * *"
jobs:
  watch:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - run: echo watch
"""

SCHEDULED_CANCEL_FALSE = """name: watcher
on:
  schedule:
    - cron: "0 * * * *"
concurrency:
  group: watcher
  cancel-in-progress: false
jobs:
  watch:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - run: echo watch
"""

DOUBLE_EXECUTION = """name: ci
on:
  pull_request:
  push:
    branches: [main]
concurrency:
  group: ci-${{ github.ref }}
  cancel-in-progress: true
jobs:
  test:
    runs-on: ubuntu-latest
    timeout-minutes: 15
    steps:
      - run: echo test
"""

DOUBLE_EXECUTION_PATH_EXEMPT = """name: housekeeping
on:
  pull_request:
  push:
    branches: [main]
    paths:
      - ".github/workflows/housekeeping.yml"
concurrency:
  group: hk-${{ github.ref }}
  cancel-in-progress: true
jobs:
  sweep:
    runs-on: ubuntu-latest
    timeout-minutes: 15
    steps:
      - run: echo sweep
"""

DOUBLE_EXECUTION_BRANCH_EXEMPT = """name: ci
on:
  pull_request:
  push:
    branches: [develop]
concurrency:
  group: ci-${{ github.ref }}
  cancel-in-progress: true
jobs:
  test:
    runs-on: ubuntu-latest
    timeout-minutes: 15
    steps:
      - run: echo test
"""

BURST_CLOSE_SWEEP = """name: cleanup
on:
  pull_request:
    types: [closed]
jobs:
  sweep:
    runs-on: ubuntu-latest
    steps:
      - run: echo sweep
"""

NO_STOP_WITH_SLEEP = """name: slow
on:
  workflow_dispatch:
jobs:
  wait:
    runs-on: ubuntu-latest
    steps:
      - run: sleep 150
"""

POLL_SLEEP_ONLY = """name: poller
on:
  workflow_dispatch:
jobs:
  poll:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - run: sleep 5
"""


def patterns_for(text):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "wf.yml")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return [p for p, _e in guard.audit_file(path)]


def run_main(paths):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = guard.main(["actions_spend_guard.py"] + paths)
    return code, buf.getvalue()


class PatternTests(unittest.TestCase):
    def test_clean_file_passes(self):
        self.assertEqual(patterns_for(CLEAN), [])

    def test_a_schedule_without_concurrency(self):
        self.assertIn("A", patterns_for(SCHEDULED_NO_CANCEL))

    def test_a_cancel_in_progress_false(self):
        findings = patterns_for(SCHEDULED_CANCEL_FALSE)
        self.assertIn("A", findings)

    def test_a_evidence_carries_computed_rate(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "wf.yml")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(SCHEDULED_NO_CANCEL)
            evidence = dict()
            for p, e in guard.audit_file(path):
                evidence[p] = e
        self.assertIn("~2880 runs/month", evidence["A"])

    def test_b_double_execution(self):
        self.assertIn("B", patterns_for(DOUBLE_EXECUTION))

    def test_b_workflow_only_paths_exempt(self):
        self.assertNotIn("B", patterns_for(DOUBLE_EXECUTION_PATH_EXEMPT))

    def test_b_non_default_branch_exempt(self):
        self.assertNotIn("B", patterns_for(DOUBLE_EXECUTION_BRANCH_EXEMPT))

    def test_c_burst_fan_out(self):
        self.assertIn("C", patterns_for(BURST_CLOSE_SWEEP))

    def test_c_close_sweep_named(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "wf.yml")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(BURST_CLOSE_SWEEP)
            evidence = [e for p, e in guard.audit_file(path) if p == "C"]
        self.assertTrue(any("every pull_request close" in e for e in evidence))

    def test_d_no_timeout_and_billed_sleep(self):
        pats = patterns_for(NO_STOP_WITH_SLEEP)
        self.assertEqual(pats.count("D"), 2)

    def test_d_short_poll_sleep_is_not_a_finding(self):
        self.assertEqual(patterns_for(POLL_SLEEP_ONLY), [])


class SarifTests(unittest.TestCase):
    def test_results_preserve_paths_evidence_and_repeated_findings(self):
        with tempfile.TemporaryDirectory(dir=".") as td:
            paths = []
            for name, workflow in [("a #1.yml", DOUBLE_EXECUTION),
                                   ("b%.yaml", NO_STOP_WITH_SLEEP),
                                   ("burst.yml", BURST_CLOSE_SWEEP + "    timeout-minutes: 10\n"),
                                   ("clean.yml", CLEAN)]:
                path = Path(td) / name
                path.write_text(workflow, encoding="utf-8")
                paths.append(path)
            expected = [(pattern, evidence, quote(path.resolve().relative_to(Path.cwd()).as_posix()))
                        for path in paths for pattern, evidence in guard.audit_file(path)]
            code, out = run_main(["--format", "sarif", td])
        self.assertEqual(code, 1)
        report = json.loads(out)
        self.assertEqual(report["version"], "2.1.0")
        run, = report["runs"]
        rules = run["tool"]["driver"]["rules"]
        self.assertEqual([rule["id"] for rule in rules], list("ABCD"))
        actual = []
        for result in run["results"]:
            location, = result["locations"]
            artifact = location["physicalLocation"]["artifactLocation"]
            actual.append((result["ruleId"], result["message"]["text"], artifact["uri"]))
        self.assertEqual(actual, expected)
        self.assertEqual({pattern for pattern, _, _ in actual}, set("ABCD"))
        self.assertEqual([pattern for pattern, _, _ in actual].count("D"), 2)

    def test_clean_sarif_and_unchanged_text(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "clean.yml")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(CLEAN)
            code, out = run_main([path, "--format", "sarif"])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out)["runs"][0]["results"], [])
            self.assertEqual(run_main([path]), (0, "FILE PASS %s\nACTIONS-SPEND-GUARD: PASS 1 files\n" % path))

    def test_invalid_format_or_missing_input_is_a_usage_error(self):
        for args in [["--format", "xml", "."], ["--format"], ["--format", "sarif"]]:
            with self.subTest(args=args), redirect_stderr(io.StringIO()):
                self.assertEqual(run_main(args), (2, ""))


class VerdictFormTests(unittest.TestCase):
    def test_pass_verdict_form_and_exit_zero(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "wf.yml")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(CLEAN)
            code, out = run_main([td])
        self.assertEqual(code, 0)
        self.assertIn("ACTIONS-SPEND-GUARD: PASS 1 files", out)

    def test_fail_verdict_form_and_exit_one(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "wf.yml")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(SCHEDULED_NO_CANCEL)
            code, out = run_main([td])
        self.assertEqual(code, 1)
        self.assertIn("ACTIONS-SPEND-GUARD: FAIL A", out)
        self.assertIn("files checked: 1, files failing: 1", out)

    def test_usage_error_exit_two(self):
        code, _out = run_main([])
        self.assertEqual(code, 2)

    def test_missing_path_exit_two(self):
        code, _out = run_main(["/nonexistent/path/xyz"])
        self.assertEqual(code, 2)

    def test_cron_estimator(self):
        self.assertEqual(guard.cron_runs_per_month("7,22,37,52 * * * *"), 2880)
        self.assertEqual(guard.cron_runs_per_month("0 0 * * *"), 30)
        self.assertIsNone(guard.cron_runs_per_month("not a cron"))


if __name__ == "__main__":
    unittest.main()
