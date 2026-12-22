"""ETS-M5B-COMBINED-SETTLEMENT-ENVELOPE-R1: a 2035 settlement / passenger test and the power rules in one game.

Each of the two test settings stays what it was: alone it starts, runs and saves exactly as before, and asking for both
without this switch is still refused. This module is only the third, explicit "yes, both together" and the save envelope
of such a game. It has no rule, number or state of its own: the week runs the two existing rule sets as they are
(``game.space.settlement`` after stage 8, ``game.economy.power_rules`` inside stage 4).

Switch: a settlement start (``m5b_settlement=...``), the power rules (``m5b_power=True`` or ``ETS_M5B_POWER_RULES=1``)
and ``m5b_combined=True`` (loader / ``SimulationCore.load_scenario``) or ``ETS_M5B_COMBINED=1``. The switch alone turns
nothing on.

Save: ``SAVE_FORMAT`` 5204. The session kind and the envelope both name the start (Shackleton or Arcadia), so the four
single/combined sessions and the two bases never open each other's files, and every older version refuses the format. The
two blocks inside are the same ones the single envelopes (5201 / 5203 and 5202) carry.
"""

from __future__ import annotations

import io
import logging
import os
from typing import Any

from game.economy import power_rules as _power
from game.space import settlement as _settle

log = logging.getLogger(__name__)

ENV_FLAG = "ETS_M5B_COMBINED"
SAVE_FORMAT = 5204  # never a normal format number; normal saves are format 6
TAG = "ets.experiment.m5b.settlement_power"
VERSION = 1
BASE_FORMAT = 6
SCENARIO_2035 = "scenario_2035"
VARIANT_KEY = "start_variant"  # envelope field: which settlement start the game runs
_KIND = "m5b_settlement_power:"  # + start variant = experiment_save.ExperimentContext.kind
_BLOCKS = ("m5b_settlement", "m5b_power")
OTHER_BLOCKS = tuple(n for n in dict.fromkeys(_settle.OTHER_BLOCKS + _power.OTHER_BLOCKS) if n not in _BLOCKS)

KIND_TEST, KIND_OLD, KIND_BAD = _power.KIND_TEST, _power.KIND_OLD, _power.KIND_BAD
NAME_KO = "정착·전력 동시 시험(M5-B)"
_KEPT = "열지 않고 파일도 바꾸지 않습니다"
MSG_NEEDS_BOTH = (f"{NAME_KO}은 2035에서 정착(여객) 시험 시작과 전력 규칙 시험을 함께 켤 때만 쓸 수 있습니다"
                  "(m5b_combined=True, m5b_settlement=..., m5b_power=True)")
MSG_SINGLE_IN_COMBINED = (f"{KIND_TEST} 정착(여객) 시험이나 전력 규칙 시험을 따로 켠 게임의 저장입니다. 지금 게임은 두 시험을 함께 "
                          "켠 게임이라 함께 켠 저장만 엽니다(현재 게임은 그대로)")


# ETS-M5B-ELIGIBLE-EXISTING-SITE-FLOW-R1: the combined envelope (5204) stays what it was: the Shackleton and Arcadia starts only.
# The later crewed starts (Mare Tranquillitatis, Bennu) have no power-rule pairing and are refused here, not silently paired.
COMBINED_VARIANTS = (_settle.START_VARIANT, _settle.ARCADIA_VARIANT)
MSG_SITE_NOT_PAIRED = (f"{NAME_KO}은 섀클턴 정착 시험과 아르카디아 여객 시험에서만 쓸 수 있습니다. 이 시작 방식은 전력 규칙 시험과 "
                       "함께 켤 수 없습니다")


class CombinedError(ValueError):
    """The combined test was asked for where the two tests are not both on."""


# ------------------------------------------------------------------------------------------------ switching on
def requested(flag: bool | None) -> bool:
    """Loader: explicit flag, or the environment flag when None."""
    return os.environ.get(ENV_FLAG, "") == "1" if flag is None else bool(flag)


def is_on(state) -> bool:
    """Both tests in one game (a start allows it only through this switch, a load only through this envelope)."""
    return _settle.is_on(state) and _power.is_on(state)


def check_enabled(state, flag: bool | None) -> None:
    """Loader hook after both tests were asked for: an explicit request that did not come true is an error."""
    if requested(flag) and is_on(state) and _settle.site_spec(state).variant not in COMBINED_VARIANTS:
        raise CombinedError(MSG_SITE_NOT_PAIRED)
    if not requested(flag) or is_on(state):
        return
    if flag is not None:
        raise CombinedError(MSG_NEEDS_BOTH)
    log.warning("%s ignored: %s", ENV_FLAG, MSG_NEEDS_BOTH)


def session_kind(state) -> str:
    return _KIND + _settle.site_spec(state).variant


# ------------------------------------------------------------------------------------------------ save envelope
def is_payload(payload: Any) -> bool:
    return isinstance(payload, dict) and (payload.get("__experiment__") == TAG
                                          or payload.get("__save_format__") == SAVE_FORMAT)


def raw_marks_envelope(raw: bytes) -> bool:
    """True if any top-level envelope marker in the raw save bytes carries this test's value (never raises)."""
    import msgpack

    try:
        up = msgpack.Unpacker(io.BytesIO(raw), raw=False)
        for _ in range(up.read_map_header()):
            key = up.unpack()
            if key == "__experiment__" or key == "__save_format__":
                if up.unpack() == (TAG if key == "__experiment__" else SAVE_FORMAT):
                    return True
            else:
                up.skip()
    except Exception:
        return False
    return False


