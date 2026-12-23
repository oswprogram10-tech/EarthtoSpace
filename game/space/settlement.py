"""ETS-M5B-SHACKLETON-FIRST-SETTLEMENT-R1: the first civilian settlement of the 2035 Shackleton base (OFF by default).

OFF unless a run explicitly picks the test start ("2035년 섀클턴 첫 정착 시험 (M5-B, 무인 시작)", offered in the start
dialog only with ``ETS_M5B_SETTLEMENT=1``; in code ``m5b_settlement=True`` on ``SimulationCore.load_scenario``). The
environment flag alone switches nothing on: it only shows that start. When OFF, ``SimState.m5b_settlement`` is an
empty dict: nothing is computed, saved or hashed, and every 1836/1957/2035 game and save is byte for byte unchanged.
The normal 2035 start (about 1,950 Shackleton residents) is never changed, with or without the flag.

The test start is the normal 2035 start with Shackleton alone changed (built at load time, never shipped as data):

* its four resident cohorts are emptied (0 people; their cash, 97,000, is not part of the test start), all its jobs
  are empty, the habitation module is an unbuilt site (level 0, no jobs, its cash reserve kept), and its spacecraft
  module stock is empty, so the module can only be built once modules really arrive by cargo;
* everything else (tanks, reactor, radiators, life-support plant, Earth, the other bases, every country) is the
  normal 2035 start.

Flow, with existing rules only (no new automatic orders, no new market rule, no new production):

1. 0 people: the base runs uncrewed (existing rules: no staff, no output, no wages).
2. The player orders the habitation module with the normal ``BuildModuleCommand``; its materials are bought and
   carried by the normal market and escrow; it completes by the normal construction step.
3. Support gates (``support_gates``) read the base: habitation nameplate, power and cooling, oxygen and water tanks
   with a working life-support plant, food stock and operating funds, for the residents plus everyone already on the
   way plus the new group. Any gate that fails refuses the order with its exact reason.
4. ``SettlementCommand(action="dispatch")``: real people of one profession from a cohort of the player's own Earth
   region, over the real route from that region to Shackleton (the market's cargo route table,
   ``build_region_path_tables``; no tech read). Each leg departs only when
   its launch window is open and that leg has capacity left after this week's market (``PASSENGER_CAPACITY_PER_PERSON``
   per person); otherwise the group waits where it is, with the reason. Spare capacity on any other edge never
   counts. People leave their cohort when the first leg departs (their share of its cash travels with them and stays
   in the money total) and join a Shackleton cohort when the last leg lands.
5. Hiring and wages then follow the existing stage 8 / stage 7 rules: one arrival can fill at most one matching job.
6. ``SettlementCommand(action="withdraw")``: residents go home over the real route back to an Earth region of the
   owner, the same way. ``action="cancel"`` stops a group that has not left (nobody moved) or turns a group waiting
   at a hub around to its origin.
7. Saved only inside its own experimental envelope (``EXPERIMENT_SAVE_FORMAT``), which every other loader and every
   session that is not this test start refuses. Each group lands once; a reload never repeats an arrival.

The existing periodic Earth -> space migration never moves people into the test base (it would admit them because any
edge touching the base had spare room, which is not a passenger route): only these groups do.

Mission completion (``mission.lunar_crewed_landing``) and cargo arrival add no residents (existing rules, unchanged).

ETS-M5B-ARCADIA-SETTLEMENT-FLOW-R1: a second start of the same block, ``ARCADIA`` ("2035년 아르카디아 여객 시험"), runs the
same passenger rules (steps 4-7: gates, route, windows, capacity, boarding, landing, withdrawal, cancel) for the crewed
Mars base Arcadia. It is the normal 2035 start with nothing changed: residents, stocks, buildings and money are the
official ones; only the block is added. What stays Shackleton only (``Site.uncrewed``): the emptied start and the weekly
oxygen/water and habitation hiring priority. Its saves use their own envelope, and neither start opens the other's.

ETS-M5B-ELIGIBLE-EXISTING-SITE-FLOW-R1: two more crewed starts of the same block, ``TRANQUILLITATIS`` (the Chinese lunar base
Mare Tranquillitatis) and ``BENNU`` (the Brazilian asteroid base), run the same passenger rules with nothing new: the
official 2035 start is kept (Bennu's 200 residents and its unexplored flag included), each has its own save envelope, and the
combined power test (5204) stays Shackleton/Arcadia only. Bennu alone has one extra refusal, ``M5B_UNEXPLORED``: no new
group is sent while the asteroid is still unexplored (returns and cancels are not new settlement and are not held back).
Ceres and Psyche have no start here: every route passes another country's Mars base (see ``settlement_eligibility``).
"""

from __future__ import annotations

import copy
import io
import json
import logging
import math
import os
from dataclasses import dataclass
from typing import Any

import numpy as np

from game.core.constants import (
    GOOD_ID_BY_CODE,
    LOCAL_GOOD_OFFSET,
    LOCAL_HABITATION,
    LOCAL_OXYGEN,
    LOCAL_WATER,
    PROF_ENGINEER,
    PROF_LABORER,
    PROF_MACHINIST,
    PROF_MINER,
    STOCKPILE_OFFSET,
    TIER_INDUSTRY,
    TIER_LIFE_SUPPORT,
    TIER_POWER,
    TIER_RADIATOR,
)

log = logging.getLogger(__name__)

ENV_FLAG = "ETS_M5B_SETTLEMENT"
SCENARIO_2035 = "scenario_2035"
START_YEAR = 2035
SITE_CODE = "luna_shackleton"
HAB_KEY = "building.space_hab_module"
START_VARIANT = "m5b_settlement_uncrewed"
START_LABEL = "2035년 섀클턴 첫 정착 시험 (M5-B, 무인 시작)"
BLOCK_VERSION = 1

# Experimental save envelope (never a normal format number; normal saves are format 6).
EXPERIMENT_SAVE_FORMAT = 5201
EXPERIMENT_TAG = "ets.experiment.m5b.settlement"
EXPERIMENT_VERSION = 1
BASE_FORMAT = 6
CONTEXT_KIND = "m5b_settlement"
OTHER_BLOCKS = ("pol21", "m43_farm", "m44_treaty", "m45_relief", "m5a_journal")

# ETS-M5B-ARCADIA-SETTLEMENT-FLOW-R1: the crewed Arcadia start of the same block
ARCADIA_CODE = "mars_arcadia"
ARCADIA_VARIANT = "m5b_arcadia_passengers"
ARCADIA_LABEL = "2035년 아르카디아 여객 시험 (M5-B, 정상 시작)"
ARCADIA_SAVE_FORMAT = 5203
ARCADIA_TAG = "ets.experiment.m5b.arcadia_passengers"
ARCADIA_CONTEXT_KIND = "m5b_arcadia_passengers"

# ETS-M5B-ELIGIBLE-EXISTING-SITE-FLOW-R1: the Chinese lunar base and the Brazilian asteroid base (same block, own envelopes)
TRANQUILLITATIS_CODE = "luna_tranquillitatis"
TRANQUILLITATIS_VARIANT = "m5b_tranquillitatis_passengers"
TRANQUILLITATIS_LABEL = "2035년 고요의 바다 여객 시험 (M5-B, 정상 시작)"
TRANQUILLITATIS_SAVE_FORMAT = 5205
TRANQUILLITATIS_TAG = "ets.experiment.m5b.tranquillitatis_passengers"
TRANQUILLITATIS_CONTEXT_KIND = "m5b_tranquillitatis_passengers"
BENNU_CODE = "neo_bennu"
BENNU_VARIANT = "m5b_bennu_passengers"
BENNU_LABEL = "2035년 베누 여객 시험 (M5-B, 정상 시작, 탐사 완료 후 파견)"
BENNU_SAVE_FORMAT = 5206
BENNU_TAG = "ets.experiment.m5b.bennu_passengers"
BENNU_CONTEXT_KIND = "m5b_bennu_passengers"

# ------------------------------------------------------------------------------------------------ balance
# TODO(balance): transport capacity one passenger uses on a leg (same unit as cargo capacity).
PASSENGER_CAPACITY_PER_PERSON = 1.0
# TODO(balance): weeks of oxygen, water, food and operating funds the base must hold for everyone before a group goes.
SUPPORT_COVER_WEEKS = 26
# TODO(balance): food a resident needs per week for the gate: the staple basket's base amount per person
# (game.population.baskets BASKET_BASE_QTY[0] = 10 per 1,000 people) times its highest tier multiplier (2.0).
FOOD_PER_PERSON_WEEK = 10.0 / 1000.0 * 2.0
# TODO(balance): oxygen and water one resident uses per week (the stage 6 rule draws 1 of each per person).
LS_PER_PERSON_WEEK = 1.0
# TODO(balance): largest group one order may send.
MAX_GROUP = 500
SETTLER_PROFESSIONS = (PROF_LABORER, PROF_MINER, PROF_MACHINIST, PROF_ENGINEER)
PROF_KO = {PROF_LABORER: "노동자", PROF_MINER: "광부", PROF_MACHINIST: "기계 기술자", PROF_ENGINEER: "엔지니어"}

GID_MODULES = int(GOOD_ID_BY_CODE["goods.spacecraft_modules"])
GID_O2 = LOCAL_GOOD_OFFSET + LOCAL_OXYGEN
GID_H2O = LOCAL_GOOD_OFFSET + LOCAL_WATER
GID_HAB = LOCAL_GOOD_OFFSET + LOCAL_HABITATION
FOOD_GOODS = tuple(int(GOOD_ID_BY_CODE[c]) for c in ("goods.grain", "goods.packaged_food", "goods.fish"))
WINDOW_THRESHOLD = 0.35  # same launch-window rule as cargo (game.economy.logistics.compute_next_window_weeks)

SETTLE, RETURN = "SETTLE", "RETURN"
PLANNED, EN_ROUTE, WAITING, ARRIVED, CANCELLED = "PLANNED", "EN_ROUTE", "WAITING", "ARRIVED", "CANCELLED"
_KINDS = (SETTLE, RETURN)
_STATUSES = (PLANNED, EN_ROUTE, WAITING, ARRIVED, CANCELLED)
_OPEN = (PLANNED, EN_ROUTE, WAITING)
_VOY_KEYS = frozenset({
    "id", "kind", "request_id", "status", "from_uid", "to_uid", "hops", "edges", "leg", "eta", "profession",
    "culture", "religion", "generation", "n", "src_pop_uid", "cash", "wealth", "sol", "literacy", "rad", "loy",
    "ordered_week", "boarded_week", "arrived_week", "dst_pop_uid", "wait", "parent_id"})
_BLOCK_KEYS = frozenset({"version", "scenario_id", "start_variant", "site_uid", "site_code", "start", "next_id",
                         "voyages", "totals"})
_START_KEYS = frozenset({"removed_people", "removed_cash", "removed_modules", "hab_bldg_uid", "owner_uid"})
_ARCADIA_START_KEYS = frozenset({"residents", "hab_bldg_uid", "owner_uid"})


@dataclass(frozen=True, slots=True)
class Site:
    """One start of the settlement block: which base, how it is named, and its own save envelope."""

    variant: str
    code: str
    name_ko: str      # the base
    test_ko: str      # the test, in messages about its start and saves
    label: str        # start dialog
    title: str        # tab heading
    tab_title: str
    save_format: int
    tag: str
    kind: str         # experiment_save.ExperimentContext.kind
    start_keys: frozenset
    uncrewed: bool    # emptied at the start; its oxygen/water plant and habitation are staffed first every week
    needs_explored: bool = False  # no NEW group is sent while the site is unexplored (returns and cancels are not held)
    start_short: str = ""         # the start's name in the "open it from this start" message (crewed starts after Arcadia)


SHACKLETON = Site(START_VARIANT, SITE_CODE, "섀클턴", "섀클턴 정착 시험", START_LABEL, "섀클턴 첫 정착 (시험)",
                  "섀클턴 정착 (시험)", EXPERIMENT_SAVE_FORMAT, EXPERIMENT_TAG, CONTEXT_KIND, _START_KEYS, True)
ARCADIA = Site(ARCADIA_VARIANT, ARCADIA_CODE, "아르카디아", "아르카디아 여객 시험", ARCADIA_LABEL,
               "아르카디아 여객 (시험)", "아르카디아 여객 (시험)", ARCADIA_SAVE_FORMAT, ARCADIA_TAG,
               ARCADIA_CONTEXT_KIND, _ARCADIA_START_KEYS, False)
TRANQUILLITATIS = Site(TRANQUILLITATIS_VARIANT, TRANQUILLITATIS_CODE, "고요의 바다", "고요의 바다 여객 시험",
                       TRANQUILLITATIS_LABEL, "고요의 바다 여객 (시험)", "고요의 바다 여객 (시험)",
                       TRANQUILLITATIS_SAVE_FORMAT, TRANQUILLITATIS_TAG, TRANQUILLITATIS_CONTEXT_KIND,
                       _ARCADIA_START_KEYS, False, False, "고요의 바다 여객 시험(정상 시작)")
