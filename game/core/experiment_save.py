"""ETS-M421BC-FIX P0: the experimental M4-2.1B/C save, kept apart from the normal save format.

A game with the experimental political runtime on (1836, explicit opt-in only) is never written as a normal
format-6 save: an older game version would read such a file, silently drop the political block and could write
it back without it. Instead it is written as an envelope

    {"__save_format__": EXPERIMENT_SAVE_FORMAT, "__experiment__": EXPERIMENT_TAG, "__experiment_version__": 1,
     "scenario_id": "scenario_1836", "geo_map_id": ..., "player": {"uid": <permanent country UID>, "code": "PRU"},
     "state": <the complete format-6 payload with its "pol21" block>}

that every existing loader refuses: its format number is higher than any normal format (the old check "newer
game version" rejects it before anything is decoded) and none of the required top-level fields of a normal save
is present.

Opening one requires an experimental context taken from the running session (``context_of``): the session must
itself be an opted-in 1836 isolated run of the same scenario and map. An OFF session, 1957, 2035 or M1 never
opens it, and the running session is not touched. The player country is restored by its permanent UID and code,
never by the row index of whatever the running session plays.

Normal saves (OFF) are written exactly as before, byte for byte. A normal format-6 file that carries a "pol21"
block (written by the first M4-2.1B/C candidate) is refused unchanged: it is not opened and not rewritten.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

EXPERIMENT_SAVE_FORMAT = 2101  # never a normal format number; any loader with SAVE_FORMAT_VERSION < 2101 refuses it
EXPERIMENT_TAG = "ets.experiment.pol21.m4_2_1bc"
EXPERIMENT_VERSION = 1
BASE_FORMAT = 6  # the inner payload is a complete normal format-6 payload plus its "pol21" block

MSG_NEEDS_OPT_IN = ("M4-2.1B/C 실험 정치 런타임 저장입니다. 이 실험을 명시적으로 켠 1836 격리 실행에서만 열 수 "
                    "있습니다(현재 게임은 그대로)")
MSG_LEGACY_V6 = ("이전 M4-2.1B/C 후보가 일반 형식 6으로 쓴 실험 저장입니다. 구버전이 정치 블록을 버리고 다시 쓸 수 "
                 "있는 형식이라 열지 않고 파일도 바꾸지 않습니다. 1836 격리 실행을 새로 시작하세요")


@dataclass(frozen=True)
class ExperimentContext:
    """What the running session allows: only an opted-in 1836 isolated run of the same scenario and map."""

    opt_in: bool
    scenario_id: str
    geo_map_id: str
    kind: str = "pol21"  # ETS-M43-C: "m43c_farm" for an opted-in farm-pilot session (opens only its own saves)


NO_CONTEXT = ExperimentContext(False, "", "")


def context_of(core) -> ExperimentContext:
    """The running session's experimental context (OFF sessions get NO_CONTEXT)."""
    st = getattr(core, "state", None)
    d = getattr(st, "pol21", None) if st is not None else None
    if not d:
        farm = getattr(st, "m43_farm", None) if st is not None else None
        if farm and str(farm.get("scenario_id", "")) == "scenario_1836":
            from game.economy.farm_pilot import CONTEXT_KIND

            return ExperimentContext(True, "scenario_1836", str(st.geo_map_id), CONTEXT_KIND)
        return NO_CONTEXT
    from game.politics.pol21 import SCENARIO_1836

    sid = str(d.get("scenario_id", ""))
    if sid != SCENARIO_1836:
        return NO_CONTEXT
    return ExperimentContext(True, sid, str(st.geo_map_id))


def is_experiment_payload(payload: Any) -> bool:
    return isinstance(payload, dict) and (EXPERIMENT_TAG == payload.get("__experiment__")
                                          or payload.get("__save_format__") == EXPERIMENT_SAVE_FORMAT
                                          or "__experiment__" in payload)


