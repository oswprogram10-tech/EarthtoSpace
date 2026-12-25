"""ETS-M43-C: isolated 1836 pilot — research "인클로저·집약농업", then switch Prussia's farms to an intensive method.

OFF by default. Only an explicit isolated test run switches it on (``farm_pilot=True`` on the loader /
``SimulationCore.load_scenario``, or the environment variable ``ETS_M43C_FARM_PILOT=1`` read at scenario
load), and only for the 1836 scenario, never together with the M4-2.1B/C political experiment. When OFF,
``SimState.m43_farm`` is an empty dict: nothing is computed, saved or hashed, the 20 runtime techs (ids 0-19)
are untouched and every default 1836/1957/2035 save is written byte for byte as before.

What the pilot adds when ON (everything lives in ``SimState.m43_farm``):

* one pilot tech outside the 20 runtime slots (``PILOT_TECH``). Canon v4.4 §5.3 names "인클로저·집약농업" in the
  Era 1 production row without effects, cost or prerequisites; §5.1 gives Era 1 base innovation cost 6,000.
  It is judged by the same research rule as the runtime techs (``game.space.tech.spec_block_reason``: owned,
  then era, then prerequisites), selected with the normal ``SelectTechCommand`` and advanced every week by the
  country's innovation, exactly like a runtime tech. Only the player's Prussia may research it.
* two production-method ids for Prussia's existing ``building.earth_farm`` buildings, chosen by the player per
  farm with the normal ``ChangePMCommand``. Nothing is converted automatically. The intensive method adds a
  real market input (tools, made by Prussia's steel mills) and raises the grain output; production
  (stage 5) scales every output by the share of inputs actually bought, so a farm that cannot buy its tools
  (no cash, no supply) harvests less, never more for free. Switching back restores the farm's recorded
  original recipe exactly. The numbers are isolated temporary test coefficients, not adopted balance.

Saved only inside its own experimental envelope (``EXPERIMENT_SAVE_FORMAT``), which every existing loader and
every session that is not an opted-in 1836 farm-pilot run refuses.
"""

from __future__ import annotations

import copy
import json
import logging
import math
import os
from dataclasses import dataclass
from typing import Any

import numpy as np

log = logging.getLogger(__name__)

ENV_FLAG = "ETS_M43C_FARM_PILOT"
SCENARIO_1836 = "scenario_1836"
PILOT_COUNTRY_CODE = "PRU"
BLOCK_VERSION = 1
FARM_KEY = "building.earth_farm"
TOOLS_CODE = "goods.tools"
GRAIN_CODE = "goods.grain"

# Experimental save envelope (never a normal format number; normal saves are format 6).
EXPERIMENT_SAVE_FORMAT = 4303
EXPERIMENT_TAG = "ets.experiment.m43c.farm_pilot"
EXPERIMENT_VERSION = 1
BASE_FORMAT = 6
CONTEXT_KIND = "m43c_farm"


@dataclass(frozen=True, slots=True)
class PilotTech:
    tech_id: str
    name: str
    era: int
    cost: float
    prerequisites: tuple[str, ...]
    effect_summary: str


PILOT_TECH = PilotTech(
    tech_id="pilot.m43c.enclosure_intensive_farming",
    name="인클로저·집약농업 (시험)",
    era=1,  # canon v4.4 §5.3, Era 1 production row
    cost=6000.0,  # canon v4.4 §5.1, Era 1 base innovation cost
    prerequisites=(),  # canon lists none
    effect_summary="시험판: 프로이센 기존 농장에서 집약 농법 생산 방식을 직접 고를 수 있음(임시 시험 계수)",
)

PM_INTENSIVE = "pm.m43c.intensive_farming"
PM_TRADITIONAL = "pm.m43c.traditional_farming"
PM_IDS = (PM_INTENSIVE, PM_TRADITIONAL)

# TODO(balance): isolated temporary TEST coefficients, not adopted balance. Canon names the row but gives no
# numbers; these only exist so the pilot has a real, measurable input/output change. Per farm level per week.
TEST_TOOLS_PER_LEVEL = 2.0
TEST_GRAIN_BONUS_PER_LEVEL = 20.0

