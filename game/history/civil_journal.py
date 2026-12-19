"""ETS-M5A-CIVIL-JOURNAL-R1: one optional civilian journal entry for the 1957 start (OFF by default).

First step of M5-A / HISTORY-01. OFF unless an isolated run opts in explicitly (``civil_journal=True`` on the
loader / ``SimulationCore.load_scenario``, or ``ETS_M5A_CIVIL_JOURNAL=1`` read at scenario load), and only for
``scenario_1957``. When OFF, ``SimState.m5a_journal`` is an empty dict: nothing is computed, saved or hashed,
and every 1836/1957/2035 game and save is byte for byte what it was.

The entry ("민간 공공 연구 기록") opens on an existing, authoritative, civilian state change only: a country
finishing the existing runtime public-finance research ``tech.global_reserve_currency`` ("글로벌 기축 통화",
runtime slot 7, Era 4, track INDUSTRY; its only runtime effect is being a prerequisite of a later tech). The
research is selected with the normal ``SelectTechCommand`` and completed by the normal weekly research step;
this module only reads the persisted ownership array ``country_tech_owned`` after that step. A date or week
passing never opens it, and neither do transient week events or the load validator's trial step (which runs
on a copy).

Two separate notions of time:

* ``REFERENCE`` is the historical reference of the entry's design row, with its precision: the design's era
  table (docs/design/master_design_v4.1.md, "Era 4: 우주 경쟁과 탐사 | 1950–2000"; Era 4 social/institution
  column "글로벌 금융·다국적 기업", the crosswalk's design candidate for this runtime tech). Precision is the
  whole era range, never a year, month or day.
* ``occurred_week`` is the persisted simulation tick in which the condition was actually met. Its label is
  the game's existing fixed 52-week label (``YYYY년 Www``, W52 -> W01), which is not a Gregorian date. No
  calendar is changed.

The entry has no cost, no budget and no gameplay effect (there is no verified authorised effect to reuse). The
only player action is "확인" (acknowledge), a command that changes nothing but the entry's own record.

Saved only inside its own experimental envelope (``EXPERIMENT_SAVE_FORMAT``), which every existing loader and
every session that is not an opted-in 1957 journal run refuses.
"""

from __future__ import annotations

import copy
import functools
import io
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

log = logging.getLogger(__name__)

ENV_FLAG = "ETS_M5A_CIVIL_JOURNAL"
SCENARIO_1957 = "scenario_1957"
BLOCK_VERSION = 1

# Experimental save envelope (never a normal format number; normal saves are format 6).
EXPERIMENT_SAVE_FORMAT = 5101
EXPERIMENT_TAG = "ets.experiment.m5a.civil_journal"
EXPERIMENT_VERSION = 1
BASE_FORMAT = 6
CONTEXT_KIND = "m5a_journal"

# ETS-M5A-CIVIL-JOURNAL-R2: the authoritative 1957 start (the scenario file the 1957 start is loaded from), never the
# labels a save carries. Its countries' permanent UIDs (same rule as the loader: game.core.uids.country_uids) are the
# one complete set a journal block may hold; its start year and start research decide what a block may claim.
SCENARIO_PATH = Path(__file__).resolve().parents[2] / "data" / "scenario_1957.json"

ENTRY_ID = "m5a.civil.public_finance_research"
TECH_ID = "tech.global_reserve_currency"
ENTRY_TITLE = "민간 공공 연구 기록 (시험)"

REFERENCE = {
    "label": "기술 시대 Era 4 (우주 경쟁과 탐사)",
    "range": "1950–2000",
    "precision": "ERA_RANGE",
    "source": "기획서 시대 표 Era 4 1950–2000, Era 4 사회·제도 열 '글로벌 금융·다국적 기업' "
              "(docs/design/master_design_v4.1.md)",
}
PRECISION_KO = {"ERA_RANGE": "시대 구간(약 50년) — 특정 연·월·일이 아님"}

PENDING, OCCURRED, MET_AT_START = "PENDING", "OCCURRED", "MET_AT_START"
_STATUSES = (PENDING, OCCURRED, MET_AT_START)
_REC_KEYS = frozenset({"code", "status", "occurred_week", "acked_week"})

