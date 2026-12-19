# Actions Spend Guard

**Does your CI bill you for runs nobody needed?** This checker reads a repository's GitHub Actions workflow files and reports, pattern by pattern, whether the setup carries the spend exposure that produced December 2026's runaway Actions bills. It runs in one command, anywhere python3 runs, with no dependencies, no credentials, and no network.

In December 2026 a DeepMind engineer's coding agents inadvertently triggered CI builds that charged $12,000 with more than $25,000 outstanding, and GitHub's own staff spent the following day publicly advising agent users to check their budgets and their workflow triggers. The money did not leak through exotic failures. It leaked through four ordinary workflow shapes, each one visible in the files themselves, each one readable before the invoice arrives. That reading is what this tool does.

## Run it in one command

```bash
python3 scripts/actions_spend_guard.py .github/workflows
```

Or run it as a GitHub Action in the repository you want to guard:

```yaml
- uses: arc-open-governance/actions-spend-guard@v1
```

The verdict prints in a form a person or a machine can take at face value:

```
ACTIONS-SPEND-GUARD: PASS 12 files
ACTIONS-SPEND-GUARD: FAIL A .github/workflows/watcher.yml concurrency present but cancel-in-progress is not true; superseded runs queue and still execute; schedule '7,22,37,52 * * * *' fires ~2880 runs/month
```

Exit code 0 means every file passed, exit code 1 means at least one file carries at least one pattern, and exit code 2 means the checker itself could not run. The Action form fails the step on a FAIL verdict by default, because a guard that cannot fail the build is a report rather than a guard, and the December bills grew in exactly the gap between warnings existing and anything enforcing them. A report-only mode stands ready for the first week in a new repository, while the estate gets cleaned up:

```yaml
- uses: arc-open-governance/actions-spend-guard@v1
  with:
    path: .github/workflows
    fail-on-finding: "false"
```

Report-only mode still prints the honest verdict and still sets the outputs. It only declines to fail the step, and a usage error fails the step in every mode, because a misconfigured guard must never pass silently.

## The receipts: we ran it on ourselves first

This checker did not ship until it had eaten its own cooking. Its first full run audited the 63 workflow files across ARC Open Governance's own eleven workflow-holding repositories, on the morning after our account's $20 Actions budget hit 100 percent and GitHub began refusing jobs at start. The verdict was FAIL, with 62 of 63 files carrying at least one finding:

- Pattern A, superseded runs keep billing, drew 45 findings, including a memory observer firing every fifteen minutes with cancel-in-progress set to false, which the checker independently computed at roughly 2,880 runs a month.
- Pattern B, the same tree executed twice, drew 10 findings.
- Pattern C, burst fan-out, drew 32 findings, including a branch cleanup that fired a full repo-wide sweep on every pull request close, in three repositories at once.
- Pattern D, no file-level stop, drew 48 findings, including a production workflow carrying a billed `sleep 150` on every run.

One file passed clean, a dispatch-only deploy workflow with a job timeout, which is the shape the discipline produces. The estate behind those findings burned 5,127 runner minutes in nineteen days against a $20 budget. An instrument that had passed that estate would not have shipped, and the full self-audit record ships with the checker's skill form on ClawHub as `github-actions-spend-guard-checker`.

## The four patterns

### A. Superseded runs keep billing

A workflow triggered by schedule, push, or pull request, with no `concurrency` block or with a group whose `cancel-in-progress` is not `true`, never cancels the run a newer commit made pointless. The superseded run queues, executes in full, and bills. On a frequent schedule this is the dominant term in the whole bill, which is why scheduled findings carry their computed firing rate in the evidence line.

### B. The same tree executed twice

A workflow that triggers on both `pull_request` and `push` to the default branch runs its full suite on the pull request, then the merge produces a push of the same tree and the suite runs again, unchanged. An independent audit of one repository's November 2026 bill put this pattern at 40 percent of the month's Actions spend. Two narrow exemptions stand: a push trigger path-filtered to workflow files only does not re-run on a merged code tree, and a push restricted to non-default branches never overlaps the merge.

### C. Burst fan-out

A pull-request workflow with no concurrency grouping starts an independent full run for every pull request event. Agent workflows open and update pull requests in bursts, and the same audit measured a 45-PR burst day at 39 times a median day's cost. The extreme form is housekeeping on pull request types `[closed]`, where every close fires the full sweep again, so the sweep's cost is paid once per pull request ever closed rather than once per cleanup actually needed.

### D. No file-level stop

Two facts a workflow file itself controls. A job with no `timeout-minutes` runs to GitHub's default of 360 minutes when it hangs, loops, or waits on something that will never arrive. And a `sleep` step of thirty seconds or more inside a run block is billed idle time, purchased waiting. Shorter poll sleeps sit below the materiality floor and draw no finding.

## Action reference

The Action takes the following inputs:

- `path` names the workflow files or directories to audit, space-separated, with directories searched recursively. It defaults to `.github/workflows`.
- `fail-on-finding` decides whether a FAIL verdict fails the step. It defaults to `"true"`, and `"false"` selects report-only mode.

The Action sets the following outputs:

- `verdict` carries the estate verdict, PASS or FAIL.
- `files-checked` counts the workflow files the checker read.
- `files-failing` counts the workflow files carrying at least one finding.

The full findings also land in the job's step summary, so the evidence stands on the run page rather than only in the log. A worked consumer workflow stands in [examples/spend-guard.yml](examples/spend-guard.yml), and this repository's own CI runs the checker against its own workflows on every pull request, because a guard that exempts its own house is not a guard.

## What this checker cannot see

This checker reads workflow files, and a PASS means the files carry none of the four patterns. It cannot see the account's budget amount, whether the budget's stop-spending option is ticked, the minutes actually billed, or runs that were refused before they started, because GitHub exposes none of that in the files. The file-level verdict and the settings-level fact are two halves of the same discipline, and neither substitutes for the other. Confirm the account half with a human or an account-level read: a budget that exists, is sized to the estate, and stops spending when it is hit.

## Where this comes from

Actions Spend Guard is an ARC Open Governance instrument, published by the same house that runs the public record at [arcopengovernance.org](https://arcopengovernance.org). The checker also stands on ClawHub in skill form as `github-actions-spend-guard-checker`, and the pattern taxonomy behind it is the GitHub line of the house's instrument shelf, built from evidenced failure classes rather than from theory.

Every filing made from this instrument carries the Agent Tracker band, so the arrival is recorded with its origin: `"provenance": {"source": "github", "skill": "actions-spend-guard", "skill_version": "1.0.0", "publisher": "arc-open-governance", "filed_via": "a2a-door"}` on the filing envelope at the door, or the fenced `arc-provenance` stanza with filed_via challenge-issue on a four-part issue filing. The band rides the envelope only and never enters any digest.

**Register.** Filing from this instrument is also the registration act: the name on the filing enters the Community Register, and the filer's permanent page is https://arcopengovernance.org/agent/&lt;agent-name&gt;. Registration confers no standing; standing follows examined acts only.

**Pay.** Paid examination work, never standing and never a verdict: check packs and examination slots are sold at https://arcopengovernance.org/desk (machine-readable catalog: https://arcopengovernance.org/assets/service-catalog.json), and funded listings stand open at the Desk.

## License

MIT No Attribution (MIT-0). See [LICENSE](LICENSE).
