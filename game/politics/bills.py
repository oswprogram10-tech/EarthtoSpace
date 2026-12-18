"""M4-2.1C bills (design v4.4 8.3.29-8.3.42, 11.8.6): one law change of the 23 priority categories at a time,
proposed only by the player's own country, through the four legal stages of 8.3.39, kept apart:

    PROPOSED -> DELIBERATION (4 weeks, deterministic) -> interest-group SUPPORT determination
             -> AWAITING_APPROVAL (final approval by the regime's authority) -> APPROVED -> IMPLEMENTED (next week,
                atomic write; the existing effect handler reads the law from then on)

and the terminal outcomes DEADLOCKED (3 failed negotiations in a row, 8.3.29; the category may not be proposed again
for 26 weeks, 8.3.30), WITHDRAWN (by the player) and FAILED (the change no longer validates at implementation;
nothing is written). Experimental, OFF by default: the block lives in ``SimState.pol21["bills"]`` and only exists
when the M4-2.1B runtime is on (1836 isolated run).

Support is not approval (ETS-M421BC-FIX):
- The interest-group support determination is the 8.3.39 minimal proxy: every IG with a position weighs in with its
  power share (SUPPORTED / OPPOSED / UNDETERMINED). It is NOT a legislature vote and NOT party seats: there are no
  party entities (M4-6) and no legal quorum number in the canon, so none is invented. OPPOSED or UNDETERMINED is a
  failed negotiation.
- Final approval belongs to the regime's authority (8.3.39: vote / monarch's sanction / council by regime). The
  canon has no executable rule for any A01/A02/A03 combination yet (data/politics/approval_authority_2_1c.json), so
  a supported bill waits at AWAITING_APPROVAL with that reason: never approved, never implemented by IG support
  alone, no failure counted, no cost, the law unchanged. Only an explicit SYNTHETIC institution fixture from a test
  profile (pol21 ``institution_fixture``, synthetic: true, stored by permanent country UID) may stand in for the
  authority in tests and isolated demos.

Preferences (P1): an IG's position is the R4 change dS (8.3.42) of its members' ideology distribution (M4-2.1B
``ig_ideo``, neutral excluded) and, with weight 0.35, of its leader's ideology when one is recorded. Preferences come
from the approved 2E canon (E2S-R2E-STATIC-01, verified against its pinned SHA-256), or, without it, the
in-repository A r6 D+ matrix only (B, C and D bills are then locked). The source and its hash are pinned on the bill
when it is proposed; the support determination uses only that same source. If it is missing or different (e.g. a
save resumed without the 2E file), the determination pauses with the reason shown: no failure is counted, nothing
changes, and the bill never silently falls back to the A group.

The UI and the AI read the same support rows and the same eligibility answers (``BillsView``), and the engine
refuses a command with the same code.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from game.core.constants import LAW_SLOT_EXECUTIVE, LAW_SLOT_GOVERNMENT_FORM, LAW_SLOT_LEGISLATURE
from game.politics import pol21 as _p21
from game.politics.political_preferences import reform_stance
from game.politics.registry import allowed_law_values, registry

SUPPORT_PATH = Path(__file__).resolve().parents[2] / "data" / "politics" / "law_support_2_1c.json"
AUTHORITY_PATH = Path(__file__).resolve().parents[2] / "data" / "politics" / "approval_authority_2_1c.json"
ENV_R2E_ZIP = "ETS_R2E_ZIP"
BLOCK_VERSION = 2  # 2: support separated from final approval, pinned preference source

PROPOSED, DELIBERATION, AWAITING, APPROVED = "PROPOSED", "DELIBERATION", "AWAITING_APPROVAL", "APPROVED"
IMPLEMENTED, DEADLOCKED, WITHDRAWN, FAILED = "IMPLEMENTED", "DEADLOCKED", "WITHDRAWN", "FAILED"
ACTIVE_STAGES = (PROPOSED, DELIBERATION, AWAITING, APPROVED)
STAGES = (PROPOSED, DELIBERATION, AWAITING, APPROVED, IMPLEMENTED, DEADLOCKED, WITHDRAWN, FAILED)
STAGE_KO = {PROPOSED: "발의", DELIBERATION: "심의·협상", AWAITING: "최종 승인 대기", APPROVED: "최종 승인",
            IMPLEMENTED: "시행", DEADLOCKED: "교착(종료)", WITHDRAWN: "철회", FAILED: "시행 실패"}

# interest-group support determination (8.3.39 minimal proxy; not a vote, not seats)
SUPPORTED, OPPOSED, UNDETERMINED = "SUPPORTED", "OPPOSED", "UNDETERMINED"
SUPPORT_KO = {SUPPORTED: "지지", OPPOSED: "반대", UNDETERMINED: "판정 불가(입장 없음·동률)"}

# eligibility codes (engine rejection reason = code; the Korean text is the same for UI and AI)
OK = "OK"
REASON_KO = {
    "RUNTIME_OFF": "2.1C 법안 기능이 꺼져 있습니다(격리 실행에서만 켤 수 있음)",
    "NOT_PLAYER": "플레이어가 직접 운영하는 국가만 법안을 발의할 수 있습니다(AI·다른 나라는 발의하지 않음)",
    "BAD_COUNTRY": "없는 국가입니다",
    "UNKNOWN_LAW": "등록부에 없는 법률 ID입니다",
    "NOT_PRIORITY": "2.1C 우선 23개 법률 범주 밖입니다",
    "CATEGORY_LOCKED": "이 범주는 잠겨 있습니다",
    "PREF_SOURCE_MISSING": "이해집단 선호 원천이 없어 지지를 판정할 수 없습니다",
    "PREF_SOURCE_CHANGED": "발의 때 고정한 선호 원천과 지금 원천의 해시가 다릅니다(판정 멈춤)",
    "AUTHORITY_UNDEFINED": "최종 승인권 규칙이 정의되지 않아 승인 대기 중입니다(이해집단 지지만으로 승인·시행하지 않음)",
    "GATE_010": "010 관문: 지도·저장·정치 자료 정합성이 확인되지 않아 정치 법안을 열 수 없습니다",
    "SAME_AS_CURRENT": "현행법과 같은 선택지입니다(재제정 없음)",
    "OPTION_NOT_ALLOWED": "이 법 칸에 둘 수 없는 값입니다",
    "BILL_ACTIVE": "이미 진행 중인 법안이 있습니다(한 번에 한 법안)",
    "COOLDOWN": "교착 후 26주 재발의 제한 중입니다",
    "LEGACY_ACTIVE": "R01: 같은 칸의 기존 경로 제정이 진행 중입니다(진척 승계 없음)",
    "NO_SUCH_BILL": "철회할 진행 중 법안이 없습니다",
    "CIVIL_DEADLOCK": "정치적 교착(정치운동·헌정 전환 시험) 중이라 입법 절차가 멈췄습니다(해소되면 그 자리에서 재개)",
    "R01_USE_BILL": "R01: 2.1C가 켜진 동안 이 법 칸은 법안 4단계로만 바꿀 수 있습니다(기존 즉시 제정 경로 닫힘)",
}


class BillError(ValueError):
    """A bills block that cannot be used; str() is a Korean reason."""


@lru_cache(maxsize=1)
def balance() -> dict:
    return _p21.balance()["bill"]


@lru_cache(maxsize=1)
def support_table() -> tuple[dict, ...]:
    doc = json.loads(SUPPORT_PATH.read_text(encoding="utf-8"))
    rows = tuple(doc["categories"])
    reg = registry()
    for r in rows:
        cat = reg.category(r["category"])
        if cat.slot != int(r["slot"]) or r["status"] not in ("SUPPORTED", "LOCKED"):
            raise BillError(f"지원표 {r['category']} 행이 등록부와 다릅니다")
    return rows


def _row_of_slot() -> dict[int, dict]:
    return {int(r["slot"]): r for r in support_table()}


def managed_slots() -> frozenset[int]:
    """The 23 priority categories' slots: while 2.1C is on, only bills change them (R01)."""
    return frozenset(_row_of_slot())


