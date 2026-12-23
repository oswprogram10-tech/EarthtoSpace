"""ETS-M5B-SOLID-WORLD-EXPANSION-R1: bases on worlds the 2035 scenario has no region for (OFF by default).

One generic adapter, no branch per body (design 4.3): a world becomes a region of the game only after the player surveyed
it and founded an unmanned base there. From then on every existing rule runs on it unchanged: the weekly market reorders
its stores over the real route, ``BuildModuleCommand`` builds from what was really delivered, stage 2 gives power and
cooling, and the passenger rules of ``game.space.settlement`` send crews out and bring them home.

  survey    an existing mission flies to the world for as long as the trip really takes; it may fail
  found     a level-0 plot for each common support facility, empty stores, no people, no money, no goods, one route from
            the shared low-orbit hub. The founder operates the base; no sovereignty over the body is recorded.
            No older rule of the game does any of this (only a scenario file and an independence write a region's owner, and
            only a scenario file writes facility rows), so it is a decision of its own: ``site_activation``
  dispatch / withdraw / cancel   the passenger orders of ``game.space.settlement`` for that base, same gates

Physical facts come from the adapter's catalog. Everything that is a decision (which mission, capacity, store sizes, the
trip-time rule, operator right, uncrewed operation, crew on worlds the design calls unmanned) comes from the policy file;
a field nobody approved is null there and the order that needs it is refused with ``M5B_HOLD:<field>``.

Adapters: ``adapters()`` lists the modules with a ``WORLD_ADAPTER``; see docs/m5b_frontier_adapter_contract.md. A world whose
adapter has neither a surface (``solid``) nor a station in orbit (``orbit``) is refused here.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
from contextlib import contextmanager
from dataclasses import dataclass, fields
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from game.core.constants import (
    GOOD_ID_BY_CODE,
    LAYER_DEEP_SPACE,
    NODE_TYPE_ORBITAL_STATION,
    NODE_TYPE_SURFACE_OUTPOST,
    OWNER_COUNTRY,
    ROUTE_TYPE_ORBITAL_TRANSFER,
    STOCKPILE_COUNT,
    STOCKPILE_OFFSET,
    TIER_POWER,
    TIER_RADIATOR,
)
from game.economy.orders import REORDER_MIN_BATCH_FRAC
from game.space import settlement as _settle, supply_trial as _trial

ROOT = Path(__file__).resolve().parents[2]
ENV_FLAG = "ETS_M5B_FRONTIER"
BLOCK_VERSION = 1
START_VARIANT = "m5b_frontier_worlds"
SITE_PREFIX = "m5b_frontier_site:"
CODE_PREFIX = "world_"
HUB_CODE = "earth_leo_hub"  # the shared low-orbit hub every existing trip starts from
POLICY_SCHEMA = "ets.m5b.frontier_policy/1"
POLICY_FILE = ROOT / "data" / "m5b" / "solid_worlds_policy.json"
SAVE_FORMAT = 5207
TAG = "ets.experiment.m5b.frontier_worlds"
EXPERIMENT_VERSION = 1
CONTEXT_KIND = "m5b_frontier_worlds"
OTHER_BLOCKS = ("pol21", "m43_farm", "m44_treaty", "m45_relief", "m5a_journal", "m5b_settlement", "m5b_power",
                "m46_resources")

ACTIVATION = "level0_plots_on_hub_leg"  # the only activation this module can carry out
VALUE_KEYS = ("survey_mission", "operator_right", "site_activation", "leg_model", "leg_capacity", "store_capacity",
              "radiation_index", "uncrewed_operation", "gravity_g", "crewed", "conditions")
_BLOCK_KEYS = frozenset({"version", "scenario_id", "start_variant", "catalogs", "policy", "recipes", "base", "surveys",
                         "sites"})
_SURVEY_KEYS = frozenset({"country_uid", "mission_id", "started_week", "ended_week", "status", "request_id"})
FLYING, DONE, FAILED = "FLYING", "DONE", "FAILED"
OK = "OK"
CREW_ACTIONS = ("dispatch", "withdraw", "cancel")

REASON_KO: dict[str, str] = {
    "M5B_FRONTIER_OFF": "새 천체 개척 시험이 꺼져 있습니다",
    "M5B_NOT_PLAYER": "조작국만 명령할 수 있습니다",
    "M5B_UNKNOWN_WORLD": "목록에 없는 천체입니다",
    "M5B_NO_SURFACE": "단단한 표면이 없는 천체입니다(표면 거점 규칙 대상 아님)",
    "M5B_BAD_ACTION": "알 수 없는 명령입니다",
    "M5B_BAD_REQUEST": "요청 번호가 없거나 너무 깁니다",
    "M5B_SURVEY_RUNNING": "이 천체로 가는 탐사선이 이미 비행 중입니다",
    "M5B_ALREADY_SURVEYED": "이미 탐사를 마쳤습니다",
    "M5B_LAUNCH_REFUSED": "기존 발사 조건(기술·발사 슬롯·예산·추진제·모듈)이 부족합니다",
    "M5B_UNEXPLORED": "아직 탐사하지 않은 천체입니다",
    "M5B_ALREADY_FOUNDED": "이 천체에는 이미 거점이 있습니다",
    "M5B_NO_HOME": "조작국의 지구 지역이 없습니다",
    "M5B_NO_HUB": "공용 저궤도 허브가 없습니다",
    "M5B_UID_TAKEN": "이 거점의 영구 번호를 다른 지역이 이미 쓰고 있습니다",
    "M5B_NO_SITE": "이 천체에 거점이 없습니다",
    "M5B_DESIGN_UNCREWED": "설계서가 무인 개발로 정한 천체입니다",
    "M5B_COVERAGE": "실제로 도착할 보급과 재고로는 다음 화물까지 버틸 수 없습니다(도착 검증 시험)",
}


class FrontierError(ValueError):
    """The frontier test cannot be switched on here, or its catalog, policy or saved block is damaged."""


@dataclass(frozen=True)
class WorldAdapter:
    """What one family of worlds adds to this module. ``plots``: canonical building keys that get a level-0 plot.
    ``orbit``: no surface, but a station in orbit may be founded (never together with ``solid``)."""

    kind: str
    catalog: Path
    solid: bool
    plots: tuple[str, ...] = ()
    orbit: bool = False

    @property
    def founds(self) -> bool:
        return self.solid != self.orbit


@dataclass(frozen=True)
class World:
    adapter: WorldAdapter
    row: dict

    @property
    def body_id(self) -> str:
        return str(self.row["body_id"])

    @property
    def name_ko(self) -> str:
        return str(self.row["name_ko"])


_int, _num = _settle._int, _settle._num


# ------------------------------------------------------------------------------------------------ catalog and policy
@lru_cache(maxsize=1)
def adapters() -> tuple[WorldAdapter, ...]:
    # plain imports, so the packaged game contains them; another family of worlds adds its module here (one line)
    from game.space import giant_orbital, solid_worlds

    out = (solid_worlds.WORLD_ADAPTER, giant_orbital.world_adapter())
    if len({a.kind for a in out}) != len(out):
        raise FrontierError("두 어댑터의 이름이 같습니다")
    return out


@lru_cache(maxsize=1)
def worlds() -> dict[str, World]:
    out: dict[str, World] = {}
    for a in adapters():
        for row in json.loads(a.catalog.read_text(encoding="utf-8"))["bodies"]:
            b = str(row["body_id"])
            if b in out:
                raise FrontierError(f"천체 {b}가 두 번 등록되었습니다")
            out[b] = World(a, row)
    return out


def site_uid(body: str) -> int:
    """Permanent region id of a base: the game's own rule for a region code without a given one. It depends on the code
    alone, so neither the order of founding nor another family of worlds in the same game can shift it."""
    from game.geo.regions import derive_region_uids

    return int(derive_region_uids([CODE_PREFIX + body])[0])


@lru_cache(maxsize=1)
def catalog_hashes() -> dict[str, str]:
    """Content hash per adapter (line endings do not count)."""
    return {a.kind: hashlib.sha256(a.catalog.read_text(encoding="utf-8").encode("utf-8")).hexdigest() for a in adapters()}


def _frac(x) -> bool:
    return _num(x) and 0.0 < float(x) <= 1.0


def _per_body(v, ok) -> bool:
    return isinstance(v, dict) and all(isinstance(k, str) and ok(x) for k, x in v.items())


def _value_ok(key: str, v) -> bool:
    if key in ("gravity_g", "crewed"):
        return _per_body(v, _num if key == "gravity_g" else lambda x: isinstance(x, bool))
    if key == "conditions":
        return _per_body(v, lambda x: isinstance(x, list) and all(isinstance(k, str) for k in x))
    if v is None:
        return True
    if key == "survey_mission":
        from game.space.missions import ALL_MISSION_SPECS

        return isinstance(v, str) and v in ALL_MISSION_SPECS and not ALL_MISSION_SPECS[v].is_manned
    if key == "operator_right":
        return v == "operator_only"
    if key == "site_activation":
        return v == ACTIVATION
    if key == "leg_model":
        return isinstance(v, dict) and set(v) == {"kind", "weeks_factor"} and v["kind"] == "least_energy" \
            and _frac(v["weeks_factor"])
    if key == "leg_capacity":
        return _num(v) and float(v) > 0.0
    if key == "store_capacity":
        return isinstance(v, dict) and bool(v) and all(
            k in GOOD_ID_BY_CODE and 0 <= int(GOOD_ID_BY_CODE[k]) - STOCKPILE_OFFSET < STOCKPILE_COUNT
            and _num(x) and float(x) > 0.0 for k, x in v.items())
    if key == "radiation_index":
        return _num(v) and float(v) >= 0.0
    return _frac(v)  # uncrewed_operation


def policy_errors(p: Any) -> list[str]:
    if not isinstance(p, dict) or p.get("schema") != POLICY_SCHEMA or not isinstance(p.get("policy_id"), str) \
            or not isinstance(p.get("approved"), bool) or not isinstance(p.get("values"), dict) \
            or set(p["values"]) != set(VALUE_KEYS):
        return ["정책 파일의 형식이 맞지 않습니다"]
    return [f"정책 값이 맞지 않습니다: {k}" for k in VALUE_KEYS if not _value_ok(k, p["values"][k])]


def load_policy(path: str | Path | None = None) -> dict:
    p = json.loads(Path(path or POLICY_FILE).read_text(encoding="utf-8"))
    errs = policy_errors(p)
    if errs:
        raise FrontierError("; ".join(errs))
    return {k: p[k] for k in ("schema", "policy_id", "approved", "values")}


def session_sha(d: dict) -> str:
    """What two sessions must share to open each other's saves: the same worlds and the same policy."""
    trial = [d[_trial.KEY]] if _trial.KEY in d else []  # a save of the supply experiment opens only in the same experiment
    return hashlib.sha256(json.dumps([d["catalogs"], d["policy"], *trial], sort_keys=True).encode("utf-8")).hexdigest()


