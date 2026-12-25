"""ETS-M5B-ROUTE-INTAKE-COMPARE-R1: two experimental supply rules, each on its own switch, to be compared (OFF by default).

``A``    paid stock laid in before the weeks in which nothing can land: raises a space region's own refill order to what will really
         be missing until the first landing after that pause (``economy.prestock``).
``B``    a load is sent only as large as what will fit in the week it really lands, by the refill orders and by the trade routes.
         This is part "I" of ETS-M5B-ICE-R2 (3e20e9d), its arithmetic taken over unchanged (``economy.inbound``), not a new rule.
``AB``   both.

ETS-M5B-ROUTE-INTAKE-R2 adds one more rule to be compared, alone and with B, never with A:

``P``    the money a facility sets aside for its orders is worked out from the latest price that is settled, the one of last week.
         The normal game uses the price of the week before that: ``market_prev_price`` is one settlement behind when the orders are
         made (economy.orders runs before economy.market moves the prices on). Nothing is foreseen: this week's price is not known
         yet. Same half on top, same limit by the facility's cash, same amounts, same settlement price.
``BP``   B and P.

ETS-M5B-ROUTE-BOARDING-R3 adds two orders of boarding to be compared, each with B only (``economy.boarding``):

``BS``   B, and cargo of the same class boards a crowded leg in the order it was sent.
``BR``   B, and cargo of the same class boards a crowded leg in the order it became ready for that leg.

Windows, travel time, leg capacity, stores, prices, freight, wages, laws, who may buy from whom, who goes first and what a source
keeps for itself are not changed by either. Nothing is given away: every load is bought from a real store and paid at departure.

ON only by an explicit choice when a 1836, 1957 or 2035 game is started: ``m5b_route_intake="A" | "B" | "AB"``
(``SimulationCore.load_scenario``) or ``ETS_M5B_ROUTE_INTAKE`` with one of these words, read once at scenario load. OFF, the block
``SimState.m5b_route_intake`` is an empty dict: nothing is computed, saved or hashed. The choice belongs to the game: it is recorded
in the state and a game with it is saved only in its own envelope (5208), which every other session refuses. Never combined with
another test setting."""

from __future__ import annotations

import copy
import io
import json
import logging
import os
from typing import Any

import numpy as np

from game.economy.power_rules import _int, _no_repeated_keys, _RepeatedKey

log = logging.getLogger(__name__)

ENV_FLAG = "ETS_M5B_ROUTE_INTAKE"
MODES = {"A": (True, False), "B": (False, True), "AB": (True, True)}
PRICE_MODES = {"P": (False, False), "BP": (False, True)}  # with "latest_price": True in the block, which no other block has
BOARDING = {"BS": "sent", "BR": "ready"}  # B with "boarding": that word in the block, which no other block has
WORDS = (*MODES, *PRICE_MODES, *BOARDING)
SCENARIOS = {"scenario_1836": 1836, "scenario_1957": 1957, "scenario_2035": 2035}
RULES_VERSION = 1

EXPERIMENT_SAVE_FORMAT = 5208  # never a normal format number (normal saves are format 6)
EXPERIMENT_TAG = "ets.experiment.m5b.route_intake"
EXPERIMENT_VERSION = 1
BASE_FORMAT = 6
CONTEXT_KIND = "m5b_route_intake"
OTHER_BLOCKS = ("pol21", "m43_farm", "m44_treaty", "m45_relief", "m5a_journal", "m5b_settlement", "m5b_power", "m5c_delivery",
                "m46_resources")

NAME = "운송·입고 계획 비교 시험(M5-B)"
MSG_NEEDS_OPT_IN = (f"[시험 전용 저장] {NAME}을 켠 게임의 저장입니다. 같은 시나리오를 같은 {ENV_FLAG} 값으로 시작한 게임에서 여세요")
MSG_PLAIN_BLOCK = (f"[잘못된 저장] {NAME}만 쓰는 표시가 다른 저장에 들어 있습니다. 열지 않고 파일도 바꾸지 않습니다")
MSG_BAD_MARK = (f"[잘못된 저장] {NAME} 표식과 저장 형식 번호가 서로 맞지 않습니다. 열지 않고 파일도 바꾸지 않습니다")


