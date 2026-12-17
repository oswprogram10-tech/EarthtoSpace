"""ETS-M4-1-ALL-SCENARIOS-CLOSURE-04: who each piece of land belongs to, per scenario year, on the map only.

The approved province grid and its permanent uids are shared by every year; what changes from year to
year is only the table "land piece -> polity or explicit status" that this module loads. Every land piece
of the layer gets exactly one entry (no unknown, no blank). An entry is either a polity of that year
(shown and named on the map, never simulated: no population, industry, treasury, AI or save data) or an
explicit play status such as local rule, separate administration, neutral, unexplored or disputed land.

Each year has a bundled display file in assets/maps/history/display. The expected
content digests are pinned in data/review/world_display_manifest.json.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from dataclasses import replace as dataclasses_replace
from pathlib import Path

import numpy as np

from game.geo.schema import KIND_CODE

SCHEMA = "ets_world_display/1"
YEARS = (1836, 1957, 2035)
from game.geo.map_data import LOCAL_DIRS, data_dir  # noqa: E402

FOLDER = data_dir("display")  # what the game reads (shipped assets unless EARTHTOSPACE_MAP_DATA=local)
LOCAL_FOLDER = LOCAL_DIRS["display"]  # where tools/build_world_display.py writes
MANIFEST_PATH = Path(__file__).resolve().parents[2] / "data" / "review" / "world_display_manifest.json"
BUILD_HINT = "python tools/check_public_maps.py"

# Explicit play statuses: what a piece shows when no polity of that year can be named for it.
# None of them says the land is empty, uninhabited or free to take.
STATUSES = {
    "LOCAL_RULE": ("현지 세력 통치 지역", "#cdbf9f"),
    "SEPARATE_ADMIN": ("별도 관리 지역", "#b9b0c9"),
    "NEUTRAL": ("중립 지역", "#c9c9bf"),
    "UNEXPLORED": ("미탐사 지역", "#dcdcd6"),
    "DISPUTED": ("분쟁 지역", "#c9a5a5"),
    "ANTARCTIC": ("남극 지역", "#e4e7ea"),
}
ENTITY_KINDS = ("polity", "status")


ENV_SWITCH = "EARTHTOSPACE_WORLD_DISPLAY"


def display_disabled() -> bool:
    """Developer/test switch: EARTHTOSPACE_WORLD_DISPLAY=off shows no year table (1836 keeps its layer,
    1957/2035 use the base map), so the earlier map checks can run unchanged."""
    return os.environ.get(ENV_SWITCH, "").strip().lower() == "off"


class DisplayError(Exception):
    """The year table is missing, damaged, not the approved one, or made for another layer."""


@dataclass(frozen=True)
class DisplayEntity:
    key: str
    name: str  # Korean map name (hover and label); a status uses its fixed Korean label
    kind: str  # "polity" | "status"
    rgba: tuple[float, float, float, float]


@dataclass
class WorldDisplay:
    year: int
    entities: tuple[DisplayEntity, ...]
    entity_of_dense: np.ndarray  # int32 per layer province: index into entities, -1 = water
    land_from_water: tuple[int, ...]  # uids of historical-water pieces this year shows as land
    meta: dict

    def entity_at(self, dense: int) -> DisplayEntity | None:
        if 0 <= dense < self.entity_of_dense.shape[0] and self.entity_of_dense[dense] >= 0:
            return self.entities[int(self.entity_of_dense[dense])]
        return None


def rgba_of(hex_str: str) -> tuple[float, float, float, float]:
    s = str(hex_str).lstrip("#")
    if len(s) != 6:
        raise DisplayError(f"bad colour {hex_str!r}")
    return (int(s[0:2], 16) / 255.0, int(s[2:4], 16) / 255.0, int(s[4:6], 16) / 255.0, 1.0)


def content_sha(b: dict) -> str:
    body = {k: v for k, v in b.items() if k != "content_sha256"}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def seal(b: dict) -> dict:
    b["content_sha256"] = content_sha(b)
    return b


def table_path(year: int, folder: Path | None = None) -> Path:
    return (Path(folder) if folder is not None else FOLDER) / f"world_display_{int(year)}.json"


def manifest() -> dict:
    try:
        return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


# ------------------------------------------------------------------ the common judgement
def largest_share(shares: dict[str, float]) -> tuple[str | None, str]:
    """The territory with the largest area wins, by any margin; no threshold. A tie for first place
    names nobody (None) and says so, so the caller gives an explicit status instead of guessing."""
    pos = {k: float(v) for k, v in shares.items() if float(v) > 0.0}
    if not pos:
        return None, "no_area"
    ranked = sorted(pos.items(), key=lambda kv: (-kv[1], kv[0]))
    if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
        return None, "tie"
    return ranked[0][0], "largest_area"


# ------------------------------------------------------------------ loading
def load_world_display(layer, year: int, folder: Path | None = None, expected: dict | None = None) -> WorldDisplay:
    """Load and check the year's table for this world layer. expected: the manifest (tests pass their own)."""
    year = int(year)
    path = table_path(year, folder)
    if not path.is_file():
        raise DisplayError(f"not built ({path.name} missing in {path.parent})")
    b = json.loads(path.read_bytes().decode("utf-8"))
    if b.get("schema") != SCHEMA or int(b.get("year", -1)) != year:
        raise DisplayError(f"not a {year} table (schema {b.get('schema')!r}, year {b.get('year')!r})")
    wl = b.get("world_layer", {})
    if wl.get("uid_grid_sha256") != layer.meta.get("uid_grid_sha256") or (
            layer.meta.get("geo_json_sha256") and wl.get("geo_json_sha256") != layer.meta.get("geo_json_sha256")):
        raise DisplayError("made for another world layer")
    if b.get("content_sha256") != content_sha(b):
        raise DisplayError("table content differs from its own hash (damaged or edited)")
    man = manifest() if expected is None else expected
    want = man.get("years", {}).get(str(year), {}).get("content_sha256")
    if not want or want != b["content_sha256"]:
        raise DisplayError("not the approved table (its hash is not the one in data/review/world_display_manifest.json)")
    ents = []
    for e in b.get("entities", []):
        kind = e.get("kind")
        if kind not in ENTITY_KINDS or not e.get("key") or not e.get("name_ko"):
            raise DisplayError(f"entity {e.get('key')!r}: bad kind or empty name")
        if kind == "status":
            if e["key"] not in STATUSES or e["name_ko"] != STATUSES[e["key"]][0]:
                raise DisplayError(f"status {e['key']!r} is not one of the fixed play statuses")
        ents.append(DisplayEntity(str(e["key"]), str(e["name_ko"]), kind, rgba_of(e["color"])))
    if len({e.key for e in ents}) != len(ents):
        raise DisplayError("two entities share a key")
    geo = layer.geo
    pos = {int(u): i for i, u in enumerate(geo.province_uid.tolist())}
    to_land = []
    for u in b.get("land_from_water", []):
        d = pos.get(int(u), -1)
        if d < 0 or int(geo.province_kind[d]) == KIND_CODE["land"]:
            raise DisplayError(f"land_from_water {u}: not a water piece of the layer")
        role = geo.raw["provinces"][d].get("role", "") if geo.raw else ""
        if role != "hist_water":
            raise DisplayError(f"land_from_water {u}: only historical water may be shown as land")
        to_land.append(int(u))
    land = geo.province_kind == KIND_CODE["land"]
    for u in to_land:
        land[pos[u]] = True
    uids, idx = b.get("pieces", {}).get("uids", []), b.get("pieces", {}).get("entity", [])
    if len(uids) != len(idx):
        raise DisplayError("pieces: uid and entity lists differ in length")
    ent_of = np.full(geo.n_provinces, -1, dtype=np.int32)
    for u, k in zip(uids, idx):
        d = pos.get(int(u), -1)
        if d < 0 or not land[d]:
            raise DisplayError(f"piece {u} is not a land piece of the layer this year")
        if ent_of[d] >= 0:
            raise DisplayError(f"piece {u} is listed twice")
        if not 0 <= int(k) < len(ents):
            raise DisplayError(f"piece {u}: entity {k} out of range")
        ent_of[d] = int(k)
    missing = int(np.count_nonzero(land & (ent_of < 0)))
    if missing:
        raise DisplayError(f"{missing} land pieces have no entry (every piece needs a polity or a status)")
    return WorldDisplay(year, tuple(ents), ent_of, tuple(to_land), b)


