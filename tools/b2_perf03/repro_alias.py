"""B2-PERF-03: alias counterexamples run against any code tree (PERF-02 before the fix, PERF-03 after).

    python -I tools/b2_perf03/repro_alias.py --root TREE --out OUT.csv

For each case: value from the cache path after the input changed, value from the uncached reference path, and
STALE (cache differs from the reference) or PASS. Uses only the PERF-02 API, so the same script runs on both trees.
"""
import argparse
import csv
import dataclasses
import sys
from pathlib import Path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    sys.path.insert(0, str(a.root))
    import game.core
    got = Path(game.core.__file__).resolve().parents[2]
    if got != a.root.resolve():
        raise SystemExit(f"game imported from {got}, expected {a.root}")
    import numpy as np
    from game.ai import snapshot_cache as SC
    from game.ai.layers import _snap_list
    from game.core.engine import SimulationCore

    F = "region_owner_country_id"
    core = SimulationCore.load_scenario(str(a.root / "data" / "scenario_2035.json"), seed=42)

    def ref(s):
        SC.set_enabled(False)
        try:
            return _snap_list(s, F)[0]
        finally:
            SC.set_enabled(True)

    rows = []

    def case(name, make):
        SC.set_enabled(True)
        snap = core.create_snapshot()
        s, change = make(snap)
        first = _snap_list(s, F)[0]
        change(first)
        cached, reference = _snap_list(s, F)[0], ref(s)
        rows.append({"case": name, "first": first, "cache_path": cached, "reference_path": reference,
                     "verdict": "PASS" if cached == reference else "STALE"})

    def alias_replace(snap):  # B2-AUDIT-06 B2-A06-P01
        base = np.array(getattr(snap, F), copy=True); v = base.view(); v.flags.writeable = False
        return dataclasses.replace(snap, **{F: v}), lambda f: base.__setitem__(0, f + 9)

    def alias_setattr(snap):
        base = np.array(getattr(snap, F), copy=True); v = base.view(); v.flags.writeable = False
        object.__setattr__(snap, F, v)
        return snap, lambda f: base.__setitem__(0, f + 9)

    def nested(snap):
        base = np.array(getattr(snap, F), copy=True); v = base[:].view()[::1]; v.flags.writeable = False
        return dataclasses.replace(snap, **{F: v}), lambda f: base.__setitem__(0, f + 3)

    def flag_reset(snap):
        own = np.array(getattr(snap, F), copy=True); own.setflags(write=False)
        object.__setattr__(snap, F, own)

        def ch(f):
            own.setflags(write=True); own[0] = f + 4; own.setflags(write=False)
        return snap, ch

    def external_ref(snap):
        src = getattr(snap, F); buf = bytearray(src.tobytes())
        arr = np.frombuffer(buf, dtype=src.dtype).reshape(src.shape); arr.flags.writeable = False
        object.__setattr__(snap, F, arr)
        return snap, lambda f: np.frombuffer(buf, dtype=src.dtype).__setitem__(0, f + 6)

    def product(snap):
        return snap, lambda f: core.state.region_owner_country_id.__setitem__(0, f + 8)

    for name, mk in [("audit06 read-only view of writable base (dataclasses.replace)", alias_replace),
                     ("read-only view swapped into the issued snapshot", alias_setattr),
                     ("nested views", nested),
                     ("owner array: read-only flag reset to writable, changed, reset", flag_reset),
                     ("frombuffer over a bytearray changed through another reference", external_ref),
                     ("product snapshot, live state changed afterwards", product)]:
        case(name, mk)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with a.out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    for r in rows:
        print(r)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
