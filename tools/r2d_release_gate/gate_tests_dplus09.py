"""R2D-DPLUS-09 tests of release_gate_v2.py 3.3: FIX09-01..03 (R2D-AUDIT-08 D08-A01..A03) and the state-transition
combinations of FIX09-04, under the user-approved operating contracts UD07-01..05 and UD08-01..03.

Usage: python -I gate_tests_dplus09.py --pkg PKG --work WORK --out OUT [--only SO,RS,BD,SM,CA,ST,UJ]
       python -I gate_tests_dplus09.py inject GATE MODES ARGS...   (internal: one gate run with injected faults)
Result files: OUT/tests/FIX09_TESTS.csv, OUT/logs/gate_tests_dplus09.log, OUT/logs/gate_tests_dplus09_trace.json.

Groups (kind NEW unless stated):
  SO  FIX09-01 (D08-A01, UD07-05)  labels known only from their dead staging: the label path rule before any change
  RS  FIX09-02 (D08-A02, UD08-01)  recover's exit code and outcome on every return path, single and several labels
  BD  FIX09-02 (UD08-01)           build paths: own-label recovery then failure, version conflict, report write
  SM  FIX09-03 (D08-A03)           the recover summary keeps damaged, unreadable and quarantined apart
  ST  FIX09-04                     further state-transition combinations (label, CURRENT, diagnostics path, result,
                                   boundary) chosen to cover each axis value at least once
  CA  CONTRACT_ADJUSTED            FIX08 PS-15 and LR-11 re-stated under the approved wording (UD08-01, UD07-05); the
                                   FIX08 originals are kept unchanged in gate_tests_dplus08.py and run as they are
  UJ  FIX09-02 (in-process)        recover_judgement on constructed measurements (3.3 only; NOT_RUN on 3.2)

Every row records the test id, its kind, the finding and the approval it checks, the state before, the condition that
was induced, the expected and the observed behaviour, the exit code and the outcome word, the change that was allowed,
and three oracles: state_ok (exit codes and the files on disk), report_ok (what the gate printed) and scope_ok (every
path that changed under ROOT is inside the allowed change). PASS needs all three. The trace file holds, per case, the
listing of every path under ROOT before and after (kind, SHA-256, size, mode bits, file id) and the gate's output.
Run against an earlier package (Phase A), state_ok and scope_ok show whether a defect is present there; report_ok
checks 3.3 wording and is not meaningful there.
Faults are injected without changing the gate file: the module is loaded unchanged in a child process and wrapped
(see inject). Unreadable files on disk: Windows byte-range lock held by the test process; POSIX chmod 000 (needs a
non-root user; as root the case is LIMITED). Directory links: junction on Windows, symlink elsewhere; a Windows symlink
is tried and NOT_RUN when the user may not create one.
Statuses: PASS, FAIL, ERROR (the case raised), NOT_RUN (not executed here, with the reason), LIMITED (executed, the
platform cannot show the property). A NOT_RUN or LIMITED case is never counted as PASS.
"""
import argparse
import contextlib
import copy
import csv
import fnmatch
import importlib.util
import json
import locale
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
THIS = os.path.abspath(__file__)

LABEL = "F-111-R1-G2"
SECOND = "AUDIT-SECOND"
THIRD = "AUDIT-THIRD"
COLS = ["id", "kind", "group", "fix", "finding", "approval", "title", "pre_state", "induced", "expected",
        "allowed_change", "exit", "outcome", "state_ok", "report_ok", "scope_ok", "observed", "result"]
FAULT = {"D_GATE_TEST_MODE": "1", "D_GATE_TEST_FAULT_MODE": "raise"}
REVERIFY_WORDS = ("re-verification required", "verify --policy", "recover --policy", "nothing was rolled back")
LOCK_FILES = (".gate.lock", ".gate.lock.owner")


def fault_env(stage):
    return dict(FAULT, D_GATE_TEST_FAULT=stage)


def label_of(p):
    """the label a path under ROOT/releases belongs to (releases/<label>/CURRENT or releases/<label>/<v>/<file>)"""
    parts = os.path.normpath(str(p)).split(os.sep)
    if "releases" in parts:
        i = len(parts) - 1 - parts[::-1].index("releases")
        if i + 1 < len(parts):
            return parts[i + 1]
    return None


def inject(gate, modes, argv):
    """One gate run, the module loaded unchanged, with injected faults. MODES is a comma-separated list; a mode may end
    with @<label> to act on that label only. A post-write mode is armed when the gate reaches its "pointer" stage while
    replacing that label's CURRENT (the stage hook runs right before os.replace):
      post-write-current-io       reading CURRENT fails (PermissionError)
      post-write-version-io       reading r4_pairs.csv of that label fails
      post-write-version-corrupt  reading r4_pairs.csv returns its bytes plus one extra line (the file is intact)
      staging-move-io             moving a staging entry into ROOT/.failed raises PermissionError (always armed)
      diag-write-io               creating a folder under ROOT/diagnostics raises PermissionError (always armed)
    Nothing on disk is changed by the injection itself."""
    spec = importlib.util.spec_from_file_location("gate_under_test", gate)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    wanted = []
    for x in modes.split(","):
        name, _, lb = x.partition("@")
        wanted.append((name, lb or None))
    armed = set()  # labels whose CURRENT reached the pointer stage
    replacing = [None]
    orig_fault, orig_read, orig_set = m.fault, m.read_bytes, m.set_current
    orig_rename, orig_mkdir = os.rename, os.mkdir

    def set_current(ld, label, *a, **kw):
        replacing[0] = label
        try:
            return orig_set(ld, label, *a, **kw)
        finally:
            replacing[0] = None

    def fault(stage):
        if stage == "pointer" and replacing[0] is not None:
            armed.add(replacing[0])
        orig_fault(stage)

    def hit(name, lb):
        return any(n == name and lb_ok in armed and (w is None or w == lb_ok)
                   for n, w in wanted for lb_ok in ([lb] if lb else []))

    def read_bytes(p):
        nm = os.path.basename(str(p))
        lb = label_of(p)
        if nm == "CURRENT" and hit("post-write-current-io", lb):
            raise PermissionError(f"test-injected read failure: {nm}")
        if nm == "r4_pairs.csv" and ".staging" not in str(p):
            if hit("post-write-version-io", lb):
                raise PermissionError(f"test-injected read failure: {nm}")
            if hit("post-write-version-corrupt", lb):
                return orig_read(p) + b"injected,extra,row\n"
        return orig_read(p)

    def rename(src, dst, *a, **kw):
        if any(n == "staging-move-io" for n, _ in wanted) and os.sep + ".staging" + os.sep in os.path.normpath(str(src)) \
                and os.sep + ".failed" + os.sep in os.path.normpath(str(dst)):
            raise PermissionError("test-injected failure: staging cannot be moved to .failed")
        return orig_rename(src, dst, *a, **kw)

    def mkdir(p, *a, **kw):
        if any(n == "diag-write-io" for n, _ in wanted) and os.sep + "diagnostics" + os.sep in os.path.normpath(str(p)):
            raise PermissionError("test-injected failure: a folder under diagnostics cannot be created")
        return orig_mkdir(p, *a, **kw)

    m.fault = fault
    m.read_bytes = read_bytes
    m.set_current = set_current
    os.rename = rename
    os.mkdir = mkdir
    sys.argv = [gate] + list(argv)
    return m.main()


def is_dir_link(p):
    try:
        if os.path.islink(p):
            return True
        if hasattr(os.path, "isjunction") and os.path.isjunction(p):
            return True
        st = os.lstat(p)
        return bool(getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
    except OSError:
        return False


def snapshot(root):
    """every path under ROOT except the root lock files (root management, UD07-04): kind, SHA-256 (files), size, mode
    bits and file id. Links are recorded with their target and never followed. A file that cannot be read is recorded
    as UNREADABLE; a folder that cannot be listed as UNLISTABLE."""
    out = {}

    def walk(d, rel):
        try:
            names = sorted(os.listdir(d))
        except OSError as x:
            out[rel or "."] = {"kind": "dir", "listing": f"UNLISTABLE({type(x).__name__})"}
            return
        for n in names:
            p = os.path.join(d, n)
            r = (rel + "/" + n) if rel else n
            if not rel and n in LOCK_FILES:
                continue
            try:
                st = os.lstat(p)
            except OSError as x:
                out[r] = {"kind": f"io:{type(x).__name__}"}
                continue
            meta = {"mode": oct(stat.S_IMODE(st.st_mode)), "ino": st.st_ino}
            if is_dir_link(p):
                try:
                    tgt = os.readlink(p)
                except OSError:
                    tgt = "?"
                out[r] = dict(meta, kind="link", target=tgt)
            elif stat.S_ISDIR(st.st_mode):
                out[r] = dict(meta, kind="dir")
                walk(p, r)
            elif stat.S_ISREG(st.st_mode):
                try:
                    with open(p, "rb") as f:
                        import hashlib
                        h = hashlib.sha256(f.read()).hexdigest()
                except OSError as x:
                    h = f"UNREADABLE({type(x).__name__})"
                out[r] = dict(meta, kind="file", sha256=h, size=st.st_size)
            else:
                out[r] = dict(meta, kind="other")
    if os.path.isdir(root):
        walk(root, "")
    return out


def delta(before, after):
    return sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))


