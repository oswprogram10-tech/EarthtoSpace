"""1836 review overlay (M4-1-1836-TRIAL): a display-only layer over the Earth province map.

The overlay is a per-pixel code on the same 4096x2048 grid as assets/maps/earth/earth_provinces.png:
``code = partition * 16 + class``. It never enters SimState, saves, the province table, regions,
markets, cargo or population. It is built locally by tools/build_1836_review_overlay.py (sources are
not redistributed) and only loaded when present; the 1836 globe offers it as an opt-in view.

Classes are a display grouping of the review packets' own status strings: "reference" classes show
the packet's text, they do not assign a country. Holds are holds (not terra nullius / unsettled).
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

OVERLAY_SCHEMA = "ets_1836_review_overlay/1"
CLASS_SHIFT = 4
CLASS_MASK = (1 << CLASS_SHIFT) - 1
ENV_PATH = "EARTHTOSPACE_1836_REVIEW_OVERLAY"  # folder holding overlay_1836.npz + overlay_1836_meta.json
_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DIR = _ROOT / "local_data" / "m4_1_1836_review"
NPZ_NAME, META_NAME = "overlay_1836.npz", "overlay_1836_meta.json"


class OverlayError(RuntimeError):
    pass


def code_array_sha256(code: np.ndarray) -> str:
    a = np.ascontiguousarray(code, dtype="<i4")
    h = hashlib.sha256()
    h.update(f"{a.shape[0]}x{a.shape[1]}:".encode())
    h.update(a.tobytes())
    return h.hexdigest()


@dataclass
class ReviewOverlay:
    code: np.ndarray  # int32 [H, W]
    meta: dict
    path: Path | None = None
    class_rgba: np.ndarray = field(init=False)
    class_label: list[str] = field(init=False)
    class_key: list[str] = field(init=False)

    def __post_init__(self) -> None:
        classes = sorted(self.meta["classes"], key=lambda c: int(c["code"]))
        n = CLASS_MASK + 1
        self.class_rgba = np.zeros((n, 4), np.float32)
        self.class_label = [""] * n
        self.class_key = [""] * n
        for c in classes:
            k = int(c["code"])
            self.class_rgba[k] = c["rgba"]
            self.class_label[k] = str(c["label"])
            self.class_key[k] = str(c["key"])

    @property
    def shape(self) -> tuple[int, int]:
        return int(self.code.shape[0]), int(self.code.shape[1])

    def class_at(self, x: int, y: int) -> int:
        return int(self.code[y, x]) & CLASS_MASK

    def partition_at(self, x: int, y: int) -> int:
        return int(self.code[y, x]) >> CLASS_SHIFT

    def info_at_latlon(self, lat: float, lon: float) -> dict:
        from game.geo.schema import pixel_of_latlon

        h, w = self.shape
        x, y = pixel_of_latlon(np.array([lat]), np.array([lon]), w, h)
        return self.info_at(int(x[0]), int(y[0]))

    def info_at(self, x: int, y: int) -> dict:
        c = self.class_at(x, y)
        p = self.partition_at(x, y)
        parts = self.meta.get("partitions", [])
        part = parts[p] if 0 < p < len(parts) else {}
        return {"x": x, "y": y, "class": c, "class_key": self.class_key[c], "class_label": self.class_label[c],
                "partition": p, "key": part.get("key", ""), "lane": part.get("lane", ""),
                "status": part.get("status", ""), "owner_ref": part.get("owner_ref", ""),
                "admin_ref": part.get("admin_ref", ""), "game_approximation_only": part.get("game_approximation_only", "")}

    def australia_points(self) -> list[dict]:
        return [a for a in self.meta.get("australia", []) if "lat" in a and "lon" in a]


def overlay_dir() -> Path:
    env = os.environ.get(ENV_PATH, "").strip()
    return Path(env) if env else DEFAULT_DIR


def validate(code: np.ndarray, meta: dict, grid: tuple[int, int] | None = None) -> None:
    if meta.get("schema") != OVERLAY_SCHEMA:
        raise OverlayError(f"overlay schema {meta.get('schema')!r} != {OVERLAY_SCHEMA}")
    if int(meta.get("class_shift", -1)) != CLASS_SHIFT:
        raise OverlayError("overlay class packing differs")
    if code.dtype != np.int32 or code.ndim != 2:
        raise OverlayError("overlay code must be int32 [H, W]")
    if list(code.shape) != list(meta.get("grid", [])):
        raise OverlayError(f"overlay grid {code.shape} != meta {meta.get('grid')}")
    if grid is not None and tuple(code.shape) != tuple(grid):
        raise OverlayError(f"overlay grid {code.shape} != province map {grid}")
    if code_array_sha256(code) != meta.get("code_sha256"):
        raise OverlayError("overlay code hash differs from its meta (file damaged or mixed)")
    if int(code.min()) < 0:
        raise OverlayError("negative overlay code")
    nparts = len(meta.get("partitions", []))
    if int(code.max() >> CLASS_SHIFT) >= max(nparts, 1):
        raise OverlayError("overlay partition beyond the partition table")
    known = {int(c["code"]) for c in meta.get("classes", [])}
    used = set(np.unique(code & CLASS_MASK).tolist())
    if not used <= known:
        raise OverlayError(f"overlay uses undefined classes {sorted(used - known)}")


def load_overlay(folder: Path | None = None, grid: tuple[int, int] | None = None) -> ReviewOverlay:
    d = Path(folder) if folder is not None else overlay_dir()
    npz, mj = d / NPZ_NAME, d / META_NAME
    if not npz.is_file() or not mj.is_file():
        raise OverlayError(f"1836 review overlay not built ({d})")
    meta = json.loads(mj.read_text(encoding="utf-8"))
    with np.load(npz, allow_pickle=False) as z:
        code = np.ascontiguousarray(z["code"])
    validate(code, meta, grid)
    return ReviewOverlay(code, meta, d)


def try_load_overlay(folder: Path | None = None, grid: tuple[int, int] | None = None) -> tuple[ReviewOverlay | None, str]:
    """(overlay, "") or (None, reason). Never raises: the normal game must not depend on this file."""
    try:
        return load_overlay(folder, grid), ""
    except (OverlayError, OSError, ValueError, KeyError) as exc:
        return None, str(exc)


def is_1836_scenario(meta_year: int | None, map_id: str | None) -> bool:
    return meta_year == 1836 and map_id == "earth_ne10m_v2"
