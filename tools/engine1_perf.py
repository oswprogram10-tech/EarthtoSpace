"""Engine 1.0 foundation R1: existing renderers vs the new one, same scene, resolution and camera.

Pairs (camera matched: same eye direction, distance in body radii, vertical fov):
  globe   existing GlobeRenderer (earth province map, M4-1)     vs engine BODY earth
  moon    existing MoonRenderer (천체 지표, LOLA)                 vs engine BODY moon
  saturn  existing giants GiantRenderer (procedural, rings)      vs engine BODY saturn
Engine only (no existing counterpart): Shackleton terrain detail, Tongyeong coast detail.
Each frame: CPU = wall time of the whole draw call including ctx.finish(); GPU = GL timer query (time elapsed)
around the same call and its finish(). Warm-up frames excluded; the camera yaw turns slowly. Transition spikes: the engine's flow
system -> Earth -> Moon -> Shackleton -> back with cold caches (asset loads, texture uploads, terrain shadows in
the frame where they first happen), and each existing renderer's creation + first frame.

    .venv/bin/python tools/engine1_perf.py --out OUT [--size 1280x720] [--frames 120]
    Windows: .venv\\Scripts\\python tools\\engine1_perf.py --out OUT
Reports the GL renderer string: numbers are only comparable within one run on one machine.
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import moderngl  # noqa: E402
import numpy as np  # noqa: E402


def stats(xs):
    if not xs:
        return None
    a = np.asarray(xs, np.float64)
    return {"n": int(a.size), "median": round(float(np.median(a)), 3), "p95": round(float(np.percentile(a, 95)), 3),
            "max": round(float(a.max()), 3)}


class Timer:
    def __init__(self, ctx):
        self.ctx = ctx
        try:
            self.q = ctx.query(time=True)
        except Exception:  # noqa: BLE001 - no timer queries: CPU only
            self.q = None

    invalid = 0  # GPU readings dropped (longer than the whole wall-clock frame: a wrapped or stale query)

    def run(self, fn):
        # finish() inside the query: a software rasteriser (llvmpipe) runs the queued draws at the flush, so a
        # query closed before it would time only the command submission
        t = time.perf_counter()
        if self.q is not None:
            with self.q:
                fn()
                self.ctx.finish()
        else:
            fn()
            self.ctx.finish()
        cpu = (time.perf_counter() - t) * 1000.0
        gpu = self.q.elapsed / 1e6 if self.q is not None else None
        if gpu is not None and gpu > cpu + 1.0:
            Timer.invalid += 1
            gpu = None
        return cpu, gpu


def measure(timer, draw, frames, warmup):
    cpu, gpu = [], []
    for i in range(frames + warmup):
        c, g = timer.run(lambda i=i: draw(i))
        if i >= warmup:
            cpu.append(c)
            if g is not None:
                gpu.append(g)
    return {"cpu_ms": stats(cpu), "gpu_ms": stats(gpu)}


# ---------------------------------------------------------------- existing renderers
def legacy_globe(ctx):
    from game.geo.schema import dense_id_map, load_geo
    from game.renderer.globe.gpu import GlobeRenderer, province_fill, province_info
    from game.themes.loader import ThemeRegistry

    geo, uid = load_geo(ROOT / "assets" / "maps" / "earth")
    dense = dense_id_map(uid, geo)
    r = GlobeRenderer(ctx)
    r.set_geo(geo, dense)
    style = ThemeRegistry().default_style()
    r.set_paper(style.paper_texture)
    p = geo.n_provinces
    rng = np.random.default_rng(0)
    pri = np.arange(p, dtype=np.int32)
    rgba = np.concatenate([rng.uniform(0.2, 0.9, (p, 3)), np.ones((p, 1))], 1).astype(np.float32)
    r.set_province_state(province_fill(style, geo, pri, rgba), province_info(geo, pri, (np.arange(p) // 30).astype(np.int32)))
    return r, style


def legacy_moon(ctx):
    from game.moon_runtime import MoonSurface
    from game.moon_runtime.render import STYLE, MoonRenderer, state_arrays

    s = MoonSurface()
    r = MoonRenderer(ctx, s)
    r.set_geo(s.geo, s.dense_map)
    r.set_province_state(*state_arrays(s.geo.n_provinces))
    r.set_paper(STYLE.paper_texture)
    return r, STYLE


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--size", default="1280x720")
    ap.add_argument("--frames", type=int, default=120)
    ap.add_argument("--warmup", type=int, default=10)
    a = ap.parse_args()
    W, H = (int(v) for v in a.size.lower().split("x"))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    # Linux: headless EGL; Windows/macOS: the platform default (WGL/CGL) on the real GPU driver
    ctx = moderngl.create_standalone_context(require=330, **({"backend": "egl"} if sys.platform.startswith("linux") else {}))
    timer = Timer(ctx)
    fbo = ctx.simple_framebuffer((W, H), components=4)
    rep = {"size": [W, H], "frames": a.frames, "warmup": a.warmup,
           "platform": {"os": platform.platform(), "python": platform.python_version(),
                        "gl_renderer": ctx.info.get("GL_RENDERER"), "gl_version": ctx.info.get("GL_VERSION"),
                        "gl_vendor": ctx.info.get("GL_VENDOR"), "timer_query": timer.q is not None},
           "pairs": {}, "engine_only": {}, "spikes": {}}

    from game.engine1.camera import OrbitState
    from game.engine1.nav import BODY, SITE, View
    from game.engine1.render import EngineRenderer
    from game.engine1.session import ExploreSession
    from game.renderer.globe.camera import CameraSnapshot

    # ---------------- engine transition spikes, cold
    t0 = time.perf_counter()
    ses = ExploreSession(week=0)
    eng = EngineRenderer(ctx, ses.assets, site_radius_m=lambda s: ses.radii[s])
    eng.set_site_sizes(ses.halfs)
    rep["spikes"]["engine_create_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
    flow = []
    sim_t = 0.0

    def eng_draw(now):
        fr = ses.frame(now, W, H, anim_s=now)
        eng.render(fbo, (0, 0, W, H), fr)

    for step in (("open", View(BODY, "earth")), ("open", View(BODY, "moon")), ("open", View(SITE, "shackleton")),
                 ("back", None), ("back", None), ("back", None)):
        ok = ses.nav.open(step[1], sim_t, ses.t_s) if step[0] == "open" else ses.nav.back(sim_t, ses.t_s)
        frames = []
        while True:
            c, g = timer.run(lambda: eng_draw(sim_t))
            frames.append((c, g))
            sim_t += 1.0 / 60.0
            if not ses.nav.busy():
                break
        for _ in range(5):  # settled frames after landing
            c, g = timer.run(lambda: eng_draw(sim_t))
            frames.append((c, g))
            sim_t += 1.0 / 60.0
        cs = [f[0] for f in frames]
        gs = [f[1] for f in frames if f[1] is not None]
        flow.append({"step": step[0] + (":" + step[1].focus if step[1] else ""), "ok": ok, "frames": len(frames),
                     "cpu_ms": stats(cs), "gpu_ms": stats(gs), "first_cpu_ms": round(cs[0], 1),
                     "spike_over_median": round(max(cs) / max(1e-6, float(np.median(cs))), 2)})
    rep["spikes"]["engine_flow_cold"] = flow
    rep["spikes"]["engine_asset_load_ms"] = {f"{k[0]}:{k[1]}": round(v, 1) for k, v in ses.assets.load_ms.items()}
    rep["spikes"]["engine_texture_upload_ms"] = {f"{k[0]}:{k[1]}": round(v, 1) for k, v in eng.uploads_ms.items()}
    rep["spikes"]["engine_last_shadow_ms"] = round(eng.last_shadow_ms, 1) if getattr(eng, "last_shadow_ms", None) else None

    def eng_body(body, pitch, dist_r, fov):
        ses.nav.stack = ses.nav.stack[:1]
        ses.nav.hop = None
        path = {"earth": [View(BODY, "earth")], "moon": [View(BODY, "earth"), View(BODY, "moon")],
                "saturn": [View(BODY, "saturn")]}[body]
        for v in path:
            ses.nav.open(v, 0.0, ses.t_s)
            ses.nav.finish(ses.t_s)
        R = ses.scene.bodies[body].radius_m

        def draw(i):
            ses.nav.set_orbit(OrbitState(-30.0 + i * 0.2, pitch, dist_r * R, fov), ses.t_s)
            eng_draw(0.0)

        return draw

    # ---------------- pairs
    for name, mk, pitch, dist_r, fov in (("globe", legacy_globe, 35.0, 2.0, 35.0), ("moon", legacy_moon, 35.0, 2.0, 35.0)):
        t0 = time.perf_counter()
        try:
            lr, style = mk(ctx)
        except Exception as exc:  # noqa: BLE001
            rep["pairs"][name] = {"legacy_error": f"{type(exc).__name__}: {exc}"}
            continue
        create_ms = (time.perf_counter() - t0) * 1000.0

        def ldraw(i, lr=lr, style=style, dist_r=dist_r, pitch=pitch, fov=fov):
            lr.render(fbo, (0, 0, W, H), CameraSnapshot(yaw_deg=-30.0 + i * 0.2, pitch_deg=pitch, distance=dist_r - 1.0,
                                                         fov_deg=fov), style, 1)

        c1, _ = timer.run(lambda: ldraw(0))
        rep["spikes"][f"legacy_{name}_create_plus_first_ms"] = round(create_ms + c1, 1)
        legacy = measure(timer, ldraw, a.frames, a.warmup)
        lr.release()
        new = measure(timer, eng_body(name if name != "globe" else "earth", pitch, dist_r, fov), a.frames, a.warmup)
        rep["pairs"][name] = {"camera": {"pitch_deg": pitch, "distance_radii": dist_r, "fov_deg": fov,
                                         "yaw": "-30 + 0.2/frame"}, "legacy": legacy, "engine": new}

    from game.giants_view.shading import ALL_LAYERS, GiantRenderer, uniforms
    from game.giants_view.spec import Camera, load_spec

    gspec = load_spec()
    t0 = time.perf_counter()
    gr = GiantRenderer(ctx)
    create_ms = (time.perf_counter() - t0) * 1000.0
    fov = float(gspec["view"]["fov_deg"])

    def gdraw(i):
        gr.draw(fbo, (0, 0, W, H), uniforms(gspec, "saturn", Camera(-30.0 + i * 0.2, 14.0, 12.5), W, H, ALL_LAYERS, "normal"))

    c1, _ = timer.run(lambda: gdraw(0))
    rep["spikes"]["legacy_saturn_create_plus_first_ms"] = round(create_ms + c1, 1)
    legacy = measure(timer, gdraw, a.frames, a.warmup)
    gr.release()
    new = measure(timer, eng_body("saturn", 14.0, 12.5, fov), a.frames, a.warmup)
    rep["pairs"]["saturn"] = {"camera": {"pitch_deg": 14.0, "distance_radii": 12.5, "fov_deg": fov,
                                         "yaw": "-30 + 0.2/frame"}, "legacy": legacy, "engine": new,
                              "note": "legacy giants quality 'normal' (procedural bands, all layers)"}

    # ---------------- engine only
    for site, path in (("shackleton", [View(BODY, "earth"), View(BODY, "moon"), View(SITE, "shackleton")]),
                       ("tongyeong", [View(BODY, "earth"), View(SITE, "tongyeong")])):
        ses.nav.stack = ses.nav.stack[:1]
        ses.nav.hop = None
        for v in path:
            ses.nav.open(v, 0.0, ses.t_s)
            ses.nav.finish(ses.t_s)
        st = ses.nav.orbit(ses.nav.current, ses.t_s)

        def sdraw(i, st=st):
            ses.nav.set_orbit(OrbitState(st.yaw_deg + i * 0.2, st.pitch_deg, st.distance, st.fov_deg), ses.t_s)
            eng_draw(i / 60.0)

        rep["engine_only"][site] = measure(timer, sdraw, a.frames, a.warmup)
    eng.release()
    rep["platform"]["gpu_readings_dropped"] = Timer.invalid
    (out / "engine1_perf.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
