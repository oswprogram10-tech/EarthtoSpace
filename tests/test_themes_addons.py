"""M4-1 declarative map theme add-ons (design v4.1 9.8.1; docs/m4_1_tasks/M41D_theme_addons.md)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from game.core.engine import SimulationCore
from game.themes.loader import BUILTIN_DIR, ThemeRegistry
from game.themes.manifest import ThemeError, lens_palette_problem, load_package, version_matches
from game.themes.settings import MapThemeSettings, load_settings, save_settings
from game.themes.style import DEFAULT_STYLE, LensPalette

ROOT = Path(__file__).resolve().parents[1]


def _pkg(root: Path, name: str, **over) -> Path:
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    m = {"theme_id": f"user.{name}", "schema_version": 1, "game_version_compat": ">=0.1",
         "display_name": name, "author": "tester", "license": "CC0-1.0", "eras": [2]}
    m.update(over)
    (d / "theme.json").write_text(json.dumps(m), encoding="utf-8")
    return d


def test_builtin_and_test_theme_load():
    reg = ThemeRegistry()
    ids = [m.theme_id for m in reg.available()]
    assert ids[0] == "builtin.antique" and "test.survey" in ids
    assert reg.broken == [] and reg.warnings == []
    antique = reg.resolve("builtin.antique")[0]
    assert Path(antique.paper_texture).is_file()
    # the built-in package restates the defaults: same look as an empty style
    assert antique.paper == DEFAULT_STYLE.paper and antique.lod == DEFAULT_STYLE.lod
    survey = reg.resolve("test.survey")[0]
    assert survey.paper != antique.paper and survey.country_border_px != antique.country_border_px


def test_partial_style_fills_defaults(tmp_path):
    m = load_package(_pkg(tmp_path, "partial", style={"ocean": "#102030"}))
    assert m.style.ocean == pytest.approx((16 / 255, 32 / 255, 48 / 255, 1.0))
    assert m.style.paper == DEFAULT_STYLE.paper and m.style.theme_id == "user.partial"


@pytest.mark.parametrize(
    "case",
    ["broken_json", "old_schema", "wrong_game_version", "path_escape", "executable", "huge_image",
     "bad_color", "bad_lod_order", "builtin_prefix", "fake_png"],
)
def test_bad_packages_are_refused_with_a_reason(tmp_path, case):
    d = _pkg(tmp_path, "bad")
    m = json.loads((d / "theme.json").read_text(encoding="utf-8"))
    if case == "broken_json":
        (d / "theme.json").write_text("{ not json", encoding="utf-8")
    else:
        if case == "old_schema":
            m["schema_version"] = 0
        elif case == "wrong_game_version":
            m["game_version_compat"] = ">=9.0"
        elif case == "path_escape":
            Image.new("RGB", (4, 4)).save(tmp_path / "x.png")
            m["assets"] = {"paper_texture": "../x.png"}
        elif case == "executable":
            (d / "evil.py").write_text("print('x')", encoding="utf-8")
        elif case == "huge_image":
            (d / "t").mkdir()
            Image.new("L", (8193, 2)).save(d / "t" / "big.png")
            m["assets"] = {"paper_texture": "t/big.png"}
        elif case == "bad_color":
            m["style"] = {"paper": "#12345"}
        elif case == "bad_lod_order":
            m["style"] = {"lod": {"enter": [0.2, 0.6, 1.6]}}
        elif case == "builtin_prefix":
            m["theme_id"] = "builtin.fake"
        elif case == "fake_png":
            (d / "fake.png").write_bytes(b"MZ not an image")
            m["assets"] = {"paper_texture": "fake.png"}
        (d / "theme.json").write_text(json.dumps(m), encoding="utf-8")
    with pytest.raises(ThemeError) as exc:
        load_package(d)
    assert str(exc.value)  # a readable (Korean) reason
    reg = ThemeRegistry(user_dir=tmp_path)
    assert [b.path.name for b in reg.broken] == ["bad"]
    style, reason = reg.resolve("user.bad")
    assert style.theme_id == "builtin.antique" and reason


def test_duplicate_id_builtin_wins(tmp_path):
    src = BUILTIN_DIR / "antique"
    shutil.copytree(src, tmp_path / "copy")
    m = json.loads((tmp_path / "copy" / "theme.json").read_text(encoding="utf-8"))
    m["theme_id"] = "user.dup"
    (tmp_path / "copy" / "theme.json").write_text(json.dumps(m), encoding="utf-8")
    shutil.copytree(tmp_path / "copy", tmp_path / "copy2")
    reg = ThemeRegistry(user_dir=tmp_path)
    assert reg.entries["user.dup"].path.name == "copy"
    assert any("두 곳" in w for w in reg.warnings)


def test_auto_mode_follows_the_era_and_fixed_mode_survives_removal(tmp_path):
    user = tmp_path / "themes"
    shutil.copytree(ROOT / "themes" / "test_survey", user / "test_survey")
    reg = ThemeRegistry(user_dir=user)
    auto = MapThemeSettings()
    assert reg.resolve_for_era(1, auto)[0].theme_id == "builtin.antique"
    assert reg.resolve_for_era(3, auto)[0].theme_id == "test.survey"
    assert reg.resolve_for_era(5, auto)[0].theme_id == "builtin.antique"
    fixed = MapThemeSettings(mode="fixed", theme_id="test.survey")
    assert reg.resolve_for_era(6, fixed) == (reg.resolve("test.survey")[0], "")
    shutil.rmtree(user / "test_survey")  # add-on removed
    reg.reload()
    style, reason = reg.resolve_for_era(6, fixed)
    assert style.theme_id == "builtin.antique" and "설치되어 있지 않아" in reason
    assert fixed.theme_id == "test.survey"  # the preference itself is kept
    shutil.copytree(ROOT / "themes" / "test_survey", user / "test_survey")
    reg.reload()
    assert reg.resolve_for_era(6, fixed)[0].theme_id == "test.survey"


def test_settings_round_trip_damage_and_other_keys(tmp_path):
    p = tmp_path / "s" / "settings.json"
    assert load_settings(p) == (MapThemeSettings(), [])
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps({"audio": {"volume": 0.5}}), encoding="utf-8")
    save_settings(p, MapThemeSettings(mode="fixed", theme_id="test.survey"))
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["audio"] == {"volume": 0.5}
    assert load_settings(p) == (MapThemeSettings(mode="fixed", theme_id="test.survey"), [])
    p.write_text("{ damaged", encoding="utf-8")
    s, warn = load_settings(p)
    assert s == MapThemeSettings() and warn
    assert not list(p.parent.glob(".settings.*.tmp"))


def test_lens_meaning_colors_are_protected(tmp_path):
    assert lens_palette_problem(DEFAULT_STYLE.lens) == ""
    assert lens_palette_problem(LensPalette(good=(0.8, 0.1, 0.1, 1.0), bad=(0.2, 0.6, 0.2, 1.0))) != ""
    m = load_package(_pkg(tmp_path, "lens", style={"lens": {"bad": "#33AA33"}}))
    assert m.style.lens == DEFAULT_STYLE.lens  # override ignored
    assert any("렌즈" in w for w in m.warnings)


def test_version_spec():
    assert version_matches(">=0.3.6,<0.5", "0.3.6")
    assert not version_matches(">=0.3.6,<0.5", "0.5.0")
    assert version_matches("==1.2", "1.2.0")


def test_theme_choice_never_touches_the_simulation(tmp_path):
    def run(theme_id: str) -> str:
        reg = ThemeRegistry()
        reg.resolve(theme_id)
        core = SimulationCore.load_scenario(ROOT / "data" / "scenario_2035.json", seed=42)
        for _ in range(3):
            core.step_week()
        return core.state.compute_state_hash()

    assert run("builtin.antique") == run("test.survey")
    assert np.isfinite(DEFAULT_STYLE.owner_tint_strength)


def _paper_pkg(root: Path, name: str, fmt: str = "PNG") -> tuple[Path, Path]:
    d = _pkg(root, name)
    ext = "png" if fmt == "PNG" else "jpg"
    img = d / f"paper.{ext}"
    rng = np.random.default_rng(1)
    Image.fromarray(rng.integers(0, 255, (256, 256, 3), dtype=np.uint8)).save(img, fmt)
    m = json.loads((d / "theme.json").read_text(encoding="utf-8"))
    m["assets"] = {"paper_texture": img.name}
    (d / "theme.json").write_text(json.dumps(m), encoding="utf-8")
    return d, img


@pytest.mark.parametrize("fmt", ["PNG", "JPEG"])
def test_truncated_image_with_a_valid_header_is_refused(tmp_path, fmt):
    """A04: the header is fine but the pixel data is cut short."""
    d, img = _paper_pkg(tmp_path, "cut", fmt)
    load_package(d)  # the intact package is fine
    data = img.read_bytes()
    img.write_bytes(data[: len(data) // 2])
    with Image.open(img) as im:  # header still parses: the old check passed this
        assert im.size == (256, 256)
    with pytest.raises(ThemeError) as exc:
        load_package(d)
    assert "잘렸거나 손상" in str(exc.value)


def test_png_with_a_corrupted_chunk_is_refused(tmp_path):
    d, img = _paper_pkg(tmp_path, "crc")
    data = bytearray(img.read_bytes())
    i = data.find(b"IDAT") + 40
    data[i] ^= 0xFF  # flip bits inside the image data: CRC no longer matches
    img.write_bytes(bytes(data))
    with pytest.raises(ThemeError):
        load_package(d)


def test_non_utf8_manifest_is_a_package_error(tmp_path):
    """A04: theme.json in another encoding raised UnicodeDecodeError past the registry."""
    d = _pkg(tmp_path, "cp949")
    (d / "theme.json").write_bytes('{"theme_id": "user.cp949", "display_name": "한글"}'.encode("cp949"))
    with pytest.raises(ThemeError) as exc:
        load_package(d)
    assert "UTF-8" in str(exc.value)


def test_one_broken_add_on_never_takes_the_others_down(tmp_path, monkeypatch):
    """A04: bad encoding, truncated image and an unexpected crash sit next to two good add-ons."""
    _pkg(tmp_path, "good_a")
    _paper_pkg(tmp_path, "good_b")
    (_pkg(tmp_path, "bad_enc") / "theme.json").write_bytes(b'{"theme_id": "user.bad_enc", "x": "\xb0\xa1"}')
    _, img = _paper_pkg(tmp_path, "bad_img")
    img.write_bytes(img.read_bytes()[:200])
    _pkg(tmp_path, "crashes")

    import game.themes.loader as loader_mod

    real = loader_mod.load_package

    def flaky(pkg, **kw):
        if pkg.name == "crashes":
            raise RuntimeError("boom")
        return real(pkg, **kw)

    monkeypatch.setattr(loader_mod, "load_package", flaky)
    reg = ThemeRegistry(user_dir=tmp_path)
    ids = {m.theme_id for m in reg.available()}
    assert {"builtin.antique", "user.good_a", "user.good_b"} <= ids
    assert sorted(b.path.name for b in reg.broken) == ["bad_enc", "bad_img", "crashes"]
    lines = reg.problems()
    assert len(lines) == 3 and all(line.startswith("테마 '") for line in lines)
    assert any("RuntimeError" in line for line in lines)
    style, reason = reg.resolve("user.bad_img")
    assert style.theme_id == "builtin.antique" and "잘렸거나" in reason
    assert reg.resolve("user.good_b")[1] == ""
