"""ETS-M5B-POWER-RULES-R1: the 2035 electricity fixes as an opt-in rule set (OFF by default).

OFF unless a 2035 game is started with ``m5b_power=True`` (``SimulationCore.load_scenario``) or with
``ETS_M5B_POWER_RULES=1`` read at scenario load. When OFF, ``SimState.m5b_power`` is an empty dict: nothing is computed,
saved or hashed, and every game and normal save runs exactly the rules it had before. ON, rule version 1:

1. A space base's power or heat-rejection plant may pay this week's price from its own cash beyond the coming wages and
   tax, so a price jump alone no longer leaves a reactor short of fuel beside a full store (``market._top_up_reserved_cash``).
2. The weekly electricity demand of a region is its facilities' need plus the residents' order. The market step used to
   replace the first by the second, which hid shortages from the screen, the AI and the independence rule.

The rule set belongs to the game, not to the machine: it is recorded in the state, the week reads only that record (never
the environment), and a game started with it is saved only inside its own envelope (``EXPERIMENT_SAVE_FORMAT``), which
older versions and every session without the rules refuse. A normal save never changes rules when it is opened, with or
without the flag. Like the other test settings it is never combined with one of them; the regional colony law
(``ETS_M5C_REGIONAL_AUTONOMY``) is not such a setting (it lives in a command and the regional law table) and works with it.
"""

from __future__ import annotations

import copy
import io
import json
import logging
import os
from typing import Any

import numpy as np

log = logging.getLogger(__name__)

ENV_FLAG = "ETS_M5B_POWER_RULES"
SCENARIO_2035 = "scenario_2035"
START_YEAR = 2035
RULES_VERSION = 1

# Experimental save envelope (never a normal format number; normal saves are format 6).
EXPERIMENT_SAVE_FORMAT = 5202
EXPERIMENT_TAG = "ets.experiment.m5b.power_rules"
EXPERIMENT_VERSION = 1
BASE_FORMAT = 6
CONTEXT_KIND = "m5b_power"
OTHER_BLOCKS = ("pol21", "m43_farm", "m44_treaty", "m45_relief", "m5a_journal", "m5b_settlement", "m46_resources")

MSG_NEEDS_OPT_IN = (f"전력 규칙 시험(M5-B) 저장입니다. 이 규칙을 켜고({ENV_FLAG}=1) 시작한 2035 게임에서만 열 수 있습니다"
                    "(현재 게임은 그대로)")
MSG_PLAIN_BLOCK = "전력 규칙 시험(M5-B) 블록이 다른 저장 형식에 들어 있습니다. 열지 않고 파일도 바꾸지 않습니다"


class PowerRulesError(ValueError):
    """The rule set cannot be switched on here, or its saved block is damaged."""


def _int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def is_on(state) -> bool:
    return bool(getattr(state, "m5b_power", None))


def env_requested() -> bool:
    return os.environ.get(ENV_FLAG, "") == "1"


def maybe_enable(state, requested: bool | None, scenario_id: str) -> None:
    """Loader hook. ``requested`` None reads the environment flag; an explicit True refuses a wrong scenario."""
    want = env_requested() if requested is None else bool(requested)
    if not want:
        return
    why = ""
    if scenario_id != SCENARIO_2035 or int(state.start_year) != START_YEAR:
        why = f"전력 규칙 시험은 2035 시나리오에서만 켤 수 있습니다(현재 {scenario_id or '?'})"
    elif any(getattr(state, n, None) for n in OTHER_BLOCKS):
        why = "전력 규칙 시험은 다른 시험 설정과 함께 켤 수 없습니다"
    if why:
        if requested is not None:
            raise PowerRulesError(why)
        log.warning("%s ignored: %s", ENV_FLAG, why)
        return
    enable(state)


def enable(state) -> None:
    state.m5b_power = {"version": RULES_VERSION, "scenario_id": SCENARIO_2035}


# ------------------------------------------------------------------------------------------------ save, hash
def errors(state) -> list[str]:
    """Problems with the block (empty when OFF or sound)."""
    d = getattr(state, "m5b_power", None)
    if not d:
        return []
    if not isinstance(d, dict) or set(d) != {"version", "scenario_id"} or not _int(d["version"]) \
            or d["version"] != RULES_VERSION or d["scenario_id"] != SCENARIO_2035:
        return ["전력 규칙 시험 블록의 판/시나리오 표시가 맞지 않습니다"]
    if int(state.start_year) != START_YEAR:
        return [f"전력 규칙 시험 블록이 든 게임의 시작 연도({state.start_year!r})가 {START_YEAR}이 아닙니다"]
    if any(getattr(state, n, None) for n in OTHER_BLOCKS):
        return ["전력 규칙 시험 블록이 다른 시험 설정과 함께 들어 있습니다"]
    return []


def encode(state) -> dict:
    return copy.deepcopy(state.m5b_power)


def decode(raw: Any, state) -> dict:
    if not isinstance(raw, dict):
        raise PowerRulesError("전력 규칙 시험 블록이 사전이 아닙니다")
    keep, state.m5b_power = state.m5b_power, copy.deepcopy(raw)
    try:
        errs = errors(state)
        d = state.m5b_power
    finally:
        state.m5b_power = keep
    if errs:
        raise PowerRulesError("; ".join(errs))
    return d


def hash_update(h, state) -> None:
    h.update(b"m5b_power")
    h.update(json.dumps(state.m5b_power, sort_keys=True, separators=(",", ":")).encode("utf-8"))


_MARKER_KEYS = ("__experiment__", "__save_format__")


