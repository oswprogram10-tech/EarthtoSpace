"""Truthful 2100 preview: raw values as they are, every undecided part marked unknown, no total and no winner.

The canonical formula (§8.5.7) needs four inputs normalized to 0..1000. No normalization rule is approved, so every
normalized value here is ``None`` with the reason, the total is ``None`` and the status is ``INCOMPLETE``. The SOL early
victory is read from the existing polity definition record and reported as not judged. Nothing here writes to the
state, ends the game or decides a winner; play simply continues past 2100 (sandbox), as it already does.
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
    by_ms = {m.milestone_id: m for m in raw.milestones}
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
                "achieved": list(c.milestones),
                "recorded_first_three_positions": {
                    m: by_ms[m].recorded_order.index(c.tag) + 1 for m in c.milestones if c.tag in by_ms[m].recorded_order
                },
            },
        }
        comps = tuple(ComponentPreview(k, WEIGHTS[k], raws[k], None, UNDECIDED[k]) for k in COMPONENTS)
        countries.append(CountryPreview(c.tag, c.name, comps, None, "INCOMPLETE"))
    return Preview(CANON_REF, raw, tuple(countries), SETTLEMENT_UNDECIDED, sol_status())


def format_preview_lines(pv: Preview) -> list[str]:
    """Plain Korean text lines (standalone; not wired into the HUD)."""
    b = pv.raw.boundary
    lines = [
        f"2100년 결산 미리보기 — {pv.canon}",
        f"현재 {b.current_year}년 W{b.current_week_of_year:02d} (주 {b.current_week}), 2100 W01 = 주 {b.w01_week}, W52 = 주 {b.w52_week}",
        ("2100년 이후: 게임은 계속된다(샌드박스). 자동 결산·승리 판정 없음." if b.reached_2100
         else f"2100 W01까지 {b.weeks_until_w01}주. 자동 결산·승리 판정 없음."),
        "점수 = 0.30×위신 + 0.30×GDP + 0.25×우주 인구·자급 + 0.15×마일스톤 (각 0~1000). 정규화 규칙 미정 → 합계 미산출.",
    ]
    for c in pv.countries:
        raw = {k.name: k.raw for k in c.components}
        lines.append(
            f"- {c.tag}: 위신 {raw['prestige']['prestige']:.1f} · GDP(주간) {raw['gdp']['gdp_weekly_value_added']:,.0f} · "
            f"우주 인구 {raw['space']['non_earth_pop']:,} · 마일스톤 {len(raw['milestone']['achieved'])}/11 · 합계 미정")
    lines.append("미정: " + ", ".join(pv.settlement_undecided))
    lines.append(f"SOL 조기 승리: 판정 안 함 ({pv.sol.status})")
    return lines
