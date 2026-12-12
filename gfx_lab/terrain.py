"""Build standalone north-up Earth layers. Run python -m gfx_lab.terrain --help.

The only source of land/sea/lake kinds and river/coast masks is the existing
EarthtoSpace geography. Nothing is written to the game's asset directories.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import platform
import time
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile

import numpy as np
from PIL import Image, ImageFilter
from PIL import __version__ as pillow_version

from game.geo.schema import (
    KIND_CODE,
    dense_id_map,
    latlon_of_pixel,
    load_geo,
    pixel_of_latlon,
    sha256_file,
)

VERSION = "1.0"
ROOT = Path(__file__).resolve().parents[1]
SIZE = W, H = 4096, 2048
NE_URL = "https://naturalearth.s3.amazonaws.com/"
NOAA_URL = "https://www.ngdc.noaa.gov/mgg/global/relief/ETOPO2/ETOPO2v2-2006/ETOPO2v2c/raw_binary/"
NE_RIGHTS = "https://www.naturalearthdata.com/about/terms-of-use/"
NOAA_RIGHTS = "https://www.ncei.noaa.gov/metadata/geoportal/rest/metadata/item/gov.noaa.ngdc.mgg.dem%3A301/html"
NOAA_PAGE = "https://www.ncei.noaa.gov/products/etopo-global-relief-model"
NE_PAGE = "https://www.naturalearthdata.com/downloads/"
NE_CREDIT = (
    "Made with Natural Earth. Tom Patterson, Nathaniel Vaughn Kelso and contributors."
)
NOAA_CREDIT = (
    "NOAA National Geophysical Data Center. 2006: 2-minute Gridded Global Relief Data "
    "(ETOPO2) v2. NOAA National Centers for Environmental Information. "
    "https://doi.org/10.7289/V5J1012Q. Accessed 2026-12-12."
)
FILES = {
    "dem": (
        NOAA_URL + "ETOPO2v2c_i2_LSB.zip",
        "cff5e7344e251c29f0ccd51ef86128658c4194e806090687575cc3efe085a664",
    ),
    "colour": (
        NE_URL + "50m_raster/NE2_50M_SR_W.zip",
        "7e0e07089b699a3cccad98dd1b2446390d8e3f8c5006359d477a329cebcafaa9",
    ),
    "cities": (
        NE_URL + "50m_cultural/ne_50m_populated_places_simple.zip",
        "a6ebb4be4672de4cd2b94b04cdc9a1bd5a5cb684d28c0e75f535152e5f07a296",
    ),
}
LAT = latlon_of_pixel(0, np.arange(H), W, H)[0].astype(np.float32)[:, None]


def source(cache: Path, key: str) -> Path:
    url, digest = FILES[key]
    path = cache / url.split("/")[-1]
    if not path.exists():
        print("Downloading", url, flush=True)
        tmp = path.with_suffix(".part")
        with urlopen(url, timeout=120) as f, tmp.open("wb") as out:
            while chunk := f.read(1 << 20):
                out.write(chunk)
        if sha256_file(tmp) != digest:
            raise ValueError(
                f"Unverified download {tmp}. Check the upstream version and rights."
            )
        tmp.replace(path)
    if sha256_file(path) != digest:
        raise ValueError(f"Invalid cached asset {path}")
    return path


def read_dem(path: Path) -> np.ndarray:
    with ZipFile(path) as z:
        grid = np.frombuffer(z.read("ETOPO2v2c_i2_LSB.bin"), "<i2").reshape(5400, 10800)
    if grid.min() != -10791 or grid.max() != 8440:
        raise ValueError("Unexpected ETOPO2 range / missing samples")
    # Both footprints are exactly [-180, 180] x [-90, 90], pixel registered.
    # The triangular downsampling filter is positive, so it cannot add extrema.
    im = Image.fromarray(grid.astype(np.float32))
    return np.rint(im.resize(SIZE, Image.Resampling.BILINEAR)).astype(np.int32)


def read_masks(folder: Path):
    geo, ids = load_geo(folder)
    if (geo.width, geo.height) != SIZE:
        raise ValueError("Expected the 4K Earth geography")
    kinds = geo.province_kind[dense_id_map(ids, geo)]

    def mask(key):
        meta = geo.raw["masks"][key]
        path = folder / meta["file"]
        if sha256_file(path) != meta["sha256"]:
            raise ValueError(f"Invalid {key} mask")
        with Image.open(path) as im:
            if im.size != SIZE or im.mode != "L":
                raise ValueError(f"Invalid {key} format")
            return np.asarray(im)

    return (
        kinds == KIND_CODE["land"],
        kinds == KIND_CODE["lake"],
        mask("coast"),
        mask("rivers"),
    )


def unit(a):
    return np.clip(a, 0, 1)


def byte(a):
    return np.rint(unit(a) * 255).astype(np.uint8)


def gradient(z):
    """East and north gradients on a sphere. At the poles use a bounded metric."""
    step_m = 2 * np.pi * 6_371_000 / W
    dx = np.maximum(np.cos(np.deg2rad(LAT)), 0.05) * np.float32(step_m)
    f = z.astype(np.float32)
    east = (np.roll(f, -1, 1) - np.roll(f, 1, 1)) / (2 * dx)
    north = -np.gradient(f, np.float32(step_m), axis=0)
    return east, north


def hillshade(east, north):
    # Northwest key plus ambient. Flat areas have exactly code 128.
    x, y = east * 15, north * 15
    light = (1 + x * 0.91 - y * 0.91) / np.sqrt(1 + x * x + y * y)
    return np.clip(np.rint(128 + 105 * (light - 1)), 12, 244).astype("u1")


def surface(path, z, land, lake):
    with ZipFile(path) as src:
        with Image.open(io.BytesIO(src.read("NE2_50M_SR_W/NE2_50M_SR_W.tif"))) as im:
            rgb = np.asarray(im.resize(SIZE, Image.Resampling.LANCZOS))
    r, g, b = (v.astype("f4") for v in rgb.transpose(2, 0, 1))
    # Colour interpretation only. No observed land cover, ice age or biome labels.
    vegetation = unit((g - r + 4) / 48) * unit((g - b) / 20) * land
    arid = unit((r - g + 8) / 20) * unit((r - b - 4) / 20) * land
    ice = unit((b - 192) / 40) * unit((np.abs(LAT) - 48) / 15 + z / 4300) * land
    ice *= unit((r - 173) / 42)
    rock = unit((z - 2300) / 3100) * land
    depth = np.maximum(0, -z).astype("f4")
    shoal = 0.51 * np.exp(-depth / 430) + 0.49 * np.exp(-depth / 3400)
    result = np.empty((H, W, 3), "u1")
    for i, (base, forest, sand, snow, stone, sea, shelf) in enumerate(
        [
            (153, 37, 230, 234, 140, 7, 45),
            (151, 93, 187, 242, 132, 24, 123),
            (102, 74, 132, 250, 122, 54, 148),
        ]
    ):
        c = base + vegetation * (forest - base)
        for w, value in ((arid, sand), (rock, stone), (ice, snow)):
            c += (value - c) * w
        c *= np.clip(0.65 + g / 560, 0.80, 1.1)
        ocean = sea + shoal * (shelf - sea)
        result[..., i] = np.clip(
            np.where(land, c, np.where(lake, shelf, ocean)), 0, 255
        )
    return result, byte(ice), byte(vegetation), byte(arid)


def clouds():
    """Layered periodic noise with latitude-dependent wind shear, no live weather."""
    rng = np.random.default_rng(7193)
    field = np.zeros((H, W), "f4")
    for width in (16, 32, 64, 128, 256, 512, 1024, 2048):
        noise = rng.standard_normal((width // 2, width), dtype="f4")
        # Extend the source so the cubic filter sees the opposite seam.
        padded = Image.fromarray(np.pad(noise, ((0, 0), (2, 2)), mode="wrap"))
        img = padded.resize(
            SIZE, Image.Resampling.BICUBIC, box=(2, 0, width + 2, width // 2)
        )
        field += np.asarray(img) * (width / 16) ** -0.24
    shift = 45 * np.sin(LAT * 0.2) + 78 * np.cos(LAT * 0.08)
    for row, offset in zip(field, shift[:, 0]):
        row[:] = np.roll(row, int(offset))
    field += 0.42 * np.cos(LAT * 0.125)
    return byte(unit((field - 0.35) / 3.4) * unit((90 - np.abs(LAT)) / 9))


def night_input(path):
    import shapefile

    with (
        ZipFile(path) as z,
        shapefile.Reader(
            dbf=io.BytesIO(z.read("ne_50m_populated_places_simple.dbf"))
        ) as reader,
    ):
        coords = [(r.latitude, r.longitude) for r in reader.iterRecords()]
    lat, lon = np.asarray(coords).T
    x, y = pixel_of_latlon(lat, lon, W, H)
    lights = np.zeros((H, W), "u1")
    lights[y, x] = 255
    bloom = np.asarray(Image.fromarray(lights).filter(ImageFilter.GaussianBlur(1.6)))
    return np.maximum(lights, np.minimum(bloom.astype(int) * 7, 170)).astype("u1")


def build(cache, out, geo):
    cache.mkdir(exist_ok=True, parents=True)
    out.mkdir(exist_ok=True, parents=True)
    start = time.monotonic()

    def save(name, data):
        path = out / (name + ".png")
        Image.fromarray(data).save(path, compress_level=3)
        print(
            f"{time.monotonic() - start:6.2f}s  {name:18s} {path.stat().st_size:10d} bytes",
            flush=True,
        )

    z = read_dem(source(cache, "dem"))
    save("height", (z + 32768).astype("<u2"))
    land, lake, coast, rivers = read_masks(geo)
    east, north = gradient(z)
    shade = hillshade(east, north)
    colour, ice, green, arid = surface(source(cache, "colour"), z, land, lake)
    save("surface", colour)
    cloud = clouds()
    save("relief", np.dstack((shade, byte(land), rivers, cloud)))
    save("land_height", np.where(land, z + 32768, 0).astype("<u2"))
    save("bathymetry", np.where(land | lake, 0, z + 32768).astype("<u2"))
    save("land", byte(land))
    save("sea", byte(~(land | lake)))
    save("lakes", byte(lake))
    save("coast", coast)
    save("rivers", rivers)
    save("hillshade", shade)
    save(
        "slope",
        np.rint(100 * np.degrees(np.arctan(np.hypot(east, north)))).astype("<u2"),
    )
    normal = np.stack((-east, -north, np.ones_like(east)), axis=2)
    normal /= np.linalg.norm(normal, axis=2, keepdims=True)
    save("normal", byte(normal * 0.5 + 0.5))
    save("ice_reference", ice)
    save("vegetation_reference", green)
    save("desert_reference", arid)
    save("clouds", cloud)
    save("night_input", night_input(source(cache, "cities")))


# Key, direct inputs, provenance, value interpretation. Multiple original files
# have one entry each in "sources" in addition to the primary source columns.
LAYERS = {
    "height": ("dem", "COMPILED", "metres + 32768"),
    "land_height": ("dem ids", "COMPILED", "metres + 32768, 0 outside land"),
    "bathymetry": ("dem ids", "COMPILED", "metres + 32768, 0 outside sea"),
    "surface": ("colour dem ids", "INTERPRETED", "RGB, recoloured NE2 and depth"),
    "land": ("ids", "DERIVED", "binary 255 land"),
    "sea": ("ids", "DERIVED", "binary 255 sea"),
    "lakes": ("ids", "DERIVED", "binary 255 lake"),
    "coast": ("coast", "DERIVED", "existing coast mask"),
    "rivers": ("rivers", "DERIVED", "existing river mask"),
    "hillshade": ("dem", "DERIVED", "NW, exaggerated gradient x15, flat 128"),
    "relief": (
        "dem ids rivers clouds",
        "MIXED",
        "RGBA hillshade/land/rivers/clouds; unassociated channels",
    ),
    "normal": (
        "dem",
        "DERIVED",
        "unit normal east,north,up mapped from [-1,1] to [0,255]",
    ),
    "slope": ("dem", "DERIVED", "degrees x 100, approximate spherical metric"),
    "ice_reference": (
        "colour dem ids",
        "INFERRED",
        "ice likelihood cue from colour, latitude and height",
    ),
    "vegetation_reference": ("colour ids", "INFERRED", "colour heuristic, 0..255"),
    "desert_reference": ("colour ids", "INFERRED", "colour heuristic, 0..255"),
    "clouds": ("clouds", "GENERATED", "procedural optical mask, seed 7193"),
    "night_input": (
        "cities",
        "GENERATED",
        "modern city locations plus generated glow, not measured light",
    ),
}


def manifest(cache, out, geo):
    import shapefile

    ne = dict(
        source_page_url=NE_PAGE,
        provider="Natural Earth",
        author="Tom Patterson et al.",
        license="public domain",
        license_url=NE_RIGHTS,
        credit=NE_CREDIT,
    )
    sources = {
        "dem": dict(
            source_page_url=NOAA_PAGE,
            provider="NOAA NCEI",
            author="NOAA NGDC",
            license="US public domain, cite source, no warranty",
            license_url=NOAA_RIGHTS,
            credit=NOAA_CREDIT,
            original_format="10800x5400 int16 little-endian (ZIP)",
            original_units="metres",
        ),
        "cities": dict(ne, original_format="DBF (ZIP)", original_units="WGS84 degrees"),
        "colour": dict(
            ne, original_format="10800x5400 TIFF (ZIP)", original_units="RGB8"
        ),
        "clouds": dict(
            source_page_url=None,
            download_url=None,
            provider="EarthtoSpace GFX Lab",
            author="EarthtoSpace GFX Lab",
            license="CC0-1.0",
            credit="gfx_lab/terrain.py",
            original_sha256=None,
            original_units="unitless",
        ),
    }
    for key, (url, digest) in FILES.items():
        sources[key].update(
            download_url=url,
            original_sha256=digest,
            original_bytes=source(cache, key).stat().st_size,
            retrieval_date="2026-12-12",
        )
    commit = "9255a5451b233e8f633078e772fcbb16e6fd13db"
    repo = "oswprogram10-tech/EarthtoSpace"
    for key, filename in (
        ("ids", "earth_provinces.png"),
        ("coast", "earth_coast_mask.png"),
        ("rivers", "earth_rivers_mask.png"),
        ("table", "earth_geo.json"),
    ):
        sources[key] = dict(
            ne,
            original_sha256=sha256_file(geo / filename),
            original_bytes=(geo / filename).stat().st_size,
            original_units="UID" if key in ("ids", "table") else "binary",
            original_format=filename.split(".")[-1].upper(),
            credit=NE_CREDIT + " EarthtoSpace tools/build_earth_map.py 1.1.",
            source_page_url=f"https://github.com/{repo}/blob/{commit}/data/geo/earth_sources.json",
            download_url=f"https://raw.githubusercontent.com/{repo}/{commit}/assets/maps/earth/{filename}",
        )
    entries = []
    for name, (inputs, provenance, encoding) in LAYERS.items():
        keys = inputs.split()
        if "ids" in keys:
            keys.append("table")
        path = out / (name + ".png")
        with Image.open(path) as im:
            im.load()
            if im.size != SIZE:
                raise ValueError(f"Unexpected size: {path}")
            fmt = im.mode
        entry = sources[keys[0]].copy()
        if len(keys) > 1:
            for field in ("credit", "provider", "license", "author"):
                entry[field] = " + ".join(
                    dict.fromkeys(sources[k][field] for k in keys)
                )
        entries.append(
            dict(
                entry,
                body_id="earth",
                asset_id="earth." + name,
                path="earth/" + path.name,
                sources={k: sources[k] for k in keys},
                output_sha256=sha256_file(path),
                redistribution_status="US public domain with NOAA credit; review non-US product release"
                if "dem" in keys
                else "public domain / generated",
                coordinate_system="Plate carree, pixel centres, north up, east right, W180..E180 N90..S90",
                provenance=provenance,
                encoding=encoding,
                mode=fmt,
                size_bytes=path.stat().st_size,
                conversion_tool=f"gfx_lab.terrain v{VERSION}, Python {platform.python_version()}, "
                f"NumPy {np.__version__}, Pillow {pillow_version}, pyshp {shapefile.__version__}",
                lod=None,
                triangles=None,
                texture_resolution=list(SIZE),
                validation="inputs SHA-256, PNG decode, dimensions",
            )
        )
    return entries


def compare_resolutions(cache: Path, out: Path, csv_path: Path):
    """Single-pass CPU comparison. Source grid and ID mask are already in RAM."""
    with ZipFile(source(cache, "dem")) as archive:
        z = np.frombuffer(archive.read("ETOPO2v2c_i2_LSB.bin"), "<i2").reshape(
            5400, 10800
        )
    im = Image.fromarray(z.astype("f4"))
    land = np.asarray(Image.open(out / "land.png")) == 255

    def measure(w):
        t = time.perf_counter()
        sample = im.resize((w, w // 2), Image.Resampling.BILINEAR)
        metres = np.rint(sample).astype("i4")
        t1 = time.perf_counter()
        buf = io.BytesIO()
        Image.fromarray((metres + 32768).astype("u2")).save(
            buf, format="PNG", compress_level=3
        )
        t2 = time.perf_counter()
        result = np.asarray(Image.open(buf))
        t3 = time.perf_counter()
        if not np.array_equal(metres, result.astype("i4") - 32768):
            raise ValueError("PNG round-trip mismatch")
        on_map = np.asarray(sample.resize(SIZE, Image.Resampling.BILINEAR))
        agreement = (land == (on_map > 0)).mean()
        aligned = sample.resize(im.size, Image.Resampling.BILINEAR)
        diff = 0.0
        for i in range(0, 5400, 270):
            band = np.asarray(aligned.crop((0, i, 10800, i + 270)))
            diff += abs(band - z[i : i + 270]).sum(dtype="f8")
        return [
            w,
            w // 2,
            round((t1 - t) * 1000, 2),
            round((t2 - t1) * 1000, 2),
            len(buf.getvalue()),
            round((t3 - t2) * 1000, 2),
            metres.min(),
            metres.max(),
            round(agreement * 100, 4),
            round(diff / z.size, 3),
        ]

    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "w",
                "h",
                "resize_ms",
                "encode_ms",
                "png_bytes",
                "decode_ms",
                "min_m",
                "max_m",
                "land_positive_agree_percent",
                "mean_abs_roundtrip_m",
            ]
        )
        for width in (2048, 4096, 8192):
            writer.writerow(measure(width))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=ROOT.parent / "raw-terrain")
    parser.add_argument("--out", type=Path, default=ROOT.parent / "assets/earth")
    parser.add_argument(
        "--manifest", type=Path, default=ROOT.parent / "review/terrain.json"
    )
    parser.add_argument(
        "--compare", type=Path, help="optional resolution benchmark CSV"
    )
    opts = parser.parse_args()
    geo = ROOT / "assets/maps/earth"
    for p in (opts.out, opts.cache, opts.manifest, opts.compare):
        if p and p.resolve().is_relative_to(geo.resolve()):
            parser.error(f"Refusing to write inside the game's geographic assets: {p}")
    build(opts.cache, opts.out, geo)
    if opts.compare:
        compare_resolutions(opts.cache, opts.out, opts.compare)
    entries = manifest(opts.cache, opts.out, geo)
    opts.manifest.parent.mkdir(parents=True, exist_ok=True)
    opts.manifest.write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
