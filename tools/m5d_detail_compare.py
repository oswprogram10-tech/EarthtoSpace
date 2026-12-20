"""M5-D detail map R3: the same cameras on two sets of built scenes (e.g. R2 and R3), side by side.

Offscreen, standalone GL, one renderer (game/renderer/detail_map, frustum culling on as in the game). Views: the
capture presets (wide / mid / near, tools/m5d_detail_capture.py) and, for a scene with a landing road, a close
and a medium look at the end of the landing as it was in the FIRST set (so both sets get the identical camera).
Writes compare_<a>_<b>_<state>.jpg (rows = views, left = first set, right = second) and compare_<a>_<b>.json
(per view: triangles, draw calls, instances, median frame ms, pixels differing). Frame times are this machine's
GL (in the cloud: llvmpipe software rendering), not a native GPU.

    .venv/Scripts/python tools/m5d_detail_compare.py --a R2_SCENES --b local_data/m5d_detail_scenes --labels R2 R3 --out OUT

P1 (placement R1): the two sets may also come from two code versions (e.g. R4 code and scenes in a git worktree,
P1 code and scenes here). Each side renders alone with --dump (PNG + JSON per view, cameras from the scene's own
houses / roads, which P1 keeps identical to R4), and --stitch joins two dumps into the same side-by-side sheets:

    python tools/m5d_detail_compare.py --dump R4_DUMP --a R4_SCENES --labels R4 x        (in the R4 worktree)
    python tools/m5d_detail_compare.py --dump P1_DUMP --a local_data/m5d_detail_scenes --labels P1 x
    python tools/m5d_detail_compare.py --stitch R4_DUMP P1_DUMP --out OUT
Extra P1 views: "fields" (a field row 160 m along the main road) and "door" (close on the central house's door).

R2-QA: --views FILE renders only the views of that JSON file, {state id: {view: {"target": [x, y], "ty": height,
"distance": m, "pitch_deg": d, "yaw_deg": d}}}, with exactly that camera on both sets (the reviewed houses and fields
at their BEFORE places, so a moved house or a re-fitted field is seen from the same spot).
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

FIELD_VIEWS = {"fields": {"distance": 210.0, "pitch_deg": 40.0}, "door": {"distance": 34.0, "pitch_deg": 42.0}}
LANDING_VIEWS = {"landing_close": {"distance": 38.0, "pitch_deg": 38.0}, "landing_mid": {"distance": 110.0, "pitch_deg": 42.0}}


def landing_end(raw: dict):
    r = next((x for x in raw.get("roads", []) if x["id"] == "landing"), None)
    return None if r is None else (float(r["points"][-1][0]), float(r["points"][-1][1]))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--a", type=Path, required=True)
    ap.add_argument("--b", type=Path, help="second scene folder (not with --dump)")
    ap.add_argument("--labels", nargs=2, default=["A", "B"])
    ap.add_argument("--out", type=Path, help="where the compare sheets go (not needed with --dump)")
    ap.add_argument("--kit", type=Path, default=ROOT / "local_data" / "m5d_detail_kit")
    ap.add_argument("--size", default="646x754")
    ap.add_argument("--frames", type=int, default=5)
    ap.add_argument("--dump", type=Path, help="render only --a and write one PNG + JSON per view here")
    ap.add_argument("--stitch", nargs=2, type=Path, help="join two --dump folders into compare sheets in --out")
    ap.add_argument("--views", type=Path, help="R2-QA: fixed cameras per state (JSON) instead of the presets")
    if "--stitch" in sys.argv:
        for req in ap._actions:
            req.required = False
    a = ap.parse_args()
    if a.stitch:
        return stitch(a.stitch[0], a.stitch[1], a.out)
    if not a.dump and (a.b is None or a.out is None):
        ap.error("--b and --out are needed unless --dump is given")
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
    if a.out is not None:
        a.out.mkdir(parents=True, exist_ok=True)
    fixed = json.loads(a.views.read_text(encoding="utf-8")) if a.views else None
    for sid in sorted(sa["states"]):
        if fixed is not None and sid not in fixed:
            continue
        scenes = {la: load_scene(a.a, a.kit, sid)} if a.dump else {la: load_scene(a.a, a.kit, sid), lb: load_scene(a.b, a.kit, sid)}
        base = scenes[la]
        if fixed is not None:
            views = {k: {q: v[q] for q in ("distance", "pitch_deg", "yaw_deg", "ty")} for k, v in fixed[sid].items()}
            targets = {k: tuple(v["target"]) for k, v in fixed[sid].items()}
        else:
            views, targets = view_targets(base)
        rows = []
        for name, p in views.items():
            imgs, row = {}, {}
            for lab, sc in scenes.items():
                r = DetailRenderer(ctx, sc)
                cam = r.default_camera()
                cam.tx, cam.tz = targets[name]
                cam.ty = p["ty"] if "ty" in p else base.height_at(cam.tx, cam.tz)  # the first set's ground: one camera
                cam.distance, cam.pitch_deg, cam.yaw_deg = p["distance"], p["pitch_deg"], p.get("yaw_deg", YAW.get(sid, 200.0))
                ms = []
                for _ in range(a.frames):
                    st = r.render(fbo, W, H, cam)
                    ms.append(st["frame_ms"])
                img = np.frombuffer(fbo.read(components=3), np.uint8).reshape(H, W, 3)[::-1].copy()
                imgs[lab] = img
                row[lab] = {k: st[k] for k in ("triangles", "draw_calls", "instances", "near_instances", "far_instances")}
                row[lab]["frame_ms_median"] = sorted(ms)[len(ms) // 2]
                r.release()
            if a.dump:
                a.dump.mkdir(parents=True, exist_ok=True)
                Image.fromarray(imgs[la]).save(a.dump / f"{sid}_{name}.png")
                row["camera_target"] = [round(float(targets[name][0]), 3), round(float(targets[name][1]), 3)]
                row["camera"] = dict(views[name], yaw_deg=views[name].get("yaw_deg", YAW.get(sid, 200.0)))
                rep["views"][f"{sid}/{name}"] = row
                print(sid, name, row[la])
                continue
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
        if a.dump:
            continue
        save_sheet(rows, a.out / f"compare_{la.lower()}_{lb.lower()}_{sid}.jpg")
    if a.dump:
        (a.dump / "views.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")
        return 0
    (a.out / f"compare_{la.lower()}_{lb.lower()}.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")
    return 0


def view_targets(base) -> tuple[dict, dict]:
    """Camera views and targets from a scene's houses and roads (identical in R4 and P1 scenes)."""
    hs = base.raw["houses"]
    cx = sum(h["x"] for h in hs) / len(hs)
    cy = sum(h["y"] for h in hs) / len(hs)
    hc = min(hs, key=lambda h: (h["x"] - cx) ** 2 + (h["y"] - cy) ** 2)
    targets = {"wide": base.anchor, "mid": base.anchor, "near": (hc["x"], hc["y"])}
    views = dict(PRESETS)
    main = np.array([p[:2] for p in next(r for r in base.raw["roads"] if r["id"] == "main")["points"]], float)
    k0 = int(np.argmin(np.hypot(main[:, 0] - base.anchor[0], main[:, 1] - base.anchor[1])))
    s = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(main, axis=0).T))])
    k = int(np.clip(np.searchsorted(s, s[k0] + 160.0), 0, len(main) - 1))
    views.update(FIELD_VIEWS)
    targets.update({"fields": (float(main[k, 0]), float(main[k, 1])), "door": (float(hc["door"][0]), float(hc["door"][1]))})
    le = landing_end(base.raw)
    if le is not None:
        views.update(LANDING_VIEWS)
        targets.update({k_: le for k_ in LANDING_VIEWS})
    return views, targets


