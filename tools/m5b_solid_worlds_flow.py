"""ETS-M5B-SOLID-WORLD-EXPANSION-R1: play one of the 31 solid worlds from the first survey to the last crew member back
home, week by week, headless, in the normal 2035 game, with only the player's normal orders:

  survey -> found an unmanned base -> the market really delivers -> build five facilities from what arrived -> uncrewed
  oxygen and water -> a crew of 25 -> ``--stay`` weeks of life there -> everybody goes home

The product policy answers none of the open questions, so there every order is refused (``--policy product`` shows that).
The default is the tests' fixture policy, which nobody approved: what it shows is that the rules work, not that the numbers
are right. Trip times are the real least-energy ones.

Checked every week: money changes only by recorded sources and sinks; the movement ledger and the saved block are sound;
the base never holds more of a good than was delivered to it; no leg carries more than its capacity; no other region's
owner or exploration flag changes because of the new base; people at the base = landed - left + births - deaths. One save is
written while the crew flies and one while it lives there; both, reopened and played on, must end with the same hash.

    .venv\\Scripts\\python tools/m5b_solid_worlds_flow.py vesta --owner EUR
    .venv\\Scripts\\python tools/m5b_solid_worlds_flow.py all --jobs 3 --json out.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("EARTHTOSPACE_SIM_THREADS", "1")  # small state: worker threads only wait for each other here

import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import game.core.engine  # noqa: E402,F401
from game.ai.controller import evaluate_all_ai_countries  # noqa: E402
from game.core.commands import BuildModuleCommand, FrontierCommand  # noqa: E402
from game.core.constants import (  # noqa: E402
    ESCROW_IN_TRANSIT, GOOD_CODE_BY_ID, LOCAL_OXYGEN, LOCAL_WATER, PROF_ENGINEER, PROF_LABORER, PROF_MACHINIST,
    STOCKPILE_COUNT, STOCKPILE_OFFSET, TIER_POWER, TIER_RADIATOR,
)
from game.core.engine import SimulationCore  # noqa: E402
from game.core.experiment_save import context_of  # noqa: E402
from game.core.persistence import SaveLoadError, load_simulation, save_simulation  # noqa: E402
from game.population import movement_ledger as moves  # noqa: E402
from game.space import frontier as F, settlement as S  # noqa: E402

SCENARIO = ROOT / "data" / "scenario_2035.json"
FIXTURE = ROOT / "tests" / "m5b_worlds_fixture_policy.json"
CREW = ((PROF_ENGINEER, 10), (PROF_MACHINIST, 10), (PROF_LABORER, 5))
CREW_SIZE = sum(n for _q, n in CREW)
SHIPPED = [sp for sp in range(STOCKPILE_COUNT) if GOOD_CODE_BY_ID[sp + STOCKPILE_OFFSET].startswith("goods.")]  # not the tanks
OWNERS = ("USA", "CHI", "EUR", "INI", "BRZ", "IDN")


def owner_for(body: str) -> str:
    """Spread the worlds over all six countries, so no result rests on one of them."""
    return OWNERS[list(F.worlds()).index(body) % len(OWNERS)]


def _status(st, body: str) -> str:
    return st.m5b_frontier["surveys"].get(body, {}).get("status", "")


def _site(st, body: str) -> int:
    return F.site_region(st, body) if body in st.m5b_frontier["sites"] else -1


def orders(core, body: str, stay: int) -> list:
    """The player's orders this week, read from the state alone (so a reopened game goes on the same way)."""
    st, me, week = core.state, int(core.player_country_id), int(core.state.current_week)

    def fc(action, **kw):
        return FrontierCommand(country_id=me, action=action, body_id=body, **kw)

    r = _site(st, body)
    if r < 0:
        s = _status(st, body)
        return [fc("found")] if s == F.DONE else [] if s == F.FLYING else [fc("survey", request_id=f"survey:{week}")]
    # existing rule: a project's deposit is fixed when it is ordered; if prices rose while its goods flew, it stops for good
    # (there is no top-up or cancel order). The player then orders the facility again and pays again.
    queued = {int(q["building_id"]) for q in st.construction_queue if q.get("stalled_reason") != "INSUFFICIENT_ESCROW"}
    plots = S._site_buildings(st, r)
    missing = [b for b in plots if int(st.bldg_level[b]) == 0]
    first = [b for b in missing if int(st.bldg_tier[b]) in (TIER_RADIATOR, TIER_POWER)]  # cooling and power before the rest
    todo = [b for b in first or missing if b not in queued]
    if todo:
        # a facility started on an empty store earns nothing, loses its cash and is bankrupt (existing rule) long before
        # the next load comes, so the player builds when every good the stores take is a quarter stocked
        if bool(np.any((st.region_stockpile[r] < 0.25 * st.region_stockpile_max[r])[SHIPPED])):
            return []
        return [BuildModuleCommand(country_id=me, site_id=r, module_type_id=st.bldg_idx_to_key[b], priority_slot=0) for b in todo]
    home = S._owner_earth_regions(st, me)[0]
    with F.site_view(st, body):
        vs = S._voyages(st)
        if not vs:
            if all(int(st.bldg_level[b]) > 0 for b in plots) and S.headroom(st) >= CREW_SIZE:
                return [fc("dispatch", region_id=home, profession=q, count=n, request_id=f"out:{q}") for q, n in CREW]
            return []
        landed = [int(v["arrived_week"]) for v in vs if v["kind"] == S.SETTLE and v["status"] == S.ARRIVED]
        if len(landed) < len(CREW) or week < max(landed) + stay:
            return []
        # a group that waited so long for the window that some of it grew into the next generation is ordered again
        out = [fc("cancel", voyage_id=int(v["id"])) for v in vs if v["status"] == S.PLANNED and v["wait"] == "ORIGIN_SHORT"]
        for q in S.SETTLER_PROFESSIONS:
            p = S._cohort(st, r, q)
            n = int(st.pop_size[p]) - S._reserved_from(st, int(st.pop_uid[p])) if p >= 0 else 0
            if n > 0:
                out.append(fc("withdraw", region_id=home, profession=q, count=min(n, S.MAX_GROUP), request_id=f"home:{q}:{week}"))
        return out


