"""ETS-M5C-POLITY-FOUNDATION-R1: read-only definitions of space corporations, federations and labour rights (opt-in).

Nothing here changes the game. The module has three parts:

1. Static definitions (``data/politics/m5c_polity_definitions.json``) with permanent ids ``m5c.<group>.<name>``. Law
   names, options and values are NOT repeated: a definition names the law category id and this module reads
   ``game.politics.registry`` (data/politics/laws.json). ``build_registry`` refuses numbers, unknown fields, unknown
   law / technology / gate / state references and duplicate or reused ids.
2. A lookup contract that never guesses: ``lookup`` (definition ids) and ``resolve_ref`` (``country:<country_uid>``,
   ``region:<region_uid>``, ``corp:<corp_id>``) answer with a code and a Korean reason. A corporation's
   permanent id is its saved ``corp_id`` (game.core.owners); a number held by two rows names nobody.
3. ``view``: what the current state really records about corporations, subject countries, space settlements and the
   player's laws. It is built inside the existing weekly StateDiff pass and only with ``ETS_M5C_POLITY_FOUNDATION=1``.

Kept apart everywhere (design v4.4 8.3.4, "not applied, unknown and a real 0 are different"):
KNOWN (recorded, a real 0 included) / UNSET (the scenario recorded no value) / MISSING (the game keeps no such record)
/ UNKNOWN_VALUE (a value the law registry does not know) / INVALID (a reference that points at nothing).

Saves, compute_state_hash, commands, the AI, the RNG and every rule are untouched. An error never reaches the worker:
``safe_view`` turns it into a view that says so.
"""

from __future__ import annotations

import html
import json
import os
import re
from dataclasses import dataclass, fields
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

import numpy as np

from game.core import constants as K
from game.core.owners import corp_uids
from game.core.week_label import week_date
from game.politics import facility_rights as _rights
from game.politics import registry as _laws

ENV_FLAG = "ETS_M5C_POLITY_FOUNDATION"
TAB_TITLE = "기업·연방·노동권"  # short: the politics screen is 420 px wide; the banner says it is a preview
BANNER = ("읽기 전용 미리보기 — 실제 미적용. 이 화면의 권리·권한·연방 정의는 비용·임금·고용·시장·세금·정치·AI에 "
          "아무 효과도 주지 않습니다.")

DATA_PATH = Path(__file__).resolve().parents[2] / "data" / "politics" / "m5c_polity_definitions.json"
TECH_PATH = Path(__file__).resolve().parents[2] / "data" / "tech" / "m43_design_registry_124.json"
SCHEMA = "ets.m5c.polity_definitions.v1"

ID_RE = re.compile(r"m5c\.[a-z_]+\.[a-z0-9_]+")
REF_RE = re.compile(r"(country|region|corp):([0-9]{1,18})")
# A balance figure hidden in a text ("12주", "75%", "100명"). Design codes such as A10 or UD-01 are fine.
_FIGURE_RE = re.compile(r"\d\s*(%|퍼센트|주(?!체|권|민|거|요)|년|원|명|달러|배)")

# section -> (id group(s), fields beyond the common ones)
_COMMON = frozenset({"id", "name_ko", "definition_status", "summary_ko", "undecided_ko", "gates", "source"})
SECTIONS: dict[str, tuple[tuple[str, ...], frozenset[str], frozenset[str]]] = {
    # name: (allowed id groups, required extra fields, optional extra fields)
    "entity_kinds": (("entity",), frozenset({"identity"}), frozenset()),
    "authority_aspects": (("authority",), frozenset({"law_categories", "state_field", "not_implied_ko"}), frozenset()),
    "polity_forms": (("form", "subject", "formable"), frozenset({"law_categories", "engine_ref"}),
                     frozenset({"design_code", "tier_ko", "requires_place_ko", "requires_tech"})),
    "labor_rights": (("labor",), frozenset({"law_categories", "conditions"}), frozenset()),
}
_GATE_FIELDS = frozenset({"id", "name_ko", "owner", "needs_ko", "source"})
_TOP_FIELDS = frozenset({"schema", "version", "status_ko", "note_ko", "retired_ids", "gates", *SECTIONS})

DEFINITION_STATUS_KO = {"canon": "정본에 있는 항목", "principle": "원칙만 확정", "candidate": "후보(승인되지 않음)"}
CONDITION_STATE_KO = {"available": "자료 있음", "missing": "자료 없음", "undecided": "미확정"}

