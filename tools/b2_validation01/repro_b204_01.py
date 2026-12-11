"""B2-VALIDATION-01: reproduce Codex B2-AUDIT-04 B204-01 on a given tree (before / after the fix).

Runs each numeric edge case through the tree's build/sol_drift.py and game/core/persistence.py and records what
happens: the exception type and message, or the result it returned. Read-only on the tree; saves go to a
temporary folder.

    python -I tools/b2_validation01/repro_b204_01.py --repo TREE --out OUT.json
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace


def _case(fn):
    try:
        r = fn()
        return {"outcome": "returned", "result": r}
    except Exception as exc:  # recorded, not hidden
        return {"outcome": "raised", "type": type(exc).__name__, "message": str(exc)[:300]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    sys.path.insert(0, str(a.repo.resolve()))
    import msgpack
    import numpy as np
    import zstandard as zstd

    import build.sol_drift as sd
    from game.core.engine import SimulationCore
    from game.core.persistence import load_simulation, save_simulation
    assert Path(sd.__file__).resolve().is_relative_to(a.repo.resolve())

    def st(u, s):
        return SimpleNamespace(pop_uid=np.asarray(u, dtype=np.int64), pop_sol=np.asarray(s, dtype=np.float32))

    def drift(init_sols, end_sols, uids=(1, 2), end_uids=None):
        d = sd.sol_drift(dict(zip(uids, init_sols)), st(end_uids or uids, end_sols))
        return {"max_drift": d.max_drift, "compared": d.compared, "pass_15pct": d.max_drift <= 0.15 and d.complete}

    res = {"repo_commit_note": "see the caller", "cases": {}}
    c = res["cases"]
    c["normal"] = _case(lambda: drift([10.0, 10.0], [10.5, 11.0]))
    c["start_sol_zero"] = _case(lambda: drift([10.0, 0.0], [10.0, 10.0]))
    c["start_sol_nan"] = _case(lambda: drift([10.0, float("nan")], [10.0, 10.0]))
    c["end_sol_nan"] = _case(lambda: drift([10.0, 10.0], [10.5, float("nan")]))
    c["end_sol_pos_inf"] = _case(lambda: drift([10.0, 10.0], [10.5, float("inf")]))
    c["end_sol_neg_inf"] = _case(lambda: drift([10.0, 10.0], [10.5, float("-inf")]))
    c["start_sol_inf"] = _case(lambda: drift([10.0, float("inf")], [10.0, 10.0]))
    c["capture_length_mismatch"] = _case(lambda: sd.capture_sol(st([1, 2, 3], [10.0, 10.0])))
    c["capture_zero_sol"] = _case(lambda: sd.capture_sol(st([1, 2], [10.0, 0.0])))

    core = SimulationCore.load_scenario(str(a.repo / "data" / "m1_scenario.json"), seed=42)
    for _ in range(4):
        core.step_week()
    h = core.state.compute_state_hash()
    with tempfile.TemporaryDirectory() as td:
        p = save_simulation(core, Path(td) / "ok.sav")
        for name, bad in (("nan", float("nan")), ("pos_inf", float("inf")), ("neg_inf", float("-inf")), ("zero", 0.0), ("negative", -2.0)):
            pl = msgpack.unpackb(zstd.ZstdDecompressor().decompress(p.read_bytes()), raw=False)
            arr = np.frombuffer(pl["pop_sol"]["data"], dtype=np.dtype(pl["pop_sol"]["dtype"])).copy()
            arr[1] = np.float32(bad)
            pl["pop_sol"] = {**pl["pop_sol"], "data": arr.tobytes()}
            q = Path(td) / f"bad_{name}.sav"
            q.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(pl, use_bin_type=True)))

            def load(q=q):
                back = load_simulation(q)
                v = float(back.state.pop_sol[1])
                back.step_week()
                return {"loaded_sol_row1": repr(v), "after_one_week_row1": repr(float(back.state.pop_sol[1]))}
            c[f"save_sol_{name}"] = _case(load)
    c["running_game_hash_unchanged"] = {"outcome": "returned", "result": core.state.compute_state_hash() == h}
    a.out.write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    for k, v in c.items():
        print(f"{k:28s} {v['outcome']:9s} {v.get('type', '')} {str(v.get('result', v.get('message', '')))[:150]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
