"""Offscreen globe drawing benchmark (M4-1).

    .venv/Scripts/python tools/bench_globe.py                 # real earth map (assets/maps/earth)
    .venv/Scripts/python tools/bench_globe.py --synthetic     # synthetic contract map
    .venv/Scripts/python tools/bench_globe.py --geo-dir DIR --frames 300 --size 1600x900

Draws `frames` frames per zoom level (slowly rotating camera) into a standalone OpenGL 3.3 context and
prints mean / P95 GPU frame time (glFinish after each frame) and the texture upload times. Labels are
QPainter work and are not part of this number (see the real-window check for whole-frame times).
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import moderngl  # noqa: E402
import numpy as np  # noqa: E402

from game.geo.fixtures import write_synthetic_geo  # noqa: E402
from game.geo.schema import dense_id_map, load_geo  # noqa: E402
from game.renderer.globe.camera import CameraSnapshot  # noqa: E402
from game.renderer.globe.gpu import GlobeRenderer, province_fill, province_info  # noqa: E402
from game.themes.loader import ThemeRegistry  # noqa: E402

LEVELS = ((0, 2.2), (1, 1.0), (2, 0.35), (3, 0.12))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--geo-dir", type=Path, default=ROOT / "assets" / "maps" / "earth")
    ap.add_argument("--synthetic", action="store_true")
    ap.add_argument("--frames", type=int, default=300)
    ap.add_argument("--size", default="1600x900")
    a = ap.parse_args()
    W, H = (int(v) for v in a.size.lower().split("x"))
    if a.synthetic:
        tmp = Path(tempfile.mkdtemp())
        write_synthetic_geo(tmp)
        geo_dir = tmp
    else:
        geo_dir = a.geo_dir
    t0 = time.perf_counter()
    geo, uid_map = load_geo(geo_dir)
    dense = dense_id_map(uid_map, geo)
    load_ms = (time.perf_counter() - t0) * 1000
    ctx = moderngl.create_standalone_context(require=330)
    r = GlobeRenderer(ctx)
    r.set_geo(geo, dense)
    style = ThemeRegistry().default_style()
    r.set_paper(style.paper_texture)
    p = geo.n_provinces
    rng = np.random.default_rng(0)
    pri = np.arange(p, dtype=np.int32)
    rgba = np.concatenate([rng.uniform(0.2, 0.9, (p, 3)), np.ones((p, 1))], 1).astype(np.float32)
    owner = (np.arange(p) // 30).astype(np.int32)
    t1 = time.perf_counter()
    colors, info = province_fill(style, geo, pri, rgba), province_info(geo, pri, owner)
    r.set_province_state(colors, info)
    ctx.finish()
    state_ms = (time.perf_counter() - t1) * 1000
    fbo = ctx.simple_framebuffer((W, H), components=4)
    print(f"map={geo.map_id} {geo.width}x{geo.height} provinces={p} gl={ctx.info.get('GL_RENDERER')} size={W}x{H}")
    print(f"load_geo_ms={load_ms:.0f} id_texture_upload_ms={r.upload_ms:.1f} province_state_upload_ms={state_ms:.1f}")
    for level, dist in LEVELS:
        times = []
        for i in range(a.frames + 10):
            snap = CameraSnapshot(yaw_deg=-30 + i * 0.4, pitch_deg=35.0, distance=dist)
            s = time.perf_counter()
            r.render(fbo, (0, 0, W, H), snap, style, level)
            ctx.finish()
            if i >= 10:  # warm-up excluded
                times.append((time.perf_counter() - s) * 1000)
        t = np.array(times)
        print(f"lod={level} distance={dist}: mean={t.mean():.2f}ms p95={np.percentile(t, 95):.2f}ms max={t.max():.2f}ms frames={len(t)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