def finished(st, body: str) -> bool:
    r = _site(st, body)
    if r < 0:
        return False
    vs = st.m5b_frontier["sites"][body]["voyages"]
    return any(v["kind"] == S.RETURN for v in vs) and all(v["status"] not in S._OPEN for v in vs) and S.residents(st, r) == 0


class Watch:
    """The weekly checks and the week each step first happened."""

    def __init__(self, core, body: str) -> None:
        st = core.state
        self.body, self.errs, self.seen, self.cargo = body, [], {}, {}
        self.max_dry = self.died = self.born = 0.0
        self.n0 = int(st.region_id.shape[0])
        self.owner0, self.explored0 = st.region_owner_country_id.copy(), st.region_explored.copy()
        # least_people also counts the weeks in which a part of the crew was still flying (groups may board different
        # windows), so it says nothing about people lost; kept as recorded before. The stay is judged by least_full: the
        # fewest from the week the whole crew had landed until the first left.
        self.landed, self.least_people, self.least_full = 0, None, None

    def mark(self, name: str, week: int) -> None:
        self.seen.setdefault(name, week)

    def before(self, st) -> None:
        self.money, r = float(st.total_system_money()), _site(st, self.body)
        self.people0 = S.residents(st, r) if r >= 0 else 0

    def after(self, core, off_ai: bool) -> None:
        st, body, week = core.state, self.body, int(core.state.current_week) - 1
        dm = float(st.total_system_money()) - self.money - float(st.tick_money_minted) + float(st.tick_money_burned)
        if abs(dm) > 1e-9 * abs(self.money) + 1e-2:
            self.errs.append(f"W{week} 돈 장부 {dm}")
        self.errs += [f"W{week} 이동 장부 {x}" for x in moves.check(st)] + [f"W{week} 블록 {x}" for x in F.errors(st)]
        for cmd, code in core.last_command_rejections:
            if isinstance(cmd, FrontierCommand):
                self.errs.append(f"W{week} 거부 {cmd.action} {code}")
        if any(e["type"].startswith("INDEPENDENCE") for e in core.last_week_events):
            self.owner0 = st.region_owner_country_id[: self.n0].copy()  # the existing independence rule at work
        if off_ai and not (np.array_equal(st.region_owner_country_id[: self.n0], self.owner0)
                           and np.array_equal(st.region_explored[: self.n0], self.explored0)):
            self.errs.append(f"W{week} 기존 지역의 소유·탐사 표시가 바뀜")
        over = st.edge_capacity_used > st.edge_capacity_max + 0.5
        if bool(np.any(over)):
            self.errs.append(f"W{week} 수송량 초과 {np.flatnonzero(over).tolist()}")
        if _status(st, body) == F.DONE:
            self.mark("surveyed", week)
        r = _site(st, body)
        if r < 0:
            return
        self.mark("founded", week)
        live = np.flatnonzero((st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_dest_region == r)).tolist()
        for i in live:
            self.cargo.setdefault(int(st.escrow_cargo_id[i]), [int(st.escrow_good_id[i]), 0.0, True])[1] = float(st.escrow_qty[i])
        flying = {int(st.escrow_cargo_id[i]) for i in live}
        for cid, row in self.cargo.items():
            if row[2] and cid not in flying:
                row[2] = False
                self.mark("first_delivery", week)
        got = self.delivered()
        for sp in SHIPPED:
            g = sp + STOCKPILE_OFFSET
            have = float(st.region_stockpile[r, sp])
            if have > got.get(g, 0.0) + 1e-3 * max(1.0, have):
                self.errs.append(f"W{week} 배달되지 않은 재고 {GOOD_CODE_BY_ID[g]} {have} > {got.get(g, 0.0)}")
        bs = S._site_buildings(st, r)
        if all(int(st.bldg_level[b]) > 0 for b in bs):
            self.mark("built", week)
        if any(int(st.bldg_is_bankrupt[b]) for b in bs):
            self.errs.append(f"W{week} 시설 파산")
        people = S.residents(st, r)
        evs = [e for e in core.last_week_events if e.get("body_id") == body]
        landed = sum(int(e["n"]) for e in evs if e["type"] == "M5B_SETTLE_ARRIVED")
        left = sum(int(v["n"]) for v in st.m5b_frontier["sites"][body]["voyages"]
                   if v["kind"] == S.RETURN and int(v["boarded_week"]) == week)
        at = st.pop_region_id == r
        born, died = float(st.pop_weekly_births[at].sum()), float(st.pop_weekly_deaths[at].sum())
        self.born, self.died = self.born + born, self.died + died
        natural = people - self.people0 - landed + left
        if abs(natural) > born + died + int(at.sum()) + 1:
            self.errs.append(f"W{week} 주민 변화 {natural}가 출생 {born:.2f}·사망 {died:.2f}로 설명되지 않음")
        if any(v["status"] == S.EN_ROUTE and v["kind"] == S.SETTLE for v in st.m5b_frontier["sites"][body]["voyages"]):
            self.mark("crew_departed", week)
        self.landed += landed
        if landed:
            self.mark("crew_landed", week)
            if self.landed >= CREW_SIZE:
                self.mark("all_landed", week)
        if any(e["type"] == "M5B_RETURN_ARRIVED" for e in evs):
            self.seen["crew_home"] = week
        if people > 0 and self.people0 > 0:
            self.max_dry = max(self.max_dry, float(st.region_local_goods[r, LOCAL_OXYGEN, 3]), float(st.region_local_goods[r, LOCAL_WATER, 3]))
            if not left and "going_home" not in self.seen:
                self.least_people = people if self.least_people is None else min(self.least_people, people)
        if "all_landed" in self.seen and not left and "going_home" not in self.seen:
            self.least_full = people if self.least_full is None else min(self.least_full, people)
        if left:
            self.mark("going_home", week)

    def delivered(self) -> dict[int, float]:
        out: dict[int, float] = {}
        for g, q, flying in self.cargo.values():
            if not flying:
                out[g] = out.get(g, 0.0) + q
        return out


