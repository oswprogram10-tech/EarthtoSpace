"""ETS-M5B-ROUTE-BOARDING-R3: who boards which leg, week by week, in one game (reads the game, changes nothing).

    python tools/m5b_route_boarding_r3_replay.py --arm B --seed 42 --first 2895 --last 2966 --follow 91132,92220,91398 --out DIR

Weeks are the numbers at the START of the week (``week``) and, as the Windows review writes them, at its END (``week_end`` = week + 1).
queue.csv    every cargo that stood ready for a leg with a shared limit in that week, in the order the cargo rule asked them: its table row,
             permanent id, good, class (essential goes first), sent, ready for this leg since, how much room was left when it was asked, boarded or not
follow.csv   the cargoes of --follow, every step from sending to the store
hubs.csv     every settlement in space, every week: people, power, life support, and for food, grain, ice, propellants and fuel: store, limit,
             landed, stored, thrown away, needed and received by power, cooling and life support, on the way
outlook.csv  is the outlook of rule B the same cargo rule? asked at the end of each week for the next one: boardings and landings foreseen
             and what then really happened"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
GOODS = {47: "food", 48: "grain", 49: "ice", 50: "propellants", 52: "fuel"}
ESSENTIAL = (47, 48, 49, 50, 52, 57, 58)


def write(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, list(rows[0]) if rows else ["nothing"], lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def frozen(a, core, everyone, name) -> int:
    """The same table, the same windows and limits, three orders: which week every cargo boards each leg and lands."""
    from game.ai import evaluate_all_ai_countries
    from game.core.constants import ESCROW_DELIVERED, ESCROW_IN_TRANSIT
    from game.economy.boarding import READY, ROWS, SENT, advance

    st, rows = core.state, {}
    while st.current_week < a.frozen:
        if a.ai == "on":
            core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), everyone))
        core.step_week()
    for word, by in (("rows", ROWS), ("sent", SENT), ("ready", READY)):
        status, eta, edge, hop, wait = (x.copy() for x in (st.escrow_status, st.escrow_eta_week, st.escrow_edge_id, st.escrow_current_hop, st.escrow_waiting_window))
        used, flags = np.zeros_like(st.edge_capacity_max), np.zeros(status.size, np.int8)
        for w in range(a.frozen, a.last + 1):
            used[:] = 0
            was = eta.copy()
            advance(by, w, status, st.escrow_cargo_id, st.escrow_good_id, eta, edge, st.escrow_qty, st.escrow_path_edges, st.escrow_path_len, hop, wait,
                    st.edge_transit_weeks, st.edge_synodic_weeks, st.edge_window_offset, st.edge_capacity_max, used, flags)
            for i in np.flatnonzero(status == ESCROW_IN_TRANSIT):
                g, k = int(st.escrow_good_id[i]), (int(st.escrow_cargo_id[i]), int(i))
                r = rows.setdefault(k, {"uid": k[0], "row": k[1], "good": GOODS.get(g, g), "essential": int(g in ESSENTIAL), "destination": name(st.escrow_dest_region[i]),
                                        "amount": round(float(st.escrow_qty[i]), 4), "leg_now": int(st.escrow_current_hop[i]) + 1, "of": int(st.escrow_path_len[i]),
                                        "ready_since": int(st.escrow_eta_week[i]), "waiting": int(st.escrow_waiting_window[i])})
                if flags[i]:
                    r[f"{word}_lands"] = w if flags[i] == 1 else "lost"
                    status[i] = ESCROW_DELIVERED
                elif eta[i] != was[i]:
                    r[f"{word}_boards"] = (r.get(f"{word}_boards", "") + f" {int(hop[i]) + 1}:{w}").strip()
    full = [{**{k: "" for x in ("rows", "sent", "ready") for k in (f"{x}_boards", f"{x}_lands")}, **r} for r in sorted(rows.values(), key=lambda r: r["uid"])]
    head = ["uid", "row", "good", "essential", "destination", "amount", "leg_now", "of", "ready_since", "waiting"]
    a.out.mkdir(parents=True, exist_ok=True)
    write(a.out / f"frozen.{a.seed}.W{a.frozen}.csv", [{k: r[k] for k in head + [k for k in r if k not in head]} for r in full])
    print(len(full), "cargoes; another landing week than by rows:", {x: sum(r[f"{x}_lands"] != r["rows_lands"] for r in full) for x in ("sent", "ready")})
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--arm", default="B")
    p.add_argument("--scenario", default="scenario_2035")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--ai", choices=("on", "off"), default="on")
    p.add_argument("--first", type=int, required=True)
    p.add_argument("--last", type=int, required=True)
    p.add_argument("--edges", default="", help="only these legs in queue.csv")
    p.add_argument("--follow", default="")
    p.add_argument("--switch", type=int, default=0, help="play plain B until the start of this week, then the arm: both games are one until then")
    p.add_argument("--swap", default="", help="UID,UID,WEEK: before that week the two cargoes change rows, nothing else: what if only these two were asked the other way round")
    p.add_argument("--frozen", type=int, default=0, help="no game: the cargo table of plain B at the start of this week, nothing sent any more, in all three orders")
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    import game.core.engine as E
    from game.ai import evaluate_all_ai_countries
    from game.core.constants import ESCROW_IN_TRANSIT, LOCAL_HABITATION, LOCAL_OXYGEN, STOCKPILE_OFFSET, TIER_LIFE_SUPPORT
    from game.economy.escrow import _phase_penalty_escrow
    from game.economy.route_intake import inbound_on

    core = E.SimulationCore.load_scenario(ROOT / "data" / f"{a.scenario}.json", seed=a.seed, m5b_route_intake="B" if a.switch or a.frozen else a.arm if a.arm != "OFF" else False)
    core.set_player_country(0)
    st, real, sent, queue, follow, hubs, outlook = core.state, E.stage1_clear_escrows, {}, [], [], [], []
    name = lambda r: str(st.region_idx_to_code[int(r)])  # noqa: E731
    mine, edges = {int(x) for x in a.follow.split(",") if x}, {int(x) for x in a.edges.split(",") if x}
    seen, box = {}, {}

    def stage1(s):
        w = int(s.current_week)
        live = np.flatnonzero(s.escrow_status == ESCROW_IN_TRANSIT)
        eta, wait, hop, store = s.escrow_eta_week.copy(), s.escrow_waiting_window.copy(), s.escrow_current_hop.copy(), s.region_stockpile.copy()
        flags = real(s)
        box["landed"], box["stored"] = np.zeros_like(s.region_stockpile), s.region_stockpile - store
        for i in np.flatnonzero(flags == 1):
            g = int(s.escrow_good_id[i]) - STOCKPILE_OFFSET
            if 0 <= g < store.shape[1]:
                box["landed"][int(s.escrow_dest_region[i]), g] += float(s.escrow_qty[i])
        if w < a.first:
            return flags
        stood = [int(i) for i in live if flags[i] == 0 and (wait[i] == 1 or s.escrow_current_hop[i] != hop[i])]
        boards = {i: s.escrow_waiting_window[i] == 0 for i in stood}
        if "foreseen" in box:
            want, lands = box.pop("foreseen")
            got = np.zeros_like(want)
            for i in stood:
                if boards[i]:
                    got[int(s.escrow_edge_id[i])] += np.float32(s.escrow_qty[i])
            landed = {int(s.escrow_cargo_id[i]) for i in np.flatnonzero(flags == 1)}
            outlook.append({"week": w, "week_end": w + 1, "legs_boarded": int((got > 0).sum()), "legs_with_another_amount": int((np.abs(got - want) > 1e-3).sum()),
                            "cargo_landed": len(landed), "landed_not_as_foreseen": len(landed ^ lands)})
        used = {}
        order = sorted(stood, key=lambda i: core_order(s, w, eta, i))
        for i in order:
            e, g = int(s.escrow_edge_id[i]), int(s.escrow_good_id[i])
            left = float(s.edge_capacity_max[e]) - used.get(e, 0.0)
            if boards[i]:
                used[e] = used.get(e, 0.0) + float(np.float32(s.escrow_qty[i]))
            opened = _phase_penalty_escrow(w, int(s.edge_window_offset[e]), int(s.edge_synodic_weeks[e])) < 0.35
            if edges and e not in edges or not (opened or int(s.escrow_cargo_id[i]) in mine):
                continue
            queue.append({"week": w, "week_end": w + 1, "edge": e, "from": name(s.edge_from_region[e]), "to": name(s.edge_to_region[e]), "window_open": int(opened),
                          "capacity": float(s.edge_capacity_max[e]), "row": i, "uid": int(s.escrow_cargo_id[i]), "good": GOODS.get(g, g), "essential": int(g in ESSENTIAL),
                          "destination": name(s.escrow_dest_region[i]), "amount": round(float(s.escrow_qty[i]), 4), "sent": sent.get(int(s.escrow_cargo_id[i]), ""),
                          "ready_since": int(eta[i]), "new_this_week": int(wait[i] == 0), "room_when_asked": round(left, 4), "boarded": int(boards[i])})
        for i in live:
            uid = int(s.escrow_cargo_id[i])
            if uid in mine:
                now = (int(s.escrow_current_hop[i]), int(s.escrow_waiting_window[i]), int(flags[i]))
                if seen.get(uid) != now:
                    r, g = int(s.escrow_dest_region[i]), int(s.escrow_good_id[i]) - STOCKPILE_OFFSET
                    what = "landed" if flags[i] == 1 else "lost" if flags[i] == 2 else "waits for the leg" if now[1] else "boards the leg"
                    follow.append({"week": w, "week_end": w + 1, "uid": uid, "good": GOODS.get(g + STOCKPILE_OFFSET, g), "amount": round(float(s.escrow_qty[i]), 4),
                                   "leg": now[0] + 1, "of": int(s.escrow_path_len[i]), "edge": int(s.escrow_edge_id[i]), "event": what, "row": int(i),
                                   "next_arrival": int(s.escrow_eta_week[i]) if what == "boards the leg" else "", "destination": name(r),
                                   "store_before": round(float(store[r, g]), 4), "store_limit": float(s.region_stockpile_max[r, g]),
                                   "stored": round(float(box["stored"][r, g]), 4) if flags[i] == 1 else ""})
                    seen[uid] = now
        return flags

    def core_order(s, w, eta, i):
        """The order of the rule that is on: class, then the table row (the normal game) or the key of the candidate."""
        first = 0 if int(s.escrow_good_id[i]) in ESSENTIAL else 1
        by = s.m5b_route_intake.get("boarding", "") if s.m5b_route_intake else ""
        uid = int(s.escrow_cargo_id[i])
        return (first, uid) if by == "sent" else (first, int(eta[i]), uid) if by == "ready" else (first, i)

    everyone = list(range(len(st.country_id)))
    if a.frozen:
        return frozen(a, core, everyone, name)
    E.stage1_clear_escrows = stage1
    swap = [int(x) for x in a.swap.split(",")] if a.swap else []
    while st.current_week <= a.last:
        if swap and st.current_week == swap[2]:
            one, two = (int(np.flatnonzero((st.escrow_cargo_id == u) & (st.escrow_status == ESCROW_IN_TRANSIT))[0]) for u in swap[:2])
            for n in (n for n in dir(st) if n.startswith("escrow_")):
                x = getattr(st, n)
                if isinstance(x, np.ndarray) and x.shape[:1] == st.escrow_status.shape:
                    x[[one, two]] = x[[two, one]]
            box.pop("foreseen", None)
        if a.switch and st.current_week == a.switch:
            from game.economy.route_intake import BOARDING

            st.m5b_route_intake |= {"boarding": BOARDING[a.arm]} if a.arm in BOARDING else {}
            box.pop("foreseen", None)  # that outlook was asked under the old order
        if a.ai == "on":
            core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), everyone))
        w, n0 = int(st.current_week), int(st.escrow_next_cargo_id)
        core.step_week()
        for k in range(n0, int(st.escrow_next_cargo_id)):
            sent[k] = w
            if k in mine:
                i = int(np.flatnonzero((st.escrow_cargo_id == k) & (st.escrow_status == ESCROW_IN_TRANSIT))[0])
                follow.append({"week": w, "week_end": w + 1, "uid": k, "good": GOODS.get(int(st.escrow_good_id[i])), "amount": round(float(st.escrow_qty[i]), 4), "leg": 1,
                               "of": int(st.escrow_path_len[i]), "edge": int(st.escrow_edge_id[i]), "event": f"sent from {name(st.escrow_origin_region[i])}", "row": i,
                               "next_arrival": int(st.escrow_eta_week[i]), "destination": name(st.escrow_dest_region[i]), "store_before": "", "store_limit": "", "stored": ""})
        if w < a.first - 1:
            continue
        if inbound_on(st):
            from game.economy.inbound_fast import look_ahead

            # end of week w, the clock already shows w + 1: ask as the market of week w would, everything sent in it included
            st.current_week -= 1
            try:
                ahead = look_ahead(st)
            finally:
                st.current_week += 1
            box["foreseen"] = (ahead.booked[0, 1].copy() if ahead.booked.shape[1] > 1 else np.zeros_like(st.edge_capacity_max),
                               {int(st.escrow_cargo_id[i]) for i in np.flatnonzero(ahead.land == w + 1)})
        if w < a.first:
            continue
        people = np.bincount(st.pop_region_id, weights=st.pop_size, minlength=len(st.region_id))
        plant = st.bldg_tier <= TIER_LIFE_SUPPORT
        for r in np.flatnonzero(st.region_has_atmosphere == 0):
            row = {"week": w, "week_end": w + 1, "settlement": name(r), "people": int(people[r]), "sol": round(float((st.pop_sol * st.pop_size)[st.pop_region_id == r].sum() / max(1.0, people[r])), 3),
                   # 1 = every plant for power, cooling and life support had what it needs / oxygen, water, food and housing reached everybody
                   "plants": round(float(st.bldg_efficiency[plant & (st.bldg_region_id == r) & (st.bldg_level > 0)].min(initial=1.0)), 4),
                   "life_support": round(1.0 - float(np.clip(st.region_local_goods[r, LOCAL_OXYGEN:LOCAL_HABITATION + 2, 3].max(), 0, 1)), 4)}
            for g, n in GOODS.items():
                k = g - STOCKPILE_OFFSET
                hit = (st.bldg_in_good_ids == g) & (plant & (st.bldg_region_id == r))[:, None]
                way = (st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_dest_region == r) & (st.escrow_good_id == g)
                row |= {f"{n}_store": round(float(st.region_stockpile[r, k]), 3), f"{n}_limit": float(st.region_stockpile_max[r, k]), f"{n}_landed": round(float(box["landed"][r, k]), 3),
                        f"{n}_thrown_away": round(float(box["landed"][r, k] - box["stored"][r, k]), 3), f"{n}_needed": round(float(st.bldg_submitted_in_qty[hit].sum()), 4),
                        f"{n}_received": round(float(st.bldg_alloc_in_qty[hit].sum()), 4), f"{n}_on_the_way": round(float(st.escrow_qty[way].sum()), 3)}
            hubs.append(row)
    a.out.mkdir(parents=True, exist_ok=True)
    tag = f"{a.arm}.{a.seed}.W{a.first}-{a.last}" + (f".from{a.switch}" if a.switch else "") + (".swap" + "-".join(map(str, swap)) if swap else "")
    for n, rows in (("queue", queue), ("follow", follow), ("hubs", hubs), ("outlook", outlook)):
        write(a.out / f"{n}.{tag}.csv", rows)
    print(json.dumps({"arm": a.arm, "seed": a.seed, "weeks": [a.first, a.last], "hash": core.get_state_hash(), "queue_rows": len(queue),
                      "weeks_of_outlook": len(outlook), "weeks_not_as_foreseen": sum(1 for x in outlook if x["legs_with_another_amount"] or x["landed_not_as_foreseen"])}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