# What the game really does with a definition today. Derived from the law registry, never written in the data file.
LEGACY_EFFECT, STORED_ONLY, RECORD_ONLY, NOT_IMPLEMENTED = "LEGACY_EFFECT", "STORED_ONLY", "RECORD_ONLY", "NOT_IMPLEMENTED"
RUNTIME_KO = {
    LEGACY_EFFECT: "기존 게임 규칙만 작동 — 이 정의가 더하는 효과 없음",
    STORED_ONLY: "실제 미적용 — 법 칸만 있고 효과 없음",
    RECORD_ONLY: "실제 미적용 — 기록만 있음",
    NOT_IMPLEMENTED: "실제 미적용 — 정의만 있음",
}

KNOWN, UNSET, MISSING, UNKNOWN_VALUE, INVALID = "KNOWN", "UNSET", "MISSING", "UNKNOWN_VALUE", "INVALID"
FACT_KO = {KNOWN: "", UNSET: "미설정", MISSING: "자료 없음", UNKNOWN_VALUE: "알 수 없는 값", INVALID: "잘못된 참조"}

OK, BAD_ID, RETIRED, UNKNOWN_ID, UNAVAILABLE = "OK", "BAD_ID", "RETIRED", "UNKNOWN_ID", "UNAVAILABLE"


class PolityDefinitionError(ValueError):
    """The definition file does not meet its contract; nothing of it is used."""


def enabled() -> bool:
    return os.environ.get(ENV_FLAG, "").strip() == "1"


# ---------------------------------------------------------------------------------------------------- definitions
@dataclass(frozen=True, slots=True)
class Definition:
    id: str
    section: str
    name_ko: str
    definition_status: str
    summary_ko: str
    law_categories: tuple[str, ...]
    undecided_ko: tuple[str, ...]
    gates: tuple[str, ...]
    source: tuple[str, ...]
    data: Mapping[str, Any]  # the section's own fields (identity, conditions, ...), read-only


@dataclass(frozen=True, slots=True)
class PolityRegistry:
    version: int
    definitions: Mapping[str, Definition]
    retired_ids: frozenset[str]
    tech_names: Mapping[str, str]

    def section(self, name: str) -> tuple[Definition, ...]:
        return tuple(d for d in self.definitions.values() if d.section == name)


@dataclass(frozen=True, slots=True)
class LookupResult:
    code: str
    message: str
    definition: Definition | None = None


def _freeze(v: Any) -> Any:
    if isinstance(v, dict):
        return MappingProxyType({k: _freeze(x) for k, x in v.items()})
    if isinstance(v, list):
        return tuple(_freeze(x) for x in v)
    return v


def _content_errors(node: Any, where: str) -> list[str]:
    """Numbers and figures inside texts are refused: this file defines concepts, never balance values."""
    if isinstance(node, bool) or node is None:
        return []
    if isinstance(node, (int, float)):
        return [f"{where}: 숫자 값은 넣을 수 없습니다 ({node})"]
    if isinstance(node, str):
        return [f"{where}: 문장 안에 수치가 있습니다 ({node[:40]})"] if _FIGURE_RE.search(node) else []
    if isinstance(node, dict):
        return [e for k, v in node.items() if k not in ("id", "source") for e in _content_errors(v, f"{where}.{k}")]
    if isinstance(node, list):
        return [e for i, v in enumerate(node) for e in _content_errors(v, f"{where}[{i}]")]
    return [f"{where}: 알 수 없는 형식"]


def _texts(v: Any) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) and x for x in v)


