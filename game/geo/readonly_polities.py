"""ETS-M4-1-JOSEON-BIND-01: read-only countries and states on the 1836 world layer.

A read-only polity (Joseon's eight provinces first) is drawn and named on the map and opens its state's
detail panel through permanent ids, but it is not part of the simulation: no population, industry,
treasury, buildings or AI, and nothing of it is written into saves.
The approved names, IDs and piece memberships are bundled in the world layer's
readonly_binding_1836.json and are validated at load time.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from dataclasses import replace as dataclasses_replace
from pathlib import Path

import numpy as np

from game.geo.schema import KIND_CODE

BINDING_SCHEMA = "ets_1836_readonly_binding/1"
BINDING_FILE = "readonly_binding_1836.json"
READONLY_COUNTRY_UID0 = 1 << 40
BUILD_HINT = "python tools/check_public_maps.py"


class BindingError(Exception):
    """The read-only binding is missing, damaged or made for another layer."""


@dataclass(frozen=True)
class ReadonlyCountry:
    country_uid: int
    tag: str
    name: str
    rgba: tuple[float, float, float, float]


@dataclass(frozen=True)
class ReadonlyState:
    region_uid: int
    code: str
    name: str
    country: int  # index into ReadonlyBinding.countries
    pieces: int
    cells: int
    area_km2: float


@dataclass
class ReadonlyBinding:
    countries: tuple[ReadonlyCountry, ...]
    states: tuple[ReadonlyState, ...]
    state_of_dense: np.ndarray  # int32 per world-layer province: index into states, -1 = none
    capital_dense: dict[int, int]  # country index -> world-layer dense index of the capital piece
    meta: dict
    # single-cell game assignments: (row, col, dense shown/picked there, state index); the id grid is unchanged
    cells: tuple[tuple[int, int, int, int], ...] = ()

    def state_by_uid(self, region_uid: int) -> ReadonlyState | None:
        return next((s for s in self.states if s.region_uid == int(region_uid)), None)

    def state_index_by_uid(self, region_uid: int) -> int:
        return next((i for i, s in enumerate(self.states) if s.region_uid == int(region_uid)), -1)


def _rgba(hex_str: str) -> tuple[float, float, float, float]:
    s = str(hex_str).lstrip("#")
    if len(s) != 6:
        raise BindingError(f"bad colour {hex_str!r}")
    return (int(s[0:2], 16) / 255.0, int(s[2:4], 16) / 255.0, int(s[4:6], 16) / 255.0, 1.0)


def load_readonly_binding(layer, folder: Path | None = None, game_region_uids: set[int] | None = None,
                          game_bound_base_uids: set[int] | None = None) -> ReadonlyBinding:
    """Load and check the binding for this world layer. game_region_uids: the running game's state uids
    (no read-only state may share one); game_bound_base_uids: base provinces of game states (a read-only
    piece may never sit on one)."""
    folder = Path(folder) if folder is not None else layer.folder
    if folder is None:
        raise BindingError("the world layer has no folder")
    path = folder / BINDING_FILE
    if not path.is_file():
        raise BindingError(f"not built ({BINDING_FILE} missing in {folder})")
    raw_bytes = path.read_bytes()
    b = json.loads(raw_bytes.decode("utf-8"))
    if b.get("schema") != BINDING_SCHEMA:
        raise BindingError(f"unknown binding schema {b.get('schema')!r}")
    wl = b.get("world_layer", {})
    if wl.get("uid_grid_sha256") != layer.meta.get("uid_grid_sha256") or (
            layer.meta.get("geo_json_sha256") and wl.get("geo_json_sha256") != layer.meta.get("geo_json_sha256")):
        raise BindingError("made for another 1836 world layer")
    if b.get("content_sha256") != _content_sha(b):
        raise BindingError("binding content differs from its own hash (damaged or edited)")
    countries, cidx = [], {}
    for c in b.get("countries", []):
        uid = int(c["country_uid"])
        if uid < READONLY_COUNTRY_UID0 or uid in cidx:
            raise BindingError(f"country uid {uid} is not a unique read-only uid")
        cidx[uid] = len(countries)
        countries.append(ReadonlyCountry(uid, str(c["tag"]), str(c["name_ko"]), _rgba(c["color"])))
    geo = layer.geo
    pos = {int(u): i for i, u in enumerate(geo.province_uid.tolist())}
    state_of = np.full(geo.n_provinces, -1, dtype=np.int32)
    states, seen_uid = [], set()
    game_region_uids = game_region_uids or set()
    for k, s in enumerate(b.get("states", [])):
        ru = int(s["region_uid"])
        if ru in seen_uid or ru in game_region_uids or ru <= 0:
            raise BindingError(f"state {s.get('code')}: region uid {ru} is not unique")
        seen_uid.add(ru)
        if int(s["country_uid"]) not in cidx:
            raise BindingError(f"state {s.get('code')}: unknown country")
        dens = []
        for u in s["piece_uids"]:
            d = pos.get(int(u), -1)
            if d < 0 or int(geo.province_kind[d]) != KIND_CODE["land"]:
                raise BindingError(f"state {s.get('code')}: piece {u} is not a land province of the layer")
            if state_of[d] >= 0:
                raise BindingError(f"piece {u} belongs to two read-only states")
            if game_bound_base_uids and int(layer.parent_uid[d]) in game_bound_base_uids:
                raise BindingError(f"piece {u} sits on a province of a game state")
            state_of[d] = k
            dens.append(d)
        if not dens:
            raise BindingError(f"state {s.get('code')} has no piece")
        dens = np.asarray(dens)
        states.append(ReadonlyState(ru, str(s["code"]), str(s["name_ko"]), cidx[int(s["country_uid"])], len(dens),
                                    int(s.get("cells", 0)), float(geo.province_area_km2[dens].sum())))
    cells, extra_area = [], {}
    h, w = layer.uid_map.shape
    for ca in b.get("cell_assignments", []):
        r_, c_ = int(ca["row"]), int(ca["col"])
        if not (0 <= r_ < h and 0 <= c_ < w) or int(layer.uid_map[r_, c_]) != int(ca["layer_uid"]):
            raise BindingError(f"cell assignment {ca.get('id')}: the cell does not hold uid {ca.get('layer_uid')}")
        own = pos.get(int(ca["layer_uid"]), -1)
        if own < 0 or int(geo.province_kind[own]) != KIND_CODE["land"] or state_of[own] >= 0:
            raise BindingError(f"cell assignment {ca.get('id')}: the cell's piece is not free land")
        if game_bound_base_uids and int(layer.parent_uid[own]) in game_bound_base_uids:
            raise BindingError(f"cell assignment {ca.get('id')}: on a province of a game state")
        k = next((i for i, s in enumerate(states) if s.region_uid == int(ca["region_uid"])), -1)
        disp = pos.get(int(ca["display_as_piece"]), -1)
        if k < 0 or disp < 0 or state_of[disp] != k or states[k].code != ca.get("state_code"):
            raise BindingError(f"cell assignment {ca.get('id')}: display piece is not in its state")
        touch = {int(layer.uid_map[min(max(r_ + dy, 0), h - 1), (c_ + dx) % w]) for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1))}
        if int(ca["display_as_piece"]) not in touch:
            raise BindingError(f"cell assignment {ca.get('id')}: display piece does not touch the cell")
        cells.append((r_, c_, disp, k))
        lat_t, lat_b = np.radians(90.0 - r_ * 180.0 / h), np.radians(90.0 - (r_ + 1) * 180.0 / h)
        extra_area[k] = extra_area.get(k, 0.0) + 6371.0088 ** 2 * np.radians(360.0 / w) * (np.sin(lat_t) - np.sin(lat_b))
    if len({(r, c) for r, c, _d, _k in cells}) != len(cells):
        raise BindingError("a cell is assigned twice")
    states = [dataclasses_replace(s, cells=s.cells + sum(1 for *_x, k in cells if k == i),
                                  area_km2=s.area_km2 + extra_area.get(i, 0.0)) for i, s in enumerate(states)]
    caps = {}
    for cu, pu in b.get("capitals", {}).items():
        d = pos.get(int(pu), -1)
        if int(cu) not in cidx or d < 0 or state_of[d] < 0 or states[state_of[d]].country != cidx[int(cu)]:
            raise BindingError(f"capital piece {pu} is not in a state of country {cu}")
        caps[cidx[int(cu)]] = d
    return ReadonlyBinding(tuple(countries), tuple(states), state_of, caps, b, tuple(cells))


def try_load_readonly_binding(layer, folder: Path | None = None, **kw) -> tuple[ReadonlyBinding | None, str]:
    """Never raises: (binding, "") or (None, reason)."""
    try:
        return load_readonly_binding(layer, folder, **kw), ""
    except BindingError as exc:
        return None, str(exc)
    except Exception as exc:  # noqa: BLE001 - unreadable file etc.: reported, the polities stay unbound
        return None, f"{type(exc).__name__}: {exc}"


def _content_sha(b: dict) -> str:
    body = {k: v for k, v in b.items() if k != "content_sha256"}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def seal(b: dict) -> dict:
    """Set the binding's own content hash (used by the builder and test fixtures)."""
    b["content_sha256"] = _content_sha(b)
    return b