BENNU = Site(BENNU_VARIANT, BENNU_CODE, "베누", "베누 여객 시험", BENNU_LABEL, "베누 여객 (시험)", "베누 여객 (시험)",
             BENNU_SAVE_FORMAT, BENNU_TAG, BENNU_CONTEXT_KIND, _ARCADIA_START_KEYS, False, True,
             "베누 여객 시험(정상 시작, 탐사 완료 후 파견)")
SITES = (SHACKLETON, ARCADIA, TRANQUILLITATIS, BENNU)
SCENARIO_SITE_CODES = frozenset(s.code for s in SITES)  # bases the scenario starts with, fixed here whoever adds to SITES

OK = "OK"
REASON_KO: dict[str, str] = {
    "M5B_OFF": "섀클턴 정착 시험이 꺼져 있습니다(시작 화면의 시험용 무인 시작에서만 켜집니다)",
    "M5B_NOT_PLAYER": "조작국만 명령할 수 있습니다",
    "M5B_NOT_OWNER": "섀클턴 소유국만 정착민을 보내거나 철수시킬 수 있습니다",
    "M5B_BAD_ACTION": "알 수 없는 정착 명령입니다",
    "M5B_BAD_REQUEST": "요청 번호가 없거나 너무 깁니다",
    "M5B_DUPLICATE_REQUEST": "이미 접수된 요청입니다(같은 요청은 한 번만 처리됩니다)",
    "M5B_BAD_COUNT": f"인원은 1~{MAX_GROUP}명이어야 합니다",
    "M5B_BAD_PROFESSION": "정착민 직업은 노동자·광부·기계 기술자·엔지니어 중 하나여야 합니다",
    "M5B_BAD_ORIGIN": "출발지는 소유국의 지구 지역이어야 합니다",
    "M5B_NO_ROUTE": "출발지와 섀클턴을 잇는 실제 수송 경로가 없습니다",
    "M5B_ORIGIN_SHORT": "출발지에 그 직업의 인원이 부족합니다(이미 출발 대기 중인 인원 포함)",
    "M5B_SUPPORT": "섀클턴 지원 조건이 부족합니다",
    "M5B_SITE_SHORT": "섀클턴에 그 직업의 주민이 부족합니다(이미 귀환 대기 중인 인원 포함)",
    "M5B_UNKNOWN_VOYAGE": "해당 이동 기록이 없습니다",
    "M5B_NOT_CANCELLABLE": "이미 이동 중이거나 끝난 이동은 취소할 수 없습니다(출발 전 또는 환승 대기 중만 가능)",
}
WAIT_KO: dict[str, str] = {
    "": "",
    "WINDOW": "발사 창이 닫혀 있음",
    "CAPACITY": "이번 주 남은 수송량 부족",
    "EDGE_GONE": "이 구간 수송로가 없어짐",
    "ORIGIN_SHORT": "출발지 인원 부족",
    "SUPPORT": "섀클턴 지원 조건 부족",
    "COVERAGE": "실제 도착할 보급으로는 다음 화물까지 버틸 수 없음(시험)",
}


_REASON_CREWED = {
    "M5B_NOT_OWNER": "{n} 소유국만 사람을 보내거나 귀환시킬 수 있습니다",
    "M5B_NO_ROUTE": "출발지와 {n}를 잇는 실제 수송 경로가 없습니다",
    "M5B_SUPPORT": "{n} 지원 조건이 부족합니다",
    "M5B_SITE_SHORT": "{n}에 그 직업의 주민이 부족합니다(이미 귀환 대기 중인 인원 포함)",
    "M5B_UNEXPLORED": "{n}: 아직 탐사되지 않아 새 인원을 보낼 수 없습니다(탐사 임무가 끝난 뒤에 보낼 수 있습니다. 귀환·취소는 가능)",
}
_REASON_ARCADIA: dict[str, str] = {k: v.format(n=ARCADIA.name_ko) for k, v in _REASON_CREWED.items()
                                   if k != "M5B_UNEXPLORED"}


_CREWED_NAMES = frozenset(x.name_ko for x in SITES if not x.uncrewed)


def reason_text(code: str, site_ko: str = SHACKLETON.name_ko) -> str:
    """The Korean text of a refusal for the named base."""
    if site_ko in _CREWED_NAMES and code in _REASON_CREWED:
        return _REASON_CREWED[code].format(n=site_ko)
    return REASON_KO.get(code, code)


def wait_text(code: str, site: Site) -> str:
    if code == "SUPPORT":
        return f"{site.name_ko} 지원 조건 부족"
    return WAIT_KO.get(code, code)


class SettlementError(ValueError):
    """The settlement test cannot be switched on here, or its saved block is damaged."""


def _int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _num(x) -> bool:
    return (isinstance(x, (int, float)) and not isinstance(x, bool)) and math.isfinite(float(x))


# ------------------------------------------------------------------------------------------------ switching on
def is_on(state) -> bool:
    return bool(getattr(state, "m5b_settlement", None))


def site_of_variant(variant) -> Site | None:
    s = next((s for s in SITES if s.variant == variant), None)
    if s is None and isinstance(variant, str) and variant.startswith("m5b_frontier_site:"):
        # a base founded in play (game.space.frontier keeps its block and lends it to these rules; never a start)
        from game.space.frontier import site_of_variant as _frontier_site

        s = _frontier_site(variant)
    return s


def site_spec(state) -> Site:
    """The start this game runs (Shackleton's when OFF: only its texts are used then)."""
    d = getattr(state, "m5b_settlement", None)
    s = site_of_variant(d.get("start_variant")) if isinstance(d, dict) else None
    return s if s is not None else SHACKLETON


def env_offered() -> bool:
    """The start dialog offers the test starts only with ETS_M5B_SETTLEMENT=1 (it never switches anything on)."""
    return os.environ.get(ENV_FLAG, "") == "1"


def maybe_enable(state, requested: bool | str | None, scenario_id: str) -> None:
    """Loader hook. Only an explicit request switches it on: ``True`` or a start variant (``START_VARIANT``,
    ``ARCADIA_VARIANT``); a wrong scenario or an unknown variant is refused."""
    if not requested:
        return
    site = SHACKLETON if requested is True else next((s for s in SITES if s.variant == requested), None)
    if site is None:
        raise SettlementError(f"알 수 없는 시작 방식입니다: {requested!r}")
    if scenario_id != SCENARIO_2035:
        raise SettlementError(f"{site.test_ko}은 2035 시나리오에서만 켤 수 있습니다(현재 {scenario_id or '?'})")
    if any(getattr(state, n, None) for n in OTHER_BLOCKS):
        raise SettlementError(f"{site.test_ko}은 다른 시험 설정과 함께 켤 수 없습니다")
    if site.uncrewed:
        enable(state)
    else:
        enable_crewed(state, site)


def _row_of_uid(arr, uid: int) -> int:
    rows = np.nonzero(np.asarray(arr, dtype=np.int64) == int(uid))[0]
    return int(rows[0]) if rows.shape[0] == 1 else -1


def site_region(state) -> int:
    d = state.m5b_settlement
    return _row_of_uid(state.region_uid, int(d["site_uid"]))


def bases_founded_in_play(state) -> frozenset[int]:
    """Regions whose settlement block is not one of the scenario's own bases: opened in play, by whichever adapter wrote the
    block (the game's one block, or one per base in ``game.space.frontier``). Empty in every game without such a base.

    The engine staffs a new facility there from the people who really live there and have no job, before that week's
    payroll. Everywhere else a new building still opens with its template jobs filled, so on an empty base 50 people nobody
    ever sent would be paid once and, with nobody to receive it, the wage would go to the treasury."""
    out = set()
    d = getattr(state, "m5b_settlement", None)
    if d and d["site_code"] not in SCENARIO_SITE_CODES:
        out.add(site_region(state))
    if getattr(state, "m5b_frontier", None):
        from game.space.frontier import site_regions

        out |= site_regions(state)
    return frozenset(r for r in out if r >= 0)


def site_explored(state) -> bool:
    """The existing exploration flag of the base's region (set by a completed exploration mission; read only here)."""
    return int(state.region_explored[site_region(state)]) != 0


def _site_buildings(state, r: int) -> list[int]:
    return [int(b) for b in np.flatnonzero(np.asarray(state.bldg_region_id) == r).tolist()]


def enable(state) -> None:
    """Switch the test on and turn the loaded normal 2035 start into the uncrewed test start (Shackleton only)."""
    if int(state.start_year) != START_YEAR or int(state.current_week) != 0:
        raise SettlementError("섀클턴 정착 시험은 2035 시작 시점에서만 켤 수 있습니다")
    if int(state.pop_model_version) != 1:
        raise SettlementError("섀클턴 정착 시험은 2035 인구 모델(1)에서만 동작합니다")
    r = int(state.region_code_to_idx.get(SITE_CODE, -1)) if isinstance(state.region_code_to_idx, dict) else -1
    if r < 0:
        raise SettlementError("2035 상태에 섀클턴 지역이 없습니다")
    owner = int(state.region_owner_country_id[r])
    pops = np.flatnonzero(np.asarray(state.pop_region_id) == r)
    removed_people = int(state.pop_size[pops].sum())
    removed_cash = float(np.sum(state.pop_cash[pops]))
    state.pop_size[pops] = 0
    state.pop_cash[pops] = 0.0
    bs = _site_buildings(state, r)
    state.bldg_employed_by_prof[bs, :] = 0
    state.bldg_employment_ratio[bs] = 0.0
    hab = [b for b in bs if state.bldg_idx_to_key[b] == HAB_KEY]
    if len(hab) != 1:
        raise SettlementError("섀클턴 거주 모듈을 하나로 찾을 수 없습니다")
    h = hab[0]
    state.bldg_level[h] = 0
    state.bldg_job_slots[h, :] = 0
    slot = GID_MODULES - STOCKPILE_OFFSET
    removed_modules = float(state.region_stockpile[r, slot])
    state.region_stockpile[r, slot] = 0.0
    state.m5b_settlement = {
        "version": BLOCK_VERSION, "scenario_id": SCENARIO_2035, "start_variant": START_VARIANT,
        "site_uid": int(state.region_uid[r]), "site_code": SITE_CODE,
        "start": {"removed_people": removed_people, "removed_cash": removed_cash, "removed_modules": removed_modules,
                  "hab_bldg_uid": int(state.bldg_uid[h]), "owner_uid": int(state.country_uid[owner])},
        "next_id": 1, "voyages": [], "totals": {"arrived": 0, "returned": 0},
    }


def enable_crewed(state, site: Site) -> None:
    """Switch the passenger test on for a crewed base. The normal 2035 start stays as it is: only the block is added."""
    if int(state.start_year) != START_YEAR or int(state.current_week) != 0:
        raise SettlementError(f"{site.test_ko}은 2035 시작 시점에서만 켤 수 있습니다")
    if int(state.pop_model_version) != 1:
        raise SettlementError(f"{site.test_ko}은 2035 인구 모델(1)에서만 동작합니다")
    r = int(state.region_code_to_idx.get(site.code, -1)) if isinstance(state.region_code_to_idx, dict) else -1
    if r < 0:
        raise SettlementError(f"2035 상태에 {site.name_ko} 지역이 없습니다")
    hab = [b for b in _site_buildings(state, r) if state.bldg_idx_to_key[b] == HAB_KEY]
    if len(hab) != 1:
        raise SettlementError(f"{site.name_ko} 거주 모듈을 하나로 찾을 수 없습니다")
    state.m5b_settlement = {
        "version": BLOCK_VERSION, "scenario_id": SCENARIO_2035, "start_variant": site.variant,
        "site_uid": int(state.region_uid[r]), "site_code": site.code,
        "start": {"residents": residents(state, r), "hab_bldg_uid": int(state.bldg_uid[hab[0]]),
                  "owner_uid": int(state.country_uid[int(state.region_owner_country_id[r])])},
        "next_id": 1, "voyages": [], "totals": {"arrived": 0, "returned": 0},
    }


def migration_closed_region(state) -> int:
    """The region the existing periodic Earth -> space migration must skip (-1 when OFF)."""
    if not is_on(state):
        return -1
    return site_region(state)


def shares_exports_by_volume(state) -> bool:
    """Stage 4 shares a contested export of strategic goods by requested volume out of what can really leave (design 7.4).
    Only in the uncrewed start, where the hub lives on such imports once Shackleton makes no ice; every other game keeps
    the shares it had, and with them its reference hashes."""
    return is_on(state) and site_spec(state).uncrewed


# ------------------------------------------------------------------------------------------------ counts
def residents(state, r: int) -> int:
    return int(np.asarray(state.pop_size)[np.asarray(state.pop_region_id) == r].sum())


def _voyages(state) -> list[dict]:
    return state.m5b_settlement["voyages"]


def inbound(state) -> int:
    return sum(int(v["n"]) for v in _voyages(state) if v["kind"] == SETTLE and v["status"] in _OPEN)


def cash_in_transit(state) -> float:
    """Cash carried by people who have left their cohort and not landed yet (part of the money total)."""
    d = getattr(state, "m5b_settlement", None)
    if not d:
        return 0.0
    return float(sum(float(v["cash"]) for v in d["voyages"] if v["status"] in (EN_ROUTE, WAITING)))


