"""Component probes in a fresh process, with destructive frees ONLY after last draw."""

import argparse, csv, ctypes, gc, sys, tempfile
from pathlib import Path
import moderngl, psutil
from PySide6.QtWidgets import QApplication
from gfx_lab import scene, reference
from gfx_lab.evidence import frame, Overlay

M = 2**20


def trim():
    if sys.platform.startswith("linux"):
        fn = getattr(ctypes.CDLL(None), "malloc_trim", None)
        if fn:
            fn(0)


def trace(out, variant, mode, fenced=False, separate=False):
    out.mkdir(exist_ok=True, parents=True)
    proc = psutil.Process()
    result = []

    def point(phase, s=None):
        p = proc.memory_full_info()
        cpu = gl = surf = pages = 0
        if s:
            if hasattr(s, "stream"):
                c = s.stream
                cpu = c.cpu.used
                gl = c.gpu.used
                pages = c.slot_bytes * 24
            if s.target and s.buffers:
                surf = 12 * s.target.width * s.target.height
        rss = p.rss / M
        row = dict(
            phase=phase,
            rss=round(rss, 2),
            delta=round(rss - result[-1]["rss"], 2) if result else 0,
            uss=round(getattr(p, "uss", 0) / M, 2),
            cpu=round(cpu / M, 2),
            gpu_est=round(gl / M, 2),
            atlas_est=round(pages / M, 2),
            fbo_est=round(surf / M, 2),
            threads=proc.num_threads(),
        )
        result.append(row)
        print(phase, row["rss"], row["delta"], flush=True)
        with (out / f"{variant}_{mode}.csv").open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(row))
            w.writeheader()
            w.writerows(result)

    _app = QApplication([])
    point("qt")
    if mode == "imports":
        return
    tmp = tempfile.TemporaryDirectory()
    if mode == "decode":
        import numpy as np
        from PIL import Image
        from gfx_lab.stream import Decoder

        h = np.asarray(Image.open(scene.ASSETS / "earth/height.png"), "i4") - 32768
        d = Decoder(scene.ASSETS, h, Path(tmp.name))
        point("heights")
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(1) as pool:
            for q in (0, 1, 2, 2):
                blocks, cost = pool.submit(
                    d.decode, ("earth", "earth", q, d.version)
                ).result()
                label = str(q) + ("disk" if cost["disk_hits"] else "cold")
                point(label)
                del blocks
                gc.collect()
                point(label + "_free")
                trim()
                point(label + "_trim")
        point("worker_closed")
        return
    ctx = moderngl.create_standalone_context(
        require=330, **({"backend": "egl"} if sys.platform == "linux" else {})
    )
    print(ctx.info["GL_RENDERER"])
    point("context")
    if mode == "driver":
        bufs = []
        for size in [(960, 540), (1920, 1080)]:
            for _ in range(4):
                f = ctx.framebuffer(
                    [ctx.texture(size, 4), ctx.texture(size, 4)],
                    ctx.depth_renderbuffer(size),
                )
                f.use()
                f.clear(0.1, 0.2, 0.3)
                bufs.append(f)
            ctx.finish()
            point("4_fbo_" + str(size[0]))
        for f in bufs:
            for col in f.color_attachments:
                col.release()
            f.depth_attachment.release()
            f.release()
        ctx.finish()
        point("released_fbos")
        trim()
        point("trim_fbos")
        tex = []
        for n, b in [(3, 1), (4, 1), (1, 2)]:
            t = ctx.texture((4096, 2048), n, dtype="f2" if b == 2 else "f1")
            for y in range(0, 2048, 128):
                t.write(bytes(4096 * 128 * b * n), viewport=(0, y, 4096, 128))
            t.build_mipmaps()
            tex.append(t)
        ctx.finish()
        point("earth4k")
        for t in tex:
            t.release()
        ctx.finish()
        point("free_earth")
        trim()
        point("trim_gl")
        ctx.release()
        point("context_closed")
        return
    legacy = mode == "legacy"
    s = reference.Scene(ctx) if legacy else scene.Scene(ctx, cache=Path(tmp.name))
    hud = Overlay(s)
    if fenced:
        original = s.render

        def render_and_wait(*args):
            target = original(*args)
            ctx.finish()
            return target

        s.render = render_and_wait
    point("init", s)
    size = (960, 540)
    for n, q in enumerate([0, 1, 2, 0, 1, 2]):
        v = scene.View(quality=q)
        if not legacy:
            s.settle(v, size)
        frame(s, hud, v, size)
        point("q" + str(q) + "_" + str(n // 3), s)
    v = scene.View(quality=2, yaw=86, pitch=28, distance=0.068)
    if not legacy:
        s.settle(v, size)
    frame(s, hud, v, size)
    point("terrain", s)
    for _ in range(100):
        frame(s, hud, v, size)
    point("steady", s)
    gc.collect()
    point("gc", s)
    trim()
    point("trim", s)
    if not legacy:
        old = (
            reference.Scene(ctx, shared=s)
            if "shared" in __import__("inspect").signature(reference.Scene).parameters
            and not separate
            else reference.Scene(ctx)
        )
        frame(old, Overlay(old), v, size)
        point("comparison", s)
        old.release()
        del old
        gc.collect()
        trim()
        point("comparison_freed", s)
        s.stream.cpu.clear()
        point("cpu_freed", s)
        s.stream.gpu.clear()
        ctx.finish()
        point("gpu_freed", s)
    if fenced:
        del s.render, original, render_and_wait
    for b in reversed(s.buffers):
        b.release()
    s.buffers.clear()
    point("fbo_freed", s)
    s.release()
    del s, hud
    gc.collect()
    ctx.finish()
    point("scene_freed")
    trim()
    point("trim_scene")
    ctx.release()
    gc.collect()
    trim()
    point("context_closed")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--variant", required=True)
    p.add_argument("--fenced", action="store_true")
    p.add_argument("--separate", action="store_true")
    p.add_argument(
        "--mode",
        choices=["imports", "legacy", "scene", "driver", "decode"],
        required=True,
    )
    p.add_argument("--out", type=Path, required=True)
    trace(**vars(p.parse_args()))