# ------------------------------------------------------------------------------------------------ switching on
def is_on(state) -> bool:
    return bool(getattr(state, "m5b_frontier", None))


def _recipe_fields() -> tuple[str, ...]:
    return ("bldg_def_id", "bldg_tier", "bldg_active_pms", "bldg_max_reserve", "bldg_wage_rate", "bldg_in_good_ids",
            "bldg_in_qty_per_lvl", "bldg_out_good_ids", "bldg_out_qty_per_lvl", "bldg_power_req_per_lvl",
            "bldg_heat_gen_per_lvl", "bldg_power_cap_per_lvl", "bldg_thermal_cap_per_lvl")


_SAME_EVERYWHERE = tuple(f for f in _recipe_fields() if f not in ("bldg_def_id", "bldg_max_reserve"))
_BASE_FIELDS = ("region_base_power_load", "region_base_heat_load")  # standing loads: a cost, the same at every space base


def _space_regions(state) -> list[int]:
    return [r for r in range(int(state.region_id.shape[0])) if int(state.region_has_atmosphere[r]) == 0]


def _common_recipes(state, keys) -> dict:
    """The scenario's own recipe of each facility, taken only when every space base has exactly the same one."""
    space = set(_space_regions(state))
    out: dict[str, dict] = {}
    for key in keys:
        rows = [b for b in range(int(state.bldg_id.shape[0]))
                if state.bldg_idx_to_key[b] == key and int(state.bldg_region_id[b]) in space]
        if not rows:
            raise FrontierError(f"2035 자료에 {key} 설비가 없습니다")
        for f in _SAME_EVERYWHERE:
            arr = getattr(state, f)
            if any(not np.array_equal(arr[rows[0]], arr[b]) for b in rows[1:]):
                raise FrontierError(f"{key}의 {f} 값이 거점마다 달라 공통 규격으로 쓸 수 없습니다")
        out[key] = {f: np.asarray(getattr(state, f)[rows[0]]).tolist() for f in _recipe_fields()}
        out[key]["name"] = str(state.bldg_display_names[rows[0]])
    return out


