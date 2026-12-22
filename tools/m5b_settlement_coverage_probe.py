"""ETS-M5B-SETTLEMENT-ROUTE-COVERAGE-R1: what the shipped data and code really support, base by base (read only).

Nothing of the game is changed: no scenario data, no rule, no save format. Three parts:

  table   the 41 bodies of Stable 1.0 (design v4.1 section 9.6) against the shipped data: surface packs, the regions, owners,
          residents, facilities, stocks and routes of the 2035 / 1957 scenarios, and the missions that name them.
  flow    for each 2035 space base the EXISTING passenger rules of #24 are run on the EXISTING route, owner, residents and
          stocks. The product offers them for Shackleton only (#38: Arcadia too), so for the other bases the probe
          puts the same record on the normal start in memory. That is a measurement, not a feature: saves go to a temporary
          folder and the replaced module names are put back.
  saves   which running game opens which save today (normal, settlement, power rules), and what happens when both blocks are
          forced on together in memory.

    .venv\\Scripts\\python tools/m5b_settlement_coverage_probe.py table
    .venv\\Scripts\\python tools/m5b_settlement_coverage_probe.py flow --seeds 42 --weeks 170
    .venv\\Scripts\\python tools/m5b_settlement_coverage_probe.py flow --sites mars_arcadia --power --ai others
    .venv\\Scripts\\python tools/m5b_settlement_coverage_probe.py saves

``--root FOLDER`` measures another checkout (for example a git worktree of PR #38) with this same file.
Exit code 0 = every invariant held; what a base cannot do is a result, not an error.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import dataclasses
import json
import os
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path


def _root() -> Path:
    if __name__ in ("__main__", "__mp_main__") and "--root" in sys.argv:
        return Path(sys.argv[sys.argv.index("--root") + 1]).resolve()
    return Path(__file__).resolve().parents[1]


ROOT = _root()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if __name__ in ("__main__", "__mp_main__"):  # several processes at once, so one numba thread each
    os.environ.setdefault("NUMBA_NUM_THREADS", "1")

import numpy as np  # noqa: E402

import game.core.engine  # noqa: E402,F401
from game.ai.controller import evaluate_all_ai_countries  # noqa: E402
from game.core import persistence as PS  # noqa: E402
from game.core.commands import BuildModuleCommand, SettlementCommand  # noqa: E402
from game.core.constants import ESCROW_IN_TRANSIT  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.experiment_save import NO_CONTEXT, context_of  # noqa: E402
from game.economy import power_rules as P  # noqa: E402
from game.economy.logistics import build_region_supply_lead_weeks  # noqa: E402
from game.population import movement_ledger as moves  # noqa: E402
from game.space import missions as M  # noqa: E402
from game.space import settlement as S  # noqa: E402

SCENARIO = ROOT / "data" / "scenario_2035.json"
SITES = ("earth_leo_hub", "earth_geo_station", "luna_shackleton", "luna_tranquillitatis", "mars_arcadia",
         "asteroid_ceres", "asteroid_psyche", "neo_bennu")
# test input only (not a game value): people per probe group, and the group that goes home after the first landing
GROUP, HOME_GROUP = 20, 10
PLANT = "building.life_support_plant"

# body id -> the prefix of its regions' codes in the scenarios (the only bodies that have a region anywhere)
REGION_PREFIX = {"earth": "earth_", "moon": "luna_", "mars": "mars_", "ceres": "asteroid_ceres", "psyche": "asteroid_psyche",
                 "bennu": "neo_bennu"}
ORBITAL = ("earth_leo_hub", "earth_geo_station")  # artificial bases: not bodies (design 9.6)
GIANTS = ("jupiter", "saturn", "uranus", "neptune")


# ------------------------------------------------------------------------------------------------ table
def _json(rel: str):
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def bodies() -> dict[str, str]:
    """id -> Korean name of the 41 bodies, from the shipped files only."""
    scene, packs = _json("assets/engine1/earthtospace_scene.json"), _json("assets/maps/provinces/catalog.json")
    out = {b: scene["labels_ko"][b] for b in scene["bodies"] if b != "sun"}
    by_name = {v["title"]: k for k, v in packs.items()}
    asteroid = {"베스타": "vesta", "프시케": "psyche", "베누": "bennu", "류구": "ryugu", "아포피스": "apophis"}
    for group, names in scene["no_dated_position"].items():
        if group != "_note":
            for n in names:
                out[by_name.get(n) or asteroid[n]] = n
    return out


def offered() -> set[str]:
    """The bases this checkout's own passenger test can be started for."""
    return {x.code for x in getattr(S, "SITES", ())} or {S.SITE_CODE}


