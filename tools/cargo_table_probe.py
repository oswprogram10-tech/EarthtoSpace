"""Who fills the table of cargo in flight (escrow_status), and what does a full table stop? Measures only: no rule is changed.

    .venv\\Scripts\\python tools/cargo_table_probe.py --seed 777 --player 4 --weeks 3000 --out run.npz

Plain 2035 game, the AI leads every country but --player. Every week is written down per region and strategic good: rows, stock,
cargo in flight, arrivals, what a full store threw away (measured around stage 1), inputs asked and received, people. Every
cargo that leaves is written down with its source: ``reorder`` (stage 4 section 4, same market) or ``route`` (section 5, two
markets). A cargo refused for want of a free row is found by running the same week's stage 4 on a copy of the state with a longer
table: a full table frees no row within stage 4, so the real departures must be the first part of the copy's (checked every time).

--save-every N keeps a save every N weeks, --load starts from one, --grow ROWS lengthens the table (the added rows are marked
delivered, so rows are chosen exactly as before until 1024 are really in flight): the "what if it had never been full" run.
"""

from __future__ import annotations

import argparse
import copy
import os
import sys
from pathlib import Path

os.environ.setdefault("EARTHTOSPACE_SIM_THREADS", "1")
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from game.ai import evaluate_all_ai_countries  # noqa: E402
from game.core import engine as E  # noqa: E402
from game.core.constants import ESCROW_DELIVERED, ESCROW_IN_TRANSIT, STRATEGIC_MARKET_END, STRATEGIC_MARKET_START  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402

G0, NG = STRATEGIC_MARKET_START, STRATEGIC_MARKET_END - STRATEGIC_MARKET_START
DEP = ("week", "blocked", "route", "orig", "dest", "good", "qty", "money", "stock", "flying", "cap", "buyer")


def grow(st, rows: int) -> None:
    """Lengthen every escrow_* column; the new rows are finished ones, taken only when no old row is free."""
    n = int(st.escrow_status.shape[0])
    for name in [f for f in st.__dataclass_fields__ if f.startswith("escrow_")]:
        a = getattr(st, name)
        if isinstance(a, np.ndarray) and a.shape[:1] == (n,):
            pad = np.zeros((rows - n, *a.shape[1:]), dtype=a.dtype)
            if name == "escrow_status":
                pad[:] = ESCROW_DELIVERED
            elif name in ("escrow_edge_id", "escrow_origin_region", "escrow_dest_region", "escrow_good_id", "escrow_path_edges"):
                pad[:] = -1
            setattr(st, name, np.concatenate([a, pad]))


def flying(st) -> np.ndarray:
    out = np.zeros((st.region_id.shape[0], NG))
    live = np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT)
    g = st.escrow_good_id[live].astype(int) - G0
    ok = (g >= 0) & (g < NG)
    np.add.at(out, (st.escrow_dest_region[live][ok], g[ok]), st.escrow_qty[live][ok])
    return out


def departures(st, first_id: int) -> list[tuple]:
    live = np.flatnonzero((st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_cargo_id >= first_id))
    return [(int(st.escrow_origin_region[i]), int(st.escrow_dest_region[i]), int(st.escrow_good_id[i]), float(st.escrow_qty[i]),
             float(st.escrow_amount_money[i]), int(st.escrow_buyer_entity_id[i] & 0xFFFFFFFF))
            for i in live[np.argsort(st.escrow_cargo_id[live])]]


