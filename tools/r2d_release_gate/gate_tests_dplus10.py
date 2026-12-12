"""R2D-DPLUS-10 FIX10 tests: the R2D-AUDIT-10 Windows NTFS cases 1-8 and the FIX10 contract cases, run against a
package (PKG/scripts/release_gate_v2.py, PKG/RELEASE_POLICY.json, PKG/release, PKG/inputs, PKG/compiler, PKG/baselines).

Usage: python -I gate_tests_dplus10.py --pkg PKG --work WORK --out OUT [--only ID,ID,...]

Every case builds a fresh root under WORK, snapshots it (per path: kind, volume, file identity, SHA-256 or link target,
size), runs the gate in a separate process, snapshots it again and judges three things apart:
  state   only the allowed paths changed (root management: lock files and empty layout folders; and, where stated, the
          restored CURRENT of the healthy label); every staging payload keeps its path, file identity and bytes
  exit    the expected exit code
  report  the expected lines (held labels, no false "folder missing" / NO_LABEL_FOLDER change, no traceback)
Results: PASS / FAIL / NOT_RUN (the fixture cannot be made here: symlink privilege, a case-sensitive pair on a
case-insensitive volume, POSIX permission bits on Windows) / LIMITED (root: permission bits do not apply).
Outputs: OUT/tests/FIX10_TESTS.csv, OUT/logs/gate_tests_dplus10.log, OUT/evidence/<id>.json.
Expectations follow DEC-0258 option A as implemented by gate 3.4 (see FIX10_CHANGE_REPORT.md); where an expectation
rests on a choice that the approval did not fix (UD10-01..05), the row names it.
"""
import argparse
import csv
import hashlib
import json
import os
import platform
import shutil
import stat
import subprocess
import sys

L = "F-111-R1-G2"
WIN = os.name == "nt"
IS_ROOT = (not WIN) and os.geteuid() == 0
ROOT_MGMT = (".gate.lock", ".gate.lock.owner", ".failed", ".quarantine", ".staging", "releases", "diagnostics")


def sha(p):
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def kind(p):
    st = os.lstat(p)
    if stat.S_ISLNK(st.st_mode) or (hasattr(os.path, "isjunction") and os.path.isjunction(p)):
        return "link", st
    if stat.S_ISDIR(st.st_mode):
        return "dir", st
    if stat.S_ISREG(st.st_mode):
        return "file", st
    return "other", st


def snap(root):
    out = {}

    def walk(p, rel):
        try:
            k, st = kind(p)
        except OSError as x:
            out[rel] = ["unexaminable", None, None, type(x).__name__, None]
            return
        if k == "file":
            try:
                val = sha(p)
            except OSError as x:
                val = "UNREADABLE(" + type(x).__name__ + ")"
            out[rel] = [k, st.st_dev, st.st_ino, val, st.st_size]
        elif k == "link":
            try:
                val = os.readlink(p)
            except OSError as x:
                val = "UNREADABLE(" + type(x).__name__ + ")"
            out[rel] = [k, st.st_dev, st.st_ino, val, None]
        elif k == "dir":
            out[rel] = [k, st.st_dev, st.st_ino, None, None]
            try:
                names = sorted(os.listdir(p))
            except OSError as x:
                out[rel][3] = "UNLISTABLE(" + type(x).__name__ + ")"
                return
            for n in names:
                walk(os.path.join(p, n), (rel + "/" if rel != "." else "") + n)
        else:
            out[rel] = [k, st.st_dev, st.st_ino, None, st.st_size]
    walk(root, ".")
    return out


def diff(before, after):
    changed = sorted(k for k in set(before) & set(after) if before[k] != after[k])
    return changed, sorted(set(after) - set(before)), sorted(set(before) - set(after))


def call(cmd, timeout=600, enc="utf-8"):
    p = subprocess.run([str(c) for c in cmd], capture_output=True, timeout=timeout)
    return {"cmd": [str(c) for c in cmd], "exit": p.returncode, "out": p.stdout.decode(enc, "replace"),
            "err": p.stderr.decode(enc, "replace")}


