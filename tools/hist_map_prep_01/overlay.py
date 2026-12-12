"""Offline vector / UID-raster intersection. No writes to game files."""

import argparse
import csv
import hashlib
import json
import math
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import numpy as np
import shapely as sh
from PIL import Image
from pyproj import Transformer
from rasterio.features import shapes
from rasterio.transform import from_bounds
from shapely.affinity import translate
from shapely.geometry import Polygon, box, shape

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
CREDIT = "Adapted from Bennett et al., Seshat Cliopatria (CC BY 4.0), https://doi.org/10.1038/s41597-025-04516-9 • Made with Natural Earth"
cea = Transformer.from_crs(
    4326, "+proj=cea +lat_ts=30 +ellps=WGS84 +units=m +type=crs", always_xy=True
)


def read(p):
    return json.loads(p.read_text(encoding="utf8"))


def dump(p, obj):
    p.write_text(
        json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False),
        encoding="utf8",
    )


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def table(p, rows, fields=None):
    with p.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=fields or list(rows[0]), lineterminator="\n"
        )
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    k: "|".join(map(str, v)) if isinstance(v, list) else v
                    for k, v in row.items()
                }
            )


def parts(g):
    if g.is_empty:
        return
    if g.geom_type == "Polygon":
        yield g
    elif hasattr(g, "geoms"):
        for x in g.geoms:
            yield from parts(x)


def normalize(g):
    """Unwrap narrow antimeridian crossings, align holes, cut at ±180."""
    result = []

    def unwrap(r, center=None):
        a = np.asarray(r.coords)[:, :2].copy()
        if not np.isfinite(a).all() or np.max(abs(a[:, 1])) > 90:
            raise ValueError("invalid coordinate")
        if np.any(abs(np.diff(a[:, 0])) > 180):
            a[:, 0] = np.unwrap(a[:, 0], period=360)
        if abs(a[-1, 0] - a[0, 0]) > 1e-6:
            raise ValueError("split polar cap at meridian before importing")
        if center is not None:
            a[:, 0] += 360 * round((center - a[:, 0].mean()) / 360)
        return a

    for p in parts(g):
        outer = unwrap(p.exterior)
        q = Polygon(outer, [unwrap(h, outer[:, 0].mean()) for h in p.interiors])
        if not q.is_valid:
            q = sh.make_valid(q)
        lo, _, hi, _ = q.bounds
        for k in range(math.floor((lo + 180) / 360), math.floor((hi + 180) / 360) + 1):
            shifted = translate(q, xoff=-360 * k)
            result.extend(
                parts(
                    shifted
                    if k == 0 and lo >= -180 and hi <= 180
                    else shifted.intersection(box(-180, -90, 180, 90))
                )
            )
    if not result:
        raise ValueError("empty/non-polygon boundary")
    return sh.union_all(result)


def project(g):
    return sh.transform(g, cea.transform, interleaved=False)


def load_boundaries(path, as_of, crs):
    day = date.fromisoformat(as_of)
    trans = Transformer.from_crs(crs, 4326, always_xy=True)
    shapes_by_id = defaultdict(list)
    meta = {}
    for feature in read(path)["features"]:
        p = feature["properties"]
        if (
            not date.fromisoformat(p["valid_from"])
            <= day
            <= date.fromisoformat(p["valid_to"])
        ):
            continue
        if p.get("layer", "extent") != "extent":
            continue
        eid = p["historical_entity_id"]
        if not p["source_ids"]:
            raise ValueError("missing source")
        if eid in meta and p != meta[eid]:
            raise ValueError("inconsistent repeated entity")
        meta[eid] = p
        g = sh.transform(shape(feature["geometry"]), trans.transform, interleaved=False)
        shapes_by_id[eid].append(normalize(g))
    if not meta:
        raise ValueError("No extents for requested date")
    return {i: sh.union_all(shapes_by_id[i]) for i in sorted(meta)}, meta


