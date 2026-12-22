"""Earth colour generation: before/after timing and byte/pixel comparison of two source trees.

Every sample is a new process; the two trees take turns (AB, BA, ...). Each process times, in order:
  mask      earth_water(), first call (PNG decode + land/water test)
  L0 L1 L2  earth_albedo(level), first call, mask already there
  first     session + renderer + first finished Earth frame, nothing cached
  to_L1/L2  the frame that first shows that level (colour generation + upload + draw)
  reentry   new renderer on the same session (colours cached), first finished Earth frame
and hashes the mask, the three textures and eight rendered views. "mask" + "L0" are parts of "first": do not add them.

    git worktree add ../ets-base origin/main
    Linux:   .venv/bin/python tools/m5d_earth_color_perf.py --base ../ets-base --out OUT
    Windows: .venv\\Scripts\\python tools\\m5d_earth_color_perf.py --base ..\\ets-base --out OUT
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
W, H = 1280, 720


def child(part: str) -> dict:
    import numpy as np
    from PIL import Image

    from game.engine1.adapters import earthtospace as ets

    Image.init()
    sha = lambda a: hashlib.sha256(np.ascontiguousarray(a).tobytes()).hexdigest()  # noqa: E731
    ms, hashes = {}, {}

    def timed(key, fn):
        t = time.perf_counter()
        out = fn()
        ms[key] = (time.perf_counter() - t) * 1000.0
        return out

    if part == "data":
        hashes["mask"] = sha(timed("mask", ets.earth_water))
        for lv in (0, 1, 2):
            hashes[f"L{lv}"] = sha(timed(f"L{lv}", lambda lv=lv: ets.earth_albedo(lv)))
        return {"module": str(Path(ets.__file__).resolve()), "ms": ms, "sha256": hashes}

    import moderngl

    from game.engine1.camera import OrbitState
    from game.engine1.frame import BODY_LOD_PX
    from game.engine1.nav import BODY, SITE, View
    from game.engine1.render import EngineRenderer, render_offscreen
    from game.engine1.session import ExploreSession

    ctx = moderngl.create_standalone_context(require=330, **({"backend": "egl"} if sys.platform.startswith("linux") else {}))

    def renderer(ses):
        r = EngineRenderer(ctx, ses.assets, site_radius_m=lambda s: ses.radii[s])
        r.set_site_sizes(ses.halfs)
        return r

    def draw(ses, r):
        fr = ses.frame(0.0, W, H, 1.0)
        img = render_offscreen(fr, ses.assets, ses.halfs, ses.radii, ctx=ctx, renderer=r)
        ctx.finish()
        return fr, img

    def go(ses, *views):
        ses.nav.stack = ses.nav.stack[:1]
        ses.nav.orbits.clear()
        for lv, focus in views:
            if not ses.nav.open(View(lv, focus), 0.0, ses.t_s):
                raise RuntimeError(f"cannot open {focus}")
            ses.nav.finish(ses.t_s)

    def earth_at(ses, px):
        """Camera distance where the globe's radius is ``px`` pixels on screen."""
        st = ses.nav.orbit(ses.nav.current, ses.t_s)
        R = ses.scene.bodies["earth"].radius_m
        d = R / math.sin(math.atan(px * math.tan(math.radians(st.fov_deg) * 0.5) / (H * 0.5)))
        ses.nav.set_orbit(OrbitState(st.yaw_deg, st.pitch_deg, d, st.fov_deg), ses.t_s)

    def level(fr):
        return next(b.lod for b in fr.bodies if b.id == "earth")

    def first():
        ses = ExploreSession(week=0)
        r = renderer(ses)
        go(ses, (BODY, "earth"))
        earth_at(ses, BODY_LOD_PX[0] * 0.7)
        return ses, r, draw(ses, r)

    levels = {}
    ses, r, (fr, img) = timed("first", first)
    hashes["earth_L0"], levels["first"] = sha(img), level(fr)
    for lv, px in ((1, BODY_LOD_PX[0] * 1.5), (2, BODY_LOD_PX[1] * 1.5)):
        earth_at(ses, px)
        fr, img = timed(f"to_L{lv}", lambda: draw(ses, r))
        hashes[f"earth_L{lv}"], levels[f"to_L{lv}"] = sha(img), level(fr)
    for name, path in (("system", ()), ("moon", ((BODY, "earth"), (BODY, "moon"))), ("saturn", ((BODY, "saturn"),)),
                       ("shackleton", ((BODY, "earth"), (BODY, "moon"), (SITE, "shackleton"))),
                       ("tongyeong", ((BODY, "earth"), (SITE, "tongyeong")))):
        go(ses, *path)
        fr, img = draw(ses, r)
        if fr.legacy is not None:
            raise RuntimeError(f"{name}: engine handed the view back ({fr.legacy})")
        hashes[name] = sha(img)
    r.release()

    def again():
        r2 = renderer(ses)
        go(ses, (BODY, "earth"))
        earth_at(ses, BODY_LOD_PX[0] * 0.7)
        return r2, draw(ses, r2)

    r2, (fr, img) = timed("reentry", again)
    r2.release()
    return {"module": str(Path(ets.__file__).resolve()), "ms": ms, "sha256": hashes, "levels": levels,
            "gl": ctx.info.get("GL_RENDERER")}


