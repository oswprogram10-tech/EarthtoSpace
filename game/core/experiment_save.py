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

from dataclasses import dataclass, replace
from typing import Any

import numpy as np

EXPERIMENT_SAVE_FORMAT = 2101  # never a normal format number; any loader with SAVE_FORMAT_VERSION < 2101 refuses it
EXPERIMENT_TAG = "ets.experiment.pol21.m4_2_1bc"
EXPERIMENT_VERSION = 1
# ETS-M44-CIVIL-TRANSITION: a game with the civil-transition block is envelope version 2. Earlier candidates accept
# version 1 only and refuse it; a version-1 save opens only in a plain 2.1B/C session, a version-2 save only in a
# civil-transition session (each opted-in session opens only its own saves).
EXPERIMENT_VERSION_CIVIL = 2
BASE_FORMAT = 6  # the inner payload is a complete normal format-6 payload plus its "pol21" block

# ETS-M44 local integration: the opted-in 1836 political session kinds, one envelope each. A session opens only
# saves of its own kind; every older candidate refuses the versions it does not know (88ec978: 1 only; civil
# candidates: 1, 2; ideology diplomacy 66e4eb9: 1, 3). Version 4 is new here and no earlier candidate opens it.
KIND_POL21 = "pol21"
KIND_CIVIL = "pol21_civil"
KIND_TREATY = "pol21_treaty"  # = game.diplomacy.ideology_diplomacy.CONTEXT_KIND (checked by the tests)
KIND_CIVIL_TREATY = "pol21_civil_treaty"
EXPERIMENT_VERSION_TREATY = 3  # = game.diplomacy.ideology_diplomacy.ENVELOPE_VERSION (checked by the tests)
EXPERIMENT_VERSION_CIVIL_TREATY = 4
# kind -> (envelope version, value of the "__experiment_kind__" key or None for no key, civil block, treaty block)
ENVELOPES = {
    KIND_POL21: (EXPERIMENT_VERSION, None, False, False),
    KIND_CIVIL: (EXPERIMENT_VERSION_CIVIL, None, True, False),
    KIND_TREATY: (EXPERIMENT_VERSION_TREATY, KIND_TREATY, False, True),
    KIND_CIVIL_TREATY: (EXPERIMENT_VERSION_CIVIL_TREATY, KIND_CIVIL_TREATY, True, True),
}
KIND_KO = {KIND_POL21: "정치 실험", KIND_CIVIL: "정치 실험 + 정치운동·헌정",
           KIND_TREATY: "정치 실험 + 조약 시험(이념 외교)",
           KIND_CIVIL_TREATY: "정치 실험 + 정치운동·헌정 + 조약 시험(이념 외교)"}

# ETS-M5C-ENDGAME-2100-A: a game with the 2100 settlement record wraps the finished bytes of whatever save it would write
# otherwise (endgame.save). Only the marks are known here; without the switch the endgame package is never imported.
ENDGAME_SAVE_FORMAT = 5302
ENDGAME_TAG = "ets.experiment.m5c.endgame_2100"

MSG_NEEDS_OPT_IN = ("M4-2.1B/C 실험 정치 런타임 저장입니다. 이 실험을 명시적으로 켠 1836 격리 실행에서만 열 수 "
                    "있습니다(현재 게임은 그대로)")
MSG_LEGACY_V6 = ("이전 M4-2.1B/C 후보가 일반 형식 6으로 쓴 실험 저장입니다. 구버전이 정치 블록을 버리고 다시 쓸 수 "
                 "있는 형식이라 열지 않고 파일도 바꾸지 않습니다. 1836 격리 실행을 새로 시작하세요")

MSG_CIVIL_MISMATCH = ("정치운동·헌정 전환 시험 저장입니다. 이 시험(ETS_M44_CIVIL_TRANSITION)을 함께 켠 1836 격리 실행에서만 "
                      "열 수 있습니다(현재 게임은 그대로)")
MSG_PLAIN_IN_CIVIL = ("정치운동·헌정 전환 블록이 없는 2.1B/C 실험 저장입니다. 이 시험을 켜지 않은 2.1B/C 격리 실행에서 "
                      "여세요(현재 게임은 그대로)")


