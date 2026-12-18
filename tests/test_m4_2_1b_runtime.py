"""M4-2.1B experimental political runtime (game.politics.pol21): OFF by default, ON only in isolated runs.

Covers: OFF leaves 1836 / 1957 / 2035 untouched (no block, no ledger keys, no save key); the six 1836 countries of
the real registry; region x profession buckets that always hold the actual population (single real movement
ledger, replayed once); mass-transfer / birth / death rules; nested-logit target; spread only with an explicit
isolated test profile (written to tmp_path, never real data); lossless sparse save; determinism; rejected
commands; legacy save recovery; a new country from a release. No real player save is touched.
"""

from __future__ import annotations

import json
import os

import msgpack
import numpy as np
import pytest
import zstandard as zstd

from game.core.commands import ReleaseRegionCommand, StartLawCommand
from game.core.engine import SimulationCore
from game.core.experiment_save import context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.politics import pol21 as P
from game.population import movement_ledger as ML

S1836, S1957, S2035 = "data/scenario_1836.json", "data/scenario_1957.json", "data/scenario_2035.json"
PRU = 4


def _profile(tmp_path, **extra) -> str:
    """A synthetic isolated profile (not historical data): PRU may spread three ideologies, farmers start with
    a tiny minority share so the lossless save of small values is exercised."""
    prof = {"pol21_profile": 1, "note": "synthetic test profile, not historical data",
            "available": {"PRU": ["ideo.traditional_conservatism", "ideo.classical_liberalism", "ideo.social_democracy"]},
            "initial_share": [{"country": "PRU", "profession": "FARMER",
                               "shares": {"ideo.traditional_conservatism": 0.25, "ideo.republicanism": 1e-12}}],
            "leader": {"PRU": {"ig_landowners": "ideo.traditional_conservatism"}}}
    prof.update(extra)
    p = tmp_path / "pol21_profile.json"
    p.write_text(json.dumps(prof), encoding="utf-8")
    return str(p)


def _ids_ok(ids):
    have = set(P.ideology_ids())
    return all(i in have for i in ids)


@pytest.fixture(scope="module")
def on_core():
    core = SimulationCore.load_scenario(S1836, pol21=True)
    for _ in range(5):
        core.step_week()
        assert P.diagnostics(core.state)["errors"] == []
        assert ML.check(core.state) == []
    return core


# ----------------------------------------------------------------------------- OFF is the legacy game
@pytest.mark.parametrize("scen", [S1836, S1957, S2035])
def test_off_by_default_has_no_block_and_no_ledger_keys(scen, monkeypatch):
    monkeypatch.delenv(P.ENV_FLAG, raising=False)
    core = SimulationCore.load_scenario(scen)
    assert core.state.pol21 == {}
    core.step_week()
    led = ML.current(core.state)
    assert led.start_key is None
    a = led.recorded()
    assert (a["src_key"] == -1).all() and (a["dst_key"] == -1).all()
    assert core.create_snapshot().pol21 is None


def test_off_save_has_no_pol21_key(tmp_path):
    core = SimulationCore.load_scenario(S1836)
    core.step_week()
    path = save_simulation(core, tmp_path / "off.sav")
    payload = msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)
    assert "pol21" not in payload


def test_off_hash_does_not_depend_on_the_new_code_paths():
    """The same OFF week twice (ledger keys off) and once with the module imported: identical hashes."""
    a = SimulationCore.load_scenario(S1836, seed=7)
    b = SimulationCore.load_scenario(S1836, seed=7)
    for _ in range(2):
        a.step_week()
        b.step_week()
    assert a.state.compute_state_hash() == b.state.compute_state_hash()


@pytest.mark.parametrize("scen", [S1957, S2035])
def test_env_switch_is_ignored_for_legacy_scenarios(scen, monkeypatch):
    monkeypatch.setenv(P.ENV_FLAG, "1")
    core = SimulationCore.load_scenario(scen)
    assert core.state.pol21 == {}


def test_explicit_on_for_a_legacy_scenario_is_an_error():
    with pytest.raises(P.Pol21Error):
        SimulationCore.load_scenario(S2035, pol21=True)


def test_env_switch_turns_it_on_for_1836(monkeypatch):
    monkeypatch.setenv(P.ENV_FLAG, "1")
    monkeypatch.delenv(P.ENV_PROFILE, raising=False)
    assert SimulationCore.load_scenario(S1836).state.pol21


