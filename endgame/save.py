"""The save of a game that carries the 2100 settlement record (ETS-M5C-ENDGAME-2100-A).

    {"__save_format__": 5302, "__experiment__": "ets.experiment.m5c.endgame_2100", "__experiment_version__": 2,
     "inner": <the exact msgpack bytes the same game writes without the record>, "inner_sha256": ..., "record": ...,
     "record_sha256": ..., "pair_sha256": ...}

Wrapping the finished bytes keeps every other save rule as it is: a normal save stays format 6 inside, and another test's
envelope stays that envelope, opened by its own rules. The number 5302 is above every normal format, so older versions
refuse the file instead of dropping the record; a session without the record refuses it too.

The game and the record are one pair (version 2, R2):
- writing: only the record made from this very game is written (``settlement.is_pair``) and only if nothing the state still
  holds contradicts it (``settlement.evidence_error``). Otherwise nothing is written and an older file stays;
- the file: ``pair_sha256`` joins the two fingerprints, so an ``inner`` or a ``record`` taken from another save is refused;
- opening: the same evidence check again, against the game that was just restored.
The fingerprints are plain SHA-256 without a secret: they catch mix-ups and damage, not somebody who edits a sandbox save on
purpose and computes all of them anew.

Version 1 (the R1 review candidate, never released, default OFF) has no pair proof: it is refused, the file is left as it is.
Numbers of the format and of the version must be integers: True or 1.0 is not version 1.
"""

from __future__ import annotations

import hashlib

import msgpack

from endgame.settlement import (EndgameLedger, EndgameRecordError, digest, evidence_error, from_payload, is_pair, pair_with,
                                to_payload)
from game.core.experiment_save import ENDGAME_SAVE_FORMAT, ENDGAME_TAG
from game.core.persistence import SaveLoadError

VERSION = 2
_KEYS = {"__save_format__", "__experiment__", "__experiment_version__", "inner", "inner_sha256", "record", "record_sha256",
         "pair_sha256"}

MSG_NEEDS_SWITCH = ("2100 결산 기록이 들어 있는 저장입니다. 2100 결산(EARTHTOSPACE_ENDGAME_SETTLEMENT=1)을 켠 게임에서만 열 수 "
                    "있습니다(현재 게임과 파일은 그대로)")
MSG_DAMAGED = "2100 결산 기록이 손상되었거나 이 게임의 것이 아닙니다"
MSG_NOT_WRITTEN = "2100 결산 기록이 이 게임에서 만들어진 것이 아니어서 저장하지 않았습니다(기존 파일은 그대로)"
MSG_R1 = ("2100 결산 R1 검수 후보가 쓴 저장(판 1)입니다. 게임과 결산이 한 쌍이라는 확인 값이 없어 열지 않습니다"
          "(현재 게임과 파일은 그대로)")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def pair_sha256(inner_sha: str, record_sha: str) -> str:
    return _sha(msgpack.packb([ENDGAME_TAG, ENDGAME_SAVE_FORMAT, VERSION, inner_sha, record_sha], use_bin_type=True))


def wrap(led: EndgameLedger, inner: bytes, st) -> bytes:
    """The file's bytes for the game ``st`` (whose ordinary save bytes are ``inner``) and its own record; SaveLoadError,
    before anything is written, if the record is not the one of this game."""
    why = None if is_pair(led, st) else "이 게임의 진행에서 나온 기록이 아님"
    why = why or evidence_error(led, st)
    if why:
        raise SaveLoadError(f"{MSG_NOT_WRITTEN}: {why}")
    inner_sha, record_sha = _sha(inner), digest(led)
    return msgpack.packb({
        "__save_format__": ENDGAME_SAVE_FORMAT, "__experiment__": ENDGAME_TAG, "__experiment_version__": VERSION,
        "inner": inner, "inner_sha256": inner_sha, "record": to_payload(led), "record_sha256": record_sha,
        "pair_sha256": pair_sha256(inner_sha, record_sha)}, use_bin_type=True)


def _no_repeated_keys(pairs):
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("repeated key")
    return out


def _is_number(v, want: int) -> bool:
    return type(v) is int and v == want  # bool is an int in Python and 1.0 == 1: neither is a version number


def unwrap(raw: bytes, experiment) -> tuple[bytes, list]:
    """(the inner save bytes, the stored record) of a marked file; SaveLoadError if this session may not open it."""
    if not getattr(experiment, "endgame", False):
        raise SaveLoadError(MSG_NEEDS_SWITCH)
    try:
        env = msgpack.unpackb(raw, raw=False, object_pairs_hook=_no_repeated_keys)
    except Exception as exc:
        raise SaveLoadError(f"{MSG_DAMAGED} (봉투를 읽을 수 없음)") from exc
    if not _is_number(env.get("__save_format__"), ENDGAME_SAVE_FORMAT) or env.get("__experiment__") != ENDGAME_TAG:
        raise SaveLoadError(f"{MSG_DAMAGED} (봉투 항목)")
    version = env.get("__experiment_version__")
    if _is_number(version, 1):
        raise SaveLoadError(MSG_R1)
    if not _is_number(version, VERSION):
        raise SaveLoadError(f"지원하지 않는 2100 결산 기록 판입니다({version!r})")
    if set(env) != _KEYS:
        raise SaveLoadError(f"{MSG_DAMAGED} (봉투 항목)")
    inner, record = env["inner"], env["record"]
    if not isinstance(inner, bytes) or _sha(inner) != env["inner_sha256"]:
        raise SaveLoadError(f"{MSG_DAMAGED} (게임 상태 지문)")
    if not isinstance(record, list) or _sha(msgpack.packb(record, use_bin_type=True)) != env["record_sha256"]:
        raise SaveLoadError(f"{MSG_DAMAGED} (결산 기록 지문)")
    if env["pair_sha256"] != pair_sha256(env["inner_sha256"], env["record_sha256"]):
        raise SaveLoadError(f"{MSG_DAMAGED} (게임과 결산이 한 쌍으로 저장된 것이 아님)")
    return inner, record


def restore(record: list, st) -> EndgameLedger:
    """The stored record beside the game that was stored with it. It is kept as written; nothing is computed anew."""
    try:
        led = from_payload(record, st)
    except EndgameRecordError as exc:
        raise SaveLoadError(f"{MSG_DAMAGED}: {exc}") from exc
    why = evidence_error(led, st)
    if why:
        raise SaveLoadError(f"{MSG_DAMAGED}: {why}")
    return pair_with(led, st)