def maybe_enable(state, requested: bool | str | Path | None, scenario_id: str, supply_trial: str | dict | None = None) -> None:
    """Loader hook. ``True`` (or ``ETS_M5B_FRONTIER=1`` when nothing is said) uses the product policy file; a path names
    another policy file (tests). Creates no region, route, person, good or money.
    ``supply_trial``: game.space.supply_trial (OFF unless asked for)."""
    if requested is None:
        requested = os.environ.get(ENV_FLAG, "") == "1" and scenario_id == _settle.SCENARIO_2035
    if not requested:
        if supply_trial and supply_trial != "off":
            raise FrontierError("사전 비축·도착 검증 시험은 새 천체 개척 시험 안에서만 켤 수 있습니다")
        return
    if scenario_id != _settle.SCENARIO_2035 or int(state.start_year) != _settle.START_YEAR \
            or int(state.current_week) != 0 or int(state.pop_model_version) != 1:
        raise FrontierError("새 천체 개척 시험은 2035 시나리오 시작 시점에서만 켤 수 있습니다")
    if any(getattr(state, n, None) for n in OTHER_BLOCKS):
        raise FrontierError("새 천체 개척 시험은 다른 시험 설정과 함께 켤 수 없습니다")
    policy, trial = load_policy(None if requested is True else requested), _trial.setting(supply_trial)
    worlds()  # refuses a damaged catalog before anything is stored
    space = _space_regions(state)
    base = {}
    for f in _BASE_FIELDS:
        vals = {float(getattr(state, f)[r]) for r in space}
        if len(vals) != 1:
            raise FrontierError(f"{f} 값이 거점마다 달라 공통 규격으로 쓸 수 없습니다")
        base[f] = vals.pop()
    keys = sorted({k for a in adapters() if a.founds for k in a.plots})
    state.m5b_frontier = {
        "version": BLOCK_VERSION, "scenario_id": scenario_id, "start_variant": START_VARIANT,
        "catalogs": dict(catalog_hashes()), "policy": policy, "recipes": _common_recipes(state, keys), "base": base,
        "surveys": {}, "sites": {},
    }
    if trial is not None:
        state.m5b_frontier[_trial.KEY] = trial


# ------------------------------------------------------------------------------------------------ one base = one settlement
@lru_cache(maxsize=256)
def _site_of_body(body: str) -> _settle.Site:
    name = worlds()[body].name_ko
    return _settle.Site(SITE_PREFIX + body, CODE_PREFIX + body, name, f"{name} 거점", f"{name} 거점", f"{name} 거점 (시험)",
                        f"{name} (시험)", SAVE_FORMAT, TAG, CONTEXT_KIND, _settle._ARCADIA_START_KEYS, True, True)


def site_of_variant(variant: Any) -> _settle.Site | None:
    if not isinstance(variant, str) or not variant.startswith(SITE_PREFIX):
        return None
    body = variant[len(SITE_PREFIX):]
    return _site_of_body(body) if body in worlds() else None


@contextmanager
def site_view(state, body: str):
    """Run the passenger rules of ``game.space.settlement`` on this base: its own block stands in for the game's."""
    keep = state.m5b_settlement
    state.m5b_settlement = state.m5b_frontier["sites"][body]
    try:
        yield state
    finally:
        state.m5b_settlement = keep


def site_bodies(state) -> list[str]:
    return sorted(state.m5b_frontier["sites"]) if is_on(state) else []


def site_region(state, body: str) -> int:
    with site_view(state, body):
        return _settle.site_region(state)


def site_regions(state) -> frozenset[int]:
    return frozenset(site_region(state, b) for b in site_bodies(state))


def cash_in_transit(state) -> float:
    total = 0.0
    for b in site_bodies(state):
        with site_view(state, b):
            total += _settle.cash_in_transit(state)
    return total


def people_in_transit(state) -> int:
    n = 0
    for b in site_bodies(state):
        with site_view(state, b):
            n += _settle.people_in_transit(state)
    return n


