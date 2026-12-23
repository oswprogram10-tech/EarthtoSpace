"""Where do the 1024 rows of the cargo table go? Read-only diagnosis of the existing game (ETS-M5B-PAID-PRESTOCK-R2).

Plays the normal 2035 game with the AI (``--player`` is the one country it does not lead; ``--no-ai``: nobody is led) and writes
down for every cargo when it was sent, how long it flew and how long it stood waiting, and why:

  WINDOW   the next leg's launch window is closed           QUEUE    window open, this week's capacity already taken
  TOO_BIG  larger than the leg can ever carry in a week     CLOSED   the leg is closed (the cargo is lost, not kept)

``beyond_store`` counts cargo sent although what the store holds and what was already on its way would fill it: the refill orders
of a store count what is on its way (game/economy/orders.py), trade between two markets looks only at today's room in the store.

In a week in which the table is almost full the game is copied just before the step and the copy, with a longer table, plays that
one week too: what it sends and the game does not is exactly what the full table refused, and to whom. The game itself is never
touched (``--check`` plays it a second time without any of this and compares the hash).

``--more-rows N`` is a thought experiment: from the first almost full week on the table has N rows, to see how many the same
orders would need. ``--base BODY`` adds one uncrewed new base (``--mode`` control, A, P1 or P1A, game/space/supply_trial.py;
P1 also without a base).

    .venv\\Scripts\\python tools/m5b_cargo_slots.py --seed 777 --player 0 --weeks 3000 --json out.json
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import m5b_supply_compare as cmp  # noqa: E402  (sets the thread count before numpy loads)

import numpy as np  # noqa: E402

from game.core.constants import ESCROW_DELIVERED, ESCROW_IN_TRANSIT, GOOD_CODE_BY_ID, STOCKPILE_OFFSET  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.economy.escrow import _phase_penalty_escrow  # noqa: E402
from game.space.supply_trial import WINDOW_CLOSED  # noqa: E402
from tools.m5b_cargo_receipts import Receipts  # noqa: E402

NEAR = 100  # rows free or fewer: the copy with a longer table is played too


def _columns(st) -> list[str]:
    n = int(st.escrow_status.shape[0])
    return [k for k, v in vars(st).items() if k.startswith("escrow_") and isinstance(v, np.ndarray) and v.shape[:1] == (n,)
            and k != "escrow_settled_count_by_region"]


def longer(st, rows: int) -> None:
    """More rows at the end of the table (of a copy, or in the thought experiment), marked as used and done, not as EMPTY: the game
    takes an EMPTY row first, and the order of the rows decides who boards a full leg first. Marked as done they are taken only
    when every row of today's table is busy, so nothing changes before that week."""
    more = rows - int(st.escrow_status.shape[0])
    for k in _columns(st):
        v = getattr(st, k)
        setattr(st, k, np.concatenate([v, np.zeros((more, *v.shape[1:]), dtype=v.dtype)]))
    st.escrow_status[-more:] = ESCROW_DELIVERED


def _path(st, i: int) -> tuple:
    return tuple(int(e) for e in st.escrow_path_edges[i, int(st.escrow_current_hop[i]): int(st.escrow_path_len[i])])


def waiting(st) -> dict[int, str]:
    """Row -> why it stands still in the stage 1 about to run (QUEUE only if it is still there afterwards)."""
    out, week = {}, int(st.current_week)
    for i in np.flatnonzero((st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_waiting_window == 1)).tolist():
        e = _path(st, i)[0]
        cap = float(st.edge_capacity_max[e]) if e >= 0 else 0.0
        out[i] = ("CLOSED" if cap <= 0.0 else "TOO_BIG" if float(st.escrow_qty[i]) > cap + 1e-9 else
                  "WINDOW" if _phase_penalty_escrow(week, int(st.edge_window_offset[e]), int(st.edge_synodic_weeks[e])) >= WINDOW_CLOSED
                  else "QUEUE")
    return out


def groups(st) -> dict:
    """How many rows would be left if cargo that is the same in everything but amount and price stood in one row."""
    live = np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT).tolist()
    same, flying = defaultdict(list), 0
    for i in live:
        still = int(st.escrow_waiting_window[i]) == 1
        same[(int(st.escrow_origin_region[i]), int(st.escrow_dest_region[i]), int(st.escrow_good_id[i]), int(st.escrow_buyer_entity_id[i]),
              int(st.escrow_seller_entity_id[i]), _path(st, i), still, 0 if still else int(st.escrow_eta_week[i]))].append(i)
        flying += not still
    left = 0
    for k, rows in same.items():  # no joined row larger than the smallest leg still ahead of it
        most = min(float(st.edge_capacity_max[e]) for e in k[5])
        left += max(1, int(np.ceil(float(st.escrow_qty[rows].sum()) / most - 1e-9))) if most > 0.0 else len(rows)
    return {"rows": len(live), "flying": flying, "waiting": len(live) - flying, "joined": min(left, len(live))}


