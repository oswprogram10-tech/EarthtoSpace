"""R2D UD10-05 B: verify and label collision sets (approved 2026-12-13).

python -IB gate_tests_ud10_05.py --pkg PKG --out OUT [--tag NAME]

PKG is a release package (scripts/release_gate_v2.py, RELEASE_POLICY.json, release/ with the sealed release root).
The same cases run against the gate before the change (3.4, commit b948f53f) and after it (3.5). Every case keeps
two expectations, written down before the change:
  contract_3_4  what verify did before UD10-05 B (reproduction on the old gate)
  contract_3_5  what the approved UD10-05 B contract requires
The class says whether the approved change alters the result (B-CHANGE) or not (SAME). A case that cannot be set up
on this platform is NOT_RUN or ENV_BLOCKED, never PASS; a permission case whose denial does not take effect (a POSIX
root user) is LIMITED.
Every verify call is measured: snapshot of every path under the root (kind and mode, device, file id, SHA-256 or link
text) before and after; verify must change nothing.
"""
import argparse
import contextlib
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import runpy
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

LABEL = "F-111-R1-G2"
LOWER = LABEL.lower()
VERSION = "d5c7cea1c6a65f0f"


def snap(root):
    data = {}

    def visit(p):
        s = p.lstat()
        value = None
        if stat.S_ISLNK(s.st_mode):
            value = os.readlink(p)
        elif stat.S_ISREG(s.st_mode):
            value = hashlib.sha256(p.read_bytes()).hexdigest()
        data[p.relative_to(root).as_posix() or "."] = [stat.filemode(s.st_mode), s.st_dev, s.st_ino, s.st_size
                                                        if stat.S_ISREG(s.st_mode) else None, value]
        if stat.S_ISDIR(s.st_mode) and not stat.S_ISLNK(s.st_mode):
            for q in sorted(p.iterdir()):
                visit(q)
    visit(root)
    return data


def snap_diff(a, b):
    return {"added": sorted(set(b) - set(a)), "removed": sorted(set(a) - set(b)),
            "changed": sorted(k for k in set(a) & set(b) if a[k] != b[k])}


def norm(p):
    return os.path.normcase(os.path.abspath(str(p)))


def caller_is(name):
    f = sys._getframe(2)
    while f is not None:
        if f.f_code.co_name == name:
            return True
        f = f.f_back
    return False


class Deny:
    """A real listing denial of one directory (POSIX mode 0311, Windows ACL deny RD), proven before use."""

    def __init__(self, path):
        self.path = Path(path)
        self.user = None
        self.mode = None

    def __enter__(self):
        if os.name == "nt":
            self.user = subprocess.check_output(["whoami"], text=True).strip()
            p = subprocess.run(["icacls", str(self.path), "/deny", f"{self.user}:(RD)"], capture_output=True,
                               text=True, errors="replace")
            if p.returncode:
                raise RuntimeError(f"icacls deny failed: {p.stdout} {p.stderr}")
        else:
            self.mode = stat.S_IMODE(self.path.lstat().st_mode)
            self.path.chmod(0o311)
        try:
            os.listdir(self.path)
            self.established = False
        except PermissionError:
            self.established = True
        return self

    def __exit__(self, *exc):
        if os.name == "nt":
            subprocess.run(["icacls", str(self.path), "/remove:d", self.user], capture_output=True, text=True,
                           errors="replace")
        else:
            self.path.chmod(self.mode)
        return False


HOLDER = r'''
import os, sys, time
root, ready, release = sys.argv[1:4]
fd = os.open(os.path.join(root, ".gate.lock"), os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0))
if os.name == "nt":
    import msvcrt
    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
else:
    import fcntl
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
open(ready, "w").close()
end = time.monotonic() + 120
while not os.path.exists(release) and time.monotonic() < end:
    time.sleep(0.05)
if os.name == "nt":
    os.lseek(fd, 0, 0)
    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
os.close(fd)
'''