def _region_facts(sc: dict, reg: dict) -> dict:
    code = reg["code"]
    return {"code": code, "offered": code in offered(), "owner": reg["owner_country"], "explored": bool(reg.get("explored", True)),
            "residents": sum(int(p["size"]) for p in reg.get("pops", [])),
            "facilities": {b["key"]: int(b["level"]) for b in reg["buildings"]},
            "goods_made": sorted({g for b in reg["buildings"] for g in b.get("outputs", {}) if g.startswith("goods.")}),
            "routes": [[e["from"], e["to"], e["transit_weeks"], e["synodic_weeks"], e["window_offset"], e["capacity_max"]]
                       for e in sc["edges"] if code in (e["from"], e["to"])]}


def table() -> dict:
    packs, small = _json("assets/maps/provinces/catalog.json"), _json("assets/maps/surfaces.json")
    sc35, sc57 = _json("data/scenario_2035.json"), _json("data/scenario_1957.json")
    rows = []
    for bid, name in bodies().items():
        pre = REGION_PREFIX.get(bid)
        mine35 = [r for r in sc35["regions"] if pre and r["code"].startswith(pre) and r["code"] not in ORBITAL]
        mine57 = [r for r in sc57["regions"] if pre and r["code"].startswith(pre) and r["code"] not in ORBITAL]
        codes = {r["code"] for r in mine35 + mine57}
        rows.append({
            "id": bid, "name": name,
            "surface": ("display_only" if bid in GIANTS else "earth_map" if bid == "earth"
                        else (packs.get(bid) or small.get(bid) or {}).get("count", 0)),
            "regions_2035": [_region_facts(sc35, r) for r in mine35],
            "regions_1957": [r["code"] for r in mine57],
            "missions": sorted(k for k, m in M.ALL_MISSION_SPECS.items() if m.default_target_code in codes),
            "class": ("ORIGIN" if bid == "earth" else "NO_REGION" if not mine35
                      else "OFFERED" if any(r["code"] in offered() for r in mine35) else "DATA_ONLY")})
    orbital = [_region_facts(sc35, r) for r in sc35["regions"] if r["code"] in ORBITAL]
    named = {e for r in sc35["edges"] for e in (r["from"], r["to"])}
    return {"bodies": rows, "orbital": orbital, "count": len(rows),
            "edges_without_region": sorted(named - {r["code"] for r in sc35["regions"]})}


# ------------------------------------------------------------------------------------------------ flow
def _native(site: str):
    """The start variant the checkout itself offers for a base with its residents (#38), or None."""
    return next((x.variant for x in getattr(S, "SITES", ()) if x.code == site and not x.uncrewed), None)


@contextlib.contextmanager
def on_site(site: str):
    """The existing passenger module looks at ``site`` instead of Shackleton; put back afterwards. The two staffing plans
    belong to the emptied Shackleton start (#38 switches them off for a base with residents), so they rest here."""
    if _native(site):
        yield
        return
    if hasattr(S, "SITES"):  # #38: its own crewed start, read with this base's code
        keep = {"SITES": S.SITES}
        S.SITES = tuple(x if x.uncrewed else dataclasses.replace(x, code=site) for x in S.SITES)
    else:
        keep = {n: getattr(S, n) for n in ("SITE_CODE", "prioritize_life_support", "prioritize_habitation")}
        S.SITE_CODE = site
        S.prioritize_life_support = S.prioritize_habitation = lambda _st: []
    try:
        yield
    finally:
        for n, v in keep.items():
            setattr(S, n, v)