class RouteIntakeError(ValueError):
    """The rules cannot be switched on here, or their saved block is damaged."""


def is_on(state) -> bool:
    return bool(getattr(state, "m5b_route_intake", None))


def prestock_on(state) -> bool:
    return bool(state.m5b_route_intake and state.m5b_route_intake["prestock"])


def inbound_on(state) -> bool:
    return bool(state.m5b_route_intake and state.m5b_route_intake["inbound"])


def reserve_price(state) -> np.ndarray:
    """The prices the orders of this week set money aside with (economy.orders, before this week's settlement)."""
    d = state.m5b_route_intake
    return state.market_current_price if d and d.get("latest_price") else state.market_prev_price


def before_market(state):
    """Called just before the market stage: rule A raises the refill orders, rule B's outlook is what the market kernel gets."""
    from game.economy import inbound, inbound_fast, prestock

    if not prestock_on(state) and not inbound_on(state):
        return inbound.OFF
    ahead = inbound_fast.look_ahead(state)
    if prestock_on(state):
        prestock.raise_orders(state, prestock.plan(state, ahead))
    return ahead if inbound_on(state) else inbound.OFF


def mode_of(state) -> str:
    """"" when OFF, else the word the game was started with."""
    return mode_in(state.m5b_route_intake)


def mode_in(block: Any) -> str:
    """The word a saved block stands for ("" = none, or damaged)."""
    if not isinstance(block, dict) or type(block.get("prestock")) is not bool or type(block.get("inbound")) is not bool \
            or block.get("latest_price", True) is not True:
        return ""
    if "boarding" in block:
        plain_b = not block["prestock"] and block["inbound"] and "latest_price" not in block
        return next((m for m, v in BOARDING.items() if plain_b and v == block["boarding"]), "")
    modes = PRICE_MODES if "latest_price" in block else MODES
    return next((m for m, v in modes.items() if v == (block["prestock"], block["inbound"])), "")


def status_text(state) -> str:
    """The notice for the region panel; empty when OFF."""
    what = {"A": "닫힌 운송 창 앞 유료 선비축", "B": "도착할 때의 빈자리만큼만 발송",
            "AB": "닫힌 운송 창 앞 유료 선비축 + 도착할 때의 빈자리만큼만 발송", "P": "주문 예치금을 최신 확정 가격으로 계산",
            "BP": "도착할 때의 빈자리만큼만 발송 + 주문 예치금을 최신 확정 가격으로 계산",
            "BS": "도착할 때의 빈자리만큼만 발송 + 같은 급 화물은 보낸 순서로 탑승",
            "BR": "도착할 때의 빈자리만큼만 발송 + 같은 급 화물은 그 구간에 준비된 순서로 탑승"}.get(mode_of(state), "")
    return f"[시험] {what}" if what else ""


def maybe_enable(state, requested: str | None, scenario_id: str) -> None:
    """Loader hook. ``requested`` None reads the environment; an explicit choice that cannot be honoured is an error."""
    mode = os.environ.get(ENV_FLAG, "") if requested is None else requested
    if not mode:
        return
    why = ""
    if mode not in WORDS:
        why = f"{NAME}의 값은 {', '.join(WORDS)} 중 하나여야 합니다(현재 {mode!r})"
    elif SCENARIOS.get(scenario_id) != int(state.start_year):
        why = f"{NAME}은 1836·1957·2035 시나리오에서만 켤 수 있습니다(현재 {scenario_id or '?'})"
    elif any(getattr(state, n, None) for n in OTHER_BLOCKS):
        why = f"{NAME}은 다른 시험 설정과 함께 켤 수 없습니다"
    if why:
        if requested is not None:
            raise RouteIntakeError(why)
        log.warning("%s ignored: %s", ENV_FLAG, why)
        return
    prestock, inbound = (MODES | PRICE_MODES | dict.fromkeys(BOARDING, MODES["B"]))[mode]
    state.m5b_route_intake = {"version": RULES_VERSION, "scenario_id": scenario_id, "prestock": prestock, "inbound": inbound,
                              **({"latest_price": True} if mode in PRICE_MODES else {}),
                              **({"boarding": BOARDING[mode]} if mode in BOARDING else {})}