def flying_against_stores(st, kinds: dict) -> list:
    """For the ten (destination, good) with most rows: what is on its way against what the store can hold at all."""
    c, q, dup = Counter(), Counter(), Counter()
    for i in np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT).tolist():
        k = int(st.escrow_dest_region[i]), int(st.escrow_good_id[i])
        c[k] += 1
        q[k] += float(st.escrow_qty[i])
        dup[k] += kinds.get(int(st.escrow_cargo_id[i]), (0,) * 7)[5] is False
    out = []
    for (r, g), n in c.most_common(10):
        store = g >= STOCKPILE_OFFSET
        out.append({"to": st.region_idx_to_code[r], "good": GOOD_CODE_BY_ID[g].removeprefix("goods."), "rows": n, "from_other_markets": dup[r, g],
                    "on_the_way": round(q[r, g], 1), "store": round(float(st.region_stockpile_max[r, g - STOCKPILE_OFFSET]), 1) if store else None,
                    "in_store": round(float(st.region_stockpile[r, g - STOCKPILE_OFFSET]), 1) if store else None})
    return out


def standing_at(st) -> list:
    """The waiting rows by the leg they wait for: how much stands there against what the leg can carry in a week."""
    legs: dict = {}
    for i, w in waiting(st).items():
        e = _path(st, i)[0]
        x = legs.setdefault(e, {"leg": f"{st.region_idx_to_code[int(st.edge_from_region[e])]}>{st.region_idx_to_code[int(st.edge_to_region[e])]}",
                                "rows": 0, "amount": 0.0, "week_capacity": round(float(st.edge_capacity_max[e]), 1),
                                "window_every": int(st.edge_synodic_weeks[e]), "why": Counter(), "goods": Counter()})
        x["rows"] += 1
        x["amount"] = round(x["amount"] + float(st.escrow_qty[i]), 1)
        x["why"][w] += 1
        x["goods"][GOOD_CODE_BY_ID[int(st.escrow_good_id[i])].removeprefix("goods.")] += 1
    return sorted(({**x, "why": dict(x["why"]), "goods": dict(x["goods"].most_common(4))} for x in legs.values()), key=lambda x: -x["rows"])[:6]


def _top(c, st, n=8) -> list:
    return [[*(st.region_idx_to_code[k[0]], GOOD_CODE_BY_ID[k[1]].removeprefix("goods.")), v] for k, v in c.most_common(n)]


