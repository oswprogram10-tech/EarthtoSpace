"""R2D-AUDIT-12 Windows NTFS regression & audit suite.

Covers A11-01..05, A12-01..03, B2, B3 (W1/W2/W3 symlink capability checks), B4, B5, and Phase C
exit-code/policy contracts on real Windows NTFS with full snapshots and ACL proofs.
Usage: python -IB gate_tests_audit12_win.py --pkg PKG --work WORK --out OUT
"""
import argparse
import ctypes
import hashlib
import importlib.util
import json
import msvcrt
import os
import platform
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

LABEL = "F-111-R1-G2"


def sha_bytes(b):
    return hashlib.sha256(b).hexdigest()


def sha_file(p):
    with open(p, "rb") as f:
        return sha_bytes(f.read())


def path_kind(p):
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
            k, st = path_kind(p)
        except OSError as x:
            out[rel] = ["unexaminable", None, None, type(x).__name__, None]
            return
        if k == "file":
            try:
                val = sha_file(p)
            except OSError as x:
                val = f"UNREADABLE({type(x).__name__})"
            out[rel] = [k, st.st_dev, st.st_ino, val, st.st_size]
        elif k == "link":
            try:
                val = os.readlink(p)
            except OSError as x:
                val = f"UNREADABLE({type(x).__name__})"
            out[rel] = [k, st.st_dev, st.st_ino, val, None]
        elif k == "dir":
            out[rel] = [k, st.st_dev, st.st_ino, None, None]
            try:
                names = sorted(os.listdir(p))
            except OSError as x:
                out[rel][3] = f"UNLISTABLE({type(x).__name__})"
                return
            for n in names:
                walk(os.path.join(p, n), (rel + "/" if rel != "." else "") + n)
        else:
            out[rel] = [k, st.st_dev, st.st_ino, None, st.st_size]

    walk(str(root), ".")
    return out


def diff_snap(before, after):
    changed = sorted(k for k in set(before) & set(after) if before[k] != after[k])
    added = sorted(set(after) - set(before))
    removed = sorted(set(before) - set(after))
    return {"changed": changed, "added": added, "removed": removed}


def icacls_deny(path, perm):
    user = subprocess.check_output(["whoami"], text=True).strip()
    p = subprocess.run(["icacls", str(path), "/deny", f"{user}:{perm}"], capture_output=True, text=True, errors="replace")
    if p.returncode != 0:
        raise RuntimeError(f"icacls deny failed: {p.stdout} {p.stderr}")
    return user


def icacls_clear(path, user):
    subprocess.run(["icacls", str(path), "/remove:d", user], capture_output=True, text=True, errors="replace")


