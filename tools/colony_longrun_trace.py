"""Read-only weekly trace of every space colony over a long 2035 game (ETS-COLONY-LONGRUN-COLLAPSE-R1).

Records, for each airless region and week: population, births, deaths, net migration, oxygen / water / food, wages,
employment, building cash, stockpiles, cargo on the way, market prices, owner, market and treasury. Nothing is written
to the state: the hash with and without the trace is the same (--check-hash).

    python tools/colony_longrun_trace.py --weeks 9000 --seed 1000 --player 4 --out trace.npz
    python tools/colony_longrun_trace.py --weeks 9000 --seed 1000 --player 4 --ai --out trace.npz

--ai runs the AI for every country except --player (the player's country never has an AI, CLAUDE.md);
--all-ai runs it for the player's country as well (the same as run_headless --all-ai).
"""

from __future__ import annotations

import argparse
import json
import pickle
import sys
import time
from pathlib import Path

import numpy as np

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from game.ai import evaluate_all_ai_countries  # noqa: E402
from game.core.constants import (  # noqa: E402
    ESCROW_IN_TRANSIT,
    GOOD_COUNT,
    PROFESSION_COUNT,
    STOCKPILE_COUNT,
    STOCKPILE_OFFSET,
)
from game.core.engine import SimulationCore  # noqa: E402

FOOD_GOODS = [47, 48]  # grain, packaged food


