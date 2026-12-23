"""What one player may see of the 2100 settlement preview (ETS-ENDGAME-UI-RAW-R1, opt-in, read-only).

Built from a read-only StateSnapshot only (``endgame.snapshot_view``). It adds no rule of its own:
- the raw values are those of ``endgame.raw_metrics`` (the foundation, checked against the state in its tests);
- what is hidden follows the screens' one visibility rule (``game.politics.polity_foundation.site_shown``): a space site
  is shown if it is on Earth, explored, or governed by the player. The player's own values are complete. For every
  other country GDP and space population count only the places the player can see, and every other country's row
  says so in the same words, so a row never tells whether anything was left out;
- prestige is not tied to a place and is shown for every country, with exact equality named as "동일 위신";
- milestones are the countries' own records (``country_milestones``); a reward-list entry without one is reported as a
  disagreement and not counted;
- score, normalization, rank, winner and the SOL victory are not decided: they stay "미정" / not judged.
The values are always the snapshot's own week ("기준 시점"). Nothing of a past week is rebuilt: a past 2100 is not
stored, so after 2100 the view says its values are today's.
"""

from __future__ import annotations

from dataclasses import dataclass

from endgame.calendar import SETTLEMENT_YEAR, boundary
from endgame.preview import _date, _when_lines, prestige_labels, sol_status
from endgame.raw_metrics import collect_raw_metrics
from endgame.score import WEIGHTS
from endgame.snapshot_view import SnapshotView
from game.core.constants import LAYER_EARTH

LIMITS = (
    "이 화면은 시험용이며 원자료만 보여 줍니다. 점수, 순위, 승자는 계산하지 않습니다.",
    "각 항목을 0~1000점으로 바꾸는 방법, GDP 기간, 우주 항목 비율, 마일스톤 처리, 결산 시점, 동점 처리, "
    "결산 참가국, 태양계 통합 연방 조건이 아직 정해지지 않았습니다.",
    "다른 나라의 GDP와 우주 인구는 내가 볼 수 있는 지역만 셉니다(탐사하지 않은 다른 나라 우주 거점은 빠집니다).",
)
OTHER_SCOPE = "보이는 지역만"


@dataclass(frozen=True, slots=True)
class CountryRow:
    tag: str
    name: str
    is_player: bool
    prestige: float
    prestige_label: str  # the text shown (endgame.preview.prestige_labels: different values never look the same)
    equal_prestige_with: tuple[str, ...]  # names of the other countries with exactly the same prestige
    gdp: float  # player: the HUD GDP; others: visible regions only
    space_pop: int  # player: all own non-Earth population; others: visible sites only
    milestones: int  # from the country's own record, of 11
    milestone_mismatch: int  # reward-list entries without the country's own record (not counted)
    scope: str  # "" for the player, OTHER_SCOPE for every other country
    score: None = None
    rank: None = None


@dataclass(frozen=True, slots=True)
class OwnBase:
    name: str
    pop: int
    self_sufficiency_stored: float | None  # None = not evaluated yet
    self_sufficiency_now: float


@dataclass(frozen=True, slots=True)
class PlayerView:
    player_tag: str
    reference_date: str  # the week the values belong to
    phase: str  # "before" | "during" | "after" 2100
    when: tuple[str, ...]
    rows: tuple[CountryRow, ...]
    equal_prestige: tuple[str, ...]  # one sentence per group of equal prestige
    own_bases: tuple[OwnBase, ...]
    sol: str
    limits: tuple[str, ...] = LIMITS
    weights: tuple[tuple[str, float], ...] = tuple(WEIGHTS.items())
    winner: None = None


def phase_of(start_year: int, week: int) -> str:
    y = boundary(start_year, week).current_year
    return "before" if y < SETTLEMENT_YEAR else ("during" if y == SETTLEMENT_YEAR else "after")


def shown(snap, player: int, r: int) -> bool:
    """game.politics.polity_foundation.site_shown, on the snapshot."""
    return (int(snap.region_layers[r]) == LAYER_EARTH or int(snap.region_explored[r]) != 0
            or int(snap.region_owner_country_id[r]) == player)


