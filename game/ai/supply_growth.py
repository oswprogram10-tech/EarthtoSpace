"""ETS-M5B-AI-SUPPLY-R1: the AI enlarges a space base's ice mine and reactor by what is really made and used. OFF by default, adopted by nothing.

Report: docs/m5b_power_ai_supply_r1_report.md. 2035 only, chosen once at the start (``m5b_ai_supply="MINE+OXYGEN"`` or
ETS_M5B_AI_SUPPLY=MINE+OXYGEN), recorded in the game, saved only inside its own envelope. OFF: nothing computed, saved or hashed.

It changes only what the AI asks for. What a building costs, needs, makes and how long it takes, technology, freight, prices, wages and
every rule a player meets stay as they are, and a player's own orders are untouched. The parts:

  MINE    the AI's fixed stop at level 4 for an ice mine (game.ai.layers, L2) is replaced by a comparison: another level only while the
          bases of all countries need more ice a week than is made for them, the mine's own store is not full, its inputs arrive and
          the base has the electricity for one more level. If only the electricity is missing, the reactor may be enlarged instead.
  OXYGEN  a tank below a fifth is a crisis only if less is made a week than people use (every tank holds 40,000, so a sound base of over
          32,000 people is "below a fifth" for good), and a base that is short of oxygen or water, not of power or cooling, does not
          halve the very mine that digs its ice.

No new number: the thresholds are those the AI already uses (0.05 short, 0.80 of the inputs, a fifth of the tank). The electricity it
reads is the row of the region, as everywhere in the AI: whether that row is true is the business of game.economy.power_rules, which may
be on beside this (both asked for at the start) and is neither repeated nor needed here. Not combined with any other test setting.
"""

from __future__ import annotations

import copy
import json
import logging
import os
from typing import Any

import numpy as np

from game.core.constants import (
    GOOD_ID_BY_CODE, LOCAL_ELECTRICITY, LOCAL_OXYGEN, LOCAL_THERMAL, LOCAL_WATER, STOCKPILE_OFFSET,
)
from game.economy.power_rules import (
    BASE_FORMAT, KIND_BAD, KIND_OLD, KIND_TEST, SCENARIO_2035, START_YEAR, _int, _no_repeated_keys, _RepeatedKey,
)

log = logging.getLogger(__name__)

ENV_FLAG = "ETS_M5B_AI_SUPPLY"
RULES_VERSION = 1
PARTS = ("MINE", "OXYGEN")

EXPERIMENT_SAVE_FORMAT = 5292  # never a normal format number; normal saves are format 6
EXPERIMENT_TAG = "ets.experiment.m5b.ai_supply"
EXPERIMENT_VERSION = 1
CONTEXT_KIND = "m5b_ai_supply"
OTHER_BLOCKS = ("pol21", "m43_farm", "m44_treaty", "m45_relief", "m5a_journal", "m5b_settlement", "m5c_delivery", "m46_resources")
NAME = "AI 실제 수급 증설 비교 실험(M5-B)"

MSG_NEEDS_OPT_IN = f"{KIND_TEST} {NAME} 저장입니다. 같은 실험 설정({ENV_FLAG}, 전력 규칙 포함 여부)으로 시작한 2035 게임에서 여세요"
MSG_PLAIN_BLOCK = f"{KIND_BAD} {NAME}만 쓰는 표시가 다른 저장에 들어 있습니다. 열지 않고 파일도 바꾸지 않습니다"
MSG_BAD_MARK = f"{KIND_BAD} {NAME} 표식과 저장 형식 번호가 서로 맞지 않습니다. 열지 않고 파일도 바꾸지 않습니다"
MSG_OTHER_VERSION = f"{KIND_OLD} 이 게임과 판이 다른 {NAME} 저장입니다. 열지 않고 파일도 바꾸지 않습니다"

ICE = int(GOOD_ID_BY_CODE["goods.water_ice"])
SHORT = 0.05         # existing (game.ai.layers): a local shortfall that counts
INPUTS_ARRIVE = 0.80  # existing (game.ai.layers, _diagnose_space_colony): below it a facility lacks its inputs
_MADE_AS = {LOCAL_OXYGEN: 57, LOCAL_WATER: 58}  # the two goods with a tank


class AiSupplyError(ValueError):
    """The experiment cannot be switched on here, or its saved block is damaged."""


# ------------------------------------------------------------------------------------------------ what the AI asks
def _made(snap, rows: np.ndarray, gid: int) -> np.ndarray:
    """What these buildings make of a good a week, by the production stage's formula with last week's staffing, efficiency and inputs."""
    per_level = np.where(snap.bldg_out_good_ids[rows] == gid, snap.bldg_out_qty_per_lvl[rows], 0.0).sum(1)
    works = (snap.bldg_is_bankrupt[rows] == 0) & (snap.bldg_throttle[rows] > 1e-6)
    return np.where(works, per_level * snap.bldg_level[rows] * snap.bldg_employment_ratio[rows].astype(np.float64)
                    * snap.bldg_efficiency[rows] * snap.bldg_min_input_ratio[rows], 0.0)


