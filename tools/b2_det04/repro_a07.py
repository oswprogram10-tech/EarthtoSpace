"""B2-DET-04: B2-AUDIT-07 save-conversion counterexamples D01-D04 against a code tree (DET-03 before, DET-04 after).

    python -I tools/b2_det04/repro_a07.py --root TREE --work NEW_EMPTY_DIR --out OUT.csv

Everything happens inside --work (a new, empty folder) on fixture saves made there from data/m1_scenario.json;
no user save is read or written. Each row: case, what happened, the SHA-256 / existence evidence of the source,
the foreign ("protected") file, the temporary name and the destination, and PASS / FAIL / NOT_AVAILABLE against the
requirement (a file this conversion did not create is never deleted or changed; only validated bytes appear at dst;
the caller can tell a published file from a failure).

Hook points differ by tree and are chosen automatically:
  DET-03: _create_exclusive(tmp_path, data) and _publish_no_clobber(tmp_path, dst) (path-based temporary file);
  DET-04: _open_owned_temp(dst) -> owned file object (.name: Windows temporary name, None on Linux) and
          _publish_no_clobber(owned, dst).
The "swap" step is what B2-AUDIT-07 did: move the temporary file aside and put another file at its name. In DET-04
on Windows the operating system refuses it (the conversion holds the file open without delete/write sharing); on
Linux the temporary file has no name, so there is nothing to swap (recorded as such).
"""
import argparse
import csv
import errno
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch


