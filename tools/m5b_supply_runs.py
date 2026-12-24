"""One 2035 game under one of the compared conditions, written down week by week and base by base. Measures only: the game is not changed.

    .venv\\Scripts\\python tools/m5b_supply_runs.py --rules P,MINE,OXYGEN --seed 777 --ai all --weeks 3380 --out run.npz

--rules  0 | any of P (game.economy.power_rules), MINE, OXYGEN (game.ai.supply_growth), joined by commas
         P is two fixes. To see which of them does what: DEMAND (only the true demand in the row) or CASH (only the fuel money) in its place;
         these two exist in this tool alone, not in the game
--ai     all | off | the code of the country a player holds (its AI does not run)
--start  settle: the existing first-settlement test start (game.space.settlement): Shackleton begins empty, its player (USA, no AI) orders one
         habitation module and sends 200 machinists and 20 engineers, as tools/m5b_settlement_longrun.py does. The game itself does not
         allow MINE and OXYGEN beside a settlement test; here they are switched on in memory, so such a game cannot be saved
         arcadia | tranq | bennu: the existing passenger tests of those bases with the orders of tools/m5b_arcadia_passenger_flow.py and
         tools/m5b_eligible_sites_flow.py (the owner has no AI). The power rules go with settle and arcadia only (game.space.settlement_power)
--resume W  the game is saved at week W, thrown away and loaded again; everything after it must be as without (compare the hashes)
--jitter N>0 multiplies every treasury at week 0 by a factor within 0.01% drawn from N: another game of the same kind

The electricity is added up here a second time, from the buildings as stage 2 finds them (radiators, life support with the base's own load,
industry) and the residents' orders, and compared every week with the row the snapshot shows to the AI. docs/m5b_power_ai_supply_r1_report.md.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import game.core.engine as E  # noqa: E402
from game.ai import evaluate_all_ai_countries  # noqa: E402
from game.ai import supply_growth  # noqa: E402
from game.core.commands import BuildModuleCommand, SettlementCommand  # noqa: E402
from game.core.experiment_save import context_of  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402
from game.space import settlement  # noqa: E402
from game.core.buildings import canonical_building_key  # noqa: E402
from game.core.constants import (  # noqa: E402
    ESCROW_IN_TRANSIT, GOOD_ID_BY_CODE, LOCAL_ELECTRICITY as ELEC, LOCAL_GOOD_OFFSET, MARKET_GOOD_COUNT, STOCKPILE_OFFSET, TIER_LIFE_SUPPORT, TIER_POWER, TIER_RADIATOR,
)

ICE = int(GOOD_ID_BY_CODE["goods.water_ice"])
HALVES = ("DEMAND", "CASH")
STARTS = {"settle": (settlement.START_VARIANT, "USA"), "arcadia": (settlement.ARCADIA_VARIANT, "EUR"),
          "tranq": (settlement.TRANQUILLITATIS_VARIANT, "CHI"), "bennu": (settlement.BENNU_VARIANT, "BRZ")}
FACILITIES = ("building.space_reactor", "building.life_support_plant", "building.space_isru_plant", "building.radiator_array")


def facility_power(st) -> np.ndarray:
    """[region, (radiators, life support and base load, industry)] in MW, from the buildings as stage 2 finds them."""
    out = np.zeros((st.region_id.shape[0], 3))
    out[:, 1] = st.region_base_power_load
    on = (st.bldg_level > 0) & (st.bldg_is_bankrupt == 0) & (st.bldg_throttle.astype(float) > 1e-6) & (st.bldg_tier != TIER_POWER)
    scale = st.bldg_level * st.bldg_employment_ratio.astype(float) * st.bldg_power_req_per_lvl
    fed = np.where(((st.bldg_in_good_ids >= 0) & (st.bldg_in_good_ids < MARKET_GOOD_COUNT)).any(1), np.clip(st.bldg_min_input_ratio.astype(float), 0, 1), 1.0)
    use = scale * np.where(st.bldg_tier <= TIER_LIFE_SUPPORT, fed, st.bldg_throttle.astype(float))
    kind = np.where(st.bldg_tier == TIER_RADIATOR, 0, np.where(st.bldg_tier == TIER_LIFE_SUPPORT, 1, 2))
    np.add.at(out, (st.bldg_region_id[on], kind[on]), use[on])
    return out


def half_of_power_rules(half: str, stage4):
    """Stage 4 of the week with only one of the two fixes of the power rules, for measuring. DEMAND: rules off, but the row of electricity says
    facilities + residents. CASH: rules on (a power plant may top up its fuel money), but the row says residents only, as without the rules.
    Before a row is changed it must be, bit for bit, what the formula here gives for the rules as they are."""
    def row(st, facilities, residents, rules_on):
        made = st.region_local_goods[:, ELEC, 0]
        total = residents + (facilities if rules_on else 0.0)
        with np.errstate(invalid="ignore", divide="ignore"):
            short = np.where(made <= 0.0, 1.0, np.maximum(0.0, (total - made) / total))
        return total, short

    def stage(st, *args, **kw):
        facilities = st.region_local_goods[:, ELEC, 1].copy()
        out = stage4(st, *args, **kw)
        residents = np.zeros(facilities.shape[0])
        for p in np.flatnonzero(st.pop_size > 0):  # in the game's order, so the sums are the same to the last bit
            residents[st.pop_region_id[p]] += st.pop_order_good_qty[p, LOCAL_GOOD_OFFSET + ELEC]
        at = residents > 0.0
        for write, rules_on in ((False, half == "CASH"), (True, half == "DEMAND")):
            for column, values in zip((1, 3), row(st, facilities, residents, rules_on)):
                values = values.astype(st.region_local_goods.dtype)
                if write:
                    st.region_local_goods[at, ELEC, column] = values[at]
                elif not np.array_equal(st.region_local_goods[at, ELEC, column], values[at]):
                    raise AssertionError(f"week {st.current_week}: the electricity row is not what this tool expects")
        return out

    return stage


def collapses(people: np.ndarray, until: int | None = None) -> list[tuple[int, int]]:
    """(base column, week): more than half of over 1,000 people lost within 26 weeks; one base counts again after 200 weeks."""
    out = []
    for r in range(people.shape[1]):
        p, k = people[:until, r], 26
        while k < len(p):
            if p[k - 26] > 1000 and p[k] < 0.5 * p[k - 26]:
                out.append((r, k - 26 + int(np.argmax(-np.diff(p[k - 26:k + 1]))) + 1))
                k = out[-1][1] + 200
            k += 1
    return out


def first_settlers(core):
    """The orders of tools/m5b_settlement_longrun.py: a habitation module at once, the first crew as soon as it stands."""
    st = core.state
    site, usa, home = settlement.site_region(st), st.country_code_to_idx["USA"], st.region_code_to_idx["earth_usa_ksc"]
    hab = next(int(b) for b in np.flatnonzero(st.bldg_region_id == site) if st.bldg_idx_to_key[b] == settlement.HAB_KEY)
    core.enqueue_commands([BuildModuleCommand(country_id=usa, site_id=site, module_type_id=settlement.HAB_KEY)])
    while int(st.bldg_level[hab]) <= 0:
        yield
    core.enqueue_commands([SettlementCommand(country_id=usa, action="dispatch", region_id=home, profession=q, count=n, request_id=f"long:{q}")
                           for q, n in ((4, 200), (6, 20))])
    while True:
        yield


def passengers(core):
    """The orders of the existing passenger tests: groups of workers as long as the base can support them."""
    import m5b_arcadia_passenger_flow as arcadia
    import m5b_eligible_sites_flow as others

    key = {settlement.TRANQUILLITATIS_CODE: "tranq", settlement.BENNU_CODE: "bennu"}.get(
        {int(i): k for k, i in core.state.region_code_to_idx.items()}[settlement.site_region(core.state)])
    player = others.Player(key, crew=40) if key else arcadia.Player(crew=40, stop_send=10 ** 9)
    while True:
        core.enqueue_commands(player.orders(core))
        yield


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rules", default="0")
    ap.add_argument("--seed", type=int, default=777)
    ap.add_argument("--ai", default="all")
    ap.add_argument("--jitter", type=int, default=0)
    ap.add_argument("--weeks", type=int, default=3380)
    ap.add_argument("--start", choices=("normal", *STARTS), default="normal")
    ap.add_argument("--resume", type=int, default=0)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    rules = [] if a.rules == "0" else a.rules.split(",")
    if not set(rules) <= {"P", "MINE", "OXYGEN", *HALVES} or len({"P", *HALVES} & set(rules)) > 1:
        ap.error(f"--rules {a.rules}")
    half = next((x for x in HALVES if x in rules), "")
    if half and a.resume:
        ap.error("half of the power rules is measured in memory only: no save")
    supply, settle = "+".join(x for x in rules if x in supply_growth.PARTS), a.start in STARTS
    rules = [x for x in rules if x != half] + ["P"] * (half == "CASH")
    core = E.SimulationCore.load_scenario(ROOT / "data" / "scenario_2035.json", seed=a.seed, m5b_power="P" in rules, m5b_ai_supply="" if settle else supply,
                                          m5b_settlement=STARTS[a.start][0] if settle else None, m5b_combined=settle and "P" in rules)
    st = core.state
    if settle:
        a.ai = "off" if a.ai == "off" else STARTS[a.start][1]
        if supply:
            st.m5b_ai_supply = {"version": supply_growth.RULES_VERSION, "scenario_id": "scenario_2035", "parts": list(supply_growth.parts_of(supply))}
    player = -1 if a.ai in ("all", "off") else st.country_code_to_idx[a.ai]
    core.set_player_country(st.country_code_to_idx[STARTS[a.start][1]] if settle else max(player, 0))
    if a.jitter:
        st.country_treasury *= 1.0 + 1e-4 * np.random.default_rng(a.jitter).uniform(-1.0, 1.0, st.country_treasury.shape)
    names = sorted(st.region_code_to_idx, key=st.region_code_to_idx.get)
    space = np.flatnonzero(st.region_has_atmosphere == 0)
    keys = [canonical_building_key(k) for k in st.bldg_idx_to_key]
    col = {int(r): i for i, r in enumerate(space)}
    plants = np.zeros((len(space), len(FACILITIES), len(keys)))
    for b, k in enumerate(keys):
        if k in FACILITIES and int(st.bldg_region_id[b]) in col and not (k == FACILITIES[2] and ICE not in st.bldg_out_good_ids[b]):
            plants[col[int(st.bldg_region_id[b])], FACILITIES.index(k), b] = 1.0
    stage2, week = E.stage2_tiered_infrastructure, {}

    def watched(state, *args, **kw):
        week["need"] = facility_power(state)
        out = stage2(state, *args, **kw)
        week["made"] = state.region_local_goods[:, ELEC, 0].copy()
        return out

    rows: dict[str, list] = {k: [] for k in ("people", "need", "residents", "made", "shown", "levels", "ice", "ice_made", "efficiency", "ms", "money", "treasury", "table")}
    orders: Counter = Counter()
    settlers = {"normal": lambda c: None, "settle": first_settlers, "arcadia": passengers, "tranq": passengers, "bennu": passengers}[a.start](core)
    stage4 = E.stage4_clear_markets_and_trade
    E.stage2_tiered_infrastructure = watched
    if half:
        E.stage4_clear_markets_and_trade = half_of_power_rules(half, stage4)
    try:
        snap = core.create_snapshot()
        while int(st.current_week) < a.weeks:
            if a.resume and int(st.current_week) == a.resume:
                with tempfile.TemporaryDirectory() as folder:
                    core = load_simulation(save_simulation(core, Path(folder) / "resume.sav"), experiment=context_of(core))
                st, snap = core.state, core.create_snapshot()
            if settlers:
                next(settlers)
            if a.ai != "off":
                cmds = evaluate_all_ai_countries(snap, [c for c in range(int(st.country_id.shape[0])) if c != player])
                for c in cmds:
                    if type(c).__name__ == "BuildModuleCommand" and int(c.site_id) in col:
                        orders[f"build {canonical_building_key(c.module_type_id)}"] += 1
                    elif getattr(c, "target_pm_id", "") == "pm.tier3_throttle_50":
                        orders["halve " + ("ice mine" if ICE in st.bldg_out_good_ids[c.facility_id] else "other industry")] += 1
                core.enqueue_commands(cmds)
            t = time.perf_counter()
            core.step_week()
            rows["ms"].append(1000 * (time.perf_counter() - t))
            snap = core.create_snapshot()  # what the AI reads next
            rows["people"].append(np.bincount(st.pop_region_id, weights=st.pop_size, minlength=len(names))[space])
            rows["need"].append(week["need"][space])
            rows["residents"].append(np.bincount(st.pop_region_id, weights=np.where(st.pop_size > 0, st.pop_order_good_qty[:, LOCAL_GOOD_OFFSET + ELEC], 0.0),
                                                 minlength=len(names))[space])
            rows["made"].append(week["made"][space])
            rows["shown"].append(snap.region_local_goods[space, ELEC][:, [0, 1, 3]])
            rows["levels"].append((plants * st.bldg_level).sum(2))
            rows["ice"].append(st.region_stockpile[space, ICE - STOCKPILE_OFFSET].copy())
            rows["ice_made"].append(float(st.tick_goods_produced[ICE]))
            eff = np.where(plants[:, 2].sum(1) > 0, (plants[:, 2] * st.bldg_efficiency).sum(1), np.nan)
            rows["efficiency"].append(eff)
            rows["money"].append(st.total_system_money())
            rows["treasury"].append(float(st.country_treasury.sum()))
            rows["table"].append(int((st.escrow_status == ESCROW_IN_TRANSIT).sum()))
    finally:
        E.stage2_tiered_infrastructure, E.stage4_clear_markets_and_trade = stage2, stage4
    data = {k: np.array(v) for k, v in rows.items()}
    need = data["need"].sum(2)
    real = np.maximum(0.0, need + data["residents"] - data["made"]) / np.maximum(need + data["residents"], 1e-9)
    alone = np.maximum(0.0, need - data["made"]) / np.maximum(need, 1e-9)
    lived = data["people"] > 0
    off = np.abs(data["shown"][:, :, 1] - need - data["residents"])[lived]
    block = st.m5b_ai_supply
    st.m5b_ai_supply = {}
    bare = core.get_state_hash()  # the same game but for the mark that the experiment is on
    st.m5b_ai_supply = block
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(a.out, space=np.array([names[r] for r in space]), facilities=np.array(FACILITIES), hash=core.get_state_hash(), bare_hash=bare, table_rows=st.escrow_status.shape[0],
                            orders=np.array([f"{k}={v}" for k, v in sorted(orders.items())]), **{k: v.astype(np.float32) for k, v in data.items()})
    first = {names[r]: int(np.argmax(p > 0)) + 1 for r, p in zip(space, data["people"].T) if p[0] == 0 and p.any()}  # bases settled on the way
    fell = Counter(names[space[r]] for r, _w in collapses(data["people"]))
    if settle:
        print(f"passengers landed {st.m5b_settlement['totals']['arrived']}, residents of the base at the end {settlement.residents(st, settlement.site_region(st))}", end=" | ")
    print(f"{a.start + ' ' if settle else ''}{a.rules} seed {a.seed} ai {a.ai} jitter {a.jitter} weeks {a.weeks}: hash {core.get_state_hash()[:16]} bare {bare[:16]} | people in space "
          f"{data['people'][-1].sum():.0f} | settled {first} | fell {dict(sorted(fell.items()))} | base-weeks: facilities short of power {int((alone > 0.05)[lived].sum())}, with residents "
          f"{int((real > 0.05)[lived].sum())}, shown short {int((data['shown'][:, :, 2] > 0.05)[lived].sum())}; shown need off by {off.max() if off.size else 0:.3f} MW at most, "
          f"{off.mean() if off.size else 0:.3f} on average | {data['ms'].mean():.1f} ms a week, worst {np.max(data['ms'][20:]):.0f} | {dict(sorted(orders.items()))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
