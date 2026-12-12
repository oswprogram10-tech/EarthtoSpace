"""Quantify marker picks, wheel anchoring, clipping and replacement traces."""

import argparse, math
from pathlib import Path
import numpy as np
from game.renderer.globe.camera import (
    latlon_at_ndc,
    unit_of_latlon,
    clip_planes,
    CameraSnapshot,
)
from . import orbits, reference, scene
from .stream import Cache
from .evidence import write
from .tiles import select, REGIONS


def run(out):
    out.mkdir(parents=True, exist_ok=True)
    results = []
    for name, cls in (("before", reference.View), ("after", scene.View)):
        for pitch in (-84, -70, 0, 70, 84):
            errors = []
            for x in (-0.37, 0.31):
                for y in (-0.24, 0.23):
                    v = cls(yaw=179.9, pitch=pitch, distance=0.22)
                    cursor = x, y
                    anchor = unit_of_latlon(*latlon_at_ndc(v.snap(), *cursor, 1.6))
                    for d in np.r_[
                        np.geomspace(0.22, 0.04, 48), np.geomspace(0.04, 0.22, 48)
                    ]:
                        v.zoom(d, cursor, 1.6)
                        p = unit_of_latlon(*latlon_at_ndc(v.snap(), *cursor, 1.6))
                        errors.append(
                            math.degrees(2 * math.asin(np.linalg.norm(p - anchor) / 2))
                        )
            results.append(
                dict(
                    version=name,
                    pitch=pitch,
                    anchors=len(errors),
                    max_deg=max(errors),
                    p95_deg=np.percentile(errors, 95),
                )
            )
    write(out / "cursor.csv", results)
    rows = []
    for width, height in [(360, 640), (640, 360), (1280, 720), (1920, 1080)]:
        delta = []
        misses = tests = 0
        worst = 0
        for name in orbits.BODIES:
            for d in np.geomspace(0.04, orbits.OVERVIEW, 144):
                disks, _ = orbits.layout(name, d, width, height)
                for b in disks:
                    if 0 <= b.x < width and 0 <= b.y < height:
                        tests += 1
                        misses += orbits.pick(disks, b.x, b.y) != b.name
                    delta.append(
                        max(
                            abs(np.array([b.x, b.y]) - np.array([b.x, b.y], dtype="f4"))
                        )
                    )
                    local = math.hypot(1.0, height * orbits.FOCAL / b.r) - 1.0
                    near, far = clip_planes(CameraSnapshot(0, 0, local))
                    worst = max(worst, far / near)
                    assert near < local and far > local + 2
        rows.append(
            dict(
                width=width,
                height=height,
                picks=tests,
                misses=misses,
                float32_max_px=max(delta),
                max_far_near=worst,
            )
        )
    write(out / "navigation.csv", rows)
    rows = []
    for policy in ("lru", "visible"):
        for cap in (8, 16, 24):
            c = Cache(cap, policy)
            for west, north, *_ in list(REGIONS.values()) * 4:
                for x in np.linspace(west + 0.5, west + 5.5, 8):
                    r, visible, e = select(x, north - 2, 0.047, 960, 540, 2)
                    keys = [(r, i) for i in visible]
                    for k in keys:
                        if c.lookup(k) is None:
                            c.reserve(1, set(), set(keys))
                            c.put(k, 1, 1)
            rows.append(
                dict(
                    policy=policy,
                    slots=cap,
                    hits=c.hits,
                    misses=c.misses,
                    evictions=c.evictions,
                    hit_fraction=c.hits / (c.hits + c.misses),
                )
            )
    write(out / "replacement.csv", rows)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    run(**vars(p.parse_args()))