OK = "OK"
REASON_KO: dict[str, str] = {
    "M5A_OFF": "역사 저널 시험판이 꺼져 있습니다",
    "M5A_NOT_PLAYER": "조작국의 기록만 확인할 수 있습니다",
    "M5A_UNKNOWN_ENTRY": "이 나라에 해당 저널 기록이 없습니다",
    "M5A_NOT_OCCURRED": "아직 조건이 충족되지 않아 확인할 기록이 없습니다",
    "M5A_ALREADY_ACKED": "이미 확인한 기록입니다",
}


class JournalPilotError(ValueError):
    """The journal cannot be switched on here, or its saved block is damaged."""


# ------------------------------------------------------------------------------------------------ switching on
def is_on(state) -> bool:
    return bool(getattr(state, "m5a_journal", None))


def env_requested() -> bool:
    return os.environ.get(ENV_FLAG, "") == "1"


def tech_idx() -> int:
    from game.space.tech import TECH_INDEX_BY_ID

    return int(TECH_INDEX_BY_ID[TECH_ID])


def maybe_enable(state, requested: bool | None, scenario_id: str) -> None:
    """Loader hook. ``requested`` None reads the environment flag; explicit True refuses a wrong scenario."""
    explicit = requested is not None
    want = env_requested() if requested is None else bool(requested)
    if not want:
        return
    why = ""
    if scenario_id != SCENARIO_1957:
        why = f"역사 저널 시험판은 1957 시나리오에서만 켤 수 있습니다(현재 {scenario_id or '?'})"
    elif any(getattr(state, n, None) for n in ("pol21", "m43_farm", "m44_treaty", "m45_relief")):
        why = "역사 저널 시험판은 다른 시험 설정과 함께 켤 수 없습니다"
    if why:
        if explicit:
            raise JournalPilotError(why)
        log.warning("%s ignored: %s", ENV_FLAG, why)
        return
    enable(state)


@functools.lru_cache(maxsize=1)
def canonical_start() -> tuple[int, dict[int, str], frozenset[int]]:
    """(start year, original country UID -> code, UIDs owning the research at the start) of the authoritative 1957
    scenario file, with the loader's own UID rule. Read once; a file that is not the 1957 start is refused."""
    from game.core.uids import country_uids

    raw = json.loads(SCENARIO_PATH.read_text(encoding="utf-8"))
    countries = raw.get("countries") if isinstance(raw, dict) else None
    if not isinstance(countries, list) or raw.get("scenario_id") != SCENARIO_1957 or not _int(raw.get("start_year")) \
            or not countries:
        raise JournalPilotError("1957 시나리오 원본을 읽을 수 없습니다")
    codes = [str(c.get("code") or c.get("tag") or f"C{i}") for i, c in enumerate(countries)]
    uids, _warn = country_uids(codes, [int(c["uid"]) if "uid" in c else None for c in countries])
    by_uid = {int(u): code for u, code in zip(uids.tolist(), codes)}
    owned = frozenset(int(u) for u, c in zip(uids.tolist(), countries) if TECH_ID in c.get("unlocked_techs", []))
    return int(raw["start_year"]), by_uid, owned


def enable(state) -> None:
    t = tech_idx()
    year, by_uid, _owned = canonical_start()
    if int(state.start_year) != year \
            or sorted(int(u) for u in np.asarray(state.country_uid, dtype=np.int64).tolist()) != sorted(by_uid):
        raise JournalPilotError("1957 시작 상태의 국가 UID·시작 연도가 1957 시나리오 원본과 다릅니다")
    entries: dict[str, dict] = {}
    for c in np.argsort(np.asarray(state.country_uid, dtype=np.int64), kind="stable").tolist():
        owned = int(state.country_tech_owned[c, t]) != 0
        entries[str(int(state.country_uid[c]))] = {"code": by_uid[int(state.country_uid[c])],
                                                   "status": MET_AT_START if owned else PENDING,
                                                   "occurred_week": -1, "acked_week": -1}
    state.m5a_journal = {"version": BLOCK_VERSION, "scenario_id": SCENARIO_1957, "entry_id": ENTRY_ID,
                         "tech_id": TECH_ID, "entries": entries}


def _row(state, uid: int) -> int:
    rows = np.nonzero(np.asarray(state.country_uid, dtype=np.int64) == int(uid))[0]
    return int(rows[0]) if rows.shape[0] == 1 else -1


