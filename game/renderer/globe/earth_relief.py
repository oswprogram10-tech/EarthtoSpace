"""Offline ETOPO R1 hillshade compiler and bounded Earth texture windows.

python -m game.renderer.globe.earth_relief SOURCE_DIRECTORY NEW_DIRECTORY
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import struct
import zipfile
from pathlib import Path

import numpy as np

MANIFEST = "Earth-Relief-R1-manifest.json"
DIGEST = "f4a55fc9ad71b10909763696693a5b99f692903cd5418e7e52aabb56a4c66b43"
LOG = logging.getLogger(__name__)


def shade(data, level, row, col, metres=False):
    """Metric central differences from ETD1 sample centres including adjacent halos."""
    n = 900 // level
    if len(data) != 12 + 2 * (n + 2)**2 or struct.unpack_from("<4sHHHH", data) != (b"ETD1", level, row, col, n):
        raise ValueError("Wrong R1 tile or header")
    z = np.frombuffer(data, "<i2", offset=12).reshape(n + 2, n + 2).astype("f4")
    if metres:
        return np.ascontiguousarray(z[1:-1, 1:-1], dtype="<f2")
    lat = 90 - (row + (np.arange(n, dtype="f4") + .5) / n) * 15
    span = 2 * 1853.25 * level
    east = (z[1:-1, 2:] - z[1:-1, :-2]) / (span * np.maximum(.04, np.cos(np.radians(lat[:, None]))))
    north = (z[:-2, 1:-1] - z[2:, 1:-1]) / span
    # NW raking light, bounded contrast. No displacement or water inference.
    light = np.tanh(5 * (east - north)) * .38 - np.minimum(.14, .85 * (east**2 + north**2))
    light += .07 * np.tanh(z[1:-1, 1:-1] / 2100)
    return np.rint(128 + light * 212).clip(1, 255).astype("u1")


def checked(path, size, digest):
    with path.open("rb") as f:
        data = f.read(size + 1)
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Invalid relief file {path.name}")
    return data


def compile_pack(source, dest, metres=False):
    import io

    meta = json.loads(checked(source / MANIFEST, 9924, DIGEST))
    available = [f for f in meta["files"] if (source / f["file"]).is_file()]
    if sum(f["arc_min"] == 4 for f in available) != 12:
        raise ValueError("Install all twelve L4 rows")
    dest.mkdir(parents=True, exist_ok=False)
    ext = "f16" if metres else "r8"
    world = np.empty((2700, 5400), "<f2" if metres else "u1")
    hashes = {}
    for item in available:
        level, row = item["arc_min"], (90 - item["lat_north"]) // 15
        n = 900 // level
        blob = checked(source / item["file"], item["bytes"], item["sha256"])
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            for col in range(24):
                tile = shade(z.read(f"L{level}/{row:02}/{col:02}.etd"), level, row, col, metres)
                if level == 4:
                    world[row*n:(row+1)*n, col*n:(col+1)*n] = tile
                else:
                    name = f"{level}-{row}-{col}.{ext}"
                    (dest / name).write_bytes(tile.tobytes())
                    hashes[name] = hashlib.sha256(tile).hexdigest()
    (dest / f"world.{ext}").write_bytes(world.tobytes())
    hashes[f"world.{ext}"] = hashlib.sha256(world).hexdigest()
    (dest / ("r2.json" if metres else "r1.json")).write_text(json.dumps({"source": DIGEST, "hashes": hashes}), encoding="utf8")


def window_key(snapshot):
    return int((snapshot.yaw_deg + 180) % 360 // 15), min(11, int((90 - snapshot.pitch_deg) // 15))


class Relief:
    """R8 global field plus two moving 45-degree RG8 windows. No mesh seams."""

    def __init__(self, ctx, metres=False):
        self.metres = metres
        self.ext = ext = "f16" if metres else "r8"
        self.ctx = ctx
        self.textures = {}
        self.key = None
        self.loaded = {}
        self.pending = None
        self.pool = None
        self.failed = set()
        self.rows = {}
        path = os.environ.get("ETS_EARTH_MESH_R2" if metres else "ETS_EARTH_RELIEF_R1")
        if not path:
            return
        try:
            self.root = Path(path)
            with (self.root / ("r2.json" if metres else "r1.json")).open("rb") as f:
                meta = json.loads(f.read(100000))
            if meta["source"] != DIGEST or not isinstance(meta["hashes"], dict):
                raise ValueError("Wrong pack")
            self.hashes = meta["hashes"]
            for level in (2, 1):
                self.rows[level] = {r for r in range(12)
                                    if all(f"{level}-{r}-{c}.{ext}" in self.hashes for c in range(24))}
            self.upload(4, (5400, 2700), self.read(f"world.{ext}", 5400 * 2700 * (2 if metres else 1)))
        except Exception as exc:
            LOG.warning("Earth relief disabled: %s", exc)
            self.release()

    def read(self, name, size):
        return checked(self.root / name, size, self.hashes[name])

    def upload(self, level, size, data):
        import moderngl

        if level not in self.textures:
            self.textures[level] = self.ctx.texture(size, 1 if level == 4 else 2, dtype="f2" if self.metres else "f1")
        tex = self.textures[level]
        tex.write(data)
        tex.repeat_x = level == 4
        tex.repeat_y = False
        if self.metres:
            tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
            return
        tex.build_mipmaps(max_level=8 if level == 4 else 5)
        tex.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)

    def patch(self, level, x, y):
        # Premultiplied shade and coverage. Fade to coarser relief beside missing rows.
        n = 900 // level
        ext = self.ext
        dtype = "<f2" if self.metres else "u1"
        result = np.zeros((3*n, 3*n, 2), dtype=dtype)
        rows = self.rows[level]
        ramp = np.linspace(0, 255, n // 15, dtype="u1")
        for j, row in enumerate(range(y-1, y+2)):
            if row not in rows:
                continue
            band = result[j*n:(j+1)*n]
            for i, col in enumerate(range(x-1, x+2)):
                data = self.read(f"{level}-{row}-{col%24}.{ext}", n*n * np.dtype(dtype).itemsize)
                band[:, i*n:(i+1)*n, 0] = np.frombuffer(data, dtype).reshape(n, n)
            band[:, :, 1] = 1 if self.metres else 255
            for side in (-1, 1):
                if row + side not in rows:
                    edge = band[::-side][:len(ramp)]
                    if self.metres:
                        edge *= ramp[:, None, None].astype("f4") / 255
                        continue
                    edge[:, :, 1] = ramp[:, None]
                    edge[:, :, 0] = (edge[:, :, 0].astype("u2") * ramp[:, None] + 127) // 255
        return result

    def near(self, level, key):
        return any(abs(row - key[1]) <= 1 for row in self.rows[level])

    def bind(self, prog, snap):
        if 4 not in self.textures:
            return
        key = window_key(snap)
        # Half a degree of hysteresis keeps a border drag from reloading every frame.
        # Even at 8 degrees from the cache centre, the 14-degree fade fits inside 22.5.
        if self.key is not None:
            cx, cy = self.key
            dx = (snap.yaw_deg - (cx*15 - 172.5) + 180) % 360 - 180
            if abs(dx) <= 8 and abs(snap.pitch_deg - (82.5 - cy*15)) <= 8:
                key = self.key
        # Only one patch in flight. Never wait on disk or queue a backlog during drags.
        # Only the render thread touches GL. Stale results cannot replace the current view.
        self.key = key
        if self.pending is not None:
            level, where, future = self.pending
            if future.done():
                self.pending = None
                if where == key and snap.distance < .65:
                    try:
                        patch = future.result()
                        self.upload(level, patch.shape[:2], patch)
                        self.loaded[level] = key
                    except Exception as exc:
                        LOG.warning("Disabling L%s detail: %s", level, exc)
                        self.failed.add(level)
                        if level in self.textures:
                            self.textures.pop(level).release()
        if self.pending is None and snap.distance < .65:
            for level in (2, 1):
                if level in self.failed or self.loaded.get(level) == key or not self.near(level, key):
                    continue
                if self.pool is None:
                    from concurrent.futures import ThreadPoolExecutor
                    self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="earth-r1")
                self.pending = level, key, self.pool.submit(self.patch, level, *key)
                break
        prog["u_r1_center"].value = (snap.yaw_deg, snap.pitch_deg, snap.distance)
        prog["u_r1_origin"].value = (key[0]*15 - 172.5, 82.5 - key[1]*15)
        mask = 0
        for unit, level in enumerate((4, 2, 1), 7):
            if level in self.textures and (level == 4 or (snap.distance < .65 and self.loaded.get(level) == key)):
                self.textures[level].use(unit)
                mask |= level
        prog["u_r1"].value = mask

    def release(self):
        if self.pool is not None:
            self.pool.shutdown(wait=False, cancel_futures=True)
            self.pool = None
            self.pending = None
        for tex in self.textures.values():
            tex.release()
        self.textures.clear()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--metres", action="store_true", help="Build separate FP16 mesh cache")
    args = parser.parse_args()
    compile_pack(args.source, args.destination, args.metres)
