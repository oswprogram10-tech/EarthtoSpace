"""Render longitude aliases and pole-crossing footprints at fixed quality."""

import argparse, hashlib, sys
from pathlib import Path
import moderngl, numpy as np
from PIL import Image
from game.renderer.globe.camera import unit_of_latlon
from game.renderer.globe.picking import dense_at_latlon
from .scene import Scene, View
from .evidence import write


def run(out):
    out.mkdir(exist_ok=True, parents=True)
    c = moderngl.create_standalone_context(
        require=330, **({"backend": "egl"} if sys.platform == "linux" else {})
    )
    s = Scene(c)
    size = (641, 481)
    rows = []
    for lat in (-89.9, -89, -85, 66, 79, 85, 89, 89.9):
        for yaw in (-180, -179.8, 0, 18, 179.8, 180):
            v = View(
                pitch=lat,
                yaw=yaw,
                light=156,
                quality=2,
                exaggeration=1.0,
                distance=0.056,
                clouds=False,
                labels=False,
            )
            f = s.settle(v, size)
            rgb = f.read()
            hit = f.read(attachment=1, components=4)
            ids = np.frombuffer(hit, "u1").reshape(-1, 4)
            uid, y, x, m = s.sample(320, 240)
            error = np.linalg.norm(unit_of_latlon(y, x) - unit_of_latlon(lat, yaw))
            holes = int((ids[:, 3] != 255).sum())
            assert uid == dense_at_latlon(y, x, s.dense)
            assert (
                not holes
                and error < 0.0015
                and not s.issues
                and c.error == "GL_NO_ERROR"
            )
            if yaw == -180:
                anchor = (rgb, hit)
            changed = (
                sum(
                    int(
                        np.count_nonzero(
                            np.frombuffer(a, "u1") != np.frombuffer(b, "u1")
                        )
                    )
                    for a, b in zip((rgb, hit), anchor)
                )
                if yaw == 180
                else ""
            )
            if yaw == 180:
                assert not changed
            if (lat, yaw) in ((-89.9, 180), (89.9, 180), (66, 180), (79, 18)):
                Image.frombytes("RGB", size, rgb).transpose(
                    Image.Transpose.FLIP_TOP_BOTTOM
                ).save(out / f"lat_{lat}.png")
            rows.append(
                dict(
                    lat=lat,
                    lon=yaw,
                    site=s.region or "global",
                    tiles=s.tile_count,
                    pick_lat=y,
                    pick_lon=x,
                    dense_id=uid,
                    chord_error=error,
                    uncovered=holes,
                    alias_byte_mismatch=changed,
                    rgb_sha256=hashlib.sha256(rgb).hexdigest(),
                    hit_sha256=hashlib.sha256(hit).hexdigest(),
                )
            )
            write(out / "polar.csv", rows)
    s.release()
    c.release()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    run(**vars(p.parse_args()))
