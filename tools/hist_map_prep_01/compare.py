"""Compare only like-for-like identifiers, without filling unmapped land."""

from collections import defaultdict

from overlay import table


def compare(out, rows, details, entities):
    by_code = {
        e["country_code"]: e["historical_entity_id"]
        for e in entities.values()
        if e["country_code"]
    }
    detail = defaultdict(dict)
    for row in details:
        detail[row["province_uid"]][row["historical_entity_id"]] = row
    diff = []
    for r in rows:
        region = r["scenario_region"]
        if not region:
            continue
        code = region.split(".")[1].split("_")[0]
        linked = by_code[code]
        val = detail[r["province_uid"]].get(linked, {}).get("gross_ratio", 0)
        diff.append(
            {
                "province_uid": r["province_uid"],
                "name": r["name"],
                "scenario_region": region,
                "scenario_code": code,
                "linked_id": linked,
                "same_id_gross_ratio": val,
                "other_extents": [e for e in r["entities"] if e != linked],
                "split_review": r["split_required"],
                "classification": "GAP"
                if not r["entities"]
                else "OTHER_OR_SUBJECT"
                if not val
                else "SINGLE_99"
                if val >= 0.99 and len(r["entities"]) == 1
                else "PARTIAL_OR_MULTIPLE",
            }
        )
    table(out / "SCENARIO_COMPARISON.csv", diff)
    comparison = []
    for percent in [1, 2, 5, 10, 20]:
        num = sum(
            sum(
                q["exclusive_ratio"] >= percent / 100 and q["exclusive_km2"] >= 1
                for q in group.values()
            )
            >= 2
            for group in detail.values()
        )
        comparison.append(
            {"threshold_percent": percent, "km2_floor": 1, "review_count": num}
        )
    table(out / "SPLIT_SENSITIVITY.csv", comparison)
