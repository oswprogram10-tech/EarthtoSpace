"""ETS-M4-1-ALL-SCENARIO-STATE-BINDINGS-05: the year's states on the map (detail panel only, never simulated).

Five regional teams build one file per year each (assets/maps/history/bindings/<TEAM>/state_binding_<year>.json,
schema "ets_state_binding/1"). Together they put every land piece of the
year's display table into exactly one state or status area, with a permanent region uid:
  - link "game": a play region of the running scenario (opened in the play panel by its code);
  - link "readonly": a historical state, a permanent map reference shown read-only;
  - an area: a status area (local rule, separate administration, neutral, unexplored, disputed, antarctic).
The game checks the approved content hash of each team file per year in
data/review/sb05_bindings_manifest.json. A year without an approved entry has no bindings (the map then only
names the display polity, as before). Nothing here is written into saves.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from game.geo.schema import KIND_CODE

SCHEMA = "ets_state_binding/1"
TEAMS = ("EUR", "ASI", "AFR", "SAM", "NAO")
ROOT = Path(__file__).resolve().parents[2]
from game.geo.map_data import LOCAL_DIRS, data_dir  # noqa: E402

FOLDER = data_dir("bindings")  # what the game reads (shipped assets unless EARTHTOSPACE_MAP_DATA=local)
LOCAL_FOLDER = LOCAL_DIRS["bindings"]  # where the regional team builders write
MANIFEST_PATH = ROOT / "data" / "review" / "sb05_bindings_manifest.json"
BUILD_HINT = "python tools/check_public_maps.py"


# Display polities that are colonies of one crown and so not a border between them (SB-REVIEW-FIX-06)
SAME_SOVEREIGN = {1836: {"NETHERLANDS_ANTILLES": "NETHERLANDS"}}


def group_kinds(year: int, states) -> dict[str, str]:
    """{group: kind} for the year's grouped states (see BoundState.group_kind)."""
    sov = SAME_SOVEREIGN.get(year, {})
    game_codes = {s.code for s in states if s.link == "game"}
    members: dict[str, list] = {}
    for s in states:
        if s.group and s.link != "game":
            members.setdefault(s.group, []).append(s)
    out = {}
    for g, ms in members.items():
        owners = {sov.get(m.entity_key, m.entity_key) for m in ms}
        if len(owners) > 1:
            out[g] = "split"
        elif g in game_codes:
            out[g] = "outside_game"
        elif len(ms) > 1:
            out[g] = "same_admin"
        else:
            out[g] = ""
    return out


class BindingsError(Exception):
    """The year's state bindings are missing, damaged, unapproved or made for another table."""


@dataclass(frozen=True)
class BoundState:
    region_uid: int
    code: str
    name: str
    entity_key: str
    kind: str  # "state" or "area"
    link: str  # "game", "readonly" or "" (area)
    group: str
    team: str
    pieces: int
    area_km2: float
    # SB-REVIEW-FIX-06: what the group means (computed by the loader, never from a team's wording):
    #   "split"        parts of one old unit under different sovereigns (a border runs through it)
    #   "same_admin"   separate parts under one sovereign's single administrative unit (e.g. island dependencies)
    #   "outside_game" the part of a play state's old unit that the play state does not cover
    #   ""             no group
    group_kind: str = ""


@dataclass
class YearBindings:
    year: int
    states: tuple[BoundState, ...]
    state_of_dense: np.ndarray  # int32 per shown province: index into states, -1 = none (water)
    meta: dict

    def state_at(self, dense: int) -> BoundState | None:
        if not 0 <= dense < self.state_of_dense.shape[0]:
            return None
        i = int(self.state_of_dense[dense])
        return self.states[i] if i >= 0 else None

    def by_uid(self, region_uid: int) -> BoundState | None:
        for s in self.states:
            if s.region_uid == int(region_uid):
                return s
        return None