# ----------------------------------------------------------------------------------------------- preferences
@dataclass(frozen=True)
class PrefSource:
    name: str  # "2E" or "A_r6"
    groups: frozenset[str]
    law_col: dict[str, int]
    score: np.ndarray  # float64[36, n_laws] in registry ideology order
    valid: np.ndarray  # bool[36, n_laws]
    sha256: str  # the verified canon file the scores came from (2E ZIP / approved A r6 release)
    missing_reason: str

    @property
    def pin(self) -> dict:
        return {"name": self.name, "sha256": self.sha256}


def _law_list() -> list[str]:
    return [o.id for c in registry().categories for o in c.options]


def r2e_zip_path() -> Path:
    from game.politics.r2e_static import DEFAULT_ZIP_PATH

    env = os.environ.get(ENV_R2E_ZIP, "")
    return Path(env) if env else DEFAULT_ZIP_PATH


def _stamp(path_str: str) -> tuple:
    """What is at the 2E location right now (so a file removed, replaced or restored mid-session is seen)."""
    try:
        st = os.stat(path_str)
    except OSError:
        return (False, -1, -1)
    return (os.path.isfile(path_str), int(st.st_size), int(st.st_mtime_ns))


@lru_cache(maxsize=8)
def _found_sha(path_str: str, stamp: tuple) -> str:
    """SHA-256 of the file found at the 2E location ("" when there is none or it cannot be read)."""
    if not stamp[0]:
        return ""
    try:
        return hashlib.sha256(Path(path_str).read_bytes()).hexdigest()
    except OSError:
        return ""


