"""ETS-M5B-ICE-R2: a comparison experiment for the bases lost when their ice ran out, OFF by default, adopted by nothing.

Report: docs/ice_depletion_r2_report.md. 2035 only, chosen once at the start (``m5b_ice_trial="I+G"`` or ETS_M5B_ICE_TRIAL=I+G),
recorded in the game, saved only inside its own envelope. OFF: nothing computed, saved or hashed. The parts:

  I5   rule A counts cargo already on its way for every strategic good (OFF: not for food, ice, propellants, nuclear fuel)
  IR   instead, trade routes ask what will still fit in the week the load really lands (game.economy.inbound; the P1 rule)
  I    IR, and the stores' own refill orders ask the same
  G    the AI adds a level to a space facility only if the base can feed it (game.ai.supply_guard); a player's orders are untouched
  H    (part unloading, the rest waits aboard) is on HOLD: today's rules have neither a ship that stays occupied nor a price for
       waiting, so it could only be a free store. Asking for it is refused.

At most one of I5, IR, I. No price, freight, travel time, leg capacity, store, output or wage is changed by any of them.
"""

from __future__ import annotations

import copy
import json
import logging
import os
from typing import Any

from game.economy.power_rules import (
    BASE_FORMAT, KIND_BAD, KIND_OLD, KIND_TEST, SCENARIO_2035, START_YEAR, _int, _no_repeated_keys, _RepeatedKey,
)

log = logging.getLogger(__name__)

ENV_FLAG = "ETS_M5B_ICE_TRIAL"
RULES_VERSION = 1
SUPPLY_PARTS = ("I5", "IR", "I")
PARTS = (*SUPPLY_PARTS, "G")

EXPERIMENT_SAVE_FORMAT = 5291  # never a normal format number; normal saves are format 6
EXPERIMENT_TAG = "ets.experiment.m5b.ice_trial"
EXPERIMENT_VERSION = 1
CONTEXT_KIND = "m5b_ice_trial"
OTHER_BLOCKS = ("pol21", "m43_farm", "m44_treaty", "m45_relief", "m5a_journal", "m5b_settlement", "m5b_power", "m5c_delivery",
                "m46_resources")
NAME = "얼음 고갈 비교 실험(M5-B ICE-R2)"

MSG_HOLD = "H(부분 하역·선박 대기)는 설계 보류입니다: 지금 규칙에는 계속 점유되는 배도 대기 비용도 없어 무료 창고가 됩니다"
MSG_NEEDS_OPT_IN = f"{KIND_TEST} {NAME} 저장입니다. 같은 실험 설정({ENV_FLAG})으로 시작한 2035 게임에서 여세요"
MSG_PLAIN_BLOCK = f"{KIND_BAD} {NAME}만 쓰는 표시가 다른 저장에 들어 있습니다. 열지 않고 파일도 바꾸지 않습니다"
MSG_BAD_MARK = f"{KIND_BAD} {NAME} 표식과 저장 형식 번호가 서로 맞지 않습니다. 열지 않고 파일도 바꾸지 않습니다"
MSG_OTHER_VERSION = f"{KIND_OLD} 이 게임과 판이 다른 {NAME} 저장입니다. 열지 않고 파일도 바꾸지 않습니다"


class IceTrialError(ValueError):
    """The experiment cannot be switched on here, or its saved block is damaged."""


def parts_of(text: str) -> tuple[str, ...]:
    """"I+G" -> ("I", "G"), in one fixed order."""
    asked = [p.strip() for p in str(text).split("+")]
    if "H" in asked:
        raise IceTrialError(MSG_HOLD)
    if not asked or len(set(asked)) != len(asked) or not set(asked) <= set(PARTS) or len(set(asked) & set(SUPPLY_PARTS)) > 1:
        raise IceTrialError(f"{NAME} 설정은 {', '.join(PARTS)} 중에서 고르고, {', '.join(SUPPLY_PARTS)}는 하나만 쓸 수 있습니다: {text!r}")
    return tuple(p for p in PARTS if p in asked)


