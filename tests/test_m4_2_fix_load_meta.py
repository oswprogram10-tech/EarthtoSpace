"""M42-010: loading a save from another scenario brings that game's names, markers and capitals to the map.

Codex audit: a 1836 save loaded in a 2035 window kept the 2035 ScenarioMeta (2035 names on the globe,
no markers), because the meta was read once from the scenario file when the window opened.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import game.core  # noqa: F401,E402
from game.core.commands import ReleaseRegionCommand  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402
from game.ui.scenario_meta import read_scenario_meta, scenario_meta_from_snapshot  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = ("scenario_1836.json", "scenario_1957.json", "scenario_2035.json", "m1_scenario.json")


def _strip(meta):
    return (meta.start_year, meta.has_geography, meta.country_names, meta.markers, meta.capitals,
            meta.capital_regions, meta.capital_province_uids, meta.short_names)


@pytest.mark.parametrize("name", SCENARIOS)
def test_meta_from_a_running_game_equals_the_scenario_file(name, tmp_path):
    core = SimulationCore.load_scenario(str(ROOT / "data" / name), seed=1)
    from_file = read_scenario_meta(ROOT / "data" / name)
    assert _strip(scenario_meta_from_snapshot(core.create_snapshot())) == _strip(from_file)
    # and from a save of it
    loaded = load_simulation(save_simulation(core, tmp_path / "s.sgs"))
    assert _strip(scenario_meta_from_snapshot(loaded.create_snapshot())) == _strip(from_file)


def test_new_country_gets_its_name_in_the_meta():
    core = SimulationCore.load_scenario(str(ROOT / "data" / "scenario_2035.json"), seed=1)
    st = core.state
    luna = st.region_code_to_idx["luna_shackleton"]
    owner = int(st.region_owner_country_id[luna])
    n_c = int(st.country_id.shape[0])
    core.enqueue_commands([ReleaseRegionCommand(country_id=owner, region_ids=(luna,), release_type="DOMINION",
                                                custom_name="달 자치령")])
    core.step_week()
    assert int(st.country_id.shape[0]) == n_c + 1
    assert scenario_meta_from_snapshot(core.create_snapshot()).country_names[n_c] == "달 자치령"


def _app():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_cross_scenario_load_replaces_the_map_meta(tmp_path, monkeypatch):
    _app()
    from game.ui import main_window as mw

    monkeypatch.setattr(mw.QMessageBox, "warning", lambda *a, **k: None)  # modal box would block offscreen

    s1836 = SimulationCore.load_scenario(str(ROOT / "data" / "scenario_1836.json"), seed=7)
    s1836.step_week()
    p1836 = save_simulation(s1836, tmp_path / "old_world.sgs")
    s2035 = SimulationCore.load_scenario(str(ROOT / "data" / "scenario_2035.json"), seed=7)
    p2035 = save_simulation(s2035, tmp_path / "space.sgs")
    want_1836 = _strip(read_scenario_meta(ROOT / "data" / "scenario_1836.json"))
    want_2035 = _strip(read_scenario_meta(ROOT / "data" / "scenario_2035.json"))

    win = mw.MainWindow("data/scenario_2035.json", start_worker=False)
    try:
        win.switch_layer(mw.VIEW_LAYER_GLOBE)
        assert win.globe is not None and win.globe.marker_lat.shape[0] == 0
        got = []
        win.worker.scenario_meta_changed.connect(got.append)
        # 2035 window -> 1836 save: names, 73 markers and capitals follow the save
        assert win.worker._try_load(str(p1836), 0, 1) == 0
        assert len(got) == 1 and _strip(win.scenario_meta) == want_1836
        # Shipped historical layers add map-only names. Check both namespaces in full.
        from game.renderer.globe.widget import DISPLAY_OWNER0, READONLY_OWNER0
        g = win.globe
        assert g._sim_owner_names == win.scenario_meta.short_names
        expected = dict(win.scenario_meta.short_names)
        if g.readonly is not None:
            expected.update({READONLY_OWNER0 + i: c.name for i, c in enumerate(g.readonly.countries)})
        if g.world_display is not None:
            expected.update({DISPLAY_OWNER0 + i: e.name for i, e in enumerate(g.world_display.entities)
                             if e.kind == "polity"})
        assert g.owner_names == expected and g.owner_names[3] == "영국"
        assert win.globe.marker_lat.shape[0] == 73
        assert win.globe._capital_uids == win.scenario_meta.capital_province_uids and len(win.globe._capital_uids) == 6
        assert win.worker._core.state.start_year == 1836
        # and back: the 2035 save has no map, so the markers go and the globe view is left
        assert win.worker._try_load(str(p2035), 0, 1) == 0
        assert _strip(win.scenario_meta) == want_2035
        assert win.globe.marker_lat.shape[0] == 0 and win.globe._capital_uids == {}
        assert win._view_stack.currentWidget() is not win.globe
        # a refused load changes nothing
        bad = tmp_path / "bad.sgs"
        bad.write_bytes(b"not a save")
        assert win.worker._try_load(str(bad), 0, 1) is None
        assert len(got) == 2 and _strip(win.scenario_meta) == want_2035
    finally:
        win.close()


def test_save_without_markers_gets_them_from_its_verified_scenario(tmp_path):
    import msgpack
    import zstandard as zstd

    core = SimulationCore.load_scenario(str(ROOT / "data" / "scenario_1836.json"), seed=3)
    path = save_simulation(core, tmp_path / "with.sgs")
    payload = msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False, strict_map_key=False)
    del payload["map_markers"]
    old = tmp_path / "without.sgs"
    old.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(payload, use_bin_type=True)))
    loaded = load_simulation(old)
    # FX-N02: restored from scenario_1836.json after its geography fingerprint matched (was: none).
    assert loaded.state.map_markers == core.state.map_markers and len(loaded.state.map_markers) == 73
    assert loaded.state.compute_state_hash() == core.state.compute_state_hash()