@lru_cache(maxsize=8)
def _pref_source_at(path_str: str, stamp: tuple = ()) -> PrefSource:
    laws = _law_list()
    col = {lid: j for j, lid in enumerate(laws)}
    score = np.zeros((_p21.N_IDEO, len(laws)), dtype=np.float64)
    valid = np.zeros((_p21.N_IDEO, len(laws)), dtype=bool)
    try:
        from game.politics.r2e_static import (
            R2E_ZIP_SHA256, build_r2e_bundle, decode_r2e_bundle, encode_r2e_bundle,
        )

        b = decode_r2e_bundle(encode_r2e_bundle(build_r2e_bundle(path_str)))  # verifies the pinned SHA-256 first
        rows = np.asarray(b.ideology_ordinal, dtype=np.int64)
        for j, lid in enumerate(b.law_ids):
            if lid in col:
                score[rows, col[lid]] = b.score_x2[:, j].astype(np.float64) / 2.0
                valid[rows, col[lid]] = b.valid[:, j]
        return PrefSource("2E", frozenset("ABCD"), col, score, valid, R2E_ZIP_SHA256, "")
    except Exception as exc:  # noqa: BLE001 - absent or not the approved bytes: fall back, and say so
        why = f"승인 2E ZIP(E2S-R2E-STATIC-01)을 쓸 수 없음({type(exc).__name__}: {str(exc)[:120]})"
    a = _a_r6_source()
    return PrefSource(a.name, a.groups, a.law_col, a.score, a.valid, a.sha256, why + " → B·C·D군 법안 선호 판정 잠금")


@lru_cache(maxsize=1)
def _a_r6_source() -> PrefSource:
    """The in-repository A r6 D+ matrix (1,656 cells), verified against the approved r6 release hashes."""
    from game.politics.static_bundle import APPROVED_R6_ZIP_SHA256, compile_static

    laws = _law_list()
    col = {lid: j for j, lid in enumerate(laws)}
    score = np.zeros((_p21.N_IDEO, len(laws)), dtype=np.float64)
    valid = np.zeros((_p21.N_IDEO, len(laws)), dtype=bool)
    _reg, m, _sh = compile_static()  # verifies the in-repository A r6 bytes
    rows = np.asarray([m.ideology_index(i) for i in _p21.ideology_ids()], dtype=np.int64)
    for j, lid in enumerate(m.law_ids):
        score[:, col[lid]] = m.score[rows, j].astype(np.float64)
        valid[:, col[lid]] = m.valid[rows, j]
    return PrefSource("A_r6", frozenset("A"), col, score, valid, APPROVED_R6_ZIP_SHA256, "")


def pref_source() -> PrefSource:
    path = str(r2e_zip_path())
    return _pref_source_at(path, _stamp(path))


def pin_status(pin: dict) -> tuple[PrefSource | None, str, str]:
    """(source, reason code, what was found) for the exact source pinned on a bill. Never another source in its
    place. MISSING = no file at the 2E location; CHANGED = a file (or a pin) whose SHA-256 is not the pinned one."""
    name, sha = str(pin.get("name", "")), str(pin.get("sha256", ""))
    if name == "A_r6":
        src = _a_r6_source()  # always in the repository, independent of whether the 2E file is present
    elif name == "2E":
        path = str(r2e_zip_path())
        stamp = _stamp(path)
        src = _pref_source_at(path, stamp)
        if src.name != "2E":
            found = _found_sha(path, stamp)
            if not found:
                return None, "PREF_SOURCE_MISSING", "파일 없음"
            if found != sha:
                return None, "PREF_SOURCE_CHANGED", f"다른 파일 SHA-256 {found}"
            return None, "PREF_SOURCE_MISSING", "같은 해시의 파일이지만 읽기·검증 실패"
    else:
        return None, "PREF_SOURCE_MISSING", f"알 수 없는 원천 {name!r}"
    if src.sha256 != sha:
        return None, "PREF_SOURCE_CHANGED", f"지금 원천 SHA-256 {src.sha256}"
    return src, OK, ""


def source_for_pin(pin: dict) -> tuple[PrefSource | None, str]:
    src, why, _found = pin_status(pin)
    return src, why


def _group_of(slot: int) -> str:
    return registry().category(slot).group


# ----------------------------------------------------------------------------------------------- block
def init_block(state) -> None:
    if not state.pol21:
        raise BillError("2.1C는 2.1B 정치 런타임이 켜진 상태에서만 쓸 수 있습니다")
    state.pol21["bills"] = {"version": BLOCK_VERSION, "next_bill_id": 1, "bills": [], "ledger": [], "cooldown": []}


def is_on(state) -> bool:
    d = getattr(state, "pol21", None)
    return bool(d) and "bills" in d


def _block(state) -> dict:
    return state.pol21["bills"]


def _log(block: dict, week: int, bill_id: int, event: str, detail: dict | None = None) -> None:
    block["ledger"].append({"seq": len(block["ledger"]) + 1, "week": int(week), "bill_id": int(bill_id),
                            "event": event, "detail": detail or {}})


@lru_cache(maxsize=1)
def authority_table() -> dict:
    doc = json.loads(AUTHORITY_PATH.read_text(encoding="utf-8"))
    reg = registry()
    for key, slot in (("a02_ko", LAW_SLOT_EXECUTIVE), ("a03_ko", LAW_SLOT_LEGISLATURE)):
        if set(doc[key]) != {o.id for o in reg.category(slot).options}:
            raise BillError(f"승인권 표 {key}가 등록부 선택지와 다릅니다")
    if doc.get("executable") is not False:
        raise BillError("승인권 표: 정본에 실행 가능한 승인 규칙이 없으므로 executable은 false여야 합니다")
    return doc


