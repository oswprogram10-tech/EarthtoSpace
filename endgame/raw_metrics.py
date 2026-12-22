"""Pure raw-metrics collector for the 2100 settlement (master design v4.4 §8.5.7).

It reads values that the game already keeps and returns frozen records. It never writes to the state: no array, list,
dict or RNG field is touched (tests/test_endgame_foundation.py checks the state hash, the dict records and the save bytes
before and after). It does not normalize, weigh, rank or judge anything.

Sources, each the existing single source:
- prestige: ``SimState.country_prestige`` (raw, includes every prestige change, milestone rewards among them).
- GDP: the HUD's GDP of ``game.core.state_diff`` (sum over buildings of max(0, revenue - input cost) of the last tick,
  credited to the owner of the building's region, same order of addition). Weekly value added, not annual.
- population: ``pop_size`` by region owner; non-Earth = ``region_layer != LAYER_EARTH``.
- self-sufficiency S: the stored ``region_self_sufficiency_ema`` (-1 = never evaluated -> None) and the instantaneous
  value of ``game.politics.independence._compute_local_self_sufficiency_pct`` (local goods; separate atmosphere /
  airless rules), which only reads the state.
- milestones: the 11 ids of ``game.space.missions`` (6 of 2035, 5 of 1957) and the stored records
  ``global_milestones`` (the reward list) and ``country_milestones`` (every achiever).

The reward list is not a ranking. Under the award rule of ``game.space.missions.advance_missions_week`` every country
that completes the milestone in one weekly tick while the list held fewer than three entries before that tick is
appended (in processing order) and receives the same reward, ``rewards[entries before the tick]``. Four countries in
the first week therefore make a list of four, all first. The list position is kept as stored and never presented as a
rank; the collector only adds what the stored list proves (see ``MilestoneRecord.reward_record_status``).
"""

from __future__ import annotations

from dataclasses import dataclass

from endgame.calendar import Boundary, boundary
from game.core.constants import LAYER_EARTH
from game.politics.independence import _compute_local_self_sufficiency_pct
from game.space.missions import M3_MILESTONE_DEFS, MILESTONE_DEFS

# The catalogue, in the game's own order: (id, name, set, prestige rewards by entries before the tick: 0, 1, 2)
MILESTONE_CATALOGUE: tuple[tuple[str, str, str, tuple[float, float, float]], ...] = tuple(
    (m[0], m[1], "2035", tuple(m[2])) for m in MILESTONE_DEFS
) + tuple((m[0], m[1], "1957", tuple(m[2])) for m in M3_MILESTONE_DEFS)
MILESTONE_IDS: tuple[str, ...] = tuple(m[0] for m in MILESTONE_CATALOGUE)

# Facts the current records do not keep. The preview shows them as unknown instead of guessing.
NOT_STORED = (
    "milestone_week: the week a milestone was achieved is not stored",
    "milestone_shared_award: same-week recipients share one award in play, but global_milestones keeps only an order; "
    "only a list longer than three proves a shared award (its 3rd to last entries)",
    "milestone_award_tier: the reward each recipient received is not stored; a list position is not a rank",
    "milestone_prestige_share: milestone rewards are added into country_prestige and cannot be separated from it",
)


@dataclass(frozen=True, slots=True)
class RawCountry:
    index: int
    tag: str
    uid: int
    name: str
    prestige: float
    gdp_weekly_value_added: float
    earth_pop: int
    non_earth_pop: int
    earth_regions: int
    non_earth_regions: int
    subject_type: int  # game.politics.independence SUBJECT_* (0 = independent)
    subject_of: str | None  # overlord tag, None if not a subject or unknown
    milestones: tuple[str, ...]  # catalogue order, from country_milestones
    completed_missions: int


@dataclass(frozen=True, slots=True)
class RawSpaceRegion:
    index: int
    code: str
    layer: int
    has_atmosphere: bool
    owner: str | None
    pop: int
    self_sufficiency_stored: float | None  # EMA kept by the independence model; None = never evaluated
    self_sufficiency_instant: float  # 0..100, recomputed read-only from this week's buildings


@dataclass(frozen=True, slots=True)
class MilestoneRecord:
    milestone_id: str
    name: str
    scenario_set: str
    rank_rewards: tuple[float, float, float]  # the game's rewards for 0, 1, 2 entries before the tick
    recorded_order: tuple[str, ...]  # global_milestones as stored: reward recipients in append order, NOT a rank
    achievers: tuple[str, ...]  # countries whose country_milestones hold it, country index order
    # What the stored list proves, nothing more:
    #   "empty"                  no reward recipient stored;
    #   "order_only_rank_unknown" 1..3 entries: whether any of them shared one award is not stored;
    #   "shared_award_verified"  4 or more entries: the game appends only while fewer than three entries were stored
    #                            before the tick, so the group that reached position 4 started at position 3 or
    #                            earlier and its entries (at least the 3rd to the last) shared one award; which award
    #                            (1st, 2nd or 3rd) is not stored.
    reward_record_status: str
    verified_shared_award: tuple[str, ...]  # 3rd..last entries when the list is longer than three, else ()
    rank: None = None  # never derived from the stored order