def content_sha(doc: dict) -> str:
    d = {k: v for k, v in doc.items() if k != "content_sha256"}
    return hashlib.sha256(json.dumps(d, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def manifest() -> dict:
    try:
        return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def approved_years(expected: dict | None = None) -> set[int]:
    m = manifest() if expected is None else expected
    return {int(y) for y in m.get("years", {})}


def load_year_bindings(layer, display, year: int, folder: Path | None = None, expected: dict | None = None,
                       game_codes: dict[str, int] | None = None, reserved_uids: set[int] | None = None) -> YearBindings:
    """Load and check the five team files of a year against the shown layer and the year's display table.
    game_codes: play region code -> uid of the running game (links must name one of them)."""
    folder = FOLDER if folder is None else Path(folder)
    man = (manifest() if expected is None else expected).get("years", {}).get(str(year))
    if not man:
        raise BindingsError(f"{year}: no approved state bindings")
    geo = layer.geo
    n = geo.n_provinces
    pos = {int(u): i for i, u in enumerate(geo.province_uid.tolist())}
    area = np.zeros(n)
    for i, p in enumerate(geo.raw.get("provinces", [])):
        area[i] = float(p.get("area_km2", 0.0))
    disp_sha = display.meta.get("content_sha256")
    of = np.full(n, -1, dtype=np.int32)
    states: list[BoundState] = []
    uids: dict[int, str] = {}
    for team in TEAMS:
        p = folder / team / f"state_binding_{year}.json"
        if not p.is_file():
            raise BindingsError(f"{year} {team}: not built ({p})")
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise BindingsError(f"{year} {team}: unreadable ({exc})") from exc
        if doc.get("schema") != SCHEMA or doc.get("year") != year or doc.get("team") != team:
            raise BindingsError(f"{year} {team}: wrong schema/year/team")
        sha = content_sha(doc)
        if doc.get("content_sha256") != sha:
            raise BindingsError(f"{year} {team}: damaged or edited (content hash)")
        if man.get(team) != sha:
            raise BindingsError(f"{year} {team}: not the approved file")
        if doc.get("display_content_sha256") != disp_sha:
            raise BindingsError(f"{year} {team}: made for another display table")
        wl = doc.get("world_layer") or {}
        if wl.get("uid_grid_sha256") != layer.meta.get("uid_grid_sha256"):
            raise BindingsError(f"{year} {team}: made for another world layer")
        for kind, rows in (("state", doc.get("states", [])), ("area", doc.get("areas", []))):
            for r in rows:
                code, uid = str(r.get("code", "")), int(r.get("region_uid", -1))
                name = str(r.get("name_ko", "")).strip()
                if not code or uid <= 0 or not name:
                    raise BindingsError(f"{year} {team}: {kind} without code, uid or name")
                if uid in uids:
                    raise BindingsError(f"{year}: region uid {uid} used by {uids[uid]} and {code}")
                uids[uid] = code
                link = str(r.get("link", "")) if kind == "state" else ""
                if kind == "state" and link not in ("game", "readonly"):
                    raise BindingsError(f"{year} {code}: link must be game or readonly")
                if link == "game" and game_codes is not None and game_codes.get(code) != uid:
                    raise BindingsError(f"{year} {code}: linked to a play region the running game does not have")
                if link != "game" and reserved_uids and uid in reserved_uids:
                    raise BindingsError(f"{year} {code}: uid {uid} collides with a game or read-only state")
                idx = len(states)
                ds = [pos.get(int(u), -1) for u in r.get("piece_uids", [])]
                if not ds or min(ds) < 0:
                    raise BindingsError(f"{year} {code}: a piece is not on the shown map")
                for d in ds:
                    if int(geo.province_kind[d]) != KIND_CODE["land"]:
                        raise BindingsError(f"{year} {code}: piece {int(geo.province_uid[d])} is not land")
                    if of[d] >= 0:
                        raise BindingsError(f"{year}: piece {int(geo.province_uid[d])} in two states")
                    of[d] = idx
                states.append(BoundState(uid, code, name, str(r.get("entity_key", "")), kind, link,
                                         str(r.get("group", "") or ""), team, len(ds), float(area[ds].sum())))
    land = geo.province_kind == KIND_CODE["land"]
    gap = int(np.count_nonzero(land & (of < 0)))
    if gap:
        raise BindingsError(f"{year}: {gap} land pieces have no state or area")
    kinds = group_kinds(year, states)
    states = [replace(s, group_kind=kinds.get(s.group, "")) if s.group else s for s in states]
    return YearBindings(year, tuple(states), of, {"teams": dict(man), "states": len(states)})


def try_load_year_bindings(layer, display, year: int, **kw) -> tuple[YearBindings | None, str]:
    """Never raises: (bindings, "") or (None, reason). A year without approved bindings gives (None, "")."""
    try:
        if year not in approved_years(kw.get("expected")):
            return None, ""
        return load_year_bindings(layer, display, year, **kw), ""
    except BindingsError as exc:
        return None, str(exc)
    except Exception as exc:  # noqa: BLE001 - a damaged file must never stop the game
        return None, f"{type(exc).__name__}: {exc}"