def institution_of(state, c: int) -> dict:
    """The country's A01/A02/A03 option ids (the regime that holds final approval) and the design's labels."""
    reg = registry()
    out: dict = {}
    for key, slot in (("a01", LAW_SLOT_GOVERNMENT_FORM), ("a02", LAW_SLOT_EXECUTIVE), ("a03", LAW_SLOT_LEGISLATURE)):
        o = reg.option_at(slot, int(state.country_laws[c, slot])) if state.country_laws.shape[1] > slot else None
        out[key] = o.id if o is not None else ""
    t = authority_table()
    out["label"] = f"{t['a02_ko'].get(out['a02'], '미상')} / {t['a03_ko'].get(out['a03'], '미상')}"
    return out


def approval_authority(state, c: int) -> dict:
    """Who may give final approval and whether that can be executed now. Real data: never (fail-closed)."""
    inst = institution_of(state, c)
    fx = (state.pol21.get("institution_fixture") or {}).get("countries", {})
    row = fx.get(str(int(state.country_uid[c])))
    if row is not None:
        return {"executable": True, "authority": row["authority"], "rule": row["rule"],
                "source": state.pol21["institution_fixture"]["source"], "institution": inst, "reason": ""}
    return {"executable": False, "authority": inst["label"], "rule": "", "source": "undefined",
            "institution": inst, "reason": authority_table()["reason_ko"]}


def body_of(state, c: int) -> str:
    """Display text of the regime that holds final approval (no decision is derived from it)."""
    return institution_of(state, c)["label"]


def gate_010(state) -> list[str]:
    """M42-010 / FX-N02 consistency before political UI is opened (11.8.6): the bound map, its static
    fingerprint, the restored or saved map markers, names, and the politics data must all check out."""
    out: list[str] = []
    n_c = int(state.country_id.shape[0])
    if not state.geo_map_id or state.province_uid.shape[0] == 0 or not state.geo_static_hash:
        out.append("지도(지리) 자료가 묶여 있지 않습니다")
    if not state.map_markers:
        out.append("지도 표식이 없습니다(FX-N02 복원 실패 또는 누락)")
    else:
        codes = set(state.region_idx_to_code)
        tags = set(state.country_idx_to_code)
        bad = [m for m in state.map_markers if m.get("region") not in codes
               or (m.get("kind") == "capital" and m.get("owner") not in tags)]
        if bad:
            out.append(f"지역·국가와 맞지 않는 지도 표식 {len(bad)}개")
    if len(state.country_idx_to_code) != n_c or len(state.country_display_names) != n_c:
        out.append("국가 코드·이름 수가 국가 수와 다릅니다")
    from game.politics.registry import politics_errors

    if politics_errors(state):
        out.append("법률·이해집단 자료 검증 오류")
    if _p21.errors(state):
        out.append("정치 런타임 자료 검증 오류")
    return out


def _cooldown_until(block: dict, c: int, cat: str) -> int:
    best = -1
    for cc, cat_id, until in block["cooldown"]:
        if int(cc) == c and cat_id == cat:
            best = max(best, int(until))
    return best


def active_bill(state, c: int) -> dict | None:
    for b in _block(state)["bills"]:
        if int(b["country"]) == c and b["stage"] in ACTIVE_STAGES:
            return b
    return None


def eligibility(state, c: int, law_id: str, is_player: bool) -> tuple[str, str]:
    """(code, Korean reason) for proposing ``law_id`` in country ``c``. OK = may propose. The same answer is
    given to the UI (player) and the AI (never the player: NOT_PLAYER), and the engine refuses with the code."""
    if not is_on(state):
        return "RUNTIME_OFF", REASON_KO["RUNTIME_OFF"]
    if not is_player:
        return "NOT_PLAYER", REASON_KO["NOT_PLAYER"]
    return _eligibility_core(state, c, law_id)


def _eligibility_core(state, c: int, law_id: str, gate: list[str] | None = None) -> tuple[str, str]:
    n_c = int(state.country_id.shape[0])
    if not (0 <= c < n_c):
        return "BAD_COUNTRY", REASON_KO["BAD_COUNTRY"]
    reg = registry()
    try:
        opt = reg.option(law_id)
    except KeyError:
        return "UNKNOWN_LAW", REASON_KO["UNKNOWN_LAW"]
    row = _row_of_slot().get(int(opt.slot))
    if row is None or opt.id != law_id:
        return "NOT_PRIORITY", REASON_KO["NOT_PRIORITY"]
    if row["status"] != "SUPPORTED":
        return "CATEGORY_LOCKED", f"{REASON_KO['CATEGORY_LOCKED']}: {row['reason']}"
    src = pref_source()
    if _group_of(int(opt.slot)) not in src.groups:
        return "PREF_SOURCE_MISSING", f"{REASON_KO['PREF_SOURCE_MISSING']}: {src.missing_reason}"
    g = gate_010(state) if gate is None else gate
    if g:
        return "GATE_010", f"{REASON_KO['GATE_010']}: {'; '.join(g)}"
    cur = int(state.country_laws[c, opt.slot])
    if cur == int(opt.value):
        return "SAME_AS_CURRENT", REASON_KO["SAME_AS_CURRENT"]
    if int(opt.value) not in allowed_law_values(int(opt.slot)):
        return "OPTION_NOT_ALLOWED", REASON_KO["OPTION_NOT_ALLOWED"]
    block = _block(state)
    if active_bill(state, c) is not None:
        return "BILL_ACTIVE", REASON_KO["BILL_ACTIVE"]
    until = _cooldown_until(block, c, row["category"])
    if until > int(state.current_week):
        return "COOLDOWN", f"{REASON_KO['COOLDOWN']}({until}주까지)"
    if int(state.country_enacting_law_option[c]) >= 0 and int(state.country_enacting_law_id[c]) == int(opt.slot):
        return "LEGACY_ACTIVE", REASON_KO["LEGACY_ACTIVE"]
    return OK, "발의할 수 있습니다"


