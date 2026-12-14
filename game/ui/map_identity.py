"""ETS-M4-SPLIT-STATE-01-FIX-01: which registered map a running or loaded game is drawn on.

A save carries its province tables and their fingerprint (``geo_static_hash``, checked by
load_simulation). The UI must draw, pick and inspect that same map. This module matches the save's map
id + recomputed fingerprint against the map assets registered here, and nowhere else:

- the official earth map (assets/maps/earth) — always;
- the ETS-M4-SPLIT-STATE-01 synthetic fixture map — only while ETS_SPLIT_STATE_CANDIDATE=1.

The folders are fixed in code (relative to the repository). A save's file name or any path stored in a
save is never used to open a map asset. A game without provinces (1957, 2035) is kind "none".
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
OFFICIAL_EARTH_DIR = REPO_ROOT / "assets" / "maps" / "earth"

KIND_NONE = "none"
KIND_OFFICIAL = "official"
KIND_FIXTURE = "fixture"


class MapIdentityError(ValueError):
    """The game's map is not one of the registered assets (Korean message for the player)."""


@dataclass(frozen=True)
class MapIdentity:
    kind: str
    map_id: str
    static_hash: str
    geo_dir: Path | None
    start_year: int

    @property
    def map_key(self) -> tuple[str, str]:
        """What the globe draws and picks on: the same key means the same shapes, uids and picking table."""
        return self.kind, self.static_hash


_ASSET_HASH: dict[Path, tuple[str, str]] = {}


def _asset_identity(geo_dir: Path) -> tuple[str, str]:
    """(map_id, static fingerprint) of a registered asset, computed like bind_scenario_geography does."""
    if geo_dir not in _ASSET_HASH:
        from game.geo.regions import static_geo_hash
        from game.geo.schema import load_geo

        g = load_geo(geo_dir, check_pixels=False)[0]
        ns = SimpleNamespace(
            geo_map_id=g.map_id, state_codes=list(g.state_codes),
            province_uid=g.province_uid.astype(np.int32), province_kind=g.province_kind.astype(np.int8),
            province_state_idx=g.province_state_idx.astype(np.int32),
            province_area_km2=g.province_area_km2.astype(np.float64),
            province_latlon=g.province_latlon.astype(np.float32),
        )
        _ASSET_HASH[geo_dir] = (g.map_id, static_geo_hash(ns))
    return _ASSET_HASH[geo_dir]


def registered_maps() -> list[tuple[str, Path]]:
    from game.ui import split_state_candidate as ssc

    maps = [(KIND_OFFICIAL, OFFICIAL_EARTH_DIR)]
    if ssc.enabled():
        maps.append((KIND_FIXTURE, REPO_ROOT / ssc.FIXTURE_DIR / "geo"))
    return maps


def identify_state(state) -> MapIdentity:
    """The registered map of ``state`` (a SimState), or MapIdentityError. Reads nothing named by the save."""
    from game.geo.regions import static_geo_hash

    year = int(getattr(state, "start_year", 0))
    if int(state.province_uid.shape[0]) == 0:
        if state.geo_map_id or state.state_codes or state.geo_static_hash:
            raise MapIdentityError("지도 정보는 있는데 프로빈스 자료가 없습니다")
        return MapIdentity(KIND_NONE, "", "", None, year)
    actual = static_geo_hash(state)
    if actual != state.geo_static_hash:
        raise MapIdentityError("지도 자료가 지문과 다릅니다(손상되었거나 다른 지도의 자료입니다)")
    for kind, geo_dir in registered_maps():
        try:
            map_id, expected = _asset_identity(geo_dir)
        except Exception:  # a broken registered asset never matches
            continue
        if state.geo_map_id == map_id and actual == expected:
            return MapIdentity(kind, map_id, actual, geo_dir, year)
    from game.ui import split_state_candidate as ssc

    if str(state.geo_map_id).startswith("synthetic_") and not ssc.enabled():
        raise MapIdentityError("합성 후보 지도의 게임입니다. 후보 스위치(ETS_SPLIT_STATE_CANDIDATE=1)가 꺼져 있어 열지 않습니다")
    raise MapIdentityError(f"등록되지 않은 지도('{state.geo_map_id}')의 게임이라 화면에 그릴 수 없어 열지 않습니다")


def drawn_map_key(identity: MapIdentity | None) -> tuple[str, str] | None:
    """The map the globe actually draws for a game: a map-less game shows the plain official earth map,
    so its globe is the official one (the globe is kept; only names / markers / view follow the game)."""
    if identity is None:
        return None
    if identity.kind == KIND_NONE:
        return KIND_OFFICIAL, _asset_identity(OFFICIAL_EARTH_DIR)[1]
    return identity.map_key