# ------------------------------------------------------------------------------------------------ rules
def holds(state, body: str, action: str) -> list[str]:
    """Policy fields an order for this world needs and nobody has approved."""
    v, row = state.m5b_frontier["policy"]["values"], worlds()[body].row
    if action == "survey":
        need = ("survey_mission", "leg_model")
    elif action == "found":
        need = ("operator_right", "site_activation", "leg_model", "leg_capacity", "store_capacity", "radiation_index")
    elif action == "dispatch":
        need = ("uncrewed_operation",)
    else:
        return []  # nobody is ever kept from going home by an open question
    out = [k for k in need if v[k] is None]
    if action == "found" and row["gravity_g"] is None and body not in v["gravity_g"]:
        out.append("gravity_g")
    if action == "found":  # what the design asks of this world first, by name, until the policy says it is settled
        out += [f"conditions.{k}" for k in row.get("design_conditions", ()) if k not in v["conditions"].get(body, ())]
    if action == "dispatch" and row.get("design_uncrewed") and body not in v["crewed"]:
        out.append("crewed")
    return out


def leg_of(state, body: str) -> dict:
    leg, model = worlds()[body].row["leg_from_leo"], state.m5b_frontier["policy"]["values"]["leg_model"]
    weeks = max(1, math.ceil(float(leg["transit_weeks"]) * float(model["weeks_factor"]) - 1e-9))
    return dict(leg, transit_weeks=weeks)


def _home(state, c: int) -> int:
    own = _settle._owner_earth_regions(state, c)
    return own[0] if own else -1


def _survey_check(state, c: int, body: str, request_id: str) -> str:
    s = state.m5b_frontier["surveys"].get(body)
    if s is not None and s["status"] == FLYING:
        return "M5B_SURVEY_RUNNING"
    if s is not None and s["status"] == DONE:
        return "M5B_ALREADY_SURVEYED"
    return OK if isinstance(request_id, str) and 0 < len(request_id) <= 64 else "M5B_BAD_REQUEST"


def check(state, c: int, player: int, cmd) -> tuple[str, list[str]]:
    """(code, detail lines) of an order. The engine applies exactly this and a screen may show it."""
    if not is_on(state):
        return "M5B_FRONTIER_OFF", []
    if int(c) != int(player):
        return "M5B_NOT_PLAYER", []
    action, body = str(cmd.action), str(cmd.body_id)
    if action not in ("survey", "found", *CREW_ACTIONS):
        return "M5B_BAD_ACTION", []
    w = worlds().get(body)
    if w is None:
        return "M5B_UNKNOWN_WORLD", []
    if not w.adapter.founds:
        return "M5B_NO_SURFACE", []
    d = state.m5b_frontier
    open_q = holds(state, body, action)
    if open_q:
        return "M5B_HOLD:" + ",".join(open_q), []
    if action == "survey":
        from game.space.missions import launch_check

        code = _survey_check(state, int(c), body, cmd.request_id)
        if code == OK:  # the launch rules themselves, so that OK here means the order flies
            why = launch_check(state, _survey_launch(state, int(c), cmd)).code
            if why != OK:
                return "M5B_LAUNCH_REFUSED", [why]
        return code, []
    if action == "found":
        s = d["surveys"].get(body)
        if s is None or s["status"] != DONE or int(s["country_uid"]) != int(state.country_uid[int(c)]):
            return "M5B_UNEXPLORED", []
        if body in d["sites"]:
            return "M5B_ALREADY_FOUNDED", []
        if _home(state, int(c)) < 0:
            return "M5B_NO_HOME", []
        if HUB_CODE not in state.region_code_to_idx:
            return "M5B_NO_HUB", []
        return ("M5B_UID_TAKEN" if site_uid(body) in state.region_uid.tolist() else OK), []
    if body not in d["sites"]:
        return "M5B_NO_SITE", []
    if action == "dispatch" and w.row.get("design_uncrewed") and not d["policy"]["values"]["crewed"][body]:
        return "M5B_DESIGN_UNCREWED", []
    with site_view(state, body):
        if action == "dispatch":
            code, lines = _settle.dispatch_check(state, int(c), player, int(cmd.region_id), int(cmd.profession), int(cmd.count),
                                                 str(cmd.request_id))
            if code == OK and _trial.covers(state):
                seen = _trial.coverage(state, int(cmd.count), int(cmd.region_id))
                if not seen.ok:
                    return "M5B_COVERAGE", seen.text()
            return code, lines
        if action == "withdraw":
            return _settle.withdraw_check(state, int(c), player, int(cmd.region_id), int(cmd.profession), int(cmd.count),
                                          str(cmd.request_id))
        return _settle._base_block(state, int(c), player), []


def apply_command(state, c: int, player: int, cmd, host_credits=None) -> tuple[str, list[dict]]:
    """Apply a FrontierCommand. A refusal changes nothing."""
    code, _detail = check(state, c, player, cmd)
    if code != OK:
        return code, []
    body, c = str(cmd.body_id), int(c)
    if cmd.action == "survey":
        return _launch_survey(state, c, body, cmd, host_credits)
    if cmd.action == "found":
        return OK, [_found(state, c, body)]
    with site_view(state, body):
        code, evs = _settle.apply_command(state, c, player, cmd)
    return code, [dict(e, body_id=body) for e in evs]


def _survey_launch(state, c: int, cmd):
    """The launch order a survey order stands for."""
    from game.core.commands import LaunchMissionCommand

    return LaunchMissionCommand(country_id=c, mission_id=str(state.m5b_frontier["policy"]["values"]["survey_mission"]),
                                launch_site_id=int(cmd.region_id))