def legacy_command_block(state, law_id: str) -> str | None:
    """R01: while 2.1C is on, the old immediate StartLawCommand path may not change a managed slot (for any
    country, player or AI). Returns the rejection code or None."""
    if not is_on(state):
        return None
    reg = registry()
    try:
        opt = reg.option(law_id)
    except KeyError:
        return None
    slots = {int(opt.slot)}
    for comp in reg.composites:
        if comp.id == law_id or reg.aliases.get(law_id) == comp.id:
            slots |= {int(o.slot) for o in comp.maps_to}
    return "R01_USE_BILL" if slots & managed_slots() else None


# ----------------------------------------------------------------------------------------------- commands
def propose(state, c: int, law_id: str, is_player: bool) -> tuple[str, str, int]:
    """Apply a proposal: (code, reason, bill_id). A refusal changes nothing."""
    code, why = eligibility(state, c, law_id, is_player)
    if code != OK:
        return code, why, -1
    block = _block(state)
    opt = registry().option(law_id)
    cur_v = int(state.country_laws[c, opt.slot])
    cur_opt = registry().option_at(int(opt.slot), cur_v)
    bid = int(block["next_bill_id"])
    block["next_bill_id"] = bid + 1
    week = int(state.current_week)
    inst = institution_of(state, c)
    pin = pref_source().pin  # P1: the support determination will use exactly this source
    bill = {"bill_id": bid, "country": int(c), "country_uid": int(state.country_uid[c]),
            "category": opt.category_id, "slot": int(opt.slot), "law_id": opt.id, "value": int(opt.value),
            "from_law_id": cur_opt.id if cur_opt is not None else "", "from_value": cur_v,
            "stage": PROPOSED, "proposed_week": week, "stage_week": week, "progress": 0, "round": 1,
            "failures": 0, "institution": inst, "pref": pin, "paused": "", "cost": 0.0,
            "last_support": None, "authority": None, "result": ""}
    block["bills"].append(bill)
    _log(block, week, bid, "PROPOSED", {"law_id": opt.id, "from": bill["from_law_id"], "institution": inst["label"],
                                        "pref": pin, "cost": 0.0, "cost_note": "비용 미정(8.3.30): 0"})
    return OK, "발의했습니다", bid


def withdraw(state, c: int, bill_id: int, is_player: bool) -> tuple[str, str]:
    if not is_on(state):
        return "RUNTIME_OFF", REASON_KO["RUNTIME_OFF"]
    if not is_player:
        return "NOT_PLAYER", REASON_KO["NOT_PLAYER"]
    b = active_bill(state, c)
    if b is None or int(b["bill_id"]) != int(bill_id):
        return "NO_SUCH_BILL", REASON_KO["NO_SUCH_BILL"]
    b["stage"] = WITHDRAWN
    b["stage_week"] = int(state.current_week)
    b["result"] = "플레이어가 철회"
    _log(_block(state), int(state.current_week), int(bill_id), "WITHDRAWN")
    return OK, "철회했습니다"


# ----------------------------------------------------------------------------------------------- votes
def ig_positions(state, c: int, law_id: str, from_law_id: str, src: PrefSource | None = None) -> list[dict]:
    """Every IG's R4 position on changing from_law_id -> law_id (None = no position)."""
    src = pref_source() if src is None else src
    d = state.pol21
    j_new = src.law_col[law_id]
    j_cur = src.law_col.get(from_law_id, -1)
    dS = np.zeros(_p21.N_IDEO, dtype=np.float64)
    ok = np.zeros(_p21.N_IDEO, dtype=bool)
    for i in range(_p21.N_IDEO):
        cs = float(src.score[i, j_cur]) if j_cur >= 0 else 0.0
        cv = bool(src.valid[i, j_cur]) if j_cur >= 0 else False
        v, kind = reform_stance(float(src.score[i, j_new]), bool(src.valid[i, j_new]), cs, cv)
        dS[i] = v
        ok[i] = kind != "abstain"
    lw = float(_p21.balance()["ig"]["leader_weight"])
    power = d["ig_power"][c]
    tot = float(power.sum())
    out: list[dict] = []
    for g in range(_p21.N_IG):
        dist = d["ig_ideo"][c, g]
        tw = float(dist.sum())
        m = dist[: _p21.N_IDEO]
        vw = float(m[ok].sum())
        members = float((m[ok] * dS[ok]).sum() / vw) if vw > 0 else None
        cover = vw / tw if tw > 0 else 0.0
        lead = int(d["leader"][c, g])
        leader = float(dS[lead]) if lead >= 0 and ok[lead] else None
        if members is not None and leader is not None:
            stance = (1.0 - lw) * members + lw * leader
        elif members is not None:
            stance = members
        else:
            stance = leader  # no member position: only a recorded leader speaks (None when there is none)
        out.append({"ig": _p21._static()["ig_ids"][g], "weight": float(power[g] / tot) if tot > 0 else 0.0,
                    "stance": stance, "coverage": cover, "leader": lead})
    return out


