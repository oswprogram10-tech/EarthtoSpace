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
    "Svalbard": (
        15,
        82,
        "N90E015",
        15,
        90,
        "294d1f4b6948728fbb9a7ad944a4e601d5b7442a953a5a490d433c26751e2cff",
    ),
    "Bering": (
        177,
        69,
        "N75E165",
        165,
        75,
        "4f594109f5715018ac9375ab471b91e29ecfed562ae366b2553980da51937ee9",
    ),
}
# The Bering root crosses +180, stitch cell-centred samples BEFORE filtering.
EAST_HALF = (
    "N75W180",
    -180,
    75,
    "35ac9a94ad05dd037f32958a25dbbdbc3c1410a85c064b2e195d1324c202654c",
)
ALPS_SOUTH = (
    "N45E000",
    0,
    45,
    "86f7ba59e904807fee7e035ada1ad8e761fd89d658574e91efa9e0e727f8d5d0",
)
N = 360
SIDE = N + 2
SLOTS = 24


def source_pixels(raw, source, west, north, width, height=4 * N):
    tag, x0, y0, digest = source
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
        if x < 0 or y < 0 or x + width > 3600 or y + height > 3600:
            raise ValueError("Outside source grid")
        z = np.asarray(im.crop((x, y, x + width, y + height)), "f4")
    return z, url


def build(raw, assets, report):
    report.mkdir(exist_ok=True, parents=True)
    raw.mkdir(exist_ok=True, parents=True)
    folder = assets / "tiles"
    folder.mkdir(exist_ok=True, parents=True)
    coverage = []
    manifest = []
    for region, (west, north, tag, x0, y0, digest) in REGIONS.items():
        source = (tag, x0, y0, digest)
        split = west + 6 > 180
        height = min(4 * N, (15 + north - y0) * 240)
        z, url = source_pixels(
            raw, source, west, north, 2 * N if split else 4 * N, height
        )
        if height < 4 * N:
            south, url2 = source_pixels(
                raw, ALPS_SOUTH, west, y0 - 15, 4 * N, 4 * N - height
            )
            z = np.concatenate([z, south])
            url = [url, url2]
            tag += "+" + ALPS_SOUTH[0]
            digest = [digest, ALPS_SOUTH[-1]]
        if split:
            east, url2 = source_pixels(raw, EAST_HALF, -180, north, 2 * N)
            z = np.concatenate([z, east], axis=1)
            url = [url, url2]
            tag += "+" + EAST_HALF[0]
            digest = [digest, EAST_HALF[-1]]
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
            padded = np.pad(np.rint(a).astype("i4") + 32768, 2, mode="edge").astype(
                "u2"
            )
            for i in range(dim**2):
                x, y = i % dim * N, i // dim * N
                tile = folder / f"{region}_{offset + i}.png"
                Image.fromarray(padded[y : y + SIDE + 2, x : x + SIDE + 2]).save(tile)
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
                        encoding="PNG u16 metres +32768; cell centres; 2px gutter (central differences + bilinear)",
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


def decode(im, index, region, shore=None):
    halo = im.size == (SIDE + 2, SIDE + 2)
    if not halo and im.size != (SIDE, SIDE):
        raise ValueError("tile size")
    z = np.asarray(im, "f4") - 32768
    dim = 1 if index == 0 else 2 if index < 5 else 4
    row = (index - (0, 1, 5)[int(math.log2(dim))]) // dim
    lat = REGIONS[region][1] - (row + (np.arange(SIDE) - 0.5) / N) * 6 / dim
    metres = 111195 * 6 / dim / N
    sy, sx = np.gradient(z)
    if halo:
        # Take the gradient before removing the extra source halo.
        z, sy, sx = (a[1:-1, 1:-1] for a in (z, sy, sx))
    # Gaussian metric at a cell centre. At the pole use the innermost
    # half cell (longitude has no unique direction exactly at the pole).
    limit = 90 - 3 / dim / N
    sx /= metres * np.cos(np.radians(lat.clip(-limit, limit)))[:, None]
    sy /= metres
    if shore is not None and (shore.size != (SIDE, SIDE) or shore.mode != "L"):
        raise ValueError("Invalid shore tile")
    alpha = np.asarray(shore, "f4") / 255 if shore is not None else np.full_like(z, -1)
    return np.stack((z * 0.001, sx, sy, alpha), axis=-1).astype("f2").tobytes()


def wrap(angle):
    return (angle + 180) % 360 - 180


class RegionIndex:
    """6 degree bins of root centres. Longitude wraps, latitude terminates."""

    def __init__(self, regions):
        self.centres = {
            key: (wrap(v[0] + 3), v[1] - 3, i)
            for i, (key, v) in enumerate(regions.items())
        }
        self.bins = {}
        for key, (x, y, _) in self.centres.items():
            self.bins.setdefault((math.floor(x / 6), math.floor(y / 6)), []).append(key)

    def candidates(self, x, y, w, h):
        x = wrap(x)
        lo = math.floor((x - w - 3) / 6)
        hi = min(lo + 59, math.floor((x + w + 3) / 6))
        for j in range(math.floor((y - h - 3) / 6), math.floor((y + h + 3) / 6) + 1):
            for i in range(lo, hi + 1):
                yield from self.bins.get(((i + 30) % 60 - 30, j), ())

    def closest(self, x, y, w, h, linear=False):
        keys = self.centres if linear else self.candidates(x, y, w, h)
        best = (math.inf, math.inf)
        match = None
        for key in keys:
            cx, cy, i = self.centres[key]
            dx, dy = abs(wrap(cx - x)), abs(cy - y)
            if dx <= w + 3 and dy <= h + 3:
                score = (math.hypot(dx / w, dy / h), i)
                if score < best:
                    best, match = score, key
        return match


INDEX = RegionIndex(REGIONS)


def footprint(pitch, d, aspect):
    radius = math.degrees(math.atan(0.49 * d)) * 1.12
    # Cover the furthest latitude. A cap touching a pole spans all meridians.
    edge = min(90, abs(pitch) + radius)
    return (
        180 if edge == 90 else min(180, radius * aspect / math.cos(math.radians(edge)))
    ), radius


def select(yaw, pitch, d, w, h, quality):
    """Conservative local footprint, with the camera facing down the radial vector."""
    if d >= 0.28 or not quality or w / h >= 3:
        return None, {}, 0
    lon_span, radius = footprint(pitch, d, w / h)
    region = INDEX.closest(yaw, pitch, lon_span, radius)
    if region is None:
        return None, {}, 0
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
                and abs(wrap(x - yaw)) <= lon_span + 3 / dim
            ):
                visible[offset + i] = (level, math.hypot(wrap(x - yaw), y - pitch))
    return (region if visible else None), visible, error


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for key in ("raw", "assets", "report"):
        p.add_argument("--" + key, type=Path, required=True)
    build(**vars(p.parse_args()))