class Trace:
    """Weekly rows; region rows for airless regions, building rows for the buildings standing there at the start."""

    def __init__(self, st) -> None:
        self.regions = np.flatnonzero(st.region_has_atmosphere == 0)
        self.bldgs = np.flatnonzero(np.isin(st.bldg_region_id, self.regions))
        self.meta = {
            "regions": [st.region_idx_to_code[int(r)] for r in self.regions],
            "region_idx": self.regions.tolist(),
            "bldg_idx": self.bldgs.tolist(),
            "bldg_key": [st.bldg_idx_to_key[int(b)] for b in self.bldgs],
            "bldg_region": st.bldg_region_id[self.bldgs].tolist(),
        }
        self.rows: dict[str, list] = {}
        self.prev_pop = np.array([int(st.pop_size[st.pop_region_id == r].sum()) for r in self.regions])
        self.events: list[dict] = []

    def _put(self, name: str, value) -> None:
        self.rows.setdefault(name, []).append(np.asarray(value))

    def record(self, core: SimulationCore) -> None:
        st = core.state
        rs, bs = self.regions, self.bldgs
        n_r = int(st.region_id.shape[0])
        by_r = lambda w: np.bincount(st.pop_region_id, weights=w, minlength=n_r)[rs]  # noqa: E731
        pop = by_r(st.pop_size).astype(np.int64)
        births, deaths = by_r(st.pop_weekly_births), by_r(st.pop_weekly_deaths)
        self._put("pop", pop)
        self._put("births", births.astype(np.int64))
        self._put("deaths", deaths.astype(np.int64))
        self._put("net_migration", pop - self.prev_pop - births.astype(np.int64) + deaths.astype(np.int64))
        self.prev_pop = pop
        w = np.maximum(st.pop_size, 0).astype(np.float64)
        tot = np.maximum(1.0, by_r(w))
        self._put("sol", by_r(w * st.pop_sol) / tot)
        self._put("basket_fulfil", by_r(w * st.pop_basket_fulfillment) / tot)
        self._put("pop_cash", by_r(st.pop_cash))
        self._put("food_order", by_r(st.pop_order_good_qty[:, FOOD_GOODS].sum(axis=1)))
        self._put("food_alloc", by_r(st.pop_alloc_good_qty[:, FOOD_GOODS].sum(axis=1)))
        self._put("local_goods", st.region_local_goods[rs].astype(np.float32))
        self._put("stock", st.region_stockpile[rs].astype(np.float32))
        self._put("reorder_req", st.region_reorder_req[rs].astype(np.float32))
        self._put("owner", st.region_owner_country_id[rs].copy())
        self._put("market", st.region_market_id[rs].copy())
        self._put("will_cap", np.stack([st.region_independence_will[rs], st.region_independence_cap[rs]], axis=1))
        self._put("turmoil", st.region_turmoil[rs].copy())
        transit = np.zeros((n_r, STOCKPILE_COUNT))
        es = np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT)
        g = st.escrow_good_id[es].astype(np.int64) - STOCKPILE_OFFSET
        ok = (g >= 0) & (g < STOCKPILE_COUNT)
        np.add.at(transit, (st.escrow_dest_region[es][ok], g[ok]), st.escrow_qty[es][ok])
        self._put("in_transit", transit[rs].astype(np.float32))
        self._put("price", st.market_current_price[st.region_market_id[rs]].astype(np.float32))
        for name in ("cash_reserve", "revenue", "input_cost", "wages_paid", "wage_rate", "employment_ratio",
                     "min_input_ratio", "is_bankrupt", "efficiency", "level", "throttle", "reserved_cash"):
            # wages of an abandoned base grow without a limit, past float32: keep them in float64
            self._put("b_" + name, getattr(st, "bldg_" + name)[bs].astype(np.float64 if name == "wage_rate" else np.float32))
        self._put("b_employed", st.bldg_employed_by_prof[bs].sum(axis=1))
        self._put("b_order", st.bldg_submitted_in_qty[bs].astype(np.float32))
        self._put("b_alloc", st.bldg_alloc_in_qty[bs].astype(np.float32))
        tre = np.full(24, np.nan)
        n_c = min(24, int(st.country_treasury.shape[0]))
        tre[:n_c] = st.country_treasury[:n_c]
        self._put("treasury", tre)
        # residents and jobs by profession; every building of the region counts, also those built later
        prof = st.pop_region_id.astype(np.int64) * PROFESSION_COUNT + st.pop_profession
        have = np.bincount(prof, weights=st.pop_size, minlength=n_r * PROFESSION_COUNT)
        self._put("prof_have", have.reshape(n_r, PROFESSION_COUNT)[rs].astype(np.int32))
        jobs, held = np.zeros((n_r, PROFESSION_COUNT), np.int64), np.zeros((n_r, PROFESSION_COUNT), np.int64)
        np.add.at(jobs, st.bldg_region_id, st.bldg_job_slots)
        np.add.at(held, st.bldg_region_id, st.bldg_employed_by_prof)
        self._put("prof_jobs", jobs[rs].astype(np.int32))
        self._put("prof_held", held[rs].astype(np.int32))
        # strategic goods made / wanted / bought by the region's buildings this week
        scale = st.bldg_level * st.bldg_employment_ratio.astype(np.float64) * st.bldg_efficiency * st.bldg_min_input_ratio
        made, want, got = (np.zeros((n_r, GOOD_COUNT)) for _ in range(3))
        for s in range(4):
            o, g_in = st.bldg_out_good_ids[:, s].astype(np.int64), st.bldg_in_good_ids[:, s].astype(np.int64)
            np.add.at(made, (st.bldg_region_id[o >= 0], o[o >= 0]), (st.bldg_out_qty_per_lvl[:, s] * scale)[o >= 0])
            np.add.at(want, (st.bldg_region_id[g_in >= 0], g_in[g_in >= 0]), st.bldg_submitted_in_qty[g_in >= 0, s])
            np.add.at(got, (st.bldg_region_id[g_in >= 0], g_in[g_in >= 0]), st.bldg_alloc_in_qty[g_in >= 0, s])
        span = slice(STOCKPILE_OFFSET, STOCKPILE_OFFSET + STOCKPILE_COUNT)
        self._put("made", made[rs][:, span].astype(np.float32))
        self._put("want", want[rs][:, span].astype(np.float32))
        self._put("got", got[rs][:, span].astype(np.float32))
        self._put("money", np.array([st.total_system_money(), st.tick_money_minted, st.tick_money_burned]))
        self._put("earth_stock", st.region_stockpile[: int(self.regions[0])].astype(np.float32))
        for ev in core.last_week_events:
            if "INDEPENDENCE" in str(ev.get("type", "")) or ev.get("type") == "SUBJECT_RELEASED":
                self.events.append({"week": int(st.current_week) - 1, **ev})

    def save(self, path: Path, **extra) -> None:
        self.meta.update(extra)
        self.meta["events"] = self.events
        np.savez_compressed(path, meta=json.dumps(self.meta, default=str), **{k: np.stack(v) for k, v in self.rows.items()})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default="data/scenario_2035.json")
    ap.add_argument("--weeks", type=int, default=9000)
    ap.add_argument("--seed", type=int, default=1000)
    ap.add_argument("--player", type=int, default=4)
    ap.add_argument("--ai", action="store_true")
    ap.add_argument("--all-ai", action="store_true")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--keep-state", default="", help="comma list of weeks whose whole state is pickled beside --out")
    ap.add_argument("--check-hash", action="store_true", help="also run without the trace and compare the hashes")
    a = ap.parse_args()

    def play(trace_on: bool):
        core = SimulationCore.load_scenario(a.scenario, seed=a.seed)
        core.set_player_country(a.player)
        tr = Trace(core.state) if trace_on else None
        money0 = float(core.get_total_system_money())
        keep = {int(x) for x in a.keep_state.split(",") if x} if trace_on else set()
        t0 = time.perf_counter()
        for w in range(a.weeks):
            if w in keep:
                Path(f"{a.out}.w{w}.pkl").write_bytes(pickle.dumps(core.state))
            if a.ai or a.all_ai:
                cids = [c for c in range(int(core.state.country_id.shape[0])) if a.all_ai or c != a.player]
                core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), cids))
            core.step_week()
            if tr is not None:
                tr.record(core)
                if (w + 1) % 500 == 0:
                    print(w + 1, f"{time.perf_counter() - t0:.0f}s", dict(zip(tr.meta["regions"], tr.rows["pop"][-1].tolist())), flush=True)
        return core, tr, abs(float(core.get_total_system_money()) - money0)

    core, tr, drift = play(True)
    h = core.get_state_hash()
    tr.save(a.out, state_hash=h, money_drift=drift, args=vars(a) | {"out": str(a.out)})
    print("hash", h, "money drift", drift)
    if a.check_hash:
        print("hash without trace equal:", play(False)[0].get_state_hash() == h)


if __name__ == "__main__":
    main()