def people_in_transit(state) -> int:
    d = getattr(state, "m5b_settlement", None)
    if not d:
        return 0
    return int(sum(int(v["n"]) for v in d["voyages"] if v["status"] in (EN_ROUTE, WAITING)))


def _reserved_from(state, pop_uid: int) -> int:
    return sum(int(v["n"]) for v in _voyages(state) if v["status"] == PLANNED and int(v["src_pop_uid"]) == pop_uid)


# ------------------------------------------------------------------------------------------------ support gates
@dataclass(frozen=True, slots=True)
class Gate:
    key: str
    ok: bool
    title: str
    text: str


def _stock(state, r: int, gid: int) -> float:
    i = gid - STOCKPILE_OFFSET
    if 0 <= i < state.region_stockpile.shape[1]:
        return float(state.region_stockpile[r, i])
    return 0.0


def _outputs(state, b: int, gid: int) -> float:
    ids = state.bldg_out_good_ids[b]
    for k in range(ids.shape[0]):
        if int(ids[k]) == gid:
            return float(state.bldg_out_qty_per_lvl[b, k])
    return 0.0


def support_gates(state, extra: int) -> tuple[Gate, ...]:
    """The base's support for its residents + everyone on the way + ``extra``. Read only; the same rule refuses the
    order and is shown on the screen. Nameplate values (what the built facilities give once staffed) and stocks, since
    an uncrewed base produces nothing under the existing rules."""
    r = site_region(state)
    res, inb = residents(state, r), inbound(state)
    need = res + inb + int(extra)
    who = f"필요 {need:,}명(주민 {res:,} + 이동 중·대기 {inb:,} + 이번 {int(extra):,})"
    weeks = SUPPORT_COVER_WEEKS
    bs = _site_buildings(state, r)
    live = [b for b in bs if int(state.bldg_level[b]) > 0 and int(state.bldg_is_bankrupt[b]) == 0]
    gates: list[Gate] = []

    hab_b = [b for b in bs if _outputs(state, b, GID_HAB) > 0.0]
    cap = sum(int(state.bldg_level[b]) * _outputs(state, b, GID_HAB) for b in hab_b if b in live)
    ok = cap > 0.0 and cap >= need
    if cap <= 0.0:
        txt = "거주 공간 부족: 거주 모듈이 없습니다(미건설 또는 파산) — 거주 모듈을 먼저 건설하세요"
    elif ok:
        txt = f"거주 모듈 정격 {cap:,.0f}명분(인원 배치 시) ≥ 필요 {need:,}명"
    else:
        txt = f"거주 공간 부족: 거주 모듈 정격 {cap:,.0f}명분(인원 배치 시), {who}"
    gates.append(Gate("HAB", ok, "거주 공간", txt))

    pwr = [b for b in live if float(state.bldg_power_cap_per_lvl[b]) > 0.0]
    cool = [b for b in live if float(state.bldg_thermal_cap_per_lvl[b]) > 0.0]
    fuel_short = []
    for b in pwr:
        for k in range(state.bldg_in_good_ids.shape[1]):
            g = int(state.bldg_in_good_ids[b, k])
            if g >= 0 and float(state.bldg_in_qty_per_lvl[b, k]) > 0.0 and _stock(state, r, g) <= 0.0:
                fuel_short.append(g)
    if not pwr:
        txt, ok = "전력 부족: 가동 가능한 원자로가 없습니다(미건설 또는 파산)", False
    elif not cool:
        txt, ok = "전력 부족: 방열판이 없어 원자로를 식힐 수 없습니다", False
    elif fuel_short:
        from game.core.constants import GOOD_CODE_BY_ID

        txt, ok = "전력 부족: 원자로 연료 재고 0 (" + ", ".join(sorted({GOOD_CODE_BY_ID[g] for g in fuel_short})) + ")", False
    else:
        txt, ok = f"원자로 {len(pwr)}기·방열판 {len(cool)}기 가동 가능, 연료 재고 있음", True
    gates.append(Gate("POWER", ok, "전력·냉각", txt))

    o2, h2o = _stock(state, r, GID_O2), _stock(state, r, GID_H2O)
    want = need * LS_PER_PERSON_WEEK * weeks
    ls_b = [b for b in live if _outputs(state, b, GID_O2) > 0.0]
    o2_def = float(state.region_local_goods[r, LOCAL_OXYGEN, 3])
    h2o_def = float(state.region_local_goods[r, LOCAL_WATER, 3])
    if not ls_b:
        txt, ok = "생명유지 부족: 생명유지 설비가 없습니다(미건설 또는 파산)", False
    elif o2_def > 0.05 or h2o_def > 0.05:
        txt, ok = f"생명유지 부족: 이번 주 산소 {o2_def:.0%}·물 {h2o_def:.0%} 부족 발생", False
    elif o2 < want or h2o < want:
        txt = (f"생명유지 부족: 산소 {o2:,.0f}·물 {h2o:,.0f} 재고, {weeks}주분 {want:,.0f}씩 필요 — {who}")
        ok = False
    else:
        txt, ok = f"산소 {o2:,.0f}·물 {h2o:,.0f} 재고 ≥ {weeks}주분 {want:,.0f}", True
    gates.append(Gate("LIFE", ok, "산소·물", txt))

    food = sum(_stock(state, r, g) for g in FOOD_GOODS)
    fwant = need * FOOD_PER_PERSON_WEEK * weeks
    ok = food >= fwant and (need == 0 or food > 0.0)
    txt = f"식품 재고 {food:,.1f}, {weeks}주분 {fwant:,.1f} 필요(1인 주당 {FOOD_PER_PERSON_WEEK:g})"
    gates.append(Gate("FOOD", ok, "식품", txt if ok else "식품 부족: " + txt + f" — {who}"))

    sup = sorted(set(hab_b) | set(pwr) | set(cool) | set(ls_b))
    bankrupt = [b for b in sup if int(state.bldg_is_bankrupt[b]) != 0]
    cash = sum(float(state.bldg_cash_reserve[b]) for b in sup)
    rate = max([float(state.bldg_wage_rate[b]) for b in sup] or [0.0])
    fund = need * rate * weeks
    if bankrupt:
        txt, ok = f"운영비 부족: 지원 시설 {len(bankrupt)}곳 파산", False
    elif not sup:
        txt, ok = "운영비 부족: 지원 시설이 없습니다", False
    elif cash < fund:
        txt, ok = f"운영비 부족: 지원 시설 현금 {cash:,.0f}, {weeks}주 임금 {fund:,.0f} 필요 — {who}", False
    else:
        txt, ok = f"지원 시설 현금 {cash:,.0f} ≥ {weeks}주 임금 {fund:,.0f}", True
    gates.append(Gate("FUNDS", ok, "운영비", txt))
    return tuple(gates)


def support_failures(gates) -> list[str]:
    return [g.text for g in gates if not g.ok]


def headroom(state) -> int:
    """Largest group (0..MAX_GROUP) the base supports now on top of its residents and everyone on the way."""
    if support_failures(support_gates(state, 1)):
        return 0
    lo, hi = 1, MAX_GROUP
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if support_failures(support_gates(state, mid)):
            hi = mid - 1
        else:
            lo = mid
    return lo


# ------------------------------------------------------------------------------------------------ route
@dataclass(frozen=True, slots=True)
class Leg:
    edge: int
    from_region: int
    to_region: int
    transit_weeks: int
    capacity_left: float
    window_open: bool
    next_window_weeks: int


def _phase(week: int, off: int, syn: int) -> float:
    from game.economy.logistics import compute_edge_phase_penalty

    return compute_edge_phase_penalty(int(week), int(off), int(syn))


def leg_info(state, e: int, a: int, b: int) -> Leg:
    from game.economy.logistics import compute_next_window_weeks

    open_now, nxt = compute_next_window_weeks(int(state.current_week), int(state.edge_window_offset[e]),
                                              int(state.edge_synodic_weeks[e]), WINDOW_THRESHOLD)
    left = max(0.0, float(state.edge_capacity_max[e]) - float(state.edge_capacity_used[e]))
    return Leg(int(e), int(a), int(b), max(1, int(state.edge_transit_weeks[e])), left, bool(open_now), int(nxt))


def route(state, a: int, b: int, country: int) -> tuple[tuple[int, ...], tuple[int, ...]] | None:
    """(hop regions, edges) of the real route a -> b: the region path table the weekly market ships cargo on
    (``build_region_path_tables``; edges with no capacity never count, no tech is read). ``country`` is kept for the
    callers' signature; the table is the same for every country, as it is for cargo."""
    from game.economy.logistics import build_region_path_tables

    a, b = int(a), int(b)
    n_r = int(state.region_id.shape[0])
    if not (0 <= a < n_r and 0 <= b < n_r) or a == b:
        return None
    hops_t, lens_t = build_region_path_tables(state)
    edges = tuple(int(e) for e in hops_t[a, b, : int(lens_t[a, b])] if int(e) >= 0)
    if not edges:
        return None
    regions = [a]
    for e in edges:
        cur, f, t = regions[-1], int(state.edge_from_region[e]), int(state.edge_to_region[e])
        if cur == f:
            regions.append(t)
        elif cur == t:
            regions.append(f)
        else:
            return None
    if regions[-1] != b:  # longer than the table's hop limit: no route, as for cargo
        return None
    return tuple(regions), edges


def _owner_earth_regions(state, c: int) -> list[int]:
    n_r = int(state.region_id.shape[0])
    return [r for r in range(n_r) if int(state.region_owner_country_id[r]) == c and int(state.region_has_atmosphere[r]) == 1]


def _cohort(state, r: int, prof: int) -> int:
    """Largest cohort of ``prof`` in region ``r`` (ties: lower permanent UID); -1 when none has people."""
    best, best_key = -1, None
    for p in np.flatnonzero((np.asarray(state.pop_region_id) == r) & (np.asarray(state.pop_profession) == prof)).tolist():
        sz = int(state.pop_size[p])
        if sz <= 0:
            continue
        key = (-sz, int(state.pop_uid[p]))
        if best_key is None or key < best_key:
            best, best_key = int(p), key
    return best


# ------------------------------------------------------------------------------------------------ commands
def _owner(state) -> int:
    return int(state.region_owner_country_id[site_region(state)])


def _base_block(state, c: int, player: int) -> str:
    if not is_on(state):
        return "M5B_OFF"
    if int(c) != int(player):
        return "M5B_NOT_PLAYER"
    if int(c) != _owner(state):
        return "M5B_NOT_OWNER"
    return OK


def _request_block(state, request_id: str | None) -> str:
    if request_id is None:  # a preview on the screen (no order yet)
        return OK
    if not isinstance(request_id, str) or not request_id or len(request_id) > 64:
        return "M5B_BAD_REQUEST"
    if any(v["request_id"] == request_id for v in _voyages(state)):
        return "M5B_DUPLICATE_REQUEST"
    return OK


def dispatch_check(state, c: int, player: int, origin: int, prof: int, count: int,
                   request_id: str | None = None) -> tuple[str, list[str]]:
    """(code, detail lines) of a dispatch order; the engine applies exactly this rule and the screen shows it."""
    code = _base_block(state, c, player)
    if code != OK:
        return code, []
    code = _request_block(state, request_id)
    if code != OK:
        return code, []
    if site_spec(state).needs_explored and not site_explored(state):
        return "M5B_UNEXPLORED", []  # a NEW group only (withdraw_check never reads this)
    if not _int(count) or not (1 <= int(count) <= MAX_GROUP):
        return "M5B_BAD_COUNT", []
    if int(prof) not in SETTLER_PROFESSIONS:
        return "M5B_BAD_PROFESSION", []
    if int(origin) not in _owner_earth_regions(state, int(c)):
        return "M5B_BAD_ORIGIN", []
    site = site_region(state)
    rt = route(state, int(origin), site, int(c))
    if rt is None:
        return "M5B_NO_ROUTE", []
    src = _cohort(state, int(origin), int(prof))
    if src < 0 or int(state.pop_size[src]) - _reserved_from(state, int(state.pop_uid[src])) < int(count):
        return "M5B_ORIGIN_SHORT", []
    fails = support_failures(support_gates(state, int(count)))
    if fails:
        return "M5B_SUPPORT", fails
    return OK, []


def withdraw_check(state, c: int, player: int, home: int, prof: int, count: int,
                   request_id: str | None = None) -> tuple[str, list[str]]:
    code = _base_block(state, c, player)
    if code != OK:
        return code, []
    code = _request_block(state, request_id)
    if code != OK:
        return code, []
    if not _int(count) or not (1 <= int(count) <= MAX_GROUP):
        return "M5B_BAD_COUNT", []
    if int(prof) not in SETTLER_PROFESSIONS:
        return "M5B_BAD_PROFESSION", []
    if int(home) not in _owner_earth_regions(state, int(c)):
        return "M5B_BAD_ORIGIN", []
    site = site_region(state)
    if route(state, site, int(home), int(c)) is None:
        return "M5B_NO_ROUTE", []
    src = _cohort(state, site, int(prof))
    if src < 0 or int(state.pop_size[src]) - _reserved_from(state, int(state.pop_uid[src])) < int(count):
        return "M5B_SITE_SHORT", []
    return OK, []