@dataclass(frozen=True, slots=True)
class RawMetrics:
    start_year: int
    current_week: int
    boundary: Boundary
    countries: tuple[RawCountry, ...]
    space_regions: tuple[RawSpaceRegion, ...]
    milestones: tuple[MilestoneRecord, ...]
    record_issues: tuple[str, ...]  # stored records that disagree with each other, reported as they are
    not_stored: tuple[str, ...] = NOT_STORED


def _tag(st, c: int) -> str | None:
    return st.country_idx_to_code[c] if 0 <= c < len(st.country_idx_to_code) else None


def gdp_by_country(st) -> list[float]:
    """The HUD GDP of every country, exactly as ``game.core.state_diff`` adds it up (region order, then building order)."""
    n_c = int(st.country_id.shape[0])
    out = [0.0] * n_c
    region_of = st.bldg_region_id
    n_b = int(st.bldg_id.shape[0])
    by_region: dict[int, list[int]] = {}
    for b in range(n_b):
        by_region.setdefault(int(region_of[b]), []).append(b)
    for r in range(int(st.region_id.shape[0])):
        oc = int(st.region_owner_country_id[r])
        if not (0 <= oc < n_c):
            continue
        for b in by_region.get(r, ()):
            out[oc] += max(0.0, float(st.bldg_revenue[b]) - float(st.bldg_input_cost[b]))
    return out


def collect_raw_metrics(st) -> RawMetrics:
    """Read the raw settlement values of every country. Pure: the state is not changed."""
    n_c = int(st.country_id.shape[0])
    n_r = int(st.region_id.shape[0])
    gdp = gdp_by_country(st)

    region_pop = [0] * n_r
    region_pop_pos = [0.0] * n_r  # the independence model's pop sum (sizes > 0)
    for p in range(int(st.pop_id.shape[0])):
        r = int(st.pop_region_id[p])
        if 0 <= r < n_r:
            sz = int(st.pop_size[p])
            region_pop[r] += sz
            if sz > 0:
                region_pop_pos[r] += float(sz)

    earth_pop = [0] * n_c
    space_pop = [0] * n_c
    earth_regions = [0] * n_c
    space_regions_n = [0] * n_c
    space_regions: list[RawSpaceRegion] = []
    ema = st.region_self_sufficiency_ema
    for r in range(n_r):
        oc = int(st.region_owner_country_id[r])
        is_earth = int(st.region_layer[r]) == LAYER_EARTH
        if 0 <= oc < n_c:
            if is_earth:
                earth_pop[oc] += region_pop[r]
                earth_regions[oc] += 1
            else:
                space_pop[oc] += region_pop[r]
                space_regions_n[oc] += 1
        if not is_earth:
            stored = float(ema[r]) if ema.shape[0] > r and float(ema[r]) >= 0.0 else None
            space_regions.append(RawSpaceRegion(
                r, st.region_idx_to_code[r], int(st.region_layer[r]), int(st.region_has_atmosphere[r]) == 1,
                _tag(st, oc), region_pop[r], stored, float(_compute_local_self_sufficiency_pct(st, r, region_pop_pos[r])),
            ))

    known = set(MILESTONE_IDS)
    issues: list[str] = []
    for ms_id in sorted(st.global_milestones):
        if ms_id not in known:
            issues.append(f"global_milestones has an id outside the 11-milestone catalogue: {ms_id}")
    for tag in sorted(st.country_milestones):
        if tag not in st.country_code_to_idx:
            issues.append(f"country_milestones has a tag that is not a country: {tag}")
        for ms_id in st.country_milestones[tag]:
            if ms_id not in known:
                issues.append(f"country_milestones[{tag}] has an id outside the catalogue: {ms_id}")

    milestones: list[MilestoneRecord] = []
    for ms_id, name, sset, rewards in MILESTONE_CATALOGUE:
        order = tuple(str(t) for t in st.global_milestones.get(ms_id, ()))
        achievers = tuple(t for t in st.country_idx_to_code if ms_id in st.country_milestones.get(t, ()))
        for t in order:
            if t not in achievers:
                issues.append(f"{ms_id}: {t} is in global_milestones but not in country_milestones")
        if not order:
            status, shared = "empty", ()
        elif len(order) <= 3:
            status, shared = "order_only_rank_unknown", ()
        else:
            status, shared = "shared_award_verified", order[2:]
        milestones.append(MilestoneRecord(ms_id, name, sset, rewards, order, achievers, status, shared))

    countries: list[RawCountry] = []
    for c in range(n_c):
        tag = _tag(st, c) or f"C{c}"
        own = set(st.country_milestones.get(tag, ()))
        sub_of = int(st.country_subject_of[c]) if st.country_subject_of.shape[0] > c else -1
        countries.append(RawCountry(
            c, tag, int(st.country_uid[c]) if st.country_uid.shape[0] > c else 0,
            st.country_display_names[c] if c < len(st.country_display_names) else tag,
            float(st.country_prestige[c]), gdp[c], earth_pop[c], space_pop[c], earth_regions[c], space_regions_n[c],
            int(st.country_subject_type[c]) if st.country_subject_type.shape[0] > c else 0,
            _tag(st, sub_of) if sub_of >= 0 else None,
            tuple(m for m in MILESTONE_IDS if m in own),
            len(st.country_completed_missions.get(tag, ())),
        ))

    return RawMetrics(int(st.start_year), int(st.current_week), boundary(int(st.start_year), int(st.current_week)),
                      tuple(countries), tuple(space_regions), tuple(milestones), tuple(issues))
