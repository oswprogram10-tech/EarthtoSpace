"""Declarative map theme packages (design v4.1 9.8.1, docs/m4_1_tasks/M41D_theme_addons.md).

A package is a folder with ``theme.json`` and optional image assets. It holds data only: packages that
contain executable code or shaders are refused. Everything is checked; a bad package raises ThemeError
with a Korean reason the player can read, and the loader then falls back to the built-in theme.
"""

from __future__ import annotations

import colorsys
import dataclasses
import json
import re
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

from game.themes.style import DEFAULT_STYLE, LensPalette, LodRules, MapStyle

SCHEMA_VERSION = 1
MANIFEST_NAME = "theme.json"
THEME_ID_RE = re.compile(r"^[a-z0-9_]+(\.[a-z0-9_]+)+$")
FORBIDDEN_SUFFIXES = frozenset({".py", ".pyc", ".pyd", ".dll", ".exe", ".so", ".bat", ".cmd", ".ps1",
                                ".glsl", ".vert", ".frag", ".comp", ".geom", ".tesc", ".tese", ".spv"})
IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg"})
MAX_ASSET_BYTES = 16 * 1024 * 1024
MAX_IMAGE_SIDE = 8192
ASSET_KEYS = ("paper_texture", "hatching_texture")
VIEWS = frozenset({"EARTH", "ORBIT", "SOLAR_SYSTEM"})
LENSES = frozenset({"political", "economic", "population", "resources", "diplomatic", "military",
                    "logistics", "launch", "life_support"})
_NOT_STYLE_KEYS = frozenset({"theme_id", "display_name", "paper_texture", "hatching_texture", "lod", "lens"})
# Minimum relative-luminance gap between the warning colours of the shared lens palette.
LENS_MIN_LUMA_GAP = 0.15


class ThemeError(Exception):
    """A theme package that cannot be used; str(exc) is a Korean reason for the player."""


@dataclass(frozen=True, slots=True)
class ThemeManifest:
    theme_id: str
    schema_version: int
    game_version_compat: str
    display_name: str
    author: str
    license: str
    eras: tuple[int, ...]
    views: tuple[str, ...]
    lenses: tuple[str, ...]
    style: MapStyle
    package_dir: Path
    builtin: bool
    warnings: tuple[str, ...] = ()


# ----------------------------------------------------------------------------- versions

def game_version() -> str:
    try:
        from importlib.metadata import version

        return version("solaris-grand-strategy")
    except Exception:
        return "0.3.6"


def _vtuple(v: str) -> tuple[int, ...]:
    parts = re.findall(r"\d+", v)
    if not parts:
        raise ValueError(v)
    return tuple(int(p) for p in parts)


def version_matches(spec: str, version: str) -> bool:
    """spec like ">=0.3.6,<0.5" (comparators: >=, >, <=, <, ==)."""
    v = _vtuple(version)
    for part in [p.strip() for p in spec.split(",") if p.strip()]:
        m = re.match(r"^(>=|<=|==|>|<)\s*([0-9][0-9.]*)$", part)
        if not m:
            raise ValueError(part)
        op, ref = m.group(1), _vtuple(m.group(2))
        n = max(len(v), len(ref))
        a, b = v + (0,) * (n - len(v)), ref + (0,) * (n - len(ref))
        ok = {">=": a >= b, "<=": a <= b, "==": a == b, ">": a > b, "<": a < b}[op]
        if not ok:
            return False
    return True


# ----------------------------------------------------------------------------- values

def parse_color(value: Any, where: str) -> tuple[float, float, float, float]:
    if isinstance(value, str):
        s = value.strip().lstrip("#")
        if re.fullmatch(r"[0-9a-fA-F]{6}([0-9a-fA-F]{2})?", s):
            vals = [int(s[i: i + 2], 16) / 255.0 for i in range(0, len(s), 2)]
            if len(vals) == 3:
                vals.append(1.0)
            return (vals[0], vals[1], vals[2], vals[3])
    elif isinstance(value, (list, tuple)) and len(value) in (3, 4) and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in value):
        vals = [float(x) for x in value] + ([1.0] if len(value) == 3 else [])
        if all(0.0 <= x <= 1.0 for x in vals):
            return (vals[0], vals[1], vals[2], vals[3])
    raise ThemeError(f"{where}: 색 값이 잘못되었습니다 ({value!r}). \"#RRGGBB\" 또는 0~1 사이 [r, g, b, a]를 쓰세요")


