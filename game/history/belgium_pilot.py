"""ETS-M4-6: 1836 Belgium playable pilot (opt-in, OFF by default).

The 1836 world layer already names Belgium's eight provinces (86 pieces) as read-only historical states
(assets/maps/history/bindings/EUR/state_binding_1836.json, entity "BELGIUM", link "readonly"). This pilot
makes that one country playable in a separate scenario file, data/scenario_1836_belgium_pilot.json, built by
``tools/build_scenario_1836.py --belgium-pilot`` from data/history/1836/belgium_pilot.json:

  - the default data/scenario_1836.json (six countries) is not changed, byte for byte;
  - the pilot file is the default scenario plus BEL appended at the end: every existing country, market,
    region, pop and building keeps its id and permanent UID; BEL's eight regions use the binding's codes, so
    their permanent region UIDs are the binding's (crc32 of the code, e.g. 397321009 for Antwerp);
  - the scenario is offered in the start dialog only when ETS_M46_BELGIUM_PILOT=1;
  - a pilot game is never written as a normal format-6 save. It gets its own envelope (format 4601, which every
    loader without this pilot refuses as "newer") carrying the scenario id, the pilot flag, the canonical country
    UIDs of the pilot scenario and the player country by permanent UID and code. The core loader
    (``game.core.persistence.load_simulation``) and the UI worker check it with the same contract
    (``unwrap`` + ``check_loaded``): it opens only in a running pilot session with the flag on, never in an OFF
    session or another experiment, and the player is restored from the file, not from the running session;
  - the map files are not changed: in a session whose running game has these play regions, the read-only
    binding rows with the same code and uid are linked to them in memory (``promote_bindings``).

Nothing here is a simulation rule: the pilot uses the existing market, AI, production and save code.
"""

from __future__ import annotations

import functools
import io
import json
import os
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np

ENV_FLAG = "ETS_M46_BELGIUM_PILOT"
SCENARIO_ID = "scenario_1836_belgium_pilot"
SCENARIO_FILE = "scenario_1836_belgium_pilot.json"
COUNTRY_CODE = "BEL"
DISPLAY_ENTITY = "BELGIUM"
# The read-only binding rows of the 1836 EUR team file that the pilot plays (code -> permanent region uid).
STATE_UIDS = {
    "hist1836.EUR.BEL_ANTWERP": 397321009,
    "hist1836.EUR.BEL_BRABANT": 2072442251,
    "hist1836.EUR.BEL_EAST_FLANDERS": 1475449333,
    "hist1836.EUR.BEL_HAINAUT": 153412883,
    "hist1836.EUR.BEL_LIEGE": 650574517,
    "hist1836.EUR.BEL_LIMBURG": 2126415520,
    "hist1836.EUR.BEL_NAMUR": 1820730774,
    "hist1836.EUR.BEL_WEST_FLANDERS": 11319579,
}
STATE_CODES = tuple(sorted(STATE_UIDS))
SCENARIO_PATH = Path(__file__).resolve().parents[2] / "data" / SCENARIO_FILE
START_YEAR = 1836

# ------------------------------------------------------------------------------------------ save contract
CONTEXT_KIND = "m46_belgium_pilot"
EXPERIMENT_SAVE_FORMAT = 4601  # never a normal format number; every loader without this pilot refuses it
EXPERIMENT_TAG = "ets.experiment.m46.belgium_pilot"
EXPERIMENT_VERSION = 1
BASE_FORMAT = 6  # the inner payload is a complete normal format-6 payload (the pilot adds no state block)
OTHER_BLOCKS = ("pol21", "m43_farm", "m44_treaty", "m45_relief", "m5a_journal", "m46_resources")

MSG_NEEDS_OPT_IN = ("벨기에 플레이 파일럿(M4-6 시험판) 저장입니다. ETS_M46_BELGIUM_PILOT=1 로 시작한 벨기에 파일럿 "
                    "시나리오 실행에서만 열 수 있습니다(현재 게임은 그대로)")
MSG_MAPPING = "벨기에 파일럿 저장의 국가 코드·번호 대응이 실제 국가 목록과 다릅니다(손상). 열지 않고 파일도 바꾸지 않습니다"
MSG_PLAIN_PILOT = ("벨기에 파일럿 국가(BEL)가 들어 있는데 파일럿 저장 형식이 아닙니다(조작국 기록 없음). 열지 않고 파일도 "
                   "바꾸지 않습니다(현재 게임은 그대로)")
REFUSE_LOAD_KO = MSG_NEEDS_OPT_IN  # fd5ac3f name, kept for readers of the first candidate


