"""ETS-M44: read-only 1836 historical relations fixture (data/history/1836/trade_relations.json).

Roadmap section 4 (M4-4) asks to compare the 1836 Zollverein and Steuerverein by territory, entry date, internal
exemption and common external tariff; master v4.4 section 8.3.45 keeps a customs union apart from the German
Confederation (politics and defence), personal unions and Habsburg internal jurisdiction. This module loads that
comparison as data, keeps each relation kind separate and answers "what was the state on a date" from the recorded
entry dates only.

It never changes the game: none of these polities but PRU/GBR is a country of the 1836 scenario, a reference date
(``historical_entry_reference``) is never scheduled or forced, a date of unconfirmed kind (``undetermined_date``) is
never read as an entry date, and no historical tariff is entered (``tariff_policy``). The sandbox customs union of
``customs_union`` uses its synthetic test rate.
"""

from __future__ import annotations

import datetime as _dt
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

PATH = Path(__file__).resolve().parents[2] / "data" / "history" / "1836" / "trade_relations.json"
SCHEMA = "ets.m44.trade_relations.v1"

KIND_CUSTOMS_UNION = "customs_union"
KINDS = {
    KIND_CUSTOMS_UNION: "관세동맹(통상 협정)",
    "political_defence_confederation": "정치·방위 연방",
    "personal_union": "동군연합",
    "internal_administration": "제국 내부 행정·관할",
}
STATUSES = {"IN_FORCE": "발효", "SIGNED": "서명만(미발효)", "UNSIGNED": "미서명", "NOT_YET": "아직 회원 아님"}
TERRITORIES = {"game_regions_of_PRU": "게임 내 프로이센 지역(지역별 사료 대조 안 됨)",
               "polity_only": "게임에 없는 정치체(관세 효과 없음)",
               "federal_lands_only": "연방 소속 영토만",
               "relation_only": "관계 기록만(게임 국가지만 관세 효과 없음)"}
_REL_KEYS = {"id", "kind", "name_ko", "internal_exemption", "common_external_tariff", "sources", "members"}
_MEM_KEYS = {"polity", "game_country", "status_at_start", "signed_date", "entry_date", "historical_entry_reference",
             "territory", "note_ko"}
_MEM_OPT = {"undetermined_date", "undetermined_date_kind_ko"}
# Field names a historical tariff schedule would bring in: refused, see tariff_policy.
_FORBIDDEN = ("rate", "percent", "duty", "tariff_schedule", "per_weight", "cet_rate")


class FixtureError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Member:
    polity: str
    game_country: str | None
    status_at_start: str
    signed_date: str | None
    entry_date: str | None
    historical_entry_reference: str | None
    undetermined_date: str | None
    undetermined_date_kind_ko: str
    territory: str
    note_ko: str


@dataclass(frozen=True, slots=True)
class Relation:
    id: str
    kind: str
    kind_ko: str
    name_ko: str
    internal_exemption: bool
    common_external_tariff: str
    sources: tuple[str, ...]
    members: tuple[Member, ...]

    @property
    def is_customs_union(self) -> bool:
        return self.kind == KIND_CUSTOMS_UNION


@dataclass(frozen=True, slots=True)
class Fixture:
    start_date: str
    tariff_rates_entered: bool
    tariff_reason_ko: str
    relations: tuple[Relation, ...]

    def get(self, rid: str) -> Relation:
        for r in self.relations:
            if r.id == rid:
                return r
        raise KeyError(rid)


def _date(x, what: str) -> str | None:
    if x is None:
        return None
    if not isinstance(x, str):
        raise FixtureError(f"{what}: 날짜는 YYYY-MM-DD 문자열이어야 합니다")
    try:
        _dt.date.fromisoformat(x)
    except ValueError as exc:
        raise FixtureError(f"{what}: {exc}") from exc
    return x