def build_registry(doc: Any, tech_names: Mapping[str, str]) -> PolityRegistry:
    """Check the whole document and freeze it, or raise PolityDefinitionError with every problem found."""
    from game.core.state import SimState
    from game.politics.independence import SUBJECT_TYPE_BY_NAME

    if not isinstance(doc, dict):
        raise PolityDefinitionError("정의 파일이 객체(JSON object)가 아닙니다")
    errors: list[str] = []
    if doc.get("schema") != SCHEMA:
        errors.append(f"schema {doc.get('schema')!r}: {SCHEMA}가 아닙니다")
    if type(doc.get("version")) is not int:
        errors.append("version이 정수가 아닙니다")
    if not all(isinstance(doc.get(k), str) for k in ("status_ko", "note_ko")):
        errors.append("status_ko·note_ko는 글이어야 합니다")
    if set(doc) != _TOP_FIELDS:
        errors.append(f"최상위 항목이 계약과 다릅니다: {sorted(set(doc) ^ _TOP_FIELDS)}")
    retired = doc.get("retired_ids")
    if not _texts(retired) or not all(ID_RE.fullmatch(x) for x in retired):
        errors.append("retired_ids는 ID 목록이어야 합니다")
        retired = []
    state_fields = {f.name for f in fields(SimState)}
    law_ids = {c.id for c in _laws.registry().categories}
    raw_gates = doc.get("gates") if isinstance(doc.get("gates"), list) else []
    gate_ids = {g.get("id") for g in raw_gates if isinstance(g, dict)}

    out: dict[str, Definition] = {}
    for section in (*SECTIONS, "gates"):
        rows = doc.get(section)
        if not isinstance(rows, list) or not rows:
            errors.append(f"{section}: 목록이 비었거나 없습니다")
            continue
        for n, row in enumerate(rows):
            where = f"{section}[{n}]"
            if not isinstance(row, dict):
                errors.append(f"{where}: 객체가 아닙니다")
                continue
            did = row.get("id")
            if not isinstance(did, str) or not ID_RE.fullmatch(did):
                errors.append(f"{where}: 잘못된 ID {did!r}")
                continue
            where = did
            if did in out:
                errors.append(f"{where}: 중복 ID")
            if did in retired:
                errors.append(f"{where}: 폐기한 ID를 다시 쓸 수 없습니다")
            if section == "gates":
                groups, required, optional = ("gate",), _GATE_FIELDS, frozenset()
            else:
                groups, extra, optional = SECTIONS[section]
                required = _COMMON | extra
            if did.split(".")[1] not in groups:
                errors.append(f"{where}: {section}에 둘 수 없는 ID 종류")
            if not required <= set(row) or not set(row) <= required | optional:
                errors.append(f"{where}: 항목이 계약과 다릅니다 (없음 {sorted(required - set(row))}, "
                              f"모르는 항목 {sorted(set(row) - required - optional)})")
                continue
            before = len(errors)
            errors += _content_errors({k: v for k, v in row.items() if k != "requires_tech"}, where)
            for key in ("name_ko", "summary_ko" if section != "gates" else "needs_ko"):
                if not isinstance(row[key], str) or not row[key]:
                    errors.append(f"{where}: {key}가 비었습니다")
            for key in ("source", *(("undecided_ko", "gates", "law_categories") if section != "gates" else ())):
                if key in row and not _texts(row[key]):
                    errors.append(f"{where}: {key}는 글 목록이어야 합니다")
            if len(errors) > before:
                continue
            if not row["source"]:
                errors.append(f"{where}: 출처가 없습니다")
            if section != "gates":
                errors += _reference_errors(section, row, gate_ids, law_ids, state_fields, tech_names, SUBJECT_TYPE_BY_NAME)
            data = {k: _freeze(v) for k, v in row.items() if k not in _COMMON and k != "law_categories"}
            out[did] = Definition(
                id=did, section=section, name_ko=row["name_ko"], definition_status=row.get("definition_status", "principle"),
                summary_ko=row.get("summary_ko", row.get("needs_ko", "")), law_categories=tuple(row.get("law_categories", ())),
                undecided_ko=tuple(row.get("undecided_ko", ())), gates=tuple(row.get("gates", ())),
                source=tuple(row["source"]), data=MappingProxyType(data))
    if errors:
        raise PolityDefinitionError("; ".join(errors))
    return PolityRegistry(int(doc["version"]), MappingProxyType(out), frozenset(retired), MappingProxyType(dict(tech_names)))


def _reference_errors(section, row, gate_ids, law_ids, state_fields, tech_names, subject_types) -> list[str]:
    where, errors = row["id"], []
    if row["definition_status"] not in DEFINITION_STATUS_KO:
        errors.append(f"{where}: 알 수 없는 definition_status {row['definition_status']!r}")
    errors += [f"{where}: 없는 관문 {g}" for g in row["gates"] if g not in gate_ids]
    errors += [f"{where}: 없는 법률 카테고리 {c}" for c in row.get("law_categories", ()) if c not in law_ids]
    named_fields = [row["state_field"]] if section == "authority_aspects" else []
    if section == "entity_kinds":
        ident = row["identity"]
        if (not isinstance(ident, dict) or set(ident) != {"ref", "permanent", "state_field"}
                or ident["ref"] not in ("country", "region", "corp", None) or not isinstance(ident["permanent"], bool)):
            return errors + [f"{where}: identity가 계약과 다릅니다"]
        named_fields.append(ident["state_field"])
    if section == "labor_rights":
        if not isinstance(row["conditions"], list) or not row["conditions"]:
            return errors + [f"{where}: 조건 목록이 없습니다"]
        for c in row["conditions"]:
            if (not isinstance(c, dict) or not {"text_ko", "state"} <= set(c) <= {"text_ko", "state", "evidence"}
                    or c["state"] not in CONDITION_STATE_KO or (c["state"] == "available") != ("evidence" in c)):
                errors.append(f"{where}: 조건이 계약과 다릅니다 ({c})")
            elif "evidence" in c:
                named_fields.append(c["evidence"])
    if section == "polity_forms":
        ref = row["engine_ref"]
        if ref is not None and (not isinstance(ref, str) or not ref.startswith("subject_type:")
                                or ref.split(":", 1)[1] not in subject_types):
            errors.append(f"{where}: 없는 엔진 참조 {ref}")
        if where.startswith("m5c.formable.") and row.get("requires_tech") not in tech_names:
            errors.append(f"{where}: 없는 기술 참조 {row.get('requires_tech')}")
    errors += [f"{where}: SimState에 없는 자료 {f}" for f in named_fields if f is not None and f not in state_fields]
    return errors


