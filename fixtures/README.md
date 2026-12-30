# Public PASS corpus

These synthetic, real-world-shaped workflows exercise the checker's PASS path.
They are contributed under the repository's [MIT-0 license](../LICENSE).
The deployment, PR-suite and housekeeping shapes start from the existing test
cases; the scheduled and multi-job shapes broaden the public coverage.
The `echo` steps stand in for real work, so the files need no credentials or
external services. They are input data here, outside `.github/workflows/`.

From the repository root, run:

```bash
python3 -m unittest discover -s tests -v
python3 scripts/actions_spend_guard.py fixtures
```

The checker should exit with status 0 and print
`ACTIONS-SPEND-GUARD: PASS 6 files`. CI runs both commands; the unit suite also
requires at least six workflows so an empty corpus cannot silently pass.

| Workflow | Why the checker reports PASS |
| --- | --- |
| [dispatch-deploy.yml](dispatch-deploy.yml) | Manual dispatch has no schedule/push/PR fan-out; the deployment job has a timeout. |
| [pull-request-suite.yml](pull-request-suite.yml) | PR runs share a group per ref, cancel superseded runs and have a job timeout. There is no push trigger duplicating the merged tree. |
| [workflow-housekeeping.yml](workflow-housekeeping.yml) | The push trigger only watches workflow files, matching pattern B's narrow path exemption. Concurrency cancels superseded work and the sweep job is bounded. |
| [develop-branch-ci.yml](develop-branch-ci.yml) | Pushes are restricted to `develop`, outside the checker's default-branch set. This example assumes the repository's default branch is `main`. Runs are grouped, cancelled when superseded and bounded. |
| [scheduled-maintenance.yml](scheduled-maintenance.yml) | Scheduled runs use one concurrency group with cancellation and a bounded maintenance job. |
| [multi-job-ci.yml](multi-job-ci.yml) | A grouped PR run cancels superseded work, and both dependent runner jobs have their own timeouts. |

None of the fixtures contains a billed idle wait at or above the checker's
30-second threshold. PASS describes the four structural checks; it does not
prove an account budget is configured or predict the bill. Workflow-only path
filters can still run when workflow files change.

To contribute another shape, add a `.yml` or `.yaml` workflow here, document why
it should pass in the table and run both commands above. Update the expected
file count when the corpus grows. Keep the examples synthetic and self-contained,
with direct timeouts on all runner jobs, so no private estate or service is
needed to reproduce the verdict.
