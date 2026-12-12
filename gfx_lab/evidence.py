"""Measure scene, synchronized GL completion, readback and HUD. No simulation ticks."""

import argparse
import csv
import json
import math
import platform
import subprocess
from pathlib import Path
from time import perf_counter as clock

import moderngl
import numpy as np
import psutil
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from .hud import Overlay
from .orbits import OVERVIEW
from .scene import ASSETS, QUALITY, Scene, View
from .themes import LENSES

SCENES = {
    "globe": {},
    "continent": dict(distance=0.85, labels=False),
    "markers": dict(distance=0.67, pitch=46, yaw=14),
    "province": dict(distance=0.17, pitch=37.56, yaw=126.98, light=102),
    "dem": dict(distance=0.068, pitch=27.6, yaw=85.6, light=64, clouds=False),
    "lunar": dict(distance=45.0),
    "solar": dict(distance=OVERVIEW),
    "stress": dict(distance=OVERVIEW, stress=True),
    "themes": {},
    "zoom": {},
}


def frame(scene, hud, v, size):
    target = scene.render(v, size)
    scene.ctx.finish()
    pixels = target.read(components=4)
    im = QImage(pixels, *size, QImage.Format.Format_RGBA8888).mirrored(False, True)
    with QPainter(im) as p:
        hud.draw(p, v)
    return im