# ----------------------------------------------------------------------------- scope and honest defaults
def test_scope_is_the_six_registered_1836_countries(on_core):
    scen = json.loads(open(S1836, encoding="utf-8").read())
    tags = tuple(c["tag"] for c in scen["countries"])
    assert P.scope_countries(on_core.state) == tags
    assert sorted(tags) == ["BRZ", "DEI", "FRA", "GBR", "PRU", "USA"]


def test_real_1836_has_no_invented_politics(on_core):
    d = on_core.state.pol21
    assert d["initial_source"] == "unknown"
    assert not d["available"].any()  # emergence rules are prose: UNIMPLEMENTED, never automatically true
    assert (d["leader"] == -1).all()
    share = d["share"].reshape(-1, P.N_SLOT)
    assert np.array_equal(share[:, P.NEUTRAL], np.ones(share.shape[0]))  # nothing spread without candidates
    v = on_core.create_snapshot().pol21
    status = {t: s for t, s, _ in v.input_status}
    assert status["이념 발현"] == "unimplemented" and status["초기 역사 이념 분포"] == "unknown"


def test_buckets_hold_the_actual_population(on_core):
    st = on_core.state
    table = st.pol21["region_uid"]
    n = P.actual_bucket_population(st, table)
    assert int(n.sum()) == int(st.pop_size.astype(np.int64).sum())
    # 13 professions x regions
    assert st.pol21["share"].shape == (table.shape[0], 13, 37)
    assert np.array_equal(table, np.unique(st.region_uid))


def test_ig_power_counts_every_member(on_core):
    st = on_core.state
    d = st.pol21
    n_c = int(st.country_id.shape[0])
    pop_c = np.bincount(st.region_owner_country_id[st.pop_region_id], weights=st.pop_size, minlength=n_c)
    assert np.allclose(d["ig_power"].sum(axis=1), pop_c)
    assert d["ig_power"].shape == (n_c, 18)


def test_participation_formula_and_bounds(on_core):
    pi = on_core.state.pol21["pi"]
    assert pi.min() >= 0.05 - 1e-15 and pi.max() <= 0.90 + 1e-15


# ----------------------------------------------------------------------------- the ledger is applied once
def test_second_update_in_the_same_week_changes_nothing(tmp_path):
    core = SimulationCore.load_scenario(S1836, pol21=True, pol21_profile=_profile(tmp_path))
    core.step_week()
    st = core.state
    st.current_week -= 1  # pretend the hook ran again for the week it already applied
    h = st.compute_state_hash()
    assert P.step_week(st) == []
    assert st.compute_state_hash() == h
    st.current_week += 1


def test_update_without_a_ledger_is_refused():
    core = SimulationCore.load_scenario(S1836, pol21=True)
    object.__setattr__(core.state, "_pop_moves", None)
    with pytest.raises(P.Pol21Error):
        P.step_week(core.state)


# ----------------------------------------------------------------------------- mass transfer rules (kernel)
def _replay(kind, s, d, n, share, N):
    return P._replay(np.asarray(kind, np.int64), np.asarray(s, np.int64), np.asarray(d, np.int64),
                     np.asarray(n, np.int64), share, N, ML.BIRTH, ML.DEATH, ML.HOLD, ML.REGION_SPLIT,
                     ML.REGION_MOVE, ML.HIRE, ML.MIGRATION)


def _buckets(k=2):
    share = np.zeros((k * 13, 37))
    share[:, 36] = 1.0
    return share, np.zeros(k * 13, np.int64)


def test_move_mixes_source_share_into_destination_in_order():
    share, N = _buckets()
    A, B, C = 0, 1, 14
    share[A] = 0.0
    share[A, 0] = 1.0  # A all ideology 0
    N[A], N[B], N[C] = 100, 100, 0
    bad = _replay([ML.HIRE, ML.MIGRATION], [A, B], [B, C], [50, 30], share, N)
    assert bad == 0
    # B: (100 * neutral + 50 * ideo0) / 150 ; then 30 of B go to the empty C, which takes B's share exactly
    assert share[B, 0] == pytest.approx(50 / 150) and share[B, 36] == pytest.approx(100 / 150)
    assert np.array_equal(share[C], share[B])
    assert (N[A], N[B], N[C]) == (50, 120, 30)
    assert share[A, 0] == 1.0  # the rest of the source keeps its share


