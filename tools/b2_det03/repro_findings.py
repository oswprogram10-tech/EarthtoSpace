"""B2-DET-03: run the B2-AUDIT-06 counterexamples D01-D03 against a code tree (DET-02 before, DET-03 after).

    python -I tools/b2_det03/repro_findings.py --root TREE --out OUT.csv --work EMPTY_DIR

D01 race: two separate processes stopped at a rendezvous right before publication, same target / different
    sources; late writer: another program creates the target after the checks; publication failure; kill before
    publication. D02: format 7 (B_cos) and format 6 (A0) saves with current_week 2**63 and 2**64-1.
The publication hook wraps the tree's publication call: os.replace in DET-02 (where the audit hooked it),
_publish_no_clobber in DET-03. Writes one row per case: what happened, and PASS / FAIL against the requirement.
"""
import argparse
import csv
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve()


def child(root, mode, src, dst, ctrl):
    sys.path.insert(0, root)
    from game.core import numeric_contract_migration as m
    ctrl = Path(ctrl)

    def hook(call):
        def wrapped(*a, **k):
            if Path(a[1]) == Path(dst):
                if mode == "fail":
                    raise OSError(5, "simulated publication failure")
                (ctrl / f"ready-{os.getpid()}").write_text("x")
                end = time.monotonic() + 120
                while not (ctrl / "go").exists():
                    if time.monotonic() > end:
                        raise TimeoutError("go")
                    time.sleep(0.01)
            return call(*a, **k)
        return wrapped

    if hasattr(m, "_publish_no_clobber"):
        m._publish_no_clobber = hook(m._publish_no_clobber)
    else:
        m.os.replace = hook(m.os.replace)
    try:
        m.convert_save_numeric_contract(src, dst, "DETERMINISTIC_B_COS")
        print("SUCCESS")
        return 0
    except Exception as exc:  # the requirement is a ConversionError; anything else is recorded as such
        print(f"{type(exc).__name__}: {exc}")
        return 5 if type(exc).__name__ == "ConversionError" else 6


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--child":
        sys.stdout.reconfigure(encoding="utf-8")
        raise SystemExit(child(*sys.argv[2:7]))
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--work", type=Path, required=True)
    a = ap.parse_args()
    sys.path.insert(0, a.root)
    import game.core
    if Path(game.core.__file__).resolve().parents[2] != Path(a.root).resolve():
        raise SystemExit("wrong tree imported")
    import msgpack
    import zstandard as zstd
    from game.core.engine import SimulationCore
    from game.core.persistence import load_simulation, save_simulation

    w = a.work
    w.mkdir(parents=True, exist_ok=False)
    rows = []
    root = Path(a.root)
    m1 = str(root / "data" / "m1_scenario.json")
    c = SimulationCore.load_scenario(m1, seed=42)
    s1 = save_simulation(c, w / "s1.sav")
    for _ in range(2):
        c.step_week()
    s2 = save_simulation(c, w / "s2.sav")
    shas = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (s1, s2)}

    def launch(mode, src, dst, ctrl):
        return subprocess.Popen([sys.executable, "-I", str(HERE), "--child", a.root, mode, str(src), str(dst), str(ctrl)],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")

    def wait_ready(ctrl, n, procs):
        end = time.monotonic() + 240
        while len(list(ctrl.glob("ready-*"))) < n:
            if any(p.poll() is not None for p in procs) or time.monotonic() > end:
                return False
            time.sleep(0.02)
        return True

    def temps():
        return sorted(p.name for p in w.iterdir() if ".tmp" in p.name)

    for case, srcs in (("race same source", (s1, s1)), ("race different sources", (s1, s2))):
        ctrl = w / f"ctrl-{case.replace(' ', '_')}"; ctrl.mkdir()
        dst = w / f"{case.replace(' ', '_')}.sav"
        ps = [launch("race", s, dst, ctrl) for s in srcs]
        both = wait_ready(ctrl, 2, ps)
        (ctrl / "go").touch()
        outs = [(p.communicate(timeout=240)[0].strip().splitlines() or [""])[-1] for p in ps]
        rcs = [p.returncode for p in ps]
        ok = both and sorted(rcs) == [0, 5] and dst.exists()
        rows.append({"finding": "D01", "case": case, "observed": f"rc={rcs}; {outs}; dst={dst.exists()}; temps={temps()}",
                     "requirement": "exactly one success; the other refused with ConversionError (rc 5); complete dst",
                     "verdict": "PASS" if ok else "FAIL"})
    ctrl = w / "ctrl-late"; ctrl.mkdir(); dst = w / "late.sav"
    p = launch("race", s1, dst, ctrl)
    wait_ready(ctrl, 1, [p]); dst.write_bytes(b"other writer"); (ctrl / "go").touch()
    out = (p.communicate(timeout=240)[0].strip().splitlines() or [""])[-1]
    kept = dst.read_bytes() == b"other writer"
    rows.append({"finding": "D01", "case": "target created by another program after the checks",
                 "observed": f"rc={p.returncode}; {out}; other file kept={kept}",
                 "requirement": "refused, other file kept", "verdict": "PASS" if kept and p.returncode == 5 else "FAIL"})
    ctrl = w / "ctrl-fail"; ctrl.mkdir(); dst = w / "fail.sav"
    p = launch("fail", s1, dst, ctrl)
    out = (p.communicate(timeout=240)[0].strip().splitlines() or [""])[-1]
    rows.append({"finding": "D03", "case": "publication raises OSError",
                 "observed": f"rc={p.returncode}; {out}; dst={dst.exists()}; temps={temps()}",
                 "requirement": "ConversionError (rc 5 here), no dst, no temp",
                 "verdict": "PASS" if p.returncode == 5 and not dst.exists() and not temps() else "FAIL"})
    ctrl = w / "ctrl-kill"; ctrl.mkdir(); dst = w / "kill.sav"
    p = launch("race", s1, dst, ctrl)
    wait_ready(ctrl, 1, [p]); p.kill(); p.communicate(timeout=60)
    t = temps()
    rows.append({"finding": "D03", "case": "killed before publication",
                 "observed": f"dst={dst.exists()}; temps={t}",
                 "requirement": "no dst; leftover temp identifiable (pid in name) and removable by the clean-up",
                 "verdict": "PASS" if not dst.exists() and len(t) == 1 and "e2s-convert" in t[0] else ("PARTIAL" if not dst.exists() else "FAIL")})
    for p_ in w.iterdir():
        if ".tmp" in p_.name:
            p_.unlink()
    rows.append({"finding": "D01", "case": "sources unchanged", "observed": str(all(hashlib.sha256(p.read_bytes()).hexdigest() == h for p, h in shas.items())),
                 "requirement": "source SHA-256 unchanged", "verdict": "PASS" if all(hashlib.sha256(p.read_bytes()).hexdigest() == h for p, h in shas.items()) else "FAIL"})
    s2035 = str(root / "data" / "scenario_2035.json")
    for contract in ("LEGACY_A0", "DETERMINISTIC_B_COS"):
        core = SimulationCore.load_scenario(s2035, seed=42, numeric_contract=contract)
        base = save_simulation(core, w / f"{contract}.sav")
        pl = msgpack.unpackb(zstd.ZstdDecompressor().decompress(base.read_bytes()), raw=False)
        for week in (2 ** 63, 2 ** 64 - 1):
            pl["current_week"] = week
            bad = w / f"{contract}_{week}.sav"
            bad.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(pl, use_bin_type=True)))
            try:
                load_simulation(bad)
                got = "ACCEPTED"
            except Exception as exc:
                got = f"{type(exc).__name__}: {str(exc)[:160]}"
            rows.append({"finding": "D02", "case": f"{contract} current_week={week}", "observed": got,
                         "requirement": "SaveLoadError", "verdict": "PASS" if got.startswith("SaveLoadError") else "FAIL"})
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with a.out.open("w", newline="", encoding="utf-8") as f:
        wr = csv.DictWriter(f, fieldnames=list(rows[0])); wr.writeheader(); wr.writerows(rows)
    for r in rows:
        print(json.dumps(r, ensure_ascii=False))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