def encode(core, inner: dict) -> dict:
    """Wrap a format-6 payload of an opted-in session; refuses anything else."""
    from game.core.persistence import SaveLoadError
    from game.politics.pol21 import SCENARIO_1836

    st = core.state
    d = st.pol21
    if not d or str(d.get("scenario_id", "")) != SCENARIO_1836:
        raise SaveLoadError("실험 저장은 1836 격리 실행에서만 쓸 수 있습니다")
    p = int(getattr(core, "player_country_id", -1))
    n_c = int(st.country_id.shape[0])
    if not (0 <= p < n_c):
        raise SaveLoadError("조작국이 정해지지 않아 실험 저장을 쓸 수 없습니다")
    return {"__save_format__": EXPERIMENT_SAVE_FORMAT, "__experiment__": EXPERIMENT_TAG,
            "__experiment_version__": EXPERIMENT_VERSION, "base_format": BASE_FORMAT,
            "scenario_id": SCENARIO_1836, "geo_map_id": str(st.geo_map_id),
            "player": {"uid": int(st.country_uid[p]), "code": str(st.country_idx_to_code[p])},
            "state": inner}


def unwrap(env: dict, ctx: ExperimentContext | None) -> tuple[dict, dict]:
    """Check an experimental envelope against the running session: (inner payload, player record)."""
    from game.core.persistence import SaveLoadError
    from game.politics.pol21 import SCENARIO_1836

    if ctx is None or not ctx.opt_in or ctx.kind != "pol21":
        raise SaveLoadError(MSG_NEEDS_OPT_IN)
    if env.get("__experiment__") != EXPERIMENT_TAG or env.get("__save_format__") != EXPERIMENT_SAVE_FORMAT:
        raise SaveLoadError("알 수 없는 실험 저장 형식입니다")
    if env.get("__experiment_version__") != EXPERIMENT_VERSION or env.get("base_format") != BASE_FORMAT:
        raise SaveLoadError(f"지원하지 않는 실험 저장 판입니다({env.get('__experiment_version__')!r}/{env.get('base_format')!r})")
    sid = env.get("scenario_id")
    if sid != SCENARIO_1836 or sid != ctx.scenario_id:
        raise SaveLoadError(f"다른 시나리오의 실험 저장입니다(파일 {sid!r}, 현재 {ctx.scenario_id!r})")
    if env.get("geo_map_id") != ctx.geo_map_id:
        raise SaveLoadError(f"다른 지도의 실험 저장입니다(파일 {env.get('geo_map_id')!r}, 현재 {ctx.geo_map_id!r})")
    inner = env.get("state")
    player = env.get("player")
    if not isinstance(inner, dict) or inner.get("__save_format__") != BASE_FORMAT or not inner.get("pol21"):
        raise SaveLoadError("실험 저장의 게임 상태가 형식 6 + 정치 블록이 아닙니다(손상)")
    if not isinstance(player, dict) or not isinstance(player.get("uid"), int) or isinstance(player.get("uid"), bool) \
            or not isinstance(player.get("code"), str):
        raise SaveLoadError("실험 저장의 조작국 기록이 없습니다(손상)")
    return inner, player


def resolve_player(state, player: dict) -> int:
    """The player's row by permanent UID; the code must agree. Never a row index from the file or the session."""
    from game.core.persistence import SaveLoadError

    rows = np.nonzero(np.asarray(state.country_uid, dtype=np.int64) == int(player["uid"]))[0].tolist()
    if len(rows) != 1:
        raise SaveLoadError(f"실험 저장의 조작국 UID {player['uid']}를 상태에서 하나로 찾을 수 없습니다")
    c = int(rows[0])
    if str(state.country_idx_to_code[c]) != player["code"]:
        raise SaveLoadError(f"실험 저장의 조작국 UID {player['uid']}의 코드가 다릅니다"
                            f"({state.country_idx_to_code[c]} != {player['code']})")
    if str(state.pol21.get("scenario_id", "")) != "scenario_1836":
        raise SaveLoadError("실험 저장의 정치 블록 시나리오가 1836이 아닙니다")
    return c