def geography():
    folder = ROOT / "assets/maps/earth"
    geo = read(folder / "earth_geo.json")
    reg = read(ROOT / "data/geo/province_uid_registry.json")["codes"]
    png = folder / geo["id_map"]["file"]
    assert sha(png) == geo["id_map"]["sha256"]
    rgb = np.array(Image.open(png), dtype=np.int32)
    uid = rgb[:, :, 0] * 65536 + rgb[:, :, 1] * 256 + rgb[:, :, 2]
    h, w = uid.shape
    assert (h, w) == (geo["height"], geo["width"])
    counts = dict(zip(*np.unique(uid, return_counts=True)))
    assert len(counts) == len(geo["provinces"]) and len(set(reg.values())) == len(reg)
    rows = {}
    for p in geo["provinces"]:
        i = p["uid"]
        assert reg[p["code"]] == i and counts[i] == p["pixels"]
        if p["kind"] == "land":
            rows[i] = p
    groups = defaultdict(list)
    for g, i in shapes(
        uid,
        mask=np.isin(uid, list(rows)),
        transform=from_bounds(-180, -90, 180, 90, w, h),
    ):
        q = shape(g)
        groups[int(i)].extend(parts(q if q.is_valid else sh.make_valid(q)))
    assert set(groups) == set(rows)
    world = project(box(-180, -90, 180, 90)).area / 1e6
    assert 510065620 < world < 510065625
    return rows, {i: sh.union_all(groups[i]) for i in sorted(rows)}, uid, world


def measure(geoms):
    """Return gross and exclusive areas, union and shared-once area (m²)."""
    if not geoms:
        return {}, {}, 0.0, 0.0
    gross = {k: v.area for k, v in geoms.items()}
    if len(gross) == 1:
        return gross, gross, sum(gross.values()), 0.0
    union = sh.union_all(list(geoms.values())).area
    excl = {
        k: g.difference(sh.union_all([u for j, u in geoms.items() if j != k])).area
        for k, g in geoms.items()
    }
    return gross, excl, union, max(0.0, union - sum(excl.values()))


def classify(hits, exclusive, area, cover, dispute, insufficient, high):
    split = sum(v >= max(1e6, 0.05 * area) for v in exclusive.values()) >= 2
    if dispute:
        return "DISPUTED", split
    if not hits:
        return "NO_MATCH", False
    if split:
        return "SPLIT_REQUIRED", True
    if len(hits) > 1:
        return "MULTIPLE_HISTORICAL_ENTITIES", False
    if cover < 0.05:
        return "UNKNOWN", False
    if insufficient or cover < 0.75:
        return "INSUFFICIENT_EVIDENCE", False
    if high and cover >= 0.99:
        return "EXACT_OR_HIGH_CONFIDENCE", False
    return "APPROXIMATE", False