def new_core(site: str, seed: int, power: bool = False) -> SimulationCore:
    """The normal 2035 start plus the passenger record of ``site`` (inside ``on_site`` only)."""
    core = SimulationCore.load_scenario(SCENARIO, seed=seed, m5b_settlement=_native(site), m5b_power=False)
    st = core.state
    r = int(st.region_code_to_idx[site])
    if not S.is_on(st):
        hab = next(b for b in S._site_buildings(st, r) if st.bldg_idx_to_key[b] == S.HAB_KEY)
        st.m5b_settlement = {
            "version": S.BLOCK_VERSION, "scenario_id": S.SCENARIO_2035, "start_variant": S.START_VARIANT,
            "site_uid": int(st.region_uid[r]), "site_code": site,
            "start": {"removed_people": 0, "removed_cash": 0.0, "removed_modules": 0.0,
                      "hab_bldg_uid": int(st.bldg_uid[hab]),
                      "owner_uid": int(st.country_uid[int(st.region_owner_country_id[r])])},
            "next_id": 1, "voyages": [], "totals": {"arrived": 0, "returned": 0}}
    if power:
        P.enable(st)  # the entry points refuse this pair; here it is forced to measure the calculation alone
    core.set_player_country(int(st.region_owner_country_id[r]))
    return core


def plain_hash(core) -> str:
    """The state hash without the passenger record (the same game measured by two checkouts gives the same value)."""
    st = core.state
    keep, st.m5b_settlement = st.m5b_settlement, {}
    try:
        return st.compute_state_hash()
    finally:
        st.m5b_settlement = keep


def orders(core) -> list:
    """The probe's orders, read from the state alone, so a reopened save goes on the same way: idle residents home, a
    group out, a second one turned back at the first hub it has to wait at, a few residents home."""
    st, week = core.state, int(core.state.current_week)
    base, me = S.site_region(st), int(core.player_country_id)
    home = S._owner_earth_regions(st, me)[0]
    vs = {v["request_id"]: v for v in st.m5b_settlement["voyages"]}

    def cmd(action, prof, n, rid):
        return SettlementCommand(country_id=me, action=action, region_id=home, profession=int(prof), count=int(n),
                                 request_id=rid)

    out: list = []
    if week == 0:
        out.append(BuildModuleCommand(country_id=me, site_id=base, module_type_id=PLANT))
        for q in S.SETTLER_PROFESSIONS:
            n = min(S.MAX_GROUP, max(0, -S._job_excess(st, base, q)))
            if n:
                out += [cmd("withdraw", q, n, f"idle:{q}")] * 2  # the same request twice: it must count once
        return out
    first, second = vs.get("out:1"), vs.get("out:2")
    if first is None:
        if S.headroom(st) >= GROUP:
            out.append(cmd("dispatch", S.PROF_LABORER, GROUP, "out:1"))
    elif first["status"] == S.ARRIVED:
        if "home:1" not in vs:
            out.append(cmd("withdraw", S.PROF_LABORER, HOME_GROUP, "home:1"))
        if second is None and S.headroom(st) >= GROUP:
            out.append(cmd("dispatch", S.PROF_LABORER, GROUP, "out:2"))
    if second is not None and second["status"] == S.WAITING and int(second["leg"]) > 0:
        out.append(SettlementCommand(country_id=me, action="cancel", voyage_id=int(second["id"]), request_id="turn"))
    return out


def _escrow(st) -> tuple:
    live = np.flatnonzero((st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_cargo_id > 0))
    return tuple(getattr(st, n)[live].tolist() for n in ("escrow_cargo_id", "escrow_dest_region", "escrow_good_id", "escrow_qty",
                                                         "escrow_amount_money", "escrow_eta_week", "escrow_current_hop"))


