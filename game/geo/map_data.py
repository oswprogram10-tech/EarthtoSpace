"""Where the era map data is read from (M4-1-PUBLIC-MAIN-08).

Shipped: assets/maps/history/ (in git and in the Windows package; every file is pinned by exact SHA-256 in
assets/maps/history/ALLOWLIST.sha256 and credited in assets/maps/history/ATTRIBUTION.md):
    world_1836/   world_1836_uid.npz, world_1836_geo.json, world_1836_meta.json,
                  readonly_binding_1836.json, holds_overlay_1836.json      (shared grid for all three eras)
    display/      world_display_<year>.json                                (one per era)
    bindings/<TEAM>/state_binding_<year>.json                              (five teams x three eras)
Developer builds: the builders write to the git-ignored local_data/ folders; EARTHTOSPACE_MAP_DATA=local makes
the game read those instead (e.g. before a rebuilt table is copied into assets and re-pinned).
Both places are checked by the same loaders against the hashes in data/review/*manifest*.json.
"""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SHIPPED = ROOT / "assets" / "maps" / "history"
LOCAL = ROOT / "local_data"
ENV = "EARTHTOSPACE_MAP_DATA"

LOCAL_DIRS = {"world_1836": LOCAL / "m4_1_1836_world", "display": LOCAL / "m4_1_world_display",
              "bindings": LOCAL / "m4_1_state_bindings"}


def use_local() -> bool:
    v = os.environ.get(ENV, "").strip().lower()
    if v == "local":
        return True
    if v == "shipped":
        return False
    return not SHIPPED.is_dir()


def data_dir(kind: str) -> Path:
    """The folder of one kind of era map data ("world_1836", "display" or "bindings") the game reads."""
    return LOCAL_DIRS[kind] if use_local() else SHIPPED / kind