def build_player_view(snap, player: int) -> PlayerView:
    raw = collect_raw_metrics(SnapshotView(snap))
    b = raw.boundary
    n_r = int(snap.region_ids.shape[0])
    n_c = len(raw.countries)
    vis_gdp = [0.0] * n_c
    vis_space = [0] * n_c
    bldgs: dict[int, list[int]] = {}
    for i in range(int(snap.bldg_ids.shape[0])):
        bldgs.setdefault(int(snap.bldg_region_id[i]), []).append(i)
    for r in range(n_r):  # the same order of addition as the HUD GDP (endgame.raw_metrics.gdp_by_country)
        oc = int(snap.region_owner_country_id[r])
        if not (0 <= oc < n_c) or not shown(snap, player, r):
            continue
        for i in bldgs.get(r, ()):
            vis_gdp[oc] += max(0.0, float(snap.bldg_revenue[i]) - float(snap.bldg_input_cost[i]))
        if int(snap.region_layers[r]) != LAYER_EARTH:
            vis_space[oc] += int(snap.region_pop[r])
    prestige = {c.tag: c.prestige for c in raw.countries}
    label = prestige_labels(prestige.values())
    names = {c.tag: c.name for c in raw.countries}
    order = [c.tag for c in raw.countries]
    rows = []
    for c in raw.countries:
        me = c.index == player
        rows.append(CountryRow(
            c.tag, c.name, me, c.prestige, label[c.prestige],
            tuple(names[u] for u in order if u != c.tag and prestige[u] == c.prestige),
            c.gdp_weekly_value_added if me else vis_gdp[c.index],
            c.non_earth_pop if me else vis_space[c.index],
            len(c.milestones),
            sum(1 for m in raw.milestones if c.tag in m.recorded_order and c.tag not in m.achievers),
            "" if me else OTHER_SCOPE,
        ))
    groups = []
    for t in order:
        g = [u for u in order if prestige[u] == prestige[t]]
        if len(g) > 1 and g[0] == t:
            groups.append(f"동일 위신 {label[prestige[t]]}: {', '.join(names[u] for u in g)}. "
                          "위신이 같아도 합성 점수, 공동 순위, 승자는 아직 정하지 않습니다.")
    me_tag = order[player] if 0 <= player < n_c else ""
    names_r = snap.region_display_names
    own = tuple(OwnBase(names_r[r.index] if r.index < len(names_r) else r.code, r.pop, r.self_sufficiency_stored,
                        r.self_sufficiency_instant)
                for r in raw.space_regions if r.owner == me_tag)
    sol = sol_status()
    return PlayerView(me_tag, _date(b.current_year, b.current_week_of_year), phase_of(b.start_year, b.current_week),
                      tuple(_when_lines(b)), tuple(rows), tuple(groups), own,
                      "태양계 통합 연방 조기 승리: 조건이 아직 정해지지 않아 판정하지 않습니다." if sol.status == "NOT_JUDGED"
                      else "태양계 통합 연방 조기 승리: 판정하지 않습니다.")


def arrival_notice(phase: str, date: str, loaded: bool = False, settlement: bool = False) -> tuple[str, str] | None:
    """Title and text of the once-per-phase notice; None before 2100. ``date`` is the week the notice appeared, named
    as such: the notice may stay open while the game goes on (the window shows the current week on its own line).
    ``settlement``: the game keeps the 2100 settlement record (endgame.settlement), so 2100 itself has its own window."""
    first = "불러온 게임입니다. " if loaded else ""
    if phase == "during":
        return ("2100년 결산 해", f"{first}이 알림이 뜬 시점: {date}. 그때 게임은 결산 해(2100년 1주차~52주차) 안에 있었습니다. "
                "게임은 그대로 계속되며, 자동으로 끝나거나 승자를 정하지 않습니다. "
                "결산 미리보기는 열 때의 원자료만 보여 주고 점수와 순위는 아직 정하지 않습니다.")
    if phase == "after" and settlement:
        return ("결산 해가 지난 게임", f"{first}이 알림이 뜬 시점: {date}. 그때 결산 해(2100년 1주차~52주차)는 이미 지났고 "
                "게임은 계속 진행 중이었습니다. 2100년 결산은 '2100 결산(시험)' 창에 따로 저장되어 있고, "
                "결산 미리보기는 열 때의 값을 보여 줍니다.")
    if phase == "after":
        return ("결산 해가 지난 게임", f"{first}이 알림이 뜬 시점: {date}. 그때 결산 해(2100년 1주차~52주차)는 이미 지났고 "
                "게임은 계속 진행 중이었습니다. 2100년 당시의 값은 저장되어 있지 않아 보여 줄 수 없고, "
                "결산 미리보기는 열 때의 값을 보여 줍니다. 점수와 순위는 아직 정하지 않습니다.")
    return None


def player_lines(v: PlayerView) -> list[str]:
    """The same view as plain Korean lines (for tests and a text fallback)."""
    out = [f"기준 시점: {v.reference_date} (지금 값)", *v.when, *v.limits]
    for r in v.rows:
        p = r.prestige_label + (f" (동일 위신: {', '.join(r.equal_prestige_with)})" if r.equal_prestige_with else "")
        scope = f" [{r.scope}]" if r.scope else ""
        mm = f" (기록이 서로 맞지 않는 마일스톤 {r.milestone_mismatch}개: 개수에 넣지 않음)" if r.milestone_mismatch else ""
        out.append(f"- {r.name}{' (나)' if r.is_player else ''}: 위신 {p}, 지난주 GDP {r.gdp:,.0f}{scope}, "
                   f"우주 인구 {r.space_pop:,}명{scope}, 마일스톤 {r.milestones}/11{mm}, 점수 미정")
    out += list(v.equal_prestige)
    for base in v.own_bases:
        kept = "아직 계산 전" if base.self_sufficiency_stored is None else f"{base.self_sufficiency_stored:.1f}"
        out.append(f"  내 거점 {base.name}: 인구 {base.pop:,}명, 자급률(누적) {kept}, 이번 주 {base.self_sufficiency_now:.1f}")
    out.append(v.sol)
    return out