def _new_voyage(state, kind: str, request_id: str, a: int, b: int, hops, edges, src: int, n: int) -> dict:
    d = state.m5b_settlement
    v = {"id": int(d["next_id"]), "kind": kind, "request_id": request_id, "status": PLANNED,
         "from_uid": int(state.region_uid[a]), "to_uid": int(state.region_uid[b]),
         "hops": [int(state.region_uid[h]) for h in hops], "edges": [int(e) for e in edges], "leg": 0, "eta": -1,
         "profession": int(state.pop_profession[src]), "culture": int(state.pop_culture[src]),
         "religion": int(state.pop_religion[src]), "generation": int(state.pop_generation[src]),
         "n": int(n), "src_pop_uid": int(state.pop_uid[src]), "cash": 0.0,
         "wealth": 0.0, "sol": 0.0, "literacy": 0.0, "rad": 0.0, "loy": 0.0,
         "ordered_week": int(state.current_week), "boarded_week": -1, "arrived_week": -1, "dst_pop_uid": -1,
         "wait": "", "parent_id": -1}
    d["next_id"] = int(d["next_id"]) + 1
    d["voyages"].append(v)
    return v


def apply_command(state, c: int, player: int, cmd) -> tuple[str, list[dict]]:
    """Apply a SettlementCommand. A refusal changes nothing."""
    action = str(getattr(cmd, "action", ""))
    if action == "dispatch":
        code, _detail = dispatch_check(state, c, player, int(cmd.region_id), int(cmd.profession), int(cmd.count),
                                       str(cmd.request_id))
        if code != OK:
            return code, []
        site = site_region(state)
        hops, edges = route(state, int(cmd.region_id), site, int(c))
        src = _cohort(state, int(cmd.region_id), int(cmd.profession))
        v = _new_voyage(state, SETTLE, str(cmd.request_id), int(cmd.region_id), site, hops, edges, src, int(cmd.count))
        return OK, [_event("M5B_SETTLE_ORDERED", v)]
    if action == "withdraw":
        code, _detail = withdraw_check(state, c, player, int(cmd.region_id), int(cmd.profession), int(cmd.count),
                                       str(cmd.request_id))
        if code != OK:
            return code, []
        site = site_region(state)
        hops, edges = route(state, site, int(cmd.region_id), int(c))
        src = _cohort(state, site, int(cmd.profession))
        v = _new_voyage(state, RETURN, str(cmd.request_id), site, int(cmd.region_id), hops, edges, src, int(cmd.count))
        return OK, [_event("M5B_RETURN_ORDERED", v)]
    if action == "cancel":
        code = _base_block(state, c, player)
        if code != OK:
            return code, []
        v = next((x for x in _voyages(state) if int(x["id"]) == int(cmd.voyage_id)), None)
        if v is None:
            return "M5B_UNKNOWN_VOYAGE", []
        if v["status"] == PLANNED:
            v["status"] = CANCELLED
            v["wait"] = ""
            return OK, [_event("M5B_VOYAGE_CANCELLED", v)]
        if v["status"] == WAITING and int(v["leg"]) > 0:
            # turn the group waiting at a hub around: a new group over the legs it already flew, backwards
            rq = f"{v['request_id']}#back"
            if _request_block(state, rq) != OK:
                return "M5B_DUPLICATE_REQUEST", []
            k = int(v["leg"])
            back = _new_voyage_like(state, v, rq, list(reversed(v["hops"][:k + 1])), list(reversed(v["edges"][:k])))
            v["status"] = CANCELLED
            v["wait"] = ""
            v["cash"] = 0.0
            return OK, [_event("M5B_VOYAGE_TURNED_BACK", back)]
        return "M5B_NOT_CANCELLABLE", []
    return "M5B_BAD_ACTION", []


def _new_voyage_like(state, v: dict, request_id: str, hops_uid: list[int], edges: list[int]) -> dict:
    d = state.m5b_settlement
    back = dict(copy.deepcopy(v))
    back.update({"id": int(d["next_id"]), "kind": RETURN if v["kind"] == SETTLE else SETTLE, "request_id": request_id,
                 "status": WAITING, "from_uid": int(hops_uid[0]), "to_uid": int(hops_uid[-1]),
                 "hops": [int(h) for h in hops_uid], "edges": [int(e) for e in edges], "leg": 0, "eta": -1,
                 "ordered_week": int(state.current_week), "arrived_week": -1, "dst_pop_uid": -1, "wait": "",
                 "parent_id": int(v["id"])})
    d["next_id"] = int(d["next_id"]) + 1
    d["voyages"].append(back)
    return back


def _event(kind: str, v: dict, **extra) -> dict:
    ev = {"type": kind, "voyage_id": int(v["id"]), "kind": v["kind"], "n": int(v["n"]),
          "profession": int(v["profession"])}
    ev.update(extra)
    return ev


# ------------------------------------------------------------------------------------------------ weekly
def advance_week(state) -> list[dict]:
    """End of the tick (after stage 8): groups whose leg ends this week arrive (at a hub, or land at their
    destination), then groups waiting at their origin or a hub take their next leg if its launch window is open
    and it has capacity left after this week's market. In voyage-id order."""
    out: list[dict] = []
    week = int(state.current_week)
    for v in _voyages(state):
        if v["status"] == EN_ROUTE and int(v["eta"]) <= week:
            k = int(v["leg"]) + 1
            if k >= len(v["edges"]):
                out.append(_land(state, v))
            else:
                v["leg"] = k
                v["status"] = WAITING
                v["eta"] = -1
                out.append(_event("M5B_VOYAGE_AT_HUB", v, region_uid=int(v["hops"][k])))
    for v in _voyages(state):
        if v["status"] in (PLANNED, WAITING):
            ev = _try_depart(state, v)
            if ev is not None:
                out.append(ev)
    return out


def _coverage_block(state) -> bool:
    """ETS-M5B-PAID-PRESTOCK-ARRIVAL-COVERAGE-R1 (experiment B, OFF by default): only on a base founded in play."""
    if not getattr(state, "m5b_frontier", None):
        return False
    from game.space import supply_trial

    return supply_trial.blocks_departure(state)


def _try_depart(state, v: dict) -> dict | None:
    k = int(v["leg"])
    e = int(v["edges"][k])
    a = _row_of_uid(state.region_uid, int(v["hops"][k]))
    b = _row_of_uid(state.region_uid, int(v["hops"][k + 1]))
    prev = v["wait"]
    need = float(v["n"]) * PASSENGER_CAPACITY_PER_PERSON
    reason = ""
    # the last leg to the base: the base must still support everyone (this group already counts as inbound). Checked
    # before the window so the screen shows the lasting reason, not "window closed" three weeks out of four.
    last_settle = v["kind"] == SETTLE and k == len(v["edges"]) - 1 and v["status"] == WAITING
    if a < 0 or b < 0 or float(state.edge_capacity_max[e]) <= 0.0:
        reason = "EDGE_GONE"
    elif last_settle and support_failures(support_gates(state, 0)):
        reason = "SUPPORT"
    elif v["kind"] == SETTLE and _coverage_block(state):
        reason = "COVERAGE"
    elif _phase(int(state.current_week), int(state.edge_window_offset[e]), int(state.edge_synodic_weeks[e])) \
            >= WINDOW_THRESHOLD:
        reason = "WINDOW"
    elif float(state.edge_capacity_max[e]) - float(state.edge_capacity_used[e]) < need:
        reason = "CAPACITY"
    src = -1
    if not reason and v["status"] == PLANNED:
        src = _row_of_uid(state.pop_uid, int(v["src_pop_uid"]))
        if src < 0 or int(state.pop_size[src]) < int(v["n"]) \
                or int(state.pop_region_id[src]) != _row_of_uid(state.region_uid, int(v["from_uid"])):
            reason = "ORIGIN_SHORT"
    if reason:
        v["wait"] = reason
        if reason != prev:
            return _event("M5B_VOYAGE_WAITING", v, reason=reason)
        return None
    released = 0
    if v["status"] == PLANNED:
        released = _board(state, v, src)
    state.edge_capacity_used[e] = state.edge_capacity_used[e] + np.asarray(need, dtype=state.edge_capacity_used.dtype)
    v["status"] = EN_ROUTE
    v["wait"] = ""
    v["eta"] = int(state.current_week) + max(1, int(state.edge_transit_weeks[e]))
    return _event("M5B_VOYAGE_DEPARTED", v, edge=e, eta=int(v["eta"]), jobs_released=int(released))


def _board(state, v: dict, src: int) -> int:
    """People leave their cohort (DEPART in the movement ledger) with their share of its cash, which travels with them.
    Returns the jobs released (R2: jobs held beyond the people of that profession still in the region)."""
    from game.population import movement_ledger as _moves

    n = int(v["n"])
    sz = int(state.pop_size[src])
    cash = float(state.pop_cash[src]) * (float(n) / float(sz)) if sz > 0 else 0.0
    cash = max(0.0, min(cash, float(state.pop_cash[src])))
    v.update({"cash": cash, "wealth": float(state.pop_wealth[src]), "sol": float(state.pop_sol[src]),
              "literacy": float(state.pop_literacy[src]), "rad": float(state.pop_radical_ratio[src]),
              "loy": float(state.pop_loyalist_ratio[src]), "boarded_week": int(state.current_week)})
    region, prof = int(state.pop_region_id[src]), int(state.pop_profession[src])
    excess0 = _job_excess(state, region, prof)
    state.pop_size[src] = np.int32(sz - n)
    state.pop_cash[src] = float(state.pop_cash[src]) - cash
    _moves.record(state, _moves.DEPART, src, -1, n, cash)
    # R2: the leavers' jobs go with them, so the next week's payroll counts only the qualified people still there
    return _release_jobs(state, region, prof, max(0, _job_excess(state, region, prof)) - max(0, excess0))


def _land(state, v: dict) -> dict:
    """The group joins a cohort of its key at its destination (ARRIVE in the movement ledger); its cash with it."""
    from game.population import movement_ledger as _moves
    from game.population.lifecycle import _merge_or_create_pop

    dest = _row_of_uid(state.region_uid, int(v["to_uid"]))
    n_p = int(state.pop_id.shape[0])
    index_map: dict = {}
    region_counts: dict = {}
    for p, key in enumerate(zip(state.pop_region_id[:n_p].tolist(), state.pop_profession[:n_p].tolist(),
                                state.pop_culture[:n_p].tolist(), state.pop_religion[:n_p].tolist(),
                                state.pop_generation[:n_p].tolist())):
        region_counts[key[0]] = region_counts.get(key[0], 0) + 1
        if key not in index_map:
            index_map[key] = p
    tgt, bad = _merge_or_create_pop(
        state, index_map, region_counts, region_id=dest, profession=int(v["profession"]), culture=int(v["culture"]),
        religion=int(v["religion"]), generation=int(v["generation"]), add_size=int(v["n"]), add_cash=float(v["cash"]),
        ref_wealth=float(v["wealth"]), ref_sol=float(v["sol"]), ref_lit=float(v["literacy"]), ref_rad=float(v["rad"]),
        ref_loy=float(v["loy"]))
    _moves.record(state, _moves.ARRIVE, -1, tgt, int(v["n"]), float(v["cash"]), incompatible=bad)
    v["status"] = ARRIVED
    v["arrived_week"] = int(state.current_week)
    v["dst_pop_uid"] = int(state.pop_uid[tgt])
    v["cash"] = 0.0
    v["eta"] = -1
    tot = state.m5b_settlement["totals"]
    tot["arrived" if v["kind"] == SETTLE else "returned"] += int(v["n"])
    return _event("M5B_SETTLE_ARRIVED" if v["kind"] == SETTLE else "M5B_RETURN_ARRIVED", v, region_uid=int(v["to_uid"]))


# ------------------------------------------------------------------------------- jobs (R2: payroll, life support)
def _region_buildings(state, r: int) -> list[int]:
    return [int(b) for b in np.flatnonzero(np.asarray(state.bldg_region_id) == int(r)).tolist()]


def _is_ls_plant(state, b: int) -> bool:
    return _outputs(state, b, GID_O2) > 0.0 or _outputs(state, b, GID_H2O) > 0.0


def _job_excess(state, r: int, prof: int) -> int:
    """Jobs of ``prof`` held in region ``r`` minus the people of that profession living there."""
    if not (0 < int(prof) < state.bldg_employed_by_prof.shape[1]):
        return 0
    have = int(np.asarray(state.pop_size)[(np.asarray(state.pop_region_id) == r)
                                          & (np.asarray(state.pop_profession) == prof)].sum())
    held = int(state.bldg_employed_by_prof[_region_buildings(state, r), int(prof)].sum())
    return held - have


def _set_ratio(state, b: int, emp=None) -> None:
    e = state.bldg_employed_by_prof if emp is None else emp
    ts = int(state.bldg_job_slots[b].sum())
    if ts > 0:
        ratio = state.bldg_employment_ratio
        ratio[b] = np.float32(min(1.0, float(int(e[b].sum())) / float(ts)))