def _record(state, c: int) -> dict | None:
    if not is_on(state) or not (0 <= c < state.country_uid.shape[0]):
        return None
    return state.m5a_journal["entries"].get(str(int(state.country_uid[c])))


# ------------------------------------------------------------------------------------------------- weekly
def advance_week(state) -> list[dict]:
    """After this week's research step (before the week counter moves): a pending entry whose country now owns the
    research in the persisted ownership array is recorded once, with this week as its occurrence tick."""
    t = tech_idx()
    week = int(state.current_week)
    out: list[dict] = []
    for key in sorted(state.m5a_journal["entries"], key=int):
        rec = state.m5a_journal["entries"][key]
        if rec["status"] != PENDING:
            continue
        c = _row(state, int(key))
        if c < 0 or int(state.country_tech_owned[c, t]) == 0:
            continue
        rec["status"] = OCCURRED
        rec["occurred_week"] = week
        out.append({"type": "M5A_JOURNAL_OCCURRED", "country_id": c, "country_uid": int(key),
                    "entry_id": ENTRY_ID, "week": week})
    return out


# ------------------------------------------------------------------------------------------------ acknowledge
def ack_block(state, c: int, player: int) -> str:
    """Why the player's "확인" is refused, or OK. The same rule the engine applies and the button shows."""
    if not is_on(state):
        return "M5A_OFF"
    if int(player) != int(c):
        return "M5A_NOT_PLAYER"
    rec = _record(state, int(c))
    if rec is None:
        return "M5A_UNKNOWN_ENTRY"
    if rec["status"] != OCCURRED:
        return "M5A_NOT_OCCURRED"
    if int(rec["acked_week"]) >= 0:
        return "M5A_ALREADY_ACKED"
    return OK


def ack(state, c: int, player: int, entry_id: str) -> tuple[str, list[dict]]:
    """Apply an acknowledge command: only the entry's own record changes (no money, goods or effect)."""
    if entry_id != ENTRY_ID and is_on(state):
        return "M5A_UNKNOWN_ENTRY", []
    code = ack_block(state, c, player)
    if code != OK:
        return code, []
    rec = _record(state, int(c))
    rec["acked_week"] = int(state.current_week)
    return OK, [{"type": "M5A_JOURNAL_ACKED", "country_id": int(c), "entry_id": ENTRY_ID,
                 "week": int(state.current_week)}]


# -------------------------------------------------------------------------------------- save / hash / checks
def encode(state) -> dict:
    return copy.deepcopy(state.m5a_journal)


def decode(raw: Any, state) -> dict:
    if not isinstance(raw, dict):
        raise JournalPilotError("역사 저널 블록이 사전이 아닙니다")
    d = copy.deepcopy(raw)
    keep = state.m5a_journal
    state.m5a_journal = d
    try:
        errs = errors(state)
    finally:
        state.m5a_journal = keep
    if errs:
        raise JournalPilotError("; ".join(errs[:3]))
    return d