def in_scope(changed, allowed):
    return all(any(fnmatch.fnmatchcase(p, pat) for pat in allowed) for p in changed)


def rec_outcome(out):
    m = re.search(r"RECOVER OUTCOME: ([A-Z_]+); exit (\d+)", out)
    return m.group(1) if m else None


def bres(out):
    lines = [x for x in out.splitlines() if x.startswith("BUILD RESULT ")]
    if len(lines) != 1:
        return {"count": len(lines)}
    s = lines[0]
    m = re.match(r"BUILD RESULT (\S+): ([A-Z_]+(?: \(stage [AB]\))?); exit (\d+); (.*)$", s)
    if not m:
        return {"count": 1, "line": s[:300], "outcome": None, "exit": None}
    fc = re.search(r"final CURRENT check (APPROVED [0-9a-f]{16}|NOT_APPROVED|NOT_CHECKED|NO_CURRENT|UNKNOWN)", s)
    cur = ("CHANGED" if "current CHANGED" in s else "UNCHANGED" if ("current UNCHANGED" in s or "not touched" in s)
           else "UNKNOWN" if "current UNKNOWN" in s else "?")
    return {"count": 1, "line": s[:900], "outcome": m.group(2), "exit": int(m.group(3)), "current": cur,
            "final": fc.group(1) if fc else None, "reverify": all(w in s for w in REVERIFY_WORDS)}


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "inject":
        return inject(sys.argv[2], sys.argv[3], sys.argv[4:])
    sys.path.insert(0, HERE)
    import gate_testlib as T  # noqa: E402
    ap = argparse.ArgumentParser()
    ap.add_argument("--pkg", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", default="SO,RS,BD,SM,ST,CA,UJ")
    a = ap.parse_args()
    only = set(a.only.split(","))
    W = os.path.abspath(a.work)
    if os.path.exists(W):
        shutil.rmtree(W)
    E = T.Env(a.pkg, W)
    os.makedirs(os.path.join(a.out, "tests"), exist_ok=True)
    os.makedirs(os.path.join(a.out, "logs"), exist_ok=True)
    spec_g = importlib.util.spec_from_file_location("gate_in_process", E.gate)
    G = importlib.util.module_from_spec(spec_g)
    spec_g.loader.exec_module(G)
    A = E.version
    is_root = os.name != "nt" and os.geteuid() == 0
    rows, cases = [], []
    log = [f"platform {sys.platform} python {sys.version.split()[0]} gate {G.GATE_VERSION} package version {A} "
           f"euid {os.geteuid() if hasattr(os, 'geteuid') else '-'}"]

    def rec(meta, observed, state_ok, report_ok=True, scope_ok=True, status=None, exit_code="", outcome=""):
        st = status or ("PASS" if state_ok and report_ok and scope_ok else "FAIL")
        row = dict(meta)
        row.update({"exit": exit_code, "outcome": outcome or "",
                    "state_ok": state_ok if status is None else "", "report_ok": report_ok if status is None else "",
                    "scope_ok": scope_ok if status is None else "",
                    "observed": json.dumps(observed, sort_keys=True, ensure_ascii=False, default=str), "result": st})
        rows.append(row)
        log.append(f"  {st} {meta['id']} {meta['title']}")
        print(f"{st} {meta['id']} {meta['title']}", flush=True)

    def case(meta, fn):
        try:
            fn(meta)
        except Exception as x:  # noqa: BLE001 - recorded as ERROR, never as PASS
            rec(meta, {"error": repr(x), "tb": traceback.format_exc()[-1500:]}, False, status="ERROR")

    def M(rid, group, fix, finding, approval, title, pre, induced, expected, allowed, kind="NEW"):
        return {"id": rid, "kind": kind, "group": group, "fix": fix, "finding": finding, "approval": approval,
                "title": title, "pre_state": pre, "induced": induced, "expected": expected,
                "allowed_change": "; ".join(allowed) if allowed else "nothing under ROOT", "_allowed": allowed}

    # ------------------------------------------------------------------ helpers
    def lab(r, label=LABEL):
        return os.path.join(r, "releases", label)

    def wfile(p, data=b"x"):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)

    def damage_ptr(r, label=LABEL, data=b"invalid"):
        wfile(os.path.join(lab(r, label), "CURRENT"), data)

    def run(args, env=None, tag="", mode=None):
        e = dict(E.env)
        e.update(env or {})
        t0 = time.monotonic()
        head = [sys.executable, "-I", THIS, "inject", E.gate, mode] if mode else [sys.executable, "-I", E.gate]
        p = subprocess.run(head + [str(x) for x in args], capture_output=True, env=e, timeout=600)
        raw = p.stdout + p.stderr
        try:
            out = raw.decode("utf-8")
        except UnicodeDecodeError:
            out = raw.decode(locale.getpreferredencoding(False), errors="replace")
        E.trace.append({"tag": tag, "inject": mode, "fault": (env or {}).get("D_GATE_TEST_FAULT"),
                        "argv": [str(x) for x in args], "exit": p.returncode,
                        "seconds": round(time.monotonic() - t0, 3), "output": out[-6000:]})
        return p.returncode, out

    def build(r, label=LABEL, policy=None, inputs=None, env=None, mode=None):
        args = ["build", "--policy", E.policy if policy is None else policy, "--inputs", inputs or E.inputs, "--compiler",
                E.compiler, "--baselines", E.baselines, "--root", r, "--label", label]
        return run(args, env=env, tag=f"build {label}", mode=mode)

    def verify(r, policy="default", label=LABEL):
        args = ["verify", "--root", r, "--label", label]
        if policy is not None:
            args += ["--policy", E.policy if policy == "default" else policy]
        return run(args, tag="verify")

    def recover(r, policy="default", env=None, mode=None):
        args = ["recover", "--root", r] + (["--policy", E.policy if policy == "default" else policy] if policy is not None else [])
        return run(args, env=env, tag="recover", mode=mode)

    @contextlib.contextmanager
    def unreadable(p):
        if os.name == "nt":
            import msvcrt
            fh = open(p, "r+b")
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            try:
                yield "byte-range lock held by the test process (Windows)"
            finally:
                os.lseek(fh.fileno(), 0, os.SEEK_SET)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                fh.close()
        elif is_root:
            yield None
        else:
            mode = stat.S_IMODE(os.stat(p).st_mode)
            os.chmod(p, 0)
            try:
                yield "chmod 000"
            finally:
                os.chmod(p, mode)

    @contextlib.contextmanager
    def posix_mode(p, mode):
        """POSIX only, non-root: the folder p gets `mode` for the duration (restored afterwards)."""
        old = stat.S_IMODE(os.stat(p).st_mode)
        os.chmod(p, mode)
        try:
            yield
        finally:
            os.chmod(p, old)

    def staging(r, label, run_id="fixture", data=b"fixture staging"):
        p = os.path.join(r, ".staging", f"{label}.{run_id}")
        wfile(os.path.join(p, "data"), data)
        return p

    def temp_file(r, label=LABEL):
        p = os.path.join(lab(r, label), "CURRENT.tmp.fixture")
        wfile(p, b"left by a previous run")
        return p

    def layout(r):
        for d in ("releases", ".staging", ".failed", ".quarantine"):
            os.makedirs(os.path.join(r, d), exist_ok=True)

    def croot(rid):
        """a copy of the packaged release with the root management folders already present (recover creates them
        when missing; that is root management, not release state, and would hide the change a case looks for)"""
        r = E.copy_root(rid)
        layout(r)
        return r

    def diag(r, label, kind, rid=""):
        """ROOT/diagnostics/<label> of the given kind. Returns (made, outside folder or None, reason)."""
        d = os.path.join(r, "diagnostics", label)
        if kind == "no-folder":
            return True, None, ""
        os.makedirs(os.path.dirname(d), exist_ok=True)
        if kind == "missing":
            return True, None, ""
        if kind == "dir":
            os.makedirs(d)
            wfile(os.path.join(d, "old_run", "errors.log"), b"an earlier rejection report")
            return True, None, ""
        if kind == "file":
            wfile(d, b"a regular file where the label diagnostics folder is expected")
            return True, None, ""
        out = E.new_dir((rid or "x") + "_outside")
        wfile(os.path.join(out, "keep.txt"), b"outside content")
        if kind == "junction":
            if os.name != "nt":
                return False, None, "junctions are a Windows feature"
            try:
                import _winapi
                _winapi.CreateJunction(out, d)
            except (OSError, AttributeError) as x:
                return False, None, f"junction not created ({type(x).__name__})"
            return True, out, ""
        if kind == "symlink":
            try:
                os.symlink(out, d, target_is_directory=True)
            except (OSError, NotImplementedError) as x:
                return False, None, f"directory symlink not permitted for this user ({type(x).__name__})"
            return True, out, ""
        raise ValueError(kind)

    def failed_entries(r):
        return T.entries(os.path.join(r, ".failed"))

    def three_label_policy():
        d = os.path.join(W, "cfg3L")
        pp = os.path.join(d, "policy_three_labels.json")
        if os.path.isfile(pp):
            return pp
        os.makedirs(d, exist_ok=True)
        pol = T.jload(E.policy)
        base = pol["release_allowlist"][LABEL]
        for lb in (SECOND, THIRD):
            pol["release_allowlist"][lb] = copy.deepcopy(base)
            pol["release_allowlist"][lb]["approved_outputs"] = T.derived_label_binding(E.pkg, base, lb)
        T.jdump(pp, pol)
        return pp

    tmpl = {}

    def multi_root(rid, labels=(LABEL, SECOND, THIRD)):
        """a root with real releases of the three labels (built once under the three-label test policy, then copied);
        labels not asked for are removed from the copy."""
        pol3 = three_label_policy()
        if "3L" not in tmpl:
            t = os.path.join(E.new_dir("_template3L"), "root")
            for lb in (LABEL, SECOND, THIRD):
                c, o = build(t, label=lb, policy=pol3)
                if c != 0:
                    raise RuntimeError(f"template build of {lb} failed: " + o[-800:])
            tmpl["3L"] = t
            tmpl["3L_versions"] = {lb: T.current(t, lb) for lb in (LABEL, SECOND, THIRD)}
        r = os.path.join(E.new_dir(rid), "root")
        shutil.copytree(tmpl["3L"], r)
        for lb in (LABEL, SECOND, THIRD):
            if lb not in labels:
                shutil.rmtree(lab(r, lb))
        for x in LOCK_FILES:
            if os.path.exists(os.path.join(r, x)):
                os.remove(os.path.join(r, x))
        return r, pol3

    def check(meta, r, before, c, o, want_exit, state_extra=True, report=True, observed=None, outcome=None):
        after = snapshot(r)
        ch = delta(before, after)
        scope = in_scope(ch, meta["_allowed"])
        obs = {"exit": c, "changed": ch, "lines": [x for x in o.splitlines()
                                                  if x.startswith(("RECOVER", "GATE", "BUILD RESULT"))][:40]}
        obs.update(observed or {})
        cases.append({"id": meta["id"], "before": before, "after": after, "output": o[-8000:]})
        st_ok = c == want_exit and bool(state_extra)
        rec(meta, obs, st_ok, bool(report), scope, exit_code=c, outcome=outcome if outcome is not None else
            (rec_outcome(o) or bres(o).get("outcome") or ""))

    def stopped_line(o, label):
        return f"RECOVER STOPPED {label}:" in o and "measured: nothing changed for this label" in o

    # ================================================================== SO  FIX09-01 (D08-A01, UD07-05)
    if "SO" in only:
        log.append("SO FIX09-01 staging-only labels: the label path rule before any change")

        def so_case(rid, title, kind, expect_stop, n_staging=1, release_folder=False, label=LABEL, policy="default",
                    approval="UD07-05", extra_ref=""):
            allowed = [] if expect_stop else [f".staging/{label}.*", f".failed/{label}.*"]
            pre = (f"{'releases/<label> with a valid CURRENT' if release_folder else 'no ROOT/releases/<label>'}; "
                   f"{n_staging} dead staging entr{'y' if n_staging == 1 else 'ies'} of {label}; ROOT/diagnostics/<label> "
                   f"{kind}")
            meta = M(rid, "SO", "FIX09-01", "D08-A01" + extra_ref, approval, title, pre, "recover --policy",
                     ("recover 7; RECOVER STOPPED; every staging entry kept; nothing under ROOT changes" if expect_stop
                      else "recover 0; each staging entry moved to .failed/<entry>.abandoned with FAILED.txt; reported"),
                     allowed)

            def fn(meta):
                r = croot(rid) if release_folder else os.path.join(E.new_dir(rid), "root")
                layout(r)
                stg = [staging(r, label, f"run{i}") for i in range(n_staging)]
                made, out, why = diag(r, label, kind, rid)
                if not made:
                    rec(meta, {"reason": why}, False, status="NOT_RUN")
                    return
                before, ob = snapshot(r), (T.tree(out) if out else None)
                c, o = recover(r, policy=policy)
                oa = T.tree(out) if out else None
                if expect_stop:
                    st = all(os.path.isdir(s) for s in stg) and ob == oa
                    rep = stopped_line(o, label) and "L-LABEL" in o and "RECOVER CHANGES: none" in o
                    check(meta, r, before, c, o, 7, st, rep, {"outside_unchanged": ob == oa,
                                                             "staging_kept": [os.path.isdir(s) for s in stg]})
                else:
                    fe = failed_entries(r)
                    st = (not any(os.path.exists(s) for s in stg) and all(
                        os.path.isfile(os.path.join(r, ".failed", os.path.basename(s) + ".abandoned", "FAILED.txt"))
                        for s in stg))
                    rep = (any(x.startswith(f"RECOVER CHANGES {label}:") and "staging removed" in x for x in o.splitlines())
                           and "RECOVER STOPPED" not in o)
                    check(meta, r, before, c, o, 0, st, rep, {"failed": fe})
            case(meta, fn)

        so_case("SO-01", "staging-only label, ROOT/diagnostics/<label> a normal folder (control)", "dir", False)
        so_case("SO-02", "staging-only label, ROOT/diagnostics/<label> a regular file (AUDIT-08 EDGE8-stage-invalid)",
                "file", True)
        so_case("SO-03", "staging-only label, ROOT/diagnostics/<label> a directory symlink", "symlink", True)
        so_case("SO-04", "staging-only label, ROOT/diagnostics/<label> a junction", "junction", True)
        so_case("SO-05a", "staging-only label, no ROOT/diagnostics folder at all", "no-folder", False)
        so_case("SO-05b", "staging-only label, ROOT/diagnostics exists but <label> is missing", "missing", False)
        so_case("SO-06", "staging-only label with three staging entries, ROOT/diagnostics/<label> a regular file",
                "file", True, n_staging=3)
        so_case("SO-09a", "pair with SO-02: releases/<label> exists (valid CURRENT), diagnostics/<label> a regular file",
                "file", True, release_folder=True, extra_ref=" (pair)")
        so_case("SO-09b", "pair with SO-01: releases/<label> exists (valid CURRENT), diagnostics/<label> a normal folder",
                "dir", False, release_folder=True, extra_ref=" (pair)")
        so_case("SO-08a", "unregistered label (not in the policy allowlist), staging only, path rule passes",
                "missing", False, label="AUDIT-UNLISTED", approval="UD08-02")
        so_case("SO-08b", "unregistered label, staging only, ROOT/diagnostics/<label> a regular file",
                "file", True, label="AUDIT-UNLISTED", approval="UD07-05 / UD08-02")
        so_case("SO-08d", "staging-only label, recover without --policy, ROOT/diagnostics/<label> a regular file",
                "file", True, policy=None)

        def so07(meta, stop_label):
            r, pol3 = multi_root(meta["id"], labels=(LABEL,))
            damage_ptr(r, LABEL)
            t1, s1 = temp_file(r, LABEL), staging(r, LABEL)
            s2 = [staging(r, stop_label, f"run{i}") for i in range(2)]
            diag(r, stop_label, "file")
            before = snapshot(r)
            c, o = recover(r, policy=pol3)
            st = (T.current(r) == tmpl["3L_versions"][LABEL] and not os.path.exists(t1) and not os.path.exists(s1)
                  and all(os.path.isdir(s) for s in s2))
            rep = (stopped_line(o, stop_label) and any(x.startswith(f"RECOVER CHANGES {LABEL}: current CHANGED")
                                                       for x in o.splitlines())
                   and f"CURRENT changed and confirmed for ['{LABEL}']" in o)
            check(meta, r, before, c, o, 7, st, rep, {"stopped_staging_kept": [os.path.isdir(s) for s in s2]})
        healthy_allowed = [f"releases/{LABEL}", f"releases/{LABEL}/CURRENT", f"releases/{LABEL}/CURRENT.tmp.fixture",
                           f".staging/{LABEL}.*", f".failed/{LABEL}.*"]
        for rid, stop_label, ttl in (("SO-07", SECOND, "stopped staging-only label + healthy label whose CURRENT is restored"),
                                     ("SO-13a", "A-STOP", "label order: the stopped staging-only label sorts first"),
                                     ("SO-13b", "Z-STOP", "label order: the stopped staging-only label sorts last")):
            case(M(rid, "SO", "FIX09-01", "D08-A01", "UD07-05", ttl,
                   f"{LABEL}: CURRENT damaged, temp file, staging; {stop_label}: no releases folder, two staging entries, "
                   f"diagnostics/<label> a regular file", "recover --policy (three-label test policy)",
                   f"recover 7; {LABEL} restored and confirmed, its temp removed and staging moved; {stop_label} stopped "
                   f"with both staging entries kept", healthy_allowed),
                 lambda meta, s=stop_label: so07(meta, s))

        def so08c(meta):
            r = os.path.join(E.new_dir(meta["id"]), "root")
            layout(r)
            s_bad = staging(r, LABEL)
            s_un = staging(r, "AUDIT-UNLISTED")
            diag(r, LABEL, "file")
            before = snapshot(r)
            c, o = recover(r)
            st = os.path.isdir(s_bad) and not os.path.exists(s_un)
            rep = stopped_line(o, LABEL) and "RECOVER STOPPED AUDIT-UNLISTED" not in o
            check(meta, r, before, c, o, 7, st, rep)
        case(M("SO-08c", "SO", "FIX09-01", "D08-A01", "UD07-05 / UD08-02",
               "registered label with a path error and an unregistered label, both staging only, in one root",
               f"{LABEL}: staging, diagnostics/<label> a regular file; AUDIT-UNLISTED: staging, path rule passes",
               "recover --policy", "recover 7; the registered label with the path error stopped (staging kept); the "
               "unregistered label's dead staging moved (UD08-02 limited cleaning)",
               [".staging/AUDIT-UNLISTED.*", ".failed/AUDIT-UNLISTED.*"]), so08c)

        def so10(meta):
            if os.name == "nt":
                rec(meta, {"reason": "POSIX mode bits of a folder; no equivalent here without ACLs"}, False, status="NOT_RUN")
                return
            r = os.path.join(E.new_dir(meta["id"]), "root")
            layout(r)
            s = staging(r, LABEL)
            diag(r, LABEL, "dir")
            before = snapshot(r)
            with posix_mode(os.path.join(r, "diagnostics"), 0o000):
                c, o = recover(r)
            if is_root:
                rec(meta, {"exit": c, "reason": "running as root: mode 000 does not stop lstat"}, False, status="LIMITED",
                    exit_code=c)
                return
            check(meta, r, before, c, o, 7, os.path.isdir(s), stopped_line(o, LABEL) and "not examinable" in o)
        case(M("SO-10", "SO", "FIX09-01", "D08-A01", "UD07-05", "staging-only label, ROOT/diagnostics/<label> cannot be "
               "examined (ROOT/diagnostics mode 000, POSIX non-root)", "no releases/<label>; staging; diagnostics/<label> "
               "a folder whose parent cannot be searched", "recover --policy", "recover 7; the label is stopped (a path "
               "that cannot be examined breaks the rule); staging kept", []), so10)

        def so11(meta):
            if os.name == "nt":
                rec(meta, {"reason": "POSIX mode bits of a folder; no equivalent here without ACLs"}, False, status="NOT_RUN")
                return
            r = os.path.join(E.new_dir(meta["id"]), "root")
            layout(r)
            s = staging(r, LABEL)
            diag(r, LABEL, "dir")
            dd = os.path.join(r, "diagnostics", LABEL)
            # DPLUS-09 final-run fix (measurement only; expectation and allowed scope unchanged): the first final run
            # took `before` inside the mode-000 window and `after` (in check) after the mode was restored, so the
            # test's own chmod showed up as a change of diagnostics/<label>. `before` is now taken before the mode
            # change, like SO-10; the change inside the window is measured separately and must be in scope too.
            before = snapshot(r)
            with posix_mode(dd, 0o000):
                inner_before = snapshot(r)
                c, o = recover(r)
                after_ok = not os.path.exists(s)
                inner = delta(inner_before, snapshot(r))
            inner_ok = in_scope(inner, meta["_allowed"])
            check(meta, r, before, c, o, 0, after_ok and inner_ok, "RECOVER STOPPED" not in o,
                  {"note": "root runs the same; mode 000 has no effect for root" if is_root else "",
                   "changed_while_mode_000": inner, "changed_while_mode_000_in_scope": inner_ok})
        case(M("SO-11", "SO", "FIX09-01", "D08-A01 (boundary)", "UD07-05", "staging-only label, ROOT/diagnostics/<label> "
               "a plain folder that cannot be read or written (mode 000, POSIX)", "no releases/<label>; staging; "
               "diagnostics/<label> a plain folder, mode 000", "recover --policy", "recover 0; the path rule is about the "
               "kind of path, and recover never reads or writes diagnostics: the dead staging is moved",
               [f".staging/{LABEL}.*", f".failed/{LABEL}.*"]), so11)

        def so12(meta):
            r = os.path.join(E.new_dir(meta["id"]), "root")
            layout(r)
            s = staging(r, LABEL)
            diag(r, LABEL, "file")
            before = snapshot(r)
            c1, o1 = recover(r)
            mid = snapshot(r)
            c2, o2 = recover(r)
            st = c1 == 7 and os.path.isdir(s) and mid == before
            check(meta, r, before, c2, o1 + o2, 7, st, stopped_line(o2, LABEL), {"exits": [c1, c2]},
                  outcome=f"{rec_outcome(o1)} (exit {c1}) -> {rec_outcome(o2)} (exit {c2})")
        case(M("SO-12", "SO", "FIX09-01", "D08-A01", "UD07-05", "the same stopped state recovered twice",
               "no releases/<label>; staging; diagnostics/<label> a regular file", "recover --policy, twice",
               "7 both times; nothing changes either time", []), so12)

    # ================================================================== RS  FIX09-02 recover (D08-A02, UD08-01)
    if "RS" in only:
        log.append("RS FIX09-02 recover exit code and outcome on every return path")
        one = [f"releases/{LABEL}", f"releases/{LABEL}/CURRENT", f"releases/{LABEL}/CURRENT.tmp.*"]

        def rs_single(meta, mode=None, env=None, want=10, want_outcome="STATE_NOT_CONFIRMED", words=(), prep=None,
                      want_cur=A, reverify=True):
            r = croot(meta["id"])
            damage_ptr(r)
            if prep:
                prep(r)
            before = snapshot(r)
            c, o = recover(r, mode=mode, env=env)
            out_word = rec_outcome(o)
            rep = (out_word == want_outcome and all(w in o for w in words)
                   and (all(w in o for w in REVERIFY_WORDS) if reverify else "re-verification required" not in o))
            check(meta, r, before, c, o, want, T.current(r) == want_cur, rep,
                  {"current_on_disk": T.current(r), "outcome": out_word})

        case(M("RS-01", "RS", "FIX09-02", "D08-A02", "UD08-01", "recover rewrites a damaged CURRENT, then reading "
               "CURRENT back fails (AUDIT-08 EDGE8-recover-unknown)", "CURRENT readable but invalid; journal target A "
               "approved", "post-write-current-io (read of CURRENT fails after the pointer stage)",
               "recover 10; STATE_NOT_CONFIRMED; RECOVER CHANGES says current UNKNOWN; RECOVER NOT CONFIRMED; summary "
               "CURRENT UNKNOWN; re-verification text; CURRENT on disk A (nothing rolled back)", one),
             lambda m: rs_single(m, mode="post-write-current-io",
                                 words=(f"RECOVER CHANGES {LABEL}: current UNKNOWN", f"RECOVER NOT CONFIRMED {LABEL}",
                                        f"RECOVER RESULT {LABEL}: CURRENT UNKNOWN")))
        case(M("RS-02", "RS", "FIX09-02", "D08-A02 (verification incomplete)", "UD08-01", "recover rewrites a damaged "
               "CURRENT, then the check of its version cannot be completed", "CURRENT readable but invalid",
               "post-write-version-io (read of r4_pairs.csv fails after the pointer stage)",
               "recover 10; STATE_NOT_CONFIRMED; the CURRENT change is measured but NOT CONFIRMED; re-verification", one),
             lambda m: rs_single(m, mode="post-write-version-io",
                                 words=("CURRENT change NOT CONFIRMED", f"RECOVER NOT CONFIRMED {LABEL}")))
        case(M("RS-03", "RS", "FIX09-02", "D08-A02 (verification failed)", "UD08-01", "recover rewrites a damaged "
               "CURRENT, then the check of its version fails", "CURRENT readable but invalid",
               "post-write-version-corrupt (r4_pairs.csv read returns altered bytes after the pointer stage)",
               "recover 10; STATE_NOT_CONFIRMED; NOT CONFIRMED (failed its check); re-verification", one),
             lambda m: rs_single(m, mode="post-write-version-corrupt",
                                 words=("failed its check", f"RECOVER NOT CONFIRMED {LABEL}")))
        case(M("RS-04", "RS", "FIX09-02", "control", "UD08-01", "recover rewrites a damaged CURRENT and confirms it",
               "CURRENT readable but invalid", "none", "recover 0; OK; CURRENT changed and confirmed", one),
             lambda m: rs_single(m, want=0, want_outcome="OK", reverify=False,
                                 words=(f"CURRENT changed and confirmed for ['{LABEL}']",)))

        def rs05(meta):
            r = croot(meta["id"])
            p = os.path.join(lab(r), "CURRENT")
            before = snapshot(r)
            with unreadable(p) as how:
                if how is None:
                    rec(meta, {"reason": "running as root: chmod 000 does not deny reads"}, False, status="LIMITED")
                    return
                c, o = recover(r)
            check(meta, r, before, c, o, 7, True, rec_outcome(o) == "PROBLEMS_LEFT" and stopped_line(o, LABEL)
                  and "re-verification required" not in o, {"how": how})
        case(M("RS-05", "RS", "FIX09-02", "D08-A02 (boundary)", "UD08-01 / UD07-03", "a read failure that was there "
               "before and is left as it was", "CURRENT cannot be read before the run", "none",
               "recover 7 (not 10); PROBLEMS_LEFT; RECOVER STOPPED; nothing changes", []), rs05)

        def rs_unlock(meta, damage, mode, want, outcome):
            r = croot(meta["id"])
            if damage:
                damage_ptr(r)
            before = snapshot(r)
            c, o = recover(r, env=fault_env("unlock"), mode=mode)
            check(meta, r, before, c, o, want, True, rec_outcome(o) == outcome and "lock" in o.lower())
        case(M("RS-06", "RS", "FIX09-02", "AUDIT-08 EXIT8-recover-6", "UD08-01", "nothing to do, then the lock release "
               "fails", "valid CURRENT", "fault at unlock", "recover 6; FAILED_CURRENT_UNCHANGED", []),
             lambda m: rs_unlock(m, False, None, 6, "FAILED_CURRENT_UNCHANGED"))
        case(M("RS-07", "RS", "FIX09-02", "AUDIT-08 EXIT8-recover-9", "UD08-01 / UD07-01", "a confirmed restore, then the "
               "lock release fails", "CURRENT readable but invalid", "fault at unlock",
               "recover 9; FAILED_AFTER_CONFIRMED_CHANGE", one),
             lambda m: rs_unlock(m, True, None, 9, "FAILED_AFTER_CONFIRMED_CHANGE"))
        case(M("RS-08", "RS", "FIX09-02", "AUDIT-08 EXIT8-recover-10 / compound 4", "UD08-01", "UNKNOWN after the "
               "rewrite, then the lock release fails", "CURRENT readable but invalid",
               "post-write-current-io + fault at unlock", "recover 10; STATE_NOT_CONFIRMED", one),
             lambda m: rs_unlock(m, True, "post-write-current-io", 10, "STATE_NOT_CONFIRMED"))

        def rs09(meta):
            r, pol3 = multi_root(meta["id"], labels=(LABEL, SECOND))
            damage_ptr(r, LABEL)
            damage_ptr(r, SECOND)
            sv = T.versions(r, SECOND)[0]
            wfile(os.path.join(lab(r, SECOND), sv, "EXTRA.txt"), b"makes the journal target fail L1")
            before = snapshot(r)
            c, o = recover(r, policy=pol3, mode=f"post-write-current-io@{LABEL}")
            rep = (rec_outcome(o) == "STATE_NOT_CONFIRMED" and f"RECOVER NOT CONFIRMED {LABEL}" in o
                   and f"RECOVER NOT CONFIRMED {SECOND}" not in o and "fails the contract" in o)
            check(meta, r, before, c, o, 10, True, rep)
        case(M("RS-09", "RS", "FIX09-02", "compound 3", "UD08-01", "a general failure (a label that cannot be repaired) "
               "and an UNKNOWN label in one run", f"{SECOND}: CURRENT invalid and its journal target damaged; {LABEL}: "
               "CURRENT invalid", f"post-write-current-io@{LABEL}", f"recover 10; {LABEL} not confirmed; {SECOND} "
               "reported as not repaired (unchanged)", one), rs09)

        def rs_multi(meta, unknown_label):
            r, pol3 = multi_root(meta["id"], labels=(LABEL, SECOND))
            damage_ptr(r, LABEL)
            damage_ptr(r, SECOND)
            other = SECOND if unknown_label == LABEL else LABEL
            before = snapshot(r)
            c, o = recover(r, policy=pol3, mode=f"post-write-current-io@{unknown_label}")
            rep = (rec_outcome(o) == "STATE_NOT_CONFIRMED" and f"RECOVER NOT CONFIRMED {unknown_label}" in o
                   and f"CURRENT changed and confirmed for ['{other}']" in o
                   and f"state not confirmed for ['{unknown_label}']" in o and all(w in o for w in REVERIFY_WORDS))
            check(meta, r, before, c, o, 10, T.current(r, other) is not None, rep)
        both = one + [f"releases/{SECOND}", f"releases/{SECOND}/CURRENT", f"releases/{SECOND}/CURRENT.tmp.*"]
        case(M("RS-10", "RS", "FIX09-02", "compound 2", "UD08-01 (UD09-01 option A)", "one label restored and "
               "confirmed, another UNKNOWN after its rewrite", "both CURRENT readable but invalid",
               f"post-write-current-io@{SECOND}", f"recover 10 (UNKNOWN first, UD09-01 A); {LABEL} confirmed; {SECOND} "
               "not confirmed; both named in RECOVER OUTCOME", both), lambda m: rs_multi(m, SECOND))
        case(M("RS-13", "RS", "FIX09-02", "compound 7 (label order)", "UD08-01 (UD09-01 option A)", "RS-10 with the "
               "labels' roles swapped (the UNKNOWN label sorts last)", "both CURRENT readable but invalid",
               f"post-write-current-io@{LABEL}", "the same result as RS-10 with the roles swapped", both),
             lambda m: rs_multi(m, LABEL))

        def rs11(meta):
            r, pol3 = multi_root(meta["id"], labels=(LABEL, SECOND))
            damage_ptr(r, LABEL)
            damage_ptr(r, SECOND)
            s2 = staging(r, SECOND)
            diag(r, SECOND, "file")
            before = snapshot(r)
            c, o = recover(r, policy=pol3)
            rep = (rec_outcome(o) == "PROBLEMS_LEFT" and stopped_line(o, SECOND)
                   and f"CURRENT changed and confirmed for ['{LABEL}']" in o)
            check(meta, r, before, c, o, 7, T.current(r) == tmpl["3L_versions"][LABEL] and os.path.isdir(s2), rep)
        case(M("RS-11", "RS", "FIX09-02", "compound 1", "UD07-05 / UD08-01", "a label restored and confirmed and a "
               "stopped label in one run", f"{LABEL}: CURRENT invalid; {SECOND}: CURRENT invalid, staging, "
               "diagnostics/<label> a regular file", "none", f"recover 7; {LABEL} confirmed; {SECOND} stopped and "
               "unchanged", one), rs11)

        def rs12(meta):
            r, pol3 = multi_root(meta["id"])
            for lb in (LABEL, SECOND, THIRD):
                damage_ptr(r, lb)
            sv = T.versions(r, SECOND)[0]
            wfile(os.path.join(lab(r, SECOND), sv, "EXTRA.txt"), b"makes the journal target fail L1")
            before = snapshot(r)
            c, o = recover(r, policy=pol3, mode=f"post-write-current-io@{THIRD}")
            rep = (rec_outcome(o) == "STATE_NOT_CONFIRMED" and f"CURRENT changed and confirmed for ['{LABEL}']" in o
                   and f"state not confirmed for ['{THIRD}']" in o and "fails the contract" in o
                   and f"RECOVER RESULT {SECOND}: CURRENT invalid" in o)
            check(meta, r, before, c, o, 10, T.current(r) == tmpl["3L_versions"][LABEL], rep)
        case(M("RS-12", "RS", "FIX09-02", "compound 6", "UD08-01 (UD09-01 option A)", "success, confirmed damage and "
               "UNKNOWN in one run (three labels)", f"{LABEL}: CURRENT invalid (repairable); {SECOND}: CURRENT invalid "
               f"and journal target damaged; {THIRD}: CURRENT invalid", f"post-write-current-io@{THIRD}",
               f"recover 10; {LABEL} confirmed; {SECOND} damage reported, unchanged; {THIRD} not confirmed",
               one + [f"releases/{THIRD}", f"releases/{THIRD}/CURRENT", f"releases/{THIRD}/CURRENT.tmp.*"]), rs12)

        def rs14(meta):
            r = croot(meta["id"])
            damage_ptr(r)
            before = snapshot(r)
            c1, o1 = recover(r, mode="post-write-current-io")
            c2, o2 = recover(r)
            c3, o3 = verify(r)
            check(meta, r, before, c2, o1 + o2, 0, c1 == 10 and c3 == 0, rec_outcome(o2) == "OK"
                  and "RECOVER CHANGES: none" in o2, {"exits": [c1, c2, c3]},
                  outcome=f"{rec_outcome(o1)} (exit {c1}) -> {rec_outcome(o2)} (exit {c2}) -> verify exit {c3}")
        case(M("RS-14", "RS", "FIX09-02", "compound 8 (rerun)", "UD08-01", "the re-verification the exit 10 asks for: "
               "recover again with normal reads, then verify", "after RS-01 (CURRENT rewritten, not confirmed)",
               "recover without injection, then verify --policy", "10 then 0 (nothing to do) then verify 0", one), rs14)

        def rs15(meta):
            r = croot(meta["id"])
            damage_ptr(r)
            before = snapshot(r)
            c, o = recover(r, env=fault_env("pointer"))
            check(meta, r, before, c, o, 6, T.current(r) is None, rec_outcome(o) == "FAILED_CURRENT_UNCHANGED"
                  and "RECOVER: FAILED" in o)
        case(M("RS-15", "RS", "FIX09-02", "boundary during the change", "UD08-01", "the run stops right before CURRENT "
               "is replaced (temp file written, os.replace not reached)", "CURRENT readable but invalid",
               "fault at pointer", "recover 6; FAILED_CURRENT_UNCHANGED; CURRENT bytes unchanged; the temp file of this "
               "run is reported as a label folder entry", [f"releases/{LABEL}", f"releases/{LABEL}/CURRENT.tmp.*"]), rs15)

        def rs16(meta):
            r = croot(meta["id"])
            damage_ptr(r)
            s = staging(r, LABEL)
            before = snapshot(r)
            c, o = recover(r, mode=f"post-write-current-io@{LABEL},staging-move-io")
            check(meta, r, before, c, o, 10, os.path.isdir(s), rec_outcome(o) == "STATE_NOT_CONFIRMED"
                  and "RECOVER: FAILED" in o)
        case(M("RS-16", "RS", "FIX09-02", "compound 3 (error path)", "UD08-01", "UNKNOWN after the rewrite, then the "
               "staging move fails with an OSError", "CURRENT readable but invalid; staging",
               "post-write-current-io + staging-move-io", "recover 10 (not 6 or 9); the error is reported", one), rs16)

    # ================================================================== BD  FIX09-02 build paths
    if "BD" in only:
        log.append("BD FIX09-02 build paths: own-label recovery then failure, conflict, report write")
        inB, polB = E.second_config()
        rel_any = [f"releases/{LABEL}", f"releases/{LABEL}/*", f".staging/{LABEL}.*", f".failed/{LABEL}.*",
                   ".staging", ".failed", ".quarantine", "releases", f".quarantine/{LABEL}.*", f"diagnostics*"]

        def bd_recovery(meta, mode, want, outcome, final):
            r = croot(meta["id"])
            damage_ptr(r)
            before = snapshot(r)
            c, o = build(r, mode=mode)
            b = bres(o)
            rep = (b.get("outcome") == outcome and b.get("final") == final
                   and (bool(b.get("reverify")) == (want == 10)))
            check(meta, r, before, c, o, want, T.current(r) == A, rep, {"result": b}, outcome=b.get("outcome"))
        case(M("BD-01", "BD", "FIX09-02", "new (DPLUS-09)", "UD08-01", "build: the own-label recovery rewrites CURRENT, "
               "its check cannot be completed, then the existing version folder cannot be read", "CURRENT readable but "
               "invalid; journal target A = the requested version", "post-write-version-io",
               "exit 10; NOT_PUBLISHED_RECOVERY_UNVERIFIED; final CURRENT check NOT_CHECKED; re-verification (3.2: "
               "exit 9 NOT_PUBLISHED_AFTER_RECOVERY without the final check, reported as a version conflict)", rel_any),
             lambda m: bd_recovery(m, "post-write-version-io", 10, "NOT_PUBLISHED_RECOVERY_UNVERIFIED", "NOT_CHECKED"))
        case(M("BD-02", "BD", "FIX09-02", "new (DPLUS-09)", "UD08-01", "build: the own-label recovery rewrites CURRENT "
               "and its check fails, then the existing version folder differs", "as BD-01",
               "post-write-version-corrupt", "exit 10; NOT_PUBLISHED_RECOVERY_VALIDATION_FAILED; final CURRENT check "
               "NOT_APPROVED; re-verification (3.2: exit 9)", rel_any),
             lambda m: bd_recovery(m, "post-write-version-corrupt", 10, "NOT_PUBLISHED_RECOVERY_VALIDATION_FAILED",
                                   "NOT_APPROVED"))

        def bd03b(meta):
            r = croot(meta["id"])
            damage_ptr(r)
            before = snapshot(r)
            c, o = build(r, env=fault_env("pre_promote"))
            b = bres(o)
            check(meta, r, before, c, o, 9, T.current(r) == A, b.get("outcome") == "NOT_PUBLISHED_AFTER_RECOVERY"
                  and b.get("final") == f"APPROVED {A}" and not b.get("reverify"), {"result": b},
                  outcome=b.get("outcome"))
        case(M("BD-03", "BD", "FIX09-02", "control", "UD07-01 / UD08-01", "build under the approved policy: the "
               "own-label recovery restores CURRENT A (confirmed), then the build fails before promotion",
               "CURRENT readable but invalid", "fault at pre_promote", "exit 9; NOT_PUBLISHED_AFTER_RECOVERY; final "
               "CURRENT check APPROVED A; no re-verification text", rel_any), bd03b)

        def bd04(meta):
            r = croot(meta["id"])
            t = os.path.join(E.new_dir(meta["id"] + "_B"), "root")
            c0, o0 = build(t, inputs=inB, policy=polB)
            if c0 != 0:
                raise RuntimeError("template build B failed: " + o0[-600:])
            Bv = T.current(t)
            shutil.copytree(os.path.join(lab(t), Bv), os.path.join(lab(r), Bv))
            p = os.path.join(lab(r), Bv, "r4_pairs.csv")
            before = snapshot(r)
            with unreadable(p) as how:
                if how is None:
                    rec(meta, {"reason": "running as root: chmod 000 does not deny reads"}, False, status="LIMITED")
                    return
                c, o = build(r, inputs=inB, policy=polB)
            b = bres(o)
            st = T.current(r) == A and os.path.isdir(os.path.join(lab(r), Bv))
            rep = (b.get("outcome") == "NOT_PUBLISHED" and "read failure is not damage" in o
                   and "CONFLICT" not in o)
            check(meta, r, before, c, o, 6, st, rep, {"how": how, "result": b}, outcome=b.get("outcome"))
        case(M("BD-04", "BD", "FIX09-02 / FIX09-03", "new (DPLUS-09)", "UD07-03", "build B while a non-current folder "
               "named B already exists and one of its files cannot be read", "CURRENT A valid; releases/<label>/B "
               "present, r4_pairs.csv unreadable", "unreadable file (lock / chmod 000)", "exit 6 NOT_PUBLISHED: a read "
               "failure, not a conflict (3.2: exit 5 'is not this valid build'); CURRENT A and the folder B kept",
               [f".staging/{LABEL}.*", f".failed/{LABEL}.*", f"releases/{LABEL}", ".staging", ".failed", ".quarantine"]),
             bd04)

        def bd05(meta, how):
            r = croot(meta["id"])
            d = os.path.join(r, "diagnostics", "NOT-ALLOWED")
            os.makedirs(d)
            before = snapshot(r)
            if how == "inject":
                c, o = build(r, label="NOT-ALLOWED", mode="diag-write-io")
            else:
                if os.name == "nt":
                    rec(meta, {"reason": "POSIX mode bits of a folder"}, False, status="NOT_RUN")
                    return
                with posix_mode(d, 0o555):
                    c, o = build(r, label="NOT-ALLOWED")
                if is_root:
                    rec(meta, {"exit": c, "reason": "running as root: mode 555 does not refuse new entries"}, False,
                        status="LIMITED", exit_code=c)
                    return
            b = bres(o)
            check(meta, r, before, c, o, 3, "Traceback" not in o, b.get("outcome") == "REJECTED (stage A)"
                  and "report not written" in b.get("line", ""), {"result": b}, outcome=b.get("outcome"))
        for rid, how, ttl in (("BD-05a", "inject", "creating the report folder fails (injected PermissionError)"),
                              ("BD-05b", "chmod", "ROOT/diagnostics/<label> does not accept new entries (mode 555, "
                                                  "POSIX non-root)")):
            case(M(rid, "BD", "FIX09-02", "new (DPLUS-09)", "UD08-03 / DPLUS-08 DIAGNOSTIC_REPORT_CONTRACT",
                   f"rejection at stage A (label not allowed), {ttl}", "CURRENT A valid; diagnostics/NOT-ALLOWED a plain "
                   "folder", how, "exit 3 kept; BUILD RESULT says report not written; no traceback (3.2: traceback, "
                   "exit 1); release state untouched", [".gate.lock*", ".staging", ".failed", ".quarantine",
                                                       "diagnostics/NOT-ALLOWED/*"]),
                 lambda m, h=how: bd05(m, h))

        def bd06(meta):
            r = croot(meta["id"])
            damage_ptr(r)
            before = snapshot(r)
            c, o = build(r, env=fault_env("unlock"), mode="post-write-version-io")
            b = bres(o)
            check(meta, r, before, c, o, 10, T.current(r) == A, b.get("exit") == 10 and "lock release" in o,
                  {"result": b}, outcome=b.get("outcome"))
        case(M("BD-06", "BD", "FIX09-02", "new (DPLUS-09) + lock edge", "UD08-01", "BD-01, then the lock release fails "
               "as well", "as BD-01", "post-write-version-io + fault at unlock", "exit 10 kept", rel_any), bd06)

    # ================================================================== SM  FIX09-03 summary (D08-A03)
    if "SM" in only:
        log.append("SM FIX09-03 recover summary: damaged, unreadable and quarantined kept apart")
        inB, polB = E.second_config()

        def with_b(rid):
            r = croot(rid)
            c0, o0 = build(r, inputs=inB, policy=polB)
            c1, o1 = build(r)
            if (c0, c1) != (0, 0):
                raise RuntimeError("template builds failed: " + (o0 + o1)[-600:])
            Bv = [v for v in T.versions(r) if v != A][0]
            return r, Bv

        def sm01(meta):
            r, Bv = with_b(meta["id"])
            t, s = temp_file(r), staging(r, LABEL)
            p = os.path.join(lab(r), Bv, "r4_pairs.csv")
            before = snapshot(r)
            with unreadable(p) as how:
                if how is None:
                    rec(meta, {"reason": "running as root: chmod 000 does not deny reads"}, False, status="LIMITED")
                    return
                c, o = recover(r)
            st = os.path.isdir(os.path.join(lab(r), Bv)) and not os.path.exists(t) and not os.path.exists(s)
            rep = ("damaged (contract violation found) left 0" in o and "unreadable (read failure only" in o
                   and "left 1, quarantined by this run 0" in o and "damaged non-current folders left 1" not in o)
            check(meta, r, before, c, o, 7, st, rep, {"how": how})
        case(M("SM-01", "SM", "FIX09-03", "D08-A03 (AUDIT-08 EDGE8-historical-io)", "UD08-02 / UD07-03", "a non-current "
               "version folder cannot be read (CURRENT valid)", "CURRENT A valid; non-current B with r4_pairs.csv "
               "unreadable; temp file; staging", "unreadable file", "recover 7; B kept in place; temp removed and staging "
               "moved (UD08-02); summary: damaged 0, unreadable 1, quarantined 0",
               [f"releases/{LABEL}", f"releases/{LABEL}/CURRENT.tmp.fixture", f".staging/{LABEL}.*",
                f".failed/{LABEL}.*"]), sm01)

        def sm02(meta):
            r, Bv = with_b(meta["id"])
            wfile(os.path.join(lab(r), Bv, "EXTRA.txt"), b"damage")
            before = snapshot(r)
            c, o = recover(r)
            st = not os.path.exists(os.path.join(lab(r), Bv)) and len(T.entries(os.path.join(r, ".quarantine"))) == 1
            rep = "damaged (contract violation found) left 0" in o and "quarantined by this run 1" in o
            check(meta, r, before, c, o, 0, st, rep)
        case(M("SM-02", "SM", "FIX09-03", "D08-A03 (control)", "FIX-06-06", "a damaged non-current folder (readable)",
               "CURRENT A valid; non-current B with an extra file", "none", "recover 0; B quarantined; summary: damaged "
               "0, unreadable 0, quarantined 1", [f"releases/{LABEL}", f"releases/{LABEL}/*", ".quarantine/*"]), sm02)

        def sm03(meta):
            r, Bv = with_b(meta["id"])
            wfile(os.path.join(lab(r), Bv, "EXTRA.txt"), b"damage")
            p = os.path.join(lab(r), Bv, "r4_pairs.csv")
            before = snapshot(r)
            with unreadable(p) as how:
                if how is None:
                    rec(meta, {"reason": "running as root: chmod 000 does not deny reads"}, False, status="LIMITED")
                    return
                c, o = recover(r)
            st = os.path.isdir(os.path.join(lab(r), Bv))
            rep = "damaged (contract violation found) left 1 (1 of them also with read failures" in o
            check(meta, r, before, c, o, 7, st, rep, {"how": how})
        case(M("SM-03", "SM", "FIX09-03", "D08-A03", "UD07-03", "a non-current folder with a contract violation and a "
               "file that cannot be read", "CURRENT A valid; non-current B with an extra file and r4_pairs.csv "
               "unreadable", "unreadable file", "recover 7; B kept (a read failure blocks quarantine); summary: damaged "
               "1 (1 also with read failures, check not completed)", []), sm03)

    # ================================================================== ST  FIX09-04 further combinations
    if "ST" in only:
        log.append("ST FIX09-04 further state-transition combinations")

        def st_empty(meta):
            r = os.path.join(E.new_dir(meta["id"]), "root")
            layout(r)
            before = snapshot(r)
            c, o = recover(r)
            check(meta, r, before, c, o, 0, True, "RECOVER nothing to do" in o and rec_outcome(o) == "OK")
        case(M("ST-01", "ST", "FIX09-04", "axis A no release folder", "UD08-01", "empty managed root", "no labels, no "
               "staging", "none", "recover 0; nothing to do", []), st_empty)

        def st_nocur(meta):
            r = os.path.join(E.new_dir(meta["id"]), "root")
            layout(r)
            os.makedirs(lab(r))
            before = snapshot(r)
            c, o = recover(r)
            check(meta, r, before, c, o, 0, True, rec_outcome(o) == "OK")
        case(M("ST-02", "ST", "FIX09-04", "axis B no CURRENT", "UD08-01", "an empty label folder (a build that "
               "stopped before promotion)", "releases/<label> empty", "none", "recover 0; nothing changes", []), st_nocur)

        def st_temp(meta):
            r = croot(meta["id"])
            t = temp_file(r)
            before = snapshot(r)
            c, o = recover(r)
            check(meta, r, before, c, o, 0, not os.path.exists(t), rec_outcome(o) == "OK"
                  and "removed temp file" in o)
        case(M("ST-03", "ST", "FIX09-04", "axis D temp cleanup only", "UD08-01", "valid CURRENT and a dead temp file",
               "CURRENT A valid; CURRENT.tmp.fixture", "none", "recover 0; temp removed; CURRENT unchanged",
               [f"releases/{LABEL}", f"releases/{LABEL}/CURRENT.tmp.fixture"]), st_temp)

        def st_unread_file(meta):
            r = croot(meta["id"])
            s = staging(r, LABEL)
            diag(r, LABEL, "file")
            p = os.path.join(lab(r), "CURRENT")
            before = snapshot(r)
            with unreadable(p) as how:
                c, o = recover(r)
            check(meta, r, before, c, o, 7, os.path.isdir(s), stopped_line(o, LABEL) and "L-LABEL" in o,
                  {"how": how})
        case(M("ST-04", "ST", "FIX09-04", "axis B unreadable x axis C file", "UD07-03 / UD07-05", "CURRENT cannot be "
               "read and diagnostics/<label> is a file", "releases/<label> with CURRENT unreadable; staging; "
               "diagnostics/<label> a regular file", "unreadable file (as root the path rule alone stops it)",
               "recover 7; the path rule stops the label before anything is read; nothing changes", []), st_unread_file)

        def st_restore_missing_diag(meta):
            r = croot(meta["id"])
            damage_ptr(r)
            s = staging(r, LABEL)
            before = snapshot(r)
            c, o = recover(r)
            check(meta, r, before, c, o, 0, T.current(r) == A and not os.path.exists(s), rec_outcome(o) == "OK")
        case(M("ST-05", "ST", "FIX09-04", "axis D CURRENT restore x axis C missing", "UD08-01", "damaged CURRENT and dead "
               "staging, no diagnostics folder", "CURRENT readable but invalid; staging", "none",
               "recover 0; CURRENT restored and confirmed; staging moved",
               [f"releases/{LABEL}", f"releases/{LABEL}/CURRENT", f"releases/{LABEL}/CURRENT.tmp.*",
                f".staging/{LABEL}.*", f".failed/{LABEL}.*"]), st_restore_missing_diag)

        def st_link_release(meta, kind):
            r = croot(meta["id"])
            damage_ptr(r)
            s = staging(r, LABEL)
            made, out, why = diag(r, LABEL, kind, meta["id"])
            if not made:
                rec(meta, {"reason": why}, False, status="NOT_RUN")
                return
            before, ob = snapshot(r), T.tree(out)
            c, o = recover(r)
            check(meta, r, before, c, o, 7, os.path.isdir(s) and T.tree(out) == ob, stopped_line(o, LABEL))
        for rid, kind in (("ST-06a", "junction"), ("ST-06b", "symlink")):
            case(M(rid, "ST", "FIX09-04", f"axis C {kind} x axis B damaged", "UD07-05", f"damaged CURRENT, "
                   f"diagnostics/<label> a {kind}", f"CURRENT readable but invalid; staging; diagnostics/<label> a {kind} "
                   f"to an outside folder", "none", "recover 7; nothing under ROOT or in the outside folder changes", []),
                 lambda m, k=kind: st_link_release(m, k))

        def st_verify_after(meta):
            r = croot(meta["id"])
            damage_ptr(r)
            c0, o0 = recover(r, mode="post-write-version-io")
            before = snapshot(r)
            c1, o1 = verify(r)
            check(meta, r, before, c1, o0 + o1, 0, c0 == 10, "VERIFY" in o1, {"recover_exit": c0},
                  outcome=f"{rec_outcome(o0)} (exit {c0}) -> verify exit {c1}")
        case(M("ST-07", "ST", "FIX09-04", "axis E verification boundary", "UD08-01", "after an unconfirmed rewrite "
               "(exit 10) a verify with normal reads", "after RS-02", "verify --policy",
               "recover 10, then verify 0 (the rewritten CURRENT is in fact valid)", []), st_verify_after)

    # ================================================================== CA  CONTRACT_ADJUSTED
    if "CA" in only:
        log.append("CA CONTRACT_ADJUSTED versions of FIX08 PS-15 and LR-11 (the originals run unchanged elsewhere)")

        def ca_ps15(meta):
            r = croot(meta["id"])
            damage_ptr(r)
            before = snapshot(r)
            c, o = recover(r, mode="post-write-current-io")
            lines = [x for x in o.splitlines() if "CHANGES" in x]
            rep = (any(f"RECOVER CHANGES {LABEL}: current UNKNOWN" in x for x in lines)
                   and not any("current CHANGED" in x for x in lines) and "CURRENT UNKNOWN" in o
                   and all(w in o for w in REVERIFY_WORDS))
            check(meta, r, before, c, o, 10, T.current(r) == A, rep)
        case(M("CA-PS-15", "CA", "FIX09-02", "D08-A02 (FIX08 PS-15 expected exit 7)", "UD08-01",
               "PS-15 under the approved wording: recover rewrites a damaged CURRENT, then reading CURRENT fails",
               "CURRENT readable but invalid", "post-write-current-io", "exit 10 (PS-15 expected 7); RECOVER CHANGES "
               "says current UNKNOWN, never CHANGED; re-verification text",
               [f"releases/{LABEL}", f"releases/{LABEL}/CURRENT", f"releases/{LABEL}/CURRENT.tmp.*"],
               kind="CONTRACT_ADJUSTED"), ca_ps15)

        def ca_lr11(meta):
            r = os.path.join(E.new_dir(meta["id"]), "root")
            layout(r)
            stg = os.path.join(r, ".staging", "NEW-LABEL.deadrun")
            wfile(os.path.join(stg, "x"), b"dead first build")
            diag(r, "NEW-LABEL", "file")
            before = snapshot(r)
            c, o = recover(r)
            check(meta, r, before, c, o, 7, os.path.isdir(stg), stopped_line(o, "NEW-LABEL"))
        case(M("CA-LR-11", "CA", "FIX09-01", "D08-A01 (FIX08 LR-11 had no diagnostics path)", "UD07-05",
               "LR-11 with ROOT/diagnostics/<label> a regular file: dead staging of a label without a label folder",
               "no releases/NEW-LABEL; staging NEW-LABEL.deadrun; diagnostics/NEW-LABEL a regular file", "none",
               "recover 7; the label is stopped; its staging stays (LR-11 itself, without the file, still expects 0)",
               [], kind="CONTRACT_ADJUSTED"), ca_lr11)

    # ================================================================== UJ  recover_judgement in process
    if "UJ" in only:
        log.append("UJ FIX09-02 recover_judgement on constructed measurements")

        def uj(meta):
            if not hasattr(G, "recover_judgement"):
                rec(meta, {"reason": "recover_judgement is not in this gate version"}, False, status="NOT_RUN")
                return
            sha = "a" * 64
            ok = {"current": sha, "journal": sha, "entries": [], "current_version": A, "journal_records": 1, "staging": []}
            bad = dict(ok, current="b" * 64, current_version=None)
            unread = dict(ok, current="UNREADABLE(PermissionError)", current_version=None)
            cases_ = [
                ("no change, no problem", {LABEL: ok}, {LABEL: ok}, {}, [], None, 0),
                ("no change, problem left", {LABEL: bad}, {LABEL: bad}, {}, ["p"], None, 7),
                ("confirmed change", {LABEL: bad}, {LABEL: ok}, {LABEL: {"rewrite": "CONFIRMED"}}, [], None, 0),
                ("confirmed change + problem", {LABEL: bad}, {LABEL: ok}, {LABEL: {"rewrite": "CONFIRMED"}}, ["p"],
                 None, 7),
                ("change not confirmed (unverified)", {LABEL: bad}, {LABEL: ok}, {LABEL: {"rewrite": "UNVERIFIED"}}, [],
                 None, 10),
                ("change not confirmed (validation failed)", {LABEL: bad}, {LABEL: ok},
                 {LABEL: {"rewrite": "VALIDATION_FAILED"}}, [], None, 10),
                ("change without a rewrite record", {LABEL: bad}, {LABEL: ok}, {}, [], None, 10),
                ("UNKNOWN after change", {LABEL: bad}, {LABEL: unread}, {LABEL: {"rewrite": "UNVERIFIED"}}, [], None, 10),
                ("unreadable before and after (left as it was)", {LABEL: unread}, {LABEL: unread}, {}, ["p"], None, 7),
                ("error, nothing changed", {LABEL: ok}, {LABEL: ok}, {}, [], RuntimeError("x"), 6),
                ("error after confirmed change", {LABEL: bad}, {LABEL: ok}, {LABEL: {"rewrite": "CONFIRMED"}}, [],
                 RuntimeError("x"), 9),
                ("error after UNKNOWN", {LABEL: bad}, {LABEL: unread}, {}, [], RuntimeError("x"), 10),
                ("confirmed + UNKNOWN (two labels, UD09-01 A)", {LABEL: bad, SECOND: bad}, {LABEL: ok, SECOND: unread},
                 {LABEL: {"rewrite": "CONFIRMED"}, SECOND: {"rewrite": "UNVERIFIED"}}, [], None, 10),
                ("confirmed + UNKNOWN after an error (3.2 gave 9)", {LABEL: bad, SECOND: bad}, {LABEL: ok, SECOND: unread},
                 {LABEL: {"rewrite": "CONFIRMED"}}, [], RuntimeError("x"), 10),
            ]
            res, good = [], True
            for name, b, f, facts, probs, exc, want in cases_:
                code = G.recover_judgement(b, f, facts, probs, exc)[0]
                res.append({"case": name, "want": want, "got": code})
                good &= code == want
            code_nm = G.recover_judgement({LABEL: ok}, {LABEL: ok}, {}, [], RuntimeError("x"), False)[0]
            res.append({"case": "the measurement after the run failed", "want": 10, "got": code_nm})
            good &= code_nm == 10
            rec(meta, {"cases": res}, good, exit_code="", outcome="")
        case(M("UJ-01", "UJ", "FIX09-02", "D08-A02", "UD08-01 (UD09-01 option A)", "recover_judgement on 15 constructed "
               "pairs of measurements", "constructed label states", "in-process call", "each pair gives the exit of "
               "RELEASE_STATE_CONTRACT.md section 4", []), uj)

    # ------------------------------------------------------------------ report
    with open(os.path.join(a.out, "tests", "FIX09_TESTS.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS, lineterminator="\n", extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    counts = {}
    for row in rows:
        counts.setdefault(row["group"], {}).setdefault(row["result"], 0)
        counts[row["group"]][row["result"]] += 1
    summary = "RESULT " + ", ".join(f"{g} {json.dumps(c, sort_keys=True)}" for g, c in counts.items())
    log.append(summary)
    with open(os.path.join(a.out, "logs", "gate_tests_dplus09.log"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(log) + "\n")
    with open(os.path.join(a.out, "logs", "gate_tests_dplus09_trace.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump({"runs": E.trace, "cases": cases}, f, indent=1, ensure_ascii=False, default=str)
    print(summary)
    complete = only == {r["group"] for r in rows}
    return 0 if complete and all(r["result"] == "PASS" for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
