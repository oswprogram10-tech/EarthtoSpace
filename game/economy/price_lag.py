"""ETS-M4-STAGE3-PRICE-LAG-R1: stage 3 prices its orders at last week's prices, as an opt-in rule (OFF by default).

Basis: P0 Spec 1 §3.2 stage 3, input "the goods' previous prices" and ``desired_cost = sum(desired_qty_k * prev_price_k)``;
design 7.4 (2) shares a need among its goods by ``weight_i / currentPrice_i``. Stage 3 runs before stage 4 moves
``market_current_price`` into ``market_prev_price``, so at that moment last week's clearing price is
``market_current_price`` and ``market_prev_price`` is the price of the week before it. Without this rule the buildings'
and the residents' orders (the cash set aside, the cut to the cash, the choice between substitutes) use the older one;
construction orders and the AI already read last week's.

ON, rule version 1: ``order_prices`` gives stage 3 last week's prices. Nothing else changes: the formulas, the 1.5x cash
buffer, the clearing price, payments, tariffs, refunds and settlement are the existing ones.

The rule belongs to the game, not to the machine: it is recorded in the state (``SimState.m4_price_lag``; an empty dict =
OFF: nothing computed, saved or hashed), the week never reads the environment, and a game started with it is saved only
inside its own envelope. It may run together with the basket basis rule (``game.population.basket_basis``), which has to be
asked for by its own switch; the envelope then says so. It is never combined with another test setting.
"""

from __future__ import annotations

import copy
import io
import json
import logging
import os
from typing import Any

import numpy as np

from game.population import basket_basis as _basket
from game.population.basket_basis import BASE_FORMAT, OTHER_BLOCKS, START_YEARS, _int

log = logging.getLogger(__name__)

ENV_FLAG = "ETS_M4_PRICE_LAG"
RULES_VERSION = 1

# Experimental save envelope (never a normal format number; normal saves are format 6, the basket basis alone 4701).
EXPERIMENT_SAVE_FORMAT = 4702
EXPERIMENT_TAG = "ets.experiment.m4.price_lag"
EXPERIMENT_VERSION = 1
CONTEXT_KIND = "m4_price_lag"
CONTEXT_KIND_WITH_BASKET = "m4_price_lag+m4_basket_basis"

MSG_NEEDS_OPT_IN = ("[시험 전용 저장] 주문 가격 시점 시험(M4)을 켠 게임의 저장입니다. 지금 게임은 같은 시험 설정이 아니거나 다른 시나리오입니다. "
                    f"{ENV_FLAG}=1 (충족률 기준 시험도 함께 켠 저장이면 {_basket.ENV_FLAG}=1 도) 로 시작한 같은 시나리오의 "
                    "게임에서 여세요")
MSG_PLAIN_BLOCK = ("[잘못된 저장] 주문 가격 시점 시험(M4)만 쓰는 표시(m4_price_lag)가 다른 저장에 들어 있습니다. 열지 않고 파일도 바꾸지 "
                   "않습니다")
MSG_OTHER_VERSION = ("[다른 판의 시험 저장] 이 게임과 판이 다른 주문 가격 시점 시험(M4) 저장입니다. 일반 저장은 영향이 없습니다. 열지 않고 "
                     "파일도 바꾸지 않습니다")
_BAD = "[잘못된 저장] 주문 가격 시점 시험(M4) 저장"


class PriceLagError(ValueError):
    """The rule cannot be switched on here, or its saved block is damaged."""


def is_on(state) -> bool:
    return bool(getattr(state, "m4_price_lag", None))


def order_prices(state) -> np.ndarray:
    """The price table stage 3 orders at (only valid before stage 4 of the same week moves the prices)."""
    return state.market_current_price if state.m4_price_lag else state.market_prev_price


def maybe_enable(state, requested: bool | None, scenario_id: str) -> None:
    """Loader hook, after the basket basis. ``requested`` None reads the flag; an explicit True refuses a wrong start."""
    if requested is not None and type(requested) is not bool:  # "false" and 0 must never switch the test on
        raise PriceLagError(f"price_lag는 True·False·None만 받습니다(받은 값 {requested!r})")
    want = os.environ.get(ENV_FLAG, "") == "1" if requested is None else requested
    if not want:
        return
    why = ""
    if START_YEARS.get(scenario_id) != int(state.start_year):
        why = f"주문 가격 시점 시험은 1836·1957·2035 시나리오에서만 켤 수 있습니다(현재 {scenario_id or '?'})"
    elif any(getattr(state, n, None) for n in OTHER_BLOCKS):
        why = "주문 가격 시점 시험은 충족률 기준 시험 말고는 다른 시험 설정과 함께 켤 수 없습니다"
    if why:
        if requested is not None:
            raise PriceLagError(why)
        log.warning("%s ignored: %s", ENV_FLAG, why)
        return
    state.m4_price_lag = {"version": RULES_VERSION, "scenario_id": scenario_id}


# ------------------------------------------------------------------------------------------------ save, hash
def errors(state) -> list[str]:
    """Problems with the block (empty when OFF or sound)."""
    d = getattr(state, "m4_price_lag", None)
    if not d:
        return []
    if not isinstance(d, dict) or set(d) != {"version", "scenario_id"} or not _int(d["version"]) \
            or d["version"] != RULES_VERSION or not isinstance(d["scenario_id"], str) \
            or START_YEARS.get(d["scenario_id"]) != int(state.start_year):
        return ["주문 가격 시점 시험 블록의 판/시나리오 표시가 맞지 않습니다"]
    if any(getattr(state, n, None) for n in OTHER_BLOCKS):
        return ["주문 가격 시점 시험 블록이 다른 시험 설정과 함께 들어 있습니다"]
    return []


