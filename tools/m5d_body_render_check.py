"""Draw every registered body model through the Engine 1.0 renderer and check it (local development, read-only).

For the Windows check with the real files. Nothing is copied, moved or written next to the models; pictures and one
JSON report go to --out, which must be outside the model folder and outside the game folder (so they are never
packaged or committed). The report names bodies and relative file names only, never a local path.

  set ETS_M5D_BODY_ASSETS=1
  set EARTHTOSPACE_BODY_ASSET_DIR=<the model folder>
  set ETS_M5D_BODY_RENDER=1
  .venv\\Scripts\\python tools\\m5d_body_render_check.py --out <an empty folder elsewhere>

Exit code: 0 every registered model drew and the representative checks passed; 1 something failed (see the report);
2 nothing could be checked (switches off, no GL, bad --out).

Representative checks (also listed in docs/m5d_body_render_hook_r1_report.md):
* saturn: ring part flat in the equatorial plane at the existing view's radii (1.18-2.25 equatorial radii, +-0.15);
* earth: the model's own texture against the game's land/sea map under 8 placements (prime meridian, handedness,
  north pole); the right one must be "as_is" with >= 75 % agreement; polar/equatorial axis = 1 - flattening;
* moon: the near side (around longitude 0) darker than the far side (maria);
* bennu: the mesh in metres (1 unit = 1 m) against main's 244.6 m radius, and its drawn size against an analytic
  sphere of the same radius.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from game.body_assets import contract as C  # noqa: E402
from game.engine1.adapters import model_view as V  # noqa: E402
from game.engine1.adapters.body_models import ModelSource  # noqa: E402

REPORT = "body_render_check.json"
COVER_TOL = 0.05  # drawn area of a round model against the analytic sphere of the same radius. TODO(balance)


def _inside(p: Path, root: Path) -> bool:
    try:
        p.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def _context():
    import moderngl

    errors = []
    for kw in ({}, {"backend": "egl"}):
        try:
            return moderngl.create_standalone_context(require=330, **kw)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{kw or 'default'}: {type(exc).__name__}: {exc}")
    raise RuntimeError("; ".join(errors))


def _save(img: np.ndarray, path: Path) -> None:
    from PIL import Image

    Image.fromarray((np.clip(img, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)).save(path)


def _cover(img: np.ndarray) -> int:
    return int((img.sum(-1) > 0.02).sum())


def run(out: Path, env=None, size: int = 384, app_root: Path = ROOT, release: bool | None = None) -> tuple[int, dict]:
    env = os.environ if env is None else env
    folder = env.get(C.ENV_DIR, "").strip()
    if folder and _inside(out, Path(folder)):
        return 2, {"error": "--out is inside the model folder"}
    if _inside(out, app_root):
        return 2, {"error": "--out is inside the game folder (pictures of the models must not be packaged or committed)"}
    ms = ModelSource.from_env(env, app_root=app_root, release=release)
    if ms is None:
        return 2, {"error": "ETS_M5D_BODY_RENDER is not 1"}
    if getattr(ms.registry, "_rep", None) is None:
        return 2, {"error": f"registry: {ms.why or 'off'}"}
    try:
        ctx = _context()
    except Exception as exc:  # noqa: BLE001
        return 2, {"error": f"no OpenGL 3.3 context: {exc}"}
    from game.engine1.render import EngineRenderer, render_offscreen

    out.mkdir(parents=True, exist_ok=True)
    r = EngineRenderer(ctx, None)
    table = C.body_table()
    rep: dict = {"assembly_id": C.ASSEMBLY_ID, "size_px": size, "explore_scene_has": json.loads(V.table_json()),
                 "bodies": {}, "representative": {}}
    failed = []
    try:
        for b in table:
            row = rep["bodies"][b] = {"levels": {}}
            avail = [k for k, ok in enumerate(ms.levels(b).available) if ok]
            row["registered_engine_levels"] = avail
            for shot in V.SHOTS:
                img0 = render_offscreen(V.inspection_frame(None, b, 0, shot, size, size), None, {}, {}, ctx=ctx, renderer=r)
                _save(img0, out / f"{b}_existing_{shot.name}.png")
            for k in avail:
                lod = C.glb_lod(k)
                mesh = ms.mesh(b, lod)
                lv = row["levels"][f"LOD{lod}"] = {"engine_level": k}
                if mesh is None:
                    lv["drawn"] = False
                    failed.append(f"{b} LOD{lod}: not drawable")
                    continue
                unit = V.models_unit(ms, b, k)
                lv.update(triangles=mesh.triangles, vertices=mesh.vertices, images=len(mesh.images),
                          parts={kind: sum(p.kind == kind for p in mesh.parts) for kind in ("body", "ring", "shell")},
                          metres_per_unit=unit, scale=V.scale_check(mesh, unit, table[b]))
                shots = {}
                for shot in V.SHOTS:
                    fr = V.inspection_frame(ms, b, k, shot, size, size)
                    img = render_offscreen(fr, None, {}, {}, ctx=ctx, renderer=r)
                    ok = b in r.models_drawn and bool(np.isfinite(img).all())
                    shots[shot.name] = {"drawn": ok, "covered_px": _cover(img), "png": f"{b}_LOD{lod}_{shot.name}.png"}
                    _save(img, out / shots[shot.name]["png"])
                    if not ok:
                        failed.append(f"{b} LOD{lod} {shot.name}: not drawn")
                lv["shots"] = shots
                lv["drawn"] = all(s["drawn"] for s in shots.values())
            row["status"] = ms.status(b)
        rep["representative"] = _representative(ms, r, ctx, size, out, table, failed)
    finally:
        r.release()
        ctx.release()
    rep["failed"] = failed
    rep["summary"] = {"bodies": len(table), "with_registered_levels": sum(bool(v["registered_engine_levels"]) for v in rep["bodies"].values()),
                      "levels_drawn": sum(1 for v in rep["bodies"].values() for x in v["levels"].values() if x.get("drawn")),
                      "failed": len(failed)}
    (out / REPORT).write_text(json.dumps(rep, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return (0 if not failed else 1), rep


def _coarsest(ms, b):
    avail = [k for k, ok in enumerate(ms.levels(b).available) if ok]
    for k in avail:
        m = ms.mesh(b, C.glb_lod(k))
        if m is not None:
            return k, m
    return None, None


def _representative(ms, r, ctx, size, out, table, failed) -> dict:
    from game.engine1.render import render_offscreen

    res = {}
    k, m = _coarsest(ms, "saturn")
    res["saturn_rings"] = V.ring_check(m, V.spec_rings("saturn")) if m is not None else {"ok": False, "why": "no drawable level"}
    k, m = _coarsest(ms, "earth")
    if m is not None:
        res["earth_meridian_poles"] = {**V.orientation_check(m, V.earth_reference),
                                       "poles": V.pole_check(m, table["earth"].flattening)}
        res["earth_meridian_poles"]["ok"] = res["earth_meridian_poles"]["ok"] and res["earth_meridian_poles"]["poles"]["ok"]
    else:
        res["earth_meridian_poles"] = {"ok": False, "why": "no drawable level"}
    k, m = _coarsest(ms, "moon")
    if m is not None:
        res["moon_near_side"] = {**V.near_far_check(m), "poles": V.pole_check(m, table["moon"].flattening)}
        res["moon_near_side"]["ok"] = res["moon_near_side"]["ok"] and res["moon_near_side"]["poles"]["ok"]
    else:
        res["moon_near_side"] = {"ok": False, "why": "no drawable level"}
    k, m = _coarsest(ms, "bennu")
    if m is not None:
        sc = V.scale_check(m, V.models_unit(ms, "bennu", k), table["bennu"])
        shot = V.SHOTS[0]
        dist = table["bennu"].mean_radius_m * 6.0  # the same camera for the model and the analytic sphere
        img = render_offscreen(V.inspection_frame(ms, "bennu", k, shot, size, size, dist), None, {}, {}, ctx=ctx, renderer=r)
        img0 = render_offscreen(V.inspection_frame(None, "bennu", k, shot, size, size, dist), None, {}, {}, ctx=ctx, renderer=r)
        _save(img, out / "bennu_metre_check.png")
        ratio = _cover(img) / max(_cover(img0), 1)
        res["bennu_metre"] = {**sc, "drawn_area_over_sphere": ratio,
                              "ok": bool(sc["ok"] and V.IRREGULAR_SCALE[0] ** 2 <= ratio <= V.IRREGULAR_SCALE[1] ** 2)}
    else:
        res["bennu_metre"] = {"ok": False, "why": "no drawable level"}
    for name, v in res.items():
        if not v.get("ok"):
            failed.append(f"representative {name}")
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True, help="empty folder outside the model folder and outside the game folder")
    ap.add_argument("--size", type=int, default=384)
    a = ap.parse_args(argv)
    code, rep = run(Path(a.out), size=a.size)
    if "error" in rep:
        print(f"점검 불가: {rep['error']}")
        return code
    s = rep["summary"]
    print(f"천체 {s['bodies']}개 중 등록 단계가 있는 천체 {s['with_registered_levels']}개, 그린 단계 {s['levels_drawn']}개, "
          f"실패 {s['failed']}건. 대표 점검: " + ", ".join(f"{k} {'통과' if v.get('ok') else '실패'}"
                                                      for k, v in rep["representative"].items()))
    print(f"결과: --out 폴더의 {REPORT}와 PNG")
    return code


if __name__ == "__main__":
    sys.exit(main())
