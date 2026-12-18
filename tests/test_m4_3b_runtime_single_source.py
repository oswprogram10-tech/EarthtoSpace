"""ETS-M43-B: the 20 runtime techs are read from one place, with the game's behaviour unchanged.

Boundary recorded by these tests (also in docs/m4_3b_runtime_single_source_report.md):

* ``game/space/tech.py`` holds the only tech table (``TECH_SPECS``: id, slot order, era, cost, prerequisites,
  track) and the only research rule (``research_block_reason``). The width of the save arrays is
  ``game/core/constants.py`` ``TECH_SLOT_COUNT`` (20, save format 6), checked against the table at import.
* Readers of that table and rule: the engine's research command (``select_tech_block``), both weekly research
  paths (``advance_research_week`` M2/M3, ``advance_research_week_legacy`` M1), the UI state diff (availability
  and lock reason), the UI refusal text (worker), the AI tech choice (eligibility), the scenario loader and the
  save-load check.
* Kept apart on purpose: the AI's own priority (score, ``AI_UNBLOCKS_PM_TECH_IDX``, strict ``>`` so the first
  of equal scores wins), the legacy path's simpler arithmetic, and the tech *effects* that read fixed slots
  (missions, launch cost, research speed, propulsion display, PM gate). Effects and costs are not changed here.
"""

from __future__ import annotations

import copy
import dataclasses
import os
import re
from pathlib import Path

import numpy as np
import pytest