@dataclass(frozen=True)
class ExperimentContext:
    """What the running session allows: only an opted-in 1836 isolated run of the same scenario and map."""

    opt_in: bool
    scenario_id: str
    geo_map_id: str
    kind: str = "pol21"  # ETS-M43-C "m43c_farm" / ETS-M44-A "m44a_treaty" / ETS-M45 "m45_relief" / ETS-M5A
    # "m5a_journal" (1957) / ETS-M5B "m5b_settlement", "m5b_power", both "m5b_settlement_power:<start>" (2035): a pilot
    # opens only its own saves
    data_sha256: str = ""  # ETS-M46 resource discovery: the hash of the deposit data the running session loaded
    endgame: bool = False  # ETS-M5C-ENDGAME-2100-A: the running session keeps the 2100 record (goes with any kind above)


NO_CONTEXT = ExperimentContext(False, "", "")


def context_of(core) -> ExperimentContext:
    """The running session's experimental context (OFF sessions get NO_CONTEXT)."""
    ctx = _state_context_of(core)
    return replace(ctx, endgame=True) if getattr(core, "endgame", None) is not None else ctx


_WINDOW_KINDS = ("m5c_delivery", "m5b_power")  # = delivery_settlement.CONTEXT_KIND, power_rules.CONTEXT_KIND (checked by the tests)


def session_context(started: ExperimentContext, core) -> ExperimentContext:
    """ETS-M5C-POST76-SAVE-REENTRY: the context of a window that was started with the D04 setting and now runs ``core``.

    ``context_of`` asks the running game alone. After a normal save (D04 off in it) was opened in such a window, the window's
    own D04 saves were refused although nothing about the window had changed. Only this goes back to what the window was
    started with, and only while the running game is no experiment itself: the same setting, start and map as at the start.
    It switches nothing on in any game; what a loaded game holds comes from its file. Other experiments are as before.
    ETS-M5B-POWER-SAVE-REOPEN-R1: the same for a window that was started with the power rules (2035)."""
    now = context_of(core)
    own = started.kind in _WINDOW_KINDS or started.kind.startswith("m5b_route_intake:")  # ETS-M5B-ROUTE-INTAKE-COMPARE-R1
    if now.opt_in or not started.opt_in or not own:
        return now
    return replace(started, endgame=now.endgame)


def is_endgame_payload(payload: Any) -> bool:
    return isinstance(payload, dict) and (payload.get("__experiment__") == ENDGAME_TAG
                                          or payload.get("__save_format__") == ENDGAME_SAVE_FORMAT)