def play(core, body: str, stay: int, ai: str, limit: int, watch: Watch | None = None, saves: dict | None = None, tmp=None) -> None:
    st = core.state
    others = [c for c in range(int(st.country_id.shape[0])) if c != int(core.player_country_id)] if ai == "others" else []
    while not finished(st, body) and int(st.current_week) < limit:
        if saves is not None and body in st.m5b_frontier["sites"]:
            for name, on in (("flight", F.people_in_transit(st) > 0), ("stay", S.residents(st, _site(st, body)) > 0)):
                if on and name not in saves:
                    saves[name] = save_simulation(core, tmp / f"{body}_{name}.sav")
        if others:
            core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), others))
        core.enqueue_commands(orders(core, body, stay))
        if watch is not None:
            watch.before(st)
        core.step_week()
        if watch is not None:
            watch.after(core, not others)


def compressed(factor: float, tmp: Path) -> Path:
    """The fixture policy with shorter trips (an open question of the policy: the existing Mars leg is 8 weeks, not 37)."""
    p = json.loads(FIXTURE.read_text(encoding="utf-8"))
    p["values"]["leg_model"]["weeks_factor"] = factor
    out = tmp / "policy.json"
    out.write_text(json.dumps(p, ensure_ascii=False), encoding="utf-8")
    return out