def _number(value: Any, where: str, lo: float, hi: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ThemeError(f"{where}: 숫자가 아닙니다 ({value!r})")
    if not lo <= float(value) <= hi:
        raise ThemeError(f"{where}: {lo}~{hi} 범위를 벗어났습니다 ({value})")
    return float(value)


def _range_for(name: str) -> tuple[float, float]:
    if name.endswith("_px"):
        return 0.0, 8.0
    if name.endswith("_pt"):
        return 4.0, 48.0
    return 0.0, 1.0  # owner_tint_strength and other ratios


def _luma(c: tuple[float, float, float, float]) -> float:
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _hue_deg(c: tuple[float, float, float, float]) -> float:
    return colorsys.rgb_to_hsv(c[0], c[1], c[2])[0] * 360.0


def lens_palette_problem(p: LensPalette) -> str:
    """'' when the shared meaning colours stay recognisable, else the reason (Korean)."""
    hb, hw, hg = _hue_deg(p.bad), _hue_deg(p.warn), _hue_deg(p.good)
    if not (hb < 25.0 or hb > 335.0):
        return "위험 색이 붉은 계열이 아닙니다"
    if not 25.0 <= hw <= 70.0:
        return "경고 색이 주황·노랑 계열이 아닙니다"
    if not 70.0 < hg <= 180.0:
        return "양호 색이 초록 계열이 아닙니다"
    lg, lw, lb = _luma(p.good), _luma(p.warn), _luma(p.bad)
    if min(abs(lg - lw), abs(lg - lb), abs(lw - lb)) < LENS_MIN_LUMA_GAP:
        return f"양호·경고·위험 색의 밝기 차이가 {LENS_MIN_LUMA_GAP} 미만입니다"
    return ""


def _sub_dataclass(cls, base, raw: Any, where: str, warnings: list[str]):
    if not isinstance(raw, dict):
        raise ThemeError(f"{where}: 객체여야 합니다")
    vals = {}
    known = {f.name: f for f in fields(cls)}
    for k, v in raw.items():
        if k not in known:
            warnings.append(f"{where}.{k}: 알 수 없는 항목이라 무시합니다")
            continue
        ref = getattr(base, k)
        if isinstance(ref, tuple) and len(ref) == 4 and all(isinstance(x, float) for x in ref):
            vals[k] = parse_color(v, f"{where}.{k}")
        elif isinstance(ref, tuple):
            if not isinstance(v, list) or not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v):
                raise ThemeError(f"{where}.{k}: 숫자 목록이어야 합니다")
            vals[k] = tuple(type(ref[0])(x) if ref else x for x in v)
        elif isinstance(ref, float):
            vals[k] = _number(v, f"{where}.{k}", 0.0, 0.5 if k == "hysteresis" else 10.0)
        else:
            raise ThemeError(f"{where}.{k}: 지원하지 않는 항목입니다")
    return dataclasses.replace(base, **vals)


def build_style(raw_style: Any, theme_id: str, display_name: str, assets: dict[str, str], warnings: list[str]) -> MapStyle:
    if raw_style is None:
        raw_style = {}
    if not isinstance(raw_style, dict):
        raise ThemeError("style: 객체여야 합니다")
    vals: dict[str, Any] = {"theme_id": theme_id, "display_name": display_name, **assets}
    known = {f.name for f in fields(MapStyle)}
    for k, v in raw_style.items():
        if k not in known or k in ("theme_id", "display_name", "paper_texture", "hatching_texture"):
            warnings.append(f"style.{k}: 알 수 없는 항목이라 무시합니다")
            continue
        ref = getattr(DEFAULT_STYLE, k)
        if k == "lod":
            lod = _sub_dataclass(LodRules, DEFAULT_STYLE.lod, v, "style.lod", warnings)
            e = lod.enter
            if len(e) != 3 or not all(x > 0 for x in e) or not (e[0] > e[1] > e[2]):
                raise ThemeError("style.lod.enter: 양수 3개를 큰 것부터 작은 것 순서로 써야 합니다")
            for name in ("show_country_labels", "show_state_labels", "show_province_labels"):
                if not all(0 <= int(x) <= 3 for x in getattr(lod, name)):
                    raise ThemeError(f"style.lod.{name}: 단계는 0~3입니다")
            vals[k] = lod
        elif k == "lens":
            lens = _sub_dataclass(LensPalette, DEFAULT_STYLE.lens, v, "style.lens", warnings)
            problem = lens_palette_problem(lens)
            if problem:
                warnings.append(f"style.lens: {problem}. 렌즈 의미 색은 기본값을 씁니다")
            else:
                vals[k] = lens
        elif isinstance(ref, tuple):
            vals[k] = parse_color(v, f"style.{k}")
        elif isinstance(ref, float):
            lo, hi = _range_for(k)
            vals[k] = _number(v, f"style.{k}", lo, hi)
        elif isinstance(ref, str):
            if not isinstance(v, str) or not 0 < len(v) <= 64:
                raise ThemeError(f"style.{k}: 1~64자 글자여야 합니다")
            vals[k] = v
        else:  # pragma: no cover - every MapStyle field type is handled above
            raise ThemeError(f"style.{k}: 지원하지 않는 항목입니다")
    return dataclasses.replace(DEFAULT_STYLE, **vals)