@lru_cache(maxsize=1)
def registry() -> PolityRegistry:
    """The shipped definitions; raises when the file is missing, unreadable or breaks the contract."""
    tech = json.loads(TECH_PATH.read_text(encoding="utf-8"))
    rows = next(v for v in tech.values() if isinstance(v, list) and v and isinstance(v[0], dict) and "review_key" in v[0])
    names = {str(r["review_key"]): str(r["name_ko"]) for r in rows}
    return build_registry(json.loads(DATA_PATH.read_text(encoding="utf-8")), names)


def lookup(definition_id: Any, reg: PolityRegistry | None = None) -> LookupResult:
    """A definition by its permanent id. Never raises and never substitutes a similar entry."""
    if not isinstance(definition_id, str) or not ID_RE.fullmatch(definition_id):
        return LookupResult(BAD_ID, "ID 형식이 아닙니다")
    if reg is None:
        try:
            reg = registry()
        except Exception as exc:  # noqa: BLE001 - a broken file is an answer here, not a crash
            return LookupResult(UNAVAILABLE, f"정의 자료를 읽을 수 없습니다: {type(exc).__name__}")
    if definition_id in reg.retired_ids:
        return LookupResult(RETIRED, "폐기한 ID입니다. 다시 쓰지 않습니다")
    d = reg.definitions.get(definition_id)
    return LookupResult(OK, "", d) if d is not None else LookupResult(UNKNOWN_ID, "등록되지 않은 ID입니다")


def runtime_status(d: Definition) -> str:
    """What the running game does with this today (derived; the data file cannot claim an effect)."""
    if d.section == "authority_aspects" and d.data["state_field"]:
        return LEGACY_EFFECT  # an owner / governing country record the existing rules already use
    if d.law_categories:
        status = {_laws.registry().category(c).implementation_status for c in d.law_categories}
        return LEGACY_EFFECT if "legacy_active" in status else STORED_ONLY
    if d.data.get("engine_ref"):
        return LEGACY_EFFECT
    ident = d.data.get("identity")
    if ident is not None and ident["state_field"]:
        return LEGACY_EFFECT if ident["permanent"] else RECORD_ONLY
    return NOT_IMPLEMENTED


# ------------------------------------------------------------------------------------------- references to the state
@dataclass(frozen=True, slots=True)
class RefResult:
    code: str
    message: str
    kind: str = ""
    index: int = -1  # this week's array row: for reading now, never for storing
    permanent: bool = False  # True: the reference may be stored by a later version


def resolve_ref(st, ref: Any) -> RefResult:
    """``country:<uid>`` / ``region:<uid>`` / ``corp:<corp_id>`` -> this week's row. Never raises, never guesses."""
    m = REF_RE.fullmatch(ref) if isinstance(ref, str) else None
    if m is None:
        return RefResult(BAD_ID, "참조 형식이 아닙니다")
    kind, number = m.group(1), int(m.group(2))
    ids = {"country": st.country_uid, "region": st.region_uid, "corp": st.corp_id}[kind]
    hit = np.nonzero(np.asarray(ids) == number)[0]
    if hit.size != 1:
        why = "등록되지 않은 대상입니다" if hit.size == 0 else "같은 번호가 둘 이상이라 정할 수 없습니다"
        return RefResult(UNKNOWN_ID, why, kind)
    return RefResult(OK, "", kind, int(hit[0]), True)


# ----------------------------------------------------------------------------------------------------- weekly view
@dataclass(frozen=True, slots=True)
class Fact:
    label: str
    status: str  # KNOWN / UNSET / MISSING / UNKNOWN_VALUE / INVALID
    text: str = ""


@dataclass(frozen=True, slots=True)
class EntityRow:
    ref: str  # "" when the record has no usable permanent id
    name: str
    facts: tuple[Fact, ...]