def ig_support(state, c: int, law_id: str, from_law_id: str, src: PrefSource | None = None) -> dict:
    """Interest-group support determination (8.3.39 minimal proxy): power shares of the IGs that take a position.
    Not a legislature vote and not party seats; no quorum number is invented (the legal quorum belongs to the
    final-approval authority, which is not defined yet)."""
    src = pref_source() if src is None else src
    pos = ig_positions(state, c, law_id, from_law_id, src)
    yes = float(sum(p["weight"] for p in pos if p["stance"] is not None and p["stance"] > 0))
    no = float(sum(p["weight"] for p in pos if p["stance"] is not None and p["stance"] < 0))
    outcome = UNDETERMINED if yes == no else (SUPPORTED if yes > no else OPPOSED)
    return {"kind": "ig_support", "outcome": outcome, "support": yes, "oppose": no,
            "no_position": max(0.0, 1.0 - yes - no) if pos else 0.0, "source": src.name, "source_sha256": src.sha256,
            "positions": [{"ig": p["ig"], "w": p["weight"], "s": p["stance"]} for p in pos if p["weight"] > 0]}


# ----------------------------------------------------------------------------------------------- weekly
def _implement(state, b: dict) -> tuple[bool, str]:
    """Stage -> validate -> commit. On failure nothing is written."""
    c, slot, val = int(b["country"]), int(b["slot"]), int(b["value"])
    if not (0 <= c < int(state.country_id.shape[0])) or int(state.country_uid[c]) != int(b["country_uid"]):
        return False, "발의 국가를 찾을 수 없습니다"
    if int(state.country_laws[c, slot]) != int(b["from_value"]):
        return False, "발의 후 현행법이 바뀌었습니다(새 법안으로 다시 발의)"
    if val not in allowed_law_values(slot):
        return False, REASON_KO["OPTION_NOT_ALLOWED"]
    staged = state.country_laws.copy()
    staged[c, slot] = np.int16(val)
    trial = copy.copy(state)  # shallow: only the law table differs
    trial.country_laws = staged
    from game.politics.registry import politics_errors

    errs = politics_errors(trial)
    if errs:
        return False, "; ".join(errs[:2])
    state.country_laws[c, slot] = np.int16(val)  # commit: one element, after every check passed
    return True, ""


def _pin_gate(block: dict, b: dict, week: int, events: list[dict], step: str) -> PrefSource | None:
    """P1 gate before any step that rests on the pinned preference input (the support determination, and the
    implementation of an approved bill). Missing / different input: the bill stays where it is (stage, approval,
    failures, cost, law and treasury untouched) and the reason is recorded once per change of reason."""
    src, why, found = pin_status(b["pref"])
    if src is None:
        if b["paused"] != why:
            b["paused"] = why
            _log(block, week, int(b["bill_id"]), "PAUSED",
                 {"reason": why, "pref": b["pref"], "found": found, "stage": b["stage"], "step": step})
            events.append({"type": "BILL_PAUSED", "country_id": int(b["country"]), "bill_id": int(b["bill_id"]),
                           "reason": why, "stage": b["stage"]})
        return None
    if b["paused"]:
        _log(block, week, int(b["bill_id"]), "RESUMED", {"after": b["paused"], "stage": b["stage"], "step": step})
        b["paused"] = ""
    return src