def ice_wanted(snap) -> float:
    """Ice a week the facilities of all space bases need at their present size and staff, less what is made for them. A base whose
    store is full throws the rest of its output away, so it counts with no more than it needs itself."""
    space = np.flatnonzero(snap.region_has_atmosphere[snap.bldg_region_id] == 0)
    n = int(snap.region_ids.shape[0])
    need, made = np.zeros(n), np.zeros(n)
    per_level = np.where(snap.bldg_in_good_ids[space] == ICE, snap.bldg_in_qty_per_lvl[space], 0.0).sum(1)
    alive = snap.bldg_is_bankrupt[space] == 0
    np.add.at(need, snap.bldg_region_id[space], per_level * snap.bldg_level[space] * snap.bldg_employment_ratio[space] * alive)
    np.add.at(made, snap.bldg_region_id[space], _made(snap, space, ICE))
    full = store_is_full(snap)
    return float(need.sum() - np.where(full, np.minimum(made, need), made).sum())


def digs_ice(snap, b: int) -> bool:
    return bool((snap.bldg_out_good_ids[b] == ICE).any()) and int(snap.bldg_level[b]) > 0


def store_is_full(snap) -> np.ndarray:
    sp = ICE - STOCKPILE_OFFSET
    return snap.region_stockpile[:, sp] >= snap.region_stockpile_max[:, sp] - 1e-6


def mine_blocked_by(snap, b: int, wanted: float) -> str:
    """Why the ice mine ``b`` gets no further level ("" = it may)."""
    r = int(snap.bldg_region_id[b])
    if wanted <= 0.0 or bool(store_is_full(snap)[r]):
        return "supplied"
    if float(snap.bldg_min_input_ratio[b]) < INPUTS_ARRIVE:
        return "inputs"
    made, need = float(snap.region_local_goods[r, LOCAL_ELECTRICITY, 0]), float(snap.region_local_goods[r, LOCAL_ELECTRICITY, 1])
    return "power" if made < need + float(snap.bldg_power_need[b]) else ""


def tank_is_running_dry(snap, r: int, local: int) -> bool:
    """Asked about a tank below a fifth: is less made a week there than people use?"""
    rows = np.flatnonzero(snap.bldg_region_id == r)
    return float(_made(snap, rows, _MADE_AS[local]).sum()) < float(snap.region_local_goods[r, local, 1])


def keeps_digging(snap, b: int) -> bool:
    """An ice mine is not halved for want of oxygen or water; for want of power or cooling it is, as before."""
    r = int(snap.bldg_region_id[b])
    return digs_ice(snap, b) and float(snap.region_local_goods[r, LOCAL_ELECTRICITY, 3]) <= SHORT \
        and float(snap.region_local_goods[r, LOCAL_THERMAL, 3]) <= SHORT


# ------------------------------------------------------------------------------------------------ switching on
def parts_of(text: str) -> tuple[str, ...]:
    asked = [p.strip() for p in str(text).split("+")]
    if len(set(asked)) != len(asked) or not set(asked) <= set(PARTS):
        raise AiSupplyError(f"{NAME} 설정은 {', '.join(PARTS)} 중에서 고릅니다(예: MINE+OXYGEN): {text!r}")
    return tuple(p for p in PARTS if p in asked)


def parts(state) -> tuple[str, ...]:
    d = getattr(state, "m5b_ai_supply", None)
    return tuple(d["parts"]) if d else ()


def maybe_enable(state, requested: str | None, scenario_id: str) -> None:
    """Loader hook, last. ``requested`` None reads the environment flag (ignored where it does not apply); an explicit
    request that cannot be met is an error."""
    text = os.environ.get(ENV_FLAG, "") if requested is None else requested
    if not text:
        return
    why, chosen = "", ()
    try:
        chosen = parts_of(text)
    except AiSupplyError as exc:
        why = str(exc)
    if not why and (scenario_id != SCENARIO_2035 or int(state.start_year) != START_YEAR):
        why = f"{NAME}은 2035 시나리오에서만 켤 수 있습니다(현재 {scenario_id or '?'})"
    if not why and any(getattr(state, n, None) for n in OTHER_BLOCKS):
        why = f"{NAME}은 전력 규칙 시험 말고 다른 시험 설정과 함께 켤 수 없습니다"
    if why:
        if requested is not None:
            raise AiSupplyError(why)
        log.warning("%s ignored: %s", ENV_FLAG, why)
        return
    state.m5b_ai_supply = {"version": RULES_VERSION, "scenario_id": SCENARIO_2035, "parts": list(chosen)}


# ------------------------------------------------------------------------------------------------ save, hash
def errors(state) -> list[str]:
    """Problems with the block (empty when OFF or sound)."""
    d = getattr(state, "m5b_ai_supply", None)
    if not d:
        return []
    bad = [f"{NAME} 블록이 맞지 않습니다"]
    if not isinstance(d, dict) or set(d) != {"version", "scenario_id", "parts"} or not _int(d["version"]) \
            or d["version"] != RULES_VERSION or d["scenario_id"] != SCENARIO_2035 or not isinstance(d["parts"], list) \
            or not all(isinstance(p, str) for p in d["parts"]):
        return bad
    try:
        if list(parts_of("+".join(d["parts"]))) != d["parts"]:
            return bad
    except AiSupplyError:
        return bad
    if int(state.start_year) != START_YEAR or any(getattr(state, n, None) for n in OTHER_BLOCKS):
        return [f"{NAME} 블록이 다른 시작 연도나 다른 시험 설정과 함께 들어 있습니다"]
    return []