def _launch_survey(state, c: int, body: str, cmd, host_credits) -> tuple[str, list[dict]]:
    from game.space.missions import start_mission

    order = _survey_launch(state, c, cmd)
    entry = start_mission(state, order, host_credits, world_body=body, min_weeks=int(leg_of(state, body)["transit_weeks"]))
    if entry is None:
        return "M5B_LAUNCH_REFUSED", []
    state.m5b_frontier["surveys"][body] = {
        "country_uid": int(state.country_uid[c]), "mission_id": order.mission_id, "started_week": int(state.current_week),
        "ended_week": -1, "status": FLYING, "request_id": str(cmd.request_id)}
    return OK, [{"type": "M5B_SURVEY_LAUNCHED", "body_id": body, "weeks": int(entry["total_weeks"])}]


def survey_ended(state, mission: dict, success: bool) -> None:
    """Called by the mission rule when a survey of one of these worlds ends."""
    s = state.m5b_frontier["surveys"].get(str(mission["world_body"])) if is_on(state) else None
    if s is not None and s["status"] == FLYING:
        s["status"] = DONE if success else FAILED
        s["ended_week"] = int(state.current_week)


# ------------------------------------------------------------------------------------------------ founding
# Every region_* and bldg_* array must be decided here, so a new array cannot slip in with a silent zero.
_REGION_SET = frozenset({
    "region_id", "region_uid", "region_layer", "region_node_type", "region_owner_country_id", "region_market_id",
    "region_gravity_g", "region_radiation", "region_solar_flux", "region_explored",
    "region_orbit_radius", "region_orbit_angle_deg", "region_angular_speed_deg", "region_power_override",
    "region_self_sufficiency_ema", "region_stockpile_max", "region_independence_cap",
    "region_independence_will", "region_independence_quadrant", *_BASE_FIELDS})
# region_has_atmosphere is the engine's "open air, Earth rules" switch and not physics: it stays 0 on Venus and Titan too
# (with 1 the modules are refused and life support is skipped). Batteries, schools, defence, identity and market access would be
# gifts, so a new base has none.
_REGION_ZERO = frozenset({
    "region_max_battery_cap", "region_market_access", "region_identity_c", "region_latitude", "region_has_atmosphere",
    "region_turmoil", "region_emergency_power_reserve",
    "region_prev_residual_power", "region_local_goods", "region_stockpile", "region_weekly_deaths",
    "region_edu_inst_lvl", "region_uni_levels", "region_visual_xy", "region_crisis_weeks", "region_local_defense",
    "region_crisis_stage", "region_prod_buf", "region_cons_buf", "region_lost_buf", "region_reorder_req",
    "escrow_settled_count_by_region"})
_BLDG_SET = frozenset({"bldg_id", "bldg_uid", "bldg_region_id", "bldg_owner_entity_id", "bldg_efficiency",
                       "bldg_min_input_ratio", "bldg_throttle", "bldg_pm_last_changed_week", "bldg_anchor_uid",
                       *_recipe_fields()})
_BLDG_ZERO = frozenset({
    "bldg_level", "bldg_anchor_kind", "bldg_cash_reserve", "bldg_reserved_cash", "bldg_employment_ratio",
    "bldg_is_bankrupt", "bldg_prev_tick_actual_output", "bldg_job_slots", "bldg_employed_by_prof",
    "bldg_submitted_in_qty", "bldg_alloc_in_qty", "bldg_revenue", "bldg_input_cost", "bldg_wages_paid",
    "bldg_taxes_paid", "bldg_expected_wages", "bldg_expected_tax", "bldg_deficit_streak", "bldg_insolvent_streak"})


def _array_fields(state, prefix: str) -> list[str]:
    return [f.name for f in fields(type(state))
            if (f.name.startswith(prefix) or (prefix == "region_" and f.name == "escrow_settled_count_by_region"))
            and isinstance(getattr(state, f.name), np.ndarray)]


def _append(state, names: list[str], known: frozenset, zero: frozenset, rows: list[dict]) -> None:
    bad = sorted(set(names) - known - zero)
    if bad:
        raise FrontierError(f"새 거점 행을 채우는 방법이 정해지지 않은 항목: {bad}")
    for name in names:
        arr = getattr(state, name)
        new = np.zeros((len(rows), *arr.shape[1:]), dtype=arr.dtype)
        if name in known:
            for i, row in enumerate(rows):
                new[i] = row[name]
        setattr(state, name, np.concatenate([arr, new]))


def _orbit_picture(a_au: float, index: int) -> tuple[float, float, float]:
    """Where the system picture draws the base: farther out for a farther world (log scale, inside the picture), spread by
    list position. A drawing aid, read by no rule. TODO(display)"""
    return min(0.95, 0.30 + 0.16 * math.log2(1.0 + a_au)), (index * 137.5) % 360.0, 360.0 * 7.0 / (365.25 * a_au ** 1.5)