REASON_KO: dict[str, str] = {
    "M43C_NOT_PLAYER": "조작국의 명령만 받습니다(시험판)",
    "M43C_OTHER_COUNTRY": "이 시험판은 프로이센에서만 쓸 수 있습니다",
    "M43C_NOT_RESEARCHED": "'인클로저·집약농업' 연구를 먼저 마쳐야 합니다",
    "M43C_NOT_FARM": "기존 농장에만 쓸 수 있습니다",
    "M43C_ALREADY_INTENSIVE": "이미 집약 농법입니다",
    "M43C_NOT_INTENSIVE": "집약 농법이 아니어서 되돌릴 것이 없습니다",
    "M43C_ADVANCED_PM_ACTIVE": "고급 생산 방식이 켜진 농장은 바꿀 수 없습니다",
    "M43C_RECIPE_NOT_TRADITIONAL": "투입재가 없는 전통 농장만 바꿀 수 있습니다",
    "M43C_PILOT_PM_ACTIVE": "집약 농법(시험) 농장입니다. 먼저 전통 농법으로 되돌리세요",
    "TECH_ALREADY_OWNED": "이미 연구를 마쳤습니다",
    "TECH_ERA_LOCKED": "아직 이 시대의 기술이 아닙니다",
    "TECH_PREREQ_MISSING": "선행 기술이 부족합니다",
}


class FarmPilotError(ValueError):
    """The pilot cannot be switched on here, or its saved block is damaged."""


# ------------------------------------------------------------------------------------------------ switching on
def is_on(state) -> bool:
    return bool(getattr(state, "m43_farm", None))


def env_requested() -> bool:
    return os.environ.get(ENV_FLAG, "") == "1"


def maybe_enable(state, requested: bool | None, scenario_id: str) -> None:
    """Loader hook. ``requested`` None reads the environment flag; explicit True refuses a wrong scenario."""
    explicit = requested is not None
    want = env_requested() if requested is None else bool(requested)
    if not want:
        return
    why = ""
    if scenario_id != SCENARIO_1836 or int(state.pop_model_version) != 2:
        why = f"농업 시험판은 1836 시나리오에서만 켤 수 있습니다(현재 {scenario_id or '?'})"
    elif getattr(state, "pol21", None):
        why = "농업 시험판은 M4-2.1B/C 정치 실험과 함께 켤 수 없습니다"
    if why:
        if explicit:
            raise FarmPilotError(why)
        log.warning("%s ignored: %s", ENV_FLAG, why)
        return
    enable(state)


def enable(state) -> None:
    codes = list(state.country_idx_to_code)
    if codes.count(PILOT_COUNTRY_CODE) != 1:
        raise FarmPilotError("1836 상태에서 프로이센을 하나로 찾을 수 없습니다")
    c = codes.index(PILOT_COUNTRY_CODE)
    state.m43_farm = {
        "version": BLOCK_VERSION,
        "scenario_id": SCENARIO_1836,
        "country_uid": int(state.country_uid[c]),
        "country_code": PILOT_COUNTRY_CODE,
        "tech_id": PILOT_TECH.tech_id,
        "coeff": {"tools_per_level": float(TEST_TOOLS_PER_LEVEL), "grain_bonus_per_level": float(TEST_GRAIN_BONUS_PER_LEVEL)},
        "research": {"active": False, "progress": 0.0, "owned": False, "started_week": -1, "completed_week": -1},
        "farms": {},
    }


# ------------------------------------------------------------------------------------------------- lookups
def pilot_country(state) -> int:
    """Prussia's row (by permanent UID, code checked), or -1."""
    d = state.m43_farm
    rows = np.nonzero(np.asarray(state.country_uid, dtype=np.int64) == int(d["country_uid"]))[0]
    if rows.shape[0] != 1:
        return -1
    c = int(rows[0])
    return c if str(state.country_idx_to_code[c]) == d["country_code"] else -1


def _bldg_row(state, uid: int) -> int:
    rows = np.nonzero(np.asarray(state.bldg_uid, dtype=np.int64) == int(uid))[0]
    return int(rows[0]) if rows.shape[0] == 1 else -1


def is_intensive(state, fid: int) -> bool:
    if not is_on(state) or not (0 <= fid < state.bldg_uid.shape[0]):
        return False
    return str(int(state.bldg_uid[fid])) in state.m43_farm["farms"]


def _good(code: str) -> int:
    from game.core.constants import GOOD_ID_BY_CODE

    return int(GOOD_ID_BY_CODE[code])


