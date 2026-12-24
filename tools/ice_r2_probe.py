"""One run of the ICE-R2 comparison (docs/ice_depletion_r2_report.md), written down week by week. Measures only.

    .venv\\Scripts\\python tools/ice_r2_probe.py --mode I+G --seed 777 --player 4 --jitter 1 --weeks 3000 --out run.npz

--mode 0 is the control (nothing switched on), --player -1 lets the AI lead every country. On top of tools/cargo_table_probe.py:
money of what landed, of what a full store threw away and of what is in flight; per leg what boarded, in how many loads, and what
was waiting for it; wages per base; levels per facility; the AI's building orders; what part G refused and why; time per week.
"""

from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from pathlib import Path

import numpy as np

import cargo_table_probe as P
from game.ai import evaluate_all_ai_countries
from game.core.commands import BuildModuleCommand
from game.core.constants import ESCROW_DELIVERED, ESCROW_IN_TRANSIT, ESCROW_LOST

G0, NG = P.G0, P.NG


class Probe(P.Probe):
    def __init__(self, st) -> None:
        super().__init__(st)
        self.where: dict[int, int] = {}  # cargo id -> leg it last boarded
        self.odd = Counter()

    def stage1(self, st):
        live = np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT)
        nr = st.region_id.shape[0]
        room = np.maximum(0.0, st.region_stockpile_max[:, :NG] - st.region_stockpile[:, :NG])
        good, dest = st.escrow_good_id[live].astype(int) - G0, st.escrow_dest_region[live].astype(int)
        qty, money = st.escrow_qty[live].copy(), st.escrow_amount_money[live].copy()
        buyer, seller = st.escrow_buyer_entity_id[live].copy(), st.escrow_seller_entity_id[live].copy()
        flags = super().stage1(st)
        f, ok = flags[live], (good >= 0) & (good < NG)
        paid, lost_money, refund = np.zeros((nr, NG)), np.zeros((nr, NG)), float(money[f == 2].sum())
        np.add.at(paid, (dest[ok & (f == 1)], good[ok & (f == 1)]), money[ok & (f == 1)])
        for i in np.flatnonzero(ok & (f == 1)):  # in the order the engine unloads them
            r, g = dest[i], good[i]
            if st.region_stockpile_max[r, g] > 0.0 and qty[i] > 0.0:
                gone = max(0.0, qty[i] - room[r, g])
                room[r, g] -= qty[i] - gone
                lost_money[r, g] += money[i] * gone / qty[i]
        self.put("paid", paid)
        self.put("paid_for_wasted", lost_money)
        self.put("settled", [int((f == 1).sum()), float(money[f == 1].sum()), int((f == 2).sum()), refund])
        # a load is the buyer's country's: did it land in a region that country owns, and was it finished exactly once?
        for i in np.flatnonzero(f == 1):
            self.odd["landed"] += 1
            self.odd["landed in a region of another country than the buyer's"] += int(buyer[i] >> 56) == 0 and int(buyer[i] & 0xFFFFFFFF) != int(st.region_owner_country_id[dest[i]])
            self.odd["not marked delivered"] += int(st.escrow_status[live[i]]) != ESCROW_DELIVERED
        self.odd["lost"] += int((f == 2).sum())
        self.odd["lost, not marked so"] += int((st.escrow_status[live[f == 2]] != ESCROW_LOST).sum())
        return flags

    def after(self, st) -> None:
        super().after(st)
        ne, nr = st.edge_id.shape[0], st.region_id.shape[0]
        live = np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT)
        ids, legs, wait = st.escrow_cargo_id[live], st.escrow_edge_id[live].astype(int), st.escrow_waiting_window[live] == 1
        loads, queue, queued = np.zeros(ne), np.zeros(ne), np.zeros(ne)
        now = {}
        for c, e, w, q in zip(ids.tolist(), legs.tolist(), wait.tolist(), st.escrow_qty[live].tolist()):
            if w:
                queue[e] += q
                queued[e] += 1
                now[c] = -1
            else:
                now[c] = e
                loads[e] += self.where.get(c, -2) != e
        self.where = now
        wages, levels = np.zeros(nr), st.bldg_level.astype(np.int16)
        np.add.at(wages, st.bldg_region_id, st.bldg_wages_paid)
        for name, v in (("leg_used", st.edge_capacity_used), ("leg_loads", loads), ("leg_queue", queue), ("leg_queued", queued),
                        ("escrow_money", float(st.escrow_amount_money[live].sum())), ("wages", wages), ("levels", levels),
                        ("money", float(st.total_system_money()))):
            self.put(name, v)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", default="0")
    ap.add_argument("--seed", type=int, default=777)
    ap.add_argument("--player", type=int, default=4, help="index of the country the AI does not lead, -1 none")
    ap.add_argument("--jitter", type=int, default=0, help="as in tools/cargo_table_probe.py")
    ap.add_argument("--weeks", type=int, default=3000)
    ap.add_argument("--no-ai", action="store_true")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    load = P.E.SimulationCore.load_scenario
    extra = {"m5b_ice_trial": a.mode} if a.mode != "0" else {}
    core = load(P.ROOT / "data" / "scenario_2035.json", seed=a.seed, **extra)
    core.set_player_country(max(a.player, 0))
    st = core.state
    if a.jitter:
        st.country_treasury *= 1.0 + 1e-4 * np.random.default_rng(a.jitter).uniform(-1.0, 1.0, st.country_treasury.shape)
    refused: list[tuple] = []
    try:
        from game.ai import supply_guard
    except ImportError:  # a control checkout without the experiment
        supply_guard = None
    if supply_guard is not None:
        real = supply_guard.refusal

        def refusal(snapshot, b, *x):
            why = real(snapshot, b, *x)
            if snapshot.supply_outlook is not None:
                refused.append((int(snapshot.current_week), int(b), ("", "gap", "now", "cash").index(why)))
            return why

        supply_guard.refusal = refusal
    probe, orders, spent = Probe(st), [], []
    others = [] if a.no_ai else [c for c in range(int(st.country_id.shape[0])) if c != a.player]
    while int(st.current_week) < a.weeks:
        t0 = time.perf_counter()
        cmds = evaluate_all_ai_countries(core.create_snapshot(), others)
        week = int(st.current_week)
        orders += [(week, c.country_id, c.site_id, c.module_type_id, c.priority) for c in cmds if isinstance(c, BuildModuleCommand)]
        core.enqueue_commands(cmds)
        core.step_week()
        spent.append(time.perf_counter() - t0)
        probe.after(st)
    cols = {k: np.stack(v) if np.ndim(v[0]) else np.array(v) for k, v in probe.cols.items()}
    cols = {k: v.astype(np.float32) if v.dtype == np.float64 and v.ndim > 1 else v for k, v in cols.items()}
    a.out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        a.out, begin=0, regions=np.array([st.region_idx_to_code[r] for r in range(st.region_id.shape[0])]),
        dep=np.array(probe.dep, dtype=np.float32), dep_names=np.array(P.DEP), hash=str(core.get_state_hash()), mode=a.mode,
        bldg_region=st.bldg_region_id, bldg_key=np.array(st.bldg_idx_to_key), edge_from=st.edge_from_region, edge_to=st.edge_to_region,
        edge_cap=st.edge_capacity_max, edge_synodic=st.edge_synodic_weeks, edge_offset=st.edge_window_offset,
        orders=np.array(json.dumps(orders)), refused=np.array(refused, dtype=np.int32).reshape(-1, 3), odd=np.array(json.dumps(probe.odd)),
        spent=np.array(spent, dtype=np.float32), **cols)
    print(f"mode {a.mode} seed {a.seed} player {a.player} jitter {a.jitter} weeks {a.weeks}: peak rows {int(cols['table'].max())}, "
          f"{1000 * np.mean(spent[20:]):.1f} ms a week, hash {core.get_state_hash()[:16]}, {dict(probe.odd)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
