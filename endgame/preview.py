"""Truthful 2100 preview: raw values as they are, every undecided part marked unknown, no total and no winner.

The canonical formula (§8.5.7) needs four inputs normalized to 0..1000. No normalization rule is approved, so every
normalized value here is ``None`` with the reason, the total is ``None`` and the status is ``INCOMPLETE``. The SOL early
victory is read from the existing polity definition record and reported as not judged. Nothing here writes to the
state, ends the game or decides a winner; play simply continues past 2100 (sandbox), as it already does.

Two text views, neither wired into the game:
- ``format_preview_lines``: the player view, plain Korean, calendar dates only (year and week 1..52), country names,
  no codes, ids, document references or internal week indexes;
- ``format_diagnostic_lines``: the developer view with the canon reference, internal 0-based week indexes, country
  tags, record status codes and the SOL definition ids.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from endgame.raw_metrics import RawMetrics, collect_raw_metrics
from endgame.score import CANON_REF, COMPONENTS, WEIGHTS

ROOT = Path(__file__).resolve().parents[1]
POLITY_DEFS = ROOT / "data" / "politics" / "m5c_polity_definitions.json"
TECH_REGISTRY = ROOT / "data" / "tech" / "m43_design_registry_124.json"

UNDECIDED = {
    "prestige": "정규화 분모 미정 (CONTENT-INTEGRATION-01 / 사용자 결정)",
    "gdp": "정규화 분모와 GDP 기간(주간 값/연간 합) 미정",
    "space": "분모와 '우주 인구'와 '자급' 사이 내부 비율 미정",
    "milestone": "마일스톤 정규화, 위신과의 중복 반영, 공동 순위 처리 미정",
}
SETTLEMENT_UNDECIDED = (
    "결산 주(2100 W01 또는 W52)",
    "동점 처리",
    "결산 참가국(종속국·해방국·소멸국 포함 여부)",
)


@dataclass(frozen=True, slots=True)
class ComponentPreview:
    name: str
    weight: float
    raw: dict
    normalized: float | None
    reason: str


@dataclass(frozen=True, slots=True)
class CountryPreview:
    tag: str
    name: str
    components: tuple[ComponentPreview, ...]
    total: float | None
    status: str  # always "INCOMPLETE" while any component is unknown


@dataclass(frozen=True, slots=True)
class SolStatus:
    status: str  # "NOT_JUDGED"
    definition_id: str | None
    definition_status: str | None
    engine_ref: object
    requires_tech_key: str | None
    requires_tech_permanent_id: object
    undecided: tuple[str, ...]
    note: str


@dataclass(frozen=True, slots=True)
class Preview:
    canon: str
    raw: RawMetrics
    countries: tuple[CountryPreview, ...]
    settlement_undecided: tuple[str, ...]
    sol: SolStatus
    winner: None = None  # never decided here


def _read_json(path: Path):
    return json.loads(path.read_bytes().decode("utf-8"))


def sol_status() -> SolStatus:
    """What the repository records about SOL, read-only. The game does not check the formation conditions."""
    defs = _read_json(POLITY_DEFS)
    row = next((r for r in defs["polity_forms"] if r.get("design_code") == "SOL"), None)
    tech_key = row.get("requires_tech") if row else None
    perm = None
    if tech_key:
        reg = _read_json(TECH_REGISTRY)
        t = next((x for x in reg["rows"] if x.get("review_key") == tech_key), None)
        perm = t.get("permanent_id") if t else None
    return SolStatus(
        "NOT_JUDGED", row.get("id") if row else None, row.get("definition_status") if row else None,
        row.get("engine_ref") if row else None, tech_key, perm, tuple(row.get("undecided_ko", ())) if row else (),
        "SOL 형성 시 조기 승리 + 이후 샌드박스(§8.5.7)는 유지되나, 정확한 영역·국가·기술·권한 조건이 정해지지 않아 판정하지 않는다. "
        "M1 시나리오의 국가 코드 'SOL'은 태양계 통합 연방이 아니다.",
    )


def build_preview(st) -> Preview:
    raw = collect_raw_metrics(st)
    space_by_owner: dict[str, list] = {}
    for r in raw.space_regions:
        if r.owner is not None:
            space_by_owner.setdefault(r.owner, []).append(r)
    countries = []
    for c in raw.countries:
        regions = space_by_owner.get(c.tag, [])
        raws = {
            "prestige": {"prestige": c.prestige},
            "gdp": {"gdp_weekly_value_added": c.gdp_weekly_value_added},
            "space": {
                "non_earth_pop": c.non_earth_pop,
                "non_earth_regions": c.non_earth_regions,
                "self_sufficiency_stored": {r.code: r.self_sufficiency_stored for r in regions},
                "self_sufficiency_instant": {r.code: round(r.self_sufficiency_instant, 6) for r in regions},
            },
            "milestone": {
                "achieved": list(c.milestones),  # from country_milestones only; nothing is added from other records
                # The country's entries in the stored reward list. The position is the stored append order, NOT a
                # rank: same-week recipients share one award and the list can be longer than three.
                "reward_record": {
                    m.milestone_id: {
                        "stored_position_not_rank": m.recorded_order.index(c.tag) + 1,
                        "shared_award_verified": c.tag in m.verified_shared_award,
                        "rank": None,
                    }
                    for m in raw.milestones if c.tag in m.recorded_order
                },
                # In the reward list but not in the country's own record: the records disagree; not counted.
                "record_mismatch": [m.milestone_id for m in raw.milestones
                                    if c.tag in m.recorded_order and c.tag not in m.achievers],
            },
        }
        comps = tuple(ComponentPreview(k, WEIGHTS[k], raws[k], None, UNDECIDED[k]) for k in COMPONENTS)
        countries.append(CountryPreview(c.tag, c.name, comps, None, "INCOMPLETE"))
    return Preview(CANON_REF, raw, tuple(countries), SETTLEMENT_UNDECIDED, sol_status())


def _date(year: int, week: int) -> str:
    return f"{year}년 {week}주차"


def _num(v: float, decimals: int = 2) -> str:
    """A prestige value as shown to the player: thousands separators, at most ``decimals`` decimals, no trailing
    zeros."""
    return f"{v:,.{decimals}f}".rstrip("0").rstrip(".")


def prestige_labels(values) -> dict[float, str]:
    """How each raw prestige value is shown, so that different stored values never look the same and equal ones
    always do. Two decimals as before; only values whose text would be shared with a different value get more
    decimals, one at a time, until they differ (310 and 310.001 are shown as "310" and "310.001"). Should no
    decimal count up to 15 parts them, the shortest exact form of the stored number is used. Nothing is rounded into a tie and
    no value is changed: this is the text only."""
    distinct = sorted({float(v) for v in values})
    labels = {v: _num(v) for v in distinct}

    def clashing() -> list[float]:
        seen: dict[str, list[float]] = {}
        for v in distinct:
            seen.setdefault(labels[v], []).append(v)
        return [v for group in seen.values() if len(group) > 1 for v in group]

    for decimals in range(3, 16):
        clash = clashing()
        if not clash:
            return labels
        for v in clash:
            labels[v] = _num(v, decimals)
    for v in clashing():
        labels[v] = f"{v:,}"  # the shortest text that reads back as exactly this stored number
    return labels


def _when_lines(b) -> list[str]:
    """Where the current date stands against the settlement year. 2100 W01 and W52 are named separately, and after
    2100 the text says the game is still running now and the values are today's, not those of 2100."""
    year = f"결산 해: {_date(2100, 1)} ~ {_date(2100, 52)}."
    now = _date(b.current_year, b.current_week_of_year)
    if b.current_year < 2100:
        return [f"지금은 {now}입니다. {year}",
                f"{_date(2100, 1)}까지 {b.weeks_until_w01}주 남았습니다. 그때도 게임은 계속되며, 자동으로 승자를 정하지 않습니다."]
    if b.current_year == 2100:
        return [f"지금은 {now}로, 결산 해 안에 있습니다. {year}",
                "게임은 그대로 계속되며, 자동으로 끝나거나 승자를 정하지 않습니다."]
    return [f"지금은 {now}이고 게임은 계속 진행 중입니다. {year} 이 기간은 이미 지났습니다.",
            "아래 값은 2100년 당시의 값이 아니라 지금의 값입니다. 자동으로 끝나거나 승자를 정하지 않습니다."]


