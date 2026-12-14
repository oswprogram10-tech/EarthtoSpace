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
STATUS_FIXTURE = "fixture"  # ETS-M4-SPLIT-STATE-01: synthetic map + synthetic sources only
# Attribution of one existing province shape (legal attribution / effective control / claims):
#   UNKNOWN        no evidence
#   UNKNOWN_MIXED  the shape holds territory of several polities: never given whole to one country
#                  (recorded as a candidate for a later, selective split)
#   DISPUTED       competing claimants recorded, none confirmed (needs "claimants")
#   COUNTRY        evidence-backed and the existing shape already follows the historical boundary
#                  (legal_attribution only; needs "attributed_country", "attribution_evidence" and
#                  "shape_matches_boundary": true)
ATTRIBUTION_VALUES = frozenset({"UNKNOWN", "UNKNOWN_MIXED", "DISPUTED", "COUNTRY"})
CONTROL_VALUES = frozenset({"UNKNOWN", "UNKNOWN_MIXED", "DISPUTED"})
GEOMETRY_VALUES = frozenset({"NONE"})
SYNTHETIC_SOURCE_CLASS = "SYNTHETIC"
# A pilot row must not carry coordinates or geometry of its own (R02/R03: reuse existing UIDs only).
FORBIDDEN_KEYS = frozenset({"lat", "lon", "latitude", "longitude", "coords", "coordinates", "polygon",
                            "polygons", "rings", "geometry_points", "bbox", "pixels"})

# Data problems a layer may contain; inspect_layer reports them, load_map_pilot refuses them.
ISSUE_DUPLICATE = "DUPLICATE_RECORD"
ISSUE_PLAY_REGION = "PLAY_REGION_MISMATCH"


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
    attributed_country: str | None = None
    claimants: tuple[str, ...] = ()
    note_ko: str = ""


@dataclass(frozen=True)
class PilotUnit:
    id: str
    entity: str
    host_uids: tuple[int, ...]
    geometry: str


@dataclass(frozen=True)
class LayerIssue:
    code: str
    uid: int
    detail: str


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
    issues: tuple[LayerIssue, ...] = ()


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


def _scenario_region_of_dense(scenario: dict, geo) -> dict[int, str]:
    """uid -> region code, from region_provinces and whole-state region_states (as the binder reads them)."""
    _map_id, out = _scenario_region_of_uid(scenario)
    states = (scenario.get("geography") or {}).get("region_states") or {}
    if states:
        idx = {c: i for i, c in enumerate(geo.state_codes)}
        for code in sorted(states):
            for sc in states[code]:
                if sc in idx:
                    for d in [int(x) for x in (geo.province_state_idx == idx[sc]).nonzero()[0]]:
                        out[int(geo.province_uid[d])] = code
    return out


def _attribution(row: dict, uid: int, country_codes: set[str], source_ids: set[str]) -> tuple[str | None, tuple[str, ...]]:
    for field in ("legal_attribution", "effective_control", "claims"):
        allowed = ATTRIBUTION_VALUES if field == "legal_attribution" else CONTROL_VALUES
        if row.get(field) not in allowed:
            raise MapPilotError(f"province {uid}: {field}={row.get(field)!r} (allowed {sorted(allowed)}; COUNTRY needs evidence)")
    la = row["legal_attribution"]
    claimants = tuple(row.get("claimants", []))
    if la == "DISPUTED" or "DISPUTED" in (row["effective_control"], row["claims"]):
        if len(set(claimants)) < 2 or set(claimants) - country_codes:
            raise MapPilotError(f"province {uid}: DISPUTED needs at least two known claimants, got {claimants}")
    elif claimants:
        raise MapPilotError(f"province {uid}: claimants given without DISPUTED")
    if la != "COUNTRY":
        if row.get("attributed_country") is not None:
            raise MapPilotError(f"province {uid}: attributed_country needs legal_attribution COUNTRY")
        return None, claimants
    country = row.get("attributed_country")
    ev = row.get("attribution_evidence") or []
    if row.get("shape_matches_boundary") is not True:
        raise MapPilotError(f"province {uid}: legal_attribution COUNTRY needs shape_matches_boundary true "
                            "(a shape holding several polities stays UNKNOWN_MIXED)")
    if country not in country_codes:
        raise MapPilotError(f"province {uid}: attributed_country {country!r} is not a scenario country")
    if not ev or set(ev) - source_ids:
        raise MapPilotError(f"province {uid}: legal_attribution COUNTRY needs known attribution_evidence")
    if row.get("present_entities") and len(row["present_entities"]) != 1:
        raise MapPilotError(f"province {uid}: legal_attribution COUNTRY with several present entities")
    return str(country), claimants


