"""Installer foundation (stable 1.0 candidate): player files live in the user-data folder, saves are written atomically,
themes are split into built-in and per-user, and nothing of the player's is moved, overwritten or deleted by this change."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path

import pytest

from game import atomic_io, user_paths
from game.atomic_io import atomic_write_bytes

ROOT = Path(__file__).resolve().parents[1]


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# ---------------------------------------------------------------- user_paths


def test_root_is_the_folder_settings_always_used(monkeypatch, tmp_path):
    monkeypatch.delenv(user_paths.ENV_USER_DATA, raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    legacy = Path(os.environ["APPDATA"]) / "EarthtoSpace" / "settings.json"  # the pre-change formula
    assert user_paths.settings_path() == legacy
    from game.themes.settings import default_settings_path

    assert default_settings_path() == legacy


def test_root_without_appdata_uses_home_config(tmp_path):
    assert user_paths.user_data_root({}, home=tmp_path) == tmp_path / ".config" / "EarthtoSpace"


def test_override_env_wins_and_all_folders_hang_off_the_root(monkeypatch, tmp_path):
    env = {user_paths.ENV_USER_DATA: str(tmp_path / "portable"), "APPDATA": str(tmp_path / "ignored")}
    root = tmp_path / "portable"
    assert user_paths.user_data_root(env) == root
    assert user_paths.saves_dir(env) == root / "saves"
    assert user_paths.themes_dir(env) == root / "themes"
    assert user_paths.mods_dir(env) == root / "mods"
    assert user_paths.settings_path(env) == root / "settings.json"


def test_install_folder_is_never_a_user_data_folder(monkeypatch, tmp_path):
    from build.numba_cache import resolve_app_root

    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.delenv(user_paths.ENV_USER_DATA, raising=False)
    app = resolve_app_root().resolve()
    for p in (user_paths.user_data_root(), user_paths.saves_dir(), user_paths.themes_dir(), user_paths.settings_path()):
        assert not p.resolve().is_relative_to(app)


def test_default_save_path_keeps_the_old_file_name_in_the_user_saves_folder(monkeypatch, tmp_path):
    monkeypatch.setenv(user_paths.ENV_USER_DATA, str(tmp_path / "ud"))
    p = Path(user_paths.default_save_path(1957))
    assert p == tmp_path / "ud" / "saves" / "solaris_1957.sgs"
    assert p.parent.is_dir() and not p.exists()  # only the empty folder is created, never a file
    assert Path(user_paths.default_save_path(None)).name == "solaris_2035.sgs"


def test_default_save_path_falls_back_to_the_bare_name_when_the_folder_cannot_be_made(monkeypatch, tmp_path):
    blocker = tmp_path / "file-not-dir"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setenv(user_paths.ENV_USER_DATA, str(blocker))
    assert user_paths.default_save_path(2035) == "solaris_2035.sgs"


def test_load_dialog_starts_in_the_old_saves_folder_only_while_the_new_one_is_empty(monkeypatch, tmp_path):
    monkeypatch.setenv(user_paths.ENV_USER_DATA, str(tmp_path / "ud"))
    cwd = tmp_path / "work"
    (cwd / "saves").mkdir(parents=True)
    (cwd / "saves" / "old.sgs").write_bytes(b"old")
    new = tmp_path / "ud" / "saves"
    assert user_paths.default_load_dir(cwd=cwd) == str(cwd / "saves")  # nothing saved the new way yet
    (new / "n.sgs").write_bytes(b"new")
    assert user_paths.default_load_dir(cwd=cwd) == str(new)
    assert (cwd / "saves" / "old.sgs").read_bytes() == b"old"  # the old save is never touched


def test_load_dialog_without_any_old_saves_uses_the_new_folder(monkeypatch, tmp_path):
    monkeypatch.setenv(user_paths.ENV_USER_DATA, str(tmp_path / "ud"))
    assert user_paths.default_load_dir(cwd=tmp_path / "empty") == str(tmp_path / "ud" / "saves")


# ---------------------------------------------------------------- atomic write


def test_atomic_write_replaces_and_creates_parents(tmp_path):
    p = tmp_path / "a" / "b" / "x.sgs"
    assert atomic_write_bytes(p, b"one") == p and p.read_bytes() == b"one"
    atomic_write_bytes(p, b"two-two")
    assert p.read_bytes() == b"two-two"
    assert [q.name for q in p.parent.iterdir()] == ["x.sgs"]  # no temp file left behind


@pytest.mark.parametrize("fail", ["replace", "fsync", "short"])
def test_a_failed_write_keeps_the_original_file_exactly(tmp_path, monkeypatch, fail):
    p = tmp_path / "keep.sgs"
    p.write_bytes(b"ORIGINAL-SAVE")
    os.utime(p, (1_000_000_000, 1_000_000_000))
    before = (p.read_bytes(), p.stat().st_size, p.stat().st_mtime_ns)

    def boom(*a, **k):
        raise OSError("simulated failure")

    if fail == "replace":
        monkeypatch.setattr(atomic_io.os, "replace", boom)
    elif fail == "fsync":
        monkeypatch.setattr(atomic_io.os, "fsync", boom)
    else:
        monkeypatch.setattr(atomic_io.os.path, "getsize", lambda _p: 1)
    with pytest.raises(OSError):
        atomic_write_bytes(p, b"NEW-BYTES-THAT-MUST-NOT-LAND")
    assert (p.read_bytes(), p.stat().st_size, p.stat().st_mtime_ns) == before
    assert [q.name for q in tmp_path.iterdir()] == ["keep.sgs"]  # the temporary file is removed as well


def test_a_failed_first_write_leaves_no_partial_file(tmp_path, monkeypatch):
    monkeypatch.setattr(atomic_io.os, "replace", lambda *a, **k: (_ for _ in ()).throw(PermissionError("locked")))
    p = tmp_path / "new.sgs"
    with pytest.raises(PermissionError):
        atomic_write_bytes(p, b"data")
    assert list(tmp_path.iterdir()) == []


def test_destination_that_is_a_folder_is_left_alone(tmp_path):
    d = tmp_path / "isdir.sgs"
    d.mkdir()
    (d / "inner").write_bytes(b"keep")
    with pytest.raises(OSError):
        atomic_write_bytes(d, b"data")
    assert (d / "inner").read_bytes() == b"keep"
    assert sorted(q.name for q in tmp_path.iterdir()) == ["isdir.sgs"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_permission_bits_of_the_replaced_file_are_kept(tmp_path):
    p = tmp_path / "m.sgs"
    p.write_bytes(b"x")
    p.chmod(0o640)
    atomic_write_bytes(p, b"y")
    assert p.stat().st_mode & 0o777 == 0o640


# ---------------------------------------------------------------- real saves through save_simulation


@pytest.fixture(scope="module")
def core():
    from game.core.engine import SimulationCore

    c = SimulationCore.load_scenario(str(ROOT / "data" / "m1_scenario.json"), seed=42)
    for _ in range(3):
        c.step_week()
    return c


def test_save_bytes_are_unchanged_by_the_atomic_writer(core, tmp_path, monkeypatch):
    """The new writer must produce the very bytes the old ``Path.write_bytes`` produced for the same state."""
    from game.core.persistence import save_simulation

    atomic = save_simulation(core, tmp_path / "atomic.sgs").read_bytes()
    monkeypatch.setattr(atomic_io, "atomic_write_bytes", lambda path, data, **k: Path(path).write_bytes(data) or Path(path))
    plain = save_simulation(core, tmp_path / "plain.sgs").read_bytes()
    assert atomic == plain and len(atomic) > 100


def test_explicit_paths_are_used_exactly_as_given(core, tmp_path, monkeypatch):
    from game.core.persistence import load_simulation, save_simulation

    monkeypatch.setenv(user_paths.ENV_USER_DATA, str(tmp_path / "ud"))
    monkeypatch.chdir(tmp_path)
    for target in (tmp_path / "abs.sgs", Path("rel.sgs"), Path("saves") / "legacy.sgs", tmp_path / "한글 폴더" / "세이브.sgs"):
        out = save_simulation(core, target)
        assert out == Path(target) and Path(target).is_file()
        assert load_simulation(target).state.current_week == core.state.current_week
    assert not (tmp_path / "ud").exists()  # an explicit path never touches the user-data folder


def test_loading_a_save_written_before_this_change(core, tmp_path):
    """A file written the old way (plain write_bytes) opens exactly as before."""
    from game.core.persistence import load_simulation, save_simulation

    p = save_simulation(core, tmp_path / "now.sgs")
    legacy = tmp_path / "legacy.sgs"
    legacy.write_bytes(p.read_bytes())
    assert load_simulation(legacy).state.compute_state_hash() == core.state.compute_state_hash()


def test_a_failed_save_keeps_the_players_previous_save_loadable(core, tmp_path, monkeypatch):
    from game.core.persistence import load_simulation, save_simulation

    p = save_simulation(core, tmp_path / "slot.sgs")
    before = p.read_bytes()
    monkeypatch.setattr(atomic_io.os, "replace", lambda *a, **k: (_ for _ in ()).throw(PermissionError("file in use")))
    with pytest.raises(PermissionError):
        save_simulation(core, p)
    assert p.read_bytes() == before
    assert load_simulation(p).state.compute_state_hash() == core.state.compute_state_hash()
    assert [q.name for q in tmp_path.iterdir()] == ["slot.sgs"]


# ---------------------------------------------------------------- save / load dialogs


@pytest.fixture()
def win():
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from game.ui.main_window import MainWindow

    _app = QApplication.instance() or QApplication([])
    w = MainWindow("data/scenario_2035.json", start_worker=False)
    yield w
    w.close()


def test_dialogs_start_in_the_user_saves_folder_and_pass_the_chosen_path_through(win, monkeypatch, tmp_path):
    from game.ui import main_window as mw

    monkeypatch.setenv(user_paths.ENV_USER_DATA, str(tmp_path / "ud"))
    monkeypatch.chdir(tmp_path)  # a working directory with no saves/ folder
    seen = {}
    chosen = tmp_path / "wherever" / "my.sgs"
    monkeypatch.setattr(mw.QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: seen.update(save=a[2]) or (str(chosen), "")))
    monkeypatch.setattr(mw.QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: seen.update(load=a[2]) or (str(chosen), "")))
    calls = []
    monkeypatch.setattr(win.worker, "request_save", lambda p, **k: calls.append(("save", p)))
    monkeypatch.setattr(win.worker, "request_load", lambda p: calls.append(("load", p)))
    win._on_save_clicked()
    win._on_load_clicked()
    saves = tmp_path / "ud" / "saves"
    assert Path(seen["save"]).parent == saves and Path(seen["save"]).name.startswith("solaris_") and seen["save"].endswith(".sgs")
    assert seen["load"] == str(saves)
    assert calls == [("save", str(chosen)), ("load", str(chosen))]  # an explicit choice is passed on untouched


# ---------------------------------------------------------------- themes: built-in vs per-user


def test_source_checkout_keeps_the_repository_theme_folder(monkeypatch):
    from game.themes import loader

    monkeypatch.delenv(user_paths.ENV_USER_DATA, raising=False)
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert loader.default_user_theme_dir() == loader.REPO_THEMES_DIR == ROOT / "themes"


def test_installed_build_and_override_use_the_per_user_theme_folder(monkeypatch, tmp_path):
    from game.themes import loader

    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.delenv(user_paths.ENV_USER_DATA, raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert loader.default_user_theme_dir() == tmp_path / "Roaming" / "EarthtoSpace" / "themes"
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setenv(user_paths.ENV_USER_DATA, str(tmp_path / "ud"))
    assert loader.default_user_theme_dir() == tmp_path / "ud" / "themes"


def test_builtin_themes_ship_with_the_package_and_a_user_theme_is_found_apart_from_them(tmp_path):
    from game.themes.loader import BUILTIN_DIR, ThemeRegistry

    assert (BUILTIN_DIR / "antique" / "theme.json").is_file()
    user = tmp_path / "themes"
    (user / "mine").mkdir(parents=True)
    (user / "mine" / "theme.json").write_text(json.dumps({
        "theme_id": "user.mine", "schema_version": 1, "game_version_compat": ">=0.1", "display_name": "mine",
        "author": "t", "license": "CC0-1.0", "eras": [2]}), encoding="utf-8")
    reg = ThemeRegistry(user_dir=user)
    ids = {m.theme_id: m.builtin for m in reg.available()}
    assert ids["builtin.antique"] is True and ids["user.mine"] is False
    assert BUILTIN_DIR.resolve() not in user.resolve().parents and user.resolve() not in BUILTIN_DIR.resolve().parents
    # without a user folder the game still has its built-in theme
    assert "builtin.antique" in {m.theme_id for m in ThemeRegistry(user_dir=tmp_path / "nope").available()}


# ---------------------------------------------------------------- theme migration tool (copy on request only)


def _theme(root: Path, name: str, payload: bytes = b"tex") -> Path:
    d = root / name
    (d / "textures").mkdir(parents=True)
    (d / "theme.json").write_text(json.dumps({"theme_id": f"user.{name}"}), encoding="utf-8")
    (d / "textures" / "p.png").write_bytes(payload)
    return d


def _tree(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): _sha(p) for p in sorted(root.rglob("*")) if p.is_file()}


def test_migration_is_a_dry_run_unless_asked(tmp_path, capsys):
    from tools import migrate_user_themes as mig

    src, dst = tmp_path / "old", tmp_path / "new"
    _theme(src, "a")
    before = _tree(src)
    assert mig.main(["--from", str(src), "--to", str(dst)]) == 0
    assert "DRY RUN" in capsys.readouterr().out
    assert not dst.exists() and _tree(src) == before


def test_migration_copies_verifies_and_leaves_the_source_alone(tmp_path):
    from tools import migrate_user_themes as mig

    src, dst = tmp_path / "old", tmp_path / "new"
    _theme(src, "a", b"AAA")
    _theme(src, "b", b"BBB")
    (src / "README.md").write_text("not a package", encoding="utf-8")
    before = _tree(src)
    res = mig.apply(src, dst, mig.plan(src, dst))
    assert [(e["package"], e["result"]) for e in res] == [("a", "copied"), ("b", "copied")]
    assert _tree(dst) == {k: v for k, v in before.items() if not k.startswith("README")}
    assert _tree(src) == before  # nothing moved, changed or deleted at the source
    assert not any(p.name.startswith(".") for p in dst.iterdir())  # no temporary folder left


def test_migration_never_overwrites_an_existing_package(tmp_path):
    from tools import migrate_user_themes as mig

    src, dst = tmp_path / "old", tmp_path / "new"
    _theme(src, "a", b"FROM-OLD")
    _theme(dst, "a", b"PLAYER-EDITED")
    kept = _tree(dst)
    res = mig.apply(src, dst, mig.plan(src, dst))
    assert res[0]["action"] == "skip-exists" and res[0]["result"] == "not-copied"
    assert _tree(dst) == kept


def test_migration_refuses_overlapping_folders_and_skips_links(tmp_path):
    from tools import migrate_user_themes as mig

    src = tmp_path / "old"
    _theme(src, "a")
    for other in (src, src / "inside", tmp_path):
        with pytest.raises(ValueError):
            mig.plan(src, other)
    if hasattr(os, "symlink"):
        link = _theme(src, "withlink")
        try:
            os.symlink(str(tmp_path), str(link / "escape"))
        except (OSError, NotImplementedError):
            pytest.skip("symlinks not available")
        entry = {e["package"]: e for e in mig.plan(src, tmp_path / "dst")}["withlink"]
        assert entry["action"] == "skip-symlink"


def test_a_copy_that_fails_midway_leaves_nothing_under_the_real_name(tmp_path, monkeypatch):
    from tools import migrate_user_themes as mig

    src, dst = tmp_path / "old", tmp_path / "new"
    _theme(src, "a")
    monkeypatch.setattr(mig, "_sha", lambda p: (_ for _ in ()).throw(OSError("disk error")))
    res = mig.apply(src, dst, mig.plan(src, dst))
    assert res[0]["result"].startswith("failed") and list(dst.iterdir()) == []
    assert (src / "a" / "theme.json").is_file()


def test_the_migration_tool_does_not_run_by_itself():
    """Nothing in the game or the packaging calls the tool: a theme only moves when a person runs it."""
    for base in ("game", "build"):
        for p in (ROOT / base).rglob("*.py"):
            code = [ln for ln in p.read_text(encoding="utf-8").splitlines() if not ln.lstrip().startswith("#")]
            assert not any(re.search(r"(import|from)\s+[\w.]*migrate_user_themes|migrate_user_themes\.(plan|apply|main)", ln) for ln in code), p