def sample(tree: Path, part: str) -> dict:
    code = ("import sys, json; sys.path.insert(0, sys.argv[1]); import importlib.util as u; "
            "s = u.spec_from_file_location('ecp', sys.argv[2]); m = u.module_from_spec(s); s.loader.exec_module(m); "
            "print('RESULT' + json.dumps(m.child(sys.argv[3])))")
    p = subprocess.run([sys.executable, "-c", code, str(tree), str(Path(__file__).resolve()), part], cwd=tree,
                       capture_output=True, text=True, timeout=600)
    line = next((x for x in p.stdout.splitlines() if x.startswith("RESULT")), None)
    if p.returncode or line is None:
        raise RuntimeError(f"{tree} {part}: exit {p.returncode}\n{p.stdout[-800:]}\n{p.stderr[-2000:]}")
    out = json.loads(line[6:])
    if not Path(out["module"]).is_relative_to(tree):  # an installed copy would compare a tree with itself
        raise RuntimeError(f"measured {out['module']}, not {tree}")
    return out


def main() -> int:
    import numpy as np

    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True, type=Path, help="source tree before the change")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--samples", type=int, default=8)
    a = ap.parse_args()
    trees = {"before": a.base.resolve(), "after": ROOT}
    if trees["before"] == trees["after"]:
        ap.error("--base is this tree")
    runs = {"before": [], "after": []}
    for part in ("data", "frame"):
        sample(trees["before"], part), sample(trees["after"], part)  # file cache and bytecode warm, not counted
        for i in range(a.samples):
            for side in (("before", "after"), ("after", "before"))[i % 2]:
                runs[side].append({"part": part, **sample(trees[side], part)})
    rep = {"samples": a.samples, "size": [W, H], "os": platform.platform(), "python": platform.python_version(),
           "numpy": np.__version__, "gl": runs["after"][-1].get("gl"), "ms": {}, "sha256": {}, "raw": runs}
    for key in ("mask", "L0", "L1", "L2", "first", "to_L1", "to_L2", "reentry"):
        rep["ms"][key] = {}
        for side in trees:
            v = [r["ms"][key] for r in runs[side] if key in r["ms"]]
            rep["ms"][key][side] = {"n": len(v), "median": round(float(np.median(v)), 2), "p95": round(float(np.percentile(v, 95)), 2)}
    names = sorted({k for r in runs["before"] for k in r["sha256"]})
    for k in names:
        seen = {side: sorted({r["sha256"][k] for r in runs[side] if k in r["sha256"]}) for side in trees}
        rep["sha256"][k] = {"same": seen["before"] == seen["after"] and len(seen["before"]) == 1, **seen}
    lv = {json.dumps(r["levels"], sort_keys=True) for s in runs.values() for r in s if "levels" in r}
    rep["levels"] = sorted(lv)
    ok = all(v["same"] for v in rep["sha256"].values()) and lv == {'{"first": 0, "to_L1": 1, "to_L2": 2}'}
    rep["ok"] = ok
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "earth_color_perf.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")
    for key, v in rep["ms"].items():
        print(f"{key:8s} before {v['before']['median']:8.2f} / {v['before']['p95']:8.2f}   after {v['after']['median']:8.2f} / {v['after']['p95']:8.2f}  ms (median / p95, n={v['after']['n']})")
    print("hashes same:", {k: v["same"] for k, v in rep["sha256"].items()}, "levels:", rep["levels"])
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
