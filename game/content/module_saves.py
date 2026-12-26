"""The save of a game that has content modules on (ETS-20-E01).

    {"__save_format__": 9001, "__experiment__": "ets.modules", "__experiment_version__": 1, "base_format": 6,
     "modules": {"economy.cooperative": 2}, "player": {"uid": 3, "code": "BEL"} or None, "state": <the normal format-6 save>}

Inside is a complete normal save plus the block of records. 1.0 and every window without the modules refuse the file as a whole
(9001 is above every normal format) instead of opening the game without them. A game with no module on is written as the normal
format-6 save it always was.

Opening one: every module named must be in the running set, in the same or a newer version; an older record is brought up to date
step by step in memory (the file is never rewritten), a newer one is refused. Nothing is guessed and nothing is dropped.
"""

from __future__ import annotations

import copy
from typing import Any

import numpy as np

from game.core.errors import SaveLoadError
from game.kernel.errors import RecordError
from game.kernel.migrate import migrate
from game.kernel.modules import ModuleSet
from game.kernel.records import record_errors
from game.kernel.saves import RepeatedKey, top_level_marks, unpack_strict

SAVE_FORMAT, TAG, VERSION, BASE_FORMAT = 9001, "ets.modules", 1, 6
CONTEXT_KIND, FIELD = "modules", "module_blocks"
_KEYS = {"__save_format__", "__experiment__", "__experiment_version__", "base_format", "modules", "player", "state"}
MSG_PLAIN_BLOCK = "추가 모듈의 기록이 일반 저장 안에 그대로 들어 있습니다(손상). 열지 않고 파일도 바꾸지 않습니다"
_DAMAGED = "추가 모듈 저장의 항목이 맞지 않습니다(손상)"


def is_payload(payload: Any) -> bool:
    return isinstance(payload, dict) and (payload.get("__experiment__") == TAG or payload.get("__save_format__") == SAVE_FORMAT)


def raw_marks_envelope(raw: bytes) -> bool:
    return any(v == (TAG if k == "__experiment__" else SAVE_FORMAT)
               for k, v in top_level_marks(raw, ("__experiment__", "__save_format__")))


def strict_unpack(raw: bytes) -> dict:
    try:
        return unpack_strict(raw)
    except RepeatedKey as exc:
        raise SaveLoadError(f"추가 모듈 저장에 같은 키({exc.args[0]!r})가 두 번 이상 있습니다(손상)") from None
    except Exception as exc:  # noqa: BLE001 - any other damage of the bytes
        raise SaveLoadError("추가 모듈 저장 데이터를 해독할 수 없습니다(손상)") from exc


def wrap(core: Any, inner: dict) -> dict:
    st, p = core.state, int(core.player_country_id)
    player = {"uid": int(st.country_uid[p]), "code": str(st.country_idx_to_code[p])} if 0 <= p < st.country_id.shape[0] else None
    return {"__save_format__": SAVE_FORMAT, "__experiment__": TAG, "__experiment_version__": VERSION, "base_format": BASE_FORMAT,
            "modules": {mid: int(rec["version"]) for mid, rec in sorted(getattr(st, FIELD).items())}, "player": player, "state": inner}


def _up_to_date(records: dict, modules: ModuleSet) -> dict:
    out = {}
    for mid, rec in records.items():
        spec = modules[mid]
        data = migrate(rec["data"], rec["version"], spec.version, spec.migrations, f"모듈 {mid}")
        out[mid] = {**copy.deepcopy(rec), "version": spec.version, "data": data}
    return out


def unwrap(env: dict, ctx: Any) -> tuple[dict, dict | None]:
    if set(env) != _KEYS or type(env["__save_format__"]) is not int or env["__save_format__"] != SAVE_FORMAT \
            or env["__experiment__"] != TAG or type(env["base_format"]) is not int or env["base_format"] != BASE_FORMAT:
        raise SaveLoadError(_DAMAGED)
    if type(env["__experiment_version__"]) is not int or env["__experiment_version__"] != VERSION:
        raise SaveLoadError("지원하지 않는 추가 모듈 저장 판입니다")
    listed, inner, player = env["modules"], env["state"], env["player"]
    if type(listed) is not dict or not listed or type(inner) is not dict or type(inner.get("__save_format__")) is not int \
            or inner["__save_format__"] != BASE_FORMAT:
        raise SaveLoadError(_DAMAGED)
    if player is not None and (type(player) is not dict or set(player) != {"uid", "code"} or type(player["uid"]) is not int
                               or type(player["code"]) is not str):
        raise SaveLoadError("추가 모듈 저장의 조작국 기록이 맞지 않습니다(손상)")
    records = inner.get(FIELD)
    if errs := record_errors(records):
        raise SaveLoadError("추가 모듈 저장의 기록이 손상되었습니다: " + "; ".join(errs[:3]))
    if type(records) is not dict or {m: r["version"] for m, r in records.items()} != listed:
        raise SaveLoadError("추가 모듈 저장의 모듈 목록과 기록이 다릅니다(손상)")
    modules = getattr(ctx, "modules", None)
    missing = sorted(m for m in listed if modules is None or m not in modules)
    if missing:
        raise SaveLoadError(f"이 저장에는 지금 창에 없는 추가 모듈이 들어 있습니다: {', '.join(missing)}. "
                            "그 모듈을 켠 게임에서만 열 수 있습니다(현재 게임과 파일은 그대로)")
    try:
        records = _up_to_date(records, modules)
    except RecordError as exc:
        raise SaveLoadError(f"{exc} (현재 게임과 파일은 그대로)") from exc
    return {**inner, FIELD: records}, player


def resolve_player(state: Any, player: dict) -> int:
    rows = np.flatnonzero(np.asarray(state.country_uid, dtype=np.int64) == player["uid"])
    if rows.size != 1 or str(state.country_idx_to_code[int(rows[0])]) != player["code"]:
        raise SaveLoadError(f"추가 모듈 저장의 조작국 UID {player['uid']}를 상태에서 찾을 수 없습니다")
    return int(rows[0])
