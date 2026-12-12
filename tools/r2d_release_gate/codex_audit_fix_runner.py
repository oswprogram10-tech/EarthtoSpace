"""R2D-DPLUS-06: run the Codex R2D-AUDIT-FIX harness code/gate_audit.py (81 probes) against a package, unchanged.

Usage: python -I codex_audit_fix_runner.py --harness CODEX_FIX/code/gate_audit.py --pkg PKG --scratch WORK --output OUT
                                           [--mode raw|adapted] [--guard] [--lf] [--codex-results CODEX_FIX/INDEPENDENT_ADDITIONAL_TESTS.csv]

The harness file is loaded as a module and its own classes run; its probes, recipes and expected results are not edited.
  --mode raw      the harness exactly as written (its own __main__ loop is reproduced: per-group try/except, report()).
  --mode adapted  one fixture adaptation, recorded in RUN_NOTES.json: when the harness writes its test policy
                  alternate-policy.json (a copy of the F-111-R1-G2 entry under AUDIT-OUTSIDE), the copied entry gets the
                  approved_outputs of its own label (validation.log names the label; gate_testlib.derived_label_binding).
                  Under policy v2 an entry copied without this is a policy that approves F-111-R1-G2's outputs for
                  another label, and FIX-06-03 refuses that build (G-APPROVED-OUTPUT, exit 1), so the PS-02/PS-05/PS-06
                  fixtures and the IL-02 contender cannot be set up. For a package whose policy has no approved_outputs
                  (DPLUS-05) the adaptation changes nothing.
  --guard         per-probe capture of OSError in verify_reject (Windows: IC-10 needs the symlink privilege); such a
                  probe is recorded NOT_RUN with the error, instead of ending the rest of the contract group.
  --lf            Windows only matters: the harness writes COMPLETE with Path.write_text(sha + "\n"), which Windows text
                  mode turns into CRLF, so every resealed fixture is refused for V-COMPLETE (a newline artifact, not the
                  probe's tamper). --lf makes Path.write_text in this process write "\n" untranslated (as on Linux).
                  Probes that need POSIX signals (IL-K*: SIGKILL exit -9) or unlinking an open file (IL-unlink) still
                  cannot pass on Windows; the Linux run is the reference.
  --no-reap       (R2D-DPLUS-10) do not reap the harness's worker processes (the DPLUS-06..09 behaviour).
Worker reaping (R2D-DPLUS-10, D09-O03; default on): the harness starts gate workers with Audit.spawn and releases them
through its own signal file (<events>.release). When a probe group raises before it releases a worker (on Windows
IL-unlink: unlinking the open lock file fails), that worker waits at its injected hold stage for ever. After each probe
group the runner lists the workers the group started that are still running, records them (group, tag, pid, hold
stage, last event, the group's exception), sends the harness's own release signal, waits up to 10 s, and only then
kills a worker that is still running. Probes, recipes and expected results are not changed; the results of the group
were recorded before the reaping. RUN_NOTES.json: "reaped_workers" and "workers_running_at_end" (0 expected).
Outputs in OUT: INDEPENDENT_ADDITIONAL_TESTS.csv and gate_trace.json (written by the harness), RUN_NOTES.json,
COMPARISON_WITH_CODEX.csv (when --codex-results is given).
"""
import argparse
import copy
import csv
import importlib.util
import json
import os
import platform
import sys
import time
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gate_testlib as T  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--harness", required=True)
    ap.add_argument("--pkg", required=True)
    ap.add_argument("--scratch", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--mode", choices=("raw", "adapted"), default="raw")
    ap.add_argument("--guard", action="store_true")
    ap.add_argument("--lf", action="store_true")
    ap.add_argument("--codex-results")
    ap.add_argument("--no-reap", action="store_true")
    a = ap.parse_args()
    spec = importlib.util.spec_from_file_location("gate_audit", os.path.abspath(a.harness))
    ga = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ga)
    pkg = os.path.abspath(a.pkg)
    notes = {"harness": os.path.basename(a.harness), "mode": a.mode, "guard": a.guard, "lf": a.lf,
             "platform": platform.platform(), "python": platform.python_version(), "adaptations": []}
    if a.mode == "adapted":
        orig_write = ga.write

        def write(path, obj):
            if Path(path).name == "alternate-policy.json" and isinstance(obj, dict):
                obj = copy.deepcopy(obj)
                allow = obj.get("release_allowlist", {})
                for lb, s in allow.items():
                    if lb != ga.LABEL and isinstance(s, dict) and "approved_outputs" in s:
                        s["approved_outputs"] = T.derived_label_binding(pkg, allow[ga.LABEL], lb)
                        notes["adaptations"].append(f"alternate-policy.json: approved_outputs of {lb} set to its own "
                                                    f"label's binding (validation.log label line)")
            return orig_write(path, obj)
        ga.write = write
    if a.lf:
        orig_wt = Path.write_text

        def write_text(self, data, encoding=None, errors=None, newline=None):
            return orig_wt(self, data, encoding=encoding, errors=errors, newline="" if newline is None else newline)
        Path.write_text = write_text
        notes["adaptations"].append("Path.write_text writes newlines untranslated (COMPLETE ends in LF as on Linux)")
    if a.guard:
        orig_vr = ga.Audit.verify_reject

        def verify_reject(self, id, desc, recipe, **kw):
            try:
                return orig_vr(self, id, desc, recipe, **kw)
            except OSError as x:
                self.rec(id, desc + " => exit 7", f"fixture could not be set up on this OS: {type(x).__name__}: {x}",
                         "NOT_RUN")
                notes["adaptations"].append(f"{id}: NOT_RUN ({type(x).__name__})")
        ga.Audit.verify_reject = verify_reject
    spawned = []
    # Observation is independent of intervention, including --no-reap.
    orig_spawn = ga.Audit.spawn

    def spawn(self, tag, hold, argv):
        job = orig_spawn(self, tag, hold, argv)
        spawned.append((tag, hold, job))
        return job
    ga.Audit.spawn = spawn
    notes["reap"] = not a.no_reap
    notes["reaped_workers"] = []
    au = ga.Audit(Path(pkg), Path(a.scratch).resolve(), Path(a.output).resolve())
    for group in (au.contract, au.pointers, au.policy_cases, au.anchor, au.concurrency):
        err = None
        try:
            group()
        except Exception as exc:  # the harness's own __main__ does the same
            err = repr(exc)
            au.rec(group.__name__, "all probes complete", repr(exc), "ERROR")
        finally:
            pending = [] if a.no_reap else [x for x in spawned if x[2][0].poll() is None]
            for tag, hold, (p, log, cmd) in pending:
                try:
                    ev = ga.Audit.events(log)
                except Exception:  # noqa: BLE001 - the record only
                    ev = []
                entry = {"group": group.__name__, "tag": tag, "pid": p.pid, "hold_stage": hold,
                         "last_event": ev[-1][0] if ev else None, "group_exception": err,
                         "cause": "harness: the worker waits at its injected hold stage for the release signal, which "
                                  "the group did not send" + (" because it raised" if err else "")}
                try:
                    Path(str(log) + ".release").touch()
                except OSError as x:
                    # Preserve the group result and still apply the normal grace period.
                    entry["signal_error"] = repr(x)
                t = time.monotonic() + 10
                while p.poll() is None and time.monotonic() < t:
                    time.sleep(0.05)
                if p.poll() is None:
                    try:
                        p.kill()
                        entry["action"] = "killed after the release signal had no effect within 10 s"
                    except OSError as x:
                        entry["action"] = f"kill failed: {x!r}"
                else:
                    entry["action"] = "released by the harness's own release signal"
                try:
                    p.communicate(timeout=20)
                except Exception:  # noqa: BLE001
                    pass
                entry["exit"] = p.returncode
                notes["reaped_workers"].append(entry)
            spawned[:] = [x for x in spawned if x[2][0].poll() is None]
    notes["workers_running_at_end"] = len([x for x in spawned if x[2][0].poll() is None])
    au.report()
    counts = {}
    for r in au.results:
        counts[r["result"]] = counts.get(r["result"], 0) + 1
    notes["counts"] = counts
    notes["probes"] = len(au.results)
    if a.codex_results:
        with open(a.codex_results, encoding="utf-8", newline="") as f:
            cx = {r["id"]: r for r in csv.DictReader(f)}
        rows = []
        for r in au.results:
            c = cx.get(r["id"], {})
            rows.append({"id": r["id"], "codex_result": c.get("result", "(not in Codex run)"), "this_run": r["result"],
                         "changed": "yes" if c.get("result") != r["result"] else "no"})
        for i in sorted(set(cx) - {r["id"] for r in au.results}):
            rows.append({"id": i, "codex_result": cx[i]["result"], "this_run": "(not reached)", "changed": "yes"})
        with open(os.path.join(a.output, "COMPARISON_WITH_CODEX.csv"), "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
    with open(os.path.join(a.output, "RUN_NOTES.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(notes, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")
    print("RESULT", json.dumps(counts, sort_keys=True), "probes", len(au.results))
    return 0 if set(counts) == {"PASS"} and not notes["workers_running_at_end"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
