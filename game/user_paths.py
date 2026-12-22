"""Where the installed game keeps the player's own files (ETS stable 1.0 installer foundation, candidate).

Standard library only, so any layer (UI, themes, tools, the packaged self-test) can import it cheaply.

Layout (the root is the same folder the map-theme preference has always used, so ``settings.json`` does not move):

    <root>/settings.json      map theme choice and other preferences
    <root>/saves/             default location offered by the save and load dialogs
    <root>/themes/            player map-theme add-ons (kept apart from the built-in themes inside the install folder)
    <root>/mods/              reserved for player mods (nothing reads it yet)

<root> is ``%APPDATA%\\EarthtoSpace`` on Windows and ``~/.config/EarthtoSpace`` elsewhere. ``EARTHTOSPACE_USER_DATA`` replaces
it (portable use, tests, CI probes).

Rules this module keeps:
  * Nothing here deletes, moves or rewrites a player file. It only computes paths and creates empty folders.
  * An explicit path given by the player or a tool (a file chosen in a dialog, ``save_simulation(path)``) is never
    rewritten; only the *default* (the dialog's starting point) moved from the working directory's ``saves/`` to the
    folder above. Files already in an old ``saves/`` folder stay where they are and stay loadable from the dialog.
  * The install folder is never a user-data location, so an uninstall or an upgrade never touches these folders.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

ENV_USER_DATA = "EARTHTOSPACE_USER_DATA"
APP_DIR_NAME = "EarthtoSpace"
SAVE_SUFFIX = ".sgs"


def user_data_root(environ: Mapping[str, str] | None = None, home: Path | None = None) -> Path:
    """The player's data root: ``EARTHTOSPACE_USER_DATA`` if set, else ``%APPDATA%`` / ``~/.config`` + ``EarthtoSpace``."""
    env = os.environ if environ is None else environ
    override = env.get(ENV_USER_DATA)
    if override:
        return Path(override)
    base = env.get("APPDATA") or str((home if home is not None else Path.home()) / ".config")
    return Path(base) / APP_DIR_NAME


def settings_path(environ: Mapping[str, str] | None = None) -> Path:
    return user_data_root(environ) / "settings.json"


def saves_dir(environ: Mapping[str, str] | None = None) -> Path:
    return user_data_root(environ) / "saves"


def themes_dir(environ: Mapping[str, str] | None = None) -> Path:
    return user_data_root(environ) / "themes"


def mods_dir(environ: Mapping[str, str] | None = None) -> Path:
    return user_data_root(environ) / "mods"


def legacy_saves_dir(cwd: Path | None = None) -> Path:
    """The old default: a ``saves`` folder under the working directory. Read-only knowledge: never created or moved."""
    return (cwd if cwd is not None else Path.cwd()) / "saves"


def ensure_dir(path: Path) -> bool:
    """Create an empty folder (and parents). False when it cannot be created; callers fall back, never raise."""
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False
    return path.is_dir()


def _has_saves(folder: Path) -> bool:
    try:
        return folder.is_dir() and any(p.suffix.lower() == SAVE_SUFFIX for p in folder.iterdir())
    except OSError:
        return False


def default_save_path(start_year: int | None, environ: Mapping[str, str] | None = None) -> str:
    """Starting file name for the save dialog: ``<saves>/solaris_<year>.sgs`` (same file name as before). Falls back to the
    bare file name (the dialog's own default folder) when the saves folder cannot be created."""
    name = f"solaris_{start_year or 2035}{SAVE_SUFFIX}"
    folder = saves_dir(environ)
    return str(folder / name) if ensure_dir(folder) else name


def default_load_dir(environ: Mapping[str, str] | None = None, cwd: Path | None = None) -> str:
    """Starting folder for the load dialog. The user-data saves folder, except when it holds no save yet and the old working-
    directory ``saves`` folder does: then that one, so saves written before this change stay one click away."""
    folder = saves_dir(environ)
    ensure_dir(folder)
    if not _has_saves(folder):
        legacy = legacy_saves_dir(cwd)
        if _has_saves(legacy):
            return str(legacy)
    return str(folder)