def enabled() -> bool:
    """The start dialog offers the pilot scenario only with ETS_M46_BELGIUM_PILOT=1."""
    return os.environ.get(ENV_FLAG, "") == "1"


def has_pilot_country(country_codes) -> bool:
    return COUNTRY_CODE in {str(c) for c in country_codes}


def state_has_pilot(state) -> bool:
    """BEL in either country mapping: a state that names BEL only in one of them is still a pilot state (to refuse)."""
    return has_pilot_country(state.country_idx_to_code) or has_pilot_country(state.country_code_to_idx)


def mapping_errors(state) -> list[str]:
    """Why the country code <-> index mappings do not match the actual country list (empty = they match): the
    code list has one non-empty unique code per country row, the code -> index map is exactly its inverse (plain
    int indices), and the country id array is 0..n-1. Checked before any code-based lookup of a pilot load."""
    n = int(np.asarray(state.country_id).shape[0])
    codes = state.country_idx_to_code
    if not isinstance(codes, list) or len(codes) != n or any(not isinstance(c, str) or not c for c in codes):
        return [f"국가 코드 목록이 실제 국가 {n}개와 맞지 않음"]
    errs: list[str] = []
    if len(set(codes)) != n:
        errs.append("국가 코드 중복")
    m = state.country_code_to_idx
    if not isinstance(m, dict) or any(not isinstance(k, str) or type(v) is not int for k, v in m.items()) \
            or m != {c: i for i, c in enumerate(codes)}:
        errs.append("국가 코드→번호 대응이 실제 국가 목록과 다름")
    if not np.array_equal(np.asarray(state.country_id), np.arange(n)):
        errs.append("국가 번호 배열이 0..n-1이 아님")
    return errs


def _int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


