"""ETS-M46-RESOURCE-DISCOVERY-R1: 1836 resource visibility and yearly hidden-deposit discovery (opt-in, OFF default).

The historical rows are not in this tree yet (a separate data session reclassifies the R3 evidence), so the runtime
is checked against its data contract with a synthetic fixture (tests/fixtures/m46_resource_discovery). The official
data file holds only sourced rows (R2: 12 rows, tests/test_m46_resource_discovery_r2_data.py). Every save below is
written by these tests into pytest's tmp_path.
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
S1836 = ROOT / "data" / "scenario_1836.json"
OFFICIAL = ROOT / "data" / "history" / "1836" / "resource_deposits.json"
FIXTURE = ROOT / "tests" / "fixtures" / "m46_resource_discovery" / "synthetic_1836.json"
C, D, E, F, G, H = ("fx1836.c_hidden_sure", "fx1836.d_hidden_split", "fx1836.e_hidden_unknown_p", "fx1836.f_hidden_zero",
                    "fx1836.g_hidden_year", "fx1836.h_hidden_tech")


def _on(seed: int | None = None, data=FIXTURE):
    from game.core.engine import SimulationCore

    return SimulationCore.load_scenario(str(S1836), seed=seed, resource_discovery=True, resource_data=str(data))


def _off(seed: int | None = None):
    from game.core.engine import SimulationCore

    return SimulationCore.load_scenario(str(S1836), seed=seed)


def _fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _row(st, code: str) -> int:
    return st.region_code_to_idx["hist1836." + code]


def _ai_week(core, player: int) -> None:
    from game.ai import evaluate_all_ai_countries

    n_c = int(core.state.country_id.shape[0])
    cmds = evaluate_all_ai_countries(core.create_snapshot(), [c for c in range(n_c) if c != player])
    if cmds:
        core.enqueue_commands(cmds)
    core.step_week()


def _hash_without_block(core) -> str:
    st = copy.deepcopy(core.state)
    st.m46_resources = {}
    return st.compute_state_hash()


# ------------------------------------------------------------------ OFF and the official data

def test_off_by_default_and_env_alone_needs_the_flag(monkeypatch):
    monkeypatch.delenv("ETS_M46_RESOURCE_DISCOVERY", raising=False)
    monkeypatch.setenv("ETS_M46_RESOURCE_DATA", str(FIXTURE))
    assert _off().state.m46_resources == {}
    monkeypatch.setenv("ETS_M46_RESOURCE_DISCOVERY", "1")
    assert set(_off().state.m46_resources["defs"]) >= {C, D}


def test_official_data_has_no_synthetic_data():
    """R2: the official file now holds the sourced rows (R1 had none); never a synthetic row (fixture rows below)."""
    from game.history import resource_discovery as rd

    raw = json.loads(OFFICIAL.read_text(encoding="utf-8"))
    assert raw["schema"] == rd.SCHEMA and raw["synthetic"] is False
    assert all(r["evidence"]["status"] == "sourced" and not r["deposit_id"].startswith("fx") for r in raw["deposits"])
    assert rd.contract_errors(raw) == []
    core = _on(data=OFFICIAL)
    d = core.state.m46_resources
    assert d["synthetic"] is False and not any(did.startswith("fx") for did in d["defs"])
    assert not rd.view(core.state).synthetic


def test_synthetic_data_is_refused_on_the_official_path(tmp_path, monkeypatch):
    from game.history import resource_discovery as rd

    fake = tmp_path / "resource_deposits.json"
    fake.write_text(FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(rd, "OFFICIAL_DATA", fake)
    with pytest.raises(rd.ResourcePilotError, match="합성"):
        _on(data=fake)


@pytest.mark.parametrize("kw", [{"pol21": True}, {"farm_pilot": True}, {"relief_pilot": True}])
def test_never_together_with_other_experiments(kw):
    from game.core.engine import SimulationCore
    from game.history.resource_discovery import ResourcePilotError

    with pytest.raises(ResourcePilotError):
        SimulationCore.load_scenario(str(S1836), resource_discovery=True, resource_data=str(FIXTURE), **kw)


@pytest.mark.parametrize("name", ["scenario_1957.json", "scenario_2035.json", "scenario_1836_belgium_pilot.json"])
def test_other_scenarios_refuse_it(name):
    from game.core.engine import SimulationCore
    from game.history.resource_discovery import ResourcePilotError

    with pytest.raises(ResourcePilotError):
        SimulationCore.load_scenario(str(ROOT / "data" / name), resource_discovery=True, resource_data=str(FIXTURE))


# ------------------------------------------------------------------ data contract

def _bad(change):
    raw = _fixture()
    change(raw)
    return raw


def _dep(raw, did):
    return next(r for r in raw["deposits"] if r["deposit_id"] == did)


_BAD_DATA = {
    "duplicate_id": lambda r: r["deposits"].append(copy.deepcopy(_dep(r, C))),
    "bad_status": lambda r: _dep(r, C).__setitem__("status", "maybe"),
    "share_sum": lambda r: _dep(r, D)["parts"][0].__setitem__("share", 0.5),
    "same_state_twice": lambda r: _dep(r, D)["parts"][1].update(_dep(r, D)["parts"][0]),
    "amount_negative": lambda r: _dep(r, C).__setitem__("amount", -1),
    "amount_float": lambda r: _dep(r, C).__setitem__("amount", 1.5),
    "unit_without_amount": lambda r: _dep(r, "fx1836.b_known").__setitem__("amount_unit", "t"),
    "amount_without_unit": lambda r: _dep(r, C).__setitem__("amount_unit", None),
    "discovery_on_known": lambda r: _dep(r, "fx1836.b_known").__setitem__("discovery", _dep(r, C)["discovery"]),
    "hidden_without_discovery": lambda r: _dep(r, C).pop("discovery"),
    "probability_above_1": lambda r: _dep(r, C)["discovery"].__setitem__("annual_probability", 1.5),
    "year_zero_is_not_unknown": lambda r: _dep(r, G)["discovery"].__setitem__("earliest_year", 0),
    "value_without_basis": lambda r: _dep(r, G)["discovery"].__setitem__("earliest_year_basis", None),
    "basis_without_value": lambda r: _dep(r, C)["discovery"].__setitem__("earliest_year_basis", "근거"),
    "unknown_tech": lambda r: _dep(r, H)["discovery"].__setitem__("requires_tech", "tech.no_such"),
    "state_not_in_scenario": lambda r: _dep(r, C)["parts"][0].__setitem__("state_uid", 123),
    "state_code_mismatch": lambda r: _dep(r, C)["parts"][0].__setitem__("state_code", "hist1836.PRU_SAXONY"),
    "sourced_row_in_synthetic_file": lambda r: _dep(r, C)["evidence"].__setitem__("status", "sourced"),
    "same_deposit_twice": lambda r: r["deposits"].append({**copy.deepcopy(_dep(r, C)), "deposit_id": "fx1836.c2"}),
    "unknown_key": lambda r: _dep(r, C).__setitem__("x", 1),
    "known_without_parts": lambda r: _dep(r, "fx1836.b_known").__setitem__("parts", []),
    "bad_id": lambda r: _dep(r, C).__setitem__("deposit_id", "Fx C"),
    "wrong_schema": lambda r: r.__setitem__("schema", "v0"),
}


@pytest.mark.parametrize("name", sorted(_BAD_DATA))
def test_contract_refuses(name, tmp_path):
    from game.history import resource_discovery as rd

    raw = _bad(_BAD_DATA[name])
    st = _off().state
    codes = {int(u): str(c) for u, c in zip(st.region_uid.tolist(), st.region_idx_to_code)}
    from game.space.tech import TECH_INDEX_BY_ID

    assert rd.contract_errors(raw, codes, set(TECH_INDEX_BY_ID)), name
    p = tmp_path / "bad.json"
    p.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(rd.ResourcePilotError):
        _on(data=p)


def test_synthetic_row_in_an_official_file_is_refused():
    from game.history import resource_discovery as rd

    raw = _fixture()
    raw["synthetic"] = False
    assert any("합성 행" in e for e in rd.contract_errors(raw))


def test_split_amount_is_preserved_exactly():
    from game.history.resource_discovery import split_amount

    for amount in (0, 1, 2, 7, 1001, 10**9 + 7):
        for shares in ([1.0], [0.6, 0.4], [1 / 3, 1 / 3, 1 / 3], [0.5, 0.25, 0.125, 0.125]):
            parts = [{"state_uid": i + 1, "share": s} for i, s in enumerate(shares)]
            got = split_amount(amount, parts)
            assert sum(got) == amount and all(isinstance(a, int) and a >= 0 for a in got)
    assert split_amount(None, [{"state_uid": 1, "share": 0.5}, {"state_uid": 2, "share": 0.5}]) == [None, None]


# ------------------------------------------------------------------ start display and status semantics

def test_start_shows_producing_and_known_only_and_unknown_never_becomes_a_deposit():
    core = _on()
    st = core.state
    d = st.m46_resources
    assert "fx1836.i_unknown" not in d["defs"] and d["unknown_rows"] == 1
    assert d["judged_through_year"] == 1836 and all(r["rolls"] == 0 for r in d["records"].values())
    from game.history.resource_discovery import view

    v = view(st)
    shown = {ln.deposit_id: (r, ln.status) for r, lines in v.by_region.items() for ln in lines}
    assert shown == {"fx1836.a_producing": (_row(st, "PRU_SILESIA"), "producing"),
                     "fx1836.b_known": (_row(st, "GBR_WALES"), "known_undeveloped")}
    assert v.lines(_row(st, "GBR_WALES"))[0].amount is None  # unknown amount stays unknown (not 0)
    assert v.synthetic and "합성" in v.data_label


def test_split_deposit_parts_add_up_to_the_whole():
    d = _on().state.m46_resources["defs"][D]
    assert [p["amount"] for p in d["parts"]] == [400, 601] and sum(p["amount"] for p in d["parts"]) == d["amount"]


@pytest.fixture(scope="module")
def runs():
    """ON and OFF, BEL-free 1836, AI for everyone but Prussia, 5 game years + 1 week, same seed."""
    on, off = _on(seed=1000), _off(seed=1000)
    pru = on.state.country_code_to_idx["PRU"]
    events, same = [], True
    for _ in range(5 * 52 + 1):
        _ai_week(on, pru)
        _ai_week(off, pru)
        events += [dict(e, at=int(on.state.current_week)) for e in on.last_week_events
                   if e["type"] == "M46_RESOURCE_DISCOVERED"]
        same = same and _hash_without_block(on) == off.state.compute_state_hash()
    return {"on": on, "off": off, "events": events, "same_every_week": same, "pru": pru}


def test_known_and_found_create_no_building_stock_or_production_and_leave_rng_alone(runs):
    """Everything but the block is identical to OFF every week: no facility, stock, production, money or RNG use."""
    on, off = runs["on"], runs["off"]
    assert runs["same_every_week"]
    assert on.state.rng_state == off.state.rng_state
    assert on.state.bldg_id.shape == off.state.bldg_id.shape
    assert np.array_equal(on.state.region_stockpile, off.state.region_stockpile)


def test_yearly_checks_happen_at_year_boundaries_only_once_per_year(runs):
    d = runs["on"].state.m46_resources
    rec = d["records"]
    assert d["judged_through_year"] == 1841
    assert {(e["deposit_id"], e["year"], e["at"]) for e in runs["events"]} >= {(C, 1837, 52), (G, 1840, 208)}
    assert all(e["at"] % 52 == 0 and e["at"] == (e["year"] - 1836) * 52 for e in runs["events"])
    assert rec[C] == {"last_judged_year": 1837, "rolls": 1, "revealed_year": 1837, "revealed_week": 52}
    assert rec[F]["rolls"] == 5 and rec[F]["revealed_year"] == -1  # probability 0: checked every year, never found
    assert rec[E]["rolls"] == 0  # unknown probability: never checked
    assert rec[G] == {"last_judged_year": 1840, "rolls": 1, "revealed_year": 1840, "revealed_week": 208}  # year gate
    assert rec[H]["rolls"] == 0  # tech gate: nobody owns the tech
    assert len({e["deposit_id"] for e in runs["events"]}) == len(runs["events"])  # found once at most


def test_found_deposits_appear_in_the_view_and_the_player_gets_one_alert(runs):
    from game.core.state_diff import build_state_diff
    from game.history.resource_discovery import view

    st = runs["on"].state
    v = view(st)
    west = v.lines(_row(st, "PRU_WESTPHALIA"))
    c_line = next(ln for ln in west if ln.deposit_id == C)
    assert c_line.revealed_year == 1837 and "1837년 발견" in c_line.status_text
    assert all(ln.deposit_id not in (E, F, H) for lines in v.by_region.values() for ln in lines)
    diff = build_state_diff(runs["on"], player_country_id=runs["pru"])
    assert diff.resources is not None and diff.resources.judged_through_year == 1841


def test_tech_gate_opens_only_when_an_owner_has_the_tech():
    from game.space.tech import TECH_INDEX_BY_ID

    core = _on()
    st = core.state
    for _ in range(52):
        core.step_week()
    assert st.m46_resources["records"][H]["rolls"] == 0
    owner = int(st.region_owner_country_id[_row(st, "FRA_ALSACE")])
    st.country_tech_owned[owner, TECH_INDEX_BY_ID["tech.multistage_rockets"]] = 1
    for _ in range(52):
        core.step_week()
    assert st.m46_resources["records"][H] == {"last_judged_year": 1838, "rolls": 1, "revealed_year": 1838,
                                              "revealed_week": 104}


def test_the_draw_is_a_pure_function_and_discovery_is_not_certain():
    from game.history.resource_discovery import draw

    assert draw(1, 1837, D) == draw(1, 1837, D) != draw(2, 1837, D)
    found = [draw(seed, 1837, D) < 0.35 for seed in range(200)]
    assert 0 < sum(found) < 200  # a probability of 0.35 finds it in some games and some years, not always


def test_same_seed_same_result_different_seed_may_differ():
    a, b = _on(seed=7), _on(seed=7)
    for _ in range(3 * 52):
        a.step_week()
        b.step_week()
    assert a.state.m46_resources == b.state.m46_resources
    assert a.state.compute_state_hash() == b.state.compute_state_hash()
    years = set()
    for seed in range(1, 9):
        c = _on(seed=seed)
        for _ in range(3 * 52):
            c.step_week()
        years.add(c.state.m46_resources["records"][D]["revealed_year"])
    assert len(years) > 1


def test_state_split_keeps_deposits_on_their_permanent_state():
    from game.core.commands import SplitRegionCommand
    from game.geo import region_edit as re_

    core = _on()
    st = core.state
    r = _row(st, "PRU_SILESIA")
    provs = [int(u) for u in st.province_uid[st.province_region_id == r].tolist()]
    c = int(st.region_owner_country_id[r])
    moved = next((p,) for p in provs if re_._plan_split(st, SplitRegionCommand(
        c, int(st.region_uid[r]), (p,), tuple(provs)), c)[1] is not None)
    core.set_player_country(c)
    core.enqueue_commands([SplitRegionCommand(c, int(st.region_uid[r]), moved, tuple(provs))])
    n_r = int(st.region_id.shape[0])
    core.step_week()
    assert int(core.state.region_id.shape[0]) == n_r + 1
    from game.history.resource_discovery import errors, view

    st = core.state
    assert errors(st) == []
    v = view(st)
    assert [ln.deposit_id for ln in v.lines(st.region_code_to_idx["hist1836.PRU_SILESIA"])] == ["fx1836.a_producing"]
    assert v.lines(n_r) == () and v.lines(st.region_code_to_idx["hist1836.PRU_SILESIA"])[0].amount == 1000


# ------------------------------------------------------------------ saves

def _save(core, path: Path, player: int):
    from game.core.persistence import save_simulation

    core.set_player_country(player)
    return save_simulation(core, path)


def _load(path: Path, session):
    from game.core.experiment_save import context_of
    from game.core.persistence import load_simulation

    return load_simulation(str(path), experiment=context_of(session))


@pytest.mark.parametrize("at", [51, 52, 53, 103, 104])
def test_save_load_around_year_boundaries_continues_identically_and_never_draws_again(tmp_path, at):
    ref = _on(seed=3)
    pru = ref.state.country_code_to_idx["PRU"]
    for _ in range(at):
        ref.step_week()
    p = _save(ref, tmp_path / "a.sav", pru)
    before = copy.deepcopy(ref.state.m46_resources)
    loaded = [_load(p, ref) for _ in range(3)]  # reloading the same save cannot draw again
    for lc in loaded:
        assert lc.state.m46_resources == before and int(lc.player_country_id) == pru
    for _ in range(2 * 52 - at % 52 + 1):
        ref.step_week()
        for lc in loaded:
            lc.step_week()
    for lc in loaded:
        assert lc.state.compute_state_hash() == ref.state.compute_state_hash()


def test_skip_52_weeks_with_save_load_every_year_equals_the_uninterrupted_run(tmp_path):
    ref, chain = _on(seed=11), _on(seed=11)
    pru = ref.state.country_code_to_idx["PRU"]
    for year in range(4):
        for _ in range(52):
            ref.step_week()
            chain.step_week()
        chain = _load(_save(chain, tmp_path / f"y{year}.sav", pru), chain)
    assert chain.state.compute_state_hash() == ref.state.compute_state_hash()
    assert chain.state.m46_resources["judged_through_year"] == 1840


def _env_and_inner(path: Path):
    import msgpack
    import zstandard as zstd

    return msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)


def _write(path: Path, payload) -> Path:
    import msgpack
    import zstandard as zstd

    path.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(payload, use_bin_type=True)))
    return path


@pytest.fixture(scope="module")
def saved(tmp_path_factory):
    core = _on(seed=5)
    pru = core.state.country_code_to_idx["PRU"]
    for _ in range(53):
        core.step_week()
    p = _save(core, tmp_path_factory.mktemp("m46rd") / "w53.sav", pru)
    return {"core": core, "path": p, "pru": pru}


def _forge_reveal(env):
    """Mark the never-found zero-probability deposit as found in 1837 (the seed says no)."""
    r = env["state"]["m46_resources"]["records"][F]
    r.update(revealed_year=1837, revealed_week=52)


_BAD_SAVES = {
    "forged_reveal": _forge_reveal,
    "unjudged_year": lambda e: e["state"]["m46_resources"].__setitem__("judged_through_year", 1836),
    "rolls_wrong": lambda e: e["state"]["m46_resources"]["records"][C].__setitem__("rolls", 7),
    "hidden_again": lambda e: e["state"]["m46_resources"]["records"][C].update(revealed_year=-1, revealed_week=-1),
    "defs_amount_changed": lambda e: e["state"]["m46_resources"]["defs"][C].__setitem__("amount", 9),
    "defs_extra_deposit": lambda e: e["state"]["m46_resources"]["defs"].__setitem__(
        "fx1836.z", copy.deepcopy(e["state"]["m46_resources"]["defs"]["fx1836.a_producing"])),
    "data_hash_other": lambda e: e.__setitem__("data_sha256", "0" * 64),
    "player_missing": lambda e: e.pop("player"),
    "player_code_other": lambda e: e.__setitem__("player", {"uid": e["player"]["uid"], "code": "GBR"}),
    "version_bool": lambda e: e.__setitem__("__experiment_version__", True),
    "extra_key": lambda e: e.__setitem__("note", 1),
    "other_block_inside": lambda e: e["state"].__setitem__("m45_relief", {"x": 1}),
}


@pytest.mark.parametrize("name", sorted(_BAD_SAVES))
def test_damaged_saves_are_refused_without_changes(saved, tmp_path, name):
    from game.core.persistence import SaveLoadError

    env = _env_and_inner(saved["path"])
    _BAD_SAVES[name](env)
    bad = _write(tmp_path / f"{name}.sav", env)
    raw = bad.read_bytes()
    h = saved["core"].state.compute_state_hash()
    with pytest.raises(SaveLoadError):
        _load(bad, saved["core"])
    assert bad.read_bytes() == raw and saved["core"].state.compute_state_hash() == h


def test_save_opens_only_with_the_same_data_and_this_pilot(saved, tmp_path):
    from game.core.experiment_save import NO_CONTEXT, ExperimentContext
    from game.core.persistence import SaveLoadError, load_simulation

    for ctx in (None, NO_CONTEXT, ExperimentContext(True, "scenario_1836", "", "m45_relief")):
        with pytest.raises(SaveLoadError):
            load_simulation(str(saved["path"]), experiment=ctx)
    # ETS-M46-R2-23: still refused by the data-hash check; the player now reads the guidance (no hash in the text),
    # and the two hashes stay on the error for the checks
    from game.history import resource_discovery as rd

    with pytest.raises(SaveLoadError, match="현재 버전의 자원 데이터와 맞지 않는 저장입니다") as ei:
        _load(saved["path"], _on(data=OFFICIAL))
    assert str(ei.value) == rd.MSG_DATA_MISMATCH and ei.value.kind == rd.DATA_MISMATCH_KIND
    assert ei.value.saved_data_sha256 == saved["core"].state.m46_resources["data_sha256"] != ei.value.current_data_sha256
    # a block outside its envelope (plain format 6) is never opened
    plain = _write(tmp_path / "plain.sav", _env_and_inner(saved["path"])["state"])
    with pytest.raises(SaveLoadError):
        load_simulation(str(plain))
    with pytest.raises(SaveLoadError):
        _load(plain, saved["core"])


def test_legacy_off_saves_open_as_before_without_retroactive_checks(tmp_path):
    """A normal 1836 save (no block) opens as the normal game it is; no deposit and no past year is checked."""
    from game.core.persistence import load_simulation, save_simulation

    off = _off(seed=5)
    for _ in range(60):
        off.step_week()
    p = save_simulation(off, tmp_path / "off.sav")
    assert "__experiment__" not in _env_and_inner(p)
    lc = load_simulation(str(p))
    assert lc.state.m46_resources == {} and lc.state.compute_state_hash() == off.state.compute_state_hash()
    lc.step_week()
    assert lc.state.m46_resources == {}


def test_worker_restores_the_player_by_uid_and_keeps_the_session_on_refusal(saved, tmp_path):
    pytest.importorskip("PySide6")
    from game.ui.worker import SimWorker

    w = SimWorker(str(S1836), player_country_id=0)
    w._core = _on(seed=5)  # an ON session (same data) playing another country
    assert w._try_load(str(saved["path"]), 0, 1) == saved["pru"] and w.player_country_id == saved["pru"]
    env = _env_and_inner(saved["path"])
    _forge_reveal(env)
    bad = _write(tmp_path / "forged.sav", env)
    core, h = w._core, w._core.state.compute_state_hash()
    assert w._try_load(str(bad), saved["pru"], 1) is None
    assert w._core is core and w._core.state.compute_state_hash() == h and w.player_country_id == saved["pru"]


# ------------------------------------------------------------------ the real window (region detail)

def _window(monkeypatch, player: int, on: bool = True):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    if on:
        monkeypatch.setenv("ETS_M46_RESOURCE_DISCOVERY", "1")
        monkeypatch.setenv("ETS_M46_RESOURCE_DATA", str(FIXTURE))
    else:
        monkeypatch.delenv("ETS_M46_RESOURCE_DISCOVERY", raising=False)
    from game.ui.main_window import MainWindow

    return MainWindow(str(S1836), player_country_id=player, start_worker=False)


def test_region_detail_shows_start_deposits_then_the_found_one_and_keeps_it_through_a_save(monkeypatch, tmp_path):
    from game.core.persistence import save_simulation

    win = _window(monkeypatch, 4)
    st = win.worker._core.state
    insp = win.region_inspector
    assert insp.resources_tab_visible()
    insp.set_selected_region(_row(st, "PRU_SILESIA"))
    assert "합성 시험 광상 A" in insp.resources_text() and "생산 중" in insp.resources_text()
    insp.set_selected_region(_row(st, "PRU_WESTPHALIA"))
    assert "이 주에 표시할 자원이 없습니다" in insp.resources_text()  # C and D are still hidden
    alerts = []
    for _ in range(52):
        win._on_state_diff(win.worker._execute_one_week(True, 1, 4))
        alerts += [a.message for a in win.current_diff.alerts if "자원 발견(시험)" in a.message]
    assert "합성 시험 광상 C" in insp.resources_text() and "1837년 발견" in insp.resources_text()
    assert len(alerts) == 1 and "1837년" in alerts[0]  # the player owns Westphalia; one alert, in week 52 only
    win.worker._core.set_player_country(4)
    p = save_simulation(win.worker._core, tmp_path / "ui.sav")
    other = _window(monkeypatch, 0)
    assert other.worker._try_load(str(p), 0, 1) == 4
    other.region_inspector.set_selected_region(_row(st, "PRU_WESTPHALIA"))
    assert "1837년 발견" in other.region_inspector.resources_text()
    for w in (win, other):
        w.close()


def test_region_detail_has_no_resource_tab_when_off(monkeypatch):
    win = _window(monkeypatch, 4, on=False)
    assert not win.region_inspector.resources_tab_visible() and win.current_diff.resources is None
    win.close()


def test_data_check_tool(capsys):
    import importlib.util

    spec = importlib.util.spec_from_file_location("m46_resource_check", ROOT / "tools" / "m46_resource_check.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    assert tool.main([str(OFFICIAL), "--official"]) == 0
    assert tool.main([str(FIXTURE)]) == 0 and "결과: 통과" in capsys.readouterr().out
    assert tool.main([str(FIXTURE), "--official"]) == 1 and "결과: 오류 1건" in capsys.readouterr().out
    assert tool.main(["--list-states"]) == 0
    lines = capsys.readouterr().out.splitlines()
    # R2: the list is the 1,295 approved 1836 states (play and read-only) with their link
    assert lines[0] == "state_uid\tstate_code\tname\tlink\towner" and len(lines) == 1 + 1295
    assert "1011863212\thist1836.PRU_WESTPHALIA\t베스트팔렌·니더라인\tgame\tPRU" in lines
    assert "1104741332\thist1836.EUR.ONE_BADEN\t바덴\treadonly\tBADEN" in lines
