"""M5-D detail map R2: like-for-like draw-work comparison (offscreen, standalone GL).

Same scene, same camera presets as tools/m5d_detail_capture.py, same size, same GL context. The only
difference is one renderer switch: frustum culling off vs on. For each view it reports triangles, draw calls,
instances and the median frame time of N frames, and checks that the two images are pixel-identical (the
culling may skip only what cannot be seen). Frame times are this machine's GL (in the cloud: llvmpipe software
rendering), not a native GPU.

    .venv/Scripts/python tools/m5d_detail_perf.py --out OUT [--size 646x754] [--frames 7]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.m5d_detail_capture import PRESETS, YAW  # noqa: E402


def camera_for(r, sc, name: str, preset: dict):
    cam = r.default_camera()
    hs = sc.raw["houses"]
    if name == "near":
        cx = sum(h["x"] for h in hs) / len(hs)
        cy = sum(h["y"] for h in hs) / len(hs)
        hc = min(hs, key=lambda h: (h["x"] - cx) ** 2 + (h["y"] - cy) ** 2)
        cam.tx, cam.tz = hc["x"], hc["y"]
    else:
        cam.tx, cam.tz = sc.anchor
    cam.ty = sc.height_at(cam.tx, cam.tz)
    cam.distance, cam.pitch_deg, cam.yaw_deg = preset["distance"], preset["pitch_deg"], YAW.get(sc.id, 200.0)
    return cam


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--size", default="646x754")
    ap.add_argument("--frames", type=int, default=7)
    ap.add_argument("--scenes", type=Path, default=ROOT / "local_data" / "m5d_detail_scenes")
    ap.add_argument("--kit", type=Path, default=ROOT / "local_data" / "m5d_detail_kit")
    a = ap.parse_args()
    import moderngl

    from game.renderer.detail_map.renderer import DetailRenderer
    from game.renderer.detail_map.scene import load_scene

    W, H = (int(v) for v in a.size.split("x"))
    try:
        ctx = moderngl.create_standalone_context(require=330, backend="egl")
    except Exception:
        ctx = moderngl.create_standalone_context(require=330)
    fbo = ctx.framebuffer(color_attachments=[ctx.texture((W, H), 4)], depth_attachment=ctx.depth_texture((W, H)))
    summary = json.loads((a.scenes / "summary.json").read_text(encoding="utf-8"))
    rep = {"gl": ctx.info["GL_RENDERER"], "size": [W, H], "frames": a.frames, "views": {}}
    for sid in sorted(summary["states"]):
        sc = load_scene(a.scenes, a.kit, sid)
        for name, preset in PRESETS.items():
            row = {}
            imgs = {}
            for mode in ("off", "on"):
                r = DetailRenderer(ctx, sc, frustum_cull=(mode == "on"))
                cam = camera_for(r, sc, name, preset)
                ms = []
                for _ in range(a.frames):
                    st = r.render(fbo, W, H, cam)
                    ms.append(st["frame_ms"])
                imgs[mode] = np.frombuffer(fbo.read(components=3), np.uint8).copy()
                row[mode] = {k: st[k] for k in ("triangles", "draw_calls", "instances", "near_instances", "far_instances")}
                row[mode]["frame_ms_median"] = sorted(ms)[len(ms) // 2]
                r.release()
            diff = np.abs(imgs["off"].astype(int) - imgs["on"].astype(int))
            row["pixels_differing"] = int((diff.reshape(-1, 3).max(axis=1) > 0).sum())
            row["max_channel_diff"] = int(diff.max())
            row["triangles_saved_pct"] = round(100.0 * (1 - row["on"]["triangles"] / max(1, row["off"]["triangles"])), 1)
            rep["views"][f"{sid}/{name}"] = row
            print(sid, name, row["off"]["triangles"], "->", row["on"]["triangles"], row["off"]["frame_ms_median"], "->",
                  row["on"]["frame_ms_median"], "ms; pixels differing", row["pixels_differing"])
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "detail_perf.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