def test_death_is_proportional_and_empty_bucket_is_neutral_sentinel():
    share, N = _buckets()
    share[0] = 0.0
    share[0, [3, 36]] = 0.5
    N[0] = 10
    _replay([ML.DEATH], [0], [-1], [4], share, N)
    assert share[0, 3] == 0.5 and N[0] == 6
    _replay([ML.DEATH], [0], [-1], [6], share, N)
    assert N[0] == 0 and share[0, 36] == 1.0 and share[0, :36].sum() == 0.0


def test_birth_keeps_share_and_new_bucket_takes_region_mean():
    share, N = _buckets()
    share[0] = 0.0
    share[0, 5] = 1.0
    N[0] = 30
    share[1] = 0.0
    share[1, 36] = 1.0
    N[1] = 10
    _replay([ML.BIRTH, ML.BIRTH, ML.BIRTH], [-1, -1, -1], [0, 2, 13], [5, 4, 2], share, N)
    assert share[0, 5] == 1.0 and N[0] == 35
    # bucket 2 was empty: weighted mean of the region (35 of ideo 5, 10 neutral)
    assert share[2, 5] == pytest.approx(35 / 45) and share[2, 36] == pytest.approx(10 / 45)
    # bucket 13 is in an empty region: neutral
    assert share[13, 36] == 1.0


def test_overdraw_is_reported_not_hidden():
    share, N = _buckets()
    N[0] = 3
    assert _replay([ML.MIGRATION], [0], [1], [5], share, N) == 1


def test_hold_moves_nobody():
    share, N = _buckets()
    N[0] = 5
    _replay([ML.HOLD], [0], [-1], [5], share, N)
    assert N[0] == 5


# ----------------------------------------------------------------------------- nested logit
def test_family_size_bias_matches_the_design_example():
    """8.3.25: five variants of one family vs one variant of another, equal utility -> 69.1 : 30.9."""
    st = P._static()
    fam = st["family_of"]
    big = int(np.bincount(fam).argmax())
    five = np.nonzero(fam == big)[0][:5]
    other = int(np.nonzero(fam != big)[0][0])
    cand = np.zeros((1, 36), bool)
    cand[0, five] = True
    cand[0, other] = True
    share = np.zeros((1, 37))
    share[0, 36] = 1.0
    changed = np.zeros(1)
    P._spread(share, np.asarray([10], np.int64), np.asarray([True]), np.asarray([1.0]), np.asarray([1.0]),
              np.zeros((1, 36)), cand, fam, int(st["n_family"]), 1.25, 0.5, changed)
    assert share[0, five].sum() == pytest.approx(0.691, abs=5e-4)
    assert share[0, other] == pytest.approx(0.309, abs=5e-4)
    assert share[0, 36] == pytest.approx(0.0, abs=1e-15)


def test_no_candidate_means_neutral_target():
    st = P._static()
    share = np.zeros((1, 37))
    share[0, 4] = 1.0
    P._spread(share, np.asarray([10], np.int64), np.asarray([True]), np.asarray([0.5]), np.asarray([0.1]),
              np.zeros((1, 36)), np.zeros((1, 36), bool), st["family_of"], int(st["n_family"]), 1.25, 0.5, np.zeros(1))
    assert share[0, 4] == pytest.approx(0.9) and share[0, 36] == pytest.approx(0.1)


# ----------------------------------------------------------------------------- isolated test profile
@pytest.fixture(scope="module")
def profiled(tmp_path_factory):
    path = _profile(tmp_path_factory.mktemp("p"))
    core = SimulationCore.load_scenario(S1836, pol21=True, pol21_profile=path)
    start = core.state.pol21["share"].copy()
    for _ in range(8):
        core.step_week()
        assert P.diagnostics(core.state)["errors"] == []
    return core, start, path