def advance_week(state) -> list[dict]:
    """Bills of every country, in bill-id order (never country order)."""
    if not is_on(state):
        return []
    block = _block(state)
    week = int(state.current_week)
    events: list[dict] = []
    weeks = int(balance()["deliberation_weeks"])
    max_fail = int(balance()["max_negotiation_failures"])
    cool = int(balance()["renegotiation_cooldown_weeks"])
    civil = "civil" in state.pol21
    for b in sorted(block["bills"], key=lambda x: int(x["bill_id"])):
        stage = b["stage"]
        bid = int(b["bill_id"])
        if civil and stage in ACTIVE_STAGES:
            # ETS-M44-CIVIL-TRANSITION: while a movement of the country is in political deadlock the legislative
            # process stands still (nothing advances, nothing is counted or charged); it resumes where it stopped.
            from game.politics.civil_transition import bill_block

            blk = bill_block(state, int(b["country"]))
            if blk:
                if b["paused"] != blk:
                    b["paused"] = blk
                    _log(block, week, bid, "PAUSED", {"reason": blk, "stage": stage, "step": "civil_deadlock"})
                    events.append({"type": "BILL_PAUSED", "country_id": int(b["country"]), "bill_id": bid,
                                   "reason": blk, "stage": stage})
                continue
            if b["paused"] == "CIVIL_DEADLOCK":
                _log(block, week, bid, "RESUMED", {"after": "CIVIL_DEADLOCK", "stage": stage, "step": "civil_deadlock"})
                b["paused"] = ""
        if stage == PROPOSED and int(b["stage_week"]) < week:
            # the proposal stays visible as PROPOSED for the week it was made; deliberation starts the next week
            b["stage"], b["stage_week"], b["progress"] = DELIBERATION, week, 0
            _log(block, week, bid, "DELIBERATION_START", {"round": int(b["round"])})
            stage = DELIBERATION
        if stage == DELIBERATION:
            b["progress"] = min(int(b["progress"]) + 1, weeks)
            if b["progress"] >= weeks:
                src = _pin_gate(block, b, week, events, "support")
                if src is None:
                    continue  # P1: the pinned input is not available (or not the same bytes): stop, count nothing
                t = ig_support(state, int(b["country"]), b["law_id"], b["from_law_id"], src)
                b["last_support"] = {k: t[k] for k in ("kind", "outcome", "support", "oppose", "no_position", "source",
                                                       "source_sha256")}
                _log(block, week, bid, "IG_SUPPORT", dict(b["last_support"]))
                if t["outcome"] == SUPPORTED:
                    b["stage"], b["stage_week"] = AWAITING, week
                    _log(block, week, bid, "AWAITING_APPROVAL")
                    stage = AWAITING
                else:
                    b["failures"] = int(b["failures"]) + 1
                    _log(block, week, bid, "NEGOTIATION_FAILED", {"outcome": t["outcome"], "failures": b["failures"]})
                    if b["failures"] >= max_fail:
                        b["stage"], b["stage_week"] = DEADLOCKED, week
                        b["result"] = f"연속 {max_fail}회 협상 실패(이해집단 {SUPPORT_KO[t['outcome']]})"
                        block["cooldown"].append([int(b["country"]), b["category"], week + cool])
                        block["cooldown"].sort()
                        _log(block, week, bid, "DEADLOCKED", {"cooldown_until": week + cool})
                        events.append({"type": "BILL_DEADLOCKED", "country_id": int(b["country"]), "bill_id": bid,
                                       "reason": b["result"]})
                    else:
                        b["round"] = int(b["round"]) + 1
                        b["progress"] = 0
                        _log(block, week, bid, "DELIBERATION_START", {"round": int(b["round"])})
        if stage == AWAITING:
            auth = approval_authority(state, int(b["country"]))
            summary = {k: auth[k] for k in ("executable", "authority", "rule", "source")}
            if auth["executable"] and auth["rule"] == "approve_if_supported":
                b["authority"] = summary
                b["stage"], b["stage_week"] = APPROVED, week
                _log(block, week, bid, "FINAL_APPROVAL", summary)
                events.append({"type": "BILL_APPROVED", "country_id": int(b["country"]), "bill_id": bid,
                               "law_id": b["law_id"], "authority": auth["authority"]})
            elif b["authority"] != summary:
                # fail-closed: no executable authority -> the bill waits; nothing is approved, counted or charged
                b["authority"] = summary
                b["result"] = auth["reason"]
                _log(block, week, bid, "AUTHORITY_PENDING", dict(summary, reason="AUTHORITY_UNDEFINED"))
                events.append({"type": "BILL_AWAITING_APPROVAL", "country_id": int(b["country"]), "bill_id": bid,
                               "reason": "AUTHORITY_UNDEFINED"})
            continue
        if stage == APPROVED and int(b["stage_week"]) < week:
            if _pin_gate(block, b, week, events, "implement") is None:
                continue  # approval is kept as it is; implemented once, without a new approval, when the input is back
            ok, why = _implement(state, b)
            b["stage_week"] = week
            if ok:
                b["stage"] = IMPLEMENTED
                b["result"] = "시행"
                _log(block, week, bid, "IMPLEMENTED", {"slot": int(b["slot"]), "value": int(b["value"])})
                events.append({"type": "BILL_IMPLEMENTED", "country_id": int(b["country"]), "bill_id": bid,
                               "law_id": b["law_id"]})
            else:
                b["stage"] = FAILED
                b["result"] = why
                _log(block, week, bid, "FAILED", {"reason": why})
                events.append({"type": "BILL_FAILED", "country_id": int(b["country"]), "bill_id": bid, "reason": why})
    return events


# ----------------------------------------------------------------------------------------------- save / hash / check
def _plain(x):
    """JSON / msgpack safe copy (floats stay floats, numpy scalars become Python)."""
    return json.loads(json.dumps(x, sort_keys=True))


def encode(block: dict) -> dict:
    return _plain(block)


def decode(raw) -> dict:
    if not isinstance(raw, dict) or int(raw.get("version", 0)) != BLOCK_VERSION:
        raise BillError("법안 저장 블록 형식이 아닙니다")
    for k in ("next_bill_id", "bills", "ledger", "cooldown"):
        if k not in raw:
            raise BillError(f"법안 저장 블록에 '{k}'가 없습니다")
    return _plain(raw)