def _found(state, c: int, body: str) -> dict:
    from game.geo.graph import add_edge

    d, w = state.m5b_frontier, worlds()[body]
    val, row = d["policy"]["values"], w.row
    region_fields, bldg_fields = _array_fields(state, "region_"), _array_fields(state, "bldg_")
    radius, angle, speed = _orbit_picture(float(row["sun_distance_au"]), list(worlds()).index(body))
    cap = np.zeros(state.region_stockpile_max.shape[1])
    for g, x in val["store_capacity"].items():
        cap[int(GOOD_ID_BY_CODE[g]) - STOCKPILE_OFFSET] = float(x)
    r = int(state.region_id.shape[0])
    peer = _space_regions(state)[0]
    reg = {
        "region_id": int(state.region_id.max()) + 1, "region_uid": site_uid(body), "region_layer": LAYER_DEEP_SPACE,
        "region_node_type": NODE_TYPE_ORBITAL_STATION if w.adapter.orbit else NODE_TYPE_SURFACE_OUTPOST,
        "region_owner_country_id": c,
        "region_market_id": int(state.region_market_id[_home(state, c)]),
        "region_gravity_g": float(row["gravity_g"] if row["gravity_g"] is not None else val["gravity_g"][body]),
        "region_radiation": float(val["radiation_index"]), "region_solar_flux": float(row["solar_flux"]),
        "region_explored": 1, "region_orbit_radius": radius, "region_orbit_angle_deg": angle,
        "region_angular_speed_deg": speed, "region_power_override": -1.0,
        "region_self_sufficiency_ema": -1.0, "region_stockpile_max": cap,
        "region_independence_cap": state.region_independence_cap[peer], "region_independence_will": 0.0,
        "region_independence_quadrant": 0, **d["base"]}
    plots = w.adapter.plots
    b0, id0, uid0 = int(state.bldg_id.shape[0]), int(state.bldg_id.max()) + 1, int(state.next_bldg_uid)
    owner = (np.int64(OWNER_COUNTRY) << np.int64(56)) | np.int64(c)
    rows = [{**{f: d["recipes"][k][f] for f in _recipe_fields()},
             "bldg_id": id0 + i, "bldg_uid": uid0 + i, "bldg_region_id": r, "bldg_owner_entity_id": owner,
             "bldg_efficiency": 1.0, "bldg_min_input_ratio": 1.0, "bldg_throttle": 1.0, "bldg_pm_last_changed_week": -12,
             "bldg_anchor_uid": -1} for i, k in enumerate(plots)]
    _append(state, region_fields, _REGION_SET, _REGION_ZERO, [reg])
    state.next_region_uid = max(int(state.next_region_uid), int(reg["region_uid"]) + 1)
    code = CODE_PREFIX + body
    state.region_idx_to_code.append(code)
    state.region_code_to_idx[code] = r
    state.region_display_names.append(f"{w.name_ko} 거점")
    state.region_parent_code.append("sun" if row["parent_id"] == "sun" else str(row["parent_id"]))
    _append(state, bldg_fields, _BLDG_SET, _BLDG_ZERO, rows)
    state.next_bldg_uid = uid0 + len(plots)
    for i, k in enumerate(plots):
        state.bldg_idx_to_key.append(k)
        state.bldg_code_to_idx[(r, k)] = b0 + i
        state.bldg_display_names.append(str(d["recipes"][k]["name"]))
    leg = leg_of(state, body)
    edge = add_edge(state, int(state.region_code_to_idx[HUB_CODE]), r, ROUTE_TYPE_ORBITAL_TRANSFER,
                    delta_v=float(leg["delta_v_km_s"]), capacity_max=float(val["leg_capacity"]),
                    transit_weeks=int(leg["transit_weeks"]), synodic_weeks=int(leg["synodic_weeks"]),
                    window_offset=int(leg["window_offset"]))
    hab = next(uid0 + i for i, k in enumerate(plots) if k == _settle.HAB_KEY)
    d["sites"][body] = {
        "version": _settle.BLOCK_VERSION, "scenario_id": d["scenario_id"], "start_variant": SITE_PREFIX + body,
        "site_uid": int(reg["region_uid"]), "site_code": code,
        "start": {"residents": 0, "hab_bldg_uid": hab, "owner_uid": int(state.country_uid[c])},
        "next_id": 1, "voyages": [], "totals": {"arrived": 0, "returned": 0}}
    return {"type": "M5B_BASE_FOUNDED", "body_id": body, "region_id": r, "region_uid": int(reg["region_uid"]),
            "edge": int(edge), "transit_weeks": int(leg["transit_weeks"])}


# ------------------------------------------------------------------------------------------------ weekly
def _support_rows(state, r: int) -> list[int]:
    """Working reactors, radiators and oxygen/water plants of a base."""
    return [b for b in _settle._site_buildings(state, r)
            if int(state.bldg_level[b]) > 0 and int(state.bldg_is_bankrupt[b]) == 0
            and (int(state.bldg_tier[b]) in (TIER_RADIATOR, TIER_POWER) or _settle._is_ls_plant(state, b))]


def hold_small_loads(state) -> list[dict] | None:
    """Between stage 3 and stage 4: a base's store reorder waits until one depot of the same owner or market can spare a
    real load, a quarter of the store (REORDER_MIN_BATCH_FRAC, the existing reorder batch) or all that is still missing.

    Without it a leg of hundreds of weeks is fed with whatever each week happens to leave over, down to fractions of a
    unit, and those loads fill the shared table of cargo in flight: no other region could then send anything at all.
    The surplus is measured with the existing keep-back shares (20% on Earth, 50% in space); stage 4 decides and pays.
    With experiment A on, ``supply_trial.order_ahead`` decides instead."""
    if _trial.orders_ahead(state):
        return _trial.order_ahead(state)
    _hold(state, site_regions(state), site_regions(state))
    return None


def _hold(state, all_bases, bases) -> None:
    keep = np.where(state.region_has_atmosphere != 0, 0.20, 0.50)[:, None] * state.region_stockpile_max
    spare = np.maximum(0.0, state.region_stockpile - keep)
    spare[sorted(all_bases)] = 0.0
    for r in sorted(bases):
        near = ((state.region_market_id == state.region_market_id[r])
                | (state.region_owner_country_id == state.region_owner_country_id[r]))
        best = np.max(spare[near], axis=0)
        req = state.region_reorder_req[r]
        load = np.minimum(REORDER_MIN_BATCH_FRAC * state.region_stockpile_max[r], req)
        req[best < load] = 0.0