@functools.lru_cache(maxsize=1)
def canonical_countries() -> tuple[tuple[int, str], ...]:
    """((permanent country UID, code), ...) of the pilot scenario file in UID order, with the loader's own UID rule.
    Read once; a file that is not the pilot scenario is refused."""
    from game.core.persistence import SaveLoadError
    from game.core.uids import country_uids

    try:
        raw = json.loads(SCENARIO_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SaveLoadError(f"벨기에 파일럿 시나리오 원본을 읽을 수 없습니다({exc})") from exc
    countries = raw.get("countries") if isinstance(raw, dict) else None
    if not isinstance(countries, list) or not countries or raw.get("scenario_id") != SCENARIO_ID \
            or raw.get("start_year") != START_YEAR:
        raise SaveLoadError("벨기에 파일럿 시나리오 원본이 아닙니다")
    codes = [str(c.get("code") or c.get("tag") or f"C{i}") for i, c in enumerate(countries)]
    uids, _warn = country_uids(codes, [int(c["uid"]) if "uid" in c else None for c in countries])
    out = tuple(sorted((int(u), code) for u, code in zip(uids.tolist(), codes)))
    if COUNTRY_CODE not in {c for _u, c in out}:
        raise SaveLoadError("벨기에 파일럿 시나리오 원본에 BEL이 없습니다")
    return out


def state_errors(state) -> list[str]:
    """Why a game state is not a pilot game (empty = it is): start year, every canonical country exactly once with
    its own code (countries released later may be added after them), and no other experiment block."""
    if not state_has_pilot(state):
        return ["BEL 없음"]
    errs = mapping_errors(state)
    if errs:  # every check below looks countries up by code or row: the mappings must match first
        return errs
    if int(state.start_year) != START_YEAR:
        errs.append(f"시작 연도 {int(state.start_year)} != {START_YEAR}")
    uids = np.asarray(state.country_uid, dtype=np.int64)
    for uid, code in canonical_countries():
        rows = np.nonzero(uids == uid)[0].tolist()
        if len(rows) != 1 or str(state.country_idx_to_code[rows[0]]) != code:
            errs.append(f"정본 국가 UID {uid}({code})가 상태에 하나로 없거나 코드가 다름")
    if len(set(uids.tolist())) != uids.shape[0]:
        errs.append("국가 UID 중복")
    for name in OTHER_BLOCKS:
        if getattr(state, name, None):
            errs.append(f"다른 실험 블록({name})")
    return errs


def is_pilot_state(state) -> bool:
    return state_has_pilot(state) and not state_errors(state)


def session_context(core):
    """The running session's context for pilot saves: only a pilot game with the flag on opens them."""
    from game.core.experiment_save import NO_CONTEXT, ExperimentContext

    st = getattr(core, "state", None)
    if st is None or not enabled() or not is_pilot_state(st):
        return NO_CONTEXT
    return ExperimentContext(True, SCENARIO_ID, str(st.geo_map_id), CONTEXT_KIND)


def _envelope_countries() -> list[list]:
    return [[uid, code] for uid, code in canonical_countries()]


def is_payload(payload: Any) -> bool:
    return isinstance(payload, dict) and (payload.get("__experiment__") == EXPERIMENT_TAG
                                          or payload.get("__save_format__") == EXPERIMENT_SAVE_FORMAT)


def raw_marks_envelope(raw: bytes) -> bool:
    """True if any top-level occurrence of an envelope marker in the raw bytes carries this pilot's value (a repeated
    marker cannot hide the envelope behind the value a dict would keep). Never raises."""
    import msgpack

    try:
        up = msgpack.Unpacker(io.BytesIO(raw), raw=False)
        for _ in range(up.read_map_header()):
            key = up.unpack()
            if key in ("__experiment__", "__save_format__"):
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
    if len(out) != len(pairs):
        seen: set = set()
        raise _RepeatedKey(next(k for k, _v in pairs if k in seen or seen.add(k)))
    return out


def strict_unpack(raw: bytes) -> dict:
    """Decode a pilot save like the normal load, but refuse the whole file if any map repeats a key."""
    import msgpack
    from game.core.persistence import SaveLoadError

    try:
        return msgpack.unpackb(raw, raw=False, object_pairs_hook=_no_repeated_keys)
    except _RepeatedKey as exc:
        raise SaveLoadError(f"벨기에 파일럿 저장에 같은 키({exc.args[0]!r})가 두 번 이상 있습니다(손상). "
                            "열지 않고 파일도 바꾸지 않습니다") from None
    except Exception as exc:
        raise SaveLoadError("벨기에 파일럿 저장 데이터를 해독할 수 없습니다(손상)") from exc


def wrap(core, inner: dict) -> dict:
    """The envelope of a pilot game; a state that has BEL but is not the canonical pilot is never written."""
    from game.core.persistence import SaveLoadError

    st = core.state
    errs = state_errors(st)
    if errs:
        raise SaveLoadError("벨기에 파일럿 상태가 정본과 맞지 않아 저장할 수 없습니다: " + "; ".join(errs[:3]))
    p = int(getattr(core, "player_country_id", -1))
    if not (0 <= p < int(st.country_id.shape[0])):
        raise SaveLoadError("조작국이 정해지지 않아 벨기에 파일럿 저장을 쓸 수 없습니다")
    return {"__save_format__": EXPERIMENT_SAVE_FORMAT, "__experiment__": EXPERIMENT_TAG,
            "__experiment_version__": EXPERIMENT_VERSION, "base_format": BASE_FORMAT,
            "scenario_id": SCENARIO_ID, "pilot_flag": ENV_FLAG, "geo_map_id": str(st.geo_map_id),
            "countries": _envelope_countries(),
            "player": {"uid": int(st.country_uid[p]), "code": str(st.country_idx_to_code[p])},
            "state": inner}


_ENVELOPE_KEYS = frozenset({"__save_format__", "__experiment__", "__experiment_version__", "base_format",
                            "scenario_id", "pilot_flag", "geo_map_id", "countries", "player", "state"})


def unwrap(env: dict, ctx) -> tuple[dict, dict]:
    """Check an envelope against the running session's context: (inner payload, player record)."""
    from game.core.persistence import SaveLoadError

    if ctx is None or not getattr(ctx, "opt_in", False) or getattr(ctx, "kind", "") != CONTEXT_KIND \
            or getattr(ctx, "scenario_id", "") != SCENARIO_ID or not enabled():
        raise SaveLoadError(MSG_NEEDS_OPT_IN)
    if env.get("__experiment__") != EXPERIMENT_TAG or not _int(env.get("__save_format__")) \
            or env.get("__save_format__") != EXPERIMENT_SAVE_FORMAT:
        raise SaveLoadError("알 수 없는 벨기에 파일럿 저장 형식입니다")
    if not _int(env.get("__experiment_version__")) or env.get("__experiment_version__") != EXPERIMENT_VERSION \
            or not _int(env.get("base_format")) or env.get("base_format") != BASE_FORMAT:
        raise SaveLoadError("지원하지 않는 벨기에 파일럿 저장 판입니다")
    if set(env) != _ENVELOPE_KEYS:
        raise SaveLoadError("벨기에 파일럿 저장의 항목 구성이 맞지 않습니다(손상)")
    if env.get("scenario_id") != SCENARIO_ID:
        raise SaveLoadError(f"다른 시나리오의 벨기에 파일럿 저장입니다({env.get('scenario_id')!r})")
    if env.get("pilot_flag") != ENV_FLAG:
        raise SaveLoadError("벨기에 파일럿 저장의 파일럿 표시가 맞지 않습니다(손상)")
    if env.get("geo_map_id") != ctx.geo_map_id:
        raise SaveLoadError("다른 지도의 벨기에 파일럿 저장입니다")
    countries = env.get("countries")
    if not isinstance(countries, list) or any(
            not isinstance(e, list) or len(e) != 2 or not _int(e[0]) or not isinstance(e[1], str) for e in countries) \
            or [tuple(e) for e in countries] != list(canonical_countries()):
        raise SaveLoadError("벨기에 파일럿 저장의 정본 국가 UID가 파일럿 시나리오와 다릅니다")
    inner, player = env.get("state"), env.get("player")
    if not isinstance(inner, dict) or not _int(inner.get("__save_format__")) \
            or inner.get("__save_format__") != BASE_FORMAT or any(n in inner for n in OTHER_BLOCKS):
        raise SaveLoadError("벨기에 파일럿 저장의 게임 상태가 형식 6이 아니거나 다른 실험 블록이 있습니다(손상)")
    if not isinstance(player, dict) or set(player) != {"uid", "code"} or not _int(player.get("uid")) \
            or not isinstance(player.get("code"), str):
        raise SaveLoadError("벨기에 파일럿 저장의 조작국 기록이 없습니다(손상)")
    return inner, player


def resolve_player(state, player: dict) -> int:
    """The player's row by permanent UID; the code must agree. Never a row index from the file or the session."""
    from game.core.persistence import SaveLoadError

    rows = np.nonzero(np.asarray(state.country_uid, dtype=np.int64) == int(player["uid"]))[0].tolist()
    if len(rows) != 1 or str(state.country_idx_to_code[int(rows[0])]) != player["code"]:
        raise SaveLoadError(f"벨기에 파일럿 저장의 조작국 UID {player['uid']}({player['code']})를 상태에서 찾을 수 없습니다")
    return int(rows[0])


def check_loaded(core, ctx, envelope: bool = False) -> None:
    """The one contract both the core loader and the UI worker apply to a loaded game before it may replace the
    running one: a game with BEL (in either country mapping, or from a pilot envelope) has country mappings that
    match the actual country list, is a canonical pilot game, the running session is an opted-in pilot session, and
    the player came from the file (a valid row). A game without BEL passes unchanged. Raises SaveLoadError."""
    from game.core.persistence import SaveLoadError

    st = core.state
    if not envelope and not state_has_pilot(st):
        return
    if ctx is None or not getattr(ctx, "opt_in", False) or getattr(ctx, "kind", "") != CONTEXT_KIND or not enabled():
        raise SaveLoadError(MSG_NEEDS_OPT_IN)
    errs = state_errors(st)
    if errs:
        raise SaveLoadError("벨기에 파일럿 저장의 게임 상태가 정본과 다릅니다: " + "; ".join(errs[:3]))
    if not (0 <= int(getattr(core, "player_country_id", -1)) < int(st.country_id.shape[0])):
        raise SaveLoadError("벨기에 파일럿 저장의 조작국이 복원되지 않았습니다")


def promoted_uids(game_codes: dict[str, int]) -> set[int]:
    """Play-region uids of the running game that are pilot states with the binding's own uid."""
    return {int(u) for c, u in game_codes.items() if STATE_UIDS.get(str(c)) == int(u)}


def promote_bindings(bindings, game_codes: dict[str, int]):
    """The year's bindings with each read-only pilot row whose code and uid equal a play region of the running
    game shown as linked to it (in memory only; the approved files are unchanged). Other rows are untouched."""
    if bindings is None:
        return None
    up = promoted_uids(game_codes)
    if not up:
        return bindings
    states = tuple(replace(s, link="game") if (s.kind == "state" and s.link == "readonly" and s.region_uid in up
                                               and game_codes.get(s.code) == s.region_uid) else s
                   for s in bindings.states)
    return replace(bindings, states=states)


__all__ = ["CONTEXT_KIND", "COUNTRY_CODE", "DISPLAY_ENTITY", "ENV_FLAG", "EXPERIMENT_SAVE_FORMAT", "EXPERIMENT_TAG",
           "SCENARIO_FILE", "SCENARIO_ID", "STATE_CODES", "STATE_UIDS", "canonical_countries", "check_loaded",
           "enabled", "has_pilot_country", "is_payload", "is_pilot_state", "mapping_errors", "promote_bindings",
           "promoted_uids", "resolve_player", "session_context", "state_errors", "state_has_pilot", "unwrap", "wrap"]