def _week(core, ai: list[int], cmds: list) -> None:
    if ai:
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), ai))
    core.enqueue_commands(cmds)
    core.step_week()


def _twin(core, ai, cmds) -> dict:
    """One boarding week played twice, with and without the passenger orders: what do the passengers change?"""
    a, b = (SimulationCore(copy.deepcopy(core.state)) for _ in range(2))
    for c in (a, b):
        c.set_player_country(int(core.player_country_id))
    _week(a, ai, cmds)
    _week(b, ai, [c for c in cmds if not isinstance(c, SettlementCommand)])
    x, y = a.state, b.state
    boarded = sum(int(v["n"]) for v in x.m5b_settlement["voyages"] if int(v["boarded_week"]) == int(core.state.current_week))
    return {"boarded": boarded, "same_cargo": _escrow(x) == _escrow(y),
            "same_treasuries": bool(np.array_equal(x.country_treasury, y.country_treasury)),
            "money_difference": float(x.total_system_money()) - float(y.total_system_money()),
            "people_difference": int(x.pop_size.sum()) - int(y.pop_size.sum()) + boarded,
            "capacity_used": float((x.edge_capacity_used - y.edge_capacity_used).sum())}


def boundary(core) -> dict:
    """Who may order, from where, and whose places the route passes (dispatch_check changes nothing)."""
    st = core.state
    base, me = S.site_region(st), int(core.player_country_id)
    home = S._owner_earth_regions(st, me)[0]
    code = lambda c: st.country_idx_to_code[int(c)]  # noqa: E731
    others = [c for c in range(int(st.country_id.shape[0])) if c != me]
    hops, edges = S.route(st, home, base, me)
    ok, detail = S.dispatch_check(st, me, me, home, S.PROF_LABORER, GROUP)
    return {"owner": code(me), "explored": bool(st.region_explored[base]), "start_residents": S.residents(st, base),
            "other_country_orders": sorted({S.dispatch_check(st, c, c, home, S.PROF_LABORER, GROUP)[0] for c in others}),
            "order_not_by_player": S.dispatch_check(st, me, others[0], home, S.PROF_LABORER, GROUP)[0],
            "foreign_origin": sorted({S.dispatch_check(st, me, me, S._owner_earth_regions(st, c)[0], S.PROF_LABORER, GROUP)[0]
                                      for c in others}),
            "route": [st.region_idx_to_code[h] for h in hops],
            "route_owners": [code(st.region_owner_country_id[h]) for h in hops],
            "legs": [[int(st.edge_transit_weeks[e]), int(st.edge_synodic_weeks[e]), int(st.edge_window_offset[e]),
                      float(st.edge_capacity_max[e])] for e in edges],
            "supply_lead_weeks": float(build_region_supply_lead_weeks(st)[base]),
            "order_at_start": ok, "order_at_start_why": detail}