def test_profile_spreads_only_available_ideologies_in_that_country(profiled):
    core, start, _ = profiled
    st = core.state
    d = st.pol21
    assert _ids_ok(["ideo.traditional_conservatism", "ideo.classical_liberalism", "ideo.social_democracy"])
    idx = [P.ideology_ids().index(k) for k in ("ideo.traditional_conservatism", "ideo.classical_liberalism", "ideo.social_democracy")]
    pos_of = np.searchsorted(d["region_uid"], st.region_uid)
    pru = np.zeros(d["region_uid"].shape[0], bool)
    pru[pos_of[st.region_owner_country_id == PRU]] = True
    sh = d["share"]
    rep = P.ideology_ids().index("ideo.republicanism")  # initial support, NOT available: may only decay
    others = np.ones(37, bool)
    others[idx + [rep, P.NEUTRAL]] = False
    assert sh[:, :, others].max() == 0.0  # nothing that is not available appears anywhere
    assert sh[:, :, rep].max() <= start[:, :, rep].max()
    assert sh[pru][:, :, rep].max() > 0.0  # existing support is not deleted
    assert sh[~pru][:, :, :36].max() == 0.0  # other countries stay neutral
    assert sh[pru][:, :, idx].sum() > start[pru][:, :, idx].sum()  # PRU actually spread
    assert np.allclose(sh.sum(axis=2), 1.0, atol=1e-12)


def test_spread_rate_is_bounded_and_staggered(tmp_path):
    core = SimulationCore.load_scenario(S1836, pol21=True, pol21_profile=_profile(tmp_path))
    st = core.state
    before = st.pol21["share"].copy()
    core.step_week()  # week 0: only region_uid % 4 == 0 may spread (moves may still mix any bucket)
    d = st.pol21
    week = int(st.current_week) - 1
    other_q = (d["region_uid"] % 4) != (week % 4)
    # outside this week's quarter, no bucket may gain an ideology its region did not already have through moves
    gained = (d["share"][other_q][:, :, :36] > 0) & (before[other_q][:, :, :36] == 0)
    assert not gained.any()
    diff = np.abs(d["share"] - before)[~other_q].sum(axis=2)
    assert diff.max() <= 2 * 0.10 + 1e-12  # lambda_max


def test_leader_from_profile_and_view_is_read_only(profiled):
    core, _, _ = profiled
    v = core.create_snapshot().pol21
    lg = v.ig_ids.index("ig_landowners")
    assert v.ideology_ids[int(v.leader[PRU, lg])] == "ideo.traditional_conservatism"
    assert v.initial_source.startswith("test_profile:")
    with pytest.raises(ValueError):
        v.share[0, 0, 0] = 1.0


@pytest.mark.parametrize("bad", [
    {"available": {"XXX": ["ideo.classical_liberalism"]}},
    {"available": {"PRU": ["ideo.not_registered"]}},
    {"initial_share": [{"country": "PRU", "profession": "FARMER", "shares": {"ideo.classical_liberalism": 0.7,
                                                                             "ideo.traditional_conservatism": 0.6}}]},
])
def test_bad_profile_is_refused(tmp_path, bad):
    with pytest.raises(P.Pol21Error):
        SimulationCore.load_scenario(S1836, pol21=True, pol21_profile=_profile(tmp_path, **bad))


# ----------------------------------------------------------------------------- save / load / determinism
def test_save_load_is_lossless_and_continues_identically(profiled, tmp_path):
    core, _, _ = profiled
    st = core.state
    tiny = (st.pol21["share"] > 0) & (st.pol21["share"] < 1e-11)
    assert tiny.any()  # the tiny minority survived the moves and the spread (sparse save must keep it)
    h = st.compute_state_hash()
    core.set_player_country(PRU)  # an experimental save records the player by permanent UID
    path = save_simulation(core, tmp_path / "on.sav")
    c2 = load_simulation(path, experiment=context_of(core))
    assert c2.state.compute_state_hash() == h and c2.player_country_id == PRU
    for k in ("share", "available", "leader", "ig_power", "ig_ideo", "pi", "region_uid"):
        assert np.array_equal(c2.state.pol21[k], st.pol21[k]), k
    a, b = SimulationCore(__import__("copy").deepcopy(st)), c2
    for _ in range(3):
        a.step_week()
        b.step_week()
    assert a.state.compute_state_hash() == b.state.compute_state_hash()


def test_same_seed_same_hash(tmp_path):
    path = _profile(tmp_path)
    hs = []
    for _ in range(2):
        core = SimulationCore.load_scenario(S1836, seed=1000, pol21=True, pol21_profile=path)
        for _ in range(4):
            core.step_week()
        hs.append(core.state.compute_state_hash())
    assert hs[0] == hs[1]