def try_load_world_display(layer, year: int, folder: Path | None = None, **kw) -> tuple[WorldDisplay | None, str]:
    """Never raises: (display, "") or (None, reason)."""
    try:
        return load_world_display(layer, year, folder, **kw), ""
    except DisplayError as exc:
        return None, str(exc)
    except Exception as exc:  # noqa: BLE001 - unreadable file etc.: reported, the base map is used
        return None, f"{type(exc).__name__}: {exc}"


def layer_for_year(layer, display: WorldDisplay, base_geo):
    """The layer as this year shows it: historical-water pieces the year has as land become land pieces
    of their (land) parent province of the base map. The grid and every uid stay as they are."""
    if not display.land_from_water:
        return layer
    geo = layer.geo
    kind = geo.province_kind.copy()
    pdense = layer.parent_dense.copy()
    d = geo.dense_of(list(display.land_from_water))
    pb = base_geo.dense_of(layer.parent_uid[d])
    if np.any(pb < 0) or np.any(base_geo.province_kind[pb] != KIND_CODE["land"]):
        raise DisplayError("a historical-water piece shown as land has no land parent on the base map")
    kind[d] = KIND_CODE["land"]
    pdense[d] = pb
    return dataclasses_replace(layer, geo=dataclasses_replace(geo, province_kind=kind), parent_dense=pdense)