# ------------------------------------------------------------------------------------------------- research
def research_block(state, c: int, player: int) -> str | None:
    """Why country ``c`` cannot start the pilot tech now, or None. The B research rule decides the tech part."""
    from game.space.tech import spec_block_reason

    if not (0 <= c < state.country_id.shape[0]):
        return "INVALID_TECH"
    if c != pilot_country(state):
        return "M43C_OTHER_COUNTRY"
    if int(player) != c:
        return "M43C_NOT_PLAYER"
    r = state.m43_farm["research"]
    return spec_block_reason(bool(r["owned"]), int(state.era), PILOT_TECH.era, ())


def select_research(state, c: int, player: int) -> str | None:
    """A SelectTechCommand for the pilot tech: refusal reason, or None after starting it (one research slot)."""
    why = research_block(state, c, player)
    if why is not None:
        return why
    r = state.m43_farm["research"]
    r["active"] = True
    if int(r["started_week"]) < 0:
        r["started_week"] = int(state.current_week)
    state.country_active_tech_id[c] = np.int16(-1)  # one research at a time; runtime progress is kept
    return None


def on_runtime_tech_selected(state, c: int) -> None:
    """A runtime tech took the research slot: the pilot research pauses (its progress is kept)."""
    if is_on(state) and c == pilot_country(state):
        state.m43_farm["research"]["active"] = False


def advance_week(state) -> list[dict]:
    """Weekly pilot research progress, the same gain a runtime tech gets. Completion only unlocks the method."""
    from game.space.tech import get_country_research_mult

    r = state.m43_farm["research"]
    c = pilot_country(state)
    if c < 0 or not r["active"] or r["owned"]:
        return []
    gain = float(state.country_innovation_per_week[c]) * get_country_research_mult(state, c)
    r["progress"] = float(r["progress"]) + gain
    if r["progress"] < PILOT_TECH.cost:
        return []
    r["progress"] = float(PILOT_TECH.cost)
    r["owned"] = True
    r["active"] = False
    r["completed_week"] = int(state.current_week)
    return [{"type": "M43C_TECH_COMPLETED", "country_id": c, "tech_id": PILOT_TECH.tech_id}]


# ------------------------------------------------------------------------------------------ production method
def pm_block(state, c: int, fid: int, target: str, player: int) -> str | None:
    """Why this pilot method change is refused (nothing changes then), or None. Runs after the engine's own
    facility checks (id range, owner, bankruptcy) and before the permission gate."""
    if c != pilot_country(state):
        return "M43C_OTHER_COUNTRY"
    if int(player) != c:
        return "M43C_NOT_PLAYER"
    if str(state.bldg_idx_to_key[fid]) != FARM_KEY:
        return "M43C_NOT_FARM"
    if int(state.bldg_active_pms[fid, 0]) != 0:
        return "M43C_ADVANCED_PM_ACTIVE"
    on = is_intensive(state, fid)
    if target == PM_TRADITIONAL:
        return None if on else "M43C_NOT_INTENSIVE"
    if not state.m43_farm["research"]["owned"]:
        return "M43C_NOT_RESEARCHED"
    if on:
        return "M43C_ALREADY_INTENSIVE"
    if switch_result([int(x) for x in state.bldg_in_good_ids[fid]], [float(x) for x in state.bldg_in_qty_per_lvl[fid]],
                     [float(x) for x in state.bldg_out_qty_per_lvl[fid]], [int(x) for x in state.bldg_out_good_ids[fid]],
                     state.m43_farm["coeff"]) is None:
        return "M43C_RECIPE_NOT_TRADITIONAL"
    return None


