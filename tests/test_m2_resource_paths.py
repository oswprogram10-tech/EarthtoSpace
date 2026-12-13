"""ENGINE-BE-M2-FIX-01: bundled data must resolve without depending on the working directory."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from build import numba_cache
from build.numba_cache import MissingResourceError, resolve_resource

ROOT = Path(__file__).resolve().parents[1]


def _fake_frozen(monkeypatch, meipass: Path | None, exe_dir: Path) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    if meipass is None:
        monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    else:
        monkeypatch.setattr(sys, "_MEIPASS", str(meipass), raising=False)
    monkeypatch.setattr(sys, "executable", str(exe_dir / "SolarisM2.exe"))


def test_source_run_ignores_working_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # no data/ here
    p = resolve_resource("data/m1_scenario.json")
    assert p.is_absolute()
    assert p == ROOT / "data" / "m1_scenario.json"


def test_working_directory_copy_is_not_preferred(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "m1_scenario.json").write_text("{}", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert resolve_resource("data/m1_scenario.json") == ROOT / "data" / "m1_scenario.json"


def test_pyinstaller_internal_dir_from_other_cwd(tmp_path, monkeypatch):
    app = tmp_path / "설치 경로 M2"
    internal = app / "_internal"
    (internal / "data").mkdir(parents=True)
    target = internal / "data" / "m1_scenario.json"
    target.write_text("{}", encoding="utf-8")
    other = tmp_path / "elsewhere"
    other.mkdir()
    _fake_frozen(monkeypatch, internal, app)
    monkeypatch.chdir(other)
    assert resolve_resource("data/m1_scenario.json") == target


def test_exe_dir_layout_when_bundle_lacks_file(tmp_path, monkeypatch):
    app = tmp_path / "app"
    internal = app / "_internal"
    internal.mkdir(parents=True)
    (app / "data").mkdir()
    target = app / "data" / "scenario_2035.json"
    target.write_text("{}", encoding="utf-8")
    _fake_frozen(monkeypatch, internal, app)
    monkeypatch.chdir(tmp_path)
    assert resolve_resource("data/scenario_2035.json") == target


def test_missing_file_raises_with_searched_paths(tmp_path, monkeypatch):
    app = tmp_path / "app"
    internal = app / "_internal"
    internal.mkdir(parents=True)
    _fake_frozen(monkeypatch, internal, app)
    with pytest.raises(MissingResourceError) as ei:
        resolve_resource("data/m1_scenario.json")
    msg = str(ei.value)
    assert str(internal / "data" / "m1_scenario.json") in msg
    assert str(app / "data" / "m1_scenario.json") in msg
    assert isinstance(ei.value, FileNotFoundError)


def test_missing_absolute_path_raises(tmp_path):
    with pytest.raises(MissingResourceError):
        resolve_resource(tmp_path / "nope.json")


def test_m2_launch_passes_absolute_paths(tmp_path, monkeypatch):
    """Original defect: launch_m2_app passed the literal 'data/m1_scenario.json' to the warmup."""
    m2_app = pytest.importorskip("build.m2_app")
    seen: list[Path] = []

    class _Stop(Exception):
        pass

    def fake_warmup(path):
        seen.append(Path(path))
        raise _Stop

    monkeypatch.setattr(m2_app, "configure_numba_cache", lambda *a, **k: tmp_path)
    monkeypatch.setattr(m2_app, "warmup_numba_kernels", fake_warmup)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(_Stop):
        m2_app.launch_m2_app()
    assert seen == [ROOT / "data" / "m1_scenario.json"]
    assert seen[0].is_absolute() and seen[0].is_file()


def test_m2_main_reports_missing_data(tmp_path, monkeypatch, capsys):
    m2_app = pytest.importorskip("build.m2_app")
    app = tmp_path / "app"
    internal = app / "_internal"
    internal.mkdir(parents=True)
    _fake_frozen(monkeypatch, internal, app)
    monkeypatch.setenv("SOLARIS_NO_ERROR_DIALOG", "1")
    monkeypatch.setattr(m2_app, "configure_numba_cache", lambda *a, **k: tmp_path)
    assert m2_app.main() == 2
    err = capsys.readouterr().err
    assert "data/scenario_2035.json" in err and "Searched" in err


def test_resource_roots_have_no_cwd(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    roots = numba_cache.resource_search_roots()
    assert all(r.is_absolute() for r in roots)
    assert Path.cwd() not in roots
