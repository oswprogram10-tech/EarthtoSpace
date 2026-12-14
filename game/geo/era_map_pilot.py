"""ETS-P0-MAP-PILOT-01: read-only era map layer pilot (1836, R03 Rhineland-Palatinate sample).

The pilot file records, per existing province_uid, which 1836 polities are present and keeps legal
attribution, effective control and claims as separate fields (UNKNOWN when no evidence).
It is a layer beside the map geometry and the scenario's play regions:

- it never creates coordinates, province UIDs, region UIDs, edges or SimState data;
- it is not imported by the engine, the scenario loader or persistence (no gameplay, save or hash effect);
- ``load_map_pilot`` only validates the file against the real map and the real 1836 scenario, and
  ``activation_verdict`` explains why the pilot cannot be applied.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

SCHEMA = "ets.era_map_pilot.v1"
STATUS_INACTIVE = "inactive"
ATTRIBUTION_VALUES = frozenset({"UNKNOWN", "UNKNOWN_MIXED"})
GEOMETRY_VALUES = frozenset({"NONE"})
# A pilot row must not carry coordinates or geometry of its own (R02/R03: reuse existing UIDs only).
FORBIDDEN_KEYS = frozenset({"lat", "lon", "latitude", "longitude", "coords", "coordinates", "polygon",
                            "polygons", "rings", "geometry_points", "bbox", "pixels"})


class MapPilotError(ValueError):
    """The pilot file does not match the map, the scenario or the pilot contract."""


@dataclass(frozen=True)
class PilotProvince:
    uid: int
    code: str
    name: str
    play_region_1836: str | None
    present_entities: tuple[str, ...]
    presence_complete: bool
    legal_attribution: str
    effective_control: str
    claims: str


@dataclass(frozen=True)
class PilotUnit:
    id: str
    entity: str
    host_uids: tuple[int, ...]
    geometry: str


@dataclass(frozen=True)
class MapPilot:
    task_id: str
    status: str
    reference_date: str
    provinces: tuple[PilotProvince, ...]
    units: tuple[PilotUnit, ...]
    entity_ids: tuple[str, ...]
    source_ids: tuple[str, ...]
    missing_data_ids: tuple[str, ...]


def _scan_forbidden(node, path: str = "$") -> None:
    if isinstance(node, dict):
        for k in sorted(node):
            if k in FORBIDDEN_KEYS:
                raise MapPilotError(f"{path}.{k}: coordinates/geometry are not allowed in the pilot layer")
            _scan_forbidden(node[k], f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            _scan_forbidden(v, f"{path}[{i}]")


def _scenario_region_of_uid(scenario: dict) -> tuple[str, dict[int, str]]:
    geo_block = scenario.get("geography") or {}
    out: dict[int, str] = {}
    for code in sorted(geo_block.get("region_provinces") or {}):
        for uid in geo_block["region_provinces"][code]:
            out[int(uid)] = code
    return str(geo_block.get("map_id", "")), out


def load_map_pilot(path: Path | str, geo, scenario: dict) -> MapPilot:
    """Validate the pilot file against ``geo`` (GeoData of the base map) and the 1836 ``scenario`` dict."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if raw.get("schema") != SCHEMA:
        raise MapPilotError(f"schema {raw.get('schema')!r} != {SCHEMA!r}")
    if raw.get("status") != STATUS_INACTIVE:
        raise MapPilotError(f"status {raw.get('status')!r}: this pilot may only be recorded as inactive")
    _scan_forbidden(raw)
    policy = raw.get("policy") or {}
    for flag in ("new_coordinates", "new_uids", "changes_play_regions", "changes_ownership",
                 "changes_markets_population_saves"):
        if policy.get(flag) is not False:
            raise MapPilotError(f"policy.{flag} must be false")

    map_id, region_of = _scenario_region_of_uid(scenario)
    if raw.get("map_id") != geo.map_id or map_id != geo.map_id:
        raise MapPilotError(f"map_id mismatch: pilot {raw.get('map_id')!r}, scenario {map_id!r}, map {geo.map_id!r}")
    if int(scenario.get("start_year", 0)) != 1836:
        raise MapPilotError("the pilot applies to the 1836 scenario only")

    source_ids = [s["id"] for s in raw.get("sources", [])]
    entity_ids = [e["id"] for e in raw.get("entities", [])]
    for label, ids in (("source", source_ids), ("entity", entity_ids)):
        if len(set(ids)) != len(ids):
            raise MapPilotError(f"duplicate {label} id")
    for e in raw.get("entities", []):
        bad = sorted(set(e.get("evidence", [])) - set(source_ids))
        if not e.get("evidence") or bad:
            raise MapPilotError(f"entity {e['id']}: missing or unknown evidence {bad}")

    raw_rows = geo.raw.get("provinces", []) if geo.raw else []
    provinces: list[PilotProvince] = []
    seen: set[int] = set()
    for row in raw.get("provinces", []):
        uid = int(row["uid"])
        if uid in seen:
            raise MapPilotError(f"province {uid} listed twice")
        seen.add(uid)
        dense = int(geo.dense_of([uid])[0])
        if dense < 0:
            raise MapPilotError(f"province {uid} is not on map {geo.map_id}")
        if int(geo.province_kind[dense]) != 0:
            raise MapPilotError(f"province {uid} is not a land province")
        mrow = raw_rows[dense]
        if mrow.get("code") != row["code"] or mrow.get("name") != row["name"]:
            raise MapPilotError(f"province {uid}: code/name {row['code']}/{row['name']} != map {mrow.get('code')}/{mrow.get('name')}")
        actual = region_of.get(uid)
        if actual != row.get("play_region_1836"):
            raise MapPilotError(f"province {uid}: recorded play region {row.get('play_region_1836')!r} != scenario {actual!r}")
        ents = tuple(row.get("present_entities", []))
        if not ents or set(ents) - set(entity_ids):
            raise MapPilotError(f"province {uid}: missing or unknown present_entities")
        for field in ("legal_attribution", "effective_control", "claims"):
            if row.get(field) not in ATTRIBUTION_VALUES:
                raise MapPilotError(f"province {uid}: {field}={row.get(field)!r} (only {sorted(ATTRIBUTION_VALUES)} without evidence)")
        provinces.append(PilotProvince(uid, row["code"], row["name"], actual, ents, bool(row.get("presence_complete")),
                                       row["legal_attribution"], row["effective_control"], row["claims"]))

    units: list[PilotUnit] = []
    for u in raw.get("r03_a_units", []):
        hosts = tuple(int(x) for x in u.get("host_uids", []))
        if not hosts or any(int(geo.dense_of([h])[0]) < 0 for h in hosts):
            raise MapPilotError(f"unit {u['id']}: host_uids {hosts} not on the map")
        if u.get("entity") not in entity_ids:
            raise MapPilotError(f"unit {u['id']}: unknown entity {u.get('entity')!r}")
        if u.get("geometry") not in GEOMETRY_VALUES:
            raise MapPilotError(f"unit {u['id']}: geometry must be NONE (no new shapes in this pilot)")
        units.append(PilotUnit(u["id"], u["entity"], hosts, u["geometry"]))
    if len({u.id for u in units}) != len(units):
        raise MapPilotError("duplicate R03 unit id")

    return MapPilot(raw["task_id"], raw["status"], raw["reference_date"], tuple(provinces), tuple(units),
                    tuple(entity_ids), tuple(source_ids), tuple(m["id"] for m in raw.get("missing_data", [])))


def activation_verdict(pilot: MapPilot) -> tuple[bool, list[str]]:
    """Whether the pilot could be applied to the 1836 scenario, with the reasons it cannot (Korean)."""
    reasons: list[str] = []
    if pilot.status != STATUS_INACTIVE:
        reasons.append(f"알 수 없는 상태 {pilot.status}")
    for p in pilot.provinces:
        if p.legal_attribution != "KNOWN":
            reasons.append(f"UID {p.uid}({p.name}): 1836 법적 귀속 근거 없음({p.legal_attribution})")
    for u in pilot.units:
        if u.geometry == "NONE":
            reasons.append(f"{u.id}: 기존 도형 없음(호스트 UID {', '.join(map(str, u.host_uids))})")
    return (not reasons), reasons