def switch_result(in_ids: list[int], in_qty: list[float], out_qty: list[float], out_ids: list[int],
                  coeff: dict) -> tuple[list[int], list[float], list[float], int] | None:
    """The formal switch as one pure rule, used both to switch a farm and to check a saved record.

    From a traditional recipe (no input in any slot, grain among the outputs, every quantity a finite number
    >= 0) it gives the intensive recipe (tools in slot 0, grain + bonus) and the grain slot; None when the rule
    refuses the recipe."""
    if len(in_ids) != 4 or len(in_qty) != 4 or len(out_qty) != 4 or len(out_ids) != 4:
        return None
    if any(g >= 0 for g in in_ids) or _good(GRAIN_CODE) not in out_ids:
        return None
    if not all(_num(q) and float(q) >= 0.0 for q in list(in_qty) + list(out_qty)):
        return None
    g = out_ids.index(_good(GRAIN_CODE))
    new_ids = [int(x) for x in in_ids]
    new_ids[0] = _good(TOOLS_CODE)
    new_in = [float(x) for x in in_qty]
    new_in[0] = float(coeff["tools_per_level"])
    new_out = [float(x) for x in out_qty]
    new_out[g] = float(out_qty[g]) + float(coeff["grain_bonus_per_level"])
    return new_ids, new_in, new_out, g


def apply_pm(state, fid: int, target: str) -> dict:
    """Apply an accepted change. Intensive records the exact original recipe; traditional restores it."""
    farms = state.m43_farm["farms"]
    key = str(int(state.bldg_uid[fid]))
    week = int(state.current_week)
    if target == PM_INTENSIVE:
        rec = {
            "since_week": week,
            "orig_in_ids": [int(x) for x in state.bldg_in_good_ids[fid]],
            "orig_in_qty": [float(x) for x in state.bldg_in_qty_per_lvl[fid]],
            "orig_out_qty": [float(x) for x in state.bldg_out_qty_per_lvl[fid]],
            "tools_slot": 0,
        }
        new_ids, new_in, new_out, g = switch_result(rec["orig_in_ids"], rec["orig_in_qty"], rec["orig_out_qty"],
                                                    [int(x) for x in state.bldg_out_good_ids[fid]],
                                                    state.m43_farm["coeff"])
        rec["grain_slot"] = int(g)
        state.bldg_in_good_ids[fid, :] = np.asarray(new_ids, dtype=state.bldg_in_good_ids.dtype)
        state.bldg_in_qty_per_lvl[fid, :] = np.asarray(new_in, dtype=np.float64)
        state.bldg_out_qty_per_lvl[fid, :] = np.asarray(new_out, dtype=np.float64)
        rec["after_in_ids"] = [int(x) for x in state.bldg_in_good_ids[fid]]
        rec["after_in_qty"] = [float(x) for x in state.bldg_in_qty_per_lvl[fid]]
        rec["after_out_qty"] = [float(x) for x in state.bldg_out_qty_per_lvl[fid]]
        farms[key] = rec
    else:
        _restore(state, fid, farms.pop(key))
    state.bldg_pm_last_changed_week[fid] = week
    return {"type": "M43C_FARM_PM", "facility_id": int(fid), "bldg_uid": int(key), "pm": target, "week": week}


def _restore(state, fid: int, rec: dict) -> None:
    """Put back exactly the recipe the farm had just before the switch. A switch requires the basic PM
    (bldg_active_pms[fid, 0] == 0) and nothing may change it while the farm is registered, so 0 is restored."""
    state.bldg_in_good_ids[fid, :] = np.asarray(rec["orig_in_ids"], dtype=state.bldg_in_good_ids.dtype)
    state.bldg_in_qty_per_lvl[fid, :] = np.asarray(rec["orig_in_qty"], dtype=np.float64)
    state.bldg_out_qty_per_lvl[fid, :] = np.asarray(rec["orig_out_qty"], dtype=np.float64)
    state.bldg_active_pms[fid, 0] = 0


def owner_change_events(ev: dict) -> list[dict]:
    """An event of an owner change, followed by the farms that change restored as events of their own."""
    restored = ev.pop("m43c_farms_restored", ())
    return [ev, *restored]


def reconcile_owners(state) -> list[dict]:
    """ETS-M43-C-FARM-OWNER-FIX: the pilot is approved for Prussia's farms only. A registered farm whose region
    no longer belongs to the pilot country (independence / release, any route) goes back to its recorded
    pre-switch recipe and leaves the registry, before its new owner produces or pays with it. Nothing comes
    back by itself if the region returns: the player has to switch it again (one effect per switch).

    Called by the owner-change code itself (release_region_as_subject), checked again by the engine after the
    commands and after the weekly independence step, and on load. No-op when OFF or when nothing moved."""
    if not is_on(state):
        return []
    c = pilot_country(state)
    farms = state.m43_farm["farms"]
    week = int(state.current_week)
    out: list[dict] = []
    for key in sorted(farms, key=int):
        fid = _bldg_row(state, int(key))
        if fid < 0:
            continue  # errors() reports a missing farm; nothing is guessed here
        owner = int(state.region_owner_country_id[state.bldg_region_id[fid]])
        if owner == c:
            continue
        _restore(state, fid, farms.pop(key))
        state.bldg_pm_last_changed_week[fid] = week  # the method did change this week (as a normal revert)
        out.append({"type": "M43C_FARM_RESTORED", "facility_id": int(fid), "bldg_uid": int(key),
                    "pilot_country_id": c, "new_owner_id": owner, "week": week})
    return out