def flow(site: str, seed: int, weeks: int, ai_mode: str = "off", power: bool = False) -> dict:
    with on_site(site), tempfile.TemporaryDirectory(prefix="m5b_coverage_") as tmp:
        core = new_core(site, seed, power)
        st = core.state
        base, me = S.site_region(st), int(core.player_country_id)
        ai = [c for c in range(int(st.country_id.shape[0])) if c != me] if ai_mode == "others" else []
        facts, errs = boundary(core), []
        plant = next(b for b in S._site_buildings(st, base) if st.bldg_idx_to_key[b] == PLANT)
        level0 = int(st.bldg_level[plant])
        refused: dict[str, int] = {}
        seen, gone, landed_cargo, twin, saves = set(), set(), 0, None, {}
        events = {"M5B_SETTLE_ARRIVED": [], "M5B_RETURN_ARRIVED": []}
        lowest = S.residents(st, base)
        while int(st.current_week) < weeks:
            week = int(st.current_week)
            if not power:  # today no envelope holds both blocks (see ``saves``)
                for v in st.m5b_settlement["voyages"]:
                    if v["request_id"] == "out:1" and v["status"] in (S.EN_ROUTE, S.WAITING) and v["status"] not in saves:
                        saves[v["status"]] = PS.save_simulation(core, Path(tmp) / f"{v['status']}.sav")
            cmds = orders(core)
            if twin is None and any(getattr(c, "action", "") == "dispatch" for c in cmds):
                twin = _twin(core, ai, cmds)
            money = float(st.total_system_money())
            _week(core, ai, cmds)
            for cmd, code in core.last_command_rejections:
                if int(cmd.country_id) == me:
                    refused[code] = refused.get(code, 0) + 1
            dm = float(st.total_system_money()) - money - float(st.tick_money_minted) + float(st.tick_money_burned)
            if abs(dm) > 1e-9 * abs(money) + 1e-2:
                errs.append(f"W{week} 돈 장부 {dm}")
            errs += [f"W{week} 이동 장부 {x}" for x in moves.check(st)] + [f"W{week} 기록 {x}" for x in S.errors(st)]
            if (st.edge_capacity_used > st.edge_capacity_max + 0.5).any():
                errs.append(f"W{week} 구간 용량 초과")
            for e in core.last_week_events:
                if e.get("type") in events:
                    events[e["type"]].append((int(e["voyage_id"]), int(e["n"]), int(e["region_uid"])))
            live = {c for c, d in zip(*_escrow(st)[:2]) if d == base}
            if live & gone:
                errs.append(f"W{week} 도착한 화물이 다시 나타남 {sorted(live & gone)[:3]}")
            gone |= seen - live
            seen |= live
            lowest = min(lowest, S.residents(st, base))
        end = core.get_state_hash()
        vs = st.m5b_settlement["voyages"]
        for kind, rows in events.items():
            if len({r[0] for r in rows}) != len(rows):
                errs.append(f"{kind} 같은 이동이 두 번 도착")
        tot = st.m5b_settlement["totals"]
        if [sum(r[1] for r in events[k]) for k in ("M5B_SETTLE_ARRIVED", "M5B_RETURN_ARRIVED")] != [tot["arrived"], tot["returned"]]:
            errs.append("도착 사건과 누계가 다름")
        resumed = {}
        for status, p in saves.items():
            for k in range(2):
                c = PS.load_simulation(p, experiment=context_of(core))
                while int(c.state.current_week) < weeks:
                    _week(c, ai, orders(c))
                resumed[f"{status}#{k + 1}"] = c.get_state_hash() == end
        if not all(resumed.values()):
            errs.append(f"저장 재개 해시 다름 {resumed}")
        if twin and not (twin["same_cargo"] and twin["same_treasuries"] and abs(twin["money_difference"]) < 1e-2
                         and twin["people_difference"] == 0):
            errs.append(f"탑승 주 비교 {twin}")
        trip = {v["request_id"]: [v["kind"], v["n"], v["ordered_week"], v["boarded_week"], v["arrived_week"], v["status"],
                                  v["wait"]] for v in vs}
        return {"site": site, "seed": seed, "ai": ai_mode, "power": power, "weeks": weeks, **facts, "voyages": trip,
                "totals": dict(tot), "end_residents": S.residents(st, base), "lowest_residents": lowest,
                "refused": refused, "plant_level": [level0, int(st.bldg_level[plant])],
                "plant_projects_left": sum(1 for q in st.construction_queue if int(q["building_id"]) == plant),
                "cargo_landed": len(gone), "cargo_on_the_way": len(seen - gone), "boarding_week": twin, "resumed": resumed,
                "plain_hash": plain_hash(core), "errors": errs}


