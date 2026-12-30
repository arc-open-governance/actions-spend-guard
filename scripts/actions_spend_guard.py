#!/usr/bin/env python3
"""GitHub Actions spend-guard checker.

Audits GitHub Actions workflow files for the spend patterns behind the
December 2026 runaway-bill failures (agent-triggered CI running up
five-figure charges; budgets that refuse jobs only after the money is
gone):

  A  SUPERSEDED-RUNS-KEEP-BILLING
     A schedule/push/pull_request workflow whose concurrency control
     does not cancel superseded runs (no concurrency block at all, or
     cancel-in-progress is not true). Queued and in-progress runs of a
     superseded tree still execute, and every minute bills.

  B  DOUBLE-EXECUTION-AFTER-MERGE
     The workflow triggers on BOTH pull_request and push to the
     default branch. The suite runs on the PR, then the merge (or
     squash) produces a push of the same tree and the suite runs
     again in full.

  C  BURST-FAN-OUT
     A pull_request workflow with no concurrency grouping: every PR
     event starts an independent full run, so a burst of PRs (the
     normal working pattern of coding agents) multiplies the bill
     linearly. Housekeeping workflows on pull_request types [closed]
     are the extreme form: each close fires a full repo-wide sweep.

  D  NO-FILE-LEVEL-STOP
     The stop discipline a workflow file itself can carry: a job
     timeout (timeout-minutes; GitHub's default is 360 minutes per
     job) and no billed idle time (sleep steps inside run blocks).
     Each runner job needs its own timeout; a timeout on another job or
     an individual step does not bound that job's total duration.
     An unbounded job leaves runaway duration to the account
     budget, which is a settings page, not a property of the run.

Usage:
  python3 actions_spend_guard.py <path> [<path> ...]
  Paths may be workflow files or directories (searched recursively
  for .yml/.yaml). Exit code 0 when every file passes, 1 when any
  file fails a check, 2 on usage error.

Output: one line per finding, then one verdict line per file, then a
single estate verdict in the form

  ACTIONS-SPEND-GUARD: PASS <files-checked>
  ACTIONS-SPEND-GUARD: FAIL <pattern> <file> <evidence>

Standard library only. The scan is structural (trigger keys,
concurrency values, timeout keys, sleep steps read from the file
text), so it runs anywhere python3 does, with no YAML dependency.
What a file cannot show (the account's budget amount, whether its
stop-spending option is ticked, actual billed minutes) is outside
this checker's reach and is named as such in the skill's Limits.
"""

import os
import re
import sys

DEFAULT_BRANCHES = ("main", "master")


def _indent(line):
    return len(line) - len(line.lstrip(" "))


def _strip_comment(line):
    # Remove a trailing YAML comment that is not inside quotes. Good
    # enough for the structural keys this scanner reads.
    in_s = in_d = False
    for i, ch in enumerate(line):
        if ch == "'" and not in_d:
            in_s = not in_s
        elif ch == '"' and not in_s:
            in_d = not in_d
        elif ch == "#" and not in_s and not in_d and (i == 0 or line[i - 1] in " \t"):
            return line[:i]
    return line


def parse_triggers(text):
    """Return a dict of trigger name -> raw block text (best effort,
    indentation based), plus flags for inline forms."""
    lines = text.splitlines()
    triggers = {}
    on_idx = None
    on_indent = 0
    for i, raw in enumerate(lines):
        line = _strip_comment(raw)
        if re.match(r"^on\s*:", line):
            on_idx, on_indent = i, 0
            rest = line.split(":", 1)[1].strip()
            if rest.startswith("["):
                for name in re.findall(r"[A-Za-z_]+", rest):
                    triggers.setdefault(name, "")
                return triggers
            if rest and re.match(r"^[A-Za-z_]+$", rest):
                triggers.setdefault(rest, "")
                return triggers
            break
        if re.match(r"^\"on\"\s*:", line) or re.match(r"^'on'\s*:", line):
            on_idx, on_indent = i, 0
            break
    if on_idx is None:
        return triggers
    # Mapping form: trigger keys are the keys indented one level in.
    current = None
    current_indent = None
    for raw in lines[on_idx + 1:]:
        line = _strip_comment(raw)
        if not line.strip():
            continue
        ind = _indent(line)
        if ind <= on_indent and line.strip():
            break
        stripped = line.strip()
        m = re.match(r"^-\s+([A-Za-z_]+)\s*$", stripped)
        if m and (current_indent is None or ind <= (current_indent or ind)):
            triggers.setdefault(m.group(1), "")
            current = m.group(1)
            continue
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*:(.*)$", stripped)
        if m and (current_indent is None or ind <= current_indent):
            current = m.group(1)
            current_indent = ind
            triggers.setdefault(current, "")
            if m.group(2).strip():
                triggers[current] += m.group(2).strip() + "\n"
            continue
        if current is not None:
            triggers[current] += line + "\n"
    return triggers