# ------------------------------------------------------------------------------------------------ save, hash
def errors(state) -> list[str]:
    """Problems with the block (empty when OFF or sound)."""
    d = getattr(state, "m5b_route_intake", None)
    if not d:
        return []
    if not isinstance(d, dict) or set(d) - {"latest_price", "boarding"} != {"version", "scenario_id", "prestock", "inbound"} \
            or not _int(d["version"]) or d["version"] != RULES_VERSION or not isinstance(d["scenario_id"], str) or not mode_in(d):
        return [f"{NAME} 블록의 판/규칙 표시가 맞지 않습니다"]
    if SCENARIOS.get(d["scenario_id"]) != int(state.start_year):
        return [f"{NAME} 블록의 시나리오({d['scenario_id']})와 게임의 시작 연도({state.start_year!r})가 맞지 않습니다"]
    if any(getattr(state, n, None) for n in OTHER_BLOCKS):
        return [f"{NAME} 블록이 다른 시험 설정과 함께 들어 있습니다"]
    return []


def encode(state) -> dict:
    return copy.deepcopy(state.m5b_route_intake)


def decode(raw: Any, state) -> dict:
    if not isinstance(raw, dict):
        raise RouteIntakeError(f"{NAME} 블록이 사전이 아닙니다")
    keep, state.m5b_route_intake = state.m5b_route_intake, copy.deepcopy(raw)
    try:
        bad, d = errors(state), state.m5b_route_intake
    finally:
        state.m5b_route_intake = keep
    if bad:
        raise RouteIntakeError("; ".join(bad))
    return d