@dataclass(frozen=True, slots=True)
class PolityView:
    week: int
    country_name: str = ""
    corporations: tuple[EntityRow, ...] = ()
    subjects: tuple[EntityRow, ...] = ()
    settlements: tuple[EntityRow, ...] = ()
    hidden_settlements: bool = False  # other countries' unexplored sites exist; they are not listed
    laws: Mapping[str, Fact] = MappingProxyType({})  # law category id -> the player's national law
    error: str = ""


def _at(names, i: int, fallback: str) -> str:
    return str(names[i]) if 0 <= i < len(names) else fallback


def _country_fact(st, label: str, c: int, none_text: str) -> Fact:
    if c == -1:
        return Fact(label, KNOWN, none_text)
    if not 0 <= c < int(st.country_id.shape[0]):
        return Fact(label, INVALID, f"국가 행 {c}")
    return Fact(label, KNOWN, _at(st.country_display_names, c, f"국가 행 {c}"))


def law_fact(category_id: str, value: int | None) -> Fact:
    """A stored law value in words. ``None`` = the state has no such column (an old or partial record)."""
    cat = _laws.registry().category(category_id)
    label = f"{cat.id} {cat.name_ko}"
    if value is None:
        return Fact(label, MISSING)
    if value == K.LAW_VALUE_UNSET:
        return Fact(label, UNSET, "시나리오에 자료가 없음")
    opt = _laws.registry().option_at(cat.slot, value)
    if opt is not None:
        return Fact(label, KNOWN, opt.name_ko)
    legacy = next((x for x in _laws.registry().composites if x.slot == cat.slot and x.value == value), None)
    if legacy is not None:
        return Fact(label, KNOWN, "옛 통합 법 (" + " + ".join(o.name_ko for o in legacy.maps_to) + ")")
    return Fact(label, UNKNOWN_VALUE, f"저장된 값 {value}")


def _national_law(st, c: int, slot: int) -> int | None:
    ok = 0 <= c < st.country_laws.shape[0] and slot < st.country_laws.shape[1]
    return int(st.country_laws[c, slot]) if ok else None


def _region_law(st, r: int, category_id: str) -> Fact:
    slot = _laws.registry().category(category_id).slot
    owner = int(st.region_owner_country_id[r])
    national = _national_law(st, owner, slot)
    if national is None:
        return Fact(law_fact(category_id, None).label, MISSING, "다스리는 나라가 없거나 확인할 수 없음")
    value = _laws.effective_law(st, r, slot)
    f = law_fact(category_id, value)
    return f if value == national else Fact(f.label, f.status, f"{f.text} (이 지역에만 적용되는 예외)")


_AUTHORITY_KO = {"federal_delegation": "연방 위임", "regional_autonomy": "지역 자치", "special_zone": "특별구역",
                 "emergency": "비상 권한"}
_BASIS_KO = {"constitution": "헌법", "statute": "법률", "charter": "헌장", "treaty": "조약", "decree": "명령"}


def _delegation_fact(st, r: int) -> Fact:
    """The recorded delegations of one region; an ended or future one is never shown as in force. Weeks are named
    as the top bar names them: a delegation is in force from ``since_week`` up to the week before ``until_week``
    (game.politics.facility_rights.delegations), so the line gives its first and its last week in force."""
    rows, words = _rights.delegations(st, r), []
    start = int(getattr(st, "start_year", 2035))
    if any(d.status == _rights.INVALID for d in rows):
        return Fact("통치 위임", INVALID, "알 수 없는 위임 기록이 있음")
    for d in rows:
        if d.status == _rights.ACTIVE:
            end = "기한 없음" if d.until_week < 0 else f"{week_date(d.until_week - 1, start)}까지"
            words.append(f"{_AUTHORITY_KO[d.authority]}({_laws.registry().category(d.law_category).name_ko}, "
                         f"근거 {_BASIS_KO[d.basis]}, {week_date(d.since_week, start)}부터, {end})")
    ended, future = (sum(d.status == s for d in rows) for s in (_rights.EXPIRED, _rights.NOT_STARTED))
    text = ", ".join(words) + " — 누가 누구에게 맡겼는지는 기록 없음" if words else "지금 유효한 위임 없음"
    return Fact("통치 위임", KNOWN, text + (f", 끝난 기록 {ended}건" if ended else "") + (f", 시작 전 {future}건" if future else ""))


def site_shown(st, p_cid: int, r: int) -> bool:
    """The one visibility rule of the screens (this page and game.core.state_diff): an unexplored space site is shown
    only to the country that governs it."""
    return (int(st.region_layer[r]) == K.LAYER_EARTH or bool(st.region_explored[r] != 0)
            or int(st.region_owner_country_id[r]) == p_cid)