def run(path, out, as_of, crs="EPSG:4326"):
    out.mkdir(parents=True, exist_ok=True)
    boundaries, meta = load_boundaries(path, as_of, crs)
    rows, land, uid, world = geography()
    vec = []
    keys = []
    full = Counter()
    for eid, g in boundaries.items():
        for p in parts(g):
            m = project(sh.segmentize(p, 0.05))
            if not m.is_valid:
                m = sh.make_valid(m)
            vec.append(m)
            keys.append(eid)
            full[eid] += m.area
    index = sh.STRtree(vec)
    scen = ROOT / f"data/scenario_{as_of[:4]}.json"
    owners = {}
    if scen.exists():
        for k, ids in (
            read(scen).get("geography", {}).get("region_provinces", {}).items()
        ):
            for i in ids:
                assert i in land and i not in owners
                owners[i] = k
    result = []
    detail = []
    sums = Counter()
    only = Counter()
    byid = Counter()

    def km(v):
        return round(v / 1e6, 8)

    for i, g in land.items():
        p = rows[i]
        plane = project(g)
        area = plane.area
        assert area > 0 and plane.is_valid
        hits = defaultdict(list)
        for j in sorted(index.query(plane, predicate="intersects")):
            q = vec[j].intersection(plane)
            if q.area > 0:
                hits[keys[j]].append(q)
        clipped = {k: sh.union_all(v) for k, v in sorted(hits.items())}
        gross, excl, union, shared = measure(clipped)
        gap = max(0.0, area - union)
        assert abs(area - sum(excl.values()) - shared - gap) < 0.1
        for k, v in gross.items():
            sums[k] += v
            only[k] += excl[k]
            byid[k] += 1
            detail.append(
                {
                    "province_uid": i,
                    "historical_entity_id": k,
                    "gross_km2": km(v),
                    "exclusive_km2": km(excl[k]),
                    "gross_ratio": round(v / area, 10),
                    "exclusive_ratio": round(excl[k] / area, 10),
                    "source_ids": meta[k]["source_ids"],
                }
            )
        coverage = union / area
        status, split = classify(
            gross,
            excl,
            area,
            coverage,
            any(meta[k].get("disputed") for k in hits),
            any(
                meta[k].get("confidence", "UNKNOWN") in ["LOW", "UNKNOWN"] for k in hits
            ),
            all(meta[k].get("confidence") == "HIGH" for k in hits),
        )
        pt = max(parts(g), key=lambda x: x.area).representative_point()
        x = int((pt.x + 180) * uid.shape[1] / 360)
        y = int((90 - pt.y) * uid.shape[0] / 180)
        assert uid[y, x] == i
        result.append(
            {
                "province_uid": i,
                "code": p["code"],
                "name": p["name"],
                "name_ko": p["name_ko"],
                "state_region": p["state_code"],
                "scenario_region": owners.get(i, ""),
                "as_of": as_of,
                "status": status,
                "split_required": split,
                "pixels": p["pixels"],
                "lon": pt.x,
                "lat": pt.y,
                "area_km2": km(area),
                "covered_km2": km(union),
                "uncovered_km2": km(gap),
                "shared_km2": km(shared),
                "exclusive_km2": km(sum(excl.values())),
                "coverage": round(coverage, 9),
                "entities": sorted(hits),
                "source_ids": sorted(
                    {s for k in hits for s in meta[k]["source_ids"]} | {"NE"}
                ),
            }
        )
    totals = [
        {
            "historical_entity_id": k,
            "source_extent_km2": km(v),
            "land_gross_km2": km(sums[k]),
            "land_exclusive_km2": km(only[k]),
            "off_land_km2": km(v - sums[k]),
            "province_count": byid[k],
            "small_or_lost": v < 1e9 or sums[k] < 0.5 * v,
        }
        for k, v in sorted(full.items())
    ]
    assert all(r["off_land_km2"] >= -0.00001 for r in totals)
    table(out / "PROVINCE_HISTORICAL_MAPPING.csv", result)
    table(
        out / "PROVINCE_INTERSECTIONS.csv",
        detail,
        [
            "province_uid",
            "historical_entity_id",
            "gross_km2",
            "exclusive_km2",
            "gross_ratio",
            "exclusive_ratio",
            "source_ids",
        ],
    )
    table(out / "ENTITY_AREA.csv", totals)
    table(
        out / "SPLIT_PROVINCE_CANDIDATES.csv",
        [r for r in result if r["split_required"]],
        list(result[0]),
    )
    table(
        out / "UNRESOLVED_BOUNDARIES.csv",
        [
            r
            for r in result
            if r["status"] != "EXACT_OR_HIGH_CONFIDENCE" or r["uncovered_km2"] > 0
        ],
        list(result[0]),
    )
    stats = dict(
        as_of=as_of,
        world=world,
        land=len(land),
        intersections=len(detail),
        regions=len(set(owners.values())),
        assigned=len(owners),
        status=Counter(r["status"] for r in result),
        split=sum(r["split_required"] for r in result),
        small=sum(r["pixels"] < 10 for r in result),
        shared_count=sum(r["shared_km2"] > 1e-6 for r in result),
        lost=[k for k in full if not byid[k]],
        **{
            k: round(sum(r[k] for r in result), 6)
            for k in [
                "area_km2",
                "covered_km2",
                "shared_km2",
                "exclusive_km2",
                "uncovered_km2",
            ]
        },
    )
    # Independent check against the sum of ellipsoidal latitude-strip areas.
    h, w = uid.shape
    _, ys = cea.transform(np.zeros(h + 1), np.linspace(90, -90, h + 1))
    width = project(box(-180, -90, 180, 90)).bounds[2] * 2
    expected = (
        -np.dot(np.diff(ys), np.isin(uid, list(rows)).sum(axis=1)) * width / w / 1e6
    )
    stats["strip_error_km2"] = abs(expected - stats["area_km2"])
    assert stats["strip_error_km2"] < 0.001
    dump(out / "stats.json", stats)
    print(stats)
    return land, boundaries, result, detail


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--date", required=True)
    parser.add_argument("--crs", default="EPSG:4326")
    args = parser.parse_args()
    run(args.file, args.out, args.date, args.crs)