def parse_job_timeouts(text):
    """Map block-style job IDs to timeout presence; None marks reusable calls."""
    timeouts = {}
    jobs_indent = job_indent = field_indent = None
    current = None
    pending_timeout = False
    for raw in text.splitlines():
        line = _strip_comment(raw)
        if not line.strip():
            continue
        if jobs_indent is None:
            if re.match(r"^(?:jobs|\"jobs\"|'jobs')\s*:\s*$", line):
                jobs_indent = _indent(line)
            continue
        ind = _indent(line)
        if ind <= jobs_indent:
            break
        key = re.match(r"^(['\"]?)([A-Za-z_][A-Za-z0-9_-]*)\1\s*:(.*)$", line.strip())
        if key and (job_indent is None or ind == job_indent):
            job_indent = ind
            current = key.group(2)
            timeouts[current] = False
            field_indent = None
            pending_timeout = False
        elif current is not None and ind > job_indent:
            if field_indent is None:
                field_indent = ind
            # YAML plain scalars may start on the next non-comment line.
            # A sibling field ends an empty timeout rather than supplying it.
            if pending_timeout:
                if ind > field_indent and timeouts[current] is not None:
                    timeouts[current] = True
                pending_timeout = False
            # Nested step/env keys and script text cannot bound the whole job.
            if ind == field_indent and key:
                if key.group(2) == "uses":
                    # Calls cannot set timeout-minutes; the callee owns its jobs.
                    timeouts[current] = None
                elif key.group(2) == "timeout-minutes" and timeouts[current] is not None:
                    if key.group(3).strip():
                        timeouts[current] = True
                    else:
                        pending_timeout = True
    return timeouts


def cron_runs_per_month(cron):
    """Approximate scheduled runs/month from a 5-field cron string.
    Returns None when the shape is not one this estimator reads."""
    fields = cron.split()
    if len(fields) != 5:
        return None
    minute, hour = fields[0], fields[1]

    def count(field):
        if field == "*":
            return None
        if field.startswith("*/"):
            try:
                return ("step", int(field[2:]))
            except ValueError:
                return None
        parts = [p for p in field.split(",") if p.strip().isdigit()]
        if len(parts) == len(field.split(",")):
            return ("list", len(parts))
        return None

    mc, hc = count(minute), count(hour)
    if minute == "*" and hour == "*":
        return 60 * 24 * 30
    if mc and mc[0] == "step" and hour == "*":
        return int(60 / mc[1]) * 24 * 30
    if mc and mc[0] == "list" and hour == "*":
        return mc[1] * 24 * 30
    if minute.isdigit() and hc and hc[0] == "step":
        return int(24 / hc[1]) * 30
    if minute.isdigit() and hour.isdigit():
        return 30
    if minute.isdigit() and hc and hc[0] == "list":
        return hc[1] * 30
    return None


