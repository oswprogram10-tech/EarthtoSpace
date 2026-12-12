"""Sparse, north-up 3-level geographic quadtrees on the existing globe UVs."""

import argparse, csv, json, math
from pathlib import Path
from urllib.request import urlopen
import numpy as np
from PIL import Image
from game.geo.schema import sha256_file
from .detail import DIGEST, CREDIT, URL

# west, north, source tag, source registration, SHA-256
REGIONS = {
    "Korea": (
        124,
        40,
        "N45E120",
        120,
        45,
        "6468864758e6eab87a6d5349280d5eab1764a1e239d8e944159b6eeb2396bf9a",
    ),
    "Himalaya": (83, 30, "N30E075", 75, 30, DIGEST),
    "Alps": (
        6,
        50,
        "N60E000",
        0,
        60,
        "d69dbf93dcf2f11fb008a57223da41092921ea2f81ef6eeb1807d50609586557",
    ),
    "Andes": (
        -71,
        -16,
        "S15W075",
        -75,
        -15,
        "1872b57145c8d18ebd44cf6d08de601bd34c067dc5a780038b0754398444eaf9",
    ),
    "Visayas": (
        122,
        14,
        "N15E120",
        120,
        15,
        "219d5232373f911caac573fa82c1f39f7277041ad89cc547ab5cba193aa5b495",
    ),
}
N = 360
SIDE = N + 2
SLOTS = 24


def build(raw, assets, report):
    report.mkdir(exist_ok=True, parents=True)
    raw.mkdir(exist_ok=True, parents=True)
    folder = assets / "tiles"
    folder.mkdir(exist_ok=True, parents=True)
    coverage = []
    manifest = []
    for region, (west, north, tag, x0, y0, digest) in REGIONS.items():
        path = raw / (tag + ".tif")
        url = URL.replace("N30E075", tag)
        if not path.exists():
            with urlopen(url, timeout=120) as stream:
                path.write_bytes(stream.read())
        if sha256_file(path) != digest:
            raise ValueError(path)
        with Image.open(path) as im:
            if (
                im.tag_v2[33922][3:5] != (x0, y0)
                or im.size != (3600, 3600)
                or not np.allclose(im.tag_v2[33550][:2], 1 / 240)
            ):
                raise ValueError("Unexpected registration")
            x, y = (west - x0) * 240, (y0 - north) * 240
            z = np.asarray(im.crop((x, y, x + 4 * N, y + 4 * N)), "f4")
        if not np.isfinite(z).all() or abs(z).max() > 12000:
            raise ValueError("NoData")
        coverage.append(
            [
                region,
                west,
                north - 6,
                west + 6,
                north,
                tag,
                21,
                15,
                round(float(z.min()), 2),
                round(float(z.max()), 2),
                round(float((z < 0).mean()), 4),
                digest,
            ]
        )
        for level, offset in enumerate((0, 1, 5)):
            dim = 2**level
            step = 4 // dim
            a = z.reshape(N * dim, step, N * dim, step).mean(axis=(1, 3))
            padded = np.pad(np.rint(a).astype("i4") + 32768, 1, mode="edge").astype(
                "u2"
            )
            for i in range(dim**2):
                x, y = i % dim * N, i // dim * N
                tile = folder / f"{region}_{offset + i}.png"
                Image.fromarray(padded[y : y + SIDE, x : x + SIDE]).save(tile)
                manifest.append(
                    dict(
                        asset_id=tile.stem,
                        path="tiles/" + tile.name,
                        provider="NOAA NCEI",
                        credit=CREDIT,
                        license="CC0-1.0",
                        download_url=url,
                        original_sha256=digest,
                        output_sha256=sha256_file(tile),
                        size_bytes=tile.stat().st_size,
                        lod=level,
                        resolution_arcsec=15 * step,
                        west=west + 6 * (i % dim) / dim,
                        north=north - 6 * (i // dim) / dim,
                        span_deg=6 / dim,
                        encoding="PNG u16 metres +32768; cell centres; 1px gutter",
                    )
                )
    with (report / "TERRAIN_REGION_COVERAGE.csv").open("w", newline="") as f:
        csv.writer(f).writerows(
            [
                [
                    "region",
                    "west",
                    "south",
                    "east",
                    "north",
                    "source",
                    "tiles",
                    "best_arcsec",
                    "min_m",
                    "max_m",
                    "negative_fraction",
                    "sha256",
                ],
                *coverage,
            ]
        )
    (report / "tiles.json").write_text(json.dumps(manifest, indent=2))
    (folder / "index.json").write_text(
        json.dumps(
            {Path(i["path"]).stem: i["output_sha256"] for i in manifest}, sort_keys=True
        )
    )


def decode(im, index, region):
    if im.size != (SIDE, SIDE):
        raise ValueError("tile size")
    z = np.asarray(im, "f4") - 32768
    dim = 1 if index == 0 else 2 if index < 5 else 4
    row = (index - (0, 1, 5)[int(math.log2(dim))]) // dim
    lat = REGIONS[region][1] - (row + (np.arange(SIDE) - 0.5) / N) * 6 / dim
    metres = 111195 * 6 / dim / N
    sy, sx = np.gradient(z)
    sx /= metres * np.cos(np.radians(lat))[:, None]
    sy /= metres
    return (
        np.stack((z * 0.001, sx, sy, np.hypot(sx, sy)), axis=-1).astype("f2").tobytes()
    )


def select(yaw, pitch, d, w, h, quality):
    """Conservative local footprint, with the camera facing down the radial vector."""
    if d >= 0.28 or not quality or w / h >= 3:
        return None, {}, 0
    radius = math.degrees(math.atan(0.49 * d)) * 1.12
    lon_span = radius * w / h / max(0.25, math.cos(math.radians(pitch)))

    def distance(r):
        west, north = REGIONS[r][:2]
        return math.hypot((yaw - west - 3) / lon_span, (pitch - north + 3) / radius)

    region = min(REGIONS, key=distance)
    west, north = REGIONS[region][:2]
    # Approximate footprint of one root sample in screen pixels.
    error = h * math.radians(6 / N) / (d * 0.828427)
    visible = {}
    for level, offset in enumerate((0, 1, 5)):
        if level and error < 0.85 * 2 ** (level - 1):
            break
        dim = 2**level
        for i in range(dim**2):
            x = west + (i % dim + 0.5) * 6 / dim
            y = north - (i // dim + 0.5) * 6 / dim
            if (
                abs(y - pitch) <= radius + 3 / dim
                and abs(x - yaw) <= lon_span + 3 / dim
            ):
                visible[offset + i] = (level, math.hypot(x - yaw, y - pitch))
    return (region if visible else None), visible, error


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for key in ("raw", "assets", "report"):
        p.add_argument("--" + key, type=Path, required=True)
    build(**vars(p.parse_args()))