def save_sheet(rows, path: Path) -> None:
    from PIL import Image

    sheet = Image.new("RGB", (rows[0].width, sum(r.height for r in rows)), (0, 0, 0))
    y = 0
    for r_ in rows:
        sheet.paste(r_, (0, y))
        y += r_.height
    sheet.save(path, "JPEG", quality=86)


def stitch(da: Path, db: Path, out: Path) -> int:
    """Join two --dump folders: the same views side by side, pixel differences and frame statistics."""
    from PIL import Image, ImageDraw

    ra = json.loads((da / "views.json").read_text(encoding="utf-8"))
    rb = json.loads((db / "views.json").read_text(encoding="utf-8"))
    la, lb = ra["labels"][0], rb["labels"][0]
    out.mkdir(parents=True, exist_ok=True)
    rep = {"gl": [ra["gl"], rb["gl"]], "size": ra["size"], "labels": [la, lb], "views": {}}
    by_state: dict[str, list] = {}
    for key, va in ra["views"].items():
        vb = rb["views"].get(key)
        if vb is None:
            continue
        assert va["camera_target"] == vb["camera_target"] and va["camera"] == vb["camera"], key  # the same camera
        sid, name = key.split("/")
        ia = np.array(Image.open(da / f"{sid}_{name}.png").convert("RGB"))
        ib = np.array(Image.open(db / f"{sid}_{name}.png").convert("RGB"))
        d = np.abs(ia.astype(int) - ib.astype(int)).max(axis=2)
        rep["views"][key] = {la: va[la], lb: vb[lb], "camera_target": va["camera_target"], "camera": va["camera"],
                             "pixels_differing": int((d > 0).sum()), "pixels_differing_gt_16": int((d > 16).sum())}
        H, W = ia.shape[:2]
        pair = Image.new("RGB", (2 * W + 6, H), (24, 24, 24))
        for k, (lab, im) in enumerate(((la, ia), (lb, ib))):
            pair.paste(Image.fromarray(im), (k * (W + 6), 0))
            ImageDraw.Draw(pair).rectangle([k * (W + 6), 0, k * (W + 6) + 120, 16], fill=(0, 0, 0))
            ImageDraw.Draw(pair).text((k * (W + 6) + 4, 3), f"{lab} {name}", fill=(255, 255, 255))
        by_state.setdefault(sid, []).append(pair)
        print(key, {lab: rep["views"][key][lab]["frame_ms_median"] for lab in (la, lb)}, "pixels differing",
              rep["views"][key]["pixels_differing"])
    for sid, rows in by_state.items():
        save_sheet(rows, out / f"compare_{la.lower()}_{lb.lower()}_{sid}.jpg")
    (out / f"compare_{la.lower()}_{lb.lower()}.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