def raw_marks_envelope(raw: bytes) -> bool:
    """True if any top-level envelope marker in the raw save bytes carries this test's value (never raises)."""
    import msgpack

    try:
        up = msgpack.Unpacker(io.BytesIO(raw), raw=False)
        for _ in range(up.read_map_header()):
            key = up.unpack()
            if isinstance(key, str) and key in _MARKER_KEYS:
                val = up.unpack()
                if (key == "__experiment__" and val == EXPERIMENT_TAG) \
                        or (key == "__save_format__" and _int(val) and val == EXPERIMENT_SAVE_FORMAT):
                    return True
            else:
                up.skip()
    except Exception:
        return False
    return False


class _RepeatedKey(Exception):
    pass


def _no_repeated_keys(pairs: list) -> dict:
    out = dict(pairs)
    if len(out) != len(pairs):  # dict() would keep one value per key and silently drop the others
        seen: set = set()
        raise _RepeatedKey(next(k for k, _v in pairs if k in seen or seen.add(k)))
    return out


def strict_unpack(raw: bytes) -> dict:
    """Decode a power-rules save refusing any map with a repeated key (else equal to the normal decode)."""
    import msgpack
    from game.core.persistence import SaveLoadError

    try:
        return msgpack.unpackb(raw, raw=False, object_pairs_hook=_no_repeated_keys)
    except _RepeatedKey as exc:
        raise SaveLoadError(f"전력 규칙 시험 저장에 같은 키({exc.args[0]!r})가 두 번 이상 있습니다(손상). "
                            "열지 않고 파일도 바꾸지 않습니다") from None
    except Exception as exc:
        raise SaveLoadError("전력 규칙 시험 저장 데이터를 해독할 수 없습니다(손상)") from exc


def is_payload(payload: Any) -> bool:
    return isinstance(payload, dict) and (payload.get("__experiment__") == EXPERIMENT_TAG
                                          or payload.get("__save_format__") == EXPERIMENT_SAVE_FORMAT)


def wrap(core, inner: dict) -> dict:
    from game.core.persistence import SaveLoadError

    st = core.state
    bad = errors(st)
    if not is_on(st) or bad:
        raise SaveLoadError(bad[0] if bad else "전력 규칙 시험 저장은 규칙을 켠 2035 게임에서만 쓸 수 있습니다")
    p = int(getattr(core, "player_country_id", -1))
    if not (0 <= p < int(st.country_id.shape[0])):
        raise SaveLoadError("조작국이 정해지지 않아 전력 규칙 시험 저장을 쓸 수 없습니다")
    return {"__save_format__": EXPERIMENT_SAVE_FORMAT, "__experiment__": EXPERIMENT_TAG,
            "__experiment_version__": EXPERIMENT_VERSION, "base_format": BASE_FORMAT,
            "scenario_id": SCENARIO_2035, "geo_map_id": str(st.geo_map_id),
            "player": {"uid": int(st.country_uid[p]), "code": str(st.country_idx_to_code[p])},
            "state": inner}


def unwrap(env: dict, ctx) -> tuple[dict, dict]:
    """Check an envelope against the running session's context: (inner payload, player record)."""
    from game.core.persistence import SaveLoadError

    if ctx is None or not getattr(ctx, "opt_in", False) or getattr(ctx, "kind", "") != CONTEXT_KIND:
        raise SaveLoadError(MSG_NEEDS_OPT_IN)
    if env.get("__experiment__") != EXPERIMENT_TAG or not _int(env.get("__save_format__")) \
            or env.get("__save_format__") != EXPERIMENT_SAVE_FORMAT:
        raise SaveLoadError("알 수 없는 전력 규칙 시험 저장 형식입니다")
    if not _int(env.get("__experiment_version__")) or env.get("__experiment_version__") != EXPERIMENT_VERSION \
            or not _int(env.get("base_format")) or env.get("base_format") != BASE_FORMAT:
        raise SaveLoadError("지원하지 않는 전력 규칙 시험 저장 판입니다")
    if env.get("scenario_id") != SCENARIO_2035 or ctx.scenario_id != SCENARIO_2035:
        raise SaveLoadError(f"다른 시나리오의 전력 규칙 시험 저장입니다({env.get('scenario_id')!r})")
    if env.get("geo_map_id") != ctx.geo_map_id:
        raise SaveLoadError("다른 지도의 전력 규칙 시험 저장입니다")
    inner, player = env.get("state"), env.get("player")
    if not isinstance(inner, dict) or not _int(inner.get("__save_format__")) \
            or inner.get("__save_format__") != BASE_FORMAT or not inner.get("m5b_power") \
            or any(inner.get(n) for n in OTHER_BLOCKS):
        raise SaveLoadError("전력 규칙 시험 저장의 게임 상태가 형식 6 + 시험 블록이 아닙니다(손상)")
    if not isinstance(player, dict) or not _int(player.get("uid")) or not isinstance(player.get("code"), str):
        raise SaveLoadError("전력 규칙 시험 저장의 조작국 기록이 없습니다(손상)")
    return inner, player


def resolve_player(state, player: dict) -> int:
    from game.core.persistence import SaveLoadError

    rows = np.nonzero(np.asarray(state.country_uid, dtype=np.int64) == int(player["uid"]))[0].tolist()
    if len(rows) != 1 or str(state.country_idx_to_code[int(rows[0])]) != player["code"]:
        raise SaveLoadError(f"전력 규칙 시험 저장의 조작국 UID {player['uid']}를 상태에서 찾을 수 없습니다")
    return int(rows[0])
