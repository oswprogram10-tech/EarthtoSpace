"""Read-only scenario reference audit. Run with one or more scenario JSON paths.

Print JSON to stdout. Exit 0 for clean references, 1 for findings, 2 for unreadable
input. No game imports, simulation, repair or output files. This is not a full
schema check. Nested POPs and buildings belong to their enclosing region.
"""

import argparse
import json
from pathlib import Path


def check_refs(data):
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
    country_ids, codes = {}, {}
    for i, (path, country) in enumerate(countries):
        register(country_ids, country.get("id", i), path + ".id", int)
        code = country.get("code") or country.get("tag") or f"C{i}"
        register(codes, code, path + (".code" if country.get("code") else ".tag"), str)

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
    country_rows = {key: i for i, key in enumerate(country_ids)}
    for i, (path, country) in enumerate(countries):
        subject = country.get("subject_of")
        if (type(subject) is int and country_rows.get(subject, -1) > i
                and country_rows[subject] != subject):
            issue(path + ".subject_of", "forward_country_id_use_code", value=subject)
        elif subject is not None and subject != -1:
            country_ref(path + ".subject_of", subject)

    region_ids, region_codes = {}, {}
    pops, buildings = [], []
    for path, region in regions:
        register(region_ids, region.get("id"), path + ".id", int)
        register(region_codes, region.get("code"), path + ".code", str)
        field = "owner_country" if "owner_country" in region else "owner_country_id"
        country_ref(f"{path}.{field}", region.get(field, 0))
        pops.extend(rows(region, "pops", path))
        keys = {}
        for bp, building in rows(region, "buildings", path):
            register(keys, building.get("key"), bp + ".key", str)
            buildings.append((bp, building))

    for path, edge in rows(data, "edges"):
        for end in ("from", "to"):
            field = end if edge.get(end) else end + "_code"
            code = edge.get(field)
            if not isinstance(code, str) or code not in region_codes:
                issue(f"{path}.{field}", "unknown_region", value=code)

    def global_ids(items):
        # loader.py flattens each entity type and sorts by id before row defaults.
        index = {}

        def sort_key(pair):
            value = pair[1].get("id")
            return value if type(value) is int else 0

        for row, (path, item) in enumerate(sorted(items, key=sort_key)):
            register(index, item.get("id", row), path + ".id", int)
        return index

    pop_ids = global_ids(pops)
    global_ids(buildings)
    # Only check corp row bounds when a facility explicitly names a corp.
    corps = data.get("corps", [])
    limits = {1: len(countries), 2: len(pops), 3: len(corps) if isinstance(corps, list) else 0}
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
            pid = owner.get("pop_id")
            if type(pid) is not int or pid not in pop_ids:
                issue(path + ".pop_id", "unknown_pop", value=pid)
        elif kind == "CORP":
            row = owner.get("index", 0)
            if type(row) is not int or not 0 <= row < limits[3]:
                issue(path + ".index", "unknown_corp_row", value=row)
        else:
            issue(path + ".type", "unknown_owner_type", value=kind)
    return issues


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    reports = []
    status = 0
    for path in parser.parse_args().files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            issues = check_refs(data)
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
