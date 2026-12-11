"""B2-DET-01 EXPERIMENT: wire a candidate kernel into the simulation IN THIS PROCESS ONLY and compare with the
unmodified product. No product file is edited: the module globals that the stage kernels read are replaced
before the first compile, and every run uses its own empty NUMBA_CACHE_DIR, so no product cache is touched and
no patched kernel can be loaded by the product.

Variants
  A0       product as is (platform cos/sin through the C runtime)
  B_cos    candidate B for the phase penalty in market.py, escrow.py and orders.py (the tick's cos)
  B_cossin B_cos + candidate B sin for the launch latitude multiplier (market.py kernel, constants.py used by AI
           and missions)
  D_table  phase from the exact-angle table (a new numeric contract) in market.py, escrow.py, orders.py
  CTRL_const positive control: phase 0.25 for every edge with synodic > 1 (proves the replacement reaches the kernels)

Modes
  run     tools/run_headless.run_headless with per-week records (state hash, array digests, money, AI commands)
          and the headless smoke assertions
  resume  continuous run vs save at week K -> load -> continue (same variant), final hashes

    python -I experiments/b2_det01/game_impact.py run --variant B_cos --scenario data/scenario_2035.json \
        --weeks 400 --seed 42 --all-ai --out OUT.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    os.environ["NUMBA_CACHE_DIR"] = tempfile.mkdtemp(prefix="b2det01-cache-")
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

import numpy as np  # noqa: E402
from numba import njit  # noqa: E402

import game.core  # noqa: E402,F401
import game.core.constants as K  # noqa: E402
import game.economy.escrow as ESC  # noqa: E402
import game.economy.market as MK  # noqa: E402
import game.economy.orders as ORD  # noqa: E402
import detmath as D  # noqa: E402

PATCHED: list[str] = []


def install(variant: str) -> None:
    if variant == "A0":
        return
    if variant in ("B_cos", "B_cossin"):
        det_cos = D.det_cos_nb

        @njit(fastmath=False, nogil=True, cache=False)
        def phase(current_week, window_offset, synodic_weeks):
            if synodic_weeks <= 1:
                return 0.0
            return 0.5 * (1.0 - det_cos(2.0 * np.pi * float(current_week - window_offset) / float(synodic_weeks)))
    elif variant == "D_table":
        syns, starts, flat = D.build_phase_table(list(range(2, 1001)))
        tbl = D.table_phase_nb

        @njit(fastmath=False, nogil=True, cache=False)
        def phase(current_week, window_offset, synodic_weeks):
            v = tbl(current_week, window_offset, synodic_weeks, syns, starts, flat)
            return v
    elif variant == "CTRL_const":  # positive control: must change the state if the patch reaches the kernels
        @njit(fastmath=False, nogil=True, cache=False)
        def phase(current_week, window_offset, synodic_weeks):
            if synodic_weeks <= 1:
                return 0.0
            return 0.25
    else:
        raise SystemExit(f"unknown variant {variant}")
    for mod, name in ((MK, "compute_phase_penalty"), (ESC, "_phase_penalty_escrow"), (ORD, "_phase_penalty_numba")):
        setattr(mod, name, phase)
        PATCHED.append(f"{mod.__name__}.{name}")
    if variant == "B_cossin":
        det_sin = D.det_sin_nb

        @njit(fastmath=False, nogil=True, cache=False)
        def lat_nb(latitude_rad):
            s = det_sin(abs(latitude_rad))
            return 1.0 + 0.4 * s * s

        def lat_py(latitude_rad: float) -> float:
            s = D.det_sin_py(abs(float(latitude_rad)))
            return 1.0 + 0.4 * s * s
        MK.compute_latitude_multiplier = lat_nb
        PATCHED.append("game.economy.market.compute_latitude_multiplier")
        import game.ai.layers as L
        import game.space.missions as M
        for mod in (K, L, M):
            mod.compute_latitude_multiplier_rad = lat_py
            PATCHED.append(f"{mod.__name__}.compute_latitude_multiplier_rad")


def _digests(st) -> dict[str, str]:
    out = {}
    for k, v in vars(st).items():
        if isinstance(v, np.ndarray):
            out[k] = hashlib.sha1(np.ascontiguousarray(v).tobytes()).hexdigest()[:12]
    return out


def cmd_run(a) -> dict:
    from game.core.engine import SimulationCore
    import tools.run_headless as RH
    weekly = []
    cmds_week: list[str] = []
    orig_step = SimulationCore.step_week
    orig_ai = RH.evaluate_all_ai_countries

    def ai(snap, cids):
        cmds = orig_ai(snap, cids)
        cmds_week.append(hashlib.sha1(repr(cmds).encode()).hexdigest()[:12] + f":{len(cmds)}")
        return cmds

    def step(self, *args, **kw):
        r = orig_step(self, *args, **kw)
        st = self.state
        weekly.append({"week": int(st.current_week), "hash": st.compute_state_hash()[:16], "money": float(self.get_total_system_money()),
                       "tick_ms": float(self.last_tick_ms), "ai": cmds_week.pop() if cmds_week else "",
                       "digests": _digests(st)})
        return r
    SimulationCore.step_week = step
    RH.evaluate_all_ai_countries = ai
    final = {}
    if a.dump_final:
        orig_load = SimulationCore.load_scenario.__func__

        def load(cls, *args, **kw):
            core = orig_load(cls, *args, **kw)
            final["core"] = core
            return core
        SimulationCore.load_scenario = classmethod(load)
    t = time.perf_counter()
    res = RH.run_headless(str(ROOT / a.scenario), weeks=a.weeks, seed=a.seed, all_ai=a.all_ai)
    wall = time.perf_counter() - t
    res["all_ai"] = a.all_ai
    if a.dump_final:
        st = final["core"].state
        np.savez_compressed(a.dump_final, **{k: v for k, v in vars(st).items() if isinstance(v, np.ndarray) and v.dtype != object})
    fails = RH._check_smoke_assertions(res)
    keep = {k: res[k] for k in ("state_hash", "total_system_money", "total_system_money_start", "space_pop_end", "space_pop_start",
                                "earth_pop_end", "earth_pop_start") if k in res}
    keep["space_colonies"] = [{k: c[k] for k in ("code", "pop_start", "pop_end", "pop_max")} for c in res.get("space_colonies", [])]
    return {"variant": a.variant, "patched": PATCHED, "scenario": a.scenario, "weeks": a.weeks, "seed": a.seed, "all_ai": a.all_ai,
            "smoke_failures": fails, "wall_s": round(wall, 1), "result": keep, "weekly": weekly}


def _loop(core, weeks: int, all_ai: bool) -> None:
    from game.ai import evaluate_all_ai_countries
    for _ in range(weeks):
        if all_ai:
            core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(int(core.state.country_id.shape[0])))))
        core.step_week()


def cmd_resume(a) -> dict:
    from game.core.engine import SimulationCore
    from game.core.persistence import load_simulation, save_simulation
    c1 = SimulationCore.load_scenario(str(ROOT / a.scenario), seed=a.seed)
    _loop(c1, a.weeks, a.all_ai)
    cont = c1.state.compute_state_hash()
    c2 = SimulationCore.load_scenario(str(ROOT / a.scenario), seed=a.seed)
    _loop(c2, a.save_week, a.all_ai)
    with tempfile.TemporaryDirectory() as d:
        p = save_simulation(c2, Path(d) / "mid.sav")
        c3 = load_simulation(p)
        _loop(c3, a.weeks - a.save_week, a.all_ai)
    return {"variant": a.variant, "patched": PATCHED, "scenario": a.scenario, "seed": a.seed, "all_ai": a.all_ai, "weeks": a.weeks,
            "save_week": a.save_week, "continuous_hash": cont[:16], "resumed_hash": c3.state.compute_state_hash()[:16],
            "equal": cont == c3.state.compute_state_hash()}


def cmd_save(a) -> dict:
    """Write the week-K save of this variant (to be resumed by another variant)."""
    from game.core.engine import SimulationCore
    from game.core.persistence import save_simulation
    c = SimulationCore.load_scenario(str(ROOT / a.scenario), seed=a.seed)
    _loop(c, a.save_week, a.all_ai)
    save_simulation(c, a.save_out)
    return {"variant": a.variant, "save_week": a.save_week, "hash": c.state.compute_state_hash()[:16]}


def cmd_cross(a) -> dict:
    """Load a save written by another variant and continue with this one."""
    from game.core.persistence import load_simulation
    c = load_simulation(a.save_from)
    _loop(c, a.weeks - a.save_week, a.all_ai)
    return {"variant": a.variant, "patched": PATCHED, "loaded_save_week": a.save_week, "weeks": a.weeks, "final_hash": c.state.compute_state_hash()[:16]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["run", "resume", "save", "cross"])
    ap.add_argument("--variant", required=True)
    ap.add_argument("--scenario", required=True)
    ap.add_argument("--weeks", type=int, default=400)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--all-ai", action="store_true")
    ap.add_argument("--save-week", type=int, default=200)
    ap.add_argument("--save-out", type=Path)
    ap.add_argument("--save-from", type=Path)
    ap.add_argument("--dump-final", type=Path, help="run mode: save the final state arrays (npz) for value comparison")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    install(a.variant)
    res = {"run": cmd_run, "resume": cmd_resume, "save": cmd_save, "cross": cmd_cross}[a.mode](a)
    res["numba_cache_dir"] = "<temp, fresh per run>"
    a.out.write_text(json.dumps(res), encoding="utf-8")
    print(json.dumps({k: v for k, v in res.items() if k != "weekly"})[:600])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
