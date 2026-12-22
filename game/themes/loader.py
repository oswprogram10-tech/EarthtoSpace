"""Theme registry: discover built-in and user theme packages and resolve the MapStyle to draw with.

Built-in packages live in game/themes/builtin/<name>/; user add-ons in a user folder (default: the
repository's themes/). A broken, incompatible or missing theme never stops the game: resolve() falls back
to builtin.antique and says why.
"""

from __future__ import annotations

import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from game.themes.manifest import MANIFEST_NAME, ThemeError, ThemeManifest, load_package
from game.themes.settings import DEFAULT_THEME_ID, MapThemeSettings
from game.themes.style import DEFAULT_STYLE, MapStyle

log = logging.getLogger(__name__)

BUILTIN_DIR = Path(__file__).resolve().parent / "builtin"
REPO_THEMES_DIR = Path(__file__).resolve().parents[2] / "themes"


def default_user_theme_dir() -> Path:
    """Where player theme add-ons are looked up when no folder is given.

    An installed (frozen) build, or a run with ``EARTHTOSPACE_USER_DATA`` set, uses the player's own themes folder
    (``game.user_paths.themes_dir``), which an upgrade or uninstall of the install folder never touches. A source checkout
    keeps the repository's ``themes/`` folder, exactly as before. Nothing is moved or copied between the two here;
    ``tools/migrate_user_themes.py`` copies on request only.
    """
    from game import user_paths

    if getattr(sys, "frozen", False) or os.environ.get(user_paths.ENV_USER_DATA):
        return user_paths.themes_dir()
    return REPO_THEMES_DIR


DEFAULT_USER_DIR = default_user_theme_dir()


@dataclass(frozen=True, slots=True)
class ThemeEntry:
    theme_id: str  # folder name when the manifest could not be read
    path: Path
    builtin: bool
    manifest: ThemeManifest | None
    error: str = ""

    @property
    def usable(self) -> bool:
        return self.manifest is not None


def _peek_theme_id(pkg: Path) -> str:
    """theme_id of a package that failed later checks (so the player's choice can be explained), else
    the folder name."""
    try:
        import json

        tid = json.loads((pkg / MANIFEST_NAME).read_text(encoding="utf-8")).get("theme_id")
        return tid if isinstance(tid, str) and tid else pkg.name
    except Exception:
        return pkg.name


class ThemeRegistry:
    def __init__(self, builtin_dir: Path = BUILTIN_DIR, user_dir: Path | None = DEFAULT_USER_DIR,
                 current_version: str | None = None) -> None:
        self.builtin_dir = builtin_dir
        self.user_dir = user_dir
        self.current_version = current_version
        self.entries: dict[str, ThemeEntry] = {}
        self.broken: list[ThemeEntry] = []
        self.warnings: list[str] = []
        self.reload()

    def reload(self) -> None:
        """Scan both folders. One broken package (or an unreadable folder) is recorded in ``broken`` /
        ``warnings`` and logged; it never stops the scan or the other packages (A04)."""
        self.entries, self.broken, self.warnings = {}, [], []
        for folder, builtin in ((self.builtin_dir, True), (self.user_dir, False)):
            try:
                if folder is None or not folder.is_dir():
                    continue
                pkgs = sorted(p for p in folder.iterdir() if p.is_dir() and (p / MANIFEST_NAME).is_file())
            except OSError as exc:
                self.warnings.append(f"테마 폴더 '{folder}'를 읽을 수 없습니다 ({exc.strerror or exc})")
                log.warning("theme folder unreadable: %s (%s)", folder, exc)
                continue
            for pkg in pkgs:
                try:
                    m = load_package(pkg, builtin=builtin, current_version=self.current_version)
                except ThemeError as exc:
                    self._mark_broken(pkg, builtin, str(exc))
                    continue
                except Exception as exc:  # anything unforeseen in one add-on stays in that add-on
                    self._mark_broken(pkg, builtin, f"예상하지 못한 오류 ({type(exc).__name__}: {exc})")
                    continue
                if m.theme_id in self.entries:
                    kept = self.entries[m.theme_id]
                    self.warnings.append(f"테마 '{m.theme_id}'가 두 곳에 있어 '{kept.path}'만 씁니다 ('{pkg}' 무시)")
                    continue
                self.entries[m.theme_id] = ThemeEntry(m.theme_id, pkg, builtin, m)
                self.warnings.extend(f"{m.theme_id}: {w}" for w in m.warnings)

    def _mark_broken(self, pkg: Path, builtin: bool, reason: str) -> None:
        self.broken.append(ThemeEntry(_peek_theme_id(pkg), pkg, builtin, None, reason))
        log.warning("map theme '%s' is not usable: %s", pkg, reason)

    def problems(self) -> list[str]:
        """Readable lines for the UI: every add-on that could not be used, then other warnings."""
        return [f"테마 '{b.theme_id}'를 쓸 수 없습니다: {b.error}" for b in self.broken] + list(self.warnings)

    def available(self) -> list[ThemeManifest]:
        """Usable themes: built-in first, then by theme_id."""
        ms = [e.manifest for e in self.entries.values() if e.manifest is not None]
        return sorted(ms, key=lambda m: (not m.builtin, m.theme_id))

    def default_style(self) -> MapStyle:
        e = self.entries.get(DEFAULT_THEME_ID)
        return e.manifest.style if e and e.manifest else DEFAULT_STYLE

    def resolve(self, theme_id: str) -> tuple[MapStyle, str]:
        """(style, reason). reason is '' when the requested theme is used, else why it fell back."""
        e = self.entries.get(theme_id)
        if e is not None and e.manifest is not None:
            return e.manifest.style, ""
        bad = next((b for b in self.broken if b.theme_id == theme_id or b.path.name == theme_id), None)
        if bad is not None:
            return self.default_style(), f"테마 '{theme_id}'를 쓸 수 없어 기본 테마로 표시합니다: {bad.error}"
        return self.default_style(), f"테마 '{theme_id}'가 설치되어 있지 않아 기본 테마로 표시합니다"

    def theme_for_era(self, era: int) -> str:
        """Auto mode: a usable theme that lists this era (built-in first, then theme_id), else the default."""
        for m in self.available():
            if era in m.eras and m.theme_id != DEFAULT_THEME_ID and m.builtin:
                return m.theme_id
        for m in self.available():
            if era in m.eras and m.theme_id != DEFAULT_THEME_ID:
                return m.theme_id
        return DEFAULT_THEME_ID

    def resolve_for_era(self, era: int, settings: MapThemeSettings) -> tuple[MapStyle, str]:
        """Style for the current era and the player's setting. Fixed mode never changes the stored id."""
        if settings.mode == "fixed":
            return self.resolve(settings.theme_id)
        return self.resolve(self.theme_for_era(int(era)))