def migration(seed: int, weeks: int) -> dict:
    """The normal game: people the existing 4-weekly migration adds to each base, whatever its route's window."""
    core = SimulationCore.load_scenario(SCENARIO, seed=seed, m5b_power=False)
    st = core.state
    out = {c: 0 for c in SITES}
    uid = {int(st.region_uid[int(st.region_code_to_idx[c])]): c for c in SITES}
    for _ in range(weeks):
        core.step_week()
        a = moves.current(st).arrays()
        for i in np.flatnonzero(a["kind"] == moves.MIGRATION).tolist():
            c = uid.get(int(st.region_uid[int(st.pop_region_id[int(a["dst"][i])])]))
            if c:
                out[c] += int(a["n"][i])
    return out


# ------------------------------------------------------------------------------------------------ saves
def _try(fn) -> str:
    try:
        fn()
        return "OK"
    except Exception as exc:  # the reason is the result
        return f"{type(exc).__name__}: {exc}"


def both_roundtrip(core) -> SimulationCore:
    """The pair through the existing format-6 payload without an envelope, the pair ban lifted for this call only."""
    keep = P.OTHER_BLOCKS
    P.OTHER_BLOCKS = tuple(n for n in keep if n != "m5b_settlement")
    try:
        st = PS._decode_state(copy.deepcopy(PS._encode_state(core.state)))
    finally:
        P.OTHER_BLOCKS = keep
    out = SimulationCore(st)
    out.set_player_country(int(core.player_country_id))
    return out


def saves(seed: int = 42) -> dict:
    def load(**kw):
        c = SimulationCore.load_scenario(SCENARIO, seed=seed, **{"m5b_power": False, **kw})
        c.set_player_country(int(c.state.region_owner_country_id[int(c.state.region_code_to_idx["luna_shackleton"])]))
        for _ in range(3):
            c.step_week()
        return c

    games = {"normal": load(), "shackleton": load(m5b_settlement=True), "power": load(m5b_power=True)}
    if _native("mars_arcadia"):
        games["arcadia"] = load(m5b_settlement=_native("mars_arcadia"))
    out: dict = {"start_both": _try(lambda: load(m5b_settlement=True, m5b_power=True)), "opens": {}}
    old = os.environ.get(P.ENV_FLAG)
    os.environ[P.ENV_FLAG] = "1"
    try:
        c = load(m5b_settlement=True, m5b_power=None)
        out["start_settlement_with_power_flag"] = {"settlement": S.is_on(c.state), "power": P.is_on(c.state)}
    finally:
        if old is None:
            del os.environ[P.ENV_FLAG]
        else:
            os.environ[P.ENV_FLAG] = old
    both = load(m5b_settlement=True)
    P.enable(both.state)
    out["both_errors"] = {"settlement": S.errors(both.state), "power": P.errors(both.state),
                          "state": PS.validate_loaded_state(both.state)}
    out["both_context_kind"] = context_of(both).kind
    with tempfile.TemporaryDirectory(prefix="m5b_coverage_") as tmp:
        files = {k: PS.save_simulation(c, Path(tmp) / f"{k}.sav") for k, c in games.items()}
        p = Path(tmp) / "both.sav"
        out["both_save"] = _try(lambda: PS.save_simulation(both, p))
        if p.exists():
            files["both"] = p
            raw = PS.msgpack.unpackb(PS.zstd.ZstdDecompressor().decompress(p.read_bytes()), raw=False)
            out["both_file"] = {"format": raw["__save_format__"], "tag": raw["__experiment__"],
                                "blocks": sorted(k for k in raw["state"] if k.startswith("m5b_"))}
        before = {k: f.read_bytes() for k, f in files.items()}
        for k, f in files.items():
            for g, c in {**games, "both": both}.items():
                ctx = NO_CONTEXT if g == "normal" else context_of(c)
                out["opens"][f"{k} -> {g}"] = _try(lambda f=f, ctx=ctx: PS.load_simulation(f, experiment=ctx))
        out["files_unchanged"] = all(f.read_bytes() == before[k] for k, f in files.items())
    again = both_roundtrip(both)
    same = again.get_state_hash() == both.get_state_hash()
    for _ in range(20):
        both.step_week()
        again.step_week()
        same = same and again.get_state_hash() == both.get_state_hash()
    out["both_payload_roundtrip_20_weeks_same"] = same
    return out


