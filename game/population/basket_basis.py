"""ETS-M4-CONSUMPTION-PRICE-BASIS-R1: basket fulfilment on one price basis, as an opt-in rule (OFF by default).

Basis: P0 Spec 1 §3.2 stage 8, "wealth and standardOfLiving are updated from the satisfaction of the goods actually
taken in". The week orders a basket worth ``pop_basket_target_cost`` at the order prices (``market_prev_price`` as stage 3
sees it). Stage 4 then moves the prices and the residents pay the new ones. Without this rule the week's payment (new
prices, tariff included) is divided by the target (order prices), so a price fall reads as unmet need although every
ordered good arrived, and a price rise hides goods that did not arrive.

ON, rule version 1: fulfilment = value of the goods received at the order prices / the same target. Orders, item weights,
prices, payments, tariffs, wages, public transfers and the target itself are unchanged. The target stays the full basket,
not the order cut to the residents' cash, so a real lack of money still lowers fulfilment exactly as far as it cut goods.

The rule belongs to the game, not to the machine: it is recorded in the state (``SimState.m4_basket_basis``; an empty dict
= OFF: nothing computed, saved or hashed), the week never reads the environment, and a game started with it is saved only
inside its own envelope. It is never combined with another test setting (the regional colony law is not one).
"""

from __future__ import annotations

import copy
import io
import json
import logging
import os
from typing import Any

import numpy as np
from numba import njit, prange

from game.core.constants import GOOD_COUNT, LOCAL_GOOD_OFFSET, MARKET_GOOD_COUNT

log = logging.getLogger(__name__)

ENV_FLAG = "ETS_M4_BASKET_BASIS"
START_YEARS = {"scenario_1836": 1836, "scenario_1957": 1957, "scenario_2035": 2035}
RULES_VERSION = 1

# Experimental save envelope (never a normal format number; normal saves are format 6).
EXPERIMENT_SAVE_FORMAT = 4701
EXPERIMENT_TAG = "ets.experiment.m4.basket_basis"
EXPERIMENT_VERSION = 1
BASE_FORMAT = 6
CONTEXT_KIND = "m4_basket_basis"
OTHER_BLOCKS = ("pol21", "m43_farm", "m44_treaty", "m45_relief", "m5a_journal", "m5b_settlement", "m5b_power",
                "m46_resources")

MSG_NEEDS_OPT_IN = ("[시험 전용 저장] 생활수준 충족률 기준 시험(M4)을 켠 게임의 저장입니다. 지금 게임은 그 시험을 켜지 않았거나 다른 "
                    f"시나리오입니다. {ENV_FLAG}=1 로 시작한 같은 시나리오의 게임에서 여세요")
MSG_PLAIN_BLOCK = ("[잘못된 저장] 생활수준 충족률 기준 시험(M4)만 쓰는 표시(m4_basket_basis)가 다른 저장에 들어 있습니다. 열지 않고 "
                   "파일도 바꾸지 않습니다")
MSG_OTHER_VERSION = ("[다른 판의 시험 저장] 이 게임과 판이 다른 생활수준 충족률 기준 시험(M4) 저장입니다. 일반 저장은 영향이 없습니다. "
                     "열지 않고 파일도 바꾸지 않습니다")
_BAD = "[잘못된 저장] 생활수준 충족률 기준 시험(M4) 저장"


class BasketBasisError(ValueError):
    """The rule cannot be switched on here, or its saved block is damaged."""


def _int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def is_on(state) -> bool:
    return bool(getattr(state, "m4_basket_basis", None))