def strict_unpack(raw: bytes) -> dict:
    """Decode a combined save refusing any map with a repeated key (else equal to the normal decode)."""
    import msgpack
    from game.core.persistence import SaveLoadError

    try:
        return msgpack.unpackb(raw, raw=False, object_pairs_hook=_power._no_repeated_keys)
    except _power._RepeatedKey as exc:
        raise SaveLoadError(f"{KIND_BAD} {NAME_KO} 저장에 같은 키({exc.args[0]!r})가 두 번 이상 있습니다(손상). "
                            f"{_KEPT}") from None
    except Exception as exc:
        raise SaveLoadError(f"{KIND_BAD} {NAME_KO} 저장 데이터를 해독할 수 없습니다(손상)") from exc


def wrap(core, inner: dict) -> dict:
    from game.core.persistence import SaveLoadError

    st = core.state
    bad = _settle.errors(st) + _power.errors(st)
    if any(getattr(st, n, None) for n in OTHER_BLOCKS):
        bad.append(f"{NAME_KO}은 다른 시험 설정과 함께 저장할 수 없습니다")
    if not is_on(st) or bad:
        raise SaveLoadError(bad[0] if bad else MSG_NEEDS_BOTH)
    p = int(getattr(core, "player_country_id", -1))
    if not (0 <= p < int(st.country_id.shape[0])):
        raise SaveLoadError(f"조작국이 정해지지 않아 {NAME_KO} 저장을 쓸 수 없습니다")
    return {"__save_format__": SAVE_FORMAT, "__experiment__": TAG, "__experiment_version__": VERSION,
            "base_format": BASE_FORMAT, "scenario_id": SCENARIO_2035, "geo_map_id": str(st.geo_map_id),
            VARIANT_KEY: _settle.site_spec(st).variant,
            "player": {"uid": int(st.country_uid[p]), "code": str(st.country_idx_to_code[p])},
            "state": inner}


def refuse_single(ctx) -> None:
    """A single-test envelope opened from a combined game: say so (the single tests' own words do not fit here)."""
    from game.core.persistence import SaveLoadError

    if str(getattr(ctx, "kind", "")).startswith(_KIND):
        raise SaveLoadError(MSG_SINGLE_IN_COMBINED)


def unwrap(env: dict, ctx) -> tuple[dict, dict]:
    """Check an envelope against the running session's context: (inner payload, player record)."""
    from game.core.persistence import SaveLoadError

    # what the file is comes first, then whether this session may open it (same order as the power rules envelope)
    if env.get("__experiment__") != TAG or not _power._int(env.get("__save_format__")) \
            or env.get("__save_format__") != SAVE_FORMAT:
        raise SaveLoadError(f"{KIND_BAD} {NAME_KO} 표식과 저장 형식 번호가 서로 맞지 않습니다. {_KEPT}")
    inner, player = env.get("state"), env.get("player")
    blocks = {n: inner.get(n) for n in _BLOCKS} if isinstance(inner, dict) else {}
    versions = [(env.get("__experiment_version__"), VERSION), (env.get("base_format"), BASE_FORMAT)]
    for n, want in (("m5b_settlement", _settle.BLOCK_VERSION), ("m5b_power", _power.RULES_VERSION)):
        if isinstance(blocks.get(n), dict):
            versions.append((blocks[n].get("version"), want))
    if any(not _power._int(v) for v, _want in versions):
        raise SaveLoadError(f"{KIND_BAD} {NAME_KO} 저장의 판 번호가 손상되었습니다")
    if any(v != want for v, want in versions):
        raise SaveLoadError(f"{KIND_OLD} 이 게임과 판이 다른 {NAME_KO} 저장입니다. {_KEPT}")
    variant = env.get(VARIANT_KEY)
    site = next((s for s in _settle.SITES if s.variant == variant and s.variant in COMBINED_VARIANTS), None)
    if site is None:
        raise SaveLoadError(f"{KIND_BAD} {NAME_KO} 저장의 시작 방식({variant!r})을 알 수 없습니다")
    if ctx is None or not getattr(ctx, "opt_in", False) or getattr(ctx, "kind", "") != _KIND + site.variant:
        raise SaveLoadError(f"{KIND_TEST} {site.test_ko}과 전력 규칙 시험을 함께 켠 게임의 저장입니다. 둘을 함께 켜고 시작한 같은 "
                            f"2035 시험 게임({_power.ENV_FLAG}=1, {ENV_FLAG}=1, 시작 화면의 '{site.label}')에서 여세요"
                            "(현재 게임은 그대로)")
    if env.get("scenario_id") != SCENARIO_2035 or ctx.scenario_id != SCENARIO_2035:
        raise SaveLoadError(f"{KIND_BAD} 다른 시나리오의 {NAME_KO} 저장입니다({env.get('scenario_id')!r})")
    if env.get("geo_map_id") != ctx.geo_map_id:
        raise SaveLoadError(f"{KIND_BAD} 다른 지도의 {NAME_KO} 저장입니다")
    if not isinstance(inner, dict) or not _power._int(inner.get("__save_format__")) \
            or inner.get("__save_format__") != BASE_FORMAT or not all(blocks.values()) \
            or any(inner.get(n) for n in OTHER_BLOCKS):
        raise SaveLoadError(f"{KIND_BAD} {NAME_KO} 저장의 게임 상태가 형식 6 + 두 시험 블록이 아닙니다(손상)")
    if not isinstance(blocks["m5b_settlement"], dict) or blocks["m5b_settlement"].get("start_variant") != site.variant:
        raise SaveLoadError(f"{KIND_BAD} {NAME_KO} 저장에 다른 시작 방식의 블록이 들어 있습니다(손상)")
    if not isinstance(player, dict) or not _power._int(player.get("uid")) or not isinstance(player.get("code"), str):
        raise SaveLoadError(f"{KIND_BAD} {NAME_KO} 저장의 조작국 기록이 없습니다(손상)")
    return inner, player