def format_preview_lines(pv: Preview) -> list[str]:
    """Player view: plain Korean, calendar dates (week of year 1..52), country names; no codes or internal indexes.
    Standalone; not wired into the HUD."""
    b = pv.raw.boundary
    lines = [
        "2100년 결산 미리보기 (아직 완성되지 않은 계산)",
        *_when_lines(b),
        "점수는 위신 30%, 경제 규모(GDP) 30%, 우주 인구와 자급 25%, 우주 업적(마일스톤) 15%를 더해 정합니다.",
        "각 항목을 0~1000점으로 바꾸는 방법이 아직 정해지지 않아 점수와 순위는 계산하지 않습니다. 아래는 지금의 실제 값입니다.",
    ]
    # Equal prestige: the same stored value, compared exactly. Only the sameness is stated; no rank is made from it.
    prestige = {c.tag: float(dict((k.name, k.raw) for k in c.components)["prestige"]["prestige"]) for c in pv.countries}
    names = {c.tag: c.name for c in pv.countries}
    equal = {t: [u for u in prestige if u != t and prestige[u] == v] for t, v in prestige.items()}
    label = prestige_labels(prestige.values())
    for c in pv.countries:
        raw = {k.name: k.raw for k in c.components}
        ms = raw["milestone"]
        p = prestige[c.tag]
        shown = label[p]
        if equal[c.tag]:
            shown += f" (동일 위신: {', '.join(names[u] for u in equal[c.tag])})"
        line = (f"- {c.name}: 위신 {shown}, 지난주 GDP {raw['gdp']['gdp_weekly_value_added']:,.0f}, "
                f"우주 인구 {raw['space']['non_earth_pop']:,}명, 마일스톤 {len(ms['achieved'])}/11")
        if ms["record_mismatch"]:
            line += (f" (기록이 서로 맞지 않는 마일스톤 {len(ms['record_mismatch'])}개: 달성 여부가 확실하지 않아 "
                     "개수에 넣지 않았습니다)")
        lines.append(line + ", 점수 미정")
    groups = sorted({tuple(sorted([t, *equal[t]], key=list(prestige).index)) for t in prestige if equal[t]},
                    key=lambda g: list(prestige).index(g[0]))
    for g in groups:
        lines.append(f"동일 위신 {label[prestige[g[0]]]}: {', '.join(names[t] for t in g)}. "
                     "위신이 같아도 합성 점수, 공동 순위, 승자는 아직 정하지 않습니다.")
    lines.append("마일스톤을 같은 주에 함께 달성한 나라들은 같은 보상을 받습니다. 저장된 순서는 순위가 아닙니다.")
    lines.append("아직 정해지지 않은 것: 결산 시점, 동점 처리, 결산에 넣을 나라.")
    lines.append("태양계 통합 연방 조기 승리: 조건이 아직 정해지지 않아 판정하지 않습니다.")
    return lines