def inspect_layer(path: Path | str, geo, scenario: dict) -> MapPilot:
    """Parse and validate a layer file against ``geo`` and ``scenario``.

    Contract breaks (schema, coordinates, unknown uids/entities/sources, attribution rules) raise
    MapPilotError. Data problems that a reviewer must see (the same uid recorded twice, a recorded play
    region that differs from the scenario) are returned in ``issues`` instead; the first record wins."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if raw.get("schema") != SCHEMA:
        raise MapPilotError(f"schema {raw.get('schema')!r} != {SCHEMA!r}")
    status = raw.get("status")
    if status not in (STATUS_INACTIVE, STATUS_FIXTURE):
        raise MapPilotError(f"status {status!r}: this layer may only be recorded as inactive (or fixture on a synthetic map)")
    _scan_forbidden(raw)
    policy = raw.get("policy") or {}
    for flag in ("new_coordinates", "new_uids", "changes_play_regions", "changes_ownership",
                 "changes_markets_population_saves"):
        if policy.get(flag) is not False:
            raise MapPilotError(f"policy.{flag} must be false")

    map_id, _ = _scenario_region_of_uid(scenario)
    if raw.get("map_id") != geo.map_id or map_id != geo.map_id:
        raise MapPilotError(f"map_id mismatch: pilot {raw.get('map_id')!r}, scenario {map_id!r}, map {geo.map_id!r}")
    want_year = int(raw.get("scenario_start_year", 1836))
    if int(scenario.get("start_year", 0)) != want_year:
        raise MapPilotError(f"the layer applies to the {want_year} scenario only")
    synthetic_map = str(geo.map_id).startswith("synthetic_")
    sources = raw.get("sources", [])
    synthetic_src = [s["id"] for s in sources if s.get("class") == SYNTHETIC_SOURCE_CLASS]
    if status == STATUS_FIXTURE and (not synthetic_map or len(synthetic_src) != len(sources)):
        raise MapPilotError("a fixture layer needs a synthetic map and synthetic sources only")
    if status != STATUS_FIXTURE and (synthetic_map or synthetic_src):
        raise MapPilotError("synthetic maps or sources are only allowed in a fixture layer")

    source_ids = [s["id"] for s in sources]
    entity_ids = [e["id"] for e in raw.get("entities", [])]
    for label, ids in (("source", source_ids), ("entity", entity_ids)):
        if len(set(ids)) != len(ids):
            raise MapPilotError(f"duplicate {label} id")
    for e in raw.get("entities", []):
        bad = sorted(set(e.get("evidence", [])) - set(source_ids))
        if not e.get("evidence") or bad:
            raise MapPilotError(f"entity {e['id']}: missing or unknown evidence {bad}")
    country_codes = {str(c.get("code")) for c in scenario.get("countries", [])}

    region_of = _scenario_region_of_dense(scenario, geo)
    raw_rows = geo.raw.get("provinces", []) if geo.raw else []
    provinces: list[PilotProvince] = []
    issues: list[LayerIssue] = []
    seen: set[int] = set()
    for row in raw.get("provinces", []):
        uid = int(row["uid"])
        dense = int(geo.dense_of([uid])[0])
        if dense < 0:
            raise MapPilotError(f"province {uid} is not on map {geo.map_id}")
        if int(geo.province_kind[dense]) != 0:
            raise MapPilotError(f"province {uid} is not a land province")
        mrow = raw_rows[dense]
        if mrow.get("code") != row["code"] or mrow.get("name") != row["name"]:
            raise MapPilotError(f"province {uid}: code/name {row['code']}/{row['name']} != map {mrow.get('code')}/{mrow.get('name')}")
        ents = tuple(row.get("present_entities", []))
        if not ents or set(ents) - set(entity_ids):
            raise MapPilotError(f"province {uid}: missing or unknown present_entities")
        country, claimants = _attribution(row, uid, country_codes, set(source_ids))
        if uid in seen:
            issues.append(LayerIssue(ISSUE_DUPLICATE, uid, f"province {uid} listed twice; first record kept"))
            continue
        seen.add(uid)
        recorded = row.get("play_region", row.get("play_region_1836"))
        actual = region_of.get(uid)
        if actual != recorded:
            issues.append(LayerIssue(ISSUE_PLAY_REGION, uid, f"province {uid}: recorded play region {recorded!r} != scenario {actual!r}"))
        provinces.append(PilotProvince(uid, row["code"], row["name"], actual, ents, bool(row.get("presence_complete")),
                                       row["legal_attribution"], row["effective_control"], row["claims"],
                                       country, claimants, str(row.get("note_ko", ""))))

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

    return MapPilot(raw["task_id"], status, raw["reference_date"], tuple(provinces), tuple(units),
                    tuple(entity_ids), tuple(source_ids), tuple(m["id"] for m in raw.get("missing_data", [])),
                    tuple(issues))


def load_map_pilot(path: Path | str, geo, scenario: dict) -> MapPilot:
    """Strict load: like inspect_layer, but any data problem (duplicate, play region mismatch) is refused."""
    pilot = inspect_layer(path, geo, scenario)
    if pilot.issues:
        raise MapPilotError("; ".join(i.detail for i in pilot.issues))
    return pilot


def activation_verdict(pilot: MapPilot) -> tuple[bool, list[str]]:
    """Whether the pilot could be applied to the scenario, with the reasons it cannot (Korean).

    Always refuses in this candidate: inactive and fixture layers are review records, never applied."""
    reasons: list[str] = [f"레이어 상태 {pilot.status}: 공식 지도에 적용하지 않음"]
    for p in pilot.provinces:
        if p.legal_attribution != "COUNTRY":
            reasons.append(f"UID {p.uid}({p.name}): 법적 귀속 근거 없음({p.legal_attribution})")
    for u in pilot.units:
        if u.geometry == "NONE":
            reasons.append(f"{u.id}: 기존 도형 없음(호스트 UID {', '.join(map(str, u.host_uids))})")
    return False, reasons
