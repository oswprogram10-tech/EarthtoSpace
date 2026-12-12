"""Run from the repository root with python -m pytest gfx_lab/themes_test.py."""

import json
import random
from pathlib import Path

import numpy as np
import pytest

from game.geo.schema import KIND_CODE, KIND_LAND, load_geo
from game.themes.loader import ThemeRegistry
from game.themes.settings import MapThemeSettings, load_settings, save_settings
from gfx_lab import themes


@pytest.fixture(scope="module")
def geography():
    return load_geo(
        Path(__file__).resolve().parents[1] / "assets/maps/earth", check_pixels=False
    )[0]


def test_manifest_and_era_selection():
    registry = themes.registry()
    assert not registry.problems()
    assert "".join(themes.get_theme(i)["key"] for i in range(1, 7)) == "AABCDD"
    for key, tid in themes.IDS.items():
        manifest = registry.entries[tid].manifest
        assert manifest and len(manifest.lenses) == len(themes.LENSES) == 8
        assert {"EARTH", "ORBIT", "SOLAR_SYSTEM"} == set(manifest.views)
        for era in range(1, 7):
            resolved = themes.get_theme(era, key)
            assert resolved["key"] == key and not resolved["fallback"]
            for color in ("land", "ocean", "deep", "ink", "accent"):
                assert len(resolved[color]) == 3
                assert all(0 <= channel <= 1 for channel in resolved[color])


def test_fixed_setting_roundtrip(tmp_path):
    path = tmp_path / "test.settings.json"
    fixed = MapThemeSettings("fixed", themes.IDS["D"])
    save_settings(path, fixed)
    loaded, warnings = load_settings(path)
    assert loaded == fixed and not warnings
    assert themes.registry().resolve_for_era(1, loaded)[0].theme_id == fixed.theme_id


@pytest.mark.parametrize(
    "problem", ["missing", "truncated", "version", "executable", "absent_texture"]
)
def test_bad_theme_falls_back(tmp_path, problem, monkeypatch):
    test_dir = tmp_path / "vector"
    test_dir.mkdir()
    data = json.loads((themes.STYLES / "vector/theme.json").read_text())
    if problem == "version":
        data["game_version_compat"] = ">=999"
    elif problem == "executable":
        (test_dir / "bad.glsl").touch()
    elif problem == "absent_texture":
        data["assets"] = {"paper_texture": "absent.png"}
    if problem != "missing":
        (test_dir / "theme.json").write_text(
            "{" if problem == "truncated" else json.dumps(data)
        )
    registry = ThemeRegistry(user_dir=tmp_path)
    monkeypatch.setattr(themes, "registry", lambda: registry)
    for pinned in ("auto", "D"):
        selected = themes.get_theme(6, pinned)
        assert selected["key"] == "A" and selected["fallback"]
        assert selected["land"] == registry.default_style().unowned_land[:3]


def test_semantic_and_state_invariance(geography):
    g = geography
    original = {
        k: v.copy() for k in g.__slots__ if isinstance(v := getattr(g, k), np.ndarray)
    }
    raw = json.dumps(g.raw)
    state, npstate = random.getstate(), np.random.get_state()
    tables = [themes.lens_table(g, i) for i in range(8)]
    assert len(set(themes.legend(i) for i in range(8))) == 8
    assert len({a.tobytes() for a in tables}) == 8
    for key in themes.IDS:
        themes.get_theme(era=2, pinned=key)
        for i, reference in enumerate(tables):
            table = themes.lens_table(g, i)
            assert table.shape == (g.n_provinces, 4) and table.dtype == np.float32
            assert table.flags.c_contiguous and np.array_equal(table, reference)
            assert np.array_equal(table[:, 3], tables[0][:, 3])
            assert np.all((table[:, :3] >= 0) & (table[:, :3] <= 1))
            assert np.array_equal(
                table[:, 3] > 0, g.province_kind == KIND_CODE[KIND_LAND]
            )
    assert random.getstate() == state
    np.testing.assert_equal(np.random.get_state(), npstate)
    assert json.dumps(g.raw) == raw
    for name, a in original.items():
        np.testing.assert_array_equal(getattr(g, name), a)


def test_neighbor_contrast(geography):
    g = geography
    table = themes.lens_table(g, 0)
    a, b = np.repeat(table, np.diff(g.neighbor_ptr), axis=0), table[g.neighbor_idx]
    border = (a[:, 3] != b[:, 3]) & (a[:, 3] > 0) & (b[:, 3] > 0)
    assert border.any()
    assert np.linalg.norm(a[border, :3] - b[border, :3], axis=1).min() > 0.2


def test_launch_gradient(geography):
    g = geography
    land = g.province_kind == KIND_CODE[KIND_LAND]
    latitude = np.abs(g.province_latlon[land, 0])
    order = np.argsort(latitude)
    red = themes.lens_table(g, 7)[land, 0][order]
    assert np.all(np.diff(red) <= 0) and red[0] > red[-1]