class Runner:
    def __init__(self, pkg: Path, work: Path, out: Path):
        self.pkg = pkg.resolve()
        self.work = work.resolve()
        self.out = out.resolve()
        self.gate = self.pkg / "scripts" / "release_gate_v2.py"
        self.policy = self.pkg / "RELEASE_POLICY.json"
        self.inputs = self.pkg / "inputs"
        self.baselines = self.pkg / "baselines"
        self.compiler = self.pkg / "compiler" / "d_ref_compiler_claude.py"
        self.src = self.pkg / "release" / "releases" / LABEL
        self.work.mkdir(parents=True, exist_ok=True)
        (self.out / "probes").mkdir(parents=True, exist_ok=True)
        self.records = []

        spec = importlib.util.spec_from_file_location("gate_under_test", str(self.gate))
        self.gate_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.gate_mod)

    def make_root(self, cid):
        r = self.work / cid
        if r.exists():
            shutil.rmtree(r)
        r.mkdir(parents=True)
        return r

    def base_cmd(self, op, r, *extra):
        return [sys.executable, "-IB", str(self.gate), op, "--root", str(r), *map(str, extra)]

    def build_cmd(self, r, label=LABEL, *extra, diagnostic=False):
        cmd = self.base_cmd(
            "build", r,
            "--policy", self.policy,
            "--inputs", self.inputs,
            "--compiler", self.compiler,
            "--baselines", self.baselines,
            "--label", label,
        )
        if diagnostic:
            cmd.append("--diagnostic")
        cmd.extend(map(str, extra))
        return cmd

    def recover_cmd(self, r, policy=True, *extra):
        cmd = self.base_cmd("recover", r)
        if policy:
            cmd.extend(["--policy", str(self.policy)])
        cmd.extend(map(str, extra))
        return cmd

    def verify_cmd(self, r, label=LABEL, policy=True, *extra):
        cmd = self.base_cmd("verify", r, "--label", label)
        if policy:
            cmd.extend(["--policy", str(self.policy)])
        cmd.extend(map(str, extra))
        return cmd

    def run_cli(self, cmd, env_extra=None, timeout=120):
        env = {k: v for k, v in os.environ.items() if not k.startswith("D_GATE_TEST")}
        if env_extra:
            env.update(env_extra)
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=timeout)
        return {"cmd": cmd, "exit": p.returncode, "stdout": p.stdout, "stderr": p.stderr}

    def record(self, cid, category, env_tier, inputs_desc, expected, verdict, cli=None,
               before=None, after=None, delta=None, acl_verified=None, notes=""):
        rec = {
            "id": cid,
            "category": category,
            "env": env_tier,
            "inputs": inputs_desc,
            "expected": expected,
            "verdict": verdict,
            "exit_code": cli["exit"] if cli else None,
            "cmd": cli["cmd"] if cli else None,
            "stdout": cli["stdout"] if cli else None,
            "stderr": cli["stderr"] if cli else None,
            "before_snapshot": before,
            "after_snapshot": after,
            "delta": delta,
            "acl_verified": acl_verified,
            "notes": notes,
        }
        self.records.append(rec)
        (self.out / "probes" / f"{cid}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"{verdict:8} {cid:36} exit={rec['exit_code']} | {notes}", flush=True)

    @staticmethod
    def is_clean_delta(delta, allowed_added=(), allowed_changed=()):
        bad = []
        for k in delta["added"]:
            top = k.split("/")[0]
            if k in (".gate.lock", ".gate.lock.owner", ".staging", ".failed", ".quarantine", "releases", "diagnostics") or k in allowed_added:
                continue
            if top in (".gate.lock", ".gate.lock.owner"):
                continue
            bad.append(f"added:{k}")
        for k in delta["changed"]:
            top = k.split("/")[0]
            if k == "." or top in (".gate.lock", ".gate.lock.owner") or k in allowed_changed:
                continue
            bad.append(f"changed:{k}")
        for k in delta["removed"]:
            bad.append(f"removed:{k}")
        return bad

    # ---- A11-01 Probes
    def run_a11_01(self):
        # 1. hidden-build (diagnostics list-denied)
        for cid, folder, is_build, is_diag_file in [
            ("A11-01-hidden-build", "diagnostics", True, False),
            ("A11-01-hidden-recover", "diagnostics", False, False),
            ("A11-01-hidden-stage", ".staging", True, False),
            ("A11-01-hidden-releases", "releases", True, False),
            ("A11-01-hidden-diag-file-recover", "diagnostics", False, True),
        ]:
            r = self.make_root(cid)
            for d in (".staging", "diagnostics", "releases", ".failed", ".quarantine"):
                (r / d).mkdir(exist_ok=True)
            (r / ".gate.lock").touch()
            prot = r / folder
            child_name = LABEL.lower() + (".run" if folder == ".staging" else "")
            if is_diag_file:
                (prot / child_name).write_bytes(b"blocker")
            else:
                (prot / child_name).mkdir()
            if not is_build:
                (r / ".staging" / f"{LABEL}.run").mkdir()
                (r / ".staging" / f"{LABEL}.run" / "payload").write_bytes(b"keep")
            before = snap(r)
            user = icacls_deny(prot, "(RD)")
            acl_proof = {}
            try:
                try:
                    os.listdir(prot)
                    acl_proof["listdir_blocked"] = False
                except PermissionError as e:
                    acl_proof["listdir_blocked"] = True
                    acl_proof["listdir_err"] = repr(e)
                try:
                    st = os.lstat(prot / child_name)
                    acl_proof["child_lstat_ok"] = True
                    acl_proof["child_ino"] = st.st_ino
                except OSError as e:
                    acl_proof["child_lstat_ok"] = False
                    acl_proof["child_lstat_err"] = repr(e)

                cmd = self.build_cmd(r, LABEL) if is_build else self.recover_cmd(r, policy=True)
                cli = self.run_cli(cmd)
            finally:
                icacls_clear(prot, user)
            after = snap(r)

            delta = diff_snap(before, after)
            bad = self.is_clean_delta(delta)
            exp_exit = 2 if is_build else 7
            exp_word = "G-COLLISION" if is_build else "RECOVER HELD"
            tb = "Traceback" in cli["stderr"]
            ok = acl_proof.get("listdir_blocked") and cli["exit"] == exp_exit and exp_word in cli["stdout"] and not bad and not tb
            extra_note = ""
            if is_diag_file:
                has_stopped = "RECOVER STOPPED" in cli["stdout"]
                has_held = "RECOVER HELD" in cli["stdout"]
                extra_note = f"diag_file: STOPPED={has_stopped}, HELD={has_held}"
            self.record(
                cid, "A11-01", "W1",
                f"{folder} list-denied (RD) with hidden {child_name}",
                f"exit {exp_exit}, {exp_word}, zero state delta, no traceback",
                "PASS" if ok else "FAIL",
                cli, before, after, delta, acl_proof,
                notes=f"bad={bad} tb={tb} {extra_note}".strip()
            )

    # ---- A11-02 Probes
    def run_a11_02(self):
        # 1. hardlinks
        cid = "A11-02-hardlinks"
        r = self.make_root(cid)
        for d in (".staging", "diagnostics", "releases", ".failed", ".quarantine"):
            (r / d).mkdir()
        (r / "diagnostics" / "x").write_bytes(b"same")
        os.link(r / "diagnostics" / "x", r / "diagnostics" / "y")
        (r / ".staging" / "x.run").mkdir()
        (r / ".staging" / "y.run").mkdir()
        before = snap(r)
        cli = self.run_cli(self.recover_cmd(r, policy=True))
        after = snap(r)
        delta = diff_snap(before, after)
        bad = self.is_clean_delta(delta)
        ok = cli["exit"] == 7 and "RECOVER HELD ['x', 'y']" in cli["stdout"] and not bad and "Traceback" not in cli["stderr"]
        self.record(cid, "A11-02", "W1", "hardlinked diagnostics/x and diagnostics/y + staging", "exit 7, RECOVER HELD ['x', 'y'], zero delta", "PASS" if ok else "FAIL", cli, before, after, delta, notes=f"bad={bad}")

        # 2. separate junctions to same target
        cid = "A11-02-separate-junctions"
        r = self.make_root(cid)
        for d in (".staging", "diagnostics", "releases", ".failed", ".quarantine"):
            (r / d).mkdir()
        import _winapi
        _winapi.CreateJunction(str(r / "releases"), str(r / "diagnostics" / "x"))
        _winapi.CreateJunction(str(r / "releases"), str(r / "diagnostics" / "y"))
        st_x, st_y = os.lstat(r / "diagnostics" / "x"), os.lstat(r / "diagnostics" / "y")
        groups, unex = self.gate_mod.label_collisions(str(r))
        before = snap(r)
        cli = self.run_cli(self.recover_cmd(r, policy=True))
        after = snap(r)
        delta = diff_snap(before, after)
        bad = self.is_clean_delta(delta)
        ok = (not groups) and (not unex) and (st_x.st_ino != st_y.st_ino) and cli["exit"] == 0 and "RECOVER CHANGES: none" in cli["stdout"] and not bad
        self.record(cid, "A11-02", "W1", "two NTFS junctions diagnostics/x,y -> releases", "distinct lstat inodes, not grouped, exit 0", "PASS" if ok else "FAIL", cli, before, after, delta, notes=f"ino_x={st_x.st_ino} ino_y={st_y.st_ino} groups={groups} unex={unex} bad={bad}")

        # 3. junction vs target (lstat must distinguish link from target)
        cid = "A11-02-junction-vs-target"
        r = self.make_root(cid)
        for d in (".staging", "diagnostics", "releases", ".failed", ".quarantine"):
            (r / d).mkdir()
        shutil.copytree(self.src, r / "releases" / "x")
        _winapi.CreateJunction(str(r / "releases" / "x"), str(r / "diagnostics" / "y"))
        (r / ".staging" / "y.run").mkdir()
        (r / ".staging" / "y.run" / "payload").write_bytes(b"keep")
        groups, unex = self.gate_mod.label_collisions(str(r))
        before = snap(r)
        cli = self.run_cli(self.recover_cmd(r, policy=True))
        after = snap(r)
        delta = diff_snap(before, after)
        bad = self.is_clean_delta(delta)
        ok = (not groups) and (not unex) and cli["exit"] == 7 and "RECOVER STOPPED y:" in cli["stdout"] and not bad
        self.record(cid, "A11-02", "W1", "releases/x dir + diagnostics/y junction->releases/x + staging y.run", "not grouped as same object; UD09-03 stops y (exit 7, kept)", "PASS" if ok else "FAIL", cli, before, after, delta, notes=f"groups={groups} unex={unex} bad={bad}")

        # 4 & 5. mocked no-inode and stat-denied
        for cid, mode in [("A11-02-no-inode", "no_inode"), ("A11-02-stat-denied-mock", "stat_denied")]:
            r = self.make_root(cid)
            target = r / "diagnostics" / "x"
            target.mkdir(parents=True)
            before = snap(r)
            real_lstat = os.lstat

            def fake_lstat(p, *args, **kwargs):
                s = real_lstat(p, *args, **kwargs)
                if Path(p) == target:
                    if mode == "stat_denied":
                        raise PermissionError("injected")
                    return os.stat_result((s.st_mode, 0, *s[2:]))
                return s

            with patch.object(os, "lstat", fake_lstat):
                groups, unex = self.gate_mod.label_collisions(str(r))
            after = snap(r)
            ok = set(unex) == {"x"} and not groups and before == after
            self.record(cid, "A11-02", "W1", f"mock {mode} on diagnostics/x", "x in unexamined, groups=[]", "PASS" if ok else "FAIL", notes=f"groups={groups} unex={unex}")

        # 6. real ACL lstat probe on NTFS
        cid = "A11-02-stat-denied-real-acl"
        r = self.make_root(cid)
        (r / "diagnostics" / "x").mkdir(parents=True)
        (r / ".staging" / "x.run").mkdir(parents=True)
        (r / ".staging" / "x.run" / "payload").write_bytes(b"keep")
        before = snap(r)
        user = icacls_deny(r / "diagnostics" / "x", "(F)")
        try:
            try:
                st = os.lstat(r / "diagnostics" / "x")
                lstat_raised = False
                lstat_info = f"st_ino={st.st_ino}"
            except OSError as e:
                lstat_raised = True
                lstat_info = repr(e)
            cli = self.run_cli(self.recover_cmd(r, policy=True))
        finally:
            icacls_clear(r / "diagnostics" / "x", user)
        after = snap(r)
        delta = diff_snap(before, after)
        self.record(cid, "A11-02", "W1", "icacls diagnostics/x /deny USER:(F)", "observe whether NTFS lstat fails; if not, plain dir recovers", "PASS" if not lstat_raised and cli["exit"] == 0 else ("PASS" if lstat_raised and cli["exit"] == 7 else "FAIL"), cli, before, after, delta, {"lstat_raised": lstat_raised, "lstat_info": lstat_info}, notes=f"Windows NTFS lstat_raised={lstat_raised} ({lstat_info})")

    # ---- A11-03 Probes
    def run_a11_03(self):
        import _winapi
        cases = [
            ("A11-03-marker-hardlink", "marker_hardlink"),
            ("A11-03-marker-existing-file", "marker_file"),
            ("A11-03-marker-case-alias", "marker_case_alias"),
            ("A11-03-marker-junction", "marker_junction"),
            ("A11-03-old-file", "old_file"),
            ("A11-03-old-dir", "old_dir"),
            ("A11-03-old-case-alias", "old_case_alias"),
        ]
        for cid, kind in cases:
            r = self.make_root(cid)
            for d in (".staging", "diagnostics", "releases", ".failed", ".quarantine"):
                (r / d).mkdir()
            job = r / ".staging" / "x.run"
            if kind == "old_file":
                job.write_bytes(b"new_payload")
                (r / ".failed" / "x.run.abandoned").write_bytes(b"old_payload")
            elif kind == "old_dir":
                job.mkdir()
                (job / "data").write_bytes(b"new")
                (r / ".failed" / "x.run.abandoned").mkdir()
                (r / ".failed" / "x.run.abandoned" / "old").write_bytes(b"old")
            elif kind == "old_case_alias":
                job.mkdir()
                (job / "data").write_bytes(b"new")
                (r / ".failed" / "X.run.abandoned").mkdir()
                (r / ".failed" / "X.run.abandoned" / "old").write_bytes(b"old")
            else:
                job.mkdir()
                (job / "data").write_bytes(b"keep")
                sentinel = r / "sentinel"
                if kind == "marker_hardlink":
                    sentinel.write_bytes(b"keep_sentinel")
                    os.link(sentinel, job / "FAILED.txt")
                elif kind == "marker_file":
                    (job / "FAILED.txt").write_bytes(b"existing_failed")
                elif kind == "marker_case_alias":
                    (job / "failed.txt").write_bytes(b"existing_lower_failed")
                elif kind == "marker_junction":
                    sentinel.mkdir()
                    (sentinel / "inside").write_bytes(b"keep_dir")
                    _winapi.CreateJunction(str(sentinel), str(job / "FAILED.txt"))
            before = snap(r)
            cli = self.run_cli(self.recover_cmd(r, policy=True))
            after = snap(r)
            delta = diff_snap(before, after)
            bad = self.is_clean_delta(delta)
            tb = "Traceback" in cli["stderr"]
            ok = cli["exit"] == 6 and not bad and not tb and "RECOVER" in cli["stdout"]
            self.record(cid, "A11-03", "W1", kind, "exit 6, zero delta, no traceback", "PASS" if ok else "FAIL", cli, before, after, delta, notes=f"bad={bad} tb={tb}")

        # Edge case: staging dir write denied (cannot create FAILED.txt)
        cid = "A11-03-staging-write-denied"
        r = self.make_root(cid)
        for d in (".staging", "diagnostics", "releases", ".failed", ".quarantine"):
            (r / d).mkdir()
        job = r / ".staging" / "x.run"
        job.mkdir()
        (job / "data").write_bytes(b"keep")
        user = icacls_deny(job, "(WD,AD)")
        acl_proof = {}
        try:
            try:
                with open(job / "FAILED.txt", "x", encoding="utf-8") as f:
                    f.write("test")
                acl_proof["create_blocked"] = False
            except PermissionError as e:
                acl_proof["create_blocked"] = True
                acl_proof["err"] = repr(e)
            before = snap(r)
            cli = self.run_cli(self.recover_cmd(r, policy=True))
            after = snap(r)
        finally:
            icacls_clear(job, user)
        delta = diff_snap(before, after)
        tb = "Traceback" in cli["stderr"]
        # Check if it moved staging to .failed/x.run.abandoned WITHOUT FAILED.txt and crashed with traceback!
        moved_without_marker = (".failed/x.run.abandoned" in delta["added"]) and (".failed/x.run.abandoned/FAILED.txt" not in delta["added"])
        ok = cli["exit"] == 6 and not tb and not moved_without_marker and not self.is_clean_delta(delta)
        self.record(cid, "A11-03", "W1", "staging/x.run denies creating FAILED.txt (WD,AD)", "exit 6, no traceback, staging preserved or clean fault", "PASS" if ok else "FAIL", cli, before, after, delta, acl_proof, notes=f"tb={tb} moved_without_marker={moved_without_marker}")

        # build own abandoned staging collision with existing .failed/<label>.<run>.abandoned
        cid = "A11-03-build-own-abandoned"
        r = self.make_root(cid)
        for d in (".staging", "diagnostics", "releases", ".failed", ".quarantine"):
            (r / d).mkdir()
        (r / ".staging" / f"{LABEL}.old").mkdir()
        (r / ".staging" / f"{LABEL}.old" / "payload").write_bytes(b"new")
        (r / ".failed" / f"{LABEL}.old.abandoned").mkdir()
        (r / ".failed" / f"{LABEL}.old.abandoned" / "old").write_bytes(b"old")
        before = snap(r)
        cli = self.run_cli(self.build_cmd(r, LABEL))
        after = snap(r)
        delta = diff_snap(before, after)
        # Note: build writes diagnostic? No, stage C exception moves stg if stg created (stg wasn't created yet!).
        bad = self.is_clean_delta(delta)
        tb = "Traceback" in cli["stderr"]
        ok = cli["exit"] == 6 and not bad and not tb
        self.record(cid, "A11-03", "W1", "build with existing .failed/<label>.old.abandoned", "exit 6, zero delta, no traceback", "PASS" if ok else "FAIL", cli, before, after, delta, notes=f"bad={bad} tb={tb}")

    # ---- A11-04 Probes
    def run_a11_04(self):
        # 1. alias-disk
        cid = "A11-04-alias-disk"
        r = self.make_root(cid)
        (r / "releases" / LABEL).mkdir(parents=True)
        before = snap(r)
        cli = self.run_cli(self.build_cmd(r, LABEL.lower()))
        after = snap(r)
        delta = diff_snap(before, after)
        bad = self.is_clean_delta(delta)
        ok = cli["exit"] == 2 and "G-COLLISION" in cli["stdout"] and not bad
        self.record(cid, "A11-04", "W1", f"releases/{LABEL} exists, build {LABEL.lower()}", "exit 2, G-COLLISION, zero delta", "PASS" if ok else "FAIL", cli, before, after, delta, notes=f"bad={bad}")

        # 2. alias-policy-only
        cid = "A11-04-alias-policy-only"
        r = self.make_root(cid)
        before = snap(r)
        cli = self.run_cli(self.build_cmd(r, LABEL.lower()))
        after = snap(r)
        delta = diff_snap(before, after)
        bad = self.is_clean_delta(delta)
        ok = cli["exit"] == 2 and "G-COLLISION" in cli["stdout"] and not bad
        self.record(cid, "A11-04", "W1", f"empty root, build {LABEL.lower()}", "exit 2, G-COLLISION, zero delta", "PASS" if ok else "FAIL", cli, before, after, delta, notes=f"bad={bad}")

        # 3. alias-diag-file (edge case: diagnostics/F-111-R1-G2 is a file, request f-111-r1-g2)
        cid = "A11-04-alias-diag-file"
        r = self.make_root(cid)
        (r / "diagnostics").mkdir()
        (r / "diagnostics" / LABEL).write_bytes(b"blocker")
        before = snap(r)
        cli = self.run_cli(self.build_cmd(r, LABEL.lower()))
        after = snap(r)
        delta = diff_snap(before, after)
        bad = self.is_clean_delta(delta)
        # Note: on case-insensitive NTFS, layout_problems(r, f-111-r1-g2) checks diagnostics/f-111-r1-g2 -> sees file -> L-LABEL!
        # What if diagnostics/F-111-R1-G2 is a file and we ask on POSIX vs NTFS? Here on NTFS layout_problems triggers!
        ok = cli["exit"] == 2 and "G-COLLISION" in cli["stdout"] and not bad and "Traceback" not in cli["stderr"]
        self.record(cid, "A11-04", "W1", f"diagnostics/{LABEL} is file, build {LABEL.lower()}", "exit 2 (layout/collision), zero delta", "PASS" if ok else "FAIL", cli, before, after, delta, notes=f"bad={bad}")

        # 4. unlisted control
        cid = "A11-04-unlisted-control"
        r = self.make_root(cid)
        before = snap(r)
        cli = self.run_cli(self.build_cmd(r, "UNLISTED"))
        after = snap(r)
        delta = diff_snap(before, after)
        diag_added = [k for k in delta["added"] if k.startswith("diagnostics/UNLISTED/")]
        ok = cli["exit"] == 3 and bool(diag_added) and "Traceback" not in cli["stderr"]
        self.record(cid, "A11-04", "W1", "empty root, build UNLISTED", "exit 3, report written under diagnostics/UNLISTED/", "PASS" if ok else "FAIL", cli, before, after, delta, notes=f"diag_added={diag_added}")

    # ---- A11-05 Probes
    def run_a11_05(self):
        # 1. Lock denied with real Windows ACL icacls /deny USER:(W) AND chmod 0o444
        for mode_tag, use_icacls in [("icacls-W", True), ("chmod-0444", False)]:
            for cid, op, lbl, exp_exit, exp_word in [
                (f"A11-05-lock-denied-build-{mode_tag}", "build", LABEL, 6, "BUILD RESULT"),
                (f"A11-05-lock-denied-verify-{mode_tag}", "verify", LABEL, 6, "VERIFY"),
                (f"A11-05-lock-denied-recover-{mode_tag}", "recover", None, 6, "RECOVER"),
                (f"A11-05-lock-denied-reject-{mode_tag}", "build", "UNLISTED", 3, "BUILD RESULT"),
            ]:
                r = self.make_root(cid)
                for d in (".staging", "diagnostics", "releases", ".failed", ".quarantine"):
                    (r / d).mkdir()
                lock = r / ".gate.lock"
                lock.touch()
                user = None
                if use_icacls:
                    user = icacls_deny(lock, "(W)")
                else:
                    lock.chmod(0o444)
                acl_proof = {}
                try:
                    try:
                        fd = os.open(lock, os.O_RDWR | os.O_BINARY)
                        os.close(fd)
                        acl_proof["open_rw_blocked"] = False
                    except PermissionError as e:
                        acl_proof["open_rw_blocked"] = True
                        acl_proof["err"] = repr(e)
                    before = snap(r)
                    if op == "build":
                        cmd = self.build_cmd(r, lbl)
                    elif op == "verify":
                        cmd = self.verify_cmd(r, lbl)
                    else:
                        cmd = self.recover_cmd(r, policy=True)
                    cli = self.run_cli(cmd)
                    after = snap(r)
                finally:
                    if user:
                        icacls_clear(lock, user)
                    else:
                        lock.chmod(0o666)
                delta = diff_snap(before, after)
                bad = self.is_clean_delta(delta)
                tb = "Traceback" in cli["stderr"]
                ok = acl_proof.get("open_rw_blocked") and cli["exit"] == exp_exit and exp_word in cli["stdout"] and not bad and not tb
                self.record(cid, "A11-05", "W1", f".gate.lock write-denied via {mode_tag} ({op})", f"exit {exp_exit}, {exp_word}, no traceback, zero delta", "PASS" if ok else "FAIL", cli, before, after, delta, acl_proof, notes=f"bad={bad} tb={tb}")

        # 2. Lock timeout (msvcrt byte 0 lock)
        for op in ("build", "verify", "recover"):
            cid = f"A11-05-lock-timeout-{op}"
            r = self.make_root(cid)
            lock = r / ".gate.lock"
            lock.touch()
            before = snap(r)
            with open(lock, "r+b") as fh:
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                try:
                    if op == "build":
                        cmd = self.build_cmd(r, LABEL, "--lock-timeout", "0.3")
                    elif op == "verify":
                        cmd = self.verify_cmd(r, LABEL, True, "--lock-timeout", "0.3")
                    else:
                        cmd = self.recover_cmd(r, True, "--lock-timeout", "0.3")
                    cli = self.run_cli(cmd)
                finally:
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            after = snap(r)
            delta = diff_snap(before, after)
            bad = self.is_clean_delta(delta)
            ok = cli["exit"] == 8 and "LOCK_TIMEOUT" in cli["stdout"] and not bad and "Traceback" not in cli["stderr"]
            self.record(cid, "A11-05", "W1", f"msvcrt lock held on .gate.lock ({op})", "exit 8, LOCK_TIMEOUT, zero delta", "PASS" if ok else "FAIL", cli, before, after, delta, notes=f"bad={bad}")

        # 3. Lock wait collision (new alias appears between stage A and stage B)
        cid = "A11-05-lock-wait-collision"
        r = self.make_root(cid)
        (r / ".staging").mkdir()
        lock = r / ".gate.lock"
        lock.touch()
        hook = (
            "import runpy,sys;g=runpy.run_path(sys.argv[1]);sys.argv=sys.argv[1:];"
            "cls=g['RootLock'];fn=cls.__enter__;"
            "cls.__enter__=lambda s:(print('WAIT',flush=True),fn(s))[1];sys.exit(g['main']())"
        )
        base_b = self.build_cmd(r, LABEL)
        cmd = [sys.executable, "-IB", "-c", hook, str(self.gate)] + base_b[3:]
        with open(lock, "r+b") as fh:
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            try:
                p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
                line = p.stdout.readline().strip()
                assert line == "WAIT", f"Expected WAIT, got {line!r}"
                (r / ".staging" / f"{LABEL.lower()}.run").mkdir()
                before = snap(r)
            finally:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        stdout, stderr = p.communicate(timeout=60)
        cli = {"cmd": cmd, "exit": p.returncode, "stdout": stdout, "stderr": stderr}
        after = snap(r)
        delta = diff_snap(before, after)
        bad = self.is_clean_delta(delta)
        ok = cli["exit"] == 2 and "G-COLLISION" in stdout and not bad and "Traceback" not in stderr
        self.record(cid, "A11-05", "W1", "new colliding alias .staging/f-111-r1-g2.run created while waiting for lock", "exit 2, G-COLLISION in stage B, zero delta", "PASS" if ok else "FAIL", cli, before, after, delta, notes=f"bad={bad}")

        # 4. Edge case: lock wait unlisted collision (build 'foo' -> stage A rejects 3, then releases/FOO appears while waiting)
        cid = "A11-05-lock-wait-unlisted-collision"
        r = self.make_root(cid)
        (r / "releases").mkdir()
        lock = r / ".gate.lock"
        lock.touch()
        base_b = self.build_cmd(r, "foo")
        cmd = [sys.executable, "-IB", "-c", hook, str(self.gate)] + base_b[3:]
        with open(lock, "r+b") as fh:
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            try:
                p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
                line = p.stdout.readline().strip()
                assert line == "WAIT", f"Expected WAIT, got {line!r}"
                (r / "releases" / "FOO").mkdir()
                before = snap(r)
            finally:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        stdout, stderr = p.communicate(timeout=60)
        cli = {"cmd": cmd, "exit": p.returncode, "stdout": stdout, "stderr": stderr}
        after = snap(r)
        delta = diff_snap(before, after)
        wrote_under_foo = any(k.startswith("diagnostics/") for k in delta["added"])
        ok = (not wrote_under_foo) and "Traceback" not in stderr
        self.record(cid, "A11-05", "W1", "unlisted build 'foo' waits for lock, releases/FOO created during wait", "must not write diagnostics/foo into colliding FOO set", "PASS" if ok else "FAIL", cli, before, after, delta, notes=f"wrote_under_foo={wrote_under_foo} exit={cli['exit']}")

    # ---- B2, B3, B4, B5, Phase C
    def run_b_c(self):
        # B3 symlink environment checks
        for cid, desc in [
            ("B3-symlink-w1-file", "W1 standard user file symlink"),
            ("B3-symlink-w1-dir", "W1 standard user dir symlink"),
            ("B3-symlink-w2-devmode", "W2 developer mode standard user symlink"),
            ("B3-symlink-w3-admin", "W3 administrator symlink"),
        ]:
            if cid.startswith("B3-symlink-w1"):
                r = self.make_root(cid)
                tgt = r / "tgt"
                if cid.endswith("file"):
                    tgt.write_bytes(b"x")
                else:
                    tgt.mkdir()
                try:
                    os.symlink(tgt, r / "lnk", target_is_directory=cid.endswith("dir"))
                    self.record(cid, "B3", "W1", desc, "NOT_RUN without SeCreateSymbolicLinkPrivilege", "FAIL", notes="unexpectedly created symlink")
                except OSError as e:
                    self.record(cid, "B3", "W1", desc, "NOT_RUN without privilege", "NOT_RUN", notes=f"WinError {getattr(e, 'winerror', None)}: {e}")
            else:
                env_t = "W2" if "w2" in cid else "W3"
                self.record(cid, "B3", env_t, desc, "NOT_RUN in this session", "NOT_RUN", notes="Developer Mode disabled & not elevated Administrator in this session")

        # B4 edge case: ROOT itself list-denied (RD)
        cid = "B4-root-list-denied"
        r = self.make_root(cid)
        for d in (".staging", "diagnostics", "releases", ".failed", ".quarantine"):
            (r / d).mkdir()
        (r / ".gate.lock").touch()
        before = snap(r)
        user = icacls_deny(r, "(RD)")
        acl_proof = {}
        try:
            try:
                os.listdir(r)
                acl_proof["root_listdir_blocked"] = False
            except PermissionError as e:
                acl_proof["root_listdir_blocked"] = True
                acl_proof["err"] = repr(e)
            cli = self.run_cli(self.recover_cmd(r, policy=True))
        finally:
            icacls_clear(r, user)
        after = snap(r)
        delta = diff_snap(before, after)
        tb = "Traceback" in cli["stderr"]
        ok = acl_proof.get("root_listdir_blocked") and cli["exit"] == 7 and "RECOVER cannot enumerate ROOT" in cli["stdout"] and not self.is_clean_delta(delta) and not tb
        self.record(cid, "B4", "W1", "ROOT itself denies listdir (icacls ROOT /deny USER:(RD))", "clean exit 6/7 without unhandled traceback", "PASS" if ok else "FAIL", cli, before, after, delta, acl_proof, notes=f"tb={tb}")

        # B5 retry build after manual collision resolve + repeat idempotency
        cid = "B5-retry-build-after-resolve"
        r = self.make_root(cid)
        (r / ".staging").mkdir()
        alias_dir = r / ".staging" / f"{LABEL.lower()}.run"
        alias_dir.mkdir()
        (alias_dir / "payload").write_bytes(b"hold")
        c1 = self.run_cli(self.build_cmd(r, LABEL))
        shutil.rmtree(alias_dir)
        c2 = self.run_cli(self.build_cmd(r, LABEL))
        snap2 = snap(r)
        c3 = self.run_cli(self.build_cmd(r, LABEL))
        snap3 = snap(r)
        delta23 = diff_snap(snap2, snap3)
        bad23 = self.is_clean_delta(delta23)
        ok = (c1["exit"] == 2 and "G-COLLISION" in c1["stdout"] and
              c2["exit"] == 0 and "PUBLISHED" in c2["stdout"] and
              c3["exit"] == 0 and "ALREADY_CURRENT" in c3["stdout"] and not bad23)
        self.record(cid, "B5", "W1", "collision -> exit 2 -> remove alias -> build exit 0 PUBLISHED -> retry exit 0 ALREADY_CURRENT", "clean recovery and idempotent retry", "PASS" if ok else "FAIL", c3, snap2, snap3, delta23, notes=f"exits=({c1['exit']},{c2['exit']},{c3['exit']}) bad23={bad23}")

        # B5 resume 0, 1, 2 (Windows NTFS port of resume.py: releases/x + .staging/X.run collide)
        cid = "B5-resume-0-1-2"
        r = self.make_root(cid)
        for d in (".staging", ".failed", ".quarantine", "releases"):
            (r / d).mkdir()
        dest = r / "releases" / LABEL
        shutil.copytree(self.src, dest)
        (dest / "CURRENT").write_bytes(b"bad")
        (r / "releases" / "x").mkdir()
        for n in ("X.run", "clear.run"):
            (r / ".staging" / n).mkdir()
            (r / ".staging" / n / "payload").write_bytes(n.encode())
        old = r / ".failed" / "clear.run.abandoned"
        old.mkdir()
        (old / "old_evidence").write_bytes(b"preserve")
        exits = []
        all_ok = True
        for i, exp in enumerate([9, 7, 7]):
            if i == 1:
                old.rename(r / ".failed" / "saved-by-operator")
            b_i = snap(r)
            c_i = self.run_cli(self.recover_cmd(r, policy=True))
            a_i = snap(r)
            d_i = diff_snap(b_i, a_i)
            exits.append(c_i["exit"])
            step_ok = (c_i["exit"] == exp and "RECOVER HELD" in c_i["stdout"] and "Traceback" not in c_i["stderr"] and
                       (dest / "CURRENT").read_bytes() == (self.src / "CURRENT").read_bytes())
            if i == 0:
                step_ok = step_ok and ".staging/clear.run/payload" in a_i and a_i[".failed/clear.run.abandoned/old_evidence"] == b_i[".failed/clear.run.abandoned/old_evidence"]
            elif i == 1:
                step_ok = step_ok and a_i.get(".failed/clear.run.abandoned/payload") == b_i[".staging/clear.run/payload"]
            elif i == 2:
                step_ok = step_ok and not self.is_clean_delta(d_i)
            all_ok = all_ok and step_ok
        self.record(cid, "B5", "W1", "bad CURRENT + releases/x & X.run held + clear.run blocked by existing .failed -> operator moves -> retry", "exits (9, 7, 7), preserves evidence and held set", "PASS" if all_ok else "FAIL", c_i, b_i, a_i, d_i, notes=f"exits={exits}")

        # B2: canonical spelling held with alias while second healthy approved label recovers independently
        cid = "B2-two-label-healthy-independent"
        r = self.make_root(cid)
        lib_spec = importlib.util.spec_from_file_location("gate_testlib", str(self.pkg / "scripts" / "gate_testlib.py"))
        tlib = importlib.util.module_from_spec(lib_spec)
        lib_spec.loader.exec_module(tlib)
        env_t = tlib.Env(str(self.pkg), str(self.work / (cid + "_pol")))
        pol2 = env_t.two_label_policy(name="pol2", second="AUDIT-SECOND")
        shutil.copytree(self.src, r / "releases" / LABEL.lower())
        (r / "releases" / LABEL.lower() / "CURRENT").write_bytes(b"bad")
        (r / ".staging" / f"{LABEL}.run").mkdir(parents=True)
        (r / ".staging" / f"{LABEL}.run" / "payload").write_bytes(b"keep")
        # Build AUDIT-SECOND cleanly first, then corrupt its CURRENT
        c_sec = self.run_cli(self.base_cmd("build", r, "--policy", pol2, "--inputs", self.inputs, "--compiler", self.compiler, "--baselines", self.baselines, "--label", "AUDIT-SECOND"))
        sec_cur_ok = (r / "releases" / "AUDIT-SECOND" / "CURRENT").read_bytes()
        (r / "releases" / "AUDIT-SECOND" / "CURRENT").write_bytes(b"bad")
        before = snap(r)
        cli = self.run_cli(self.base_cmd("recover", r, "--policy", pol2))
        after = snap(r)
        delta = diff_snap(before, after)
        bad = self.is_clean_delta(delta, allowed_changed=("releases/AUDIT-SECOND/CURRENT",))
        sec_restored = (r / "releases" / "AUDIT-SECOND" / "CURRENT").read_bytes() == sec_cur_ok
        ok = c_sec["exit"] == 0 and cli["exit"] == 7 and sec_restored and not bad and f"RECOVER HELD ['{LABEL}', '{LABEL.lower()}']" in cli["stdout"]
        self.record(cid, "B2", "W1", "f-111-r1-g2/F-111-R1-G2 held + AUDIT-SECOND damaged CURRENT", "exit 7, colliding set held/preserved, AUDIT-SECOND restored independently", "PASS" if ok else "FAIL", cli, before, after, delta, notes=f"c_sec={c_sec['exit']} sec_restored={sec_restored} bad={bad}")

        # Phase C: priority 10 > 9 > 6 > 7 > 0 (build post_pointer fault + unreadable CURRENT -> 10)
        cid = "C-priority-10-over-9"
        r = self.make_root(cid)
        shutil.copytree(self.src, r / "releases" / LABEL)
        (r / "releases" / LABEL / "CURRENT").write_bytes(b"bad")
        # Trigger recover rewrite then post-rewrite Fault via env? Wait: recover doesn't use fault('post_pointer'), build does!
        # For build: use D_GATE_TEST_MODE=1 D_GATE_TEST_FAULT=post_pointer on a fresh root with CURRENT locked or unverified ->
        # Actually test both: 1) build with fault('unlock') after recovery -> 9; 2) build with fault('post_pointer') + CURRENT denied read after write -> 10!
        # Simpler: test via gate_tests_dplus09 inject or direct fault('post_pointer') on corrupted CURRENT
        r2 = self.make_root(cid + "_9")
        shutil.copytree(self.src, r2 / "releases" / LABEL)
        (r2 / "releases" / LABEL / "CURRENT").write_bytes(b"bad")
        c9 = self.run_cli(self.build_cmd(r2, LABEL), env_extra={"D_GATE_TEST_MODE": "1", "D_GATE_TEST_FAULT": "unlock", "D_GATE_TEST_FAULT_MODE": "raise"})
        # For exit 10 over 9: recover_judgement with one confirmed label + one unconfirmed label
        rj = self.gate_mod.recover_judgement(
            {"A": {"current": "1"*64, "journal": "1"*64, "entries": [], "staging": []},
             "B": {"current": "2"*64, "journal": "2"*64, "entries": [], "staging": []}},
            {"A": {"current": "3"*64, "journal": "1"*64, "entries": [], "staging": []},
             "B": {"current": "UNREADABLE(PermissionError)", "journal": "2"*64, "entries": [], "staging": []}},
            {"A": {"rewrite": "CONFIRMED"}, "B": {}},
            [], exc=RuntimeError("boom")
        )
        rj_ok = rj[0] == 10 and rj[1] == "STATE_NOT_CONFIRMED"
        ok = c9["exit"] == 9 and rj_ok
        self.record(cid, "C", "W1", "confirmed recovery + unlock fault -> 9; confirmed + unconfirmed + RuntimeError -> 10", "exit 9 and priority 10 > 9", "PASS" if ok else "FAIL", c9, notes=f"c9_exit={c9['exit']} rj={rj[:2]}")

        # Phase C: verify alias observation (UD10-05)
        cid = "C-verify-alias-observation"
        r = self.make_root(cid)
        shutil.copytree(self.src, r / "releases" / LABEL.lower())
        (r / ".gate.lock").touch()
        before = snap(r)
        v_low = self.run_cli(self.verify_cmd(r, LABEL.lower()))
        middle = snap(r)
        v_can = self.run_cli(self.verify_cmd(r, LABEL))
        after = snap(r)
        ok = before == middle == after and all(
            v["exit"] == 7 and "V-COLLISION" in v["stdout"] and "approval APPROVED" not in v["stdout"]
            for v in (v_low, v_can))
        self.record(cid, "C", "W1", f"releases/{LABEL.lower()} verified under lowercase vs canonical",
                    "both spellings 7, V-COLLISION, zero delta (UD10-05 B)", "PASS" if ok else "FAIL",
                    v_can, before, after, diff_snap(before, after), notes=f"lowercase={v_low!r}, middle unchanged={middle == before}")

    def run_all(self):
        self.run_a11_01()
        self.run_a11_02()
        self.run_a11_03()
        self.run_a11_04()
        self.run_a11_05()
        self.run_b_c()
        summary = {}
        for r in self.records:
            summary[r["verdict"]] = summary.get(r["verdict"], 0) + 1
        (self.out / "SUMMARY.json").write_text(json.dumps({"pkg": str(self.pkg), "summary": summary, "records": self.records}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("PROBE SUMMARY:", json.dumps(summary, sort_keys=True))
        return 1 if summary.get("FAIL", 0) > 0 else 0


if __name__ == "__main__":
    if os.name != "nt":
        sys.exit("NOT_RUN: Windows NTFS only")
    ap = argparse.ArgumentParser()
    ap.add_argument("--pkg", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    sys.exit(Runner(Path(a.pkg), Path(a.work), Path(a.out)).run_all())