def _release_order(state, r: int) -> list[int]:
    """Buildings in the order their jobs are given up: industry first, then the other tier-2 facilities, then power
    and cooling, and the oxygen/water plants last (descending building index inside each group)."""
    def group(b: int) -> int:
        if _is_ls_plant(state, b):
            return 3
        t = int(state.bldg_tier[b])
        if t in (TIER_RADIATOR, TIER_POWER):
            return 2
        return 1 if t == TIER_LIFE_SUPPORT else 0
    return sorted(_region_buildings(state, r), key=lambda b: (group(b), -b))


def _release_jobs(state, r: int, prof: int, cut: int) -> int:
    """Remove ``cut`` jobs of ``prof`` in region ``r`` (people who left held them). Returns the jobs removed."""
    left = int(cut)
    if left <= 0:
        return 0
    for b in _release_order(state, r):
        if left <= 0:
            break
        e = int(state.bldg_employed_by_prof[b, prof])
        if e <= 0:
            continue
        k = min(e, left)
        state.bldg_employed_by_prof[b, prof] = e - k
        left -= k
        _set_ratio(state, b)
    return int(cut) - left


@dataclass(frozen=True, slots=True)
class LifeSupportPlan:
    need: float          # oxygen (and water) the residents use per week
    make_before: float   # what the staffed plant makes per week at the start of the plan (next week's stage 2 rule)
    make_after: float    # ... after the moves
    moves: tuple[tuple[int, int, int, int], ...]  # (from building or -1 = idle residents, to building, profession, n)
    ok: bool
    reasons: tuple[str, ...]
    ls_staff: int


def _sim_efficiency(state, ratio: np.ndarray, six) -> np.ndarray:
    """Building efficiencies the next stage 2 gives at these employment ratios (the stage-2 kernel on copies of every
    array it writes; the state is not changed)."""
    from game.core.constants import GOOD_BASE_PRICES
    from game.economy.infrastructure import stage2_tiered_infrastructure_kernel

    st = state
    eff = st.bldg_efficiency.copy()
    stage2_tiered_infrastructure_kernel(
        st.region_id.shape[0], st.bldg_id.shape[0], st.pop_id.shape[0], st.region_has_atmosphere,
        st.region_solar_flux, st.region_base_power_load, st.region_base_heat_load, st.region_power_override,
        st.region_emergency_power_reserve.copy(), st.region_max_battery_cap, st.region_prev_residual_power.copy(),
        st.region_local_goods.copy(), st.bldg_region_id, st.bldg_tier, st.bldg_level, ratio, eff, st.bldg_throttle,
        st.bldg_power_req_per_lvl, st.bldg_heat_gen_per_lvl, st.bldg_power_cap_per_lvl, st.bldg_thermal_cap_per_lvl,
        st.bldg_out_good_ids, st.bldg_out_qty_per_lvl, st.bldg_is_bankrupt, st.bldg_min_input_ratio,
        st.bldg_in_good_ids, st.pop_region_id, st.pop_size, GOOD_BASE_PRICES, six.reg_bldg_ptr, six.reg_bldg_idx,
        six.reg_pop_ptr, six.reg_pop_idx)
    return eff


def _input_ratio(state, b: int) -> float:
    return max(0.0, min(1.0, float(state.bldg_min_input_ratio[b])))