class Suite:
    def __init__(self, pkg, out, tag):
        self.pkg, self.out, self.tag = pkg, out, tag
        self.gate = pkg / "scripts/release_gate_v2.py"
        self.policy = pkg / "RELEASE_POLICY.json"
        self.template = pkg / "release"
        self.work = Path(tempfile.mkdtemp(prefix="ud1005_"))
        self.rows = []
        self.is_root = hasattr(os, "geteuid") and os.geteuid() == 0
        out.mkdir(parents=True, exist_ok=False)
        (out / "cases").mkdir()
        g = runpy.run_path(str(self.gate))
        self.version = g["GATE_VERSION"]

    # ------------------------------------------------------------ helpers
    def root(self, cid):
        r = self.work / cid
        shutil.copytree(self.template, r)
        for d in (".staging", ".failed", ".quarantine", "diagnostics"):
            (r / d).mkdir(exist_ok=True)
        # the lock file is root management that verify creates when absent: present beforehand, so that the
        # before/after snapshots measure what verify itself changes
        (r / ".gate.lock").touch()
        return r

    def verify_args(self, r, label=LABEL, policy=True, extra=()):
        a = ["verify", "--root", str(r), "--label", label]
        if policy is True:
            a += ["--policy", str(self.policy)]
        elif policy is not None:
            a += ["--policy", str(policy)]
        return a + list(extra)

    def inproc(self, args, patches=(), g_patch=None):
        """The gate's main() in this process (fresh module globals), with optional patches."""
        # the gate's own globals (run_path returns a copy): a g_patch must reach the functions
        g = runpy.run_path(str(self.gate))["main"].__globals__
        out, err = io.StringIO(), io.StringIO()
        with contextlib.ExitStack() as st:
            st.enter_context(patch.object(sys, "argv", ["release_gate_v2.py"] + args))
            for p in patches:
                st.enter_context(p)
            if g_patch:
                g_patch(g, st)
            st.enter_context(contextlib.redirect_stdout(out))
            st.enter_context(contextlib.redirect_stderr(err))
            try:
                code = g["main"]()
            except SystemExit as x:
                code = x.code
            except BaseException:
                import traceback
                err.write("Traceback (in-process)\n" + traceback.format_exc())
                code = 1
        return {"exit": code, "stdout": out.getvalue(), "stderr": err.getvalue(), "mode": "in-process"}

    def subproc(self, args, wait=True):
        cmd = [sys.executable, "-I", "-B", str(self.gate)] + args
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                             errors="replace")
        if not wait:
            return p
        o, e = p.communicate(timeout=300)
        return {"exit": p.returncode, "stdout": o, "stderr": e, "mode": "subprocess"}

    def record(self, cid, cls, what, exp34, exp35, res, before, after, status=None, note="", allowed_diff=()):
        d = snap_diff(before, after) if before is not None else None
        if d is not None:
            for k in ("added", "removed", "changed"):
                d[k] = [x for x in d[k] if x not in allowed_diff]
        unchanged = d is not None and not any(d.values())
        tb = "Traceback" in (res or {}).get("stderr", "")

        def judge(exp):
            code, need, forbid = exp
            if res is None:
                return "NOT_RUN"
            ok = res["exit"] == code and all(w in res["stdout"] for w in need) and \
                not any(w in res["stdout"] for w in forbid) and not tb and (d is None or unchanged)
            return "PASS" if ok else "FAIL"
        v34, v35 = judge(exp34), judge(exp35)
        if status:
            v34 = v35 = status
        row = {"id": cid, "class": cls, "what": what, "platform": sys.platform, "gate": self.tag,
               "observed_exit": None if res is None else res["exit"],
               "expected_3_4": f"{exp34[0]} {exp34[1] or ''}".strip(), "expected_3_5": f"{exp35[0]} {exp35[1] or ''}".strip(),
               "contract_3_4": v34, "contract_3_5": v35, "nothing_changed": unchanged if d is not None else "n/a",
               "traceback": tb, "note": note}
        self.rows.append(row)
        (self.out / "cases" / f"{cid}.json").write_text(json.dumps(
            {"row": row, "result": res, "diff": d, "before": before, "after": after}, ensure_ascii=False, indent=1,
            default=str), encoding="utf-8")
        print(f"{cid:44} exit {row['observed_exit']!s:4} 3.4 {v34:11} 3.5 {v35:11} {note}"[:200])

    def case(self, cid, cls, what, exp34, exp35, setup=None, label=LABEL, policy=True, patches=(), g_patch=None,
             note="", allowed_diff=()):
        r = self.root(cid)
        if setup:
            setup(r)
        before = snap(r)
        res = self.inproc(self.verify_args(r, label, policy), patches, g_patch)
        after = snap(r)
        self.record(cid, cls, what, exp34, exp35, res, before, after, note=note, allowed_diff=allowed_diff)
        return r, res

    # ------------------------------------------------------------ expectations
    OK = (0, ("CURRENT " + VERSION + " OK",), ())
    OK_NOPOL = (0, ("CURRENT " + VERSION + " OK (structure and integrity only",), ())
    COLL = (7, ("V-COLLISION", "approval not evaluated"), ("CURRENT " + VERSION,))
    IDENT = (7, ("V-IDENTITY", "approval not evaluated"), ("V-COLLISION", "CURRENT " + VERSION))
    FAIL7 = (7, (), (" OK",))
    POLICY7 = (7, ("V-POLICY",), ("V-COLLISION", "V-IDENTITY"))

    def run(self):
        ci = not (os.name == "nt")  # case-sensitive names possible
        # U05-01 canonical release + other spelling in staging / diagnostics / releases
        stg = f".staging/{LOWER}.abcdef123456"
        self.case("U05-01a-canon-stage-alias", "B-CHANGE", f"releases/{LABEL} valid + {stg} (dead staging)",
                  self.OK, self.COLL, lambda r: ((r / stg).mkdir(), (r / stg / "data").write_bytes(b"keep")))
        self.case("U05-01b-canon-stage-alias-nopolicy", "B-CHANGE", "as 01a, verify without --policy",
                  self.OK_NOPOL, (7, ("V-COLLISION", "policy none"), ("CURRENT " + VERSION,)),
                  lambda r: (r / stg).mkdir(), policy=None)
        self.case("U05-01c-canon-diag-alias", "B-CHANGE", f"releases/{LABEL} valid + diagnostics/{LOWER}/ (other object)",
                  self.OK, self.COLL, lambda r: (r / "diagnostics" / LOWER).mkdir())
        if ci:
            self.case("U05-01d-canon-release-alias", "B-CHANGE",
                      f"releases/{LABEL} valid + releases/{LOWER} (a copy, another object)", self.OK, self.COLL,
                      lambda r: shutil.copytree(r / "releases" / LABEL, r / "releases" / LOWER))
        else:
            self.record("U05-01d-canon-release-alias", "B-CHANGE", "releases/<label> + releases/<lower> (copy)",
                        self.OK, self.COLL, None, None, None, status="ENV_BLOCKED",
                        note="case-insensitive NTFS folder: two spellings cannot be two objects")
        # U05-02 canonical name and case alias
        self.case("U05-02a-request-lower", "SAME", f"only releases/{LABEL}; verify --label {LOWER}",
                  self.FAIL7, self.COLL, label=LOWER,
                  note="3.4 exits 7 too (Linux: no such folder; NTFS: CURRENT names the other spelling)")
        self.case("U05-02b-only-lower-folder", "B-CHANGE" if not ci else "SAME",
                  f"releases holds only {LOWER}/ (renamed); verify --label {LABEL}",
                  self.OK if not ci else self.FAIL7, self.COLL,
                  lambda r: os.rename(r / "releases" / LABEL, r / "releases" / LOWER),
                  note="NTFS: the approved spelling opens the other entry (AUDIT-12 W1 C-verify-alias-observation)")
        # U05-03 same object (hard link) under two names
        def hard(r, a, b):
            (r / a).write_bytes(b"x")
            os.link(r / a, r / b)
        self.case("U05-03a-same-object-staging", "B-CHANGE",
                  f".staging/{LABEL}.r1 and .staging/ZZ-ALIAS.r2 are one file (hard link)", self.OK, self.COLL,
                  lambda r: hard(r, f".staging/{LABEL}.aaaaaaaaaaaa", ".staging/ZZ-ALIAS.bbbbbbbbbbbb"))
        self.case("U05-03b-same-object-unrelated", "SAME",
                  "diagnostics/AA-ONE and diagnostics/AA-TWO are one file; verify the label", self.OK, self.OK,
                  lambda r: hard(r, "diagnostics/AA-ONE", "diagnostics/AA-TWO"))
        if os.name == "nt":
            self.case("U05-03c-ntfs-same-object-request", "SAME",
                      f"NTFS: releases/{LOWER} resolves to releases/{LABEL} (same object); verify --label {LOWER}",
                      self.FAIL7, self.COLL, label=LOWER, note="identity union of the requested spelling")
        # U05-04 different objects, equal after NFC + casefold (a name of each namespace)
        if ci:
            self.case("U05-04a-different-objects", "B-CHANGE",
                      f"diagnostics/{LABEL.swapcase()}/ and .staging/{LOWER}.x: other objects, names equal after "
                      f"casefold", self.OK, self.COLL,
                      lambda r: ((r / "diagnostics" / LABEL.swapcase()).mkdir(), (r / f".staging/{LOWER}.x").mkdir()))
        else:
            self.record("U05-04a-different-objects", "B-CHANGE", "two other objects in one folder", self.OK, self.COLL,
                        None, None, None, status="ENV_BLOCKED",
                        note="one NTFS folder cannot hold two spellings; U05-01c covers two folders")
        # U05-05 a single lstat failure
        def lfail(paths, zero=False):
            real = os.lstat
            want = {norm(p) for p in paths}

            def probe(p, *a, **k):
                hit = norm(p) in want and caller_is("label_collisions")
                if hit and not zero:
                    raise PermissionError(13, "injected", str(p))  # before the real call: absent paths too
                s = real(p, *a, **k)
                if hit:
                    return os.stat_result((s.st_mode, 0, *s[2:]))
                return s
            return patch.object(os, "lstat", probe)
        cid = "U05-05a-lstat-label-denied"
        rr = self.work / cid
        self.case(cid, "B-CHANGE", f"lstat of releases/{LABEL} fails inside the collision check only", self.OK,
                  self.IDENT, patches=[lfail([rr / "releases" / LABEL])])
        cid = "U05-05b-lstat-label-no-id"
        rr = self.work / cid
        self.case(cid, "B-CHANGE", f"releases/{LABEL} has file id 0 (no identity)", self.OK, self.IDENT,
                  patches=[lfail([rr / "releases" / LABEL], zero=True)])
        cid = "U05-05c-lstat-unrelated-denied"
        rr = self.work / cid
        self.case(cid, "SAME", "lstat of releases/ZZ-OTHER fails (an unrelated name)", self.OK, self.OK,
                  lambda r: (r / "releases/ZZ-OTHER").mkdir(), patches=[lfail([rr / "releases/ZZ-OTHER"])],
                  note="UD10-07: only that name is held")
        cid = "U05-05d-lstat-alias-denied"
        rr = self.work / cid
        self.case(cid, "B-CHANGE", f"lstat of {stg} fails (an alias of the label)", self.OK,
                  (7, ("V-COLLISION", "V-IDENTITY"), ("CURRENT " + VERSION,)),
                  lambda r: (r / stg).mkdir(), patches=[lfail([rr / stg])])
        cid = "U05-05e-lstat-request-denied"
        rr = self.work / cid
        self.case(cid, "B-CHANGE", f"diagnostics/ZZ-OTHER exists; lstat of diagnostics/{LABEL} (absent) fails inside "
                  f"the collision check", self.OK, self.IDENT, lambda r: (r / "diagnostics/ZZ-OTHER").mkdir(),
                  patches=[lfail([rr / "diagnostics" / LABEL])])
        cid = "U05-05f-empty-namespace-no-lookup"
        rr = self.work / cid
        self.case(cid, "SAME", f"diagnostics/ is empty: no other spelling can exist there, the name is not looked up "
                  f"(an injected lstat failure of diagnostics/{LABEL} is never reached)", self.OK, self.OK,
                  patches=[lfail([rr / "diagnostics" / LABEL])])
        # U05-06 listing failures (injected; then real denials)
        def listfail(path):
            real = os.listdir
            want = norm(path)

            def probe(p=".", *a, **k):
                if norm(p) == want and caller_is("_listing"):
                    raise PermissionError(13, "injected", str(p))
                return real(p, *a, **k)
            return patch.object(os, "listdir", probe)
        for d in ("releases", "diagnostics", ".staging"):
            cid = f"U05-06-list-{d.strip('.')}-injected"
            rr = self.work / cid
            self.case(cid, "B-CHANGE", f"ROOT/{d} cannot be listed (injected PermissionError)", self.OK, self.IDENT,
                      patches=[listfail(rr / d)])
        for d in ("releases", "diagnostics", ".staging"):
            cid = f"U05-06-list-{d.strip('.')}-denied"
            r = self.root(cid)
            before = snap(r)
            with Deny(r / d) as dn:
                res = self.inproc(self.verify_args(r)) if dn.established else None
            after = snap(r)
            if not dn.established:
                self.record(cid, "B-CHANGE", f"ROOT/{d} listing denied for real", self.OK, self.IDENT, None, before,
                            after, status="LIMITED", note="denial did not take effect (POSIX root user)")
            else:
                self.record(cid, "B-CHANGE", f"ROOT/{d} listing denied for real ({'ACL deny RD' if os.name == 'nt' else 'mode 0311'})",
                            self.OK, self.IDENT, res, before, after)
        # U05-07 ROOT only
        cid = "U05-07a-root-list-injected"
        rr = self.work / cid
        real_listdir = os.listdir

        def root_probe(p=".", *a, **k):
            if norm(p) == norm(rr):
                raise PermissionError(13, "injected", str(p))
            return real_listdir(p, *a, **k)
        self.case(cid, "SAME", "ROOT itself cannot be listed (injected, every caller)", self.OK, self.OK,
                  patches=[patch.object(os, "listdir", root_probe)], note="verify does not list ROOT")
        cid = "U05-07b-root-list-denied"
        r = self.root(cid)
        before = snap(r)
        with Deny(r) as dn:
            res = self.inproc(self.verify_args(r)) if dn.established else None
        after = snap(r)
        self.record(cid, "SAME", "ROOT listing denied for real, subfolders reachable", self.OK, self.OK, res, before,
                    after, status=None if dn.established else "LIMITED",
                    note="" if dn.established else "denial did not take effect (POSIX root user)")
        # U05-08 policy absent or unusable
        self.case("U05-08a-no-policy-clean", "SAME", "no --policy, no collision", self.OK_NOPOL, self.OK_NOPOL,
                  policy=None)
        bad = self.work / "bad_policy.json"
        bad.write_text("{\"not\": \"a policy\"}\n", encoding="utf-8")
        self.case("U05-08b-bad-policy", "SAME", "--policy names an invalid policy file", self.POLICY7, self.POLICY7,
                  policy=bad)
        self.case("U05-08c-bad-policy-with-alias", "SAME", "invalid policy and a staging alias: V-POLICY first",
                  self.POLICY7, self.POLICY7, lambda r: (r / stg).mkdir(), policy=bad)
        self.case("U05-08d-missing-policy", "SAME", "--policy names no file", self.POLICY7, self.POLICY7,
                  policy=self.work / "absent.json")
        self.case("U05-08e-empty-policy-arg", "SAME", "--policy '' (never 'no policy')", self.POLICY7, self.POLICY7,
                  policy="")
        # U05-09 clean release
        self.case("U05-09a-clean", "SAME", "the sealed release root unchanged", self.OK, self.OK)
        self.case("U05-09b-clean-dead-staging-same-name", "SAME", f".staging/{LABEL}.r (same spelling) only",
                  self.OK, self.OK, lambda r: (r / f".staging/{LABEL}.cccccccccccc").mkdir())
        self.case("U05-09c-clean-diag-same-name", "SAME", f"diagnostics/{LABEL}/ (same spelling)", self.OK, self.OK,
                  lambda r: (r / "diagnostics" / LABEL).mkdir())
        # U05-10 unrelated labels
        def unrelated(r):
            (r / "diagnostics/ZZ-OTHER").mkdir()
            (r / ".staging/zz-other.dddddddddddd").mkdir()
        self.case("U05-10a-unrelated-collision", "SAME", "a collision set of another label (ZZ-OTHER, zz-other)",
                  self.OK, self.OK, unrelated)
        self.case("U05-10b-unrelated-label-verified", "SAME", "verify ZZ-OTHER of 10a (in a set, no release)",
                  self.FAIL7, self.COLL, unrelated, label="ZZ-OTHER")
        self.policy_only()
        # U05-11 lock
        self.lock_cases(stg)
        # U05-12 a writer that ignores the lock
        def adder(g, st):
            real = g["evaluate_pointer"]

            def ev(root, *a, **k):
                p = Path(root) / stg
                if not p.exists():
                    p.mkdir()
                return real(root, *a, **k)
            g["evaluate_pointer"] = ev
        self.case("U05-12a-alias-added-during-read", "B-CHANGE",
                  "a spelling is added while the release is read (writer ignoring the lock)", self.OK,
                  (7, ("V-COLLISION", "appeared while the release was read"), ("CURRENT " + VERSION,)),
                  g_patch=adder, allowed_diff=(stg,), note="the added path itself is the test's own change")
        self.finish()

    def policy_only(self):
        """Names spelt only by the policy (and the request) are not a collision found under ROOT."""
        r = self.root("U05-10c-policy-only-pair")
        g = runpy.run_path(str(self.gate))
        f = g.get("verify_hold_errors")
        ctx = SimpleNamespace(allow={"PX-ONE": {}, "px-one": {}, LABEL: {}}, diagnostic_only={"QQ-TWO", "qq-two"})
        before = snap(r)
        if f is None:
            self.record("U05-10c-policy-only-pair", "SAME", "policy-only pairs (function level)", (0, (), ()),
                        (0, (), ()), None, before, snap(r), status="NOT_APPLICABLE",
                        note="verify_hold_errors does not exist before gate 3.5")
            return
        got = {lb: f(str(r), lb, ctx) for lb in (LABEL, "PX-ONE", "px-one", "QQ-TWO")}
        after = snap(r)
        ok = all(v == [] for v in got.values()) and before == after
        res = {"exit": 0 if ok else 1, "stdout": json.dumps(got), "stderr": "", "mode": "function"}
        self.record("U05-10c-policy-only-pair", "SAME",
                    "policy spells PX-ONE/px-one and QQ-TWO/qq-two, none under ROOT: no hold for any request",
                    (0, (), ()), (0, (), ()), res, before, after, note="function level (verify_hold_errors)")

    def lock_cases(self, stg):
        def hold(r):
            ready, release = self.work / (r.name + ".ready"), self.work / (r.name + ".release")
            p = subprocess.Popen([sys.executable, "-I", "-c", HOLDER, str(r), str(ready), str(release)])
            end = time.monotonic() + 30
            while not ready.exists() and time.monotonic() < end:
                time.sleep(0.05)
            return p, ready, release
        for cid, setup in (("U05-11a-lock-timeout", None), ("U05-11b-lock-timeout-with-alias",
                                                          lambda r: (r / stg).mkdir())):
            r = self.root(cid)
            if setup:
                setup(r)
            before = snap(r)
            p, ready, release = hold(r)
            res = self.subproc(self.verify_args(r, extra=["--lock-timeout", "0.5"])) if ready.exists() else None
            release.touch()
            p.wait(timeout=60)
            after = snap(r)
            self.record(cid, "SAME", "root lock held by another process; --lock-timeout 0.5", (8, ("LOCK_TIMEOUT",), ()),
                        (8, ("LOCK_TIMEOUT",), ("V-COLLISION",)), res, before, after,
                        note="" if ready.exists() else "holder did not start")
        cid = "U05-11c-alias-added-while-waiting"
        r = self.root(cid)
        before = snap(r)
        p, ready, release = hold(r)
        v = self.subproc(self.verify_args(r, extra=["--lock-timeout", "60"]), wait=False)
        time.sleep(1.5)
        waiting = v.poll() is None
        (r / stg).mkdir()
        release.touch()
        o, e = v.communicate(timeout=120)
        p.wait(timeout=60)
        after = snap(r)
        res = {"exit": v.returncode, "stdout": o, "stderr": e, "mode": "subprocess"}
        self.record(cid, "B-CHANGE", "verify waits for the lock; meanwhile a staging alias is added; lock released",
                    self.OK, self.COLL, res, before, after, allowed_diff=(stg,),
                    note=f"verify was waiting when the alias was added: {waiting}")
        cid = "U05-11d-contention-clean"
        r = self.root(cid)
        before = snap(r)
        p, ready, release = hold(r)
        v = self.subproc(self.verify_args(r, extra=["--lock-timeout", "60"]), wait=False)
        time.sleep(1.0)
        release.touch()
        o, e = v.communicate(timeout=120)
        p.wait(timeout=60)
        after = snap(r)
        self.record(cid, "SAME", "verify waits for the lock, no alias; lock released", self.OK, self.OK,
                    {"exit": v.returncode, "stdout": o, "stderr": e, "mode": "subprocess"}, before, after)

    def finish(self):
        env = {"platform": platform.platform(), "python": sys.version.split()[0], "executable_name":
               Path(sys.executable).name, "gate_tag": self.tag, "gate_version": self.version,
               "gate_sha256": hashlib.sha256(self.gate.read_bytes()).hexdigest(),
               "posix_root": self.is_root, "uid": os.getuid() if hasattr(os, "getuid") else None}
        with open(self.out / "RESULTS.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(self.rows[0]))
            w.writeheader()
            w.writerows(self.rows)
        summ = {}
        for k in ("contract_3_4", "contract_3_5"):
            summ[k] = {}
            for r in self.rows:
                summ[k][r[k]] = summ[k].get(r[k], 0) + 1
        (self.out / "SUMMARY.json").write_text(json.dumps({"env": env, "summary": summ}, indent=1) + "\n",
                                               encoding="utf-8")
        print("SUMMARY", json.dumps(summ, sort_keys=True))
        shutil.rmtree(self.work, ignore_errors=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--pkg", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--tag", default="gate")
    a = ap.parse_args()
    Suite(Path(a.pkg).resolve(), Path(a.out).resolve(), a.tag).run()