def _where_owned(st, p_cid: int, rows: np.ndarray) -> str:
    """Which countries govern the places a corporation's facilities stand in (their jurisdiction, not the owner's).
    A site the settlement page hides is counted without its government."""
    count: dict[str, int] = {}
    hidden = 0
    for r in st.bldg_region_id[rows].tolist():
        if not site_shown(st, p_cid, r):
            hidden += 1
            continue
        f = _country_fact(st, "", int(st.region_owner_country_id[r]), "다스리는 나라 없음")
        name = f.text if f.status == KNOWN else "확인할 수 없음"
        count[name] = count.get(name, 0) + 1
    words = [f"{k} {n}곳" for k, n in sorted(count.items())]
    return ", ".join(words + ([f"공개되지 않은 곳 {hidden}곳"] if hidden else []))


def _corporations(st, p_cid: int, etype: np.ndarray, eidx: np.ndarray) -> tuple[EntityRow, ...]:
    rows, uids = [], corp_uids(st)
    for k in range(int(st.corp_id.shape[0])):
        hq = int(st.corp_hq_country_id[k]) if k < st.corp_hq_country_id.shape[0] else None
        mine = np.flatnonzero((etype == K.OWNER_CORP) & (eidx == k))
        owned = int(mine.size)
        saved = int(st.corp_id[k])
        if uids[k] >= 0:
            ref, name, number = f"corp:{saved}", f"기업 {saved}번", Fact("영구 번호", KNOWN, f"corp:{saved}")
        else:  # the saved number names nobody, so it is never written as a reference
            why = "음수라" if saved < 0 else "다른 기업과 겹쳐"
            ref, name = "", f"번호가 잘못된 기업 (목록 {k + 1}번째)"
            number = Fact("영구 번호", INVALID, f"저장된 값 {saved}: {why} 기업을 정할 수 없음")
        where = (Fact("그 시설이 있는 곳을 다스리는 나라", KNOWN, _where_owned(st, p_cid, mine)),) if owned else ()
        rows.append(EntityRow(ref, name, (
            Fact("이름", MISSING), number,
            Fact("본사국", MISSING) if hq is None else _country_fact(st, "본사국", hq, "없음"),
            Fact("소유 시설", KNOWN, f"{owned}곳" + (" (실제로 없음)" if owned == 0 else "")), *where,
            Fact("운영하는 시설", MISSING), Fact("개발·채굴 허가", MISSING), Fact("통치권", MISSING, "기업이라는 이유로 생기지 않음"),
        )))
    return tuple(rows)


def _subjects(st) -> tuple[EntityRow, ...]:
    from game.politics.independence import SUBJECT_INDEPENDENT, SUBJECT_TYPE_BY_NAME

    by_value = {v: k for k, v in SUBJECT_TYPE_BY_NAME.items()}
    n_c, rows = int(st.country_id.shape[0]), []
    for c in range(n_c):
        lord, kind = int(st.country_subject_of[c]), int(st.country_subject_type[c])
        if lord == -1 and kind == SUBJECT_INDEPENDENT:
            continue
        d = lookup(f"m5c.subject.{by_value[kind].lower()}").definition if kind in by_value else None
        kind_fact = Fact("유형", KNOWN, d.name_ko) if d is not None else Fact("유형", UNKNOWN_VALUE, f"저장된 값 {kind}")
        if lord == -1 or lord == c:
            lord_fact = Fact("종주국", INVALID, "종속국인데 종주국이 없음" if lord == -1 else "자기 자신을 가리킴")
        else:
            lord_fact = _country_fact(st, "종주국", lord, "")
            if kind == SUBJECT_INDEPENDENT:
                kind_fact = Fact("유형", INVALID, "독립국인데 종주국이 적혀 있음")
        facts = (kind_fact, lord_fact) + ((Fact("특허를 받은 기업", MISSING),) if by_value.get(kind) == "CHARTER_CORP" else ())
        rows.append(EntityRow(f"country:{int(st.country_uid[c])}", _at(st.country_display_names, c, f"국가 행 {c}"), facts))
    return tuple(rows)


