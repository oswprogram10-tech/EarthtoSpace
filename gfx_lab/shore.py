"""Build regional coverage from Natural Earth 1:10m land polygons, without
modifying any geographic or political lookup table. Offline, requires pyshp.
"""

import argparse, json
from pathlib import Path
from urllib.request import urlopen
import numpy as np
from PIL import Image, ImageDraw
from game.geo.schema import sha256_file
from .tiles import REGIONS, N, SIDE

URL = "https://naturalearth.s3.amazonaws.com/10m_physical/ne_10m_land.zip"
SHA = "e547d749445eaa0964aba76738090ec88f5e63c4585122170f98c67a7ea922dc"


def build(raw, assets, report):
    import shapefile as sf

    raw.mkdir(exist_ok=True, parents=True)
    p = raw / "ne_10m_land.zip"
    if not p.exists():
        with urlopen(URL, timeout=120) as f:
            p.write_bytes(f.read())
    if sha256_file(p) != SHA:
        raise ValueError(p)
    rings = []
    with sf.Reader(str(p)) as shapes:
        for polygon in shapes.iterShapes():
            pts = np.asarray(polygon.points)
            for ring in np.split(pts, polygon.parts[1:]):
                area = sf.signed_area(ring.tolist())
                left, bottom = ring.min(axis=0)
                right, top = ring.max(axis=0)
                rings.append(
                    (abs(area), 255 if area < 0 else 0, ring, left, bottom, right, top)
                )
    rings.sort(key=lambda r: -r[0])
    dest = assets / "shore"
    dest.mkdir(exist_ok=True, parents=True)
    manifest = []
    for name, (west, north, *_) in REGIONS.items():
        res = N * 4 * 4
        im = Image.new("L", (res, res))
        pen = ImageDraw.Draw(im)
        for _, fill, ring, x0, y0, x1, y1 in rings:
            if y0 > north or y1 < north - 6:
                continue
            for offset in (0, 360) if west + 6 > 180 else (0,):
                if x0 + offset > west + 6 or x1 + offset < west:
                    continue
                pts = (ring - [west - offset, north]) * [res / 6, -res / 6]
                pen.polygon(pts.ravel().tolist(), fill=fill)
        for level, start in enumerate((0, 1, 5)):
            dim = 2**level
            masks = np.pad(
                np.asarray(im.resize((N * dim, N * dim), Image.Resampling.BOX)),
                1,
                mode="edge",
            )
            for i in range(dim * dim):
                x, y = i % dim * N, i // dim * N
                path = dest / f"{name}_{start + i}.png"
                Image.fromarray(masks[y : y + SIDE, x : x + SIDE]).save(path)
                manifest.append(
                    dict(
                        asset_id="shore_" + path.stem,
                        path="shore/" + path.name,
                        provider="Natural Earth",
                        license="Public domain",
                        credit="Made with Natural Earth",
                        terms="https://www.naturalearthdata.com/about/terms-of-use/",
                        download_url=URL,
                        original_sha256=SHA,
                        output_sha256=sha256_file(path),
                        size_bytes=path.stat().st_size,
                        encoding="land coverage 0..255, 4x4 supersampling at finest LOD",
                        lod=level,
                    )
                )
        print(name, round(float(masks.mean() / 255), 5))
    report.mkdir(exist_ok=True, parents=True)
    (report / "shore.json").write_text(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for k in ("raw", "assets", "report"):
        p.add_argument("--" + k, type=Path, required=True)
    build(**vars(p.parse_args()))
