"""Build the optional 15 arc-second, 80E–90E / 24N–30N detail tile."""

import argparse
import json
from pathlib import Path
from urllib.request import urlopen

import numpy as np
from PIL import Image

from game.geo.schema import sha256_file

URL = "https://www.ngdc.noaa.gov/mgg/global/relief/ETOPO2022/data/15s/15s_surface_elev_gtif/ETOPO_2022_v1_15s_N30E075_surface.tif"
DIGEST = "cbb763175d331ed0222da35f357d3837aa8218aeda72e586974ef2a53f9027d4"
CREDIT = "NOAA National Centers for Environmental Information. 2022: ETOPO 2022 15 Arc-Second Global Relief Model. NOAA National Centers for Environmental Information. https://doi.org/10.25921/fd45-gt74 . Accessed 2026-12-12."


def build(raw, assets, report):
    if not raw.is_file():
        raw.parent.mkdir(parents=True, exist_ok=True)
        with urlopen(URL, timeout=120) as response:
            raw.write_bytes(response.read())
    if sha256_file(raw) != DIGEST:
        raise ValueError("Unexpected NOAA source digest")
    with Image.open(raw) as im:
        if (
            im.tag_v2[33922][3:5] != (75.0, 30.0)
            or im.size != (3600, 3600)
            or not np.allclose(im.tag_v2[33550][:2], 1 / 240)
        ):
            raise ValueError("registration")
        h = np.asarray(im.crop((1200, 0, 3600, 1440)))
    path = assets / "earth/himalaya.png"
    path.parent.mkdir(exist_ok=True, parents=True)
    Image.fromarray((np.rint(h) + 32768).astype("u2")).save(path)
    record = dict(
        body_id="earth",
        asset_id="earth.himalaya",
        path="earth/himalaya.png",
        source_page_url="https://www.ncei.noaa.gov/products/etopo-global-relief-model",
        download_url=URL,
        provider="NOAA",
        author="NOAA NCEI",
        credit=CREDIT,
        license="CC0-1.0",
        license_url="https://www.ncei.noaa.gov/metadata/geoportal/rest/metadata/item/gov.noaa.ngdc.mgg.dem%3Aetopo_2022/html",
        redistribution_status="CC0",
        original_sha256=DIGEST,
        output_sha256=sha256_file(path),
        original_units="metres",
        original_bytes=raw.stat().st_size,
        original_format="GeoTIFF float32",
        coordinate_system="cell centres 80..90E 30..24N, 15 arcsec",
        provenance="compiled DEM, rounded integer m +32768",
        conversion_tool="gfx_lab.detail v1",
        triangles=None,
        texture_resolution=[2400, 1440],
        size_bytes=path.stat().st_size,
        validation="SHA256, GeoTIFF bounds, cell size",
    )
    report.mkdir(exist_ok=True, parents=True)
    (report / "detail.json").write_text(json.dumps([record], indent=2), encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--raw", type=Path, default=Path("../raw-terrain/himalaya.tif"))
    parser.add_argument("--assets", type=Path, default=Path("../assets"))
    parser.add_argument("--report", type=Path, default=Path("../review"))
    build(**vars(parser.parse_args()))