def maybe_enable(state, requested: bool | None, scenario_id: str) -> None:
    """Loader hook. ``requested`` None reads the environment flag; an explicit True refuses a wrong start."""
    if requested is not None and type(requested) is not bool:  # "false" and 0 must never switch the test on
        raise BasketBasisError(f"basket_basis는 True·False·None만 받습니다(받은 값 {requested!r})")
    want = os.environ.get(ENV_FLAG, "") == "1" if requested is None else requested
    if not want:
        return
    why = ""
    if START_YEARS.get(scenario_id) != int(state.start_year):
        why = f"생활수준 충족률 기준 시험은 1836·1957·2035 시나리오에서만 켤 수 있습니다(현재 {scenario_id or '?'})"
    elif any(getattr(state, n, None) for n in OTHER_BLOCKS):
        why = "생활수준 충족률 기준 시험은 다른 시험 설정과 함께 켤 수 없습니다"
    if why:
        if requested is not None:
            raise BasketBasisError(why)
        log.warning("%s ignored: %s", ENV_FLAG, why)
        return
    state.m4_basket_basis = {"version": RULES_VERSION, "scenario_id": scenario_id}


# ------------------------------------------------------------------------------------------------ the rule
@njit(fastmath=False, nogil=True, parallel=True, cache=True)
def _received_value(
    n_pops: int,
    pop_region_id: np.ndarray,
    pop_size: np.ndarray,
    pop_alloc_good_qty: np.ndarray,
    region_market_id: np.ndarray,
    region_local_goods: np.ndarray,
    order_price: np.ndarray,
    out: np.ndarray,
) -> None:
    """Value of the goods each pop received, at the prices its order was priced at (writes strictly to index p)."""
    for p in prange(n_pops):
        if pop_size[p] <= 0:
            continue
        r = pop_region_id[p]
        m = region_market_id[r]
        val = 0.0
        for g in range(GOOD_COUNT):
            q = pop_alloc_good_qty[p, g]
            if q <= 0.0:
                continue
            # the same price lookup as the order (baskets._compute_pop_orders_parallel)
            price = order_price[m, g] if g < MARKET_GOOD_COUNT else region_local_goods[r, g - LOCAL_GOOD_OFFSET, 2]
            if price <= 0.0:
                price = 1.0
            val += q * price
        out[p] = val


def received_value(state, order_price: np.ndarray) -> np.ndarray:
    """``order_price``: ``market_prev_price`` copied when stage 3 priced the orders (stage 4 overwrites it). Local goods
    keep the price stage 2 set for the whole consumption step, so they need no copy."""
    n = int(state.pop_id.shape[0])
    out = np.zeros(n, dtype=np.float64)
    _received_value(n, state.pop_region_id, state.pop_size, state.pop_alloc_good_qty, state.region_market_id,
                    state.region_local_goods, order_price, out)
    return out


# ------------------------------------------------------------------------------------------------ save, hash
def errors(state) -> list[str]:
    """Problems with the block (empty when OFF or sound)."""
    d = getattr(state, "m4_basket_basis", None)
    if not d:
        return []
    if not isinstance(d, dict) or set(d) != {"version", "scenario_id"} or not _int(d["version"]) \
            or d["version"] != RULES_VERSION or not isinstance(d["scenario_id"], str) \
            or START_YEARS.get(d["scenario_id"]) != int(state.start_year):
        return ["생활수준 충족률 기준 시험 블록의 판/시나리오 표시가 맞지 않습니다"]
    if any(getattr(state, n, None) for n in OTHER_BLOCKS):
        return ["생활수준 충족률 기준 시험 블록이 다른 시험 설정과 함께 들어 있습니다"]
    return []


def encode(state) -> dict:
    return copy.deepcopy(state.m4_basket_basis)


def decode(raw: Any, state) -> dict:
    keep, state.m4_basket_basis = state.m4_basket_basis, copy.deepcopy(raw)
    try:
        errs = errors(state)
        d = state.m4_basket_basis
    finally:
        state.m4_basket_basis = keep
    if errs:
        raise BasketBasisError("; ".join(errs))
    return d


