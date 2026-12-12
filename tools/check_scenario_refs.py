"""Read-only scenario reference audit. Run with one or more scenario JSON paths.

Print JSON to stdout. Exit 0 for clean references, 1 for findings, 2 for unreadable
input. No game imports, simulation, repair or output files. This is not a full
schema check. Nested POPs and buildings belong to their enclosing region.
"""

import argparse
import json
import zlib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MAX_UID = (1 << 63) - 1


def _numeric_id(value):
    """Parse strings only at loader int() sites. String references to codes stay literal."""
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            pass
    return value


def _province_owners(block, scenario_path, regions, issue):
    """Project only the references used by game.geo.regions.bind_scenario_geography."""
    if not isinstance(block, dict):
        issue("$.geography", "expected_object")
        return {}
    directory = block.get("geo_dir", "assets/maps/earth")
    if not isinstance(directory, str):
        issue("$.geography.geo_dir", "expected_string")
        return {}
    candidates = [base / directory / "earth_geo.json" for base in (scenario_path.parent, ROOT)]
    table = next((p for p in candidates if p.is_file()), None)
    if table is None:
        issue("$.geography.geo_dir", "map_not_found")
        return {}
    try:
        geo = json.loads(table.read_text(encoding="utf-8"))
        kinds = {int(p["uid"]): p["kind"] for p in geo["provinces"]}
        states = {s["code"]: [int(u) for u in s["province_uids"]] for s in geo["states"]}
        map_id = geo["map_id"]
    except (KeyError, TypeError, ValueError, OverflowError):
        issue("$.geography", "invalid_map_table")
        return {}
    if "map_id" in block:
        want = block["map_id"]
        if not isinstance(want, str):
            issue("$.geography.map_id", "map_id_mismatch", value=want)
        elif want and want != map_id:
            issue("$.geography.map_id", "map_id_mismatch", value=want)

    owners = {}
    for key in ("region_provinces", "region_states"):
        groups = block.get(key, {})
        if not isinstance(groups, dict):
            issue(f"$.geography.{key}", "expected_object")
            continue
        for code, refs in groups.items():
            base = f"$.geography.{key}[{json.dumps(code)}]"
            if code not in regions:
                issue(base, "unknown_region")
                continue
            if not isinstance(refs, list):
                issue(base, "expected_array")
                continue
            for i, ref in enumerate(refs):
                path = f"{base}[{i}]"
                if key == "region_states":
                    if not isinstance(ref, str) or ref not in states:
                        issue(path, "unknown_state", value=ref)
                        continue
                    members = states[ref]
                else:
                    members = [_numeric_id(ref)]
                for uid in members:
                    if type(uid) is not int or uid not in kinds:
                        issue(path, "unknown_province", value=uid)
                    elif uid in owners:
                        issue(path, "duplicate_province_assignment", value=uid)
                    elif (
                        kinds[uid] not in ("land", "sea", "lake")
                        or kinds[uid] == "lake"
                        or (kinds[uid] == "sea") != (regions[code] == "SEA_NODE")
                    ):
                        issue(path, "province_kind_mismatch", value=uid)
                    else:
                        owners[uid] = code
    return owners


def _check_anchor(item, path, code, owners, issue):
    spec = item.get("anchor")
    if not spec:
        return
    path += ".anchor"
    if not isinstance(spec, dict):
        issue(path, "expected_object")
        return
    if spec.get("kind", "site") not in ("state_centroid", "coastal_province", "site"):
        issue(path + ".kind", "unknown_anchor_kind")
    uid = _numeric_id(spec.get("province_uid"))
    if type(uid) is not int or uid not in owners or owners[uid] != code:
        issue(path + ".province_uid", "invalid_anchor_region", value=uid)