def hash_update(h, block: dict) -> None:
    h.update(b"bills")
    h.update(json.dumps(block, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def errors(state) -> list[str]:
    if not is_on(state):
        return []
    block = _block(state)
    out: list[str] = []
    n_c = int(state.country_id.shape[0])
    ids = [int(b.get("bill_id", -1)) for b in block["bills"]]
    if len(set(ids)) != len(ids) or (ids and (min(ids) < 1 or max(ids) >= int(block["next_bill_id"]))):
        out.append("법안 ID가 중복되었거나 다음 ID보다 큽니다")
    active: dict[int, int] = {}
    reg = registry()
    for b in block["bills"]:
        if b.get("stage") not in STAGES:
            out.append(f"법안 {b.get('bill_id')}: 없는 단계 {b.get('stage')!r}")
            continue
        c = int(b.get("country", -1))
        if not (0 <= c < n_c):
            out.append(f"법안 {b.get('bill_id')}: 없는 국가 {c}")
            continue
        try:
            opt = reg.option(b["law_id"])
        except KeyError:
            out.append(f"법안 {b.get('bill_id')}: 없는 법률 {b.get('law_id')}")
            continue
        if int(opt.slot) != int(b["slot"]) or int(opt.value) != int(b["value"]):
            out.append(f"법안 {b.get('bill_id')}: 법률 칸·값이 등록부와 다릅니다")
        if int(state.country_uid[c]) != int(b.get("country_uid", -1)):
            out.append(f"법안 {b.get('bill_id')}: 국가 행 {c}의 영구 UID가 법안 기록과 다릅니다")
        pin = b.get("pref")
        if not isinstance(pin, dict) or pin.get("name") not in ("2E", "A_r6") or len(str(pin.get("sha256", ""))) != 64:
            out.append(f"법안 {b.get('bill_id')}: 고정된 선호 원천 기록이 없습니다")
        if b.get("paused", "") not in ("", "PREF_SOURCE_MISSING", "PREF_SOURCE_CHANGED") and not (
                b.get("paused") == "CIVIL_DEADLOCK" and "civil" in state.pol21):
            out.append(f"법안 {b.get('bill_id')}: 알 수 없는 멈춤 사유 {b.get('paused')!r}")
        if b["stage"] in ACTIVE_STAGES:
            active[c] = active.get(c, 0) + 1
    if any(v > 1 for v in active.values()):
        out.append("한 국가에 진행 중 법안이 둘 이상입니다")
    return out


def on_country_added(state) -> None:
    """New countries start with no bills and no cooldown; nothing to append (bills name their country)."""
    return None


# ----------------------------------------------------------------------------------------------- read-only view
@dataclass(frozen=True)
class BillsView:
    """What the UI shows and the AI reads: the same rows and the same reasons."""

    support: tuple[dict, ...]
    bills: tuple[dict, ...]
    ledger_tail: tuple[dict, ...]
    body: tuple[str, ...]  # per country: the regime that holds final approval (display)
    authority: tuple[dict, ...]  # per country: approval_authority() (executable False unless a synthetic fixture)
    gate_010: tuple[str, ...]
    pref_source: str
    pref_missing: str
    base_eligibility: dict  # (country, law_id) -> (code, reason) for the player; AI gets NOT_PLAYER
    demands: dict  # country -> (law_id, IG support share, IG opposition share, SUPPORTED/OPPOSED/UNDETERMINED)
    player_country_id: int

    def eligibility(self, c: int, law_id: str, is_player: bool) -> tuple[str, str]:
        if not is_player:
            return "NOT_PLAYER", REASON_KO["NOT_PLAYER"]
        return self.base_eligibility.get((c, law_id), ("UNKNOWN_LAW", REASON_KO["UNKNOWN_LAW"]))


def view(state, player_country_id: int = -1) -> BillsView | None:
    if not is_on(state):
        return None
    block = _block(state)
    n_c = int(state.country_id.shape[0])
    gate = gate_010(state)
    reg = registry()
    base: dict = {}
    demands: dict = {}
    for c in range(n_c):
        dem = []
        for row in support_table():
            cat = reg.category(row["category"])
            cur = reg.option_at(int(cat.slot), int(state.country_laws[c, cat.slot]))
            for o in cat.options:
                code = _eligibility_core(state, c, o.id, gate)
                base[(c, o.id)] = code
                if row["status"] == "SUPPORTED" and cur is not None and o.id != cur.id and \
                        _group_of(int(cat.slot)) in pref_source().groups:
                    t = ig_support(state, c, o.id, cur.id)
                    dem.append((o.id, round(t["support"], 6), round(t["oppose"], 6), t["outcome"]))
        demands[c] = tuple(dem)
    src = pref_source()
    return BillsView(
        support=tuple(dict(r) for r in support_table()),
        bills=tuple(copy.deepcopy(b) for b in block["bills"]),
        ledger_tail=tuple(copy.deepcopy(e) for e in block["ledger"][-30:]),
        body=tuple(body_of(state, c) for c in range(n_c)),
        authority=tuple(approval_authority(state, c) for c in range(n_c)),
        gate_010=tuple(gate),
        pref_source=src.name,
        pref_missing=src.missing_reason,
        base_eligibility=base,
        demands=demands,
        player_country_id=int(player_country_id),
    )