def parts(state) -> tuple[str, ...]:
    d = getattr(state, "m5b_ice_trial", None)
    return tuple(d["parts"]) if d else ()


def counts_all_in_flight(state) -> bool:
    return "I5" in parts(state)


def inbound_level(state) -> int:
    """0 off, 1 trade routes ask by the week of landing, 2 the refill orders as well."""
    p = parts(state)
    return 2 if "I" in p else 1 if "IR" in p else 0


def guards_building(state) -> bool:
    return "G" in parts(state)


def maybe_enable(state, requested: str | None, scenario_id: str) -> None:
    """Loader hook, last. ``requested`` None reads the environment flag (ignored where it does not apply); an explicit
    request that cannot be met is an error."""
    text = os.environ.get(ENV_FLAG, "") if requested is None else requested
    if not text:
        return
    why, chosen = "", ()
    try:
        chosen = parts_of(text)
    except IceTrialError as exc:
        why = str(exc)
    if not why and (scenario_id != SCENARIO_2035 or int(state.start_year) != START_YEAR):
        why = f"{NAME}은 2035 시나리오에서만 켤 수 있습니다(현재 {scenario_id or '?'})"
    if not why and any(getattr(state, n, None) for n in OTHER_BLOCKS):
        why = f"{NAME}은 다른 시험 설정과 함께 켤 수 없습니다"
    if why:
        if requested is not None:
            raise IceTrialError(why)
        log.warning("%s ignored: %s", ENV_FLAG, why)
        return
    state.m5b_ice_trial = {"version": RULES_VERSION, "scenario_id": SCENARIO_2035, "parts": list(chosen)}


# ------------------------------------------------------------------------------------------------ save, hash
def errors(state) -> list[str]:
    """Problems with the block (empty when OFF or sound)."""
    d = getattr(state, "m5b_ice_trial", None)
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
    except IceTrialError:
        return bad
    if int(state.start_year) != START_YEAR or any(getattr(state, n, None) for n in OTHER_BLOCKS):
        return [f"{NAME} 블록이 다른 시작 연도나 다른 시험 설정과 함께 들어 있습니다"]
    return []


def encode(state) -> dict:
    return copy.deepcopy(state.m5b_ice_trial)


def decode(raw: Any, state) -> dict:
    keep, state.m5b_ice_trial = state.m5b_ice_trial, copy.deepcopy(raw)
    try:
        errs = errors(state)
        d = state.m5b_ice_trial
    finally:
        state.m5b_ice_trial = keep
    if errs:
        raise IceTrialError("; ".join(errs))
    return d


def hash_update(h, state) -> None:
    h.update(b"m5b_ice_trial")
    h.update(json.dumps(state.m5b_ice_trial, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def session_kind(state) -> str:
    return f"{CONTEXT_KIND}:{'+'.join(parts(state))}"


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
            or not isinstance(inner.get("m5b_ice_trial"), dict) or any(inner.get(n) for n in OTHER_BLOCKS):
        raise SaveLoadError(f"{KIND_BAD} {NAME} 저장의 게임 상태가 형식 6 + 실험 블록이 아닙니다(손상)")
    if not isinstance(player, dict) or not _int(player.get("uid")) or not isinstance(player.get("code"), str):
        raise SaveLoadError(f"{KIND_BAD} {NAME} 저장의 조작국 기록이 없습니다(손상)")
    if ctx is None or not getattr(ctx, "opt_in", False) \
            or getattr(ctx, "kind", "") != f"{CONTEXT_KIND}:{'+'.join(map(str, inner['m5b_ice_trial'].get('parts') or ()))}":
        raise SaveLoadError(MSG_NEEDS_OPT_IN)
    if env.get("scenario_id") != SCENARIO_2035 or ctx.scenario_id != SCENARIO_2035 or env.get("geo_map_id") != ctx.geo_map_id:
        raise SaveLoadError(f"{KIND_BAD} 다른 시나리오나 지도의 {NAME} 저장입니다")
    return inner, player