def run(body: str, owner: str = "", seed: int = 1000, ai: str = "off", stay: int = 60, limit: int = 0, resume: bool = True,
        weeks_factor: float = 1.0, save_dir=None) -> dict:
    t0 = time.time()
    owner = owner or owner_for(body)
    tmp = Path(save_dir) if save_dir is not None else Path(tempfile.mkdtemp(prefix=f"m5b_{body}_"))
    policy = FIXTURE if weeks_factor == 1.0 else compressed(weeks_factor, tmp)
    core = SimulationCore.load_scenario(SCENARIO, seed=seed, m5b_frontier=str(policy))
    core.set_player_country(int(core.state.country_code_to_idx[owner]))
    limit = limit or 3000 + 8 * int(F.leg_of(core.state, body)["transit_weeks"])
    st, watch, saves = core.state, Watch(core, body), {} if resume else None
    play(core, body, stay, ai, limit, watch, saves, tmp)
    end, resumed = core.get_state_hash(), {}
    for name, path in (saves or {}).items():
        try:
            c = load_simulation(path, experiment=context_of(core))
        except SaveLoadError as exc:
            resumed[name] = False
            watch.errs.append(f"저장({name})이 다시 열리지 않음: {str(exc)[:160]}")
            continue
        play(c, body, stay, ai, limit)
        resumed[name] = c.get_state_hash() == end
    done = finished(st, body)
    errs = watch.errs + ([] if done else [f"{limit}주 안에 끝나지 않음"])
    if watch.max_dry > 0.05:
        errs.append(f"체류 중 산소·물 부족 {watch.max_dry:.1%}")
    if done and (watch.least_full or 0) < CREW_SIZE * 0.9:
        errs.append(f"{CREW_SIZE}명이 모두 도착한 뒤 귀환 전 최저 인원이 {watch.least_full}명")
    d = st.m5b_frontier
    return {"body": body, "owner": owner, "seed": seed, "ai": ai, "hash": end, "weeks": int(st.current_week), "done": done,
            "marks": watch.seen, "transit_weeks": F.leg_of(st, body)["transit_weeks"],
            "delivered": {GOOD_CODE_BY_ID[g]: round(q, 1) for g, q in sorted(watch.delivered().items())},
            "totals": dict(d["sites"][body]["totals"]) if body in d["sites"] else {}, "least_people": watch.least_people,
            "least_full_crew": watch.least_full,
            "births": round(watch.born, 2), "deaths": round(watch.died, 2), "max_shortage": round(watch.max_dry, 4),
            "resumed": resumed, "errors": errs[:20], "n_errors": len(errs), "seconds": round(time.time() - t0, 1),
            "ok": done and not errs and all(resumed.values()) and (not resume or len(resumed) == 2)}