def play(seed: int, player: int, weeks: int, ai: bool = True, base: str = "", mode: str = "control", more: int = 0) -> dict:
    kw = {}
    if base or mode != "control":
        kw = {"m5b_frontier": str(cmp.policy_file(True, 1.0, Path(tempfile.mkdtemp()))), "m5b_supply_trial": "off" if mode == "control" else mode}
    core = SimulationCore.load_scenario(cmp.flow.SCENARIO, seed=seed, **kw)
    core.set_player_country(player)
    st, owner = core.state, cmp.Player(base, 60, True) if base else None
    size = int(st.escrow_status.shape[0])
    rec, last, tail = Receipts(st), int(st.escrow_next_cargo_id), None
    sent, stood, flown, series, refused, refused_q, near, full = {}, defaultdict(Counter), Counter(), [], Counter(), Counter(), 0, 0
    first, at_first, freed_in_full, given_in_full, longest = None, None, 0, Counter(), Counter()
    asked, held = Counter(), Counter()
    for week in range(weeks):
        core.enqueue_commands((cmp.others(core) if ai else []) + (owner.orders(core) if owner else []))
        why = waiting(st)
        ids = {i: int(st.escrow_cargo_id[i]) for i in why}
        rows = int(np.count_nonzero(st.escrow_status == ESCROW_IN_TRANSIT))
        twin = None
        if rows >= size - NEAR and st.escrow_status.shape[0] == size:
            near += 1
            if more:
                longer(st, more)
            else:
                twin = copy.deepcopy(core)
                longer(twin.state, 4 * size)
        with rec:
            core.step_week()
        if twin is not None:
            twin.step_week()
        for i, w in why.items():
            if int(st.escrow_cargo_id[i]) == ids[i] and int(st.escrow_status[i]) == ESCROW_IN_TRANSIT and int(st.escrow_waiting_window[i]) == 1:
                stood[ids[i]][w] += 1
        live = np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT)
        new = live[st.escrow_cargo_id[live] >= last]
        assert new.size == int(st.escrow_next_cargo_id) - last  # everything sent this week is still there when it ends
        onway = Counter()  # what is on its way without this week's new cargo
        for i in live.tolist():
            if int(st.escrow_cargo_id[i]) < last:
                onway[int(st.escrow_dest_region[i]), int(st.escrow_good_id[i])] += float(st.escrow_qty[i])
        for i in new.tolist():
            r, g = int(st.escrow_dest_region[i]), int(st.escrow_good_id[i])
            cap = float(st.region_stockpile_max[r, g - STOCKPILE_OFFSET]) if g >= STOCKPILE_OFFSET else 0.0
            o = int(st.escrow_origin_region[i])
            sent[int(st.escrow_cargo_id[i])] = (week, r, g, float(st.escrow_qty[i]), cap, bool(st.region_market_id[o] == st.region_market_id[r]),
                                                 cap > 0.0 and onway[r, g] + float(st.region_stockpile[r, g - STOCKPILE_OFFSET]) >= cap)
        is_full = live.size >= size and st.escrow_status.shape[0] == size
        full += is_full
        if twin is not None:
            t = twin.state
            extra = Counter()
            for i in np.flatnonzero((t.escrow_status == ESCROW_IN_TRANSIT) & (t.escrow_cargo_id >= last)).tolist():
                extra[int(t.escrow_dest_region[i]), int(t.escrow_good_id[i])] += 1
            extra.subtract(Counter((sent[int(c)][1], sent[int(c)][2]) for c in st.escrow_cargo_id[new]))
            extra = +extra
            if not is_full and extra:  # rows were left: only experiment A's own rule (few free rows: no small loads) can do that
                assert base and mode in ("A", "P1A"), (week, extra)
                held.update(extra)
                extra = Counter()
            refused.update(extra)
            if is_full:
                freed_in_full += len(rec.week)
                given_in_full.update(sent[int(c)][1] for c in st.escrow_cargo_id[new])
                for k in extra:
                    asked[k] += 1
                    longest[k] = max(longest[k], asked[k])
                for k in [k for k in asked if k not in extra]:
                    del asked[k]
        if is_full and first is None or week == weeks - 1 and at_first is None:
            first = week if is_full else None
            left = int(week)
            at_first = {"week": left, **groups(st), "to": flying_against_stores(st, sent), "waiting_for": dict(Counter(waiting(st).values())), "legs": standing_at(st), "age_median": float(np.median([left - sent[int(x)][0] if int(x) in sent else left
                        for x in st.escrow_cargo_id[live]])), "small": sum(1 for x in st.escrow_cargo_id[live] if int(x) in sent and sent[int(x)][4] > 0.0
                        and sent[int(x)][3] < 0.25 * sent[int(x)][4])}
        last = int(st.escrow_next_cargo_id)
        g = groups(st) if week % 10 == 0 else None
        series.append((live.size, new.size, len(rec.week), Counter(why.values()), g))
    done = {k: x for k, x in rec.ended.items() if k in sent}
    n = np.array([s[0] for s in series])
    life = {k: x.week - sent[k][0] for k, x in done.items()}
    # the table's load is weeks of row use: who used the rows, moving or standing
    use, still, count, qty, reasons, small = Counter(), Counter(), Counter(), Counter(), Counter(), Counter()
    for k, (w, r, g, q, cap, _m, _b) in sent.items():
        lived = (rec.ended[k].week if k in rec.ended else weeks) - w
        use[r, g] += lived
        still[r, g] += sum(stood[k].values())
        count[r, g] += 1
        qty[r, g] += q
        small[r, g] += cap > 0.0 and q < 0.25 * cap
        reasons.update(stood[k])
    total = max(1, sum(use.values()))
    left = {int(i) for i in st.escrow_cargo_id[st.escrow_status == ESCROW_IN_TRANSIT]}
    kinds = {}
    for name, same in (("reorder_same_market", True), ("trade_other_market", False)):
        rows = [x for k, x in done.items() if sent[k][5] == same and x.good >= STOCKPILE_OFFSET]
        kinds[name] = {"sent": sum(1 for x in sent.values() if x[5] == same and x[2] >= STOCKPILE_OFFSET), "landed": len(rows),
                       "accepted": round(sum(x.accepted for x in rows)), "overflow": round(sum(x.overflow for x in rows)),
                       "sent_beyond_store": sum(1 for x in sent.values() if x[5] == same and x[6]),
                       "row_weeks_beyond_store": sum((rec.ended[k].week if k in rec.ended else weeks) - x[0]
                                                     for k, x in sent.items() if x[5] == same and x[6]),
                       "nothing_fitted": sum(x.accepted <= 0.0 for x in rows),
                       "row_weeks": sum((rec.ended[k].week if k in rec.ended else weeks) - x[0] for k, x in sent.items() if x[5] == same and x[2] >= STOCKPILE_OFFSET)}
    joined = [s[4] for s in series if s[4]]
    end = [s for s in np.percentile(list(life.values()) or [0], [50, 90, 99, 100])]
    return {
        "seed": seed, "player": player, "ai": ai, "base": base, "mode": mode if base or mode != "control" else "", "weeks": weeks, "rows": int(st.escrow_status.shape[0]),
        "hash": core.get_state_hash() if not more else None, "errors": rec.errors[:5],
        "full_weeks": full, "near_full_weeks": near, "first_full_week": first, "peak": int(n.max()),
        "peaks_250": [int(n[i:i + 250].max()) for i in range(0, weeks, 250)],
        "sent": len(sent), "ended": len(rec.ended), "lost": sum(x.status == "LOST" for x in rec.ended.values()),
        "landed_full_store": sum(x.status != "LOST" and x.accepted <= 0.0 for x in rec.ended.values()), "in_flight_at_end": len(left),
        "accounted": len(sent) == len(done) + len(left & set(sent)),
        "life_weeks_p50_p90_p99_max": [float(x) for x in end],
        "row_weeks": total, "row_weeks_waiting": sum(still.values()), "waiting_reasons": dict(reasons),
        "stood_longest": max((sum(c.values()) for c in stood.values()), default=0),
        "never_can_leave": sum(1 for k in left if stood[k].get("TOO_BIG")),
        "store_goods": kinds, "general_goods_sent": sum(1 for x in sent.values() if x[2] < STOCKPILE_OFFSET),
        "refused_by_full_table": sum(refused.values()), "refused_to": _top(refused, st), "held_back_by_A": _top(held, st), "longest_refused_run": _top(longest, st, 5),
        "ended_in_full_weeks": freed_in_full,
        "in_full_weeks_sent_and_refused": {st.region_idx_to_code[r]: [given_in_full[r], sum(v for k, v in refused.items() if k[0] == r)]
                                           for r in range(int(st.region_id.shape[0])) if full},
        "at_first_full_or_end": at_first,
        "joined_peak": max(g["joined"] for g in joined), "rows_peak_same_weeks": max(g["rows"] for g in joined),
        "users": [{"to": st.region_idx_to_code[r], "good": GOOD_CODE_BY_ID[g].removeprefix("goods."), "share": round(v / total, 4), "sent": count[r, g],
                   "median_life": float(np.median([life[k] for k in life if sent[k][1] == r and sent[k][2] == g] or [0])),
                   "waiting_share": round(still[r, g] / max(1, v), 3), "mean_qty": round(qty[r, g] / count[r, g], 2),
                   "store": round(float(st.region_stockpile_max[r, g - STOCKPILE_OFFSET]), 1) if g >= STOCKPILE_OFFSET else None,
                   "below_quarter_store": small[r, g],
                   "same_market": sum(1 for x in sent.values() if x[1] == r and x[2] == g and x[5])} for (r, g), v in use.most_common(12)],
        "in_flight_250": [int(x) for x in n[::50]], "sent_250": [int(sum(s[1] for s in series[i:i + 250])) for i in range(0, weeks, 250)],
        "ended_250": [int(sum(s[2] for s in series[i:i + 250])) for i in range(0, weeks, 250)],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", type=int, default=1000)
    ap.add_argument("--weeks", type=int, default=3000)
    ap.add_argument("--player", type=int, default=4, help="index of the country the AI does not lead")
    ap.add_argument("--no-ai", action="store_true")
    ap.add_argument("--base", default="")
    ap.add_argument("--mode", choices=("control", "A", "P1", "P1A"), default="control")
    ap.add_argument("--more-rows", type=int, default=0)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--json", default="")
    a = ap.parse_args()
    x = play(a.seed, a.player, a.weeks, not a.no_ai, a.base, a.mode, a.more_rows)
    if a.check:
        kw = {}
        if a.base or a.mode != "control":
            kw = {"m5b_frontier": str(cmp.policy_file(True, 1.0, Path(tempfile.mkdtemp()))), "m5b_supply_trial": "off" if a.mode == "control" else a.mode}
        core = SimulationCore.load_scenario(cmp.flow.SCENARIO, seed=a.seed, **kw)
        core.set_player_country(a.player)
        owner = cmp.Player(a.base, 60, True) if a.base else None
        for _ in range(a.weeks):
            core.enqueue_commands((cmp.others(core) if not a.no_ai else []) + (owner.orders(core) if owner else []))
            core.step_week()
        x["same_as_unwatched"] = core.get_state_hash() == x["hash"]
    if a.json:
        Path(a.json).write_text(json.dumps(x, ensure_ascii=False, indent=1), encoding="utf-8")
    for k, v in x.items():
        if k == "users":
            for u in v:
                print("   ", u)
        else:
            print(f"{k}: {v}")
    return 1 if x["errors"] or x.get("same_as_unwatched") is False else 0


if __name__ == "__main__":
    raise SystemExit(main())