def encode(state) -> dict:
    return copy.deepcopy(state.m5b_ai_supply)


def decode(raw: Any, state) -> dict:
    keep, state.m5b_ai_supply = state.m5b_ai_supply, copy.deepcopy(raw)
    try:
        errs = errors(state)
        d = state.m5b_ai_supply
    finally:
        state.m5b_ai_supply = keep
    if errs:
        raise AiSupplyError("; ".join(errs))
    return d


def hash_update(h, state) -> None:
    h.update(b"m5b_ai_supply")
    h.update(json.dumps(state.m5b_ai_supply, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def _kind(names, power: bool) -> str:
    return f"{CONTEXT_KIND}:{'+'.join(map(str, names))}{':power' if power else ''}"


def session_kind(state) -> str:
    return _kind(parts(state), bool(state.m5b_power))


def is_payload(payload: Any) -> bool:
    return isinstance(payload, dict) and (payload.get("__experiment__") == EXPERIMENT_TAG
                                          or payload.get("__save_format__") == EXPERIMENT_SAVE_FORMAT)


def strict_unpack(raw: bytes) -> dict:
    """Decode refusing any map with a repeated key (else equal to the normal decode)."""
    import msgpack
    from game.core.persistence import SaveLoadError

    try:
        return msgpack.unpackb(raw, raw=False, object_pairs_hook=_no_repeated_keys)
    except _RepeatedKey as exc:
        raise SaveLoadError(f"{KIND_BAD} {NAME} 저장에 같은 키({exc.args[0]!r})가 두 번 이상 있습니다(손상)") from None


def wrap(core, inner: dict) -> dict:
    from game.core.persistence import SaveLoadError

    st, p = core.state, int(getattr(core, "player_country_id", -1))
    bad = errors(st)
    if bad or not parts(st):
        raise SaveLoadError(bad[0] if bad else f"{NAME} 저장은 실험을 켠 2035 게임에서만 쓸 수 있습니다")
    if not 0 <= p < int(st.country_id.shape[0]):
        raise SaveLoadError(f"조작국이 정해지지 않아 {NAME} 저장을 쓸 수 없습니다")
    return {"__save_format__": EXPERIMENT_SAVE_FORMAT, "__experiment__": EXPERIMENT_TAG,
            "__experiment_version__": EXPERIMENT_VERSION, "base_format": BASE_FORMAT,
            "scenario_id": SCENARIO_2035, "geo_map_id": str(st.geo_map_id),
            "player": {"uid": int(st.country_uid[p]), "code": str(st.country_idx_to_code[p])},
            "state": inner}


def unwrap(env: dict, ctx) -> tuple[dict, dict]:
    """Check an envelope against the running session's context: (inner payload, player record)."""
    from game.core.persistence import SaveLoadError

    if env.get("__experiment__") != EXPERIMENT_TAG or not _int(env.get("__save_format__")) \
            or env.get("__save_format__") != EXPERIMENT_SAVE_FORMAT:
        raise SaveLoadError(MSG_BAD_MARK)
    if env.get("__experiment_version__") != EXPERIMENT_VERSION or env.get("base_format") != BASE_FORMAT:
        raise SaveLoadError(MSG_OTHER_VERSION)
    inner, player = env.get("state"), env.get("player")
    if not isinstance(inner, dict) or not _int(inner.get("__save_format__")) or inner.get("__save_format__") != BASE_FORMAT \
            or not isinstance(inner.get("m5b_ai_supply"), dict) or any(inner.get(n) for n in OTHER_BLOCKS) \
            or "m5b_power" in inner and not inner["m5b_power"]:  # the game writes that mark only when it is on
        raise SaveLoadError(f"{KIND_BAD} {NAME} 저장의 게임 상태가 형식 6 + 실험 블록이 아닙니다(손상)")
    if not isinstance(player, dict) or not _int(player.get("uid")) or not isinstance(player.get("code"), str):
        raise SaveLoadError(f"{KIND_BAD} {NAME} 저장의 조작국 기록이 없습니다(손상)")
    if ctx is None or not getattr(ctx, "opt_in", False) \
            or getattr(ctx, "kind", "") != _kind(inner["m5b_ai_supply"].get("parts") or (), bool(inner.get("m5b_power"))):
        raise SaveLoadError(MSG_NEEDS_OPT_IN)
    if env.get("scenario_id") != SCENARIO_2035 or ctx.scenario_id != SCENARIO_2035 or env.get("geo_map_id") != ctx.geo_map_id:
        raise SaveLoadError(f"{KIND_BAD} 다른 시나리오나 지도의 {NAME} 저장입니다")
    return inner, player