def _state_context_of(core) -> ExperimentContext:
    st = getattr(core, "state", None)
    route = getattr(st, "m5b_route_intake", None) if st is not None else None
    if route:
        # ETS-M5B-ROUTE-INTAKE-COMPARE-R1: opens only the saves of the same scenario, map and rules
        from game.economy.route_intake import context_kind as _ri_kind

        return ExperimentContext(True, str(route.get("scenario_id", "")), str(st.geo_map_id), _ri_kind(st))
    d = getattr(st, "pol21", None) if st is not None else None
    if not d:
        farm = getattr(st, "m43_farm", None) if st is not None else None
        if farm and str(farm.get("scenario_id", "")) == "scenario_1836":
            from game.economy.farm_pilot import CONTEXT_KIND

            return ExperimentContext(True, "scenario_1836", str(st.geo_map_id), CONTEXT_KIND)
        treaty = getattr(st, "m44_treaty", None) if st is not None else None
        if treaty and str(treaty.get("scenario_id", "")) == "scenario_1836":
            from game.diplomacy.treaties import CONTEXT_KIND as _TREATY_KIND

            return ExperimentContext(True, "scenario_1836", str(st.geo_map_id), _TREATY_KIND)
        relief = getattr(st, "m45_relief", None) if st is not None else None
        if relief and str(relief.get("scenario_id", "")) == "scenario_1836":
            from game.economy.relief_pilot import CONTEXT_KIND as _RELIEF_KIND

            return ExperimentContext(True, "scenario_1836", str(st.geo_map_id), _RELIEF_KIND)
        journal = getattr(st, "m5a_journal", None) if st is not None else None
        if journal and str(journal.get("scenario_id", "")) == "scenario_1957":
            from game.history.civil_journal import CONTEXT_KIND as _JOURNAL_KIND

            return ExperimentContext(True, "scenario_1957", str(st.geo_map_id), _JOURNAL_KIND)
        settle = getattr(st, "m5b_settlement", None) if st is not None else None
        if settle and str(settle.get("scenario_id", "")) == "scenario_2035":
            # ETS-M5B: a running settlement test start opens only its own saves (Shackleton's or Arcadia's kind)
            from game.space.settlement import site_spec as _settle_site

            if getattr(st, "m5b_power", None):
                # ETS-M5B combined: both tests in one game, a kind of its own per start
                from game.space.settlement_power import session_kind as _pair_kind

                return ExperimentContext(True, "scenario_2035", str(st.geo_map_id), _pair_kind(st))
            return ExperimentContext(True, "scenario_2035", str(st.geo_map_id), _settle_site(st).kind)
        power = getattr(st, "m5b_power", None) if st is not None else None
        if power and str(power.get("scenario_id", "")) == "scenario_2035":
            # ETS-M5B: a running game with the power rules opens power rules saves
            from game.economy.power_rules import CONTEXT_KIND as _POWER_KIND

            return ExperimentContext(True, "scenario_2035", str(st.geo_map_id), _POWER_KIND)
        delivery = getattr(st, "m5c_delivery", None) if st is not None else None
        if delivery:
            # ETS-M5C-D04-SETTLEMENT-A: a running game with the setting opens its own saves of the same scenario and map
            from game.economy.delivery_settlement import CONTEXT_KIND as _DELIVERY_KIND

            return ExperimentContext(True, str(delivery.get("scenario_id", "")), str(st.geo_map_id), _DELIVERY_KIND)
        resources = getattr(st, "m46_resources", None) if st is not None else None
        if resources and str(resources.get("scenario_id", "")) == "scenario_1836":
            from game.history.resource_discovery import CONTEXT_KIND as _RESOURCE_KIND

            return ExperimentContext(True, "scenario_1836", str(st.geo_map_id), _RESOURCE_KIND,
                                     str(resources.get("data_sha256", "")))
        if st is not None and "BEL" in st.country_code_to_idx:
            # ETS-M4-6: a running Belgium pilot game with ETS_M46_BELGIUM_PILOT=1 opens only pilot saves
            from game.history.belgium_pilot import session_context

            return session_context(core)
        return NO_CONTEXT
    from game.politics.pol21 import SCENARIO_1836

    sid = str(d.get("scenario_id", ""))
    if sid != SCENARIO_1836:
        return NO_CONTEXT
    return ExperimentContext(True, sid, str(st.geo_map_id), session_kind(st))


def _with_treaty(st) -> bool:
    """ETS-M44 ideology diplomacy: the political experiment runs together with the treaty pilot."""
    treaty = getattr(st, "m44_treaty", None)
    return bool(treaty) and str(treaty.get("scenario_id", "")) == "scenario_1836"


def session_kind(st) -> str:
    """The envelope kind of an opted-in 1836 political session (ENVELOPES): civil block and/or treaty pilot."""
    civil = "civil" in st.pol21
    treaty = _with_treaty(st)
    return {(False, False): KIND_POL21, (True, False): KIND_CIVIL, (False, True): KIND_TREATY,
            (True, True): KIND_CIVIL_TREATY}[(civil, treaty)]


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
    kind = session_kind(st)
    version, key = ENVELOPES[kind][:2]
    env = {"__save_format__": EXPERIMENT_SAVE_FORMAT, "__experiment__": EXPERIMENT_TAG,
           "__experiment_version__": version, "base_format": BASE_FORMAT,
           "scenario_id": SCENARIO_1836, "geo_map_id": str(st.geo_map_id),
           "player": {"uid": int(st.country_uid[p]), "code": str(st.country_idx_to_code[p])},
           "state": inner}
    if key is not None:
        # ETS-M44 ideology diplomacy (political experiment + treaty pilot, with or without the civil block): its
        # own version and kind, so every other session and every older candidate refuse it; versions 1 and 2 are
        # written exactly as before.
        from game.diplomacy.ideology_diplomacy import ENVELOPE_KIND_KEY

        env[ENVELOPE_KIND_KEY] = key
    return env