class Env:
    def __init__(self, pkg, work, out):
        self.pkg, self.work, self.out = os.path.abspath(pkg), os.path.abspath(work), os.path.abspath(out)
        self.gate_py = os.path.join(self.pkg, "scripts", "release_gate_v2.py")
        self.policy = os.path.join(self.pkg, "RELEASE_POLICY.json")
        self.src = os.path.join(self.pkg, "release", "releases", L)
        self.cur_sha = sha(os.path.join(self.src, "CURRENT"))
        os.makedirs(os.path.join(self.out, "evidence"), exist_ok=True)
        os.makedirs(os.path.join(self.out, "tests"), exist_ok=True)
        os.makedirs(os.path.join(self.out, "logs"), exist_ok=True)
        os.makedirs(self.work, exist_ok=True)

    def gate(self, *args):
        return call([sys.executable, "-I", "-B", self.gate_py, *args])

    def recover(self, r, policy=True):
        return self.gate("recover", "--root", r, *(["--policy", self.policy] if policy else []))

    def verify(self, r, label, policy=True):
        return self.gate("verify", "--root", r, "--label", label, *(["--policy", self.policy] if policy else []))

    def build(self, r, label=L, diagnostic=False):
        return self.gate("build", "--policy", self.policy, "--inputs", os.path.join(self.pkg, "inputs"),
                         "--compiler", os.path.join(self.pkg, "compiler", "d_ref_compiler_claude.py"),
                         "--baselines", os.path.join(self.pkg, "baselines"), "--root", r, "--label", label,
                         *(["--diagnostic"] if diagnostic else []))

    def root(self, name):
        r = os.path.join(self.work, name)
        if os.path.lexists(r):
            raise SystemExit(f"{r} exists: use a fresh WORK folder")
        os.makedirs(r)
        return r

    def release(self, r, disk):
        shutil.copytree(self.src, os.path.join(r, "releases", disk))
        return os.path.join(r, "releases", disk)

    def staging(self, r, *names):
        for n in names:
            t = os.path.join(r, ".staging", n)
            os.makedirs(t)
            with open(os.path.join(t, "payload"), "wb") as f:
                f.write(n.encode())


def same_object(a, b):
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def case_info(r, disk):
    info = {"same_object_releases_" + disk + "_" + disk.swapcase():
            same_object(os.path.join(r, "releases", disk), os.path.join(r, "releases", disk.swapcase()))}
    if WIN:
        for d in (r, os.path.join(r, "releases"), os.path.join(r, ".staging")):
            if os.path.isdir(d):
                info["case_sensitive " + os.path.relpath(d, r)] = call(["fsutil", "file", "queryCaseSensitiveInfo", d],
                                                                       enc="oem")["out"].strip()
    return info


class Lock:
    """A read failure on CURRENT while the gate runs. Windows: a byte-range lock on byte 0 (as R2D-AUDIT-10 did).
    POSIX: mode 000 for a non-root user; root: not applicable (recorded)."""

    def __init__(self, path):
        self.path, self.fh, self.note, self.mode = path, None, "", None

    def __enter__(self):
        if WIN:
            import msvcrt
            self.fh = open(self.path, "r+b")
            msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
            self.note = "CURRENT byte 0 locked (msvcrt.LK_NBLCK)"
        elif IS_ROOT:
            self.note = "read failure not applicable (root: mode 000 has no effect)"
        else:
            self.mode = stat.S_IMODE(os.stat(self.path).st_mode)
            os.chmod(self.path, 0)
            self.note = "CURRENT mode 000"
        return self

    def __exit__(self, *exc):
        if self.fh is not None:
            import msvcrt
            self.fh.seek(0)
            msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
            self.fh.close()
        if self.mode is not None:
            os.chmod(self.path, self.mode)


def held_in(out):
    for line in out.splitlines():
        if line.startswith("RECOVER OUTCOME:") and "; held [" in line:
            return sorted(json.loads(line.split("; held ", 1)[1].split("]")[0].replace("'", '"') + "]"))
    return []


