"""Run after prepare.py. Fails closed on changed inputs or invalid outputs."""

import csv
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

from pyproj import Transformer
from shapely.geometry import mapping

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
from prepare import DAY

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
            BASE,
            "--",
            ".",
            ":(exclude)tools/hist_map_prep_01/**",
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
    check("tiny retained", all(t in g for t in ["H029", "H136", "H105"]))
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
