"""ETS-M4-SPLIT-STATE-01-FIX-01: loading a save through the real SimWorker restore entry swaps the map the UI
draws, picks and inspects together with the game, or refuses before the running game is touched.

Cases: 1836 <-> synthetic fixture with the candidate on; fixture save refused with the switch off (game
unchanged); same-map restore keeps the globe; 1957 / 2035 restores; unregistered map refused; the
fixture PNG is written without Pillow (P2)."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import numpy as np
import pytest

from game.core.engine import SimulationCore
from game.core.persistence import save_simulation

pytest.importorskip("PySide6")

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "data" / "candidates" / "ets_m4_split_state_01"
S1836 = ROOT / "data" / "scenario_1836.json"
ENV = "ETS_SPLIT_STATE_CANDIDATE"


@pytest.fixture(scope="module")
def saves(tmp_path_factory):
    d = tmp_path_factory.mktemp("fix01_saves")
    out = {}
    for name, scen in (("s1836", S1836), ("fixture", FIX / "scenario.json"),
                       ("s1957", ROOT / "data" / "scenario_1957.json"), ("s2035", ROOT / "data" / "scenario_2035.json")):
        core = SimulationCore.load_scenario(scen, seed=42)
        core.step_week()
        out[name] = save_simulation(core, d / f"{name}.sgs")
    out["unregistered"] = _unregistered_save(d)
    return out


def _unregistered_save(d: Path) -> Path:
    """A valid save on a synthetic 6x4 map that is not a registered asset."""
    sys.path.insert(0, str(ROOT / "tools"))
    import bench_scale

    from game.geo.fixtures import write_synthetic_geo

    geo = write_synthetic_geo(d / "unreg" / "geo", cols=6)
    sc = bench_scale.make_scenario(2, 2, True)
    sc["geography"] = {"map_id": geo.map_id, "geo_dir": "geo",
                       "region_provinces": {"state_00000": [1, 2], "state_00001": [3]}}
    p = d / "unreg" / "scenario.json"
    p.write_text(json.dumps(sc), encoding="utf-8")
    core = SimulationCore.load_scenario(p, seed=1)
    return save_simulation(core, d / "unregistered.sgs")


@pytest.fixture()
def app(monkeypatch):
    from PySide6.QtWidgets import QApplication

    # A refused load shows a modal warning; in a test the worker's signal reaches the window directly,
    # so the dialog would block. The reason still arrives through load_failed, which the tests check.
    monkeypatch.setattr("game.ui.main_window.QMessageBox.warning", lambda *a, **k: None)
    return QApplication.instance() or QApplication([])


def _window(scenario):
    from game.ui.main_window import MainWindow

    return MainWindow(scenario_path=scenario, player_country_id=0, start_worker=False)


def _load(w, path):
    """The real restore entry of the running worker (what the load button triggers on its thread)."""
    failed: list[str] = []
    w.worker.load_failed.connect(failed.append)
    got = w.worker._try_load(str(path), w.worker.player_country_id, 1)
    w.worker.load_failed.disconnect(failed.append)
    return got, failed


def _show_globe(w):
    from game.ui.main_window import VIEW_LAYER_GLOBE

    w.switch_layer(VIEW_LAYER_GLOBE)
    assert w.globe is not None and w._view_stack.currentWidget() is w.globe
    return w.globe


def _game_fingerprint(w):
    with w.worker._core_lock:
        core = w.worker._core
        return id(core), core.state.compute_state_hash(), int(core.state.current_week)


def _select(w, code):
    codes = list(w.worker.read_snapshot().region_codes)
    w.region_inspector.set_selected_region(codes.index(code))
    return w.region_inspector.state_view_text


def test_on_1836_to_fixture_and_back_swaps_map_picking_and_layer(app, saves, monkeypatch):
    monkeypatch.setenv(ENV, "1")
    w = _window(S1836)
    try:
        old = _show_globe(w)
        assert old.geo.n_provinces == 4755 and w._map_identity.kind == "official"
        assert "자를란트 [다국 혼합 도형" in _select(w, "hist1836.PRU_RHINELAND")

        got, failed = _load(w, saves["fixture"])
        assert got is not None and not failed
        g = w.globe
        assert g is not None and g is not old and w._view_stack.currentWidget() is g  # rebuilt, still shown
        assert old._renderer is None and not old.using_gpu  # GL objects of the old map released
        assert w._view_stack.indexOf(old) == -1
        assert g.geo.n_provinces == 36 and g.geo.map_id == w._map_identity.map_id == "synthetic_512x256_8x4"
        snap = w.worker.read_snapshot()
        assert np.array_equal(np.asarray(g.geo.province_uid), np.asarray(snap.province_uids))  # map == game
        text = _select(w, "state_00000")
        assert "[분쟁]" in text and "여러 국가 분할 주 공존" in text  # UID 4 stays DISPUTED, not unassigned
        assert w.region_inspector.selected_region_id == list(snap.region_codes).index("state_00000")
        # the picking table is the fixture's: dense -> uid of the drawn map
        assert int(g.geo.province_uid[int(g.geo.dense_of([4])[0])]) == 4

        got, failed = _load(w, saves["s1836"])
        assert got is not None and not failed
        g2 = w.globe
        assert g2 is not None and g2 is not g and g2.geo.n_provinces == 4755
        assert w._map_identity.kind == "official" and w._map_identity.start_year == 1836
        assert "다국 혼합 도형" in _select(w, "hist1836.PRU_RHINELAND")
    finally:
        w.close()


def test_off_refuses_fixture_save_and_keeps_the_game(app, saves, monkeypatch):
    monkeypatch.delenv(ENV, raising=False)
    w = _window(S1836)
    try:
        g = _show_globe(w)
        before = _game_fingerprint(w)
        got, failed = _load(w, saves["fixture"])
        assert got is None and len(failed) == 1 and "후보 스위치" in failed[0]
        assert _game_fingerprint(w) == before  # same core object, same state, same week
        assert w.globe is g and w._view_stack.currentWidget() is g and w._map_identity.kind == "official"
        assert w.split_state_layer is None and w.region_inspector.state_view_text == ""
    finally:
        w.close()


@pytest.mark.parametrize("candidate", [False, True])
def test_unregistered_map_is_refused(app, saves, monkeypatch, candidate):
    if candidate:
        monkeypatch.setenv(ENV, "1")
    else:
        monkeypatch.delenv(ENV, raising=False)
    w = _window(S1836)
    try:
        before = _game_fingerprint(w)
        got, failed = _load(w, saves["unregistered"])
        assert got is None and len(failed) == 1
        assert ("등록되지 않은 지도" in failed[0]) if candidate else ("후보 스위치" in failed[0])
        assert _game_fingerprint(w) == before
    finally:
        w.close()


def test_same_map_restore_keeps_globe_camera_and_selection(app, saves, monkeypatch):
    """A restore on the same map is not a map switch: globe object, its camera, the layer and the selected
    region (by permanent uid) stay."""
    monkeypatch.setenv(ENV, "1")
    w = _window(S1836)
    try:
        g = _show_globe(w)
        g.look_at(50.0, 7.5, 2.2)
        cam = g.camera.snapshot()
        layer = w.split_state_layer
        _select(w, "hist1836.PRU_RHINELAND")
        sel_uid = int(w.worker.read_snapshot().region_uids[w.region_inspector.selected_region_id])
        got, failed = _load(w, saves["s1836"])
        assert got is not None and not failed
        assert w.globe is g and w._view_stack.currentWidget() is g and w.split_state_layer is layer
        assert g.camera.snapshot() == cam
        snap = w.worker.read_snapshot()
        idx = w.region_inspector.selected_region_id
        assert int(snap.region_uids[idx]) == sel_uid and snap.region_codes[idx] == "hist1836.PRU_RHINELAND"
        assert g.selected_region == idx
    finally:
        w.close()


def test_independence_meta_refresh_keeps_globe_camera_and_selection(app, monkeypatch):
    """Independence reaches the window only as scenario_meta_changed (worker.run, new country count);
    that refresh must not rebuild the globe, move the camera or drop the selection."""
    from game.ui.scenario_meta import scenario_meta_from_snapshot

    monkeypatch.setenv(ENV, "1")
    w = _window(S1836)
    try:
        g = _show_globe(w)
        g.look_at(-10.0, 120.0, 2.5)
        cam = g.camera.snapshot()
        _select(w, "hist1836.PRU_RHINELAND")
        idx, ident, layer = w.region_inspector.selected_region_id, w._map_identity, w.split_state_layer
        w.worker.scenario_meta_changed.emit(scenario_meta_from_snapshot(w.worker.read_snapshot()))
        assert w.globe is g and g.camera.snapshot() == cam and w._view_stack.currentWidget() is g
        assert w.region_inspector.selected_region_id == idx
        assert w._map_identity is ident and w.split_state_layer is layer
    finally:
        w.close()


def test_same_map_with_another_layer_swaps_only_the_layer(app, monkeypatch):
    """Map identity and layer identity are separate: the same official map without the 1836 pilot layer
    keeps the globe but drops the layer (and the other way round)."""
    import dataclasses

    monkeypatch.setenv(ENV, "1")
    w = _window(S1836)
    try:
        g = _show_globe(w)
        cam = g.camera.snapshot()
        ident = w._map_identity
        assert w.split_state_layer is not None
        other = dataclasses.replace(ident, start_year=1900)  # same shapes, no registered layer
        uids = tuple(int(u) for u in w.worker.read_snapshot().region_uids)
        w._on_map_identity_changed(other, uids)
        assert w.globe is g and g.camera.snapshot() == cam
        assert w.split_state_layer is None
        assert "다국 혼합 도형" not in _select(w, "hist1836.PRU_RHINELAND")  # layer evidence gone
        w._on_map_identity_changed(ident, uids)
        assert w.globe is g and w.split_state_layer is not None
        assert "다국 혼합 도형" in _select(w, "hist1836.PRU_RHINELAND")
    finally:
        w.close()


def test_uid4_is_disputed_without_play_state_and_does_not_leak_to_the_official_map(app, saves, monkeypatch):
    monkeypatch.setenv(ENV, "1")
    w = _window(S1836)
    try:
        got, failed = _load(w, saves["fixture"])
        assert got is not None and not failed
        text = _select(w, "state_00000")
        line = [ln for ln in text.splitlines() if "[분쟁]" in ln]
        assert line and all("플레이 주 없음" in ln for ln in line), text
        assert "플레이 주 없음 — 분쟁 1" in text
        got, failed = _load(w, saves["s1836"])
        assert got is not None and not failed
        assert w._map_identity.kind == "official" and w.split_state_layer is not None
        layer_text = repr(w.split_state_layer)
        assert "SYN_" not in layer_text and "SYNTHETIC" not in layer_text
        t = _select(w, "hist1836.PRU_RHINELAND")
        assert "SYN_" not in t and "C000" not in t and "C001" not in t, t
        assert "[분쟁]" not in _select(w, "hist1836.PRU_RHINELAND")
    finally:
        w.close()


@pytest.mark.parametrize("candidate", [False, True])
@pytest.mark.parametrize("name", ["s1957", "s2035"])
def test_mapless_restores(app, saves, monkeypatch, candidate, name):
    if candidate:
        monkeypatch.setenv(ENV, "1")
    else:
        monkeypatch.delenv(ENV, raising=False)
    w = _window(S1836)
    try:
        g = _show_globe(w)
        got, failed = _load(w, saves[name])
        assert got is not None and not failed
        assert w._map_identity.kind == "none" and not w.scenario_meta.has_geography
        # a map-less game draws the plain earth map: same globe, no markers, and the globe view is left
        # (the existing M4-2 contract, tests/test_m4_2_fix_load_meta.py)
        assert w.globe is g and g.marker_lat.shape[0] == 0
        assert w._view_stack.currentWidget() is not g and w.split_state_layer is None
        # and back to the earth map
        got, failed = _load(w, saves["s1836"])
        assert got is not None and not failed and w._map_identity.kind == "official"
        assert _show_globe(w).geo.n_provinces == 4755
    finally:
        w.close()


def test_fixture_scenario_start_with_switch_off_has_no_globe(app, monkeypatch):
    monkeypatch.delenv(ENV, raising=False)
    w = _window(FIX / "scenario.json")
    try:
        assert w._map_identity is None and "후보 스위치" in w._map_identity_error
        assert not w._ensure_globe() and w.globe is None and "후보 스위치" in w.globe_error
    finally:
        w.close()


def test_fixture_png_does_not_depend_on_pillow(tmp_path, monkeypatch):
    sys.path.insert(0, str(ROOT / "tools"))
    import ets_m4_split_state_01_fixture as F
    from PIL import Image

    def _no_pillow_encoding(*_a, **_k):
        raise AssertionError("the fixture must not be encoded with Pillow")

    monkeypatch.setattr(Image.Image, "save", _no_pillow_encoding)
    out = F.build(tmp_path / "fx")
    for rel in ("geo/earth_provinces.png", "geo/earth_geo.json", "scenario.json", "layer.json"):
        assert (out / rel).read_bytes() == (FIX / rel).read_bytes(), rel
    png = (FIX / "geo" / "earth_provinces.png").read_bytes()
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and b"\r\n" not in (FIX / "geo" / "earth_geo.json").read_bytes()


def test_fixture_png_integrity():
    """PNG integrity, checked on its own: the file hash recorded in the map JSON, the PNG chunk CRCs,
    and every pixel decoding to the uid of the synthetic map."""
    import hashlib
    import zlib

    from game.geo.fixtures import make_synthetic_geo
    from game.geo.schema import encode_uid_rgb, load_geo
    from PIL import Image

    png = (FIX / "geo" / "earth_provinces.png").read_bytes()
    meta = json.loads((FIX / "geo" / "earth_geo.json").read_text(encoding="utf-8"))
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    pos = 8
    while pos < len(png):
        n = int.from_bytes(png[pos:pos + 4], "big")
        body = png[pos + 4:pos + 8 + n]
        assert zlib.crc32(body) == int.from_bytes(png[pos + 8 + n:pos + 12 + n], "big"), body[:4]
        pos += 12 + n
    assert pos == len(png)
    assert hashlib.sha256(png).hexdigest() in json.dumps(meta)
    load_geo(FIX / "geo", check_pixels=True)  # raises on a hash or pixel mismatch
    rgb = np.asarray(Image.open(FIX / "geo" / "earth_provinces.png").convert("RGB"))
    assert np.array_equal(rgb, encode_uid_rgb(make_synthetic_geo()[1]))


def test_fixture_json_integrity():
    """JSON integrity, checked on its own: every fixture JSON parses, uses LF only, and the map JSON
    is accepted by the strict geo parser."""
    from game.geo.schema import load_geo

    for rel in ("geo/earth_geo.json", "scenario.json", "layer.json"):
        raw = (FIX / rel).read_bytes()
        assert b"\r" not in raw, rel
        json.loads(raw.decode("utf-8"))
    geo, _ = load_geo(FIX / "geo", check_pixels=False)
    assert geo.map_id == "synthetic_512x256_8x4" and geo.n_provinces == 36