def sha(p: Path) -> str:
    if p.is_symlink():
        return "symlink:" + os.readlink(p)
    if p.is_file():
        return hashlib.sha256(p.read_bytes()).hexdigest()
    return "absent"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.work.exists() and any(a.work.iterdir()):
        raise SystemExit(f"{a.work} must be new or empty")
    a.work.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(a.root))
    import game.core
    if Path(game.core.__file__).resolve().parents[2] != a.root.resolve():
        raise SystemExit("wrong tree imported")
    from game.core import numeric_contract_migration as m
    from game.core.engine import SimulationCore
    from game.core.persistence import load_simulation, save_simulation

    det04 = hasattr(m, "_open_owned_temp")
    tree = "DET-04" if det04 else "DET-03"
    target = "DETERMINISTIC_B_COS"
    rows = []
    src = save_simulation(SimulationCore.load_scenario(str(a.root / "data" / "m1_scenario.json"), seed=42), a.work / "input.sav")
    orig = sha(src)
    protected_bytes = b"fixture that belongs to another writer"

    def convert(dst):
        try:
            return "OK", m.convert_save_numeric_contract(src, dst, target, utc="2026-12-12T00:00:00+00:00")
        except Exception as exc:  # noqa: BLE001 - recorded
            return type(exc).__name__, str(exc)

    def can_symlink(d):
        try:
            (d / ".probe").symlink_to(d / ".absent")
            (d / ".probe").unlink()
            return True
        except (OSError, NotImplementedError):
            return False

    def add(case, status, info, verdict, **ev):
        rows.append({"tree": tree, "platform": sys.platform, "case": case, "observed": status,
                     "evidence": json.dumps({**ev, "info": info if isinstance(info, str) else
                                             {k: info.get(k) for k in ("status", "published", "post_publication_problems",
                                                                       "target_sha256")}}, ensure_ascii=False),
                     "result": verdict})

    # ---- D01: an entry already at the temporary name (this conversion did not create it) ----------------------------
    for kind in ("existing regular file", "other PID token", "existing hard link", "existing symlink", "existing dangling symlink"):
        d = a.work / kind.replace(" ", "_")
        d.mkdir()
        dst = d / "out.sav"
        protected = d / "keep"
        protected.write_bytes(protected_bytes)
        pid = os.getppid() if kind == "other PID token" else os.getpid()
        tmp = m.temp_name_for(dst, pid=pid, token="1234567890abcdef")
        if "symlink" in kind:
            if not can_symlink(d):
                add(kind, "symlink privilege missing", "", "NOT_AVAILABLE")
                continue
            tmp.symlink_to(protected if kind == "existing symlink" else d / "absent")
        elif kind == "existing hard link":
            os.link(protected, tmp)
        else:
            tmp.write_bytes(protected_bytes)
        before_tmp, before_prot = sha(tmp), sha(protected)
        with patch.object(m, "temp_name_for", return_value=tmp):
            status, info = convert(dst)
        kept = sha(tmp) == before_tmp and sha(protected) == before_prot and (tmp.is_symlink() or tmp.exists())
        published_ok = status == "OK" and load_simulation(dst).state.numeric_contract == 1
        add(kind, status, info, "PASS" if kept and sha(src) == orig and (published_ok or not dst.exists()) else "FAIL",
            temp_before=before_tmp, temp_after=sha(tmp), protected_after=sha(protected), dst_after=sha(dst),
            source_unchanged=sha(src) == orig)

    # ---- D01/D02: the temporary file is replaced after creation / after validation ------------------------------------
    for when in ("after creation", "after validation (just before publication)", "same size, other content"):
        d = a.work / {"after creation": "swap_after_creation", "same size, other content": "overwrite_same_size"}.get(
            when, "swap_after_validation")
        d.mkdir()
        dst = d / "out.sav"
        attempts = []
        planted = []  # temporary names where a foreign file was put (it must survive the conversion)

        def swap(tmp_path):
            if tmp_path is None:
                attempts.append("no name: nothing to swap (Linux O_TMPFILE)")
                return
            tmp_path = Path(tmp_path)
            try:
                if "size" in when:
                    with open(tmp_path, "r+b") as f:  # overwrite in place with same-size other bytes
                        n = f.seek(0, 2)
                        f.seek(0)
                        f.write(b"\0" * n)
                    attempts.append("overwritten in place")
                else:
                    tmp_path.rename(d / "displaced")
                    tmp_path.write_bytes(protected_bytes)
                    planted.append(tmp_path)
                    attempts.append("swapped")
            except OSError as exc:
                attempts.append(f"refused: {type(exc).__name__}")

        if det04:
            real_open, real_pub = m._open_owned_temp, m._publish_no_clobber

            def opener(dst_, _real=real_open):
                t = _real(dst_)
                if when == "after creation":
                    swap(None if t.name is None else dst_.with_name(t.name))
                return t

            def pub(t, dst_, _real=real_pub):
                if when != "after creation":
                    swap(None if t.name is None else dst_.with_name(t.name))
                return _real(t, dst_)

            ctx = [patch.object(m, "_open_owned_temp", side_effect=opener), patch.object(m, "_publish_no_clobber", side_effect=pub)]
        else:
            real_create, real_pub = m._create_exclusive, m._publish_no_clobber

            def creating(tmp_, data, _real=real_create):
                _real(tmp_, data)
                if when == "after creation":
                    swap(tmp_)

            def pub(tmp_, dst_, _real=real_pub):
                if when != "after creation":
                    swap(tmp_)
                return _real(tmp_, dst_)

            ctx = [patch.object(m, "_create_exclusive", side_effect=creating), patch.object(m, "_publish_no_clobber", side_effect=pub)]
        with ctx[0], ctx[1]:
            status, info = convert(dst)
        dst_valid = False
        if dst.exists():
            try:
                dst_valid = load_simulation(dst).state.numeric_contract == 1
            except Exception:  # noqa: BLE001
                dst_valid = False
        displaced = d / "displaced"
        foreign_at_dst = sha(dst) == hashlib.sha256(protected_bytes).hexdigest()
        ok = (not dst.exists() or dst_valid) and not foreign_at_dst and sha(src) == orig
        ok = ok and (status == "OK") == dst_valid  # a published valid file is reported as published
        foreign_kept = all(sha(t) == hashlib.sha256(protected_bytes).hexdigest() for t in planted)
        ok = ok and foreign_kept  # the planted file was not created by this conversion: never deleted
        add(when, status, info, "PASS" if ok else "FAIL", swap=attempts, dst_after=sha(dst), dst_valid_save=dst_valid,
            planted_foreign_files_kept=foreign_kept,
            foreign_bytes_at_dst=foreign_at_dst, displaced_left=displaced.exists(), source_unchanged=sha(src) == orig)

    # ---- D03: stale clean-up: path replaced between listing and deletion --------------------------------------------
    d = a.work / "stale_replace"
    d.mkdir()
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    p = m.temp_name_for(d / "out.sav", pid=child.pid, token="1234567890abcdef")
    p.write_bytes(b"stale synthetic temp")
    os.utime(p, (0, 0))
    if hasattr(m, "remove_stale_conversion_temps"):
        real_list = m.stale_conversion_temps

        def listed(*args):
            out = real_list(*args)
            p.rename(d / "old-temp")
            p.write_bytes(b"different new file")
            return out
        with patch.object(m, "stale_conversion_temps", side_effect=listed):
            res = m.remove_stale_conversion_temps(d, min_age_s=0)
        add("stale clean-up: path replaced between listing and unlink", "cleanup", json.dumps(res, default=str),
            "PASS" if p.exists() and p.read_bytes() == b"different new file" else "FAIL", new_file_after=sha(p))
    else:
        before = sha(p)
        rows_listed = m.stale_conversion_temps(d)
        cli = subprocess.run([sys.executable, "-I", str(a.root / "tools" / "b2_det02" / "convert_numeric_contract.py"),
                              "--remove-stale-temps", str(d)], capture_output=True, text=True, encoding="utf-8")
        add("stale clean-up: path replaced between listing and unlink", f"no automatic deletion (B2-U17); CLI rc {cli.returncode}",
            json.dumps(rows_listed, default=str), "PASS" if sha(p) == before and cli.returncode == 1 else "FAIL",
            file_after=sha(p))

    # ---- D04: the source disappears right after publication -----------------------------------------------------------
    d = a.work / "post_publication"
    d.mkdir()
    s2 = d / "input.sav"
    s2.write_bytes(src.read_bytes())
    dst = d / "out.sav"
    real_pub = m._publish_no_clobber

    def pub_then_move(*args, _real=real_pub):
        r = _real(*args)
        s2.rename(d / "moved-away.sav")
        return r
    with patch.object(m, "_publish_no_clobber", side_effect=pub_then_move):
        try:
            info = m.convert_save_numeric_contract(s2, dst, target, utc="2026-12-12T00:00:00+00:00")
            status = "OK"
        except Exception as exc:  # noqa: BLE001
            status, info = type(exc).__name__, str(exc)
    valid = dst.exists() and load_simulation(dst).state.numeric_contract == 1
    ok = valid and status == "OK" and isinstance(info, dict) and info.get("published") is True and \
        info.get("status") == "published_with_warnings"
    add("post-publication: source moved", status, info, "PASS" if ok else "FAIL", dst_valid_save=valid)

    # ---- publication failure: the run's own temporary file only ------------------------------------------------------
    d = a.work / "publish_fail"
    d.mkdir()
    dst = d / "out.sav"
    neighbour = d / ".unrelated.tmp"
    neighbour.write_bytes(b"x")
    with patch.object(m, "_publish_no_clobber", side_effect=OSError(errno.EIO, "injected")):
        status, info = convert(dst)
    left = sorted(x.name for x in d.iterdir() if m.TEMP_TAG in x.name)
    add("publication fails (EIO injected)", status, info,
        "PASS" if status == "ConversionError" and not dst.exists() and left == [] and neighbour.exists() else "FAIL",
        temps_left=left, neighbour_kept=neighbour.exists())

    a.out.parent.mkdir(parents=True, exist_ok=True)
    with a.out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["tree", "platform", "case", "observed", "evidence", "result"])
        w.writeheader()
        w.writerows(rows)
    print(tree, {r["case"]: r["result"] for r in rows})
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