# ------------------------------------------------------------------------------------------------ program
def _flow_job(a):
    return flow(*a)


def _print_flow(r: dict) -> None:
    print(f"== {r['site']} ({r['owner']}) 시드 {r['seed']} AI {r['ai']}{' 전력규칙 강제' if r['power'] else ''} {r['weeks']}주 · "
          f"오류 {len(r['errors'])}")
    print("   경로", " > ".join(f"{c}[{o}]" for c, o in zip(r["route"], r["route_owners"])), "탐사" if r["explored"] else "미탐사")
    print(f"   주민 {r['start_residents']:,} -> {r['end_residents']:,} (최저 {r['lowest_residents']:,}) 도착 {r['totals']['arrived']} "
          f"귀환 {r['totals']['returned']} · 시작 주문 {r['order_at_start']} {r['order_at_start_why']}")
    print("   이동", {k: v[1:] for k, v in r["voyages"].items()})
    print(f"   거부 {r['refused']} · 생명유지 단계 {r['plant_level']} 남은 공사 {r['plant_projects_left']} · 화물 도착 {r['cargo_landed']} "
          f"운송 중 {r['cargo_on_the_way']} · 재개 {r['resumed']}")
    print("   탑승 주 비교", r["boarding_week"], "·", r["plain_hash"][:16])
    for e in r["errors"][:5]:
        print("   오류:", e)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("part", choices=("table", "flow", "saves", "migration"))
    ap.add_argument("--root", help="another checkout to measure")
    ap.add_argument("--sites", nargs="*", default=list(SITES), choices=SITES)
    ap.add_argument("--seeds", type=int, nargs="*", default=[42])
    ap.add_argument("--weeks", type=int, default=170)
    ap.add_argument("--ai", choices=("off", "others"), default="off")
    ap.add_argument("--power", action="store_true", help="force the power rules on too (memory only)")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ok = True
    if a.part == "table":
        res = table()
        for b in res["bodies"]:
            regs = "; ".join(f"{r['code']}[{r['owner']}] 주민 {r['residents']:,}{'' if r['explored'] else ' 미탐사'}{' 여객 시험 있음' if r['offered'] else ''}"
                             for r in b["regions_2035"]) if b["id"] != "earth" else f"지구 지역 {len(b['regions_2035'])}곳"
            print(f"{b['class']:<11} {b['name']}({b['id']}) 표면 {b['surface']} · {regs or '지역·노선 없음'}")
        print("천체", res["count"], "· 궤도 거점", [r["code"] for r in res["orbital"]], "· 지역 없는 노선", res["edges_without_region"])
        ok = res["count"] == 41 and not res["edges_without_region"]
    elif a.part == "flow":
        jobs = [(s, seed, a.weeks, a.ai, a.power) for s in a.sites for seed in a.seeds]
        with ProcessPoolExecutor(max(1, min(a.workers, len(jobs))), mp_context=get_context("spawn")) as ex:
            res = list(ex.map(_flow_job, jobs))
        for r in res:
            _print_flow(r)
        ok = not any(r["errors"] for r in res)
    elif a.part == "migration":
        res = {str(s): migration(s, a.weeks) for s in a.seeds}
        print(f"정상 게임 {a.weeks}주, 기존 자동 이주로 늘어난 사람:", res)
    else:
        res = saves(a.seeds[0])
        for k, v in res.items():
            if k != "opens":
                print(f"{k}: {v}")
        for k, v in res["opens"].items():
            print(f"  {k}: {v}")
    if a.json:
        a.json.write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print("결과:", "통과" if ok else "실패")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