def advance_week(state) -> list[dict]:
    """End of the tick, after stage 8: the passenger rules on each base (body id order), then the approved uncrewed
    operation of the support plants of bases nobody lives in (no jobs, no wages; inputs, power and heat as always)."""
    out: list[dict] = []
    ratio, recipes = state.m5b_frontier["policy"]["values"]["uncrewed_operation"], state.m5b_frontier["recipes"]
    for body in site_bodies(state):
        with site_view(state, body):
            evs = _settle.prioritize_life_support(state) + _settle.prioritize_habitation(state) + _settle.advance_week(state)
            r = _settle.site_region(state)
            if _settle.residents(state, r) == 0:
                # nobody lives here to bid for: vacancies keep the recipe's wage instead of rising 2% every week
                for b in _settle._site_buildings(state, r):
                    state.bldg_wage_rate[b] = recipes[state.bldg_idx_to_key[b]]["bldg_wage_rate"]
                for b in _support_rows(state, r) if ratio is not None else ():
                    state.bldg_employment_ratio[b] = np.float32(ratio)
        out.extend(dict(e, body_id=body) for e in evs)
    return out


# ------------------------------------------------------------------------------------------------ save / hash / checks
def encode(state) -> dict:
    return copy.deepcopy(state.m5b_frontier)


def decode(raw: Any, state) -> dict:
    if not isinstance(raw, dict):
        raise FrontierError("새 천체 개척 블록이 사전이 아닙니다")
    keep, state.m5b_frontier = state.m5b_frontier, copy.deepcopy(raw)
    try:
        errs = errors(state)
        d = state.m5b_frontier
    finally:
        state.m5b_frontier = keep
    if errs:
        raise FrontierError("; ".join(errs[:3]))
    return d


