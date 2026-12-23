"""Installer foundation: the packaged-build self-check (3 starts, save/load, working directory, bundle contents)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from build import installer_selftest as st

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def env(tmp_path):
    out = tmp_path / "out"
    return {st.ENV_FLAG: "1", st.ENV_OUT: str(out / "r.json"), "EARTHTOSPACE_USER_DATA": str(tmp_path / "ud")}


def _run(env, start, monkeypatch, cwd=None):
    e = dict(env, **{st.ENV_FLAG: start, st.ENV_OUT: str(Path(env[st.ENV_OUT]).with_name(f"r{start}.json"))})
    if cwd is not None:
        monkeypatch.chdir(cwd)
    code = st.run_selftest(e)
    return code, json.loads(Path(e[st.ENV_OUT]).read_text(encoding="utf-8"))


def test_refuses_to_touch_real_player_data(tmp_path):
    out = tmp_path / "r.json"
    code = st.run_selftest({st.ENV_FLAG: "1", st.ENV_OUT: str(out)})
    rep = json.loads(out.read_text(encoding="utf-8"))
    assert code == 2 and rep["passed"] is False
    assert "refusing" in rep["checks"][0]["detail"] and "EARTHTOSPACE_USER_DATA" in rep["checks"][0]["detail"]


def test_three_starts_from_other_working_directories_all_pass(env, tmp_path, monkeypatch):
    foreign = tmp_path / "foreign cwd 한글"
    (foreign / "data").mkdir(parents=True)
    for n in ("m1_scenario.json", "scenario_2035.json"):
        (foreign / "data" / n).write_text("{ broken", encoding="utf-8")  # must be ignored: data is never read from the cwd
    for start, cwd in (("1", foreign), ("2", ROOT), ("3", tmp_path)):
        code, rep = _run(env, start, monkeypatch, cwd)
        assert code == 0 and rep["passed"], [c for c in rep["checks"] if not c["ok"]]
        assert rep["paths"]["cwd"] == str(cwd)
    ud = tmp_path / "ud"
    assert sorted(p.name for p in (ud / "saves").iterdir()) == ["sentinel.sgs", "start_1.sgs", "start_2.sgs", "start_3.sgs"]
    assert (ud / "themes" / "selftest" / "theme.json").is_file() and (ud / "settings.json").is_file()


def test_the_report_lists_what_it_proved(env, monkeypatch):
    code, rep = _run(env, "1", monkeypatch)
    names = " | ".join(c["name"] for c in rep["checks"])
    for needle in ("found in an application folder", "sentinel save", "state hash", "user theme", "settings", "user data layout is 'separate'"):
        assert needle in names
    assert next(c for c in rep["checks"] if "packaged bundle" in c["name"])["detail"].startswith("skipped")  # source run: no bundle


@pytest.mark.parametrize("damage", ["save", "theme", "state"])
def test_a_later_start_notices_damaged_player_files(env, tmp_path, monkeypatch, damage):
    assert _run(env, "1", monkeypatch)[0] == 0
    ud = tmp_path / "ud"
    if damage == "save":
        p = ud / "saves" / "sentinel.sgs"
        b = bytearray(p.read_bytes())
        b[len(b) // 2] ^= 0xFF
        p.write_bytes(bytes(b))
    elif damage == "theme":
        (ud / "themes" / "selftest" / "theme.json").write_text("{}", encoding="utf-8")
    else:
        (ud / "saves" / "sentinel.sgs").unlink()
    code, rep = _run(env, "2", monkeypatch)
    assert code == 1 and not rep["passed"] and any(not c["ok"] for c in rep["checks"])


def test_settings_unknown_keys_survive_the_selftest_rewrite(env, tmp_path, monkeypatch):
    assert _run(env, "1", monkeypatch)[0] == 0
    kept = json.loads((tmp_path / "ud" / "settings.json").read_text(encoding="utf-8"))
    assert kept["future_key"] == {"keep": [1, 2, 3]} and kept["map_theme"]["theme_id"] == "builtin.antique"


# ---------------------------------------------------------- bundle verification (what a packaged build must contain)


def _bundle(tmp_path):
    """A tiny repo staged with the real tool, then copied to look like an installed app folder."""
    from tools import stage_release_assets as sra

    repo = tmp_path / "repo"
    files = {"data/m1_scenario.json": b"{}", "game/themes/builtin/antique/theme.json": b"{}", "assets/maps/earth/e.json": b"{}",
             "assets/THIRD_PARTY_ASSETS.md": b"credits"}
    for rel, data in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_bytes(data)
    envs = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "c"]):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, env=envs)
    stage = tmp_path / "stage"
    sra.stage(stage, "HEAD", sra.POLICY_PATH, True, cwd=repo)
    app = tmp_path / "app"
    shutil.copytree(stage, app)
    return app, app / "STAGE_MANIFEST.json"


@pytest.mark.skipif(shutil.which("git") is None, reason="git not available")
def test_bundle_check_accepts_exactly_the_staged_set_and_rejects_everything_else(tmp_path):
    app, manifest = _bundle(tmp_path)
    (app / "python312.dll").write_bytes(b"runtime files outside the staged roots are fine")
    assert st.verify_bundle(app, manifest) == []
    (app / "data" / "m1_scenario.json").write_bytes(b"{ changed")
    (app / "data" / "extra.json").write_bytes(b"{}")
    (app / "assets" / "maps" / "earth" / "e.json").unlink()
    (app / "assets" / "maps" / "earth" / "ship.glb").write_bytes(b"glb")
    (app / "lib").mkdir()
    (app / "lib" / "de440.bsp").write_bytes(b"kernel")
    problems = st.verify_bundle(app, manifest)
    assert "changed: data/m1_scenario.json" in problems and "not staged: data/extra.json" in problems and "missing: assets/maps/earth/e.json" in problems
    assert any(p.startswith("NOT_APPROVED") and p.endswith("ship.glb") for p in problems)
    assert any(p.startswith("NOT_APPROVED") and p.endswith("de440.bsp") for p in problems)  # anywhere under the app folder


def test_m2_main_runs_the_selftest_instead_of_a_window_only_when_asked(monkeypatch):
    m2_app = pytest.importorskip("build.m2_app")
    monkeypatch.setattr(st, "run_selftest", lambda *a, **k: 7)
    monkeypatch.setenv(st.ENV_FLAG, "1")
    assert m2_app.main() == 7
    monkeypatch.delenv(st.ENV_FLAG)
    monkeypatch.setattr(m2_app, "launch_m2_app", lambda: 0)
    assert m2_app.main() == 0  # unset: the normal path (the self-test is never reached)


def _fake_frozen_app(monkeypatch, tmp_path):
    """A PyInstaller-like onedir: <app>/EarthtoSpace.exe and <app>/_internal/data/*.json (as the Windows CI probe saw)."""
    app = tmp_path / "stable_app"
    internal = app / "_internal"
    (internal / "data").mkdir(parents=True)
    for n in ("m1_scenario.json", "scenario_2035.json"):
        (internal / "data" / n).write_text("{}", encoding="utf-8")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(internal), raising=False)
    monkeypatch.setattr(sys, "executable", str(app / "EarthtoSpace.exe"))
    return app, internal


def _resources(monkeypatch, cwd):
    monkeypatch.chdir(cwd)
    rep = st._Report()
    st._step_resources(rep)
    return rep


def test_resources_check_passes_when_the_working_directory_is_the_app_folder(monkeypatch, tmp_path):
    """Windows CI defect (P2): cwd = the install folder, so the bundled data lies under the working directory; that is correct."""
    app, internal = _fake_frozen_app(monkeypatch, tmp_path)
    for cwd in (app, internal):
        rep = _resources(monkeypatch, cwd)
        assert rep.passed, rep.checks


def test_resources_check_ignores_broken_copies_in_a_foreign_working_directory(monkeypatch, tmp_path):
    _fake_frozen_app(monkeypatch, tmp_path)
    foreign = tmp_path / "foreign"
    (foreign / "data").mkdir(parents=True)
    (foreign / "data" / "m1_scenario.json").write_text("{ broken", encoding="utf-8")
    assert _resources(monkeypatch, foreign).passed


def test_resources_check_fails_when_the_app_folders_lack_the_data(monkeypatch, tmp_path):
    app, internal = _fake_frozen_app(monkeypatch, tmp_path)
    (internal / "data" / "scenario_2035.json").unlink()
    foreign = tmp_path / "foreign"
    (foreign / "data").mkdir(parents=True)
    (foreign / "data" / "scenario_2035.json").write_text("{}", encoding="utf-8")  # present only in the working directory: not accepted
    rep = _resources(monkeypatch, foreign)
    assert not rep.passed and sum(not c["ok"] for c in rep.checks) == 1


# ------------------------------------------------------------ layout check, dummy mod sentinel, stricter bundle check


def test_actual_layout_names_the_three_positions(tmp_path):
    root = tmp_path / "install"
    assert st.actual_layout(tmp_path / "ud", root) == "separate"
    assert st.actual_layout(root / "user data", root) == "inside" and st.actual_layout(root, root) == "inside"
    assert st.actual_layout(tmp_path / "ud", tmp_path / "ud" / "app") == "contains"
    assert st.actual_layout(tmp_path / "udx", tmp_path / "ud") == "separate"  # a shared name prefix is not overlap


def test_layout_check_passes_only_when_the_real_layout_is_the_expected_one(env, monkeypatch, tmp_path):
    assert _run(env, "1", monkeypatch)[0] == 0  # default: separate
    for want in ("inside", "contains"):  # the folders are in fact separate, so a different expectation must fail
        code, rep = _run(dict(env, **{st.ENV_LAYOUT: want}), "2", monkeypatch)
        assert code == 1 and any(f"layout is '{want}'" in c["name"] and not c["ok"] for c in rep["checks"])
    code, rep = _run(dict(env, **{st.ENV_LAYOUT: "sideways"}), "2", monkeypatch)
    assert code == 1


def test_expected_overlap_passes_when_the_install_folder_really_overlaps(env, monkeypatch, tmp_path):
    ud = tmp_path / "ud"
    monkeypatch.setattr(st, "install_root", lambda: ud / "app")  # a packaged EXE whose folder sits inside the player's folder
    assert _run(dict(env, **{st.ENV_LAYOUT: "contains"}), "1", monkeypatch)[0] == 0
    monkeypatch.setattr(st, "install_root", lambda: ud.parent)  # and one whose folder contains the player's folder
    assert _run(dict(env, **{st.ENV_LAYOUT: "inside"}), "2", monkeypatch)[0] == 0


def test_dummy_mod_sentinel_is_created_once_and_must_stay_byte_identical(env, tmp_path, monkeypatch):
    assert _run(env, "1", monkeypatch)[0] == 0
    mod = tmp_path / "ud" / "mods" / "dummy_mod"
    assert sorted(p.name for p in mod.iterdir()) == ["mod.json", "payload.bin"] and (mod / "payload.bin").stat().st_size == 16384
    assert _run(env, "2", monkeypatch)[0] == 0 and (mod / "mod.json").read_bytes() == st.MOD_FILES["mods/dummy_mod/mod.json"]
    (mod / "payload.bin").write_bytes(b"changed by something")
    code, rep = _run(env, "3", monkeypatch)
    assert code == 1 and any("dummy mod sentinel" in c["name"] and not c["ok"] for c in rep["checks"])
    (mod / "payload.bin").unlink()
    assert _run(env, "4", monkeypatch)[0] == 1  # a vanished file is damage as well


@pytest.mark.skipif(shutil.which("git") is None, reason="git not available")
def test_bundle_check_refuses_an_unstaged_source_catalog_and_the_development_section(tmp_path):
    app, manifest = _bundle(tmp_path)
    assert st.verify_bundle(app, manifest) == []
    (app / "assets" / "sky").mkdir(parents=True)
    (app / "assets" / "sky" / "s32_source_catalog.json").write_text("{}", encoding="utf-8")
    (app / "assets" / "manifest").mkdir(parents=True)
    (app / "assets" / "manifest" / "detail_map_assets.json").write_text('{"pending_sources": []}', encoding="utf-8")
    problems = st.verify_bundle(app, manifest)
    # celestial metadata R1 (was: refused by name as NOT_APPROVED): a catalogue that the stage manifest does not list is
    # still refused, now as a file that was not staged
    assert "not staged: assets/sky/s32_source_catalog.json" in problems
    assert any("pending_sources" in p for p in problems)


@pytest.mark.skipif(shutil.which("git") is None, reason="git not available")
def test_bundle_check_refuses_a_developer_path_in_package_metadata(tmp_path):
    app, manifest = _bundle(tmp_path)
    assert st.verify_bundle(app, manifest) == []
    d = app / "numpy-2.0.0.dist-info"
    d.mkdir()
    (d / "direct_url.json").write_text('{"url": "file:///C:/Users/dev/EarthtoSpace", "dir_info": {"editable": true}}', encoding="utf-8")
    assert any(p.startswith("developer or build path in package metadata") and p.endswith("direct_url.json") for p in st.verify_bundle(app, manifest))
    (d / "direct_url.json").write_text('{"url": "https://files.pythonhosted.org/x.whl", "archive_info": {}}', encoding="utf-8")
    assert st.verify_bundle(app, manifest) == []


def test_the_reported_cache_listing_is_the_final_one_taken_after_every_step(env, monkeypatch, tmp_path):
    """CI (4058522): start 1 reported 86 files, start 2 began with 88 (the save/snapshot steps compile two more kernels after the
    first-use listing), so 'reuse' looked like 'new files'. The report must hold the listing as of the END of the start."""
    import numba

    monkeypatch.setenv("NUMBA_CACHE_DIR", str(tmp_path / "isolated numba cache"))  # a private folder, so no earlier run can leave the 'late' file behind
    code, rep = _run(env, "1", monkeypatch)
    assert code == 0
    chosen = Path(os.environ["NUMBA_CACHE_DIR"])
    assert numba.config.CACHE_DIR == str(chosen)
    late = chosen / "zz.late_step" / "late.f-1.py312.nbi"  # a kernel that a LATER step of the start would have compiled
    late.parent.mkdir(parents=True, exist_ok=True)
    real_finish = st._step_cache_finish

    def finish_after_late_file(rep_, env_, first_, ctx):
        late.write_bytes(b"i")
        return real_finish(rep_, env_, first_, ctx)

    monkeypatch.setattr(st, "_step_cache_finish", finish_after_late_file)
    out = tmp_path / "late.json"
    e = dict(env, **{st.ENV_FLAG: "2", st.ENV_OUT: str(out)})
    monkeypatch.chdir(tmp_path)
    assert st.run_selftest(e) == 0
    cache = json.loads(out.read_text(encoding="utf-8"))["cache"]
    assert "zz.late_step/late.f-1.py312.nbi" in [f["name"] for f in cache["files"]] and cache["files_after"] == len(cache["files"])
    assert cache["files_after_first_use"] < cache["files_after"]