def _settlements(st, p_cid: int, etype: np.ndarray, eidx: np.ndarray) -> tuple[tuple[EntityRow, ...], bool]:
    limit = {K.OWNER_COUNTRY: int(st.country_id.shape[0]), K.OWNER_POP: int(st.pop_id.shape[0]),
             K.OWNER_CORP: int(st.corp_id.shape[0])}
    rows, hidden = [], False
    for r in np.nonzero(st.region_layer != K.LAYER_EARTH)[0].tolist():
        owner, explored = int(st.region_owner_country_id[r]), bool(st.region_explored[r] != 0)
        if not site_shown(st, p_cid, r):
            hidden = True
            continue
        here = st.bldg_region_id == r
        t, i = etype[here], eidx[here]
        counts = [("정부", (t == K.OWNER_COUNTRY) & (i == owner) & (i < limit[K.OWNER_COUNTRY])),
                  ("다른 나라 정부", (t == K.OWNER_COUNTRY) & (i != owner) & (i < limit[K.OWNER_COUNTRY])),
                  ("주민", (t == K.OWNER_POP) & (i < limit[K.OWNER_POP])),
                  ("기업", (t == K.OWNER_CORP) & (i < limit[K.OWNER_CORP]))]
        n = [(name, int(np.count_nonzero(mask))) for name, mask in counts]
        broken = int(t.size) - sum(x for _, x in n)
        words = ", ".join(f"{name} {x}곳" for name, x in n if x) or ("시설 없음 (실제로 없음)" if t.size == 0 else "")
        owners = (Fact("시설 소유", INVALID, ", ".join(filter(None, (words, f"소유자를 확인할 수 없는 시설 {broken}곳"))))
                  if broken else Fact("시설 소유", KNOWN, words))
        people = int(st.pop_size[st.pop_region_id == r].sum())
        rows.append(EntityRow(f"region:{int(st.region_uid[r])}", _at(st.region_display_names, r, f"지역 행 {r}"), (
            _country_fact(st, "다스리는 나라", owner, "없음"),
            Fact("탐사", KNOWN, "완료" if explored else "탐사 전 (기록만 있음)"),
            owners,
            Fact("운영권·이용권·통행권", MISSING), Fact("주권과 관할의 구분", MISSING),
            _delegation_fact(st, r), _region_law(st, r, "D03"), _region_law(st, r, "D08"),
            Fact("사는 사람", KNOWN, f"{people:,}명" + (" (실제로 없음)" if people == 0 else "")),
            Fact("주민의 국적·거주 허가·고용 계약", MISSING), Fact("연방 회원", MISSING),
        )))
    return tuple(rows), hidden


def view(st, p_cid: int) -> PolityView:
    """This week's records in words (pure: reads the state, writes nothing)."""
    reg = registry()
    ids = np.asarray(st.bldg_owner_entity_id, dtype=np.int64)
    etype, eidx = (ids >> 56) & 0xFF, ids & 0xFFFFFFFF
    cats = sorted({c for d in reg.definitions.values() for c in d.law_categories})
    settlements, hidden = _settlements(st, p_cid, etype, eidx)
    return PolityView(
        week=int(st.current_week),
        country_name=_at(st.country_display_names, p_cid, "") if 0 <= p_cid < int(st.country_id.shape[0]) else "",
        corporations=_corporations(st, p_cid, etype, eidx), subjects=_subjects(st), settlements=settlements,
        hidden_settlements=hidden,
        laws=MappingProxyType({c: law_fact(c, _national_law(st, p_cid, _laws.registry().category(c).slot)) for c in cats}))


def safe_view(st, p_cid: int) -> PolityView:
    """``view`` that never raises into the worker: an error becomes a view that says so (and nothing else)."""
    try:
        return view(st, p_cid)
    except Exception as exc:  # noqa: BLE001 - a display error must never stop the simulation thread
        return PolityView(week=int(getattr(st, "current_week", 0)), error=f"{type(exc).__name__}: {exc}")


# ---------------------------------------------------------------------------------------------------- page texts
PAGES = (("corporation", "기업"), ("federation", "연방·종속국"), ("settlement", "정착지의 소속과 권한"),
         ("labor", "노동권"), ("gates", "연결 전에 필요한 것"))
_esc = html.escape


def _fact_html(f: Fact) -> str:
    words = " — ".join(x for x in (FACT_KO[f.status], f.text) if x)
    return f"{_esc(f.label)}: {_esc(words)}"


def _rows_html(rows: tuple[EntityRow, ...], empty: str) -> str:
    if not rows:
        return f"<p>{empty}</p>"
    return "".join(f"<p><b>{_esc(r.name)}</b>" + (f" <small>[{_esc(r.ref)}]</small>" if r.ref else "") + "<br>"
                   + "<br>".join(_fact_html(f) for f in r.facts) + "</p>" for r in rows)


def _law_html(category_id: str, f: Fact) -> str:
    legacy = _laws.registry().category(category_id).implementation_status == "legacy_active"
    return ("우리나라 법 " + _fact_html(f)
            + (" · 기존 규칙이 쓰는 값(시나리오에 없으면 기본값)" if legacy else " · 이 법의 효과는 아직 없음"))


