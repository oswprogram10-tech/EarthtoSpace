"""Read-only audit of trade routes against launch windows. Changes nothing in the game.

    python docs/m5b_route_window_r1/audit.py SCENARIO SEED all|off WEEKS OUT.json [RESUME_WEEK]

(from the repository root). ``all`` = the AI plays every country, ``off`` = no AI. With RESUME_WEEK the game is saved
at that week, loaded again and played on: the final hash must equal the run without it.

A route is "closed" when the lane stored on it has a leg whose launch window is closed (the kernel's own test). A
strategic good leaves from the region pair the kernel picks that week, which can be another lane that is open.
"""
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

import game.core.engine as E  # noqa: E402
from game.ai.controller import evaluate_all_ai_countries  # noqa: E402
from game.core.constants import ESCROW_IN_TRANSIT, ESCROW_LOST, STRATEGIC_MARKET_START  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402
from game.economy.market import compute_phase_penalty  # noqa: E402

FUEL = 52
sc, seed, mode, weeks, out = sys.argv[1], int(sys.argv[2]), sys.argv[3], int(sys.argv[4]), sys.argv[5]
resume = int(sys.argv[6]) if len(sys.argv) > 6 else 0
core = E.SimulationCore.load_scenario(str(ROOT / f"data/scenario_{sc}.json"), seed=seed)
st = core.state
K, lanes, cargo, seen = Counter(), Counter(), {}, {}
gap = dict(money=0.0, escrow_money=0.0, escrow_qty=0.0)
names = {v: k for k, v in st.region_code_to_idx.items()}
# must stay 0 in every run
BAD = ("duplicate_routes", "cargo_id_twice", "cargo_settled_twice", "left_in_closed_window", "two_cargoes_one_route")
K.update({k: 0 for k in BAD})


def closed(st, e, w):
    return compute_phase_penalty(w, int(st.edge_window_offset[e]), int(st.edge_synodic_weeks[e])) >= 0.35


def key(st, i):
    return int(st.route_exporter_market[i]), int(st.route_importer_market[i]), int(st.route_good_id[i])


def check_routes(st, by):
    on = {int(i): key(st, i) for i in np.flatnonzero(st.route_active == 1)}
    ks = list(on.values())
    K["duplicate_routes"] += len(ks) - len(set(ks))
    K["reverse_pairs"] += sum((b, a, g) in set(ks) for a, b, g in ks) // 2
    K["opened_by_" + by] += sum(seen.get(i) != k for i, k in on.items())
    K["closed_by_" + by] += sum(on.get(i) != k for i, k in seen.items())
    seen.clear()
    seen.update(on)


stage1, stage4 = E.stage1_clear_escrows, E.stage4_clear_markets_and_trade


def on_stage1(st, *a, **k):
    on = {int(st.escrow_cargo_id[i]): i for i in np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT)}
    r = stage1(st, *a, **k)
    for q, i in on.items():
        x = cargo[q]
        if st.escrow_status[i] != ESCROW_IN_TRANSIT:
            K["cargo_settled_twice"] += "end" in x
            K["cargo_lost"] += int(st.escrow_status[i] == ESCROW_LOST)
            x["end"] = int(st.current_week)
            K["longest_voyage_weeks"] = max(K["longest_voyage_weeks"], x["end"] - x["week"])
        elif st.escrow_waiting_window[i] == 1 and "waited" not in x:
            x["waited"] = 1
            K["cargo_waited_at_hub"] += 1
    return r