def hash_update(h, state) -> None:
    h.update(b"m5b_route_intake")
    h.update(json.dumps(state.m5b_route_intake, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def raw_marks_envelope(raw: bytes) -> bool:
    """True if any top-level marker in the raw save bytes, a repeated one included, is this test's (never raises)."""
    import msgpack

    try:
        up = msgpack.Unpacker(io.BytesIO(raw), raw=False)
        for _ in range(up.read_map_header()):
            key = up.unpack()
            if key not in ("__experiment__", "__save_format__"):
                up.skip()
            elif up.unpack() in (EXPERIMENT_TAG, EXPERIMENT_SAVE_FORMAT):
                return True
    except Exception:  # noqa: BLE001 - whatever the bytes are, they are not this envelope
        return False
    return False


def strict_unpack(raw: bytes) -> dict:
    """Decode an envelope of this test refusing any map with a repeated key (else equal to the normal decode)."""
    import msgpack
    from game.core.persistence import SaveLoadError

    try:
        return msgpack.unpackb(raw, raw=False, object_pairs_hook=_no_repeated_keys)
    except _RepeatedKey as exc:
        raise SaveLoadError(f"[잘못된 저장] {NAME} 저장에 같은 키({exc.args[0]!r})가 두 번 이상 있습니다(손상)") from None
    except Exception as exc:
        raise SaveLoadError(f"[잘못된 저장] {NAME} 저장 데이터를 해독할 수 없습니다(손상)") from exc


def is_payload(payload: Any) -> bool:
    return isinstance(payload, dict) and (payload.get("__experiment__") == EXPERIMENT_TAG
                                          or payload.get("__save_format__") == EXPERIMENT_SAVE_FORMAT)


def context_kind(state) -> str:
    """A session opens only the saves of its own rules: the baseline, one rule and both rules never mix."""
    return f"{CONTEXT_KIND}:{mode_of(state)}"


def wrap(core, inner: dict) -> dict:
    from game.core.persistence import SaveLoadError

    st = core.state
    bad = errors(st)
    if not is_on(st) or bad:
        raise SaveLoadError(bad[0] if bad else f"{NAME} 저장은 규칙을 켠 게임에서만 쓸 수 있습니다")
    p = int(getattr(core, "player_country_id", -1))
    if not (0 <= p < int(st.country_id.shape[0])):
        raise SaveLoadError(f"조작국이 정해지지 않아 {NAME} 저장을 쓸 수 없습니다")
    return {"__save_format__": EXPERIMENT_SAVE_FORMAT, "__experiment__": EXPERIMENT_TAG,
            "__experiment_version__": EXPERIMENT_VERSION, "base_format": BASE_FORMAT,
            "scenario_id": st.m5b_route_intake["scenario_id"], "geo_map_id": str(st.geo_map_id),
            "player": {"uid": int(st.country_uid[p]), "code": str(st.country_idx_to_code[p])},
            "state": inner}


def unwrap(env: dict, ctx) -> tuple[dict, dict]:
    """Check an envelope against the running session's context: (inner payload, player record)."""
    from game.core.persistence import SaveLoadError

    if env.get("__experiment__") != EXPERIMENT_TAG or not _int(env.get("__save_format__")) \
            or env.get("__save_format__") != EXPERIMENT_SAVE_FORMAT:
        raise SaveLoadError(MSG_BAD_MARK)
    inner, player = env.get("state"), env.get("player")
    if any(not _int(env.get(k)) or env.get(k) != want for k, want in (("__experiment_version__", EXPERIMENT_VERSION),
                                                                      ("base_format", BASE_FORMAT))):
        raise SaveLoadError(f"[다른 판의 시험 저장] 이 게임과 판이 다른 {NAME} 저장입니다. 열지 않고 파일도 바꾸지 않습니다")
    block = inner.get("m5b_route_intake") if isinstance(inner, dict) else None
    if not isinstance(block, dict) or not _int(inner.get("__save_format__")) or inner.get("__save_format__") != BASE_FORMAT \
            or any(inner.get(n) for n in OTHER_BLOCKS) or block.get("scenario_id") != env.get("scenario_id"):
        raise SaveLoadError(f"[잘못된 저장] {NAME} 저장의 게임 상태가 형식 6 + 시험 블록이 아닙니다(손상)")
    if not isinstance(player, dict) or not _int(player.get("uid")) or not isinstance(player.get("code"), str):
        raise SaveLoadError(f"[잘못된 저장] {NAME} 저장의 조작국 기록이 없습니다(손상)")
    mode = mode_in(block) or "?"
    if ctx is None or not getattr(ctx, "opt_in", False) or getattr(ctx, "kind", "") != f"{CONTEXT_KIND}:{mode}" \
            or ctx.scenario_id != env.get("scenario_id") or ctx.geo_map_id != env.get("geo_map_id"):
        raise SaveLoadError(f"{MSG_NEEDS_OPT_IN} (이 저장: {env.get('scenario_id')}, {ENV_FLAG}={mode})")
    return inner, player


def resolve_player(state, player: dict) -> int:
    from game.core.persistence import SaveLoadError

    rows = np.nonzero(np.asarray(state.country_uid, dtype=np.int64) == int(player["uid"]))[0].tolist()
    if len(rows) != 1 or str(state.country_idx_to_code[int(rows[0])]) != player["code"]:
        raise SaveLoadError(f"[잘못된 저장] {NAME} 저장의 조작국 UID {player['uid']}를 상태에서 찾을 수 없습니다")
    return int(rows[0])