def refusals(policy: Path = F.POLICY_FILE) -> dict[str, dict[str, str]]:
    """What the product policy answers to the first orders for every world, given through the engine."""
    out: dict[str, dict[str, str]] = {}
    core = SimulationCore.load_scenario(SCENARIO, seed=1000, m5b_frontier=str(policy))
    core.set_player_country(0)
    for body in F.worlds():
        for action in ("survey", "found", "dispatch"):
            core.enqueue_commands([FrontierCommand(country_id=0, action=action, body_id=body, request_id="q")])
            core.apply_pending_commands()
            out.setdefault(body, {})[action] = next((c for _x, c in core.last_command_rejections), "OK")
    return out


def _line(r: dict) -> str:
    m = r["marks"]
    steps = " ".join(f"{k}=W{m[k]}" for k in ("surveyed", "founded", "first_delivery", "built", "crew_departed", "crew_landed",
                                              "all_landed", "going_home", "crew_home") if k in m)
    return (f"{'통과' if r['ok'] else '실패'} {r['body']:<10}{r['owner']} 편도 {r['transit_weeks']}주 {steps} "
            f"이동 {r['totals']} 전원 도착 뒤 최저 {r['least_full_crew']}명 재개 {r['resumed']} {r['seconds']}초 {r['errors'][:3]}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("bodies", nargs="+", help="body ids or 'all'")
    ap.add_argument("--owner", default="")
    ap.add_argument("--seed", type=int, default=1000)
    ap.add_argument("--ai", choices=("off", "others"), default="off")
    ap.add_argument("--stay", type=int, default=60)
    ap.add_argument("--limit", type=int, default=0, help="weeks to give up after (0 = 3000 + 8 trips)")
    ap.add_argument("--weeks-factor", type=float, default=1.0, help="shorter trips than the real ones (8/37 = 0.216)")
    ap.add_argument("--no-resume", action="store_true")
    ap.add_argument("--policy", choices=("fixture", "product"), default="fixture")
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if a.policy == "product":
        res = refusals()
        for b, codes in res.items():
            print(f"{b:<10}", codes)
        return 0 if all(c != "OK" for v in res.values() for c in v.values()) else 1
    bodies = list(F.worlds()) if a.bodies == ["all"] else a.bodies
    args = [(b, a.owner, a.seed, a.ai, a.stay, a.limit, not a.no_resume, a.weeks_factor) for b in bodies]
    if a.jobs > 1:
        from concurrent.futures import ProcessPoolExecutor, as_completed

        with ProcessPoolExecutor(a.jobs) as ex:
            rows = []
            for f in as_completed([ex.submit(run, *x) for x in args]):
                rows.append(f.result())
                print(_line(rows[-1]), flush=True)
    else:
        rows = []
        for x in args:
            rows.append(run(*x))
            print(_line(rows[-1]), flush=True)
    rows.sort(key=lambda r: bodies.index(r["body"]))
    if a.json:
        a.json.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{sum(r['ok'] for r in rows)}/{len(rows)} 통과")
    return 0 if all(r["ok"] for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