class Probe:
    def __init__(self, st) -> None:
        self.dep, self.week, self.cols, self.peak = [], None, {}, 0
        self.real1, self.real4 = E.stage1_clear_escrows, E.stage4_clear_markets_and_trade
        E.stage1_clear_escrows, E.stage4_clear_markets_and_trade = self.stage1, self.stage4

    def put(self, name: str, value) -> None:
        self.cols.setdefault(name, []).append(np.array(value))

    def stage1(self, st):
        """The kernel's own rule for a full store, repeated outside it: what arrives above the capacity is gone."""
        room = np.maximum(0.0, st.region_stockpile_max[:, :NG] - st.region_stockpile[:, :NG])
        flags = self.real1(st)
        arrived = np.zeros((st.region_id.shape[0], NG))
        for i in np.flatnonzero(flags == 1):
            g = int(st.escrow_good_id[i]) - G0
            if 0 <= g < NG:
                arrived[int(st.escrow_dest_region[i]), g] += float(st.escrow_qty[i])
        capped = st.region_stockpile_max[:, :NG] > 0.0
        self.put("arrived", arrived)
        self.put("wasted", np.where(capped, np.maximum(0.0, arrived - room), 0.0))
        self.put("lost_rows", int((flags == 2).sum()))
        return flags

    def stage4(self, st, *a, **k):
        week, first, rows = int(st.current_week), int(st.escrow_next_cargo_id), int(st.escrow_status.shape[0])
        live = int((st.escrow_status == ESCROW_IN_TRANSIT).sum())
        fly, stock, cap = flying(st), st.region_stockpile[:, :NG].copy(), st.region_stockpile_max[:, :NG].copy()
        self.put("wanted", st.region_reorder_req[:, :NG])
        twin = None
        if live > rows - 300:
            twin = copy.deepcopy((st, a, k))
            grow(twin[0], rows + 2048)
            self.real4(twin[0], *twin[1], **twin[2])
        out = self.real4(st, *a, **k)
        done, all_ = departures(st, first), None
        if twin is not None:
            all_ = departures(twin[0], first)
            assert all_[:len(done)] == done, f"week {week}: the copy's departures do not begin with the real ones"
            assert len(all_) == len(done) or live + len(done) == rows, "a cargo was refused although a row was free"
        run = fly.copy()
        for n, (o, d, g, q, money, buyer) in enumerate(all_ or done):
            s = g - G0
            strat = 0 <= s < NG
            route = int(st.region_market_id[o]) != int(st.region_market_id[d])
            self.dep.append((week, n >= len(done), route, o, d, g, q, money, stock[d, s] if strat else np.nan,
                             run[d, s] if strat else np.nan, cap[d, s] if strat else np.nan, buyer))
            if strat:
                run[d, s] += q
        return out

    def after(self, st) -> None:
        nr = st.region_id.shape[0]
        live = np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT)
        rows, wait = np.zeros((nr, NG + 1), dtype=int), np.zeros(nr, dtype=int)
        g = st.escrow_good_id[live].astype(int) - G0
        np.add.at(rows, (st.escrow_dest_region[live], np.where((g >= 0) & (g < NG), g, NG)), 1)
        np.add.at(wait, st.escrow_dest_region[live], st.escrow_waiting_window[live] == 1)
        ask, got = np.zeros((nr, NG)), np.zeros((nr, NG))
        for sl in range(4):
            gid = st.bldg_in_good_ids[:, sl].astype(int) - G0
            ok = (gid >= 0) & (gid < NG)
            np.add.at(ask, (st.bldg_region_id[ok], gid[ok]), st.bldg_submitted_in_qty[ok, sl])
            np.add.at(got, (st.bldg_region_id[ok], gid[ok]), np.minimum(st.bldg_alloc_in_qty[ok, sl], st.bldg_submitted_in_qty[ok, sl]))
        people = np.zeros(nr)
        np.add.at(people, st.pop_region_id[st.pop_size > 0], st.pop_size[st.pop_size > 0])
        for name, v in (("rows", rows), ("waiting", wait), ("stock", st.region_stockpile[:, :NG]), ("cap", st.region_stockpile_max[:, :NG]),
                        ("flying", flying(st)), ("ask", ask), ("got", got), ("people", people), ("deaths", st.region_weekly_deaths),
                        ("owner", st.region_owner_country_id), ("treasury", st.country_treasury[:6]), ("table", len(live)),
                        ("routes", int((st.route_active == 1).sum()))):
            self.put(name, v)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", type=int, default=777)
    ap.add_argument("--player", type=int, default=4, help="index of the country the AI does not lead")
    ap.add_argument("--weeks", type=int, default=3000, help="last week to play to")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--save-every", type=int, default=0)
    ap.add_argument("--load", type=Path)
    ap.add_argument("--grow", type=int, default=0)
    ap.add_argument("--no-ai", action="store_true", help="no country is led by the AI")
    ap.add_argument("--jitter", type=int, default=0, help="move every treasury by up to 0.01%% at the start, by this number: "
                    "different --seed values alone often play the very same game, so they are no independent sample")
    a = ap.parse_args()
    core = load_simulation(a.load) if a.load else E.SimulationCore.load_scenario(ROOT / "data" / "scenario_2035.json", seed=a.seed)
    core.set_player_country(a.player)
    st = core.state
    if a.jitter:
        st.country_treasury *= 1.0 + 1e-4 * np.random.default_rng(a.jitter).uniform(-1.0, 1.0, st.country_treasury.shape)
    if a.grow:
        grow(st, a.grow)
    probe, begin = Probe(st), int(st.current_week)
    while int(st.current_week) < a.weeks:
        others = [c for c in range(int(st.country_id.shape[0])) if c != a.player and not a.no_ai]
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), others))
        core.step_week()
        probe.after(st)
        if a.save_every and int(st.current_week) % a.save_every == 0:
            save_simulation(core, a.out.with_name(f"{a.out.stem}_w{int(st.current_week)}.sav"))
    cols = {k: np.stack(v) if np.ndim(v[0]) else np.array(v) for k, v in probe.cols.items()}
    np.savez_compressed(a.out, begin=begin, regions=np.array([st.region_idx_to_code[r] for r in range(st.region_id.shape[0])]),
                        dep=np.array(probe.dep, dtype=float), dep_names=np.array(DEP), hash=str(core.get_state_hash()), **cols)
    t = cols["table"]
    limit = int(st.escrow_status.shape[0])
    print(f"seed {a.seed} player {a.player} weeks {begin}..{a.weeks} rows {limit}: full weeks {int((t >= limit).sum())}, "
          f"weeks with 1024 or more {int((t >= 1024).sum())}, peaks {[int(t[i:i + 250].max()) for i in range(0, len(t), 250)]}, hash {core.get_state_hash()[:16]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