# -------------------------------------------------------------------------------------- save / hash / checks
def encode(state) -> dict:
    return copy.deepcopy(state.m43_farm)


def decode(raw: Any, state) -> dict:
    if not isinstance(raw, dict):
        raise FarmPilotError("농업 시험판 블록이 사전이 아닙니다")
    d = copy.deepcopy(raw)
    keep = state.m43_farm
    state.m43_farm = d
    try:
        errs = errors(state)
    finally:
        state.m43_farm = keep
    if errs:
        raise FarmPilotError("; ".join(errs[:3]))
    return d


def hash_update(h, state) -> None:
    h.update(b"m43c_farm_pilot")
    h.update(json.dumps(state.m43_farm, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(float(x))


def errors(state) -> list[str]:
    """Problems with the pilot block (empty when OFF or sound). A farm marked intensive must still carry exactly
    the recipe the switch wrote, so a reload never applies the change a second time."""
    d = getattr(state, "m43_farm", None)
    if not d:
        return []
    out: list[str] = []
    try:
        if d.get("version") != BLOCK_VERSION or d.get("scenario_id") != SCENARIO_1836 \
                or d.get("tech_id") != PILOT_TECH.tech_id or d.get("country_code") != PILOT_COUNTRY_CODE:
            return ["농업 시험판 블록의 판/시나리오/기술/국가 표시가 맞지 않습니다"]
        rows = np.nonzero(np.asarray(state.country_uid, dtype=np.int64) == int(d["country_uid"]))[0]
        if rows.shape[0] != 1 or str(state.country_idx_to_code[int(rows[0])]) != PILOT_COUNTRY_CODE:
            out.append("농업 시험판 국가 UID가 프로이센 하나를 가리키지 않습니다")
        co = d["coeff"]
        if set(co) != {"tools_per_level", "grain_bonus_per_level"} or not all(_num(v) and float(v) > 0 for v in co.values()):
            out.append("농업 시험판 계수가 손상되었습니다")
        r = d["research"]
        if set(r) != {"active", "progress", "owned", "started_week", "completed_week"} \
                or not isinstance(r["active"], bool) or not isinstance(r["owned"], bool) or not _num(r["progress"]) \
                or not (0.0 <= float(r["progress"]) <= PILOT_TECH.cost) \
                or not all(isinstance(r[k], int) and not isinstance(r[k], bool) for k in ("started_week", "completed_week")):
            out.append("농업 시험판 연구 기록이 손상되었습니다")
        elif r["owned"] and (r["active"] or float(r["progress"]) != PILOT_TECH.cost or r["completed_week"] < 0):
            out.append("농업 시험판 연구 완료 기록이 맞지 않습니다")
        elif not r["owned"] and r["completed_week"] != -1:
            out.append("농업 시험판 연구 완료 주가 미완료와 맞지 않습니다")
        farms = d["farms"]
        if not isinstance(farms, dict):
            return out + ["농업 시험판 농장 목록이 손상되었습니다"]
        if farms and not r.get("owned"):
            out.append("연구를 마치지 않았는데 집약 농법 농장이 있습니다")
        for key, rec in farms.items():
            out.extend(_farm_record_errors(state, key, rec, co, r))
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        out.append(f"농업 시험판 블록이 손상되었습니다 ({exc})")
    return out


_REC_KEYS = frozenset({"since_week", "orig_in_ids", "orig_in_qty", "orig_out_qty", "tools_slot", "grain_slot",
                       "after_in_ids", "after_in_qty", "after_out_qty"})


def _int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _farm_record_errors(state, key, rec, coeff: dict, research: dict) -> list[str]:
    """ETS-M43-C-FARM-SAVE-VALIDATION: one saved intensive farm must be provably what the formal switch wrote.

    The pre-switch recipe is used to restore the farm (revert, owner change, pre-fix saves), so it is checked
    before anything uses it: exact fields and types, finite non-negative quantities, the farm and its
    unchanged fields (building key, output goods, basic PM, switch week), and the formal switch rule recomputed
    from the recorded pre-switch recipe must give exactly the recorded post-switch recipe and the farm's
    current recipe. Anything else is refused; nothing is guessed or replaced by a constant."""
    bad = f"집약 농법 농장 UID {key}의 전환 전 농법 기록을 증명할 수 없습니다"
    if not isinstance(key, str) or not key.isdigit() or not isinstance(rec, dict) or set(rec) != _REC_KEYS:
        return [bad + "(항목 구성)"]
    lists = ("orig_in_ids", "orig_in_qty", "orig_out_qty", "after_in_ids", "after_in_qty", "after_out_qty")
    if not all(isinstance(rec[k], list) and len(rec[k]) == 4 for k in lists):
        return [bad + "(길이·형식)"]
    if not all(_int(x) for k in ("orig_in_ids", "after_in_ids") for x in rec[k]) \
            or not all(_int(rec[k]) for k in ("since_week", "tools_slot", "grain_slot")):
        return [bad + "(정수 형식)"]
    if not all(_num(x) and float(x) >= 0.0 for k in ("orig_in_qty", "orig_out_qty", "after_in_qty", "after_out_qty")
               for x in rec[k]):
        return [bad + "(수량이 유한한 0 이상의 수가 아님)"]
    fid = _bldg_row(state, int(key))
    if fid < 0 or str(state.bldg_idx_to_key[fid]) != FARM_KEY:
        return [f"집약 농법 농장 UID {key}를 농장 하나로 찾을 수 없습니다"]
    out: list[str] = []
    if int(state.bldg_active_pms[fid, 0]) != 0:
        out.append(f"집약 농법 농장 UID {key}에 고급 생산 방식이 함께 켜져 있습니다")
    if not (int(research["completed_week"]) <= rec["since_week"] <= int(state.current_week)) \
            or int(state.bldg_pm_last_changed_week[fid]) != rec["since_week"]:
        out.append(bad + "(전환 주가 연구 완료·현재 주·생산 방식 변경 주와 맞지 않음)")
    want = switch_result(rec["orig_in_ids"], rec["orig_in_qty"], rec["orig_out_qty"],
                         [int(x) for x in state.bldg_out_good_ids[fid]], coeff)
    if want is None:
        return out + [bad + "(정식 전환 규칙이 받지 않는 전환 전 농법)"]
    new_ids, new_in, new_out, g = want
    if rec["tools_slot"] != 0 or rec["grain_slot"] != g:
        out.append(bad + "(투입·곡물 칸)")
    if (rec["after_in_ids"], rec["after_in_qty"], rec["after_out_qty"]) != (new_ids, new_in, new_out):
        out.append(bad + "(전환 전 농법에서 다시 계산한 전환 결과가 기록과 다름)")
    now = ([int(x) for x in state.bldg_in_good_ids[fid]], [float(x) for x in state.bldg_in_qty_per_lvl[fid]],
           [float(x) for x in state.bldg_out_qty_per_lvl[fid]])
    if now != (new_ids, new_in, new_out) or now != (rec["after_in_ids"], rec["after_in_qty"], rec["after_out_qty"]):
        out.append(f"집약 농법 농장 UID {key}의 투입·산출이 전환 기록과 다릅니다(이중 적용 또는 손상)")
    return out


# ------------------------------------------------------------------------------------------ read-only view
@dataclass(frozen=True, slots=True)
class FarmPilotView:
    tech_id: str
    tech_name: str
    era: int
    cost: float
    progress: float
    owned: bool
    active: bool
    country_idx: int
    country_code: str
    intensive_bldg_ids: tuple[int, ...]
    tools_per_level: float
    grain_bonus_per_level: float


def view(state) -> FarmPilotView | None:
    if not is_on(state):
        return None
    d = state.m43_farm
    r = d["research"]
    ids = tuple(sorted(f for f in (_bldg_row(state, int(k)) for k in d["farms"]) if f >= 0))
    return FarmPilotView(PILOT_TECH.tech_id, PILOT_TECH.name, PILOT_TECH.era, PILOT_TECH.cost, float(r["progress"]),
                         bool(r["owned"]), bool(r["active"]), pilot_country(state), d["country_code"], ids,
                         float(d["coeff"]["tools_per_level"]), float(d["coeff"]["grain_bonus_per_level"]))


# ------------------------------------------------------------------------------------------ save envelope
MSG_NEEDS_OPT_IN = ("M4-3C 농업 시험판 저장입니다. 농업 시험판을 명시적으로 켠 1836 격리 실행에서만 열 수 있습니다"
                    "(현재 게임은 그대로)")
MSG_PLAIN_BLOCK = "일반 저장 형식에 농업 시험판 블록이 들어 있습니다. 열지 않고 파일도 바꾸지 않습니다"


def is_payload(payload: Any) -> bool:
    return isinstance(payload, dict) and (payload.get("__experiment__") == EXPERIMENT_TAG
                                          or payload.get("__save_format__") == EXPERIMENT_SAVE_FORMAT)


def wrap(core, inner: dict) -> dict:
    from game.core.errors import SaveLoadError

    st = core.state
    if not is_on(st):
        raise SaveLoadError("농업 시험판 저장은 시험판을 켠 1836 실행에서만 쓸 수 있습니다")
    p = int(getattr(core, "player_country_id", -1))
    if not (0 <= p < int(st.country_id.shape[0])):
        raise SaveLoadError("조작국이 정해지지 않아 농업 시험판 저장을 쓸 수 없습니다")
    return {"__save_format__": EXPERIMENT_SAVE_FORMAT, "__experiment__": EXPERIMENT_TAG,
            "__experiment_version__": EXPERIMENT_VERSION, "base_format": BASE_FORMAT,
            "scenario_id": SCENARIO_1836, "geo_map_id": str(st.geo_map_id),
            "player": {"uid": int(st.country_uid[p]), "code": str(st.country_idx_to_code[p])},
            "state": inner}


def unwrap(env: dict, ctx) -> tuple[dict, dict]:
    """Check an envelope against the running session's context: (inner payload, player record)."""
    from game.core.errors import SaveLoadError

    if ctx is None or not getattr(ctx, "opt_in", False) or getattr(ctx, "kind", "") != CONTEXT_KIND:
        raise SaveLoadError(MSG_NEEDS_OPT_IN)
    if env.get("__experiment__") != EXPERIMENT_TAG or env.get("__save_format__") != EXPERIMENT_SAVE_FORMAT:
        raise SaveLoadError("알 수 없는 농업 시험판 저장 형식입니다")
    if env.get("__experiment_version__") != EXPERIMENT_VERSION or env.get("base_format") != BASE_FORMAT:
        raise SaveLoadError("지원하지 않는 농업 시험판 저장 판입니다")
    if env.get("scenario_id") != SCENARIO_1836 or ctx.scenario_id != SCENARIO_1836:
        raise SaveLoadError(f"다른 시나리오의 농업 시험판 저장입니다({env.get('scenario_id')!r})")
    if env.get("geo_map_id") != ctx.geo_map_id:
        raise SaveLoadError("다른 지도의 농업 시험판 저장입니다")
    inner, player = env.get("state"), env.get("player")
    if not isinstance(inner, dict) or inner.get("__save_format__") != BASE_FORMAT or not inner.get("m43_farm") \
            or inner.get("pol21"):
        raise SaveLoadError("농업 시험판 저장의 게임 상태가 형식 6 + 시험판 블록이 아닙니다(손상)")
    if not isinstance(player, dict) or not isinstance(player.get("uid"), int) or isinstance(player.get("uid"), bool) \
            or not isinstance(player.get("code"), str):
        raise SaveLoadError("농업 시험판 저장의 조작국 기록이 없습니다(손상)")
    return inner, player


def resolve_player(state, player: dict) -> int:
    from game.core.errors import SaveLoadError

    rows = np.nonzero(np.asarray(state.country_uid, dtype=np.int64) == int(player["uid"]))[0].tolist()
    if len(rows) != 1 or str(state.country_idx_to_code[int(rows[0])]) != player["code"]:
        raise SaveLoadError(f"농업 시험판 저장의 조작국 UID {player['uid']}를 상태에서 찾을 수 없습니다")
    return int(rows[0])