import game.core  # noqa: F401  (import order: game.space imports back into game.core)
from game import tech_design_registry as R
from game.ai.layers import _select_best_tech_command
from game.ai.profiles import AI_UNBLOCKS_PM_TECH_IDX, TECH_CATALOG, get_country_profile
from game.core.commands import ReleaseRegionCommand, SelectTechCommand
from game.core.constants import TECH_SLOT_COUNT
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation
from game.core.state_diff import build_state_diff, tech_lock_reason_text
from game.space.tech import (
    TECH_INDEX_BY_ID,
    TECH_REJECT_REASON_TEXT,
    TECH_SPECS,
    advance_research_week,
    advance_research_week_legacy,
    effective_tech_cost,
    get_country_research_mult,
    research_block_reason,
    select_tech_block,
    tech_research_block_reason,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
M1 = "data/m1_scenario.json"
S1836, S1957, S2035 = "data/scenario_1836.json", "data/scenario_1957.json", "data/scenario_2035.json"


def _core(scenario: str, seed: int = 1000) -> SimulationCore:
    return SimulationCore.load_scenario(str(ROOT / scenario), seed=seed)


def _profile(st, c):
    return get_country_profile(st.country_idx_to_code[c])


# ------------------------------------------------------------------------------------------------ one source
def test_one_table_and_one_rule_in_game_code():
    """No module under game/ or build/ but tech.py spells out tech ids, slot numbers or research costs."""
    id_map = re.compile(r'"tech\.[a-z0-9_]+"\s*:\s*\d+')
    cost_row = re.compile(r"2500\.0,\s*3000\.0,\s*3500\.0")
    catalogue_row = re.compile(r'Tech(?:Spec|Definition)\(\s*\d+\s*,\s*"tech\.')
    for top in ("game", "build"):
        for p in sorted((ROOT / top).rglob("*.py")):
            if p.relative_to(ROOT).as_posix() == "game/space/tech.py":
                continue
            src = p.read_text(encoding="utf-8")
            assert not id_map.search(src) and not cost_row.search(src) and not catalogue_row.search(src), p
    assert TECH_SLOT_COUNT == len(TECH_SPECS) == 20 and [t.idx for t in TECH_SPECS] == list(range(20))
    st = _core(S2035).state
    assert st.country_tech_owned.shape[1] == st.country_tech_progress.shape[1] == TECH_SLOT_COUNT


def test_ids_order_prereqs_costs_and_ai_priority_data_are_unchanged():
    """The 20 definitions as they were before M4-3B (frozen copy), and the AI's own priority flags."""
    frozen = [
        ("tech.multistage_rockets", 4, 2500.0, ()), ("tech.solid_state_semiconductors", 4, 3000.0, ()),
        ("tech.commercial_fission", 4, 3500.0, ()), ("tech.pv_and_rtg", 4, 2800.0, ()),
        ("tech.rendezvous_docking", 4, 3200.0, (0,)), ("tech.deep_space_probes", 4, 4000.0, (4,)),
        ("tech.equatorial_launch_leases", 4, 3000.0, ()), ("tech.global_reserve_currency", 4, 3500.0, ()),
        ("tech.reusable_launch_vehicles", 5, 8000.0, (0, 1)), ("tech.nuclear_thermal_propulsion", 5, 10000.0, (2, 4)),
        ("tech.orbital_propellant_depots", 5, 9000.0, (8,)), ("tech.orbital_shipyard_complexes", 5, 12000.0, (10,)),
        ("tech.lunar_regolith_3d_printing", 5, 8500.0, (5,)), ("tech.centrifugal_artificial_gravity", 5, 11000.0, (11,)),
        ("tech.agentic_ai_automation", 5, 13000.0, (1,)), ("tech.early_agi_systems", 5, 20000.0, (14,)),
        ("tech.dt_fusion_breakthrough", 5, 25000.0, (9,)), ("tech.commercial_space_charters", 5, 7500.0, (7,)),
        ("tech.belter_labor_unions", 5, 9500.0, (17,)), ("tech.ai_tripartite_compact", 5, 16000.0, (14, 18)),
    ]
    assert [(t.tech_id, t.era, t.cost, t.prerequisites) for t in TECH_SPECS] == frozen
    assert TECH_INDEX_BY_ID == {t: i for i, (t, *_rest) in enumerate(frozen)}
    assert AI_UNBLOCKS_PM_TECH_IDX == {1, 8, 11, 12, 14}
    assert [t.unblocks_pm for t in TECH_CATALOG] == [i in {1, 8, 11, 12, 14} for i in range(20)]
    assert [(t.idx, t.tech_id, t.era, t.cost, t.prerequisites, t.track) for t in TECH_CATALOG] == \
           [(t.idx, t.tech_id, t.era, t.cost, t.prerequisites, t.track) for t in TECH_SPECS]


# ------------------------------------------------------------------------------------------------ same rule
def _old_ai_pick(snapshot, country_id, profile):
    """The AI tech choice exactly as it was before M4-3B (own ==1 filter on its own catalogue)."""
    if int(snapshot.country_active_tech_id[country_id]) >= 0:
        return None
    innov = max(1.0, float(snapshot.country_innovation_per_week[country_id]))
    best, best_id = -1.0, None
    for tech in TECH_CATALOG:
        if int(snapshot.country_tech_owned[country_id, tech.idx]) == 1:
            continue
        if tech.era > snapshot.era:
            continue
        if not all(int(snapshot.country_tech_owned[country_id, pre]) == 1 for pre in tech.prerequisites):
            continue
        bonus = 1.5 if tech.unblocks_pm else 1.0
        if snapshot.m3_space_race_enabled and tech.idx in (0, 1, 2, 3, 4, 5):
            bonus *= 1.35
        score = (1.0 / max(1e-6, tech.cost / innov)) * (1.25 if tech.era <= snapshot.era else 0.8) \
            * profile.track_weights.get(tech.track, 1.0) * bonus
        if score > best:
            best, best_id = score, tech.tech_id
    return best_id


@pytest.mark.parametrize("scenario", [S1836, S1957, S2035])
def test_ui_ai_and_command_share_eligibility_and_reasons(scenario):
    """Random ownership, every era: engine rule == AI rule (snapshot) == UI availability/reason == command verdict;
    the AI keeps its own priority and tie order (same pick as the pre-M4-3B code)."""
    core = _core(scenario)
    st = core.state
    n = int(st.country_id.shape[0])
    rng = np.random.default_rng(11)
    for trial in range(12):
        st.country_tech_owned[:, :] = (rng.random((n, 20)) < rng.random()).astype(np.int8)
        st.country_active_tech_id[:] = -1
        st.era = int(rng.integers(1, 7))
        snap = core.create_snapshot()
        for c in range(n):
            diff = build_state_diff(core, player_country_id=c) if trial < 2 else None
            for t in TECH_SPECS:
                rule = tech_research_block_reason(st, c, t.idx)
                assert research_block_reason(snap.country_tech_owned[c], snap.era, t.idx) == rule
                assert select_tech_block(st, c, t.tech_id) == (t.idx, rule)
                if diff is not None:
                    ui = diff.space_agency.techs[t.idx]
                    assert ui.available == (rule is None)
                    assert ui.lock_reason == tech_lock_reason_text(st, c, t.idx)
                    assert (ui.lock_reason == "") == (rule is None)
                    if rule not in (None, "TECH_PREREQ_MISSING"):
                        assert ui.lock_reason == TECH_REJECT_REASON_TEXT[rule]
            for race in (False, True):
                sn = dataclasses.replace(snap, m3_space_race_enabled=race)
                cmd = _select_best_tech_command(sn, c, _profile(st, c), 3)
                assert (cmd.tech_id if cmd else None) == _old_ai_pick(sn, c, _profile(st, c))
                if cmd is not None:
                    assert tech_research_block_reason(st, c, TECH_INDEX_BY_ID[cmd.tech_id]) is None


def test_ai_tie_keeps_the_first_tech_in_slot_order():
    """Two techs with equal score: the earlier slot wins (strict >), as before."""
    core = _core(S2035)
    st = core.state
    c = 0
    st.country_tech_owned[c, :] = 1
    st.country_tech_owned[c, 1] = st.country_tech_owned[c, 6] = 0  # 3000.0 each, no prerequisites
    st.country_active_tech_id[c] = -1
    snap = core.create_snapshot()
    prof = dataclasses.replace(_profile(st, c), track_weights={"COMPUTE": 1.0 / 1.5, "LAUNCH": 1.0})
    assert _select_best_tech_command(snap, c, prof, 3).tech_id == "tech.solid_state_semiconductors"


# ------------------------------------------------------------------------------------------------ input edges
BAD_IDS = ["tech.unknown", "review.e5.mil.02", "", "TECH.MULTISTAGE_ROCKETS", " tech.pv_and_rtg", None, 3]


@pytest.mark.parametrize("scenario", [S1957, S2035, M1])
def test_refused_research_orders_change_nothing(scenario):
    """While a tech is under way: unknown / malformed ids, owned, era-locked and prerequisite-missing orders are
    refused with the shared reason, and the week ends exactly as if they had not been sent."""
    ref = _core(scenario)
    st = ref.state
    c = 0
    target = next(t.idx for t in TECH_SPECS if tech_research_block_reason(st, c, t.idx) is None)
    st.country_active_tech_id[c] = target
    st.country_tech_progress[c, target] = 123.25
    owned = next((t.tech_id for t in TECH_SPECS if st.country_tech_owned[c, t.idx]), None)
    if owned is None:
        st.country_tech_owned[c, 7] = 1
        owned = TECH_SPECS[7].tech_id
    lacking = next((t for t in TECH_SPECS if tech_research_block_reason(st, c, t.idx) == "TECH_PREREQ_MISSING"), None)
    orders = [(i, "UNKNOWN_TECH") for i in BAD_IDS] + [(owned, "TECH_ALREADY_OWNED")]
    if lacking is not None:
        orders.append((lacking.tech_id, "TECH_PREREQ_MISSING"))
    probe = copy.deepcopy(ref)
    probe.state.era = 4
    locked = copy.deepcopy(probe)  # era-locked: same refusal path, checked on a copy at era 4
    era5 = next(t for t in TECH_SPECS if t.era == 5 and not locked.state.country_tech_owned[c, t.idx])
    locked.enqueue_commands([SelectTechCommand(country_id=c, tech_id=era5.tech_id, priority=1)])
    before = int(locked.state.country_active_tech_id[c])
    locked.step_week()
    assert [(x.tech_id, r) for x, r in locked.last_command_rejections] == [(era5.tech_id, "TECH_ERA_LOCKED")]
    assert int(locked.state.country_active_tech_id[c]) == before

    clean = copy.deepcopy(ref)
    noisy = copy.deepcopy(ref)
    noisy.enqueue_commands([SelectTechCommand(country_id=c, tech_id=i, priority=1) for i, _ in orders])
    clean.step_week()
    noisy.step_week()
    got = [(x.tech_id, r) for x, r in noisy.last_command_rejections]  # applied in the engine's sorted order
    assert sorted(got, key=repr) == sorted(orders, key=repr) and len(got) == len(orders)
    assert int(noisy.state.country_active_tech_id[c]) == int(clean.state.country_active_tech_id[c])
    assert np.array_equal(noisy.state.country_tech_progress, clean.state.country_tech_progress)
    assert noisy.state.compute_state_hash() == clean.state.compute_state_hash()
    assert float(clean.state.country_tech_progress[c, target]) > 123.25  # research kept going


def test_unhashable_id_is_refused_not_a_crash():
    """The one input edge whose outcome changed: an unhashable id used to raise TypeError inside the week."""
    core = _core(S2035)
    assert select_tech_block(core.state, 0, ["tech.multistage_rockets"]) == (-1, "UNKNOWN_TECH")
    assert select_tech_block(core.state, 0, {"x": 1}) == (-1, "UNKNOWN_TECH")


# ------------------------------------------------------------------------------------------------ weekly paths
def _finish_vs_not(scenario: str, country: str | int, tech_id: str):
    """Two copies, same order of the same tech through the real command and week: one starts 1 point short of
    the cost (finishes this week), the other at 0 (does not). Returns (finished core, unfinished core, c, t, cost)."""
    base = _core(scenario)
    st = base.state
    c = st.country_code_to_idx[country] if isinstance(country, str) else country
    t = TECH_INDEX_BY_ID[tech_id]
    st.country_tech_owned[:, :] = 0
    for p in TECH_SPECS[t].prerequisites:
        st.country_tech_owned[c, p] = 1
    st.country_active_tech_id[c] = -1
    cost = effective_tech_cost(st, c, t) if (st.m2_space_enabled or st.m3_space_race_enabled) else TECH_SPECS[t].cost
    runs = []
    for start in (cost - 1.0, 0.0):
        core = copy.deepcopy(base)
        core.state.country_tech_progress[c, t] = start
        core.enqueue_commands([SelectTechCommand(country_id=c, tech_id=tech_id, priority=1)])
        core.step_week()
        assert not core.last_command_rejections
        runs.append(core)
    return runs[0], runs[1], c, t, cost


def test_m1_legacy_path_keeps_its_own_arithmetic():
    """M1 (no M2/M3 space layer): innovation only, base cost, no cap / prestige / reliability / event."""
    done, open_, c, t, cost = _finish_vs_not(M1, 0, "tech.rendezvous_docking")  # M2 would add reliability +0.03
    d, o = done.state, open_.state
    assert not (d.m2_space_enabled or d.m3_space_race_enabled)
    innov = float(o.country_innovation_per_week[c])
    assert innov > 1.0
    assert float(o.country_tech_progress[c, t]) == innov  # plain innovation, no research multiplier
    assert int(d.country_tech_owned[c, t]) == 1 and int(d.country_active_tech_id[c]) == -1
    assert float(d.country_tech_progress[c, t]) == cost - 1.0 + innov > cost  # not capped (M2 caps at cost)
    assert int(o.country_tech_owned[c, t]) == 0 and int(o.country_active_tech_id[c]) == t
    assert float(d.country_prestige[c]) == float(o.country_prestige[c])  # no completion prestige
    assert float(d.country_rocket_reliability[c]) == float(o.country_rocket_reliability[c])  # no reliability bump
    assert not any(e.get("type") == "TECH" for e in done.last_week_events)
    # an owned tech left active still accrues once, then clears (the M2 function clears it without accruing)
    s2, s3 = copy.deepcopy(d), copy.deepcopy(d)
    s2.country_active_tech_id[c] = s3.country_active_tech_id[c] = t
    p0 = float(d.country_tech_progress[c, t])
    advance_research_week_legacy(s2)
    assert float(s2.country_tech_progress[c, t]) == p0 + float(s2.country_innovation_per_week[c])
    assert int(s2.country_active_tech_id[c]) == -1
    advance_research_week(s3)
    assert float(s3.country_tech_progress[c, t]) == p0 and int(s3.country_active_tech_id[c]) == -1


def test_m2_path_keeps_frontier_cost_multiplier_cap_and_bonuses():
    """1957 (M2+M3): research multiplier, 12x frontier cost, capped progress, prestige +15, reliability +0.03 for
    rendezvous, and a TECH event, through the real command and weekly step (twin run as reference)."""
    done, open_, c, t, cost = _finish_vs_not(S1957, "USA", "tech.rendezvous_docking")
    d, o = done.state, open_.state
    assert cost == 12.0 * TECH_SPECS[t].cost
    gain = float(o.country_innovation_per_week[c]) * get_country_research_mult(o, c)
    assert float(o.country_tech_progress[c, t]) == pytest.approx(gain, rel=1e-12)
    assert int(d.country_tech_owned[c, t]) == 1 and float(d.country_tech_progress[c, t]) == cost  # capped
    assert float(d.country_prestige[c]) - float(o.country_prestige[c]) == pytest.approx(15.0)
    assert float(d.country_rocket_reliability[c]) == pytest.approx(min(0.99, float(o.country_rocket_reliability[c]) + 0.03), abs=1e-6)
    assert {"type": "TECH", "country_id": c, "tech_id": TECH_SPECS[t].tech_id} in done.last_week_events


# ------------------------------------------------------------------------------------------------ save / resume
@pytest.mark.parametrize("scenario,weeks", [(S1957, 6), (M1, 6), (S2035, 4)])
def test_select_progress_save_resume_matches_uninterrupted(tmp_path, scenario, weeks):
    """Player order -> real weeks -> save (format 6, 20 wide) -> load -> more weeks == never saved."""
    a = _core(scenario)
    st = a.state
    c = 0
    t = next(x for x in TECH_SPECS if tech_research_block_reason(st, c, x.idx) is None)
    a.enqueue_commands([SelectTechCommand(country_id=c, tech_id=t.tech_id, priority=1)])
    for _ in range(weeks):
        a.step_week()
    assert int(st.country_active_tech_id[c]) in (t.idx, -1) and float(st.country_tech_progress[c, t.idx]) > 0
    p = save_simulation(a, tmp_path / "s.sav")
    b = load_simulation(p)
    assert b.state.country_tech_owned.shape[1] == 20 and b.state.country_tech_progress.shape[1] == 20
    for name in ("country_active_tech_id", "country_tech_owned", "country_tech_progress"):
        assert np.array_equal(getattr(a.state, name), getattr(b.state, name)), name
    for _ in range(3):
        a.step_week()
        b.step_week()
    assert a.state.compute_state_hash() == b.state.compute_state_hash()


# ------------------------------------------------------------------------------------------------ new country
def test_new_country_researches_under_the_same_rule():
    """2035: a released country (real command) copies the overlord's techs, starts idle, and its research order
    goes through the same rule; the AI and the UI agree with it."""
    core = _core(S2035, seed=7)
    st = core.state
    usa = st.country_code_to_idx["USA"]
    regions = [r for r in range(st.region_id.shape[0]) if int(st.region_owner_country_id[r]) == usa]
    core.enqueue_commands([ReleaseRegionCommand(country_id=usa, region_ids=(regions[-1],), release_type="INDEPENDENT")])
    core.step_week()
    new = int(st.country_id.shape[0]) - 1
    assert new > usa and np.array_equal(st.country_tech_owned[new], st.country_tech_owned[usa])
    assert int(st.country_active_tech_id[new]) == -1
    rule = [x for x in TECH_SPECS if tech_research_block_reason(st, new, x.idx) is None]
    assert rule
    snap = core.create_snapshot()
    pick = _select_best_tech_command(snap, new, _profile(st, new), 3)
    assert pick is not None and TECH_INDEX_BY_ID[pick.tech_id] in {x.idx for x in rule}
    diff = build_state_diff(core, player_country_id=new)
    assert [x.idx for x in diff.space_agency.techs if x.available] == [x.idx for x in rule]
    core.enqueue_commands([SelectTechCommand(country_id=new, tech_id=rule[0].tech_id, priority=1)])
    core.step_week()
    assert not core.last_command_rejections
    assert int(st.country_active_tech_id[new]) == rule[0].idx and float(st.country_tech_progress[new, rule[0].idx]) > 0


# ------------------------------------------------------------------------------------------------ offline masks
@pytest.mark.parametrize("n_tech", [63, 64, 65, 123, 124])
def test_offline_mask_layout_around_63_64_and_123(n_tech):
    """Offline only (no runtime slot, id or state change): word count and the last valid bit at each size."""
    words = (n_tech + 63) // 64
    full = R.pack_mask(range(n_tech), n_tech)
    assert full.shape == (words,) and R.unpack_mask(full, n_tech) == list(range(n_tech))
    last = R.pack_mask([n_tech - 1], n_tech)
    assert int(last[(n_tech - 1) // 64]) == 1 << ((n_tech - 1) % 64)
    with pytest.raises(ValueError):
        R.pack_mask([n_tech], n_tech)
    if n_tech > 63:  # bit 63 is the top of word 0; bit 64 (when it exists) is the bottom of word 1
        pair = R.pack_mask([63] + ([64] if n_tech > 64 else []), n_tech)
        assert int(pair[0]) == 1 << 63
        assert words == 1 or int(pair[1]) == 1