def hash_update(h, state) -> None:
    h.update(b"m5b_frontier")
    h.update(json.dumps(state.m5b_frontier, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def errors(state) -> list[str]:
    """Problems with the block (empty when OFF or sound)."""
    d = getattr(state, "m5b_frontier", None)
    if not d:
        return []
    try:
        if _trial.KEY in d and not _trial.valid(d[_trial.KEY]):
            return ["사전 비축·도착 검증 시험 설정이 손상되었습니다"]
        if set(d) - {_trial.KEY} != _BLOCK_KEYS or not _int(d["version"]) or d["version"] != BLOCK_VERSION \
                or d["scenario_id"] != _settle.SCENARIO_2035 or d["start_variant"] != START_VARIANT \
                or int(state.start_year) != _settle.START_YEAR or int(state.pop_model_version) != 1:
            return ["새 천체 개척 블록의 판/시나리오가 맞지 않습니다"]
        if d["catalogs"] != catalog_hashes():
            return ["저장된 천체 목록이 이 게임의 목록과 다릅니다"]
        out = policy_errors(d["policy"])
        if out:
            return out
        if any(getattr(state, n, None) for n in OTHER_BLOCKS):
            return [MSG_TWO_BLOCKS]
        flying = {str(m["world_body"]) for m in state.active_missions if m.get("world_body")}
        for body, s in d["surveys"].items():
            if body not in worlds() or set(s) != _SURVEY_KEYS or s["status"] not in (FLYING, DONE, FAILED) \
                    or _settle._row_of_uid(state.country_uid, int(s["country_uid"])) < 0 \
                    or (s["status"] == FLYING) != (body in flying) or (s["status"] == FLYING) != (s["ended_week"] == -1):
                out.append(f"{body} 탐사 기록이 손상되었습니다")
        if flying - set(d["surveys"]):
            out.append("기록에 없는 탐사선이 비행 중입니다")
        for body in sorted(d["sites"]):
            if body not in worlds() or d["surveys"].get(body, {}).get("status") != DONE \
                    or d["sites"][body].get("start_variant") != SITE_PREFIX + body:
                out.append(f"{body} 거점 기록이 탐사 기록과 맞지 않습니다")
                continue
            with site_view(state, body):
                out.extend(f"{body}: {e}" for e in _settle.errors(state))
            rows = [r for r, code in enumerate(state.region_idx_to_code) if code == CODE_PREFIX + body]
            if len(rows) != 1 or int(state.region_uid[rows[0]]) != site_uid(body):
                out.append(f"{body}: 거점의 영구 번호가 맞지 않습니다")
            elif int(state.region_has_atmosphere[rows[0]]) != 0:
                out.append(f"{body}: 야외 생활 표시가 켜져 있습니다(지구 규칙이 적용됨)")
        coded = {c for c in state.region_idx_to_code if c.startswith(CODE_PREFIX)}
        if coded != {CODE_PREFIX + b for b in d["sites"]}:
            out.append("거점 지역과 거점 기록이 맞지 않습니다")
        return out
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
        return [f"새 천체 개척 블록이 손상되었습니다 ({exc})"]


# ------------------------------------------------------------------------------------------------ save envelope
MSG_NEEDS_OPT_IN = "새 천체 개척 시험 저장입니다. 같은 천체 목록과 같은 정책으로 이 시험을 켠 2035 게임에서만 열 수 있습니다(현재 게임은 그대로)"
MSG_TWO_BLOCKS = "새 천체 개척과 다른 시험의 기록이 한 게임에 함께 있어 저장하지 않습니다(이전 저장 파일은 그대로)"
MSG_PLAIN_BLOCK = "새 천체 개척 블록이 다른 저장 형식에 들어 있습니다. 열지 않고 파일도 바꾸지 않습니다"


def session_context(state):
    from game.core.experiment_save import ExperimentContext

    return ExperimentContext(True, _settle.SCENARIO_2035, str(state.geo_map_id), CONTEXT_KIND, session_sha(state.m5b_frontier))


def refuse_mixed_save(state) -> None:
    """Before anything is written: a game that also carries another test's block (such as a station that uses the game's one
    settlement block) would be saved in that test's envelope, which nothing can open again."""
    from game.core.persistence import SaveLoadError

    if any(getattr(state, n, None) for n in OTHER_BLOCKS):
        raise SaveLoadError(MSG_TWO_BLOCKS)


def is_payload(payload: Any) -> bool:
    return isinstance(payload, dict) and (payload.get("__experiment__") == TAG or payload.get("__save_format__") == SAVE_FORMAT)


def raw_marks_envelope(raw: bytes) -> bool:
    """True if a top-level envelope marker in the raw bytes, repeated or not, is this test's (never raises)."""
    import io

    import msgpack

    try:
        up = msgpack.Unpacker(io.BytesIO(raw), raw=False)
        for _ in range(up.read_map_header()):
            key = up.unpack()
            if key in ("__experiment__", "__save_format__"):
                if up.unpack() in (TAG, SAVE_FORMAT):
                    return True
            else:
                up.skip()
    except Exception:
        return False
    return False


def strict_unpack(raw: bytes) -> dict:
    """Decode refusing any map with a repeated key."""
    import msgpack
    from game.core.persistence import SaveLoadError

    try:
        return msgpack.unpackb(raw, raw=False, object_pairs_hook=_settle._no_repeated_keys)
    except _settle._RepeatedKey as exc:
        raise SaveLoadError(f"새 천체 개척 시험 저장에 같은 키({exc.args[0]!r})가 두 번 이상 있습니다(손상)") from None
    except Exception as exc:
        raise SaveLoadError("새 천체 개척 시험 저장 데이터를 해독할 수 없습니다(손상)") from exc


def wrap(core, inner: dict) -> dict:
    from game.core.persistence import SaveLoadError

    st, p = core.state, int(getattr(core, "player_country_id", -1))
    if not (0 <= p < int(st.country_id.shape[0])):
        raise SaveLoadError("조작국이 정해지지 않아 새 천체 개척 시험 저장을 쓸 수 없습니다")
    return {"__save_format__": SAVE_FORMAT, "__experiment__": TAG, "__experiment_version__": EXPERIMENT_VERSION,
            "base_format": _settle.BASE_FORMAT, "scenario_id": _settle.SCENARIO_2035, "geo_map_id": str(st.geo_map_id),
            "session_sha256": session_sha(st.m5b_frontier),
            "player": {"uid": int(st.country_uid[p]), "code": str(st.country_idx_to_code[p])}, "state": inner}


def unwrap(env: dict, ctx) -> tuple[dict, dict]:
    from game.core.persistence import SaveLoadError

    if ctx is None or not getattr(ctx, "opt_in", False) or ctx.kind != CONTEXT_KIND \
            or env.get("session_sha256") != ctx.data_sha256:
        raise SaveLoadError(MSG_NEEDS_OPT_IN)
    want = {"__save_format__": SAVE_FORMAT, "__experiment__": TAG, "__experiment_version__": EXPERIMENT_VERSION,
            "base_format": _settle.BASE_FORMAT, "scenario_id": _settle.SCENARIO_2035, "geo_map_id": ctx.geo_map_id}
    if any(type(env.get(k)) is not type(v) or env.get(k) != v for k, v in want.items()):
        raise SaveLoadError("새 천체 개척 시험 저장의 형식·시나리오·지도가 맞지 않습니다")
    inner, player = env.get("state"), env.get("player")
    if not isinstance(inner, dict) or inner.get("__save_format__") != _settle.BASE_FORMAT \
            or not isinstance(inner.get("m5b_frontier"), dict) or not inner["m5b_frontier"] \
            or any(inner.get(n) for n in OTHER_BLOCKS):
        raise SaveLoadError("새 천체 개척 시험 저장의 게임 상태가 형식 6 + 시험 블록이 아닙니다(손상)")
    try:
        same = session_sha(inner["m5b_frontier"]) == env["session_sha256"]
    except (KeyError, TypeError, ValueError):
        same = False
    if not same:
        raise SaveLoadError("새 천체 개척 시험 저장의 정책·천체 목록 기록이 서로 다릅니다(손상)")
    if not isinstance(player, dict) or not _int(player.get("uid")) or not isinstance(player.get("code"), str):
        raise SaveLoadError("새 천체 개척 시험 저장의 조작국 기록이 없습니다(손상)")
    return inner, player


# ------------------------------------------------------------------------------------------------ read-only view
def reason_text(code: str, body: str = "") -> str:
    if code.startswith("M5B_HOLD:"):
        return "아직 결정되지 않은 항목이 있어 실행하지 않습니다: " + code.split(":", 1)[1]
    if code in REASON_KO:
        return REASON_KO[code]
    text = _settle.reason_text(code)
    return text.replace(_settle.SHACKLETON.name_ko, worlds()[body].name_ko) if body in worlds() else text


@dataclass(frozen=True, slots=True)
class WorldStatus:
    body_id: str
    name_ko: str
    status: str               # HOLD / READY / FLYING / SURVEYED / FAILED / FOUNDED
    holds: tuple[str, ...]    # open questions of any step
    region_id: int
    residents: int
    travelling: int


def status(state) -> tuple[WorldStatus, ...]:
    """Every registered world a base can be founded at, as it stands. Read only."""
    out = []
    d = state.m5b_frontier
    for body, w in worlds().items():
        if not w.adapter.founds:
            continue
        open_q = tuple(dict.fromkeys(q for a in ("survey", "found", "dispatch") for q in holds(state, body, a)))
        r = people = moving = -1
        if body in d["sites"]:
            with site_view(state, body):
                r = _settle.site_region(state)
                people, moving = _settle.residents(state, r), _settle.people_in_transit(state)
        s = d["surveys"].get(body)
        st = "FOUNDED" if r >= 0 else {FLYING: FLYING, DONE: "SURVEYED", FAILED: FAILED}[s["status"]] if s else \
            "HOLD" if holds(state, body, "survey") else "READY"
        out.append(WorldStatus(body, w.name_ko, st, open_q, r, max(0, people), max(0, moving)))
    return tuple(out)