def _no_rates(obj, where: str) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if any(f in k.lower() for f in _FORBIDDEN):
                raise FixtureError(f"{where}.{k}: 역사 관세 값은 넣지 않습니다(검증 전, 중량당 관세의 퍼센트 환산 금지)")
            _no_rates(v, f"{where}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _no_rates(v, f"{where}[{i}]")


def parse(raw: dict) -> Fixture:
    """Validate and build the fixture. Refuses unknown kinds/statuses, entry dates on members that are not in force,
    a reference or undetermined date used as an entry date, and any field that would carry a historical tariff."""
    if not isinstance(raw, dict) or raw.get("schema") != SCHEMA:
        raise FixtureError("trade_relations: schema가 맞지 않습니다")
    start = _date(raw.get("start_date"), "start_date")
    pol = raw.get("tariff_policy")
    if not (isinstance(pol, dict) and pol.get("historical_rates_entered") is False and pol.get("reason_ko")):
        raise FixtureError("tariff_policy: 역사 관세 미입력(historical_rates_entered=false)과 이유가 있어야 합니다")
    rels = []
    seen = set()
    for r in raw.get("relations", []):
        _no_rates({k: v for k, v in r.items() if k != "members"}, r.get("id", "?"))
        for m in r.get("members", []):
            _no_rates(m, f"{r.get('id', '?')}.{m.get('polity', '?')}")
        extra = set(r) - _REL_KEYS - {"members_note_ko"}
        if not _REL_KEYS <= set(r) or extra:
            raise FixtureError(f"{r.get('id')}: 항목 구성이 맞지 않습니다")
        if r["kind"] not in KINDS or r["id"] in seen:
            raise FixtureError(f"{r['id']}: 관계 종류 또는 id가 맞지 않습니다")
        seen.add(r["id"])
        cu = r["kind"] == KIND_CUSTOMS_UNION
        if r["internal_exemption"] is not cu:
            raise FixtureError(f"{r['id']}: 역내 면세는 관세동맹에만 있습니다")
        if r["common_external_tariff"] != ("unverified" if cu else "none"):
            raise FixtureError(f"{r['id']}: 공동 대외관세는 관세동맹만 'unverified', 나머지는 'none'")
        members = []
        pols = set()
        for m in r["members"]:
            if not (_MEM_KEYS <= set(m) and set(m) <= _MEM_KEYS | _MEM_OPT):
                raise FixtureError(f"{r['id']}.{m.get('polity')}: 회원 항목 구성이 맞지 않습니다")
            if m["status_at_start"] not in STATUSES or m["territory"] not in TERRITORIES or m["polity"] in pols:
                raise FixtureError(f"{r['id']}.{m['polity']}: 상태·영토 값이 맞지 않습니다")
            pols.add(m["polity"])
            where = f"{r['id']}.{m['polity']}"
            entry = _date(m["entry_date"], where + ".entry_date")
            ref = _date(m["historical_entry_reference"], where + ".historical_entry_reference")
            und = _date(m.get("undetermined_date"), where + ".undetermined_date")
            if entry is not None and (m["status_at_start"] != "IN_FORCE" or entry > start):
                raise FixtureError(f"{where}: 시작일에 발효 중인 회원만 시작일 이전 발효일을 가집니다")
            if m["status_at_start"] in ("SIGNED", "UNSIGNED", "NOT_YET") and entry is not None:
                raise FixtureError(f"{where}: 미발효 회원에 발효일이 있습니다")
            if ref is not None and ref <= start:
                raise FixtureError(f"{where}: 참고 발효일은 시작일 뒤의 역사 기록이어야 합니다")
            if und is not None and (entry == und or ref == und or not m.get("undetermined_date_kind_ko")):
                raise FixtureError(f"{where}: 종류 미확인 날짜를 발효일로 쓰지 않습니다")
            members.append(Member(m["polity"], m["game_country"], m["status_at_start"],
                                  _date(m["signed_date"], where + ".signed_date"), entry, ref, und,
                                  str(m.get("undetermined_date_kind_ko", "")), m["territory"], m["note_ko"]))
        rels.append(Relation(r["id"], r["kind"], KINDS[r["kind"]], r["name_ko"], bool(r["internal_exemption"]),
                             r["common_external_tariff"], tuple(r["sources"]), tuple(members)))
    return Fixture(start, False, pol["reason_ko"], tuple(rels))


@lru_cache(maxsize=1)
def load() -> Fixture:
    return parse(json.loads(PATH.read_text(encoding="utf-8")))


def status_on(member: Member, date: str, start: str) -> str:
    """The member's state on ``date`` from recorded facts only: the start state, and entry dates on or before
    ``date``. A reference date or a date of unconfirmed kind never moves a member forward (not forced)."""
    _date(date, "date")
    if member.entry_date is not None and member.entry_date <= date:
        return "IN_FORCE"
    if date < start:
        return "UNKNOWN"
    return member.status_at_start


def in_force_on(rel: Relation, date: str, start: str) -> tuple[str, ...]:
    return tuple(m.polity for m in rel.members if status_on(m, date, start) == "IN_FORCE")


def customs_relations_of(polity: str, fx: Fixture | None = None) -> tuple[str, ...]:
    """Ids of the customs unions a polity belongs to (any status). Other relation kinds never count."""
    fx = fx or load()
    return tuple(r.id for r in fx.relations if r.is_customs_union and any(m.polity == polity for m in r.members))


def comparison(fx: Fixture | None = None) -> list[dict]:
    """Zollverein vs Steuerverein on the four axes the roadmap names, as of the start date."""
    fx = fx or load()
    out = []
    for r in fx.relations:
        if not r.is_customs_union:
            continue
        out.append({
            "id": r.id, "name_ko": r.name_ko,
            "in_force_at_start": in_force_on(r, fx.start_date, fx.start_date),
            "signed_only_at_start": tuple(m.polity for m in r.members if m.status_at_start == "SIGNED"),
            "not_member_at_start": tuple(m.polity for m in r.members if m.status_at_start in ("UNSIGNED", "NOT_YET")),
            "entry_dates": {m.polity: m.entry_date for m in r.members},
            "reference_dates_not_forced": {m.polity: m.historical_entry_reference for m in r.members
                                           if m.historical_entry_reference},
            "undetermined_dates": {m.polity: m.undetermined_date for m in r.members if m.undetermined_date},
            "game_countries": tuple(m.game_country for m in r.members if m.game_country),
            "internal_exemption": r.internal_exemption,
            "common_external_tariff": "역사 세율 미입력(검증 전)",
        })
    return out


def display_lines(fx: Fixture | None = None) -> list[str]:
    """Korean read-only lines for the treaty tab (historical record, never applied)."""
    fx = fx or load()
    lines = [f"역사 기록(읽기 전용, 게임에 적용하지 않음) · 기준일 {fx.start_date}", "관세: " + fx.tariff_reason_ko]
    for r in fx.relations:
        lines.append(f"■ {r.name_ko} — {r.kind_ko}" + (" · 역내 면세 · 공동 대외관세: 역사 세율 미입력" if r.is_customs_union
                                                       else " · 관세 효과 없음"))
        for m in r.members:
            parts = [f"  {m.polity}", STATUSES[m.status_at_start]]
            if m.entry_date:
                parts.append(f"발효 {m.entry_date}")
            if m.historical_entry_reference:
                parts.append(f"역사상 발효 {m.historical_entry_reference}(기록만, 강제 안 함)")
            if m.undetermined_date:
                parts.append(f"날짜 {m.undetermined_date}(종류 미확인, 발효일 아님)")
            parts.append(TERRITORIES[m.territory])
            lines.append(" · ".join(parts))
    return lines
