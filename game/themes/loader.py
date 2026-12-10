"""Theme registry: discover built-in and user theme packages and resolve the MapStyle to draw with.

Built-in packages live in game/themes/builtin/<name>/; user add-ons in a user folder (default: the
repository's themes/). A broken, incompatible or missing theme never stops the game: resolve() falls back
to builtin.antique and says why.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from game.themes.manifest import MANIFEST_NAME, ThemeError, ThemeManifest, load_package
from game.themes.settings import DEFAULT_THEME_ID, MapThemeSettings
from game.themes.style import DEFAULT_STYLE, MapStyle

BUILTIN_DIR = Path(__file__).resolve().parent / "builtin"
DEFAULT_USER_DIR = Path(__file__).resolve().parents[2] / "themes"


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
        self.entries, self.broken, self.warnings = {}, [], []
        for folder, builtin in ((self.builtin_dir, True), (self.user_dir, False)):
            if folder is None or not folder.is_dir():
                continue
            for pkg in sorted(p for p in folder.iterdir() if p.is_dir() and (p / MANIFEST_NAME).is_file()):
                try:
                    m = load_package(pkg, builtin=builtin, current_version=self.current_version)
                except ThemeError as exc:
                    self.broken.append(ThemeEntry(pkg.name, pkg, builtin, None, str(exc)))
                    continue
                if m.theme_id in self.entries:
                    kept = self.entries[m.theme_id]
                    self.warnings.append(f"테마 '{m.theme_id}'가 두 곳에 있어 '{kept.path}'만 씁니다 ('{pkg}' 무시)")
                    continue
                self.entries[m.theme_id] = ThemeEntry(m.theme_id, pkg, builtin, m)
                self.warnings.extend(f"{m.theme_id}: {w}" for w in m.warnings)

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
