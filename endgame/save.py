"""The save of a game that carries the 2100 settlement record (ETS-M5C-ENDGAME-2100-A).

    {"__save_format__": 5302, "__experiment__": "ets.experiment.m5c.endgame_2100", "__experiment_version__": 1,
     "inner": <the exact msgpack bytes the same game writes without the record>, "inner_sha256": ..., "record": ...,
     "record_sha256": ...}

Wrapping the finished bytes keeps every other save rule as it is: a normal save stays format 6 inside, and another test's
envelope stays that envelope, opened by its own rules. The number 5302 is above every normal format, so older versions
refuse the file instead of dropping the record; a session without the record refuses it too.
"""

from __future__ import annotations

import hashlib

import msgpack

from endgame.settlement import EndgameLedger, EndgameRecordError, digest, from_payload, to_payload
from game.core.experiment_save import ENDGAME_SAVE_FORMAT, ENDGAME_TAG
from game.core.persistence import SaveLoadError

VERSION = 1
_KEYS = {"__save_format__", "__experiment__", "__experiment_version__", "inner", "inner_sha256", "record", "record_sha256"}

MSG_NEEDS_SWITCH = ("2100 결산 기록이 들어 있는 저장입니다. 2100 결산(EARTHTOSPACE_ENDGAME_SETTLEMENT=1)을 켠 게임에서만 열 수 "
                    "있습니다(현재 게임과 파일은 그대로)")
MSG_DAMAGED = "2100 결산 기록이 손상되었거나 이 게임의 것이 아닙니다"


def wrap(led: EndgameLedger, inner: bytes) -> bytes:
    return msgpack.packb({
        "__save_format__": ENDGAME_SAVE_FORMAT, "__experiment__": ENDGAME_TAG, "__experiment_version__": VERSION,
        "inner": inner, "inner_sha256": hashlib.sha256(inner).hexdigest(),
        "record": to_payload(led), "record_sha256": digest(led)}, use_bin_type=True)


def _no_repeated_keys(pairs):
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("repeated key")
    return out


def unwrap(raw: bytes, experiment) -> tuple[bytes, list]:
    """(the inner save bytes, the stored record) of a marked file; SaveLoadError if this session may not open it."""
    if not getattr(experiment, "endgame", False):
        raise SaveLoadError(MSG_NEEDS_SWITCH)
    try:
        env = msgpack.unpackb(raw, raw=False, object_pairs_hook=_no_repeated_keys)
    except Exception as exc:
        raise SaveLoadError(f"{MSG_DAMAGED} (봉투를 읽을 수 없음)") from exc
    if set(env) != _KEYS or env["__save_format__"] != ENDGAME_SAVE_FORMAT or env["__experiment__"] != ENDGAME_TAG:
        raise SaveLoadError(f"{MSG_DAMAGED} (봉투 항목)")
    if env["__experiment_version__"] != VERSION:
        raise SaveLoadError(f"지원하지 않는 2100 결산 기록 판입니다({env['__experiment_version__']!r})")
    inner, record = env["inner"], env["record"]
    if not isinstance(inner, bytes) or hashlib.sha256(inner).hexdigest() != env["inner_sha256"]:
        raise SaveLoadError(f"{MSG_DAMAGED} (게임 상태 지문)")
    if not isinstance(record, list) or \
            hashlib.sha256(msgpack.packb(record, use_bin_type=True)).hexdigest() != env["record_sha256"]:
        raise SaveLoadError(f"{MSG_DAMAGED} (결산 기록 지문)")
    return inner, record


def restore(record: list, st) -> EndgameLedger:
    try:
        return from_payload(record, st)
    except EndgameRecordError as exc:
        raise SaveLoadError(f"{MSG_DAMAGED}: {exc}") from exc