def encode(state) -> dict:
    return copy.deepcopy(state.m4_price_lag)


def decode(raw: Any, state) -> dict:
    keep, state.m4_price_lag = state.m4_price_lag, copy.deepcopy(raw)
    try:
        errs = errors(state)
        d = state.m4_price_lag
    finally:
        state.m4_price_lag = keep
    if errs:
        raise PriceLagError("; ".join(errs))
    return d


def hash_update(h, state) -> None:
    h.update(b"m4_price_lag")
    h.update(json.dumps(state.m4_price_lag, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def context_kind(state) -> str:
    return CONTEXT_KIND_WITH_BASKET if _basket.is_on(state) else CONTEXT_KIND


def raw_marks_envelope(raw: bytes) -> bool:
    """True if any top-level envelope marker in the raw save bytes carries this test's value (never raises)."""
    import msgpack

    try:
        up = msgpack.Unpacker(io.BytesIO(raw), raw=False)
        for _ in range(up.read_map_header()):
            key = up.unpack()
            if key not in ("__experiment__", "__save_format__"):
                up.skip()
                continue
            val = up.unpack()
            if val == EXPERIMENT_TAG if key == "__experiment__" else _int(val) and val == EXPERIMENT_SAVE_FORMAT:
                return True
    except Exception:
        return False
    return False


def strict_unpack(raw: bytes) -> dict:
    """Decode a save of this test refusing any map with a repeated key (else equal to the normal decode)."""
    import msgpack
    from game.core.persistence import SaveLoadError
    from game.economy.power_rules import _no_repeated_keys, _RepeatedKey

    try:
        return msgpack.unpackb(raw, raw=False, object_pairs_hook=_no_repeated_keys)
    except _RepeatedKey as exc:
        raise SaveLoadError(f"{_BAD}에 같은 키({exc.args[0]!r})가 두 번 이상 있습니다(손상)") from None
    except Exception as exc:
        raise SaveLoadError(f"{_BAD} 데이터를 해독할 수 없습니다(손상)") from exc


def is_payload(payload: Any) -> bool:
    return isinstance(payload, dict) and (payload.get("__experiment__") == EXPERIMENT_TAG
                                          or payload.get("__save_format__") == EXPERIMENT_SAVE_FORMAT)


def wrap(core, inner: dict) -> dict:
    from game.core.persistence import SaveLoadError

    st = core.state
    bad = errors(st) + _basket.errors(st)
    if not is_on(st) or bad:
        raise SaveLoadError(bad[0] if bad else "주문 가격 시점 시험 저장은 시험을 켠 게임에서만 쓸 수 있습니다")
    p = int(getattr(core, "player_country_id", -1))
    if not (0 <= p < int(st.country_id.shape[0])):
        raise SaveLoadError("조작국이 정해지지 않아 주문 가격 시점 시험 저장을 쓸 수 없습니다")
    return {"__save_format__": EXPERIMENT_SAVE_FORMAT, "__experiment__": EXPERIMENT_TAG,
            "__experiment_version__": EXPERIMENT_VERSION, "base_format": BASE_FORMAT,
            "with_basket_basis": _basket.is_on(st),
            "scenario_id": st.m4_price_lag["scenario_id"], "geo_map_id": str(st.geo_map_id),
            "player": {"uid": int(st.country_uid[p]), "code": str(st.country_idx_to_code[p])},
            "state": inner}


def unwrap(env: dict, ctx) -> tuple[dict, dict]:
    """Check an envelope against the running session's context: (inner payload, player record)."""
    from game.core.persistence import SaveLoadError

    if env.get("__experiment__") != EXPERIMENT_TAG or not _int(env.get("__save_format__")) \
            or env.get("__save_format__") != EXPERIMENT_SAVE_FORMAT:
        raise SaveLoadError(f"{_BAD}의 표식과 저장 형식 번호가 서로 맞지 않습니다")
    inner, player, sid, both = env.get("state"), env.get("player"), env.get("scenario_id"), env.get("with_basket_basis")
    block = inner.get("m4_price_lag") if isinstance(inner, dict) else None
    versions = [(env.get("__experiment_version__"), EXPERIMENT_VERSION), (env.get("base_format"), BASE_FORMAT)]
    if isinstance(block, dict):
        versions.append((block.get("version"), RULES_VERSION))
    if any(not _int(v) for v, _want in versions) or not isinstance(both, bool):
        raise SaveLoadError(f"{_BAD}의 판 번호나 시험 표시가 손상되었습니다")
    if any(v != want for v, want in versions):
        raise SaveLoadError(MSG_OTHER_VERSION)
    if ctx is None or not getattr(ctx, "opt_in", False) or ctx.scenario_id != sid \
            or getattr(ctx, "kind", "") != (CONTEXT_KIND_WITH_BASKET if both else CONTEXT_KIND):
        raise SaveLoadError(MSG_NEEDS_OPT_IN)
    if env.get("geo_map_id") != ctx.geo_map_id:
        raise SaveLoadError(f"{_BAD}의 지도가 지금 게임과 다릅니다")
    if not isinstance(block, dict) or block.get("scenario_id") != sid or not _int(inner.get("__save_format__")) \
            or inner.get("__save_format__") != BASE_FORMAT or any(inner.get(n) for n in OTHER_BLOCKS) \
            or ("m4_basket_basis" in inner) != both or (both and not inner["m4_basket_basis"]):
        raise SaveLoadError(f"{_BAD}의 게임 상태가 형식 6 + 시험 블록이 아닙니다(손상)")
    if not isinstance(player, dict) or not _int(player.get("uid")) or not isinstance(player.get("code"), str):
        raise SaveLoadError(f"{_BAD}의 조작국 기록이 없습니다(손상)")
    return inner, player