def unwrap(env: dict, ctx: ExperimentContext | None) -> tuple[dict, dict]:
    """Check an experimental envelope against the running session: (inner payload, player record)."""
    from game.core.persistence import SaveLoadError
    from game.politics.pol21 import SCENARIO_1836

    from game.diplomacy.ideology_diplomacy import ENVELOPE_KIND_KEY

    if ctx is None or not ctx.opt_in or ctx.kind not in ENVELOPES:
        raise SaveLoadError(MSG_NEEDS_OPT_IN)
    if env.get("__experiment__") != EXPERIMENT_TAG or env.get("__save_format__") != EXPERIMENT_SAVE_FORMAT:
        raise SaveLoadError("알 수 없는 실험 저장 형식입니다")
    want_version, want_key, want_civil, want_treaty = ENVELOPES[ctx.kind]
    ver = env.get("__experiment_version__")
    file_kind = next((k for k, v in ENVELOPES.items() if v[0] == ver and not isinstance(ver, bool)), None)
    if file_kind is not None and file_kind != ctx.kind and env.get("base_format") == BASE_FORMAT:
        # each opted-in session opens only its own kind (the file and the running game stay as they are)
        if (file_kind, ctx.kind) == (KIND_CIVIL, KIND_POL21):
            raise SaveLoadError(MSG_CIVIL_MISMATCH)
        if (file_kind, ctx.kind) == (KIND_POL21, KIND_CIVIL):
            raise SaveLoadError(MSG_PLAIN_IN_CIVIL)
        raise SaveLoadError(f"실험 저장의 종류({KIND_KO[file_kind]})가 현재 실행({KIND_KO[ctx.kind]})과 다릅니다"
                            "(현재 게임은 그대로)")
    if ver != want_version or env.get("base_format") != BASE_FORMAT:
        raise SaveLoadError(f"지원하지 않는 실험 저장 판입니다({env.get('__experiment_version__')!r}/{env.get('base_format')!r})")
    if (ENVELOPE_KIND_KEY in env) != (want_key is not None) or env.get(ENVELOPE_KIND_KEY) != want_key:
        raise SaveLoadError(f"실험 저장의 종류가 현재 실행({KIND_KO[ctx.kind]})과 다릅니다")
    sid = env.get("scenario_id")
    if sid != SCENARIO_1836 or sid != ctx.scenario_id:
        raise SaveLoadError(f"다른 시나리오의 실험 저장입니다(파일 {sid!r}, 현재 {ctx.scenario_id!r})")
    if env.get("geo_map_id") != ctx.geo_map_id:
        raise SaveLoadError(f"다른 지도의 실험 저장입니다(파일 {env.get('geo_map_id')!r}, 현재 {ctx.geo_map_id!r})")
    inner = env.get("state")
    player = env.get("player")
    if not isinstance(inner, dict) or inner.get("__save_format__") != BASE_FORMAT or not inner.get("pol21"):
        raise SaveLoadError("실험 저장의 게임 상태가 형식 6 + 정치 블록이 아닙니다(손상)")
    if not isinstance(inner["pol21"], dict) or ("civil" in inner["pol21"]) != want_civil:
        raise SaveLoadError("실험 저장 판과 정치운동·헌정 블록 유무가 맞지 않습니다(손상)")
    if bool(inner.get("m44_treaty")) != want_treaty or inner.get("m43_farm") or ("m44_treaty" in inner) != want_treaty:
        raise SaveLoadError("실험 저장의 블록 구성이 저장 종류와 맞지 않습니다(손상)")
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