def format_diagnostic_lines(pv: Preview) -> list[str]:
    """Developer view: canon reference, internal 0-based week indexes, tags, record status codes, SOL ids."""
    b = pv.raw.boundary
    lines = [
        f"canon: {pv.canon}",
        f"current_week={b.current_week} (0-based) -> {b.current_year} W{b.current_week_of_year:02d}; "
        f"2100 W01 = week {b.w01_week}, W52 = week {b.w52_week}; reached_2100={b.reached_2100}",
        "status: INCOMPLETE (no normalization rule), total=None, winner=None",
    ]
    pres = [(c.tag, dict((k.name, k.raw) for k in c.components)["prestige"]["prestige"]) for c in pv.countries]
    eq = [[t for t, v in pres if v == pv0] for pv0 in dict.fromkeys(v for _, v in pres)]
    lines.append(f"equal_prestige_groups={[g for g in eq if len(g) > 1]} (sameness only; rank=None)")
    for c in pv.countries:
        raw = {k.name: k.raw for k in c.components}
        lines.append(f"- {c.tag}: prestige={raw['prestige']['prestige']!r} gdp_week={raw['gdp']['gdp_weekly_value_added']!r} "
                     f"non_earth_pop={raw['space']['non_earth_pop']} milestones={raw['milestone']['achieved']} "
                     f"reward_record={raw['milestone']['reward_record']} mismatch={raw['milestone']['record_mismatch']}")
    for m in pv.raw.milestones:
        if m.recorded_order or m.achievers:
            lines.append(f"  {m.milestone_id}: stored={list(m.recorded_order)} achievers={list(m.achievers)} "
                         f"status={m.reward_record_status} shared={list(m.verified_shared_award)} rank=None")
    lines += [f"record_issue: {x}" for x in pv.raw.record_issues]
    lines += [f"not_stored: {x}" for x in pv.raw.not_stored]
    lines.append("settlement_undecided: " + "; ".join(pv.settlement_undecided))
    s = pv.sol
    lines.append(f"SOL: {s.status} definition={s.definition_id} engine_ref={s.engine_ref} "
                 f"tech={s.requires_tech_key} permanent_id={s.requires_tech_permanent_id}")
    return lines
