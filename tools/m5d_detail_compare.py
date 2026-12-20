"""M5-D detail map R3: the same cameras on two sets of built scenes (e.g. R2 and R3), side by side.

Offscreen, standalone GL, one renderer (game/renderer/detail_map, frustum culling on as in the game). Views: the
capture presets (wide / mid / near, tools/m5d_detail_capture.py) and, for a scene with a landing road, a close
and a medium look at the end of the landing as it was in the FIRST set (so both sets get the identical camera).
Writes compare_<a>_<b>_<state>.jpg (rows = views, left = first set, right = second) and compare_<a>_<b>.json
(per view: triangles, draw calls, instances, median frame ms, pixels differing). Frame times are this machine's
GL (in the cloud: llvmpipe software rendering), not a native GPU.

    .venv/Scripts/python tools/m5d_detail_compare.py --a R2_SCENES --b local_data/m5d_detail_scenes --labels R2 R3 --out OUT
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

LANDING_VIEWS = {"landing_close": {"distance": 38.0, "pitch_deg": 38.0}, "landing_mid": {"distance": 110.0, "pitch_deg": 42.0}}


def landing_end(raw: dict):
    r = next((x for x in raw.get("roads", []) if x["id"] == "landing"), None)
    return None if r is None else (float(r["points"][-1][0]), float(r["points"][-1][1]))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--a", type=Path, required=True)
    ap.add_argument("--b", type=Path, required=True)
    ap.add_argument("--labels", nargs=2, default=["A", "B"])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--kit", type=Path, default=ROOT / "local_data" / "m5d_detail_kit")
    ap.add_argument("--size", default="646x754")
    ap.add_argument("--frames", type=int, default=5)
    a = ap.parse_args()
    import moderngl
    from PIL import Image, ImageDraw

    from game.renderer.detail_map.renderer import DetailRenderer
    from game.renderer.detail_map.scene import load_scene

    W, H = (int(v) for v in a.size.split("x"))
    try:
        ctx = moderngl.create_standalone_context(require=330, backend="egl")
    except Exception:
        ctx = moderngl.create_standalone_context(require=330)
    fbo = ctx.framebuffer(color_attachments=[ctx.texture((W, H), 4)], depth_attachment=ctx.depth_texture((W, H)))
    la, lb = a.labels
    sa = json.loads((a.a / "summary.json").read_text(encoding="utf-8"))
    rep = {"gl": ctx.info["GL_RENDERER"], "size": [W, H], "frames": a.frames, "labels": [la, lb], "views": {}}
    a.out.mkdir(parents=True, exist_ok=True)
    for sid in sorted(sa["states"]):
        scenes = {la: load_scene(a.a, a.kit, sid), lb: load_scene(a.b, a.kit, sid)}
        base = scenes[la]
        hs = base.raw["houses"]
        cx = sum(h["x"] for h in hs) / len(hs)
        cy = sum(h["y"] for h in hs) / len(hs)
        hc = min(hs, key=lambda h: (h["x"] - cx) ** 2 + (h["y"] - cy) ** 2)
        targets = {"wide": base.anchor, "mid": base.anchor, "near": (hc["x"], hc["y"])}
        views = dict(PRESETS)
        le = landing_end(base.raw)
        if le is not None:
            views.update(LANDING_VIEWS)
            targets.update({k: le for k in LANDING_VIEWS})
        rows = []
        for name, p in views.items():
            imgs, row = {}, {}
            for lab, sc in scenes.items():
                r = DetailRenderer(ctx, sc)
                cam = r.default_camera()
                cam.tx, cam.tz = targets[name]
                cam.ty = base.height_at(cam.tx, cam.tz)  # the first set's ground: the identical camera for both
                cam.distance, cam.pitch_deg, cam.yaw_deg = p["distance"], p["pitch_deg"], YAW.get(sid, 200.0)
                ms = []
                for _ in range(a.frames):
                    st = r.render(fbo, W, H, cam)
                    ms.append(st["frame_ms"])
                img = np.frombuffer(fbo.read(components=3), np.uint8).reshape(H, W, 3)[::-1].copy()
                imgs[lab] = img
                row[lab] = {k: st[k] for k in ("triangles", "draw_calls", "instances", "near_instances", "far_instances")}
                row[lab]["frame_ms_median"] = sorted(ms)[len(ms) // 2]
                r.release()
            d = np.abs(imgs[la].astype(int) - imgs[lb].astype(int)).max(axis=2)
            row["pixels_differing"] = int((d > 0).sum())
            row["pixels_differing_gt_16"] = int((d > 16).sum())
            row["camera_target"] = [round(float(targets[name][0]), 3), round(float(targets[name][1]), 3)]
            rep["views"][f"{sid}/{name}"] = row
            pair = Image.new("RGB", (2 * W + 6, H), (24, 24, 24))
            for k, lab in enumerate((la, lb)):
                pair.paste(Image.fromarray(imgs[lab]), (k * (W + 6), 0))
                ImageDraw.Draw(pair).rectangle([k * (W + 6), 0, k * (W + 6) + 120, 16], fill=(0, 0, 0))
                ImageDraw.Draw(pair).text((k * (W + 6) + 4, 3), f"{lab} {name}", fill=(255, 255, 255))
            rows.append(pair)
            print(sid, name, {lab: row[lab]["triangles"] for lab in (la, lb)},
                  {lab: row[lab]["frame_ms_median"] for lab in (la, lb)}, "pixels differing", row["pixels_differing"])
        sheet = Image.new("RGB", (rows[0].width, sum(r.height for r in rows)), (0, 0, 0))
        y = 0
        for r_ in rows:
            sheet.paste(r_, (0, y))
            y += r_.height
        sheet.save(a.out / f"compare_{la.lower()}_{lb.lower()}_{sid}.jpg", "JPEG", quality=86)
    (a.out / f"compare_{la.lower()}_{lb.lower()}.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