class Suite:
    def __init__(self, env, only):
        self.e, self.only, self.rows, self.log = env, only, [], []

    def want(self, cid):
        return not self.only or cid in self.only

    def record(self, cid, group, title, setup, expected, res, exit_code, state_ok, report_ok, observed, choice="",
               evidence=None):
        row = {"id": cid, "kind": "NEW", "group": group, "title": title, "setup": setup, "expected": expected,
               "platform": platform.platform(), "exit": exit_code, "state_ok": state_ok, "report_ok": report_ok,
               "result": res, "observed": observed, "decision_basis": choice}
        self.rows.append(row)
        if evidence is not None:
            with open(os.path.join(self.e.out, "evidence", cid + ".json"), "w", encoding="utf-8", newline="\n") as f:
                json.dump(evidence, f, ensure_ascii=False, indent=1, default=str)
                f.write("\n")
        self.log.append(f"{res:8} {cid} exit={exit_code} state_ok={state_ok} report_ok={report_ok} | {observed}")
        print(self.log[-1], flush=True)

    @staticmethod
    def allowed(r, chg, add, gone, extra_ok=()):
        """Only root management may appear (lock files, empty layout folders) and only `extra_ok` may change."""
        bad = []
        for k in add:
            top = k.split("/")[0]
            if top in (".gate.lock", ".gate.lock.owner") or (k in ROOT_MGMT):
                continue
            bad.append("added " + k)
        for k in chg:
            if k == "." or k in extra_ok:
                continue
            bad.append("changed " + k)
        bad += ["removed " + k for k in gone]
        return bad

    @staticmethod
    def payloads_kept(before, after):
        lost = []
        for k, v in before.items():
            if k.endswith("/payload") and after.get(k) != v:
                lost.append(k)
        return lost

    # ---------------------------------------------------------------- AUDIT-10 NTFS cases 1-8
    def ntfs_case(self, cid, title, disk, alias_staging, own_staging, policy, lock, healthy=False, diag=None,
                  expected_held=None, expected_exit=7, extra_checks=None, runs=1):
        if not self.want(cid):
            return
        e = self.e
        r = e.root(cid)
        u = e.release(r, disk)
        e.staging(r, alias_staging, own_staging)
        if healthy:
            v = e.release(r, L)
            with open(os.path.join(v, "CURRENT"), "wb") as f:
                f.write(b"bad")
        made = "made"
        if diag is not None:
            os.makedirs(os.path.join(r, "diagnostics"))
            dpath = os.path.join(r, "diagnostics", disk)
            if diag == "file":
                with open(dpath, "wb") as f:
                    f.write(b"block")
            else:
                tgt = os.path.join(r, "target")
                os.makedirs(tgt)
                with open(os.path.join(tgt, "marker"), "wb") as f:
                    f.write(b"keep")
                try:
                    if diag == "junction":
                        if not WIN:
                            raise OSError("junctions are a Windows feature")
                        import _winapi
                        _winapi.CreateJunction(tgt, dpath)
                    else:
                        os.symlink(tgt, dpath, target_is_directory=True)
                except OSError as x:
                    made = f"{type(x).__name__}: {x}"
        if made != "made":
            self.record(cid, "NTFS", title, f"diagnostics/{disk} {diag}", f"exit {expected_exit}", "NOT_RUN", "", "",
                        "", f"fixture cannot be made here: {made}", evidence={"fixture_error": made})
            return
        info = case_info(r, disk)
        expected_held = sorted(expected_held or [disk, disk.swapcase()])
        ev = {"info": info, "runs": []}
        all_ok, obs = True, []
        for n in range(runs):
            before = snap(r)
            if lock:
                with Lock(os.path.join(u, "CURRENT")) as lk:
                    cli = e.recover(r, policy)
                note = lk.note
            else:
                cli, note = e.recover(r, policy), "no lock"
            after = snap(r)
            chg, add, gone = diff(before, after)
            extra_ok = ("releases/" + L + "/CURRENT",) if healthy else ()
            bad = self.allowed(r, chg, add, gone, extra_ok)
            lost = self.payloads_kept(before, after)
            if healthy:
                restored = after.get("releases/" + L + "/CURRENT", [None] * 4)[3] == e.cur_sha
                if not restored:
                    bad.append("healthy label not restored to the approved CURRENT")
            held = held_in(cli["out"])
            out = cli["out"]
            rep = []
            if held != expected_held:
                rep.append(f"held {held} != {expected_held}")
            for lb in expected_held:
                if f"RECOVER HELD {lb}:" not in out:
                    rep.append(f"no RECOVER HELD line for {lb}")
                if f"moved abandoned staging {lb}." in out:
                    rep.append(f"staging of held {lb} reported moved")
                for line in out.splitlines():
                    if line.startswith(f"RECOVER CHANGES {lb}:"):
                        rep.append(f"a change line for held {lb}: {line[:120]}")
            if "NO_LABEL_FOLDER" in out and any(f"CHANGES {lb}:" in out for lb in expected_held):
                rep.append("NO_LABEL_FOLDER reported for a held label")
            if "the label has no folder under ROOT/releases" in out:
                rep.append("'no folder under ROOT/releases' line (alias of an existing folder)")
            if "STATE_NOT_CONFIRMED" in out:
                rep.append("STATE_NOT_CONFIRMED")
            if "Traceback" in cli["err"]:
                rep.append("traceback")
            if healthy and f"CURRENT changed and confirmed for ['{L}']" not in out:
                rep.append("healthy label restore not confirmed in the outcome")
            if extra_checks:
                rep += extra_checks(r, cli, n)
            ok = cli["exit"] == expected_exit and not bad and not lost and not rep
            all_ok = all_ok and ok
            obs.append(f"run{n + 1}: exit {cli['exit']}, held {held}, lock: {note}; state "
                       f"{'kept' if not bad and not lost else bad + lost}; report {'ok' if not rep else rep}")
            ev["runs"].append({"before": before, "after": after, "cli": cli, "lock": note, "changed": chg, "added": add,
                               "removed": gone, "bad": bad, "lost_payloads": lost, "report_problems": rep})
        lim = (not WIN and IS_ROOT and lock)
        res = "PASS" if all_ok else "FAIL"
        self.record(cid, "NTFS", title,
                    f"releases/{disk}" + (f" + releases/{L} CURRENT 'bad'" if healthy else "")
                    + f"; staging {alias_staging}, {own_staging}" + (f"; diagnostics/{disk} {diag}" if diag else "")
                    + ("; policy" if policy else "; no policy") + ("; CURRENT read failure" if lock else ""),
                    f"exit {expected_exit}; held {expected_held}; nothing of the set changes; staging kept"
                    + (f"; {L} restored and confirmed" if healthy else ""),
                    res, cli["exit"], not any(x["bad"] or x["lost_payloads"] for x in ev["runs"]),
                    not any(x["report_problems"] for x in ev["runs"]),
                    " | ".join(obs) + f" | same object: {[v for k, v in info.items() if k.startswith('same_object')]}"
                    + (" | read-failure part not applicable for root" if lim else ""),
                    "UD10-01 (equivalence scope), UD10-03 (exit 7 for a hold)", ev)

    def ntfs(self):
        e = self.e
        self.ntfs_case("N1", "x on disk, X.run alias staging, x CURRENT unreadable, no policy", "x", "X.run", "x.own",
                       False, True)
        self.ntfs_case("N2", "X on disk, x.run alias staging (reverse of N1)", "X", "x.run", "X.own", False, True)

        def n3_checks(r, cli, n):
            rep = []
            v_low, v_can = e.verify(r, L.lower()), e.verify(r, L)
            for check in (v_low, v_can):
                if check["exit"] != 7 or "V-COLLISION" not in check["out"] or "approval APPROVED" in check["out"]:
                    rep.append(f"verify did not refuse the collision: {check}")
            b = snap(r)
            bl = e.build(r, L)
            a2 = snap(r)
            ch = diff(b, a2)
            if bl["exit"] != 2 or "G-COLLISION" not in bl["out"]:
                rep.append(f"build of {L} on the colliding root: exit {bl['exit']}, no G-COLLISION")
            if any(ch):
                rep.append(f"build changed the root: {ch}")
            self._n3 = {"verify_lower": v_low, "verify_canonical": v_can, "build": bl, "build_changes": ch}
            return rep
        self._n3 = None
        self.ntfs_case("N3", "canonical data in a lower-case folder f-111-r1-g2, staging in both spellings, policy",
                       L.lower(), L + ".run", L.lower() + ".own", True, False, extra_checks=n3_checks)
        if self._n3:
            with open(os.path.join(e.out, "evidence", "N3_verify_build.json"), "w", encoding="utf-8", newline="\n") as f:
                json.dump(self._n3, f, ensure_ascii=False, indent=1)
            self.log.append(f"OBSERVED N3 verify {L.lower()} exit {self._n3['verify_lower']['exit']}; verify {L} exit "
                            f"{self._n3['verify_canonical']['exit']} (UD10-05 B: both spellings must fail with V-COLLISION)")
            print(self.log[-1])
        self.ntfs_case("N4", "registered folder F-111-R1-G2, lower-case alias staging, CURRENT unreadable, policy", L,
                       L.lower() + ".run", L + ".own", True, True)
        self.ntfs_case("N5", "registered / unregistered spellings, CURRENT unreadable, policy (as N4, AUDIT-10 case 5)",
                       L, L.lower() + ".run", L + ".own", True, True)
        self.ntfs_case("N5b", "registered folder and only an alias staging, no lock, policy (AUDIT-10 extra5b)", L,
                       L.lower() + ".run", L + ".own2", True, False)
        self.ntfs_case("N6", "collision set x/X next to a healthy label whose CURRENT is restored, policy", "x", "X.run",
                       "x.own", True, False, healthy=True)
        self.ntfs_case("N7", "case 7 file: diagnostics/x a regular file, collision x/X, healthy label, policy", "x",
                       "X.run", "x.own", True, False, healthy=True, diag="file")
        self.ntfs_case("N7j", "case 7 junction: diagnostics/x a junction, collision x/X, healthy label, policy", "x",
                       "X.run", "x.own", True, False, healthy=True, diag="junction")
        self.ntfs_case("N7s", "case 7 symlink: diagnostics/x a directory symlink, collision x/X, healthy label, policy",
                       "x", "X.run", "x.own", True, False, healthy=True, diag="symlink")
        self.ntfs_case("N8", "N1 on a new root, recover twice", "x", "X.run", "x.own", False, True, runs=2)
        self.ntfs_case("N8b", "N1 on a second new root, recover twice", "x", "X.run", "x.own", False, True, runs=2)

    # ---------------------------------------------------------------- FIX10 contract cases
    def simple(self, cid, group, title, setup_fn, run_fn, expected_exit, checks, expected, choice=""):
        if not self.want(cid):
            return
        r = self.e.root(cid)
        try:
            pre = setup_fn(r)
        except OSError as x:
            self.record(cid, group, title, "", expected, "NOT_RUN", "", "", "", f"fixture cannot be made here: {x}")
            return
        if pre == "NOT_RUN" or (isinstance(pre, tuple) and pre[0] == "NOT_RUN"):
            self.record(cid, group, title, "", expected, "NOT_RUN", "", "", "", pre[1] if isinstance(pre, tuple) else "")
            return
        before = snap(r)
        cli = run_fn(r)
        after = snap(r)
        chg, add, gone = diff(before, after)
        state_bad, rep, obs, lim = checks(r, before, after, (chg, add, gone), cli)
        if "Traceback" in cli["err"]:
            rep = rep + ["traceback"]
        ok = cli["exit"] == expected_exit and not state_bad and not rep
        # a fixture condition that could not be established here (root ignores permission bits) is LIMITED whatever
        # the outcome: the case did not test what it names
        res = "LIMITED" if lim else ("PASS" if ok else "FAIL")
        self.record(cid, group, title, pre if isinstance(pre, str) else "", expected, res, cli["exit"], not state_bad,
                    not rep, f"{obs}; state {'ok' if not state_bad else state_bad}; report {'ok' if not rep else rep}"
                    + (f"; {lim}" if lim else ""), choice,
                    {"before": before, "after": after, "cli": cli, "changed": chg, "added": add, "removed": gone})

    def fix10(self):
        e = self.e

        def moved_checks(owner):
            def chk(r, before, after, d, cli):
                chg, add, gone = d
                bad, rep = [], []
                src = f".staging/{owner}.run/payload"
                dst = f".failed/{owner}.run.abandoned/payload"
                if before.get(src) is None or after.get(dst) is None or before[src][1:4] != after[dst][1:4]:
                    bad.append("payload not moved with its identity and bytes")
                if f"RECOVER CHANGES {owner}: " not in cli["out"] or f"staging removed ['{owner}.run']" not in cli["out"]:
                    rep.append("the move is not in RECOVER CHANGES")
                if "RECOVER CHANGES: none" in cli["out"]:
                    rep.append("'RECOVER CHANGES: none' although staging moved")
                return bad, rep, f"exit {cli['exit']}", ""
            return chk

        def stg(owner, releases=False):
            def s(r):
                if releases:
                    os.makedirs(os.path.join(r, "releases"))
                e.staging(r, owner + ".run")
                return f"{'empty releases' if releases else 'no releases folder'}; staging {owner}.run"
            return s
        self.simple("F03-missing", "F03", "no ROOT/releases, dead staging x.run, policy (AUDIT-10 control_missing)",
                    stg("x"), lambda r: e.recover(r), 0, moved_checks("x"), "exit 0; staging moved; the move listed in RECOVER CHANGES")
        self.simple("F03-registered", "F03", f"no ROOT/releases, dead staging {L}.run, policy (control_registered)",
                    stg(L), lambda r: e.recover(r), 0, moved_checks(L), "exit 0; staging moved; the move listed")
        self.simple("F03-empty", "F03", "empty ROOT/releases, dead staging x.run (control_empty, already right in 3.3)",
                    stg("x", True), lambda r: e.recover(r), 0, moved_checks("x"), "exit 0; staging moved; the move listed")

        def unchanged(expected_text):
            def chk(r, before, after, d, cli):
                chg, add, gone = d
                bad = [x for x in (chg + add + gone)]
                rep = [] if all(t in cli["out"] for t in expected_text) else [f"missing {expected_text}"]
                return bad, rep, f"exit {cli['exit']}; root unchanged: {not bad}", ""
            return chk

        def b_setup(kind_):
            def s(r):
                if kind_ == "release":
                    e.release(r, L.lower())
                    return f"releases/{L.lower()} (canonical data, other spelling)"
                if kind_ == "staging":
                    e.staging(r, L.lower() + ".run")
                    return f"staging {L.lower()}.run only"
                os.makedirs(os.path.join(r, "diagnostics", L.lower()))
                return f"diagnostics/{L.lower()} only"
            return s
        self.simple("B-release", "BUILD", f"build {L} with releases/{L.lower()} present", b_setup("release"),
                    lambda r: e.build(r), 2, unchanged(["G-COLLISION", "nothing written"]),
                    "exit 2 G-COLLISION; nothing written under ROOT", "UD10-04 (build exit for a hold)")
        self.simple("B-staging", "BUILD", f"build {L} with staging {L.lower()}.run present", b_setup("staging"),
                    lambda r: e.build(r), 2, unchanged(["G-COLLISION"]), "exit 2 G-COLLISION; nothing written",
                    "UD10-02 (staging owners take part), UD10-04")
        self.simple("B-diagnostics", "BUILD", f"build {L} with diagnostics/{L.lower()} present", b_setup("diag"),
                    lambda r: e.build(r), 2, unchanged(["G-COLLISION"]), "exit 2 G-COLLISION; nothing written",
                    "UD10-02 (diagnostics entries take part), UD10-04")
        self.simple("B-diagnostic-mode", "BUILD", f"build --diagnostic {L} with releases/{L.lower()} present",
                    b_setup("release"), lambda r: e.build(r, diagnostic=True), 2, unchanged(["G-COLLISION"]),
                    "exit 2 G-COLLISION; nothing written", "UD10-04")

        def build_ok(r, before, after, d, cli):
            rel = os.path.join(r, "releases", L)
            same = sorted(os.listdir(rel)) == sorted(os.listdir(e.src)) and all(
                sha(os.path.join(rel, n)) == sha(os.path.join(e.src, n)) for n in os.listdir(e.src)
                if os.path.isfile(os.path.join(e.src, n)))
            vs = [sha(os.path.join(rel, v, n)) == sha(os.path.join(e.src, v, n)) for v in os.listdir(e.src)
                  if os.path.isdir(os.path.join(e.src, v)) for n in os.listdir(os.path.join(e.src, v))]
            return ([] if same and all(vs) else ["the new release differs from the package release"]), [], \
                f"exit {cli['exit']}; release files equal the package release: {same and all(vs)}", ""
        self.simple("B-control", "BUILD", "build on an empty root (no collision): published as before",
                    lambda r: "empty root", lambda r: e.build(r), 0, build_ok, "exit 0; release == package release")

        def healthy(r):
            shutil.copytree(os.path.join(e.pkg, "release"), r, dirs_exist_ok=True)
            for n in (".gate.lock", ".gate.lock.owner"):
                if os.path.exists(os.path.join(r, n)):
                    os.remove(os.path.join(r, n))
            return "copy of the package release root"

        def no_hold(r, before, after, d, cli):
            rep = ["a hold on a healthy root"] if "HELD" in cli["out"] else []
            chg, add, gone = d
            bad = self.allowed(r, chg, add, gone)
            return bad, rep, f"exit {cli['exit']}; {cli['out'].splitlines()[-1][:100] if cli['out'] else ''}", ""
        self.simple("H-control", "CONTROL", "recover --policy on a copy of the package release (no collision)",
                    healthy, lambda r: e.recover(r), 0, no_hold, "exit 0; no hold; nothing changes")

        def nonlabel(r):
            e.staging(r, "-x.run")
            return "staging -x.run (owner -x is not a valid label name)"

        def nonlabel_chk(r, before, after, d, cli):
            ok = after.get(".failed/-x.run.abandoned/payload", [None] * 4)[1:4] == before[".staging/-x.run/payload"][1:4]
            return ([] if ok else ["not moved"]), (["a hold"] if "HELD" in cli["out"] else []), f"exit {cli['exit']}", ""
        self.simple("NL-control", "CONTROL", "staging of an invalid label name is root management (moved, no hold)",
                    nonlabel, lambda r: e.recover(r), 0, nonlabel_chk, "exit 0; moved; no hold")

        def two_real(r):
            e.release(r, "x")
            try:
                os.makedirs(os.path.join(r, "releases", "X"))
            except FileExistsError:
                return ("NOT_RUN", "case-insensitive volume: releases/x and releases/X are one folder")
            e.staging(r, "X.run")
            return "two distinct folders releases/x and releases/X (case-sensitive volume), staging X.run"

        def two_chk(r, before, after, d, cli):
            chg, add, gone = d
            held = held_in(cli["out"])
            return self.allowed(r, chg, add, gone), ([] if held == ["X", "x"] else [f"held {held}"]), \
                f"exit {cli['exit']}; held {held}", ""
        self.simple("CS-distinct", "SCOPE", "case-sensitive volume: two real folders x and X (normalisation collision)",
                    two_real, lambda r: e.recover(r), 7, two_chk,
                    "exit 7; held [X, x] (the normalisation rule also holds two lawful names; UD10-01 impact)",
                    "UD10-01 (equivalence scope)")

        # AUDIT-10 acl review (UD09-03): a plain directory whose listing is denied does not stop recovery; with no
        # ROOT/releases the move of the staging must be reported (D10-F03)
        def acl_setup(r):
            d = os.path.join(r, "diagnostics", "x")
            os.makedirs(d)
            e.staging(r, "x.run")
            if WIN:
                user = subprocess.check_output(["whoami"]).decode().strip()
                c = call(["icacls", d, "/deny", user + ":(RD,WD,AD)"])
                if c["exit"]:
                    return ("NOT_RUN", "icacls failed: " + c["out"] + c["err"])
                self._acl2 = (d, user)
                return "diagnostics/x denies list/write to this user (icacls (RD,WD,AD)); staging x.run; no releases"
            os.chmod(d, 0)
            self._acl2 = (d, None)
            return "diagnostics/x mode 000; staging x.run; no releases"

        def acl_run(r):
            d, user = self._acl2
            try:
                os.listdir(d)
                self._acl2_list = "listable"
            except OSError as x:
                self._acl2_list = type(x).__name__
            try:
                return e.recover(r)
            finally:
                if user:
                    call(["icacls", d, "/remove:d", user])
                else:
                    os.chmod(d, 0o700)

        def acl_chk(r, before, after, d, cli):
            bad, rep, obs, _ = moved_checks("x")(r, before, after, d, cli)
            if "HELD" in cli["out"]:
                rep.append("a hold")
            lim = "" if self._acl2_list != "listable" else "the listing was not denied here (root or ACL not effective)"
            return bad, rep, f"{obs}; listing of diagnostics/x: {self._acl2_list}", lim
        self._acl2, self._acl2_list = (None, None), ""
        self.simple("ACL-diag", "UD09-03", "diagnostics/x a plain folder whose listing is denied, dead staging x.run, no "
                    "releases (AUDIT-10 acl review)", acl_setup, acl_run, 0, acl_chk,
                    "exit 0; staging moved (a plain folder's permissions do not stop it); the move listed",
                    "UD09-03 A (path rule by path kind)")

        # FIX10-04 (D09-O01): a diagnostic build whose report cannot be written
        def o01_setup(r):
            d = os.path.join(r, "diagnostics", L)
            os.makedirs(d)
            if WIN:
                user = subprocess.check_output(["whoami"]).decode().strip()
                c = call(["icacls", d, "/deny", user + ":(CI)(WD)"])
                if c["exit"]:
                    return ("NOT_RUN", "icacls failed: " + c["out"] + c["err"])
                self._acl = (d, user)
                return f"diagnostics/{L} denies write-data to this user (icacls (CI)(WD))"
            os.chmod(d, 0o500)
            self._acl = (d, None)
            return f"diagnostics/{L} mode 500"

        def o01_run(r):
            try:
                return e.build(r, diagnostic=True)
            finally:
                d, user = self._acl
                if user:
                    call(["icacls", d, "/remove:d", user])
                else:
                    os.chmod(d, 0o700)

        def o01_chk(r, before, after, d, cli):
            chg, add, gone = d
            rel = [k for k in chg + add + gone if k.startswith("releases/") and k != "releases"]
            bad = ["release state changed: " + str(rel)] if rel else []
            rep = []
            if "DIAGNOSTIC_NOT_WRITTEN" not in cli["out"]:
                rep.append("no DIAGNOSTIC_NOT_WRITTEN")
            lim = "root: mode 500 has no effect" if IS_ROOT else ""
            return bad, rep, f"exit {cli['exit']}; {[l for l in cli['out'].splitlines() if 'DIAGNOSTIC' in l][:1]}", lim
        self._acl = (None, None)
        self.simple("O01", "D09-O01", "build --diagnostic cannot write its report", o01_setup, o01_run, 6, o01_chk,
                    "exit 6 DIAGNOSTIC_NOT_WRITTEN; no traceback; release state unchanged",
                    "existing contract: exit 6 = write failure with CURRENT not changed")

    def write(self):
        with open(os.path.join(self.e.out, "tests", "FIX10_TESTS.csv"), "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(self.rows[0]), lineterminator="\n")
            w.writeheader()
            w.writerows(self.rows)
        counts = {}
        for r in self.rows:
            counts[r["result"]] = counts.get(r["result"], 0) + 1
        self.log.append("SUMMARY " + json.dumps(counts, sort_keys=True) + f" ({len(self.rows)} cases; "
                        f"{platform.platform()}; python {platform.python_version()}; root {IS_ROOT})")
        with open(os.path.join(self.e.out, "logs", "gate_tests_dplus10.log"), "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(self.log) + "\n")
        print(self.log[-1])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pkg", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    s = Suite(Env(a.pkg, a.work, a.out), set(x for x in a.only.split(",") if x))
    s.ntfs()
    s.fix10()
    if not s.rows:
        print("NOT_RUN: no matching cases", file=sys.stderr)
        return 1
    s.write()
    observed = {r["id"] for r in s.rows}
    complete = not s.only or s.only == observed
    return 0 if complete and all(r["result"] == "PASS" for r in s.rows) else 1


if __name__ == "__main__":
    sys.exit(main())