def hash_update(h, state) -> None:
    h.update(b"m5a_civil_journal")
    h.update(json.dumps(state.m5a_journal, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def _int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def errors(state) -> list[str]:
    """Problems with the journal block (empty when OFF or sound). Checked between weeks (saves, loads): every
    recorded occurrence must agree with the persisted research ownership and lie in the past, and a pending
    entry must not own the research yet, so a reload can never open, skip or repeat it."""
    d = getattr(state, "m5a_journal", None)
    if not d:
        return []
    try:
        if not isinstance(d, dict) or set(d) != {"version", "scenario_id", "entry_id", "tech_id", "entries"} \
                or not _int(d["version"]) or d["version"] != BLOCK_VERSION \
                or d["scenario_id"] != SCENARIO_1957 or d["entry_id"] != ENTRY_ID or d["tech_id"] != TECH_ID:
            return ["역사 저널 블록의 판/시나리오/기록/기술 표시가 맞지 않습니다"]
        entries = d["entries"]
        if not isinstance(entries, dict) or not entries:
            return ["역사 저널 기록 목록이 없거나 손상되었습니다"]
        year, by_uid, start_owned = canonical_start()
        # R2: the game state itself must be the 1957 start's timeline (its start year, int only)
        if not _int(state.start_year) or int(state.start_year) != year:
            return [f"역사 저널 블록이 든 게임 상태의 시작 연도({state.start_year!r})가 1957 시나리오 원본({year})과 다릅니다"]
        # R2: exactly the complete set of the original 1957 country UIDs, each in canonical decimal form (no "02" next
        # to "2", no sign, no other text); countries released later are simply not in it (NOT_TRACKED)
        if not all(isinstance(k, str) and k.isdigit() and k == str(int(k)) for k in entries):
            return ["역사 저널 기록의 국가 UID 표기가 정식 정수가 아니거나 중복됩니다"]
        keys = {int(k) for k in entries}
        if len(keys) != len(entries) or keys != set(by_uid):
            missing, extra = sorted(set(by_uid) - keys), sorted(keys - set(by_uid))
            return [f"역사 저널 기록의 국가 UID 집합이 1957 원본과 다릅니다(빠짐 {missing}, 남는 것 {extra})"]
        t = tech_idx()
        now = int(state.current_week)
        out: list[str] = []
        for key in sorted(entries, key=int):
            rec = entries[key]
            bad = f"역사 저널 기록(국가 UID {key})이 손상되었습니다"
            if not isinstance(rec, dict) or set(rec) != _REC_KEYS \
                    or rec["status"] not in _STATUSES or not isinstance(rec["code"], str) \
                    or not _int(rec["occurred_week"]) or not _int(rec["acked_week"]):
                out.append(bad + "(항목 구성)")
                continue
            uid = int(key)
            c = _row(state, uid)
            # identity is the UID; the code is only checked against the authoritative start, never trusted
            if c < 0 or rec["code"] != by_uid[uid] or str(state.country_idx_to_code[c]) != by_uid[uid]:
                out.append(f"역사 저널 기록의 국가 UID {key}를 1957 원본과 같은 나라 하나로 찾을 수 없습니다")
                continue
            owned = int(state.country_tech_owned[c, t]) != 0
            occ, acked = int(rec["occurred_week"]), int(rec["acked_week"])
            if (rec["status"] == MET_AT_START) != (uid in start_owned):
                out.append(bad + "(시작 시 충족 여부가 1957 원본의 시작 연구와 다름)")
            elif rec["status"] == PENDING and (owned or occ != -1 or acked != -1):
                out.append(bad + "(미발생인데 연구 보유 또는 발생·확인 주가 있음)")
            elif rec["status"] == MET_AT_START and (not owned or occ != -1 or acked != -1):
                out.append(bad + "(시작 시 충족 기록이 연구 보유와 맞지 않음)")
            elif rec["status"] == OCCURRED and (not owned or not (0 <= occ < now)
                                                 or not (acked == -1 or occ < acked < now)):
                out.append(bad + "(발생 주가 연구 보유·현재 주와 맞지 않음)")
        return out
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        return [f"역사 저널 블록이 손상되었습니다 ({exc})"]


# ------------------------------------------------------------------------------------------ read-only view
@dataclass(frozen=True, slots=True)
class JournalView:
    title: str
    tech_name: str
    country_code: str
    status: str  # PENDING / OCCURRED / MET_AT_START / NOT_TRACKED
    occurred_week: int
    occurred_label: str
    acked_week: int
    reference_text: str
    condition_text: str
    cause_text: str
    effect_text: str
    ack_code: str  # OK when the "확인" button may be pressed
    # R2: the worker's load generation the view was built in (set by game.ui.worker.SimWorker; 0 outside it). A "확인"
    # click carries it, so a click made on a previous timeline is never applied after a successful load.
    timeline: int = 0


def week_label(state, week: int) -> str:
    from game.core.state_diff import _format_week_date

    return (f"{_format_week_date(int(week), int(state.start_year))} (시뮬레이션 {int(week)}주차) — "
            "게임의 고정 52주 표기이며 양력 날짜가 아닙니다")


def _cause(state, c: int) -> str:
    """The actual reason a pending entry is still closed, from the research state the engine uses."""
    from game.space.tech import TECH_SPECS, effective_tech_cost, tech_research_block_reason

    t = tech_idx()
    name = TECH_SPECS[t].name
    progress = float(state.country_tech_progress[c, t])
    cost = effective_tech_cost(state, c, t)
    active = int(state.country_active_tech_id[c])
    why = tech_research_block_reason(state, c, t)
    if why is not None and why != "TECH_ALREADY_OWNED":
        from game.space.tech import TECH_REJECT_REASON_TEXT

        return f"'{name}' 연구를 시작할 수 없습니다: {TECH_REJECT_REASON_TEXT.get(why, why)}"
    if active == t:
        return f"'{name}' 연구 진행 중: {progress:,.0f} / {cost:,.0f} (이번 주 비용 기준, 다른 나라 보유에 따라 바뀜)"
    other = f"현재 연구: '{TECH_SPECS[active].name}'" if 0 <= active < len(TECH_SPECS) else "현재 연구 없음"
    if progress > 0.0:
        return f"'{name}' 연구가 멈춰 있습니다({progress:,.0f} / {cost:,.0f}, {other})"
    return f"'{name}' 연구를 아직 시작하지 않았습니다({other})"


def view(state, player: int) -> JournalView | None:
    if not is_on(state):
        return None
    from game.space.tech import TECH_SPECS

    t = tech_idx()
    name = TECH_SPECS[t].name
    p = int(player)
    rec = _record(state, p) if 0 <= p < state.country_uid.shape[0] else None
    ref = (f"역사 참고: {REFERENCE['label']} {REFERENCE['range']} — 정밀도: {PRECISION_KO[REFERENCE['precision']]}. "
           f"출처: {REFERENCE['source']}")
    cond = (f"조건: 조작국이 기존 연구 '{name}'을(를) 실제로 끝낸 주에 열립니다. 날짜나 주가 지나는 것만으로는 열리지 "
            "않습니다")
    effect = (f"이 기록에는 비용·예산·게임 효과가 없습니다. '{name}' 기술 자체의 현재 효과는 후속 기술의 선행 조건뿐입니다"
              "(설명문의 세수 효과는 코드에 없음)")
    code = str(state.country_idx_to_code[p]) if rec is not None else ""
    if rec is None:
        return JournalView(ENTRY_TITLE, name, code, "NOT_TRACKED", -1, "", -1, ref, cond,
                           "이 나라는 시험판을 켤 때 없던 나라라 기록 대상이 아닙니다", effect, "M5A_UNKNOWN_ENTRY")
    status = str(rec["status"])
    occ, acked = int(rec["occurred_week"]), int(rec["acked_week"])
    if status == PENDING:
        cause = "아직 열리지 않음 — " + _cause(state, p)
    elif status == MET_AT_START:
        cause = "시험판을 켤 때 이미 연구를 보유해 발생 주가 없습니다(알림 없음)"
    else:
        cause = f"'{name}' 연구 완료로 열렸습니다" + (f" — {week_label(state, acked)}에 확인함" if acked >= 0 else "")
    return JournalView(ENTRY_TITLE, name, code, status, occ, week_label(state, occ) if occ >= 0 else "", acked,
                       ref, cond, cause, effect, ack_block(state, p, p))


# ------------------------------------------------------------------------------------------ save envelope
MSG_NEEDS_OPT_IN = ("M5-A 역사 저널 시험판 저장입니다. 역사 저널 시험판을 명시적으로 켠 1957 격리 실행에서만 열 수 "
                    "있습니다(현재 게임은 그대로)")
MSG_PLAIN_BLOCK = "역사 저널 시험판 블록이 다른 저장 형식에 들어 있습니다. 열지 않고 파일도 바꾸지 않습니다"


_MARKER_KEYS = ("__experiment__", "__save_format__")


def raw_marks_envelope(raw: bytes) -> bool:
    """ETS-M5A-CIVIL-JOURNAL-R3: True if any top-level occurrence of an envelope marker in the raw save bytes carries
    this journal's value. Reads only the top-level keys and the two marker values (other values are skipped, no map is
    built), so a repeated marker cannot hide a journal envelope behind the value a dict would keep. Never raises."""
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
    """ETS-M5A-CIVIL-JOURNAL-R3: decode a journal save with the same options as the normal load, but check every map
    (envelope, player, game state, journal block, each record) for a repeated key before it becomes a dict. A repeated
    key, even with the same value, refuses the whole file. Without one the result equals the normal decode."""
    import msgpack
    from game.core.persistence import SaveLoadError

    try:
        return msgpack.unpackb(raw, raw=False, object_pairs_hook=_no_repeated_keys)
    except _RepeatedKey as exc:
        raise SaveLoadError(f"역사 저널 시험판 저장에 같은 키({exc.args[0]!r})가 두 번 이상 있습니다(손상). "
                            "열지 않고 파일도 바꾸지 않습니다") from None
    except Exception as exc:
        raise SaveLoadError("역사 저널 시험판 저장 데이터를 해독할 수 없습니다(손상)") from exc


def is_payload(payload: Any) -> bool:
    return isinstance(payload, dict) and (payload.get("__experiment__") == EXPERIMENT_TAG
                                          or payload.get("__save_format__") == EXPERIMENT_SAVE_FORMAT)


def wrap(core, inner: dict) -> dict:
    from game.core.persistence import SaveLoadError

    st = core.state
    if not is_on(st):
        raise SaveLoadError("역사 저널 시험판 저장은 시험판을 켠 1957 실행에서만 쓸 수 있습니다")
    p = int(getattr(core, "player_country_id", -1))
    if not (0 <= p < int(st.country_id.shape[0])):
        raise SaveLoadError("조작국이 정해지지 않아 역사 저널 시험판 저장을 쓸 수 없습니다")
    return {"__save_format__": EXPERIMENT_SAVE_FORMAT, "__experiment__": EXPERIMENT_TAG,
            "__experiment_version__": EXPERIMENT_VERSION, "base_format": BASE_FORMAT,
            "scenario_id": SCENARIO_1957, "geo_map_id": str(st.geo_map_id),
            "player": {"uid": int(st.country_uid[p]), "code": str(st.country_idx_to_code[p])},
            "state": inner}


def unwrap(env: dict, ctx) -> tuple[dict, dict]:
    """Check an envelope against the running session's context: (inner payload, player record)."""
    from game.core.persistence import SaveLoadError

    if ctx is None or not getattr(ctx, "opt_in", False) or getattr(ctx, "kind", "") != CONTEXT_KIND:
        raise SaveLoadError(MSG_NEEDS_OPT_IN)
    if env.get("__experiment__") != EXPERIMENT_TAG or not _int(env.get("__save_format__")) \
            or env.get("__save_format__") != EXPERIMENT_SAVE_FORMAT:
        raise SaveLoadError("알 수 없는 역사 저널 시험판 저장 형식입니다")
    # R2: version numbers are plain integers only (True == 1 and 6.0 == 6 in Python; neither is accepted)
    if not _int(env.get("__experiment_version__")) or env.get("__experiment_version__") != EXPERIMENT_VERSION \
            or not _int(env.get("base_format")) or env.get("base_format") != BASE_FORMAT:
        raise SaveLoadError("지원하지 않는 역사 저널 시험판 저장 판입니다")
    if env.get("scenario_id") != SCENARIO_1957 or ctx.scenario_id != SCENARIO_1957:
        raise SaveLoadError(f"다른 시나리오의 역사 저널 시험판 저장입니다({env.get('scenario_id')!r})")
    if env.get("geo_map_id") != ctx.geo_map_id:
        raise SaveLoadError("다른 지도의 역사 저널 시험판 저장입니다")
    inner, player = env.get("state"), env.get("player")
    if not isinstance(inner, dict) or not _int(inner.get("__save_format__")) \
            or inner.get("__save_format__") != BASE_FORMAT or not inner.get("m5a_journal") \
            or any(inner.get(n) for n in ("pol21", "m43_farm", "m44_treaty", "m45_relief")):
        raise SaveLoadError("역사 저널 시험판 저장의 게임 상태가 형식 6 + 시험판 블록이 아닙니다(손상)")
    if not isinstance(player, dict) or not _int(player.get("uid")) or not isinstance(player.get("code"), str):
        raise SaveLoadError("역사 저널 시험판 저장의 조작국 기록이 없습니다(손상)")
    return inner, player


def resolve_player(state, player: dict) -> int:
    from game.core.persistence import SaveLoadError

    rows = np.nonzero(np.asarray(state.country_uid, dtype=np.int64) == int(player["uid"]))[0].tolist()
    if len(rows) != 1 or str(state.country_idx_to_code[int(rows[0])]) != player["code"]:
        raise SaveLoadError(f"역사 저널 시험판 저장의 조작국 UID {player['uid']}를 상태에서 찾을 수 없습니다")
    return int(rows[0])