def audit_file(path):
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    findings = []  # (pattern, evidence)
    triggers = parse_triggers(text)
    names = set(triggers)

    # --- concurrency posture -------------------------------------
    has_concurrency = re.search(r"^\s*concurrency\s*:", text, re.M) is not None
    cip_values = re.findall(r"cancel-in-progress\s*:\s*([A-Za-z]+)", text)
    cancels = any(v.lower() == "true" for v in cip_values)

    event_driven = bool(names & {"schedule", "push", "pull_request", "pull_request_target"})

    # --- A: superseded runs keep billing -------------------------
    if event_driven and not cancels:
        if not has_concurrency:
            evidence = "no concurrency block; superseded runs are never cancelled"
        else:
            evidence = "concurrency present but cancel-in-progress is not true; superseded runs queue and still execute"
        sched = triggers.get("schedule", "")
        crons = re.findall(r"cron\s*:\s*[\"']?([^\"'\n]+)", sched)
        for cron in crons:
            rpm = cron_runs_per_month(cron.strip())
            if rpm:
                evidence += "; schedule '%s' fires ~%d runs/month" % (cron.strip(), rpm)
        findings.append(("A", evidence))

    # --- B: double execution after merge --------------------------
    if "pull_request" in names and "push" in names:
        push_block = triggers.get("push", "")
        branch_lines = re.findall(r"branches\s*:\s*\[([^\]]*)\]", push_block)
        branch_lines += re.findall(r"branches\s*:\s*\n((?:\s*-\s*.+\n?)+)", push_block)
        joined = " ".join(branch_lines)
        branch_items = re.findall(r"[A-Za-z0-9_*./-]+", joined)
        # Narrow exemption: a push trigger path-filtered to nothing
        # but workflow files does not re-run on a merged code tree.
        path_entries = []
        in_paths = False
        paths_indent = 0
        for pline in push_block.splitlines():
            pm = re.match(r"^(\s*)paths\s*:\s*(.*)$", pline)
            if pm:
                in_paths, paths_indent = True, len(pm.group(1))
                inline = pm.group(2).strip()
                if inline.startswith("["):
                    path_entries += re.findall(r"[^\s,\[\]\"']+", inline)
                elif inline:
                    path_entries.append(inline.strip("\"'"))
                continue
            if in_paths:
                im = re.match(r"^(\s*)-\s*[\"']?([^\"'\s]+)", pline)
                if im and len(im.group(1)) > paths_indent:
                    path_entries.append(im.group(2))
                elif pline.strip():
                    in_paths = False
        workflow_only_paths = bool(path_entries) and all(
            p.startswith(".github/workflows/") for p in path_entries)
        if workflow_only_paths:
            pass
        elif not branch_items:
            findings.append(("B", "triggers on pull_request and on push with no branch filter; the merged tree runs the full workflow a second time on push"))
        elif any(b in DEFAULT_BRANCHES for b in branch_items):
            findings.append(("B", "triggers on pull_request and on push to %s; the merged tree runs the full workflow a second time on push" % "/".join(sorted(set(b for b in branch_items if b in DEFAULT_BRANCHES)))))
        # push restricted to non-default branches only: no overlap, no finding.

    # --- C: burst fan-out -----------------------------------------
    if "pull_request" in names and not has_concurrency:
        pr_block = triggers.get("pull_request", "")
        if re.search(r"types\s*:\s*\[[^\]]*closed", pr_block) or re.search(r"-\s*closed\b", pr_block):
            findings.append(("C", "fires on every pull_request close with no concurrency grouping; each close starts an independent full run, so PR-close bursts multiply the cost"))
        else:
            findings.append(("C", "pull_request workflow with no concurrency grouping; every PR event starts an independent full run, so a burst of PRs multiplies the cost linearly"))

    # --- D: no file-level stop ------------------------------------
    job_timeouts = parse_job_timeouts(text)
    for job, has_timeout in job_timeouts.items():
        if has_timeout is False:
            findings.append(("D", "job '%s' has no timeout-minutes; a stuck or looping job runs to GitHub's 360-minute default" % job))
    if not job_timeouts and "timeout-minutes" not in text:
        # Preserve the file-level fallback when no block-style jobs were found.
        findings.append(("D", "no timeout-minutes anywhere in the file; a stuck or looping job runs to GitHub's 360-minute default"))
    # Materiality floor: sub-30-second sleeps are poll loops, not
    # billed idle time of consequence; 30s and above is a wait the
    # runner bills for.
    sleeps = [int(s) for s in re.findall(r"\bsleep\s+(\d+)\b", text) if int(s) >= 30]
    if sleeps:
        findings.append(("D", "billed idle time: sleep %s inside run steps; the runner bills while it waits" % ", ".join(str(s) for s in sleeps)))
    return findings


def collect(paths):
    files = []
    for p in paths:
        if os.path.isdir(p):
            for root, _dirs, names in os.walk(p):
                for n in sorted(names):
                    if n.endswith((".yml", ".yaml")):
                        files.append(os.path.join(root, n))
        elif os.path.isfile(p):
            files.append(p)
        else:
            print("no such path: %s" % p, file=sys.stderr)
            return None
    return sorted(files)


def main(argv):
    if len(argv) < 2:
        print(__doc__.splitlines()[0])
        print("usage: actions_spend_guard.py <file-or-dir> [...]")
        return 2
    files = collect(argv[1:])
    if files is None:
        return 2
    failed = 0
    first_fail = None
    for f in files:
        findings = audit_file(f)
        for pattern, evidence in findings:
            print("FINDING %s %s %s" % (pattern, f, evidence))
        if findings:
            failed += 1
            if first_fail is None:
                first_fail = (findings[0][0], f, findings[0][1])
            print("FILE FAIL %s (%d finding%s)" % (f, len(findings), "s" if len(findings) > 1 else ""))
        else:
            print("FILE PASS %s" % f)
    if failed:
        pattern, f, evidence = first_fail
        print("ACTIONS-SPEND-GUARD: FAIL %s %s %s" % (pattern, f, evidence))
        print("files checked: %d, files failing: %d" % (len(files), failed))
        return 1
    print("ACTIONS-SPEND-GUARD: PASS %d files" % len(files))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
