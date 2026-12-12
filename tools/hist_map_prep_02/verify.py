"""Run after build.py. Fails closed on changed inputs or invalid outputs."""

import csv
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hist_map_prep_01"))
from overlay import (
    ROOT,
    Polygon,
    box,
    classify,
    dump,
    load_boundaries,
    measure,
    normalize,
    project,
    read,
    sha,
    table,
)
from pyproj import Transformer
from shapely.geometry import mapping

from build import DAY, DIP, REMOVE

BASE = "9255a5451b233e8f633078e772fcbb16e6fd13db"


def verify(out, repeat=None):
    checks = []

    def check(k, ok, v=""):
        if not ok:
            raise ValueError((k, v))
        checks.append({"test": k, "result": "PASS", "evidence": v})

    def rows(k):
        return list(csv.DictReader((out / (k + ".csv")).open(encoding="utf-8-sig")))

    def git(*args):
        return subprocess.check_output(["git", "-C", str(ROOT), *args]).decode().strip()

    check("base ancestor", not git("merge-base", "--is-ancestor", BASE, "HEAD"), BASE)
    check(
        "no changes outside tool",
        not git(
            "diff",
            "--name-only",
            "95198ceaa1a82b433612366079b26a3b1feaa9ab",
            "--",
            ".",
            ":(exclude)tools/hist_map_prep_02/**",
        ),
    )
    geo = read(ROOT / "assets/maps/earth/earth_geo.json")
    reg = read(ROOT / "data/geo/province_uid_registry.json")["codes"]
    check(
        "uid preservation",
        all(reg[p["code"]] == p["uid"] for p in geo["provinces"]),
        len(reg),
    )
    sys.path.insert(0, str(ROOT))
    from game.geo.schema import load_geo, pixel_of_latlon

    model, u = load_geo(ROOT / "assets/maps/earth")
    check(
        "product schema and pixel checks", model.n_provinces == 4755, model.n_provinces
    )
    m = rows("PROVINCE_HISTORICAL_MAPPING")
    check(
        "unique land only",
        len(m) == len({x["province_uid"] for x in m}) == 4596
        and {int(x["province_uid"]) for x in m}
        == {x["uid"] for x in geo["provinces"] if x["kind"] == "land"},
        len(m),
    )
    for r in m:
        x, y = pixel_of_latlon(float(r["lat"]), float(r["lon"]), 4096, 2048)
        assert u[y, x] == int(r["province_uid"])
    check("official pixel roundtrip", True, len(m))
    a = rows("PROVINCE_INTERSECTIONS")
    check(
        "unique intersections",
        len(a) == len({(r["province_uid"], r["historical_entity_id"]) for r in a}),
        len(a),
    )
    e = {
        p["historical_entity_id"]: p
        for p in read(out / "HISTORICAL_ENTITY_CANDIDATES.json")
    }
    ids = {
        s["source_id"]
        for s in rows("HISTORICAL_SOURCE_LEDGER")
        if s["access"] != "UNAVAILABLE"
    }
    check(
        "sources",
        all(p["source_ids"] and set(p["source_ids"]) <= ids for p in e.values()),
        len(e),
    )
    check(
        "links",
        all(
            {p["entity"], p["counterparty"]} <= e.keys()
            and set(p["source_ids"].split("|")) <= ids
            for p in rows("SUBJECT_RELATIONSHIP_CANDIDATES")
        )
        and all(
            set(p["sovereignty_claimants"]) <= e.keys()
            and (p["actual_administrator"] is None or p["actual_administrator"] in e)
            for p in e.values()
        ),
    )
    check(
        "no later proclamations",
        not {"H119", "H141", "H143", "H107", "H147"} & e.keys()
        and all(p["as_of"] == DAY for p in e.values())
        and e["HTEX"]["actual_administrator"] is None,
    )
    countries = read(ROOT / "data/country_uids.json")["uids"]
    check(
        "UID matches",
        all(
            (not p["country_code"] and p["existing_country_uid"] is None)
            or countries[p["country_code"]] == p["existing_country_uid"]
            for p in e.values()
        ),
        sum(p["country_code"] is not None for p in e.values()),
    )
    g, _meta = load_boundaries(out / "HISTORICAL_BOUNDARIES.geojson", DAY, "EPSG:4326")
    check(
        "extents valid",
        all(
            p.is_valid and p.bounds[0] >= -180 and p.bounds[2] <= 180
            for p in g.values()
        )
        and set(g) == {r["historical_entity_id"] for r in a}
        and set(g) <= e.keys(),
        len(g),
    )
    check("unknown date rejected", reject(out / "HISTORICAL_BOUNDARIES.geojson"))
    check("tiny retained", all(t in g for t in ["H030", "HHOM", "H136", "H105"]))
    sums = Counter()
    for r in a:
        sums[r["province_uid"]] += float(r["exclusive_km2"])
    err = max(
        abs(
            float(r["area_km2"])
            - sums[r["province_uid"]]
            - float(r["shared_km2"])
            - float(r["uncovered_km2"])
        )
        for r in m
    )
    check("partition km²", err < 1e-6, err)
    stats = read(out / "stats.json")
    check(
        "ellipsoid strip vs vector km²",
        stats["strip_error_km2"] < 0.001,
        stats["strip_error_km2"],
    )
    check(
        "split reproducible",
        sum(r["split_required"] == "True" for r in m)
        == len(rows("SPLIT_PROVINCE_CANDIDATES"))
        == stats["split"],
        stats["split"],
    )
    cross = normalize(Polygon([(179, 50), (-179, 50), (-179, 51), (179, 51)]))
    check("antimeridian split", abs(cross.area - 2) < 1e-8 and len(cross.geoms) == 2)
    check(
        "exact 180 edge no duplicate",
        normalize(box(30, 40, 180, 75)).equals(box(30, 40, 180, 75)),
    )
    check(
        "polar and global area",
        0 < project(box(-180, 89, 180, 90)).area < project(box(-180, 0, 180, 1)).area
        and abs(stats["world"] - 510065621.724) < 0.01,
    )
    check(
        "Russia extent vs reference",
        abs(
            float(
                next(
                    x
                    for x in rows("ENTITY_AREA")
                    if x["historical_entity_id"] == "H129"
                )["source_extent_km2"]
            )
            - 17700667
        )
        < 500,
    )
    _, exc, total, shared = measure(
        {"a": box(0, 0, 3, 1), "b": box(1, 0, 4, 1), "c": box(2, 0, 5, 1)}
    )
    check(
        "triple overlap counted once",
        sum(exc.values()) == 2 and shared == 3 and total == 5,
    )
    with tempfile.TemporaryDirectory() as tmp:
        fixture = Path(tmp) / "cases.geojson"
        x, y = Transformer.from_crs(4326, 3857, always_xy=True).transform(1, 1)

        def feature(tag, year, layer):
            return {
                "type": "Feature",
                "geometry": mapping(box(0, 0, x, y)),
                "properties": {
                    "historical_entity_id": tag,
                    "source_ids": ["test"],
                    "valid_from": f"{year}-01-01",
                    "valid_to": f"{year}-12-31",
                    "layer": layer,
                },
            }

        dump(
            fixture,
            {
                "type": "FeatureCollection",
                "features": [
                    feature("past", 1957, "extent"),
                    feature("future", 2035, "extent"),
                    feature("claim", 1957, "claim"),
                ],
            },
        )
        years, _ = load_boundaries(fixture, "1957-01-01", "EPSG:3857")
        future, _ = load_boundaries(fixture, "2035-12-31", "EPSG:3857")
        check(
            "projected input, date selection, claims excluded",
            set(years) == {"past"}
            and set(future) == {"future"}
            and abs(years["past"].area - 1) < 1e-8,
        )
    check(
        "single high confidence requires evidence",
        classify({"a": 1}, {"a": 1}, 1, 1, False, False, True)[0]
        == "EXACT_OR_HIGH_CONFIDENCE"
        and classify({"a": 1}, {"a": 1}, 1, 1, False, True, False)[0]
        == "INSUFFICIENT_EVIDENCE",
    )
    check(
        "review dots do not imply land",
        all(
            x["source_id"] in ids
            and x["historical_entity_id"] in e
            and -180 <= float(x["lon"]) <= 180
            and -90 <= float(x["lat"]) <= 90
            for x in rows("REVIEW_LOCATORS")
        ),
        len(rows("REVIEW_LOCATORS")),
    )
    check(
        "conflict references",
        all(set(r["source_ids"].split()) <= ids for r in rows("SOURCE_CONFLICTS")),
        len(rows("SOURCE_CONFLICTS")),
    )
    by = {int(p["province_uid"]): p for p in m}

    def overlap(i):
        return {
            p["historical_entity_id"]: float(p["exclusive_ratio"])
            for p in a
            if int(p["province_uid"]) == i
        }

    check(
        "Berlin 829 • PRU",
        overlap(829) == {"H118": 1}
        and e["H118"]["existing_country_uid"] == 12
        and e["H118"]["country_code"] == "PRU",
    )
    rh = overlap(826)
    check(
        "Rheinland-Pfalz 826 • not one owner",
        by[826]["split_required"] == "True"
        and {k for k, v in rh.items() if v >= 0.05} == {"H118", "H137", "H044", "H055"}
        and 0 < rh["H092"] < 0.05
        and 0 < rh["HHOM"] < 0.05,
        str(rh),
    )
    check(
        "exclusions",
        not REMOVE.keys() & g.keys()
        and REMOVE.keys()
        <= {
            f["properties"]["historical_entity_id"]
            for f in read(out / "CONTEXT_ONLY.geojson")["features"]
        },
    )
    prev = rows("PREP01_INTERSECTIONS")
    check(
        "2443 retained but quarantined",
        by[2443]["status"] == "UNKNOWN"
        and by[2443]["pixels"] == "2"
        and not overlap(2443)
        and any(
            r["province_uid"] == "2443"
            and r["historical_entity_id"] == "H029"
            and float(r["gross_km2"]) == 5.28352474
            for r in prev
        ),
    )
    check(
        "all small",
        {int(p["province_uid"]) for p in rows("SMALL_PROVINCE_AUDIT")}
        == {k for k, v in by.items() if int(v["pixels"]) < 10}
        and stats["small"] == 1132,
    )
    below = {
        (p["province_uid"], p["historical_entity_id"])
        for p in a
        if float(p["exclusive_ratio"]) < 0.05 or float(p["exclusive_km2"]) < 1
    }
    check(
        "all below retained",
        below
        == {
            (p["province_uid"], p["historical_entity_id"])
            for p in rows("EXCEPTION_REVIEW")
            if "BELOW" in p["reasons"]
        },
        len(below),
    )
    check(
        "priority only",
        all(
            (p["split_required"] == "True")
            == (
                sum(
                    1
                    for k in p["entities"].split("|")
                    if k and (p["province_uid"], k) not in below
                )
                >= 2
            )
            for p in m
        ),
    )
    check(
        "UNKNOWN gaps",
        all(
            (p["entities"] or p["status"] == "UNKNOWN")
            and (float(p["uncovered_km2"]) == 0 or p["gap_state"] == "UNKNOWN")
            for p in m
        ),
    )
    check(
        "no verified area implied",
        stats["historically_verified_km2"] == 0
        and all(float(t["verified_km2"]) == 0 for t in rows("AREA_EVIDENCE"))
        and stats["gross_km2"] >= stats["covered_km2"] > stats["exclusive_km2"],
    )
    check(
        "DIP review",
        all(t["dip_review"] == DIP for t in rows("SUBJECT_RELATIONSHIP_CANDIDATES"))
        and all(
            t["approval"] == "REVIEW_ONLY" and t["dip_review"] == DIP
            for t in e.values()
        ),
    )
    check(
        "separate events",
        all(
            (
                r["date"] == DAY
                if r["phase"] == "INITIAL"
                else r["date"] > DAY
                if r["phase"] == "LATER"
                else r["precision"] == "year"
            )
            and set(r["entities"].split()) <= e.keys()
            and set(r["source_ids"].split()) <= ids
            for r in rows("EVENTS")
        ),
    )
    points = {p["place"]: p for p in rows("POINT_CHECKS")}
    check(
        "spot checks",
        all(
            points[p]["candidate_hit"] == "True"
            for p in [
                "Berlin",
                "Koblenz",
                "Trier",
                "Mainz",
                "Speyer",
                "Birkenfeld",
                "Meisenheim",
                "St Wendel",
            ]
        )
        and points["Erfurt"]["candidate_hit"] == "False"
        and all(set(p["source_ids"].split("|")) <= ids for p in points.values()),
    )
    check(
        "Monaco prior point failure",
        all(
            points[p]["prior_hit"] == "False"
            for p in ["Monaco-Ville", "Menton", "Roquebrune"]
        ),
    )
    check(
        "company broad footprint fails",
        all(
            points[p]["before"] == "H113" and not points[p]["after"]
            for p in ["Hyderabad", "Gwalior", "Jaipur", "Baroda", "Bhopal", "Satara"]
        ),
    )
    hold = [
        float(p["error_km"])
        for p in rows("GEOREFERENCE_CHECKS")
        if p["role"] == "HOLDOUT"
    ]
    check("map holdouts", len(hold) == 10 and max(hold) < 8, max(hold))
    check("baseline intersections", len(prev) == 4694, len(prev))
    check(
        "evidence citations",
        all(set(p["source_ids"].split()) <= ids for p in rows("EVIDENCE_REVIEW")),
    )
    if repeat:
        files = [
            p for p in repeat.iterdir() if p.is_file() and p.name != "TEST_RESULTS.csv"
        ]
        check(
            "repeat byte identity",
            len(files) >= 15 and all(sha(p) == sha(out / p.name) for p in files),
            len(files),
        )
    table(out / "TEST_RESULTS.csv", checks)
    print(len(checks), "PASS")


def reject(p):
    try:
        load_boundaries(p, "1836-03-02", "EPSG:4326")
    except ValueError:
        return True
    return False


if __name__ == "__main__":
    verify(*map(Path, sys.argv[1:]))