def _condition_html(c: Mapping[str, Any], own_laws: list[Fact]) -> str:
    state = CONDITION_STATE_KO[c["state"]]
    if c.get("evidence") == "country_laws" and own_laws and all(f.status != KNOWN for f in own_laws):
        state = FACT_KO[own_laws[0].status]  # the game can record it, but this country has no value
    return f"조건 [{state}] {_esc(c['text_ko'])}"


def _def_html(reg: PolityRegistry, d: Definition, laws: Mapping[str, Fact]) -> str:
    lines = [f"<b>{_esc(d.name_ko)}</b>", f"<i>{RUNTIME_KO[runtime_status(d)]}</i> · {DEFINITION_STATUS_KO[d.definition_status]}",
             _esc(d.summary_ko)]
    if d.data.get("not_implied_ko"):
        lines.append(_esc(d.data["not_implied_ko"]))
    if "requires_tech" in d.data:
        lines.append(_esc(f"규모: {d.data['tier_ko']} · 필요한 곳: {d.data['requires_place_ko']} · "
                          f"필요한 기술: {reg.tech_names[d.data['requires_tech']]}"))
    lines += [_law_html(c, laws[c]) for c in d.law_categories if c in laws]
    own_laws = [laws[c] for c in d.law_categories if c in laws]
    lines += [_condition_html(c, own_laws) for c in d.data.get("conditions", ())]
    if d.undecided_ko:
        lines.append("미확정: " + _esc("; ".join(d.undecided_ko)))
    if d.gates:
        lines.append("먼저 필요: " + _esc(", ".join(reg.definitions[g].name_ko for g in d.gates)))
    lines.append(f"<small>{_esc(d.id)}</small>")
    return "<p>" + "<br>".join(lines) + "</p>"


def page_html(v: PolityView | None, page: str) -> str:
    """One page of the tab (Korean, HTML). Unknown pages and broken definitions give a plain sentence, not an error."""
    if v is None:
        return ""
    if v.error:
        return f"<p>자료를 읽지 못해 표시하지 않습니다. 게임 진행에는 영향이 없습니다.<br><small>{_esc(v.error)}</small></p>"
    reg = registry()

    def defs(*ids: str) -> str:
        found = (lookup(i, reg) for i in ids)
        return "".join(_def_html(reg, x.definition, v.laws) if x.definition else f"<p>{_esc(x.message)}</p>" for x in found)

    def section(name: str, *groups: str) -> str:
        return "".join(_def_html(reg, d, v.laws) for d in reg.section(name) if not groups or d.id.split(".")[1] in groups)

    if page == "corporation":
        return ("<h4>지금 게임에 기록된 기업</h4>" + _rows_html(v.corporations, "이 시작점에는 기록된 기업이 없습니다 (실제로 없음).")
                + "<h4>기업의 뜻</h4>" + defs("m5c.entity.corporation", "m5c.form.chartered_government"))
    if page == "federation":
        return ("<h4>지금 게임에 기록된 종속국</h4>" + _rows_html(v.subjects, "종속국이 없습니다 (실제로 없음).")
                + "<h4>연방</h4><p>연방 회원 명단: 자료 없음 — 게임에 연방이라는 개체가 없습니다.</p>"
                + defs("m5c.entity.federation", "m5c.form.colony_governance", "m5c.form.internal_power")
                + "<h4>종속국 유형</h4>" + section("polity_forms", "subject")
                + "<h4>기획에 있는 우주 국가</h4>" + section("polity_forms", "formable"))
    if page == "settlement":
        hidden = "<p>탐사하지 않은 다른 나라 거점은 표시하지 않습니다.</p>" if v.hidden_settlements else ""
        return ("<h4>우주 거점</h4>" + _rows_html(v.settlements, "표시할 우주 거점이 없습니다.") + hidden
                + "<h4>서로 다른 권한</h4>" + section("authority_aspects"))
    if page == "labor":
        return (f"<h4>{_esc(v.country_name) or '우리나라'}의 법과 노동권 조건</h4>"
                + defs("m5c.entity.labor_organization") + section("labor_rights"))
    if page == "gates":
        return "<h4>실제 효과를 연결하기 전에 필요한 것</h4>" + "".join(
            f"<p><b>{_esc(g.name_ko)}</b> ({_esc(g.data['owner'])})<br>{_esc(g.data['needs_ko'])}<br><small>{_esc(g.id)}</small></p>"
            for g in reg.section("gates"))
    return "<p>등록되지 않은 화면입니다.</p>"