def on_stage4(st, *a, **k):
    w = int(st.current_week)
    check_routes(st, "command")
    before, vol, first_id = dict(seen), st.route_volume.copy(), int(st.escrow_next_cargo_id)
    r = stage4(st, *a, **k)
    check_routes(st, "engine")
    sent = {}
    for i in np.flatnonzero((st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_cargo_id >= first_id)):
        o, d = int(st.escrow_origin_region[i]), int(st.escrow_dest_region[i])
        path = [int(e) for e in st.escrow_path_edges[i][: int(st.escrow_path_len[i])]]
        K["left_in_closed_window"] += closed(st, path[0], w)
        K["cargo_later_leg_closed"] += any(closed(st, e, w) for e in path[1:])
        cargo[int(st.escrow_cargo_id[i])] = dict(week=w, m=float(st.escrow_amount_money[i]), q=float(st.escrow_qty[i]))
        em, im = int(st.region_market_id[o]), int(st.region_market_id[d])
        # a store reorder stays in one market or one country; a route joins two countries' markets
        if em != im and int(st.escrow_buyer_entity_id[i]) != int(st.escrow_seller_entity_id[i]):
            sent.setdefault((em, im, int(st.escrow_good_id[i])), []).append((i, o, d, path))
    for i, x in before.items():
        if st.route_active[i] != 1:
            continue
        es = [int(e) for e in st.route_hop_edges[i][: max(1, int(st.route_hop_count[i]))]]
        shut = any(closed(st, e, w) for e in es)
        t = "fuel" if x[2] == FUEL else "other_strategic" if x[2] >= STRATEGIC_MARKET_START else "general"
        c = t + ("_closed_" if shut else "_open_")
        gain = float(st.market_current_price[x[1], x[2]] - st.market_current_price[x[0], x[2]]
                     - st.route_transport_cost[i] - st.route_export_tariff[i] - st.route_import_tariff[i])
        v0, v1 = float(vol[i]), float(st.route_volume[i])
        move = "grow" if v1 > v0 * 1.0001 else "shrink" if v1 < v0 * 0.9999 else "same"
        K[c + "weeks"] += 1
        K[c + ("gain_" if gain > 0 else "loss_") + move] += 1
        if v1 > v0:
            K[c + "growth_qty"] += v1 - v0
        got = sent.get(x, [])
        K["two_cargoes_one_route"] += len(got) > 1
        for j, o, d, path in got:
            q = float(st.escrow_qty[j])
            K[c + "shipping_weeks"] += 1
            K[c + "shipped"] += q
            if path != es:
                K[c + "shipped_on_another_lane"] += q
                if shut:
                    a, b = names[int(st.route_origin_region[i])], names[int(st.route_dest_region[i])]
                    lanes[f"{t}: stored {a}->{b}, sailed {names[o]}->{names[d]}"] += q
            # importer's price minus what this cargo cost (goods, freight of its own lane, both duties)
            real = q * float(st.market_current_price[x[1], x[2]] - st.route_export_tariff[i]
                             - st.route_import_tariff[i]) - float(st.escrow_amount_money[j])
            K[c + ("real_gain" if real > 0 else "real_loss")] += abs(real)
            if real <= 0:
                K[c + "real_loss_qty"] += q
                K[c + "real_loss_not_shrunk_weeks"] += move != "shrink"
    return r


def hook(on):
    E.stage1_clear_escrows = on_stage1 if on else stage1
    E.stage4_clear_markets_and_trade = on_stage4 if on else stage4


def people(st):
    return np.bincount(st.pop_region_id, np.maximum(st.pop_size, 0), len(names))[: len(names)]


hook(True)
ids, money, start = list(range(len(st.country_id))), st.total_system_money(), people(st)
low = start.copy()
for week in range(1, weeks + 1):
    if week == resume:
        hook(False)  # loading plays trial weeks of its own; they are not this game's
        h = core.get_state_hash()
        core = load_simulation(save_simulation(core, out + ".sav"))
        assert core.get_state_hash() == h
        K["resumed_in_transit"] = int((core.state.escrow_status == ESCROW_IN_TRANSIT).sum())
        K["resumed_waiting"] = int((core.state.escrow_waiting_window == 1).sum())
        hook(True)
    if mode == "all":
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), ids))
    core.step_week()
    st = core.state
    money += float(st.tick_money_minted) - float(st.tick_money_burned)
    it = np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT)
    live = [x for x in cargo.values() if "end" not in x]
    K["cargo_id_twice"] += len(it) - len(set(st.escrow_cargo_id[it].tolist()))
    gap["money"] = max(gap["money"], abs(st.total_system_money() - money))
    gap["escrow_money"] = max(gap["escrow_money"], abs(sum(x["m"] for x in live) - float(st.escrow_amount_money[it].sum())))
    gap["escrow_qty"] = max(gap["escrow_qty"], abs(sum(x["q"] for x in live) - float(st.escrow_qty[it].sum())))
    K["most_routes"] = max(K["most_routes"], int((st.route_active == 1).sum()))
    low = np.minimum(low, people(st))
    if week % 400 == 0 or week == weeks:
        cargo = {q: x for q, x in cargo.items() if "end" not in x}
K["cargo_total"] = int(st.escrow_next_cargo_id) - 1
json.dump(dict(args=sys.argv[1:5], hash=core.get_state_hash(), gap=gap, counts=dict(K), lanes=lanes.most_common(8),
               lowest_share_of_start={names[i]: float(low[i] / start[i]) for i in range(len(start)) if start[i] > 0 and low[i] < start[i] * 0.97},
               treasury=[float(x) for x in st.country_treasury[: len(ids)]]), open(out, "w"), indent=1)
print(sys.argv[1:], "BAD:", {k: K[k] for k in BAD if K[k]} or "none", gap, core.get_state_hash()[:12])