def check_refs(data, scenario_path=ROOT / "scenario.json"):
    issues = []

    def issue(path, reason, **details):
        issues.append({"path": path, "reason": reason, **details})

    def rows(parent, name, base="$", required=False):
        path = f"{base}.{name}"
        items = parent.get(name, None if required else [])
        if not isinstance(items, list) or (required and not items):
            issue(path, "expected_nonempty_array" if required else "expected_array")
            return []
        result = []
        for i, item in enumerate(items):
            if isinstance(item, dict):
                result.append((f"{path}[{i}]", item))
            else:
                issue(f"{path}[{i}]", "expected_object")
        return result

    def register(index, value, path, kind):
        if type(value) is not kind or (kind is str and not value.strip()):
            issue(path, "invalid_identifier", value=value)
        elif value in index:
            issue(path, "duplicate_identifier", value=value, first=index[value])
        else:
            index[value] = path

    if not isinstance(data, dict):
        return [{"path": "$", "reason": "expected_object"}]

    countries = rows(data, "countries", required=True)
    regions = rows(data, "regions", required=True)
    def uid_ref(index, value, path):
        value = _numeric_id(value)
        if type(value) is not int or not 0 < value <= MAX_UID:
            issue(path, "invalid_uid", value=value)
        else:
            register(index, value, path, int)

    registry = json.loads((ROOT / "data/country_uids.json").read_text(encoding="utf-8"))["uids"]
    country_uids, region_uids = {}, {}
    country_ids, codes = {}, {}
    country_rows = {}
    unmapped = 0
    for i, (path, country) in enumerate(countries):
        cid = _numeric_id(country.get("id", i))  # loader: int(c.get("id", row))
        register(country_ids, cid, path + ".id", int)
        if type(cid) is int and cid not in country_rows:
            country_rows[cid] = i
        code = country.get("code") or country.get("tag") or f"C{i}"
        code_field = ".code" if country.get("code") else ".tag"
        register(codes, code, path + code_field, str)

        if "uid" in country:
            uid_ref(country_uids, country["uid"], path + ".uid")
        elif isinstance(code, str) and code in registry:
            uid_ref(country_uids, registry[code], path + code_field)
        else:
            unmapped += 1

    # Unregistered codes receive consecutive UIDs above all resolved ones.
    if max(999_999, max(country_uids, default=0)) + unmapped > MAX_UID:
        issue("$.countries", "uid_overflow")

    def country_ref(path, value, *, external=True):
        # Numeric building owners are dense country rows, unlike region owners.
        if isinstance(value, str) and value in codes:
            return
        if type(value) is int and (0 <= value < len(countries) or
                                   (external and value in country_ids)):
            return
        issue(path, "unknown_country", value=value)

    # Numeric subject_of is resolved during the loader's country loop. A
    # forward external ID may silently resolve to a different dense row.
    for i, (path, country) in enumerate(countries):
        subject = country.get("subject_of")
        if (type(subject) is int and country_rows.get(subject, -1) > i
                and country_rows[subject] != subject):
            issue(path + ".subject_of", "forward_country_id_use_code", value=subject)
        elif subject is not None and subject != -1:
            country_ref(path + ".subject_of", subject)

    corps = rows(data, "corps")
    for path, corp in corps:
        country_ref(path + ".hq_country", corp.get("hq_country", "SOL"))

    markets = rows(data, "markets")
    market_ids, market_codes = {}, {}
    for i, (path, market) in enumerate(markets):
        # External IDs are integer keys. String market references below are codes.
        register(market_ids, _numeric_id(market.get("id", i)), path + ".id", int)
        register(market_codes, market.get("code"), path + ".code", str)
        field = "owner_country" if "owner_country" in market else "owner_country_id"
        country_ref(f"{path}.{field}", market.get(field, 0))

    owners = {}
    if "geography" in data:
        nodes = {r["code"]: r.get("node_type") for _, r in regions if isinstance(r.get("code"), str)}
        owners = _province_owners(data["geography"], Path(scenario_path), nodes, issue)

    region_ids, region_codes = {}, {}
    region_sort_keys = []
    region_pops, region_buildings = [], []
    for path, region in regions:
        rid = _numeric_id(region.get("id"))
        # The loader sorts by ID, then stores it in SimState.region_id (int32).
        region_sort_keys.append((0, rid) if type(rid) is int else (1, 0))
        if type(rid) is int and not -(1 << 31) <= rid < (1 << 31):
            issue(path + ".id", "invalid_identifier", value=region["id"])
        else:
            register(region_ids, rid, path + ".id", int)
        register(region_codes, region.get("code"), path + ".code", str)
        field = "owner_country" if "owner_country" in region else "owner_country_id"
        country_ref(f"{path}.{field}", region.get(field, 0))
        # Implicit region UIDs use collision probing, so only explicit ones can clash.
        if "uid" in region:
            uid_ref(region_uids, region["uid"], path + ".uid")
        field = "market" if "market" in region else "market_id"
        market = region.get(field, 0)
        if not ((isinstance(market, str) and market in market_codes) or
                (type(market) is int and (market in market_ids or 0 <= market < len(markets)))):
            issue(f"{path}.{field}", "unknown_market", value=market)
        r_pops = []
        for pp, pop in rows(region, "pops", path):
            _check_anchor(pop, pp, region.get("code"), owners, issue)
            r_pops.append((pp, pop))
        region_pops.append((region, r_pops))
        keys = {}
        r_bldgs = []
        for bp, building in rows(region, "buildings", path):
            register(keys, building.get("key"), bp + ".key", str)
            _check_anchor(building, bp, region.get("code"), owners, issue)
            r_bldgs.append((bp, building))
        region_buildings.append((region, r_bldgs))

    # Match loader.py region ordering before flattening pops/buildings for row-default IDs.
    def _loader_region_order():
        order = sorted(range(len(regions)), key=region_sort_keys.__getitem__)
        pop_v = _numeric_id(data.get("pop_model_version", 1))
        if pop_v == 2 and all(isinstance(regions[idx][1].get("code"), str) for idx in order):
            by_code = sorted(order, key=lambda idx: str(regions[idx][1]["code"]))
            used = set()
            derived = {}
            for idx in by_code:
                reg = regions[idx][1]
                if "uid" in reg:
                    u = _numeric_id(reg["uid"])
                    if type(u) is int and u > 0 and u not in used:
                        derived[idx] = u
                        used.add(u)
            for idx in by_code:
                if idx not in derived:
                    u = (zlib.crc32(str(regions[idx][1]["code"]).encode("utf-8")) & 0x7FFFFFFF) or 1
                    while u in used:
                        u = (u % 0x7FFFFFFF) + 1
                    derived[idx] = u
                    used.add(u)
            order = sorted(order, key=lambda idx: derived[idx])
        return order

    region_order = _loader_region_order()
    pops = [pair for idx in region_order for pair in region_pops[idx][1]]
    buildings = [pair for idx in region_order for pair in region_buildings[idx][1]]

    for path, edge in rows(data, "edges"):
        for end in ("from", "to"):
            field = end if edge.get(end) else end + "_code"
            code = edge.get(field)
            if not isinstance(code, str) or code not in region_codes:
                issue(f"{path}.{field}", "unknown_region", value=code)

    if "law_overrides" in data and data["law_overrides"] is not None:
        for path, ovr in rows(data, "law_overrides"):
            code = ovr.get("region")
            if not isinstance(code, str) or code not in region_codes:
                issue(path + ".region", "unknown_region", value=code)

    if "initial_leases" in data and data["initial_leases"] is not None:
        for path, lease in rows(data, "initial_leases"):
            for key in ("lessee_country", "host_country"):
                code = lease.get(key)
                if not isinstance(code, str) or code not in codes:
                    issue(f"{path}.{key}", "unknown_country", value=code)
            reg_code = lease.get("host_region")
            if not isinstance(reg_code, str) or reg_code not in region_codes:
                issue(path + ".host_region", "unknown_region", value=reg_code)

    # map_markers: the loader copies them unchecked; game.ui.scenario_meta resolves a capital's
    # owner/region/province_uid and silently drops or misplaces a dangling one.
    if "map_markers" in data and data["map_markers"] is not None:
        for path, marker in rows(data, "map_markers"):
            if "owner" in marker and not (isinstance(marker["owner"], str) and marker["owner"] in codes):
                issue(path + ".owner", "unknown_country", value=marker["owner"])
            code = marker.get("region")
            if "region" in marker and not (isinstance(code, str) and code in region_codes):
                issue(path + ".region", "unknown_region", value=code)
                code = None
            if marker.get("anchor_kind", "site") not in ("state_centroid", "coastal_province", "site"):
                issue(path + ".anchor_kind", "unknown_anchor_kind", value=marker.get("anchor_kind"))
            if "province_uid" in marker and "geography" in data:
                uid = _numeric_id(marker["province_uid"])
                if type(uid) is not int or uid not in owners or (code is not None and owners[uid] != code):
                    issue(path + ".province_uid", "invalid_marker_province", value=uid)

    def global_ids(items):
        # loader.py flattens each entity type and sorts by id before row defaults.
        index = {}

        def sort_key(pair):
            value = _numeric_id(pair[1].get("id"))
            return value if type(value) is int else 0

        for row, (path, item) in enumerate(sorted(items, key=sort_key)):
            raw = item.get("id", row)
            value = _numeric_id(raw)
            # Keep declared IDs resolvable even if SimState.pop_id or bldg_id cannot store them.
            register(index, value, path + ".id", int)
            if type(value) is int and not -(1 << 31) <= value < (1 << 31):
                issue(path + ".id", "invalid_identifier", value=raw)
        return index

    pop_ids = global_ids(pops)
    global_ids(buildings)
    limits = {1: len(countries), 2: len(pops), 3: len(corps)}
    for bp, building in buildings:
        path = bp + ".owner"
        owner = building.get("owner", {})
        if type(owner) is int:
            # game.core.constants.encode_owner_entity_id: high byte + low 32 bits.
            kind, row = owner >> 56, owner & 0xFFFFFFFF
            if row >= limits.get(kind, 0) or owner != ((kind << 56) | row):
                issue(path, "invalid_encoded_owner", value=owner)
            continue
        if not isinstance(owner, dict):
            issue(path, "invalid_owner", value=owner)
            continue
        kind = str(owner.get("type", "COUNTRY")).upper()
        if kind != "POP" and "pop_id" in owner:
            issue(path + ".pop_id", "ignored_pop_reference", value=owner["pop_id"])
        if kind == "COUNTRY":
            country_ref(path + ".country", owner.get("country", "SOL"), external=False)
        elif kind == "POP":
            pid = _numeric_id(owner.get("pop_id"))  # loader: int(owner["pop_id"])
            if type(pid) is not int or pid not in pop_ids:
                issue(path + ".pop_id", "unknown_pop", value=pid)
        elif kind == "CORP":
            # Check the original row before the encoder masks it to 32 bits.
            row = _numeric_id(owner.get("index", 0))
            if type(row) is not int or not 0 <= row < limits[3]:
                issue(path + ".index", "unknown_corp_row", value=row)
        else:
            issue(path + ".type", "unknown_owner_type", value=kind)
    return issues


def _invalid_constant(token):
    raise ValueError(f"Invalid JSON number: {token}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    reports = []
    status = 0
    for path in parser.parse_args().files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"), parse_constant=_invalid_constant)
            issues = check_refs(data, path)
        except (OSError, ValueError, RecursionError) as error:
            reports.append({"file": str(path), "status": "ERROR", "error": str(error)})
            status = 2
        else:
            reports.append({"file": str(path), "status": "FAIL" if issues else "PASS",
                            "issues": issues})
            status = max(status, int(bool(issues)))
    print(json.dumps(reports, indent=2))
    return status


if __name__ == "__main__":
    raise SystemExit(main())
