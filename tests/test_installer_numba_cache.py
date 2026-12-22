"""Installer r3: the build-time Numba cache is not packaged; the packaged program keeps its own cache outside the install folder."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from build import numba_cache as nc

ROOT = Path(__file__).resolve().parents[1]


def _frozen(monkeypatch, install: Path, stable=True):
    install.mkdir(parents=True, exist_ok=True)
    exe = install / "EarthtoSpace.exe"
    exe.write_bytes(b"x")
    if stable:
        (install / nc.STABLE_MARKER).write_text("{}", encoding="utf-8")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    return install


def _env(tmp_path, **kw):
    e = {"LOCALAPPDATA": str(tmp_path / "local app"), "EARTHTOSPACE_USER_DATA": str(tmp_path / "ud")}
    e.update(kw)
    return e


def test_explicit_numba_cache_dir_wins_and_is_created(tmp_path, monkeypatch):
    _frozen(monkeypatch, tmp_path / "install")
    want = tmp_path / "D-drive override" / "nb"
    got, kind = nc.choose_cache_dir(_env(tmp_path, NUMBA_CACHE_DIR=str(want)))
    assert got == want and kind == "explicit-env" and want.is_dir()


def test_an_unusable_explicit_folder_is_an_error_and_never_replaced(tmp_path, monkeypatch):
    _frozen(monkeypatch, tmp_path / "install")
    blocker = tmp_path / "a file"
    blocker.write_text("x")
    env = _env(tmp_path, NUMBA_CACHE_DIR=str(blocker / "sub"))
    with pytest.raises(nc.CacheDirError):
        nc.choose_cache_dir(env)
    assert not (tmp_path / "local app").exists() and not (tmp_path / "ud").exists()  # nothing else was tried or created


def test_stable_package_uses_a_per_user_cache_outside_the_install_folder(tmp_path, monkeypatch):
    inst = _frozen(monkeypatch, tmp_path / "install")
    got, kind = nc.choose_cache_dir(_env(tmp_path))
    assert kind == "user-cache" and got == tmp_path / "local app" / "EarthtoSpace" / "cache" / "numba" and got.is_dir()
    assert not got.resolve().is_relative_to(inst.resolve())
    assert not (tmp_path / "ud").exists()  # the player's data folder (saves, mods, ...) is not used for the normal cache


def test_cache_never_lands_inside_the_install_folder_even_if_the_user_cache_would(tmp_path, monkeypatch):
    inst = _frozen(monkeypatch, tmp_path / "install")
    env = _env(tmp_path, LOCALAPPDATA=str(inst / "weird"))  # a profile folder inside the install folder
    got, kind = nc.choose_cache_dir(env)
    assert kind == "user-data-cache" and got == tmp_path / "ud" / "cache" / "numba"


def test_falls_back_to_the_user_data_cache_when_the_user_cache_cannot_be_written(tmp_path, monkeypatch):
    _frozen(monkeypatch, tmp_path / "install")
    blocker = tmp_path / "blocked"
    blocker.write_text("x")
    got, kind = nc.choose_cache_dir(_env(tmp_path, LOCALAPPDATA=str(blocker)))
    assert kind == "user-data-cache" and got.is_dir()


def test_last_resort_is_a_private_temp_folder_then_a_clear_error(tmp_path, monkeypatch):
    _frozen(monkeypatch, tmp_path / "install")
    blocker = tmp_path / "blocked"
    blocker.write_text("x")
    env = _env(tmp_path, LOCALAPPDATA=str(blocker), EARTHTOSPACE_USER_DATA=str(blocker))
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_path / "tmp"))
    got, kind = nc.choose_cache_dir(env)
    assert kind == "temp-cache" and got.parent == tmp_path / "tmp"
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(blocker))
    with pytest.raises(nc.CacheDirError):
        nc.choose_cache_dir(env)


def test_legacy_packaged_m2_and_source_runs_keep_their_old_locations(tmp_path, monkeypatch):
    _frozen(monkeypatch, tmp_path / "install", stable=False)
    got, kind = nc.choose_cache_dir({"LOCALAPPDATA": str(tmp_path / "la")})
    assert kind == "legacy-packaged" and got == tmp_path / "la" / "SolarisGrandStrategyM1" / "numba_cache"
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    got, kind = nc.choose_cache_dir({})
    assert kind == "source" and got == ROOT / ".numba_cache"


def test_runtime_cache_root_is_not_roaming_and_not_the_player_data_root():
    win = nc.runtime_cache_root({"LOCALAPPDATA": r"D:\Users\x\AppData\Local", "APPDATA": r"D:\Users\x\AppData\Roaming"}, home=Path("/h"))
    assert "Roaming" not in str(win) and str(win).endswith(os.path.join("EarthtoSpace", "cache"))
    assert nc.runtime_cache_root({"XDG_CACHE_HOME": "/xdg"}, home=Path("/h")) == Path("/xdg/EarthtoSpace/cache") or os.name == "nt"


def test_configure_sets_numba_even_when_numba_is_already_loaded(tmp_path):
    """Numba reads NUMBA_CACHE_DIR only when first imported; after that numba.config.CACHE_DIR decides. Run in a fresh interpreter."""
    code = (
        "import sys, os, numba;"
        "from build.numba_cache import configure_numba_cache;"
        f"p = configure_numba_cache(r'{tmp_path / 'late'}');"
        "assert os.environ['NUMBA_CACHE_DIR'] == str(p) and numba.config.CACHE_DIR == str(p), (numba.config.CACHE_DIR, p);"
        "from game.core.engine import SimulationCore;"
        "c = SimulationCore.load_scenario('data/m1_scenario.json', seed=1); c.step_week();"
        "print('ok')"
    )
    env = {k: v for k, v in os.environ.items() if k != "NUMBA_CACHE_DIR"}
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0 and "ok" in r.stdout, r.stderr[-800:]
    assert any(p.suffix == ".nbi" for p in (tmp_path / "late").rglob("*"))  # the kernels' cache really went there


def test_m2_app_chooses_the_cache_before_the_game_modules_import_numba():
    text = (ROOT / "build" / "m2_app.py").read_text(encoding="utf-8")
    early = text.index("        configure_numba_cache()\n    except CacheDirError")
    assert early < text.index("from game.ui.country_select import") < text.index("def launch_m2_app")
    assert "_CACHE_ERROR" in text and "return 2" in text[text.index("def main()"):]


def test_main_reports_an_unusable_cache_folder_and_exits_2(tmp_path, monkeypatch, capsys):
    pytest.importorskip("PySide6")
    from build import m2_app

    monkeypatch.setattr(m2_app, "_CACHE_ERROR", nc.CacheDirError("NUMBA_CACHE_DIR points to a folder that cannot be written"))
    out = tmp_path / "o.json"
    monkeypatch.setenv("EARTHTOSPACE_SELFTEST", "1")
    monkeypatch.setenv("EARTHTOSPACE_SELFTEST_OUT", str(out))
    assert m2_app.main() == 2
    rep = json.loads(out.read_text(encoding="utf-8"))
    assert rep["passed"] is False and rep["checks"][0]["name"] == "numba cache folder is usable"


def test_stable_build_does_not_copy_the_build_cache_and_the_installer_excludes_it_as_a_second_guard():
    ps1 = (ROOT / "build" / "build_windows.ps1").read_text(encoding="utf-8")
    i = ps1.index('if (($Target -ne "stable") -and (Test-Path $NumbaCacheDir))')
    assert 'Join-Path $DistDir "numba_cache"' in ps1[i:i + 900]  # legacy targets still copy it, exactly as before
    assert 'if (Test-Path $NumbaCacheDir) {' not in ps1
    iss = (ROOT / "build" / "installer_stable1.iss").read_text(encoding="utf-8")
    src = [ln for ln in iss.splitlines() if ln.startswith("Source:")]
    assert len(src) == 1 and 'Excludes: "*.nbc,*.nbi"' in src[0]
    assert "numba_cache" not in "".join(ln for ln in iss.splitlines() if not ln.lstrip().startswith(";"))