def write(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as stream:
        csvout = csv.DictWriter(stream, fieldnames=list(rows[0]))
        csvout.writeheader()
        csvout.writerows(rows)


def bench(ctx, out, frames):
    proc = psutil.Process()
    rss = lambda: proc.memory_info().rss / 2**20
    size = (960, 540)
    start = clock()
    s = Scene(ctx)
    hud = Overlay(s)
    frame(s, hud, View(quality=0), size)
    init = (clock() - start) * 1000
    results, raw, loads = [], [], []
    for quality in (0, 1, 2):
        for name, kwargs in SCENES.items():
            v = View(quality=quality, **kwargs)
            t = clock()
            frame(s, hud, v, size)
            first = (clock() - t) * 1000
            timings = []
            for n in range(frames + 4):
                t = clock()
                if name == "themes":
                    v.pin = "ABCD"[n % 4]
                if name == "zoom":
                    v.distance = 0.08 * (OVERVIEW / 0.08) ** (
                        0.5 - 0.5 * math.cos(4 * math.pi * n / frames)
                    )
                v.yaw += 0.085
                frame(s, hud, v, size)
                elapsed = (clock() - t) * 1000
                if n >= 4:
                    timings.append(elapsed)
                    raw.append(
                        dict(
                            scene=name,
                            texture=QUALITY[quality],
                            frame=n - 4,
                            ms=round(elapsed, 4),
                            triangles=s.triangles,
                            calls=s.calls,
                            labels=hud.count,
                            rss=round(rss(), 2),
                        )
                    )
            assert ctx.error == "GL_NO_ERROR"
            results.append(
                dict(
                    scene=name,
                    texture=QUALITY[quality],
                    size="960x540",
                    samples=frames,
                    fps=round(1000 / np.mean(timings), 2),
                    mean_ms=round(np.mean(timings), 3),
                    p95_ms=round(np.percentile(timings, 95), 3),
                    p99_ms=round(np.percentile(timings, 99), 3),
                    max_ms=round(max(timings), 3),
                    init_ms=round(init, 2),
                    first_scene_ms=round(first, 2),
                    rss_mib=round(rss(), 2),
                    vram_mib="N/A",
                    triangles_max=max(x["triangles"] for x in raw[-frames:]),
                    gl_calls_max=max(x["calls"] for x in raw[-frames:]),
                    labels_max=max(x["labels"] for x in raw[-frames:]),
                )
            )
            print(results[-1], flush=True)
            write(out / "RENDER_BENCHMARK.csv", results)
    write(out / "frames.csv", raw)
    for i in range(12):
        v = View(quality=i % 3)
        t = clock()
        frame(s, hud, v, size)
        loads.append(
            dict(
                cycle=i // 3,
                texture=QUALITY[i % 3],
                switch_frame_ms=round((clock() - t) * 1000, 3),
                rss_mib=round(rss(), 2),
                objects=len(s.keep),
            )
        )
    write(out / "asset_switch.csv", loads)
    system = dict(
        os=platform.platform(),
        cpu=platform.processor(),
        ram_bytes=psutil.virtual_memory().total,
        gpu=ctx.info["GL_RENDERER"],
        vendor=ctx.info["GL_VENDOR"],
        gl=ctx.info["GL_VERSION"],
        asset_bytes=sum(f.stat().st_size for f in ASSETS.rglob("*") if f.is_file()),
        python=platform.python_version(),
    )
    if Path("/proc/cpuinfo").exists():
        system["cpu"] = next(
            line.split(":")[-1].strip()
            for line in Path("/proc/cpuinfo").read_text().splitlines()
            if "model name" in line
        )
        for f in ("cpu.max", "memory.max"):
            if (Path("/sys/fs/cgroup") / f).exists():
                system[f] = (Path("/sys/fs/cgroup") / f).read_text().strip()
    (out / "system.json").write_text(json.dumps(system, indent=2))
    s.release()


def capture(ctx, out, video):
    s = Scene(ctx)
    hud = Overlay(s)
    folder = out / "screens"
    folder.mkdir(exist_ok=True)

    def save(name, v):
        im = frame(s, hud, v, (1440, 900))
        assert im.save(str(folder / (name + ".png")))

    for pin, era in zip("ABCD", [1, 3, 4, 5]):
        save("theme_" + pin, View(pin=pin, era=era, quality=2))
    for i, lens in enumerate(LENSES):
        save("lens_" + lens, View(lens=i, quality=2, distance=0.85, pitch=41, yaw=21))
    for name in ("markers", "dem", "lunar", "solar", "stress", "province"):
        save(name, View(quality=2, **SCENES[name]))
    for body in (
        "moon",
        "mars",
        "venus",
        "jupiter",
        "saturn",
        "bennu",
        "phobos",
        "ceres",
        "pluto",
        "sun",
    ):
        save(
            body,
            View(
                body=body,
                yaw=8,
                pitch=23,
                quality=2,
                distance=3.9 if body == "saturn" else 2.08,
            ),
        )
    if video:
        size = (960, 540)
        cmd = [
            "ffmpeg",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgba",
            "-s",
            "960x540",
            "-r",
            "24",
            "-i",
            "-",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(out / "zoom.mp4"),
        ]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
            v = View()
            for n in range(384):
                t = n / 383
                v.yaw = 85.6 - 65 * math.sin(t * math.pi)
                v.pitch = 28
                v.light = v.yaw - 25
                v.distance = math.exp(
                    np.interp(
                        t,
                        [0, 0.04, 0.17, 0.25, 0.35, 0.49, 0.56, 0.7, 0.81, 1],
                        np.log(
                            [
                                0.084,
                                0.084,
                                2.08,
                                2.08,
                                45,
                                OVERVIEW,
                                OVERVIEW,
                                45,
                                2.08,
                                0.084,
                            ]
                        ),
                    )
                )
                video_frame = frame(s, hud, v, size)
                proc.stdin.write(bytes(video_frame.constBits()))
        assert proc.returncode == 0
    s.release()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=Path("../review"))
    parser.add_argument("--frames", type=int, default=40)
    parser.add_argument("--screens", action="store_true")
    parser.add_argument("--video", action="store_true")
    args = parser.parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    app = QApplication([])
    ctx = moderngl.create_standalone_context(
        require=330, **({"backend": "egl"} if platform.system() == "Linux" else {})
    )
    if args.screens:
        capture(ctx, args.out, args.video)
    else:
        bench(ctx, args.out, args.frames)
