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


# ------------------------------------------------------------ r4: the real cause, reproduced with real Numba and no Python source file

_FROZEN_PROGRAM = r'''
import os, sys, json, time
sys.frozen = True                      # what a PyInstaller program says about itself; no Python source file exists for its modules
mode = sys.argv[1]                     # "default" = Numba's own locators, "packaged" = ours
if mode == "packaged":
    from build.numba_cache import install_packaged_locator
    install_packaged_locator(os.environ["NUMBA_CACHE_DIR"])
import numba
src = "import numba\n@numba.njit(cache=True)\ndef kernel(x):\n    s = 0\n    for i in range(x):\n        s += i * i\n    return s\n"
import types
mod = types.ModuleType("frozen_app_kernels")           # a real, importable module object whose source file does not exist
mod.__file__ = os.path.join(os.sep, "no", "such", "frozen_app", "kernels.py")
sys.modules[mod.__name__] = mod
ns = mod.__dict__
exec(compile(src, mod.__file__, "exec"), ns)
t = time.perf_counter()
value = int(ns["kernel"](1000))
cache_path = str(getattr(getattr(ns["kernel"], "_cache", None), "_cache_path", ""))   # where Numba really keeps this kernel
print(json.dumps({"value": value, "seconds": round(time.perf_counter() - t, 3), "cache_path": cache_path}))
'''


def _run_program(tmp_path, mode, cwd, cache, home):
    env = {k: v for k, v in os.environ.items() if k not in ("NUMBA_CACHE_DIR", "NUMBA_DISABLE_JIT")}
    env.update(NUMBA_CACHE_DIR=str(cache), HOME=str(home), XDG_CACHE_HOME=str(home / ".cache"), LOCALAPPDATA=str(home / "AppData"), PYTHONPATH=str(ROOT))
    script = tmp_path / "frozen_program.py"
    script.write_text(_FROZEN_PROGRAM, encoding="utf-8")
    r = subprocess.run([sys.executable, str(script), mode], cwd=cwd, env=env, capture_output=True, text=True, timeout=300)
    return r


def _nb(folder: Path):
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file() and p.suffix in (".nbi", ".nbc")) if folder.exists() else []


def test_diagnosis_numbas_own_locators_ignore_the_chosen_folder_for_a_program_without_python_source(tmp_path):
    work, cache, home = tmp_path / "cwd", tmp_path / "chosen cache", tmp_path / "home"
    for d in (work, cache, home):
        d.mkdir()
    r = _run_program(tmp_path, "default", work, cache, home)
    assert r.returncode == 0, r.stderr[-600:]
    assert _nb(cache) == []                      # the folder that was chosen stays EMPTY (the observed 0 files)
    where = json.loads(r.stdout)["cache_path"]   # ... while Numba keeps the kernel somewhere else (the platform's user-wide folder)
    assert where and not os.path.abspath(where).startswith(str(cache)), where


def test_the_packaged_locator_puts_every_cache_file_in_the_chosen_folder_and_nowhere_else(tmp_path):
    work, cache, home = tmp_path / "cwd", tmp_path / "chosen cache", tmp_path / "home"
    for d in (work, cache, home):
        d.mkdir()
    r = _run_program(tmp_path, "packaged", work, cache, home)
    assert r.returncode == 0, r.stderr[-600:]
    names = _nb(cache)
    assert os.path.abspath(json.loads(r.stdout)["cache_path"]).startswith(str(cache))
    assert names and all(n.startswith("frozen_app_kernels/") for n in names)   # one folder per module name: no path of any machine
    assert _nb(home) == [] and _nb(work) == [] and not (work / "numba").exists() and not (home / ".cache" / "numba").exists()


def test_a_second_new_process_reuses_the_very_same_files_without_rewriting_them(tmp_path):
    work, cache, home = tmp_path / "cwd", tmp_path / "chosen cache", tmp_path / "home"
    for d in (work, cache, home):
        d.mkdir()

    def snap():
        return {p.relative_to(cache).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns) for p in cache.rglob("*") if p.is_file()}

    r1 = _run_program(tmp_path, "packaged", work, cache, home)
    s1 = snap()
    r2 = _run_program(tmp_path, "packaged", work, cache, home)
    s2 = snap()
    assert r1.returncode == r2.returncode == 0 and json.loads(r1.stdout)["value"] == json.loads(r2.stdout)["value"]
    assert s1 and s1 == s2                       # same files, same sizes, same modification times: nothing recompiled or rewritten
    assert json.loads(r2.stdout)["seconds"] < json.loads(r1.stdout)["seconds"]


def test_an_unwritable_cache_folder_stops_the_program_and_writes_nothing_elsewhere(tmp_path):
    work, home = tmp_path / "cwd", tmp_path / "home"
    work.mkdir(); home.mkdir()
    blocker = tmp_path / "a file"
    blocker.write_text("x")
    r = _run_program(tmp_path, "packaged", work, blocker / "sub", home)  # the folder cannot be created
    assert r.returncode != 0                     # Numba refuses ("cannot cache function") instead of using another folder
    assert _nb(home) == [] and _nb(work) == [] and not (work / "numba").exists()


def test_the_locator_never_accepts_a_relative_folder_and_install_refuses_one():
    cls = nc.packaged_locator_class()
    old = cls.cache_root
    try:
        cls.cache_root = "numba/Cache"
        assert cls.from_function(lambda: 0, "x.py") is None
        cls.cache_root = None
        assert cls.from_function(lambda: 0, "x.py") is None
    finally:
        cls.cache_root = old
    with pytest.raises(nc.CacheDirError):
        nc.install_packaged_locator("numba/Cache")


def test_a_stable_package_installs_the_locator_and_a_source_run_does_not(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(nc, "install_packaged_locator", lambda d: calls.append(Path(d)))
    nc.configure_numba_cache(tmp_path / "c1", packaged=False)
    assert calls == []
    nc.configure_numba_cache(tmp_path / "c2", packaged=True)
    assert calls == [tmp_path / "c2"]
    _frozen(monkeypatch, tmp_path / "install")
    nc.configure_numba_cache(tmp_path / "c3")
    assert calls[-1] == tmp_path / "c3"
    (tmp_path / "install" / nc.STABLE_MARKER).unlink()  # the legacy packaged M2 build is left as it was
    nc.configure_numba_cache(tmp_path / "c4")
    assert calls[-1] == tmp_path / "c3"