# ----------------------------------------------------------------------------- assets

def check_asset(package_dir: Path, rel: Any, key: str) -> Path:
    if not isinstance(rel, str) or not rel.strip():
        raise ThemeError(f"assets.{key}: 경로 글자가 필요합니다")
    p = Path(rel)
    if p.is_absolute() or p.drive or ".." in p.parts:
        raise ThemeError(f"assets.{key}: 패키지 밖을 가리키는 경로는 쓸 수 없습니다 ({rel})")
    root = package_dir.resolve()
    full = (package_dir / p).resolve()
    if not full.is_relative_to(root):
        raise ThemeError(f"assets.{key}: 패키지 밖을 가리키는 경로는 쓸 수 없습니다 ({rel})")
    if full.suffix.lower() not in IMAGE_SUFFIXES:
        raise ThemeError(f"assets.{key}: PNG 또는 JPG만 쓸 수 있습니다 ({rel})")
    if not full.is_file():
        raise ThemeError(f"assets.{key}: 파일이 없습니다 ({rel})")
    if full.stat().st_size > MAX_ASSET_BYTES:
        raise ThemeError(f"assets.{key}: 파일이 16MB보다 큽니다 ({rel})")
    try:
        from PIL import Image

        with Image.open(full) as im:  # header first: format and size before any decoding
            w, h = im.size
            fmt = im.format
    except Exception as exc:
        raise ThemeError(f"assets.{key}: 이미지를 읽을 수 없습니다 ({rel}: {exc})") from exc
    if fmt not in ("PNG", "JPEG"):
        raise ThemeError(f"assets.{key}: 확장자와 실제 형식이 다릅니다 ({fmt})")
    if max(w, h) > MAX_IMAGE_SIDE:
        raise ThemeError(f"assets.{key}: 이미지가 {MAX_IMAGE_SIDE}픽셀보다 큽니다 ({w}x{h})")
    # A04: a valid header is not enough (a truncated file still has one). Check the chunk checksums,
    # then decode every pixel; Pillow refuses truncated data unless told otherwise, which we never do.
    try:
        with Image.open(full) as im:
            im.verify()
        with Image.open(full) as im:
            im.load()
    except Exception as exc:
        raise ThemeError(f"assets.{key}: 이미지가 잘렸거나 손상되었습니다 ({rel}: {type(exc).__name__}: {exc})") from exc
    return full


def scan_forbidden(package_dir: Path) -> None:
    for f in sorted(package_dir.rglob("*")):
        if f.is_file() and f.suffix.lower() in FORBIDDEN_SUFFIXES:
            raise ThemeError(f"실행 코드나 셰이더 파일이 들어 있어 쓸 수 없습니다 ({f.relative_to(package_dir)})")


# ----------------------------------------------------------------------------- manifest

def _str(raw: dict, key: str, required: bool = True, max_len: int = 120) -> str:
    v = raw.get(key)
    if v is None and not required:
        return ""
    if not isinstance(v, str) or not v.strip() or len(v) > max_len:
        raise ThemeError(f"{key}: 1~{max_len}자 글자가 필요합니다")
    return v.strip()