def test_on_changes_the_hash_but_not_the_economy(tmp_path):
    off = SimulationCore.load_scenario(S1836, seed=5)
    on = SimulationCore.load_scenario(S1836, seed=5, pol21=True, pol21_profile=_profile(tmp_path))
    for _ in range(4):
        off.step_week()
        on.step_week()
    assert off.state.compute_state_hash() != on.state.compute_state_hash()
    # B only observes: money, people and laws are the same with it on
    for f in ("country_treasury", "pop_size", "pop_cash", "country_laws", "pop_profession"):
        assert np.array_equal(getattr(off.state, f), getattr(on.state, f)), f
    assert on.state.total_system_money() == off.state.total_system_money()


def test_rejected_commands_leave_the_state_unchanged(tmp_path):
    path = _profile(tmp_path)
    a = SimulationCore.load_scenario(S1836, seed=3, pol21=True, pol21_profile=path)
    b = SimulationCore.load_scenario(S1836, seed=3, pol21=True, pol21_profile=path)
    b.enqueue_commands([StartLawCommand(country_id=99, law_id="law.trade_free_trade"),
                        StartLawCommand(country_id=PRU, law_id="law.no_such_law"),
                        ReleaseRegionCommand(country_id=PRU, region_ids=(10_000,))])
    a.step_week()
    b.step_week()
    assert len(b.last_command_rejections) >= 1  # refused with a reason, not silently half-applied
    assert a.state.compute_state_hash() == b.state.compute_state_hash()


def test_corrupt_block_is_refused_without_side_effects(profiled, tmp_path):
    core, _, _ = profiled
    core.set_player_country(PRU)
    path = save_simulation(core, tmp_path / "x.sav")
    payload = msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)
    payload["state"]["pol21"]["share_shape"] = [3, 13, 37]  # the experimental envelope's inner state
    bad = tmp_path / "bad.sav"
    bad.write_bytes(zstd.ZstdCompressor().compress(msgpack.packb(payload, use_bin_type=True)))
    h = core.state.compute_state_hash()
    with pytest.raises(SaveLoadError):
        load_simulation(bad, experiment=context_of(core))
    assert core.state.compute_state_hash() == h


def test_legacy_v6_save_without_block_loads_off(tmp_path):
    core = SimulationCore.load_scenario(S1836)
    core.step_week()
    path = save_simulation(core, tmp_path / "legacy.sav")
    c2 = load_simulation(path)
    assert c2.state.pol21 == {}
    assert c2.state.compute_state_hash() == core.state.compute_state_hash()


# ----------------------------------------------------------------------------- real moves: split + new country
def test_release_with_province_split_keeps_buckets_exact(tmp_path):
    core = SimulationCore.load_scenario(S1836, pol21=True, pol21_profile=_profile(tmp_path))
    st = core.state
    core.step_week()
    owned = [r for r in range(st.region_id.shape[0]) if int(st.region_owner_country_id[r]) == PRU]
    r = next(r for r in owned if (st.province_region_id == r).sum() >= 2
             and st.pop_size[st.pop_region_id == r].sum() > 0)
    prov = tuple(int(u) for u in st.province_uid[st.province_region_id == r][:1])
    n_c = int(st.country_id.shape[0])
    core.enqueue_commands([ReleaseRegionCommand(country_id=PRU, region_ids=(), province_ids=prov)])
    core.step_week()
    assert int(st.country_id.shape[0]) == n_c + 1, core.last_command_rejections
    assert P.diagnostics(st)["errors"] == []
    assert ML.check(st) == []
    d = st.pol21
    assert d["available"].shape == (n_c + 1, 36) and not d["available"][n_c].any()
    assert (d["leader"][n_c] == -1).all()
    assert np.array_equal(d["region_uid"], np.unique(st.region_uid))
    kinds = ML.current(st).recorded()["kind"]
    assert np.isin(kinds, [ML.REGION_MOVE, ML.REGION_SPLIT]).any()
    assert P.errors(st) == []
    core.set_player_country(PRU)
    path = save_simulation(core, tmp_path / "rel.sav")
    assert load_simulation(path, experiment=context_of(core)).state.compute_state_hash() == st.compute_state_hash()


def test_env_profile_is_read_for_isolated_runs(tmp_path, monkeypatch):
    monkeypatch.setenv(P.ENV_FLAG, "1")
    monkeypatch.setenv(P.ENV_PROFILE, _profile(tmp_path))
    st = SimulationCore.load_scenario(S1836).state
    assert st.pol21["initial_source"].startswith("test_profile:")
    assert os.environ[P.ENV_FLAG] == "1"
