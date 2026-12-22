"""Player map-theme preference (design v4.1 9.8.1). Stored apart from save files, so removing an add-on or
loading any save never breaks the game; the preference simply falls back until the add-on returns."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

DEFAULT_THEME_ID = "builtin.antique"
MODES = ("auto", "fixed")


@dataclass(frozen=True, slots=True)
class MapThemeSettings:
    mode: str = "auto"  # auto = follow the era, fixed = keep theme_id
    theme_id: str = DEFAULT_THEME_ID


def default_settings_path() -> Path:
    """Same file as ever (``%APPDATA%/EarthtoSpace/settings.json``); only ``EARTHTOSPACE_USER_DATA`` can redirect it."""
    from game.user_paths import settings_path

    return settings_path()


def load_settings(path: Path) -> tuple[MapThemeSettings, list[str]]:
    """Read the map-theme part of settings.json. Missing file = defaults; damaged = defaults + warning."""
    if not path.is_file():
        return MapThemeSettings(), []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        mt = raw.get("map_theme", {}) if isinstance(raw, dict) else None
        if not isinstance(mt, dict):
            raise ValueError("map_theme")
        mode = mt.get("mode", "auto")
        tid = mt.get("theme_id", DEFAULT_THEME_ID)
        if mode not in MODES or not isinstance(tid, str) or not tid:
            raise ValueError("values")
        return MapThemeSettings(mode=mode, theme_id=tid), []
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return MapThemeSettings(), [f"설정 파일이 손상되어 지도 테마를 기본값으로 씁니다 ({path.name}: {exc})"]


def save_settings(path: Path, settings: MapThemeSettings) -> None:
    """Write atomically (temp file + replace) and keep any other keys already in the file."""
    if settings.mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    data: dict = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, json.JSONDecodeError):
            data = {}
    data["version"] = 1
    data["map_theme"] = {"mode": settings.mode, "theme_id": settings.theme_id}
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".settings.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