def parse_manifest(raw: Any, package_dir: Path, builtin: bool = False, current_version: str | None = None) -> ThemeManifest:
    if not isinstance(raw, dict):
        raise ThemeError("theme.json의 최상위는 객체여야 합니다")
    warnings: list[str] = []
    theme_id = _str(raw, "theme_id", max_len=64)
    if not THEME_ID_RE.match(theme_id):
        raise ThemeError(f"theme_id 형식이 잘못되었습니다 ({theme_id}). 예: author.my_theme")
    if theme_id.startswith("builtin.") and not builtin:
        raise ThemeError("theme_id 'builtin.'은 내장 테마 전용입니다")
    sv = raw.get("schema_version")
    if sv != SCHEMA_VERSION or isinstance(sv, bool):
        raise ThemeError(f"지원하지 않는 테마 형식 버전입니다 ({sv!r}, 지원: {SCHEMA_VERSION})")
    compat = _str(raw, "game_version_compat", max_len=64)
    gv = current_version or game_version()
    try:
        ok = version_matches(compat, gv)
    except ValueError as exc:
        raise ThemeError(f"game_version_compat 형식이 잘못되었습니다 ({compat})") from exc
    if not ok:
        raise ThemeError(f"이 게임 버전({gv})과 맞지 않는 테마입니다 (요구: {compat})")
    display_name = _str(raw, "display_name", max_len=64)
    author = _str(raw, "author", max_len=120)
    lic = _str(raw, "license", max_len=64)
    eras = raw.get("eras", [])
    if not isinstance(eras, list) or not all(isinstance(e, int) and not isinstance(e, bool) and 1 <= e <= 6 for e in eras):
        raise ThemeError("eras: 1~6 사이 정수 목록이어야 합니다")
    views = raw.get("views", ["EARTH"])
    if not isinstance(views, list) or not all(v in VIEWS for v in views):
        raise ThemeError(f"views: {sorted(VIEWS)} 중에서 골라야 합니다")
    lenses = raw.get("lenses", [])
    if not isinstance(lenses, list) or not all(isinstance(v, str) for v in lenses):
        raise ThemeError("lenses: 글자 목록이어야 합니다")
    for v in lenses:
        if v not in LENSES:
            warnings.append(f"lenses: 알 수 없는 렌즈 '{v}'는 무시합니다")
    known_top = {"theme_id", "schema_version", "game_version_compat", "display_name", "author", "license",
                 "eras", "views", "lenses", "style", "assets", "description"}
    for k in raw:
        if k not in known_top:
            warnings.append(f"{k}: 알 수 없는 항목이라 무시합니다")
    scan_forbidden(package_dir)
    assets_raw = raw.get("assets", {})
    if not isinstance(assets_raw, dict):
        raise ThemeError("assets: 객체여야 합니다")
    assets: dict[str, str] = {}
    for k, v in assets_raw.items():
        if k not in ASSET_KEYS:
            warnings.append(f"assets.{k}: 알 수 없는 자산이라 무시합니다")
            continue
        assets[k] = str(check_asset(package_dir, v, k))
    style = build_style(raw.get("style"), theme_id, display_name, assets, warnings)
    return ThemeManifest(
        theme_id=theme_id, schema_version=SCHEMA_VERSION, game_version_compat=compat,
        display_name=display_name, author=author, license=lic, eras=tuple(sorted(set(eras))),
        views=tuple(views), lenses=tuple(v for v in lenses if v in LENSES), style=style,
        package_dir=package_dir, builtin=builtin, warnings=tuple(warnings),
    )


def load_package(package_dir: Path, builtin: bool = False, current_version: str | None = None) -> ThemeManifest:
    path = package_dir / MANIFEST_NAME
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ThemeError(f"{MANIFEST_NAME}을(를) 읽을 수 없습니다 ({exc.strerror or exc})") from exc
    except UnicodeDecodeError as exc:  # A04: a ValueError, not an OSError
        raise ThemeError(f"{MANIFEST_NAME}이(가) UTF-8 글자가 아닙니다 ({exc.start}바이트 위치)") from exc
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ThemeError(f"{MANIFEST_NAME}이(가) 손상되었습니다 ({exc.msg}, {exc.lineno}줄)") from exc
    return parse_manifest(raw, package_dir, builtin=builtin, current_version=current_version)
