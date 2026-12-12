"""Capture actual framebuffer + overlay, without editing the rendered content."""

import argparse, math, subprocess, sys
from pathlib import Path
import numpy as np
import moderngl
from PySide6.QtWidgets import QApplication
from .evidence import frame, Overlay, write
from .scene import Scene, View
from .tiles import REGIONS
from .orbits import BODIES, OVERVIEW


def run(out, video):
    folder = out / "screens"
    folder.mkdir(exist_ok=True, parents=True)
    ctx = moderngl.create_standalone_context(
        require=330, **({"backend": "egl"} if sys.platform == "linux" else {})
    )
    s = Scene(ctx)
    hud = Overlay(s)
    records = []
    size = (1440, 900)

    def save(tag, v):
        s.settle(v, size)
        im = frame(s, hud, v, size)
        assert im.save(str(folder / (tag + ".png")))
        records.append(
            dict(
                file=tag,
                body=v.body,
                yaw=v.yaw,
                pitch=v.pitch,
                distance=v.distance,
                shape=s.shape,
                level=s.lod,
                triangles=s.triangles,
                draws=s.calls,
                tiles=s.tile_count,
                ready=s.ready,
                gl=ctx.error,
                pick=s.sample(720, 450),
            )
        )
        assert not s.issues and s.ready
        print(tag, flush=True)

    for pin in "ABCD":
        save("theme_" + pin, View(pin=pin, quality=2))
    for name, (west, north, *_) in REGIONS.items():
        v = View(
            quality=2,
            yaw=west + 3,
            pitch=north - 3 + (name == "Himalaya"),
            distance=0.06,
            light=west - 21,
            clouds=False,
            labels=False,
        )
        save("region_" + name, v)
        v.debug = True
        save("pages_" + name, v)
    for name, b in BODIES.items():
        save(
            "body_" + name,
            View(
                body=name,
                j2000=True,
                quality=2,
                yaw=12,
                pitch=24,
                distance=3.95 if name == "saturn" else 2.05,
                light=-22 - ((b.phase - 325 + 180) % 360 - 180) * 0.33
                if b.parent == "sun"
                else -18,
            ),
        )
    for name, z in [("lunar", 45), ("planets", 90000), ("overview", OVERVIEW)]:
        save(name, View(quality=2, distance=z))
    save("date_line", View(yaw=179.97, pitch=66, distance=0.12, quality=2, light=156))
    save("pole", View(yaw=-179.97, pitch=89.82, distance=0.15, quality=2, light=156))
    write(out / "captures.csv", records)
    if video:
        size = (960, 540)
        command = [
            "ffmpeg",
            "-v",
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
            "-threads",
            "2",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(out / "flight.mp4"),
        ]
        with subprocess.Popen(command, stdin=subprocess.PIPE) as proc:
            v = View(
                quality=2,
                yaw=86,
                pitch=28,
                light=62,
                clouds=False,
                labels=False,
                distance=0.06,
            )
            s.settle(v, size)
            for j in range(312):
                if j == 180:
                    v.focus("saturn")
                    v.pitch = 24
                    v.light = 12
                if j == 262:
                    v.focus("moon")
                    v.pitch = 22
                    v.light = -14
                v.distance = math.exp(
                    np.interp(
                        j,
                        [0, 18, 62, 75, 110, 161, 180, 234, 261, 262, 290, 311],
                        np.log(
                            [
                                0.06,
                                0.06,
                                2.08,
                                2.08,
                                45,
                                OVERVIEW,
                                OVERVIEW,
                                3.95,
                                3.95,
                                3.1,
                                2.08,
                                2.08,
                            ]
                        ),
                    )
                )
                if j in (180, 262):
                    s.settle(v, size)
                if j > 192:
                    v.yaw += 0.58
                img = frame(s, hud, v, size)
                proc.stdin.write(bytes(img.constBits()))
        assert proc.returncode == 0
    assert not s.issues and ctx.error == "GL_NO_ERROR"
    s.release()
    ctx.release()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--video", action="store_true")
    app = QApplication([])
    run(**vars(p.parse_args()))
