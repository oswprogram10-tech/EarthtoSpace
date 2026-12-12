"""Repeatable, fenced frame measurements. Run once per variant, in a fresh process."""

import argparse, json, platform, sys, tempfile, time, math, gc
from pathlib import Path
from time import perf_counter as now
import numpy as np
import psutil
import moderngl
from PySide6.QtWidgets import QApplication
from gfx_lab.evidence import SCENES, frame, write, Overlay
from gfx_lab import scene
from gfx_lab.orbits import OVERVIEW


def run(out, baseline, frames, travel):
    out.mkdir(parents=True, exist_ok=True)
    temp = tempfile.TemporaryDirectory()
    ctx = moderngl.create_standalone_context(
        require=330, **({"backend": "egl"} if sys.platform == "linux" else {})
    )
    proc = psutil.Process()

    def rss():
        return round(proc.memory_info().rss / 2**20, 2)

    env = {k: ctx.info[k] for k in ("GL_VENDOR", "GL_RENDERER", "GL_VERSION")}
    env.update(
        platform=platform.platform(),
        python=platform.python_version(),
        vram="NOT_MEASURED",
    )
    print(env, flush=True)
    (out / "environment.json").write_text(json.dumps(env, indent=2))
    if baseline and hasattr(scene, "Stream"):
        from gfx_lab import reference as renderer
    else:
        renderer = scene
    start = now()
    s = renderer.Scene(ctx, **({} if baseline else {"cache": Path(temp.name)}))
    stream = getattr(s, "stream", None)
    hud = Overlay(s)
    init = (now() - start) * 1000
    size = (960, 540)
    blocked = 0
    if baseline:
        sync = s.upload

        def upload(q):
            nonlocal blocked
            t = now()
            sync(q)
            blocked = (now() - t) * 1000

        s.upload = upload
    raw = []
    loads = []
    bench = []

    def one(label, v, i):
        nonlocal blocked
        blocked = 0
        begin = now()
        frame(s, hud, v, size)
        end = now()
        if stream:
            blocked = stream.block_ms
        row = dict(
            scene=label,
            quality=1024 << v.quality,
            n=i,
            ms=round(1000 * (end - begin), 4),
            load_main_ms=round(blocked, 4),
            upload_ms=round(stream.upload_ms, 4) if stream else "",
            upload_bytes=stream.bytes if stream else "",
            rss=rss(),
            draws=s.calls,
            triangles=s.triangles,
            tiles=s.tile_count
            if stream
            else int(
                s.local is not None
                and v.body == "earth"
                and v.distance < 0.28
                and 79 < v.yaw < 91
                and 23 < v.pitch < 31
                and v.quality > 0
            ),
            ready=int(getattr(s, "ready", True)),
            active_q=s.quality,
            gpu_est_mib=round((stream.gpu.used + 24 * stream.slot_bytes) / 2**20, 3)
            if stream
            else "",
            cpu_mib=round(stream.cpu.used / 2**20, 3) if stream else "",
            gpu_hits=stream.gpu.hits if stream else "",
            gpu_misses=stream.gpu.misses if stream else "",
            gpu_evictions=stream.gpu.evictions if stream else "",
            cpu_evictions=stream.cpu.evictions if stream else "",
            discarded=stream.stats["discarded"] if stream else "",
        )
        raw.append(row)
        return row

    def settle(v):
        if stream:
            s.settle(v, size)
        frame(s, hud, v, size)

    def summary(name, q, rows):
        times = [r["ms"] for r in rows]
        stat = dict(
            variant="baseline" if baseline else "streamed",
            scene=name,
            texture=q,
            size="%dx%d" % size,
            samples=len(rows),
            fps=round(1000 / np.mean(times), 2),
            mean_ms=round(np.mean(times), 3),
            p95_ms=round(np.percentile(times, 95), 3),
            p99_ms=round(np.percentile(times, 99), 3),
            max_ms=max(times),
            load_main_max_ms=max(r["load_main_ms"] for r in rows),
            upload_max_ms=max(r["upload_ms"] for r in rows),
            rss_max_mib=max(r["rss"] for r in rows),
            vram="NOT_MEASURED",
            draws_max=max(r["draws"] for r in rows),
            triangles_max=max(r["triangles"] for r in rows),
            tiles_max=max(r["tiles"] for r in rows),
            ready_frames=sum(r["ready"] for r in rows),
        )
        bench.append(stat)
        print(name, q, stat["mean_ms"], stat["p95_ms"], stat["rss_max_mib"], flush=True)
        write(out / "summary.csv", bench)

    settle(renderer.View(quality=0))
    for j in range(12):
        q = (j + 1) % 3
        v = renderer.View(quality=q)
        start = now()
        index = len(raw)
        while True:
            row = one("switch", v, j)
            if row["ready"]:
                break
            if now() - start > 90:
                raise TimeoutError()
            time.sleep(0.001)
        total = 1000 * (now() - start)
        group = raw[index:]
        loads.append(
            dict(
                cycle=j // 3,
                q=1024 << q,
                frames=len(group),
                total_ms=round(total, 2),
                first_frame_ms=group[0]["ms"],
                max_frame_ms=max(r["ms"] for r in group),
                max_load_main_ms=max(r["load_main_ms"] for r in group),
                max_upload_ms=max(r["upload_ms"] for r in group),
                rss=rss(),
            )
        )
        write(out / "switch.csv", loads)
    for q in range(3):
        for label, options in dict(SCENES, planets={"distance": 90000.0}).items():
            v = renderer.View(quality=q, **options)
            settle(v)
            for n in range(frames + 4):
                if label == "themes":
                    v.pin = "ABCD"[n % 4]
                if label == "zoom":
                    v.distance = 0.08 * (OVERVIEW / 0.08) ** (
                        0.5 - 0.5 * math.cos(4 * math.pi * n / frames)
                    )
                v.yaw += 0.085
                one(label, v, n - 4)
            summary(label, 1024 << q, raw[-frames:])
            assert ctx.error == "GL_NO_ERROR"
    size = (480, 270)
    v = renderer.View(quality=2)
    # Exact repeated path, including close approaches and fast region changes.
    sites = [(86, 28), (127, 37), (9, 47), (-68, -19), (125, 11)]
    for n in range(travel):
        section = (n // 40) % 5
        x, y = sites[section]
        v.yaw = x + 2 * math.sin(n * math.pi / 20)
        v.pitch = y
        v.distance = 0.048 * (45 / 0.048) ** (0.5 - 0.5 * math.cos(n * math.pi / 20))
        v.pin = "ABCD"[n % 4]
        one("travel", v, n)
        if n % 10 == 0:
            time.sleep(0.001)
    summary("travel", 4096, raw[-travel:])
    for n in range(120):
        v.focus(("earth", "mars", "venus", "saturn", "earth", "jupiter")[n % 6])
        v.yaw, v.pitch = sites[n % 5]
        v.distance = (0.05, 2.08, 45, 3.9, 0.055, OVERVIEW)[n % 6]
        one("cancel", v, n)
    summary("cancel", 4096, raw[-120:])
    settle(renderer.View(quality=2))
    write(out / "frames.csv", raw)
    info = dict(scene_init_ms=init, issues=sorted(s.issues), rss_before_release=rss())
    if stream:
        info.update(
            metrics=dict(stream.stats),
            cpu_hits=stream.cpu.hits,
            cpu_misses=stream.cpu.misses,
            gpu_hits=stream.gpu.hits,
            gpu_misses=stream.gpu.misses,
            cpu_evictions=stream.cpu.evictions,
            gpu_evictions=stream.gpu.evictions,
        )
    s.release()
    ctx.finish()
    gc.collect()
    info.update(gl=ctx.error, rss_after_release=rss())
    (out / "metrics.json").write_text(json.dumps(info, indent=2))
    ctx.release()
    temp.cleanup()
    assert not s.issues and info["gl"] == "GL_NO_ERROR", info


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--baseline", action="store_true")
    p.add_argument("--frames", type=int, default=48)
    p.add_argument("--travel", type=int, default=2000)
    app = QApplication([])
    run(**vars(p.parse_args()))
