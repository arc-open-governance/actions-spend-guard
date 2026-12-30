#!/usr/bin/env python3
"""Test suite for scripts/actions_spend_guard.py.

Every fixture is a synthetic workflow file written to a temporary
directory, so the suite runs anywhere python3 does with no network
and no checkout of any real repository. Run it with:

  python3 -m unittest discover -s tests -v
"""

import importlib.util
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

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

BOTH_JOBS_COVERED = """name: jobs
on: workflow_dispatch
jobs:
  build:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - run: echo build
  deploy:
    runs-on: ubuntu-latest
    timeout-minutes: 20
    steps:
      - run: echo deploy
"""

ONE_JOB_UNCOVERED = BOTH_JOBS_COVERED.replace("    timeout-minutes: 20\n", "")
NEITHER_JOB_COVERED = ONE_JOB_UNCOVERED.replace("    timeout-minutes: 10\n", "")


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


class JobTimeoutTests(unittest.TestCase):
    def d_findings(self, text):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "wf.yml")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
            return [e for p, e in guard.audit_file(path) if p == "D"]

    def test_both_jobs_have_timeouts(self):
        self.assertEqual(self.d_findings(BOTH_JOBS_COVERED), [])

    def test_reusable_call_does_not_need_a_caller_timeout(self):
        text = BOTH_JOBS_COVERED + (
            "  release:\n    uses: ./.github/workflows/release.yml\n"
        )
        self.assertEqual(self.d_findings(text), [])

    def test_only_reusable_calls_do_not_trigger_file_fallback(self):
        text = ("on: workflow_dispatch\njobs:\n"
                "  release:\n    uses: ./.github/workflows/release.yml\n")
        self.assertEqual(self.d_findings(text), [])

    def test_reusable_call_cannot_cover_an_unbounded_runner_job(self):
        text = ONE_JOB_UNCOVERED + (
            "  release:\n    uses: ./.github/workflows/release.yml\n"
        )
        findings = self.d_findings(text)
        self.assertEqual(len(findings), 1)
        self.assertIn("deploy", findings[0])

    def test_step_uses_does_not_exempt_a_runner_job(self):
        text = ONE_JOB_UNCOVERED.replace(
            "      - run: echo deploy\n", "      - uses: actions/checkout@v4\n"
        )
        self.assertEqual(len(self.d_findings(text)), 1)

    def test_multiline_timeout_value(self):
        text = BOTH_JOBS_COVERED.replace(
            "timeout-minutes: 20", "timeout-minutes:\n      20"
        )
        self.assertEqual(self.d_findings(text), [])

    def test_multiline_timeout_value_after_comments_and_blank_lines(self):
        text = BOTH_JOBS_COVERED.replace(
            "timeout-minutes: 20", "timeout-minutes: # duration\n\n      # minutes\n      20"
        )
        self.assertEqual(self.d_findings(text), [])

    def test_empty_timeout_does_not_consume_a_sibling_property(self):
        text = BOTH_JOBS_COVERED.replace("timeout-minutes: 20", "timeout-minutes:")
        self.assertEqual(len(self.d_findings(text)), 1)

    def test_empty_timeout_does_not_consume_the_next_job(self):
        text = BOTH_JOBS_COVERED.replace("timeout-minutes: 10", "timeout-minutes:")
        text = text.replace("    steps:\n      - run: echo build\n", "")
        findings = self.d_findings(text)
        self.assertEqual(len(findings), 1)
        self.assertIn("build", findings[0])

    def test_one_job_cannot_cover_another(self):
        findings = self.d_findings(ONE_JOB_UNCOVERED)
        self.assertEqual(len(findings), 1)
        self.assertIn("deploy", findings[0])
        self.assertNotIn("build", findings[0])

    def test_each_uncovered_job_is_named(self):
        findings = self.d_findings(NEITHER_JOB_COVERED)
        self.assertEqual(len(findings), 2)
        self.assertIn("build", findings[0])
        self.assertIn("deploy", findings[1])

    def test_timeout_in_a_comment_does_not_cover_a_job(self):
        text = ONE_JOB_UNCOVERED.replace(
            "  deploy:\n", "  deploy:\n    # timeout-minutes: 20\n"
        )
        self.assertEqual(len(self.d_findings(text)), 1)

    def test_step_timeout_does_not_cover_a_job(self):
        text = ONE_JOB_UNCOVERED.replace(
            "      - run: echo deploy\n",
            "      - run: echo deploy\n        timeout-minutes: 1\n",
        )
        self.assertEqual(len(self.d_findings(text)), 1)

    def test_timeout_text_in_a_run_block_does_not_cover_a_job(self):
        text = ONE_JOB_UNCOVERED.replace(
            "      - run: echo deploy\n",
            "      - run: |\n          echo 'timeout-minutes: 20'\n",
        )
        self.assertEqual(len(self.d_findings(text)), 1)

    def test_nested_mapping_timeout_does_not_cover_a_job(self):
        text = ONE_JOB_UNCOVERED.replace(
            "  deploy:\n", "  deploy:\n    env:\n      timeout-minutes: 20\n"
        )
        self.assertEqual(len(self.d_findings(text)), 1)

    def test_quoted_keys_and_alternate_indentation(self):
        text = ONE_JOB_UNCOVERED.replace("jobs:", "'jobs':")
        text = text.replace("  build:", "  'build':").replace("  deploy:", '  "deploy":')
        text = text.replace("    timeout-minutes:", "    'timeout-minutes':")
        text = "\n".join("  " + line if line.startswith(" ") else line
                         for line in text.splitlines())
        findings = self.d_findings(text)
        self.assertEqual(len(findings), 1)
        self.assertIn("deploy", findings[0])

    def test_timeout_outside_jobs_does_not_cover_a_job(self):
        text = ONE_JOB_UNCOVERED + "env:\n  timeout-minutes: 20\n"
        self.assertEqual(len(self.d_findings(text)), 1)

    def test_cli_reports_the_uncovered_job(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "wf.yml")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(ONE_JOB_UNCOVERED)
            code, out = run_main([path])
        self.assertEqual(code, 1)
        self.assertIn("FINDING D", out)
        self.assertIn("deploy", out)
        self.assertIn("files checked: 1, files failing: 1", out)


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