def life_support_plan(state) -> LifeSupportPlan | None:
    """The fewest moves of the base's own qualified residents that let its oxygen/water plant cover what the residents
    use (2035 Shackleton test base only; None when OFF or nobody lives there). Read only.

    Real limits only: the plant's job slots and their professions, the residents of those professions (idle first,
    then jobs in industry, then in power and cooling; never habitation or shielding), the plant's cash for one
    week's wages, and the power and cooling the next stage 2 gives (the stage-2 kernel itself, so taking a worker from
    the reactor only counts if the plant really makes more). When power or cooling limits the plant, the power and
    cooling facilities are staffed first the same way. Each move is kept only if the plant makes more; nothing is
    created (no people, stock, power or money). What stays short is returned with its reasons."""
    from game.core.indexes import SpatialIndex

    if not is_on(state) or not site_spec(state).uncrewed:
        return None
    st = state
    r = site_region(st)
    res = residents(st, r)
    if res <= 0:
        return None
    need = float(res) * LS_PER_PERSON_WEEK
    bs = _site_buildings(st, r)
    live = [b for b in bs if int(st.bldg_level[b]) > 0 and int(st.bldg_is_bankrupt[b]) == 0
            and float(st.bldg_throttle[b]) > 1e-6]
    ls = [b for b in live if _is_ls_plant(st, b)]
    if not ls:
        return LifeSupportPlan(need, 0.0, 0.0, (), False, ("생명유지 설비가 없습니다(미건설·파산·가동 중지)",), 0)
    chain = [b for b in live if b not in ls and int(st.bldg_tier[b]) in (TIER_RADIATOR, TIER_POWER)]
    # sources besides idle residents: industry only. The other tier-2 facilities (habitation, shielding) are never
    # drained for this (their own staffing keeps the residents' living standard; the hiring rule decides it)
    others = sorted([b for b in live if b not in ls and b not in chain and int(st.bldg_tier[b]) >= TIER_INDUSTRY],
                    key=lambda b: -b)
    emp = st.bldg_employed_by_prof.copy()
    ratio = st.bldg_employment_ratio.copy()
    n_q = emp.shape[1]
    have = np.zeros(n_q, dtype=np.int64)
    for p in np.flatnonzero(np.asarray(st.pop_region_id) == r).tolist():
        q = int(st.pop_profession[p])
        if 0 < q < n_q:
            have[q] += int(st.pop_size[p])
    idle = np.maximum(0, have - emp[bs].sum(axis=0).astype(np.int64))
    six = SpatialIndex(st)

    def make_of(eff: np.ndarray) -> float:
        o2 = sum(_outputs(st, b, GID_O2) * int(st.bldg_level[b]) * float(ratio[b]) * float(eff[b]) * _input_ratio(st, b)
                 for b in ls)
        h2o = sum(_outputs(st, b, GID_H2O) * int(st.bldg_level[b]) * float(ratio[b]) * float(eff[b])
                  * _input_ratio(st, b) for b in ls)
        return float(min(o2, h2o))

    def set_ratio(b: int) -> None:
        ts = int(st.bldg_job_slots[b].sum())
        if ts > 0:
            ratio[b] = np.float32(min(1.0, float(int(emp[b].sum())) / float(ts)))

    eff = _sim_efficiency(st, ratio, six)
    before = cur = make_of(eff)
    moves: list[tuple[int, int, int, int]] = []
    blocked: set = set()
    wage_short = False
    for _ in range(600):
        if cur >= need - 1e-9:
            break
        ls_eff = min(float(eff[b]) for b in ls)
        targets = list(ls) if ls_eff >= 0.999 else list(chain) + list(ls)
        done = False
        for t in targets:
            ts = int(st.bldg_job_slots[t].sum())
            if ts <= 0:
                continue
            rate = float(st.bldg_wage_rate[t])
            afford = (int(float(st.bldg_cash_reserve[t]) // rate) if rate > 0.0 else 10 ** 9) - int(emp[t].sum())
            if afford <= 0:
                wage_short = True
                continue
            if t in ls:
                gain = (min(_outputs(st, t, GID_O2), _outputs(st, t, GID_H2O)) * int(st.bldg_level[t]) * float(eff[t])
                        * _input_ratio(st, t)) / float(ts)
                want = int(math.ceil((need - cur) / gain - 1e-9)) if gain > 1e-12 else 1
            else:
                want = 1
            for q in range(1, n_q):
                vac = int(st.bldg_job_slots[t, q]) - int(emp[t, q])
                if vac <= 0:
                    continue
                srcs = [-1] + [b for b in others] + [b for b in chain if b != t]
                for s in srcs:
                    if (t, q, s) in blocked:
                        continue
                    avail = int(idle[q]) if s < 0 else int(emp[s, q])
                    k = min(max(1, want), vac, avail, afford)
                    if k <= 0:
                        continue
                    emp[t, q] += k
                    if s >= 0:
                        emp[s, q] -= k
                        set_ratio(s)
                    set_ratio(t)
                    eff2 = _sim_efficiency(st, ratio, six)
                    new = make_of(eff2)
                    if new > cur + 1e-9:
                        cur, eff = new, eff2
                        if s < 0:
                            idle[q] -= k
                        moves.append((int(s), int(t), int(q), int(k)))
                        done = True
                        break
                    emp[t, q] -= k  # no gain (e.g. the reactor would lose the power the plant needs): undo
                    if s >= 0:
                        emp[s, q] += k
                        set_ratio(s)
                    set_ratio(t)
                    blocked.add((t, q, s))
                if done:
                    break
            if done:
                break
        if not done:
            break
    reasons: list[str] = []
    staff = int(emp[ls].sum())
    if cur < need - 1e-9:
        vac_ls = sum(int(st.bldg_job_slots[b].sum()) - int(emp[b].sum()) for b in ls)
        profs = sorted({q for b in ls for q in range(1, n_q) if int(st.bldg_job_slots[b, q]) > 0})
        spare = {q: int(idle[q]) + int(sum(int(emp[b, q]) for b in others)) for q in profs}
        ls_eff = min(float(eff[b]) for b in ls)
        inp = min(_input_ratio(st, b) for b in ls)
        if vac_ls <= 0:
            reasons.append("생명유지 설비 일자리(시설 용량)가 모두 찼습니다")
        if all(v <= 0 for v in spare.values()):
            names = "·".join(PROF_KO.get(q, str(q)) for q in profs)
            reasons.append(f"옮길 수 있는 자격 인력({names})이 없습니다 — 놀고 있거나 산업 시설에서 옮길 사람이 없고, "
                           "전력·냉각 인력은 옮기면 산소 생산이 늘지 않으며, 거주·차폐 인력은 옮기지 않습니다")
        if ls_eff < 0.999:
            reasons.append(f"전력·냉각 부족: 생명유지 설비 효율 {ls_eff:.0%} (원자로·방열판 가동이 선행 조건)")
        if inp < 0.999:
            reasons.append(f"생명유지 투입재 부족: 투입 충족 {inp:.0%}")
        if wage_short:
            reasons.append("임금 지급 현금 부족: 시설 현금으로 1주 임금을 낼 수 없어 더 배정하지 못함")
        if not reasons:
            reasons.append("배정해도 생산이 늘지 않습니다")
    return LifeSupportPlan(need, before, cur, tuple(moves), cur >= need - 1e-9, tuple(reasons), staff)


def prioritize_life_support(state) -> list[dict]:
    """End of the tick (after stage 8 hiring, before the passenger step), ON only, 2035 Shackleton test base only:
    apply ``life_support_plan`` (moves of real qualified residents between jobs of the base; nobody, nothing and no
    money is created). The existing hiring rule is unchanged everywhere else."""
    plan = life_support_plan(state)
    if plan is None or not plan.moves:
        return []
    st = state
    for s, t, q, k in plan.moves:
        st.bldg_employed_by_prof[t, q] += k
        _set_ratio(st, t)
        if s >= 0:
            st.bldg_employed_by_prof[s, q] -= k
            _set_ratio(st, s)
    return [{"type": "M5B_LIFE_SUPPORT_STAFFED", "moved": int(sum(m[3] for m in plan.moves)),
             "need": float(plan.need), "make_before": float(plan.make_before), "make_after": float(plan.make_after),
             "ok": bool(plan.ok)}]


@dataclass(frozen=True, slots=True)
class HabitationPlan:
    need: float          # habitation the residents use (one place per resident, the stage-2 demand)
    make_before: float   # habitation the staffed modules give next week at the start of the plan (stage-2 rule)
    make_after: float    # ... after the moves
    moves: tuple[tuple[int, int, int, int], ...]  # (from building or -1 = idle residents, to building, profession, n)
    ok: bool
    reasons: tuple[str, ...]
    hab_staff: int


def habitation_plan(state) -> HabitationPlan | None:
    """R3: the fewest moves of the base's own qualified residents that let its habitation modules house every
    resident (2035 Shackleton test base only; None when OFF or nobody lives there). Read only.

    Run after the oxygen/water priority, with the same real limits: the modules' job slots and professions, the
    residents of those professions (idle first, then jobs in industry, then in power and cooling), one week's wages
    from the module's cash, and next week's power and cooling from the stage-2 kernel. Oxygen/water comes first: a
    move that would lower the oxygen/water plant's output is never kept, and the oxygen/water plant and the shielding
    are never sources. Each move is kept only if the modules house more; nothing is created. What stays short is
    returned with its reasons."""
    from game.core.indexes import SpatialIndex

    if not is_on(state) or not site_spec(state).uncrewed:
        return None
    st = state
    r = site_region(st)
    res = residents(st, r)
    if res <= 0:
        return None
    need = float(res)
    bs = _site_buildings(st, r)
    live = [b for b in bs if int(st.bldg_level[b]) > 0 and int(st.bldg_is_bankrupt[b]) == 0
            and float(st.bldg_throttle[b]) > 1e-6]
    hab = [b for b in live if _outputs(st, b, GID_HAB) > 0.0]
    if not hab:
        return HabitationPlan(need, 0.0, 0.0, (), False, ("거주 모듈이 없습니다(미건설·파산·가동 중지)",), 0)
    ls = [b for b in live if _is_ls_plant(st, b)]
    chain = [b for b in live if b not in ls and b not in hab and int(st.bldg_tier[b]) in (TIER_RADIATOR, TIER_POWER)]
    # sources besides idle residents: industry only (descending index), then power/cooling only when nothing is
    # lost; never the oxygen/water plant, never shielding or another habitation module
    others = sorted([b for b in live if b not in ls and b not in hab and b not in chain
                     and int(st.bldg_tier[b]) >= TIER_INDUSTRY], key=lambda b: -b)
    emp = st.bldg_employed_by_prof.copy()
    ratio = st.bldg_employment_ratio.copy()
    n_q = emp.shape[1]
    have = np.zeros(n_q, dtype=np.int64)
    for p in np.flatnonzero(np.asarray(st.pop_region_id) == r).tolist():
        q = int(st.pop_profession[p])
        if 0 < q < n_q:
            have[q] += int(st.pop_size[p])
    idle = np.maximum(0, have - emp[bs].sum(axis=0).astype(np.int64))
    six = SpatialIndex(st)

    def make_of(eff: np.ndarray) -> float:
        return float(sum(_outputs(st, b, GID_HAB) * int(st.bldg_level[b]) * float(ratio[b]) * float(eff[b])
                         for b in hab))

    def ls_of(eff: np.ndarray) -> float:
        o2 = sum(_outputs(st, b, GID_O2) * int(st.bldg_level[b]) * float(ratio[b]) * float(eff[b]) * _input_ratio(st, b)
                 for b in ls)
        h2o = sum(_outputs(st, b, GID_H2O) * int(st.bldg_level[b]) * float(ratio[b]) * float(eff[b])
                  * _input_ratio(st, b) for b in ls)
        return float(min(o2, h2o))

    def set_ratio(b: int) -> None:
        ts = int(st.bldg_job_slots[b].sum())
        if ts > 0:
            ratio[b] = np.float32(min(1.0, float(int(emp[b].sum())) / float(ts)))

    eff = _sim_efficiency(st, ratio, six)
    before = cur = make_of(eff)
    ls_cur = ls_of(eff)
    moves: list[tuple[int, int, int, int]] = []
    blocked: set = set()
    wage_short = False
    for _ in range(600):
        if cur >= need - 1e-9:
            break
        hab_eff = min(float(eff[b]) for b in hab)
        targets = list(hab) if hab_eff >= 0.999 else list(chain) + list(hab)
        done = False
        for t in targets:
            ts = int(st.bldg_job_slots[t].sum())
            if ts <= 0:
                continue
            rate = float(st.bldg_wage_rate[t])
            afford = (int(float(st.bldg_cash_reserve[t]) // rate) if rate > 0.0 else 10 ** 9) - int(emp[t].sum())
            if afford <= 0:
                wage_short = True
                continue
            if t in hab:
                gain = _outputs(st, t, GID_HAB) * int(st.bldg_level[t]) * float(eff[t]) / float(ts)
                want = int(math.ceil((need - cur) / gain - 1e-9)) if gain > 1e-12 else 1
            else:
                want = 1
            for q in range(1, n_q):
                vac = int(st.bldg_job_slots[t, q]) - int(emp[t, q])
                if vac <= 0:
                    continue
                srcs = [-1] + [b for b in others] + [b for b in chain if b != t]
                for s in srcs:
                    if (t, q, s) in blocked:
                        continue
                    avail = int(idle[q]) if s < 0 else int(emp[s, q])
                    k = min(max(1, want), vac, avail, afford)
                    if k <= 0:
                        continue
                    emp[t, q] += k
                    if s >= 0:
                        emp[s, q] -= k
                        set_ratio(s)
                    set_ratio(t)
                    eff2 = _sim_efficiency(st, ratio, six)
                    new, ls_new = make_of(eff2), ls_of(eff2)
                    if new > cur + 1e-9 and ls_new >= ls_cur - 1e-9:
                        cur, ls_cur, eff = new, ls_new, eff2
                        if s < 0:
                            idle[q] -= k
                        moves.append((int(s), int(t), int(q), int(k)))
                        done = True
                        break
                    emp[t, q] -= k  # no gain, or oxygen/water would drop: undo
                    if s >= 0:
                        emp[s, q] += k
                        set_ratio(s)
                    set_ratio(t)
                    blocked.add((t, q, s))
                if done:
                    break
            if done:
                break
        if not done:
            break
    reasons: list[str] = []
    staff = int(emp[hab].sum())
    if cur < need - 1e-9:
        vac_h = sum(int(st.bldg_job_slots[b].sum()) - int(emp[b].sum()) for b in hab)
        profs = sorted({q for b in hab for q in range(1, n_q) if int(st.bldg_job_slots[b, q]) > 0})
        spare = {q: int(idle[q]) + int(sum(int(emp[b, q]) for b in others)) for q in profs}
        hab_eff = min(float(eff[b]) for b in hab)
        plate = float(sum(_outputs(st, b, GID_HAB) * int(st.bldg_level[b]) for b in hab))
        if plate < need - 1e-9:
            reasons.append(f"거주 모듈 정격 {plate:,.0f}명분이 주민 {res:,}명보다 작습니다(증설 필요)")
        if vac_h <= 0:
            reasons.append("거주 모듈 일자리(시설 용량)가 모두 찼습니다")
        if all(v <= 0 for v in spare.values()):
            names = "·".join(PROF_KO.get(q, str(q)) for q in profs)
            reasons.append(f"옮길 수 있는 자격 인력({names})이 없습니다 — 놀고 있거나 산업 시설에서 옮길 사람이 없고, "
                           "산소·물 설비 인력은 옮기지 않으며, 전력·냉각 인력은 옮기면 산소·물 생산이 줄거나 거주가 늘지 않고, "
                           "차폐 인력은 옮기지 않습니다")
        if hab_eff < 0.999:
            reasons.append(f"전력·냉각 부족: 거주 모듈 효율 {hab_eff:.0%} (원자로·방열판 가동이 선행 조건)")
        if wage_short:
            reasons.append("임금 지급 현금 부족: 거주 모듈 현금으로 1주 임금을 낼 수 없어 더 배정하지 못함")
        if not reasons:
            reasons.append("배정해도 거주 공간이 늘지 않습니다")
    return HabitationPlan(need, before, cur, tuple(moves), cur >= need - 1e-9, tuple(reasons), staff)


def prioritize_habitation(state) -> list[dict]:
    """R3, right after ``prioritize_life_support`` (ON only, 2035 Shackleton test base only): apply
    ``habitation_plan`` (moves of real qualified residents between jobs of the base; nothing is created). The
    existing hiring rule is unchanged everywhere else."""
    plan = habitation_plan(state)
    if plan is None or not plan.moves:
        return []
    st = state
    for s, t, q, k in plan.moves:
        st.bldg_employed_by_prof[t, q] += k
        _set_ratio(st, t)
        if s >= 0:
            st.bldg_employed_by_prof[s, q] -= k
            _set_ratio(st, s)
    return [{"type": "M5B_HABITATION_STAFFED", "moved": int(sum(m[3] for m in plan.moves)),
             "need": float(plan.need), "make_before": float(plan.make_before), "make_after": float(plan.make_after),
             "ok": bool(plan.ok)}]


# -------------------------------------------------------------------------------------- save / hash / checks
def encode(state) -> dict:
    return copy.deepcopy(state.m5b_settlement)


def decode(raw: Any, state) -> dict:
    if not isinstance(raw, dict):
        raise SettlementError("정착 시험 블록이 사전이 아닙니다")
    d = copy.deepcopy(raw)
    keep = state.m5b_settlement
    state.m5b_settlement = d
    try:
        errs = errors(state)
    finally:
        state.m5b_settlement = keep
    if errs:
        raise SettlementError("; ".join(errs[:3]))
    return d


def hash_update(h, state) -> None:
    h.update(b"m5b_settlement")
    h.update(json.dumps(state.m5b_settlement, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def errors(state) -> list[str]:
    """Problems with the settlement block (empty when OFF or sound). Checked between weeks (saves, loads)."""
    d = getattr(state, "m5b_settlement", None)
    if not d:
        return []
    try:
        site = site_of_variant(d["start_variant"]) if isinstance(d, dict) and "start_variant" in d else None
        if site is None or set(d) != _BLOCK_KEYS or not _int(d["version"]) \
                or d["version"] != BLOCK_VERSION or d["scenario_id"] != SCENARIO_2035 \
                or d["site_code"] != site.code:
            return ["정착 시험 블록의 판/시나리오/시작 표시가 맞지 않습니다"]
        if not _int(state.start_year) or int(state.start_year) != START_YEAR or int(state.pop_model_version) != 1:
            return ["정착 시험 블록이 든 게임 상태가 2035 시작(인구 모델 1)이 아닙니다"]
        if not _int(d["site_uid"]) or site_region(state) < 0 \
                or state.region_idx_to_code[site_region(state)] != site.code:
            return [f"정착 시험 블록의 {site.name_ko} 지역을 상태에서 찾을 수 없습니다"]
        st0 = d["start"]
        if not isinstance(st0, dict) or set(st0) != site.start_keys or not all(_num(st0[k]) for k in st0) \
                or _row_of_uid(state.bldg_uid, int(st0["hab_bldg_uid"])) < 0:
            return ["정착 시험 블록의 시작 기록이 손상되었습니다"]
        tot = d["totals"]
        if not isinstance(tot, dict) or set(tot) != {"arrived", "returned"} \
                or not all(_int(tot[k]) and tot[k] >= 0 for k in tot):
            return ["정착 시험 블록의 누계가 손상되었습니다"]
        vs = d["voyages"]
        if not isinstance(vs, list) or not _int(d["next_id"]) or d["next_id"] < 1:
            return ["정착 시험 이동 목록이 손상되었습니다"]
        now = int(state.current_week)
        n_e = int(state.edge_id.shape[0])
        out: list[str] = []
        ids, rqs = set(), set()
        sums = {"arrived": 0, "returned": 0}
        for v in vs:
            bad = f"정착 시험 이동 기록({v.get('id') if isinstance(v, dict) else '?'})이 손상되었습니다"
            if not isinstance(v, dict) or set(v) != _VOY_KEYS or v["kind"] not in _KINDS or v["status"] not in _STATUSES:
                out.append(bad + "(항목 구성)")
                continue
            ints = ("id", "from_uid", "to_uid", "leg", "eta", "profession", "culture", "religion", "generation", "n",
                    "src_pop_uid", "ordered_week", "boarded_week", "arrived_week", "dst_pop_uid", "parent_id")
            if not all(_int(v[k]) for k in ints) or not all(_num(v[k]) for k in ("cash", "wealth", "sol", "literacy",
                                                                                  "rad", "loy")):
                out.append(bad + "(숫자)")
                continue
            if v["id"] in ids or not (1 <= v["id"] < d["next_id"]) or not isinstance(v["request_id"], str) \
                    or not v["request_id"] or v["request_id"] in rqs:
                out.append(bad + "(번호 중복 또는 범위)")
                continue
            ids.add(v["id"])
            rqs.add(v["request_id"])
            hops, edges = v["hops"], v["edges"]
            if not isinstance(hops, list) or not isinstance(edges, list) or not edges or len(hops) != len(edges) + 1 \
                    or not all(_int(x) for x in hops + edges) or hops[0] != v["from_uid"] or hops[-1] != v["to_uid"]:
                out.append(bad + "(경로)")
                continue
            rows = [_row_of_uid(state.region_uid, h) for h in hops]
            if any(x < 0 for x in rows) or any(not (0 <= e < n_e) for e in edges) or any(
                    {int(state.edge_from_region[e]), int(state.edge_to_region[e])} != {rows[i], rows[i + 1]}
                    for i, e in enumerate(edges)):
                out.append(bad + "(경로가 실제 수송로와 맞지 않음)")
                continue
            site_uid = int(d["site_uid"])
            if (v["kind"] == SETTLE and v["to_uid"] != site_uid and v["parent_id"] < 0) \
                    or (v["kind"] == RETURN and v["from_uid"] != site_uid and v["parent_id"] < 0):
                out.append(bad + "(정착/귀환 방향)")
                continue
            if not (1 <= v["n"] <= MAX_GROUP) or v["profession"] not in SETTLER_PROFESSIONS or v["cash"] < 0.0 \
                    or not (0 <= v["ordered_week"] < now + 1):
                out.append(bad + "(인원·직업·현금·주문 주)")
                continue
            s, leg = v["status"], v["leg"]
            if not (0 <= leg < len(edges)):
                out.append(bad + "(구간 번호)")
            elif s == PLANNED and (leg != 0 or v["cash"] != 0.0 or v["boarded_week"] != -1 or v["eta"] != -1):
                out.append(bad + "(출발 전 기록)")
            elif s == EN_ROUTE and (v["boarded_week"] < 0 or v["eta"] < now):
                out.append(bad + "(이동 중 도착 주)")
            elif s == WAITING and (v["eta"] != -1 or (leg == 0 and v["parent_id"] < 0)):
                out.append(bad + "(환승 대기 기록)")
            elif s == ARRIVED and (v["cash"] != 0.0 or not (0 <= v["arrived_week"] < now) or v["dst_pop_uid"] < 0):
                out.append(bad + "(도착 기록)")
            elif s == CANCELLED and v["cash"] != 0.0:
                out.append(bad + "(취소 기록)")
            if s == ARRIVED:
                sums["arrived" if v["kind"] == SETTLE else "returned"] += int(v["n"])
        if not out and sums != tot:
            out.append(f"정착 시험 누계({tot})가 도착 기록({sums})과 다릅니다")
        return out
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
        return [f"정착 시험 블록이 손상되었습니다 ({exc})"]


# ------------------------------------------------------------------------------------------ read-only view
@dataclass(frozen=True, slots=True)
class VoyageView:
    voyage_id: int
    kind: str
    status: str
    profession: str
    n: int
    route_text: str
    where_text: str
    cancellable: bool


@dataclass(frozen=True, slots=True)
class SettlementView:
    title: str
    site_name: str
    owner_code: str
    is_owner: bool
    residents: int
    residents_by_prof: tuple[tuple[str, int], ...]
    employed: int
    inbound: int
    in_transit: int
    arrived_total: int
    returned_total: int
    gates: tuple[Gate, ...]
    origins: tuple[tuple[int, str], ...]
    origin_people: tuple[tuple[int, int, int], ...]  # (region, profession, people free to send)
    route_lines: tuple[str, ...]
    voyages: tuple[VoyageView, ...]
    hab_text: str
    start_text: str
    rule_text: str
    site_region: int = -1
    hab_orderable: bool = False
    headroom: int = 0
    next_id: int = 1
    week: int = 0
    warnings: tuple[str, ...] = ()
    # R2: per Earth region of the owner, whether the engine's route rule finds a route to / from the base (the same
    # ``route`` call dispatch_check / withdraw_check make), and the residents free to go home per profession
    routes: tuple[tuple[int, bool, bool], ...] = ()
    route_by_origin: tuple[tuple[int, str], ...] = ()
    site_people: tuple[tuple[int, int], ...] = ()
    site_ko: str = "섀클턴"
    tab_title: str = "섀클턴 정착 (시험)"
    back_by_home: tuple[tuple[int, str], ...] = ()  # ARCADIA: when a group sent home now would leave and arrive
    timeline: int = 0  # the UI worker's load generation (game.ui.worker stamps it; the engine never reads it)
    send_block: str = ""  # the engine's own refusal code for ANY new group right now ("M5B_UNEXPLORED"), else "" (returns never)


from game.core.display_names import UNEXPLORED_TAG, region_display_name as _display_name  # noqa: E402,F401


def _region_name(state, r: int) -> str:
    """Display name (the shared display-only rule: the scenario's "(미탐사)" start label goes once the region is explored)."""
    return _display_name(state, r)


def _route_text(state, hops_uid: list[int]) -> str:
    return " → ".join(_region_name(state, _row_of_uid(state.region_uid, h)) for h in hops_uid)


def _next_open(state, e: int, week: int) -> int:
    """First week from ``week`` on whose launch window on leg ``e`` is open (the departure rule), or -1."""
    for w in range(int(week), int(week) + max(1, int(state.edge_synodic_weeks[e])) + 1):
        if _phase(w, int(state.edge_window_offset[e]), int(state.edge_synodic_weeks[e])) < WINDOW_THRESHOLD:
            return w
    return -1


def trip_plan(state, edges) -> tuple[tuple[int, int], ...]:
    """(departure week, arrival week) of each leg for a group ordered now, from the window calendar and the transit
    weeks alone: waiting for capacity or for the support gates comes on top. Empty when a leg never opens."""
    w, out = int(state.current_week), []
    for e in edges:
        go = _next_open(state, int(e), w)
        if go < 0:
            return ()
        w = go + max(1, int(state.edge_transit_weeks[int(e)]))
        out.append((go, w))
    return tuple(out)


def _trip_text(state, hops, edges) -> str:
    plan = trip_plan(state, edges)
    if not plan:
        return "발사 창이 열리지 않는 구간이 있습니다"
    legs, at = [], int(state.current_week)
    for (go, land), a, b in zip(plan, hops, hops[1:]):
        wait = f"(창 대기 {go - at}주)" if go > at else ""
        legs.append(f"{_region_name(state, a)} {go}주차 출발{wait} → {_region_name(state, b)} {land}주차 도착")
        at = land
    return "지금 주문하면 빨라도 " + ", ".join(legs) + ". 남은 수송량이 부족하면 더 늦어집니다"


def full_store_limit(state) -> int:
    """People the oxygen/water and food gates allow when the base's stores are completely full."""
    r = site_region(state)

    def cap(g: int) -> float:  # the same goods ``_stock`` counts
        i = g - STOCKPILE_OFFSET
        return float(state.region_stockpile_max[r, i]) if 0 <= i < state.region_stockpile_max.shape[1] else 0.0

    air = min(cap(GID_O2), cap(GID_H2O)) / (LS_PER_PERSON_WEEK * SUPPORT_COVER_WEEKS)
    food = sum(cap(g) for g in FOOD_GOODS) / (FOOD_PER_PERSON_WEEK * SUPPORT_COVER_WEEKS)
    return int(math.floor(min(air, food) + 1e-9))


def crewed_notices(state) -> tuple[str, ...]:
    """Read-only notices for a base that already has residents (ARCADIA)."""
    r = site_region(state)
    have, lim = residents(state, r) + inbound(state), full_store_limit(state)
    out = []
    if site_spec(state).needs_explored and not site_explored(state):
        out.append(f"{site_spec(state).name_ko}: 아직 탐사되지 않았습니다. 탐사 임무가 끝나기 전에는 새 인원을 보낼 수 없습니다"
                   "(이미 있는 주민의 귀환과 취소는 가능, 시작 주민 수는 공식 시나리오 그대로)")
    if have >= lim:
        out.append(f"지금은 새로 보낼 수 없습니다: 산소·물·식품 {SUPPORT_COVER_WEEKS}주분 조건은 저장고를 가득 채워도 {lim:,}명까지만 "
                   f"통과하는데 주민과 오는 중인 사람이 이미 {have:,}명입니다. 귀환으로 {lim:,}명보다 줄어야 보낼 수 있습니다")
    emp = int(np.asarray(state.bldg_employed_by_prof)[np.asarray(state.bldg_region_id) == r].sum())
    if emp > residents(state, r):  # display only: the start file's own employment record (no allocation here)
        out.append(f"시작 기록의 고용 {emp:,}명이 주민 {residents(state, r):,}명보다 많습니다. 시작 상태에 적힌 값이며 실제로 일할 수 있는 "
                   "사람은 주민뿐입니다(이 시험은 배정을 바꾸지 않고, 첫 주 처리에서 주민 수에 맞춰지는 것을 확인했습니다)")
    idle = []
    for q in SETTLER_PROFESSIONS:
        n = -_job_excess(state, r, q)
        idle.append(f"{PROF_KO[q]} {max(0, n):,}")
    out.append("일자리가 없는 주민: " + ", ".join(idle) + " — 이보다 많이 귀환시키면 시설 근무자가 줄어듭니다"
               "(공장·농장부터, 산소·물 설비는 마지막)")
    return tuple(out)


def _where(state, v: dict) -> str:
    s = v["status"]
    k = int(v["leg"])
    if s == PLANNED:
        why = wait_text(v["wait"], site_spec(state))
        e = int(v["edges"][0])
        li = leg_info(state, e, 0, 0)
        tail = f" — 다음 발사 창 {li.next_window_weeks}주 후" if v["wait"] == "WINDOW" else ""
        return "출발 대기(아직 출발지 주민)" + (f": {why}{tail}" if why else "")
    if s == EN_ROUTE:
        dst = _region_name(state, _row_of_uid(state.region_uid, int(v["hops"][k + 1])))
        return f"{dst}(으)로 이동 중 — {int(v['eta'])}주차 말 도착 예정, 현금 {float(v['cash']):,.0f} 동행"
    if s == WAITING:
        here = _region_name(state, _row_of_uid(state.region_uid, int(v["hops"][k])))
        site = site_spec(state)
        why = wait_text(v["wait"], site)
        if v["wait"] == "WINDOW" and not site.uncrewed:  # up to 67 weeks for Mars: say how long
            why += f" — 다음 발사 창 {leg_info(state, int(v['edges'][k]), 0, 0).next_window_weeks}주 후"
        return f"{here} 환승 대기" + (f": {why}" if why else "")
    if s == ARRIVED:
        return f"{int(v['arrived_week'])}주차 말 도착 완료"
    return "취소됨"


def _o2_rate_now(state, b: int) -> float:
    """Oxygen a life-support building makes per week at today's staffing: nameplate x level x employment ratio x
    efficiency (the stage-5 rule; matches the tank's weekly change in the 1,000-week runs)."""
    per = sum(float(state.bldg_out_qty_per_lvl[b, k]) for k in range(state.bldg_out_good_ids.shape[1])
              if int(state.bldg_out_good_ids[b, k]) == GID_O2)
    return per * int(state.bldg_level[b]) * float(state.bldg_employment_ratio[b]) * float(state.bldg_efficiency[b])


def staffing_warnings(state) -> tuple[str, ...]:
    """Read-only notices for a base whose residents are not covered by the staffed support facilities.
    R2: the test base's oxygen/water plant is staffed first each week (``prioritize_life_support``); what that still
    cannot cover is named here with its reasons (power, cooling, people, wages, inputs). R3: the habitation modules
    next (``prioritize_habitation``), with their own reasons. Read only."""
    if not is_on(state):
        return ()
    r = site_region(state)
    res = residents(state, r)
    if res <= 0:
        return ()
    out: list[str] = []
    bs = [b for b in _site_buildings(state, r) if int(state.bldg_level[b]) > 0]
    ls_b = [b for b in bs if _outputs(state, b, GID_O2) > 0.0]
    if ls_b:
        make = sum(_o2_rate_now(state, b) for b in ls_b)
        use = res * LS_PER_PERSON_WEEK
        if make < use:
            o2, h2o = _stock(state, r, GID_O2), _stock(state, r, GID_H2O)
            staff = int(state.bldg_employed_by_prof[ls_b].sum())
            left = min(o2, h2o) / max(1e-9, use - make)
            out.append(f"주의: 생명유지 설비 근무자 {staff:,}명 — 산소·물 생산 약 {make:,.0f}/주 < 주민 {res:,}명 소비 {use:,.0f}/주. "
                       f"탱크(산소 {o2:,.0f}·물 {h2o:,.0f})가 줄어 약 {left:,.0f}주 뒤 바닥납니다")
    plan = life_support_plan(state)
    if plan is not None and not plan.ok:
        out.append(f"생명유지 우선 배정 후에도 부족: 산소·물 생산 약 {plan.make_after:,.0f}/주 < 소비 {plan.need:,.0f}/주 "
                   f"(설비 근무자 {plan.ls_staff:,}명) — " + " / ".join(plan.reasons))
    hplan = habitation_plan(state)
    if hplan is not None and not hplan.ok:
        out.append(f"거주 우선 배정 후에도 부족: 거주 공간 약 {hplan.make_after:,.0f}명분 < 주민 {hplan.need:,.0f}명 "
                   f"(거주 모듈 근무자 {hplan.hab_staff:,}명) — " + " / ".join(hplan.reasons))
    for b in bs:
        if b in ls_b or int(state.bldg_employed_by_prof[b].sum()) > 0:
            continue
        if _outputs(state, b, GID_HAB) > 0.0 or float(state.bldg_power_cap_per_lvl[b]) > 0.0:
            name = str(state.bldg_idx_to_key[b]).replace("building.", "")
            out.append(f"주의: {name} 근무자 0명 — 기존 고용 규칙상 이 시설은 지금 일하지 않습니다")
    return tuple(out)


def view(state, player: int) -> SettlementView | None:
    if not is_on(state):
        return None
    d = state.m5b_settlement
    site = site_spec(state)
    r = site_region(state)
    owner = _owner(state)
    p = int(player)
    by_prof = []
    for q in SETTLER_PROFESSIONS:
        n = int(np.asarray(state.pop_size)[(np.asarray(state.pop_region_id) == r)
                                           & (np.asarray(state.pop_profession) == q)].sum())
        by_prof.append((PROF_KO[q], n))
    bs = _site_buildings(state, r)
    employed = int(state.bldg_employed_by_prof[bs].sum()) if bs else 0
    origins = tuple((o, _region_name(state, o)) for o in _owner_earth_regions(state, owner))
    free = []
    for o, _nm in origins:
        for q in SETTLER_PROFESSIONS:
            src = _cohort(state, o, q)
            n = int(state.pop_size[src]) - _reserved_from(state, int(state.pop_uid[src])) if src >= 0 else 0
            free.append((o, q, max(0, n)))
    lines = []
    routes = []
    by_origin = []
    back = []
    for o, nm in origins:
        rt = route(state, o, r, owner)
        home = route(state, r, o, owner)
        routes.append((int(o), rt is not None, home is not None))
        if home is not None and not site.uncrewed:
            back.append((int(o), _trip_text(state, *home)))
        if rt is None:
            lines.append(f"{nm} → {site.name_ko}: 실제 수송 경로 없음")
            by_origin.append((int(o), lines[-1]))
            continue
        hops, edges = rt
        parts = []
        for i, e in enumerate(edges):
            li = leg_info(state, e, hops[i], hops[i + 1])
            win = "창 열림" if li.window_open else f"창 {li.next_window_weeks}주 후"
            parts.append(f"{_region_name(state, hops[i])}→{_region_name(state, hops[i + 1])} "
                         f"({li.transit_weeks}주, {win}, 지난주 남은 수송량 {li.capacity_left:,.0f})")
        lines.append(" / ".join(parts) + ("" if site.uncrewed else ". " + _trip_text(state, hops, edges)))
        by_origin.append((int(o), lines[-1]))
    site_people = []
    for q in SETTLER_PROFESSIONS:
        src = _cohort(state, r, q)
        n = int(state.pop_size[src]) - _reserved_from(state, int(state.pop_uid[src])) if src >= 0 else 0
        site_people.append((int(q), max(0, n)))
    vv = []
    for v in sorted(d["voyages"], key=lambda x: -int(x["id"]))[:20]:
        canc = v["status"] == PLANNED or (v["status"] == WAITING and int(v["leg"]) > 0)
        vv.append(VoyageView(int(v["id"]), "정착" if v["kind"] == SETTLE else "귀환", v["status"],
                             PROF_KO.get(int(v["profession"]), str(v["profession"])), int(v["n"]),
                             _route_text(state, v["hops"]), _where(state, v), canc))
    hb = _row_of_uid(state.bldg_uid, int(d["start"]["hab_bldg_uid"]))
    q = [x for x in state.construction_queue if int(x.get("building_id", -1)) == hb]
    orderable = hb >= 0 and int(state.bldg_level[hb]) == 0 and not q
    if hb >= 0 and int(state.bldg_level[hb]) > 0:
        hab_text = f"거주 모듈 {int(state.bldg_level[hb])}단계 건설됨"
    elif q:
        it = q[0]
        why = it.get("stalled_reason") or ""
        hab_text = (f"거주 모듈 건설 중: {float(it.get('points_done', 0.0)):,.0f} / {float(it.get('required_points', 0.0)):,.0f}"
                    + (f" (정지: {why})" if why else ""))
    else:
        hab_text = "거주 모듈 미건설 — '거주 모듈 건설 주문'(기존 모듈 건설 명령)으로 주문하세요(자재는 실제 화물로 도착)"
    s0 = d["start"]
    if site.uncrewed:
        start_text = (f"시험용 무인 시작: 원래 주민 {int(s0['removed_people']):,}명(현금 {float(s0['removed_cash']):,.0f})과 "
                      f"우주선 모듈 재고 {float(s0['removed_modules']):,.0f}을 비우고 거주 모듈을 미건설로 둔 2035 시작입니다"
                      "(나머지 기지·지구·국가는 정상 시작과 같음)")
    else:
        start_text = (f"정상 2035 시작 그대로입니다(시작 주민 {int(s0['residents']):,}명, 비축·시설·현금 변경 없음). 이 시험에서는 "
                      f"{site.name_ko} 주민이 실제 여객 이동과 출생·사망으로만 바뀝니다(경로를 따지지 않는 기존 자동 이주는 "
                      "이 기지에만 멈춤). 화물 보급은 기존 자동 재주문이 그대로 맡습니다")
    rule_text = ("정착민은 소유국 지구 지역의 실제 주민이 실제 수송 경로의 각 구간을 발사 창이 열리고 그 주 시장이 쓰고 남은 "
                 f"수송량이 있을 때 출발합니다(1인당 {PASSENGER_CAPACITY_PER_PERSON:g}). 다른 수송로의 여유는 쓰지 않습니다. "
                 "유인 임무 완료와 화물 도착은 주민을 늘리지 않습니다. 고용과 임금은 기존 규칙(실제 인원만 고용)을 따릅니다. "
                 "운임·발사 비용 규칙은 없습니다(기획 결정 필요).")
    return SettlementView(site.title, _region_name(state, r), str(state.country_idx_to_code[owner]),
                          p == owner, residents(state, r), tuple(by_prof), employed, inbound(state),
                          people_in_transit(state), int(d["totals"]["arrived"]), int(d["totals"]["returned"]),
                          support_gates(state, 0), origins, tuple(free), tuple(lines), tuple(vv), hab_text,
                          start_text, rule_text, site_region=r, hab_orderable=bool(orderable),
                          headroom=headroom(state), next_id=int(d["next_id"]), week=int(state.current_week),
                          warnings=staffing_warnings(state) + (() if site.uncrewed else crewed_notices(state)),
                          site_ko=site.name_ko, tab_title=site.tab_title, back_by_home=tuple(back), routes=tuple(routes), route_by_origin=tuple(by_origin),
                          site_people=tuple(site_people),
                          send_block="M5B_UNEXPLORED" if site.needs_explored and not site_explored(state) else "")


# ------------------------------------------------------------------------------------------ save envelope
MSG_NEEDS_OPT_IN = ("M5-B 섀클턴 정착 시험 저장입니다. 시작 화면의 '섀클턴 첫 정착 시험(무인 시작)'으로 시작한 2035 게임에서만 "
                    "열 수 있습니다(현재 게임은 그대로)")
MSG_PLAIN_BLOCK = "섀클턴 정착 시험 블록이 다른 저장 형식에 들어 있습니다. 열지 않고 파일도 바꾸지 않습니다"
def opt_in_message(site: Site) -> str:
    """Refusal of a settlement save opened outside the session of its own start (the first two texts are unchanged)."""
    if site is SHACKLETON:
        return MSG_NEEDS_OPT_IN
    if site is ARCADIA:
        return MSG_NEEDS_OPT_IN_ARCADIA
    return (f"M5-B {site.test_ko} 저장입니다. 시작 화면의 '{site.start_short}'으로 시작한 2035 게임에서만 열 수 있습니다"
            "(현재 게임은 그대로)")


MSG_NEEDS_OPT_IN_ARCADIA = ("M5-B 아르카디아 여객 시험 저장입니다. 시작 화면의 '아르카디아 여객 시험(정상 시작)'으로 시작한 2035 "
                            "게임에서만 열 수 있습니다(현재 게임은 그대로)")
_MARKER_KEYS = ("__experiment__", "__save_format__")


def block_name(block: Any) -> str:
    """The test a saved block names itself after (Shackleton's when it names none)."""
    s = site_of_variant(block.get("start_variant")) if isinstance(block, dict) else None
    return (s or SHACKLETON).test_ko


def plain_block_message(block: Any) -> str:
    """Refusal of a settlement block found outside its own envelope."""
    return MSG_PLAIN_BLOCK.replace(SHACKLETON.test_ko, block_name(block))


def _site_of_marker(key: str, val: Any) -> Site | None:
    """The start whose envelope carries this marker value, or None."""
    for s in SITES:
        if (key == "__experiment__" and val == s.tag) \
                or (key == "__save_format__" and _int(val) and val == s.save_format):
            return s
    return None


def _raw_site(raw: bytes) -> Site | None:
    """The start any top-level envelope marker in the raw save bytes names, or None (never raises)."""
    import msgpack

    try:
        up = msgpack.Unpacker(io.BytesIO(raw), raw=False)
        for _ in range(up.read_map_header()):
            key = up.unpack()
            if isinstance(key, str) and key in _MARKER_KEYS:
                s = _site_of_marker(key, up.unpack())
                if s is not None:
                    return s
            else:
                up.skip()
    except Exception:
        return None
    return None


def raw_marks_envelope(raw: bytes) -> bool:
    """True if any top-level envelope marker in the raw save bytes carries this test's value (never raises)."""
    return _raw_site(raw) is not None


class _RepeatedKey(Exception):
    pass


def _no_repeated_keys(pairs: list) -> dict:
    out = dict(pairs)
    if len(out) != len(pairs):
        seen: set = set()
        raise _RepeatedKey(next(k for k, _v in pairs if k in seen or seen.add(k)))
    return out


def strict_unpack(raw: bytes) -> dict:
    """Decode a settlement save refusing any map with a repeated key (else equal to the normal decode)."""
    import msgpack
    from game.core.persistence import SaveLoadError

    name = (_raw_site(raw) or SHACKLETON).test_ko
    try:
        return msgpack.unpackb(raw, raw=False, object_pairs_hook=_no_repeated_keys)
    except _RepeatedKey as exc:
        raise SaveLoadError(f"{name} 저장에 같은 키({exc.args[0]!r})가 두 번 이상 있습니다(손상). "
                            "열지 않고 파일도 바꾸지 않습니다") from None
    except Exception as exc:
        raise SaveLoadError(f"{name} 저장 데이터를 해독할 수 없습니다(손상)") from exc


def is_payload(payload: Any) -> bool:
    return isinstance(payload, dict) and any(payload.get("__experiment__") == s.tag
                                             or payload.get("__save_format__") == s.save_format for s in SITES)


def wrap(core, inner: dict) -> dict:
    from game.core.persistence import SaveLoadError

    st = core.state
    if not is_on(st):
        raise SaveLoadError("섀클턴 정착 시험 저장은 시험을 켠 2035 실행에서만 쓸 수 있습니다")
    site = site_spec(st)
    p = int(getattr(core, "player_country_id", -1))
    if not (0 <= p < int(st.country_id.shape[0])):
        raise SaveLoadError(f"조작국이 정해지지 않아 {site.test_ko} 저장을 쓸 수 없습니다")
    return {"__save_format__": site.save_format, "__experiment__": site.tag,
            "__experiment_version__": EXPERIMENT_VERSION, "base_format": BASE_FORMAT,
            "scenario_id": SCENARIO_2035, "geo_map_id": str(st.geo_map_id),
            "player": {"uid": int(st.country_uid[p]), "code": str(st.country_idx_to_code[p])},
            "state": inner}


def unwrap(env: dict, ctx) -> tuple[dict, dict]:
    from game.core.persistence import SaveLoadError

    site = _site_of_marker("__experiment__", env.get("__experiment__")) \
        or _site_of_marker("__save_format__", env.get("__save_format__")) or SHACKLETON
    if ctx is None or not getattr(ctx, "opt_in", False) or getattr(ctx, "kind", "") != site.kind:
        raise SaveLoadError(opt_in_message(site))
    if env.get("__experiment__") != site.tag or not _int(env.get("__save_format__")) \
            or env.get("__save_format__") != site.save_format:
        raise SaveLoadError(f"알 수 없는 {site.test_ko} 저장 형식입니다")
    if not _int(env.get("__experiment_version__")) or env.get("__experiment_version__") != EXPERIMENT_VERSION \
            or not _int(env.get("base_format")) or env.get("base_format") != BASE_FORMAT:
        raise SaveLoadError(f"지원하지 않는 {site.test_ko} 저장 판입니다")
    if env.get("scenario_id") != SCENARIO_2035 or ctx.scenario_id != SCENARIO_2035:
        raise SaveLoadError(f"다른 시나리오의 {site.test_ko} 저장입니다({env.get('scenario_id')!r})")
    if env.get("geo_map_id") != ctx.geo_map_id:
        raise SaveLoadError(f"다른 지도의 {site.test_ko} 저장입니다")
    inner, player = env.get("state"), env.get("player")
    if not isinstance(inner, dict) or not _int(inner.get("__save_format__")) \
            or inner.get("__save_format__") != BASE_FORMAT or not inner.get("m5b_settlement") \
            or any(inner.get(n) for n in OTHER_BLOCKS):
        raise SaveLoadError(f"{site.test_ko} 저장의 게임 상태가 형식 6 + 시험 블록이 아닙니다(손상)")
    blk = inner["m5b_settlement"]
    if not isinstance(blk, dict) or blk.get("start_variant") != site.variant:
        raise SaveLoadError(f"{site.test_ko} 저장에 다른 시험의 블록이 들어 있습니다(손상)")
    if not isinstance(player, dict) or not _int(player.get("uid")) or not isinstance(player.get("code"), str):
        raise SaveLoadError(f"{site.test_ko} 저장의 조작국 기록이 없습니다(손상)")
    return inner, player


def resolve_player(state, player: dict) -> int:
    from game.core.persistence import SaveLoadError

    rows = np.nonzero(np.asarray(state.country_uid, dtype=np.int64) == int(player["uid"]))[0].tolist()
    if len(rows) != 1 or str(state.country_idx_to_code[int(rows[0])]) != player["code"]:
        raise SaveLoadError(f"{site_spec(state).test_ko} 저장의 조작국 UID {player['uid']}를 상태에서 찾을 수 없습니다")
    return int(rows[0])