def hash_update(h, state) -> None:
    h.update(b"m4_basket_basis")
    h.update(json.dumps(state.m4_basket_basis, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def raw_marks_envelope(raw: bytes) -> bool:
    """True if any top-level envelope marker in the raw save bytes carries this test's value (never raises)."""
    import msgpack

    try:
        up = msgpack.Unpacker(io.BytesIO(raw), raw=False)
        for _ in range(up.read_map_header()):
            key = up.unpack()
            if key == "__experiment__" and up.unpack() == EXPERIMENT_TAG:
                return True
            if key == "__save_format__":
                val = up.unpack()
                if _int(val) and val == EXPERIMENT_SAVE_FORMAT:
                    return True
            elif key != "__experiment__":
                up.skip()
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
    bad = errors(st)
    if not is_on(st) or bad:
        raise SaveLoadError(bad[0] if bad else "생활수준 충족률 기준 시험 저장은 시험을 켠 게임에서만 쓸 수 있습니다")
    p = int(getattr(core, "player_country_id", -1))
    if not (0 <= p < int(st.country_id.shape[0])):
        raise SaveLoadError("조작국이 정해지지 않아 생활수준 충족률 기준 시험 저장을 쓸 수 없습니다")
    return {"__save_format__": EXPERIMENT_SAVE_FORMAT, "__experiment__": EXPERIMENT_TAG,
            "__experiment_version__": EXPERIMENT_VERSION, "base_format": BASE_FORMAT,
            "scenario_id": st.m4_basket_basis["scenario_id"], "geo_map_id": str(st.geo_map_id),
            "player": {"uid": int(st.country_uid[p]), "code": str(st.country_idx_to_code[p])},
            "state": inner}


def unwrap(env: dict, ctx) -> tuple[dict, dict]:
    """Check an envelope against the running session's context: (inner payload, player record)."""
    from game.core.persistence import SaveLoadError

    if env.get("__experiment__") != EXPERIMENT_TAG or not _int(env.get("__save_format__")) \
            or env.get("__save_format__") != EXPERIMENT_SAVE_FORMAT:
        raise SaveLoadError(f"{_BAD}의 표식과 저장 형식 번호가 서로 맞지 않습니다")
    inner, player, sid = env.get("state"), env.get("player"), env.get("scenario_id")
    block = inner.get("m4_basket_basis") if isinstance(inner, dict) else None
    versions = [(env.get("__experiment_version__"), EXPERIMENT_VERSION), (env.get("base_format"), BASE_FORMAT)]
    if isinstance(block, dict):
        versions.append((block.get("version"), RULES_VERSION))
    if any(not _int(v) for v, _want in versions):
        raise SaveLoadError(f"{_BAD}의 판 번호가 손상되었습니다")
    if any(v != want for v, want in versions):
        raise SaveLoadError(MSG_OTHER_VERSION)
    if ctx is None or not getattr(ctx, "opt_in", False) or getattr(ctx, "kind", "") != CONTEXT_KIND \
            or ctx.scenario_id != sid:
        raise SaveLoadError(MSG_NEEDS_OPT_IN)
    if env.get("geo_map_id") != ctx.geo_map_id:
        raise SaveLoadError(f"{_BAD}의 지도가 지금 게임과 다릅니다")
    if not isinstance(block, dict) or block.get("scenario_id") != sid or not _int(inner.get("__save_format__")) \
            or inner.get("__save_format__") != BASE_FORMAT or any(inner.get(n) for n in OTHER_BLOCKS):
        raise SaveLoadError(f"{_BAD}의 게임 상태가 형식 6 + 시험 블록이 아닙니다(손상)")
    if not isinstance(player, dict) or not _int(player.get("uid")) or not isinstance(player.get("code"), str):
        raise SaveLoadError(f"{_BAD}의 조작국 기록이 없습니다(손상)")
    return inner, player


def resolve_player(state, player: dict) -> int:
    from game.core.persistence import SaveLoadError

    rows = np.nonzero(np.asarray(state.country_uid, dtype=np.int64) == int(player["uid"]))[0].tolist()
    if len(rows) != 1 or str(state.country_idx_to_code[int(rows[0])]) != player["code"]:
        raise SaveLoadError(f"{_BAD}의 조작국 UID {player['uid']}를 상태에서 찾을 수 없습니다")
    return int(rows[0])
