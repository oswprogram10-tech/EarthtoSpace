"""Reconstruct synchronous upload stages with GL completion fences. Run under either checkout."""

import argparse, csv, gc, io, sys, tracemalloc
from pathlib import Path
from time import perf_counter as now

import numpy as np
from PIL import Image
import moderngl
import psutil

from gfx_lab.scene import ASSETS, Scene, View, QUALITY


def run(out):
    ctx = moderngl.create_standalone_context(
        require=330, **({"backend": "egl"} if sys.platform == "linux" else {})
    )
    stats = []
    proc = psutil.Process()
    cycle = -1

    def measure(label, fn):
        start = now()
        result = fn()
        stats.append(
            (
                cycle,
                label,
                round((now() - start) * 1000, 4),
                proc.memory_info().rss,
                tracemalloc.get_traced_memory()[1],
            )
        )
        return result

    program = ctx.program
    ctx.program = lambda **kw: measure("shader_compile_link", lambda: program(**kw))
    tracemalloc.start()
    s = measure("startup_inclusive", lambda: Scene(ctx))
    for cycle in range(6):
        q = cycle % 3
        w = QUALITY[q]
        tracemalloc.reset_peak()

        def upload(name, data, size, n, dtype="f1"):
            def create():
                texture = ctx.texture(size, n, data, dtype=dtype)
                ctx.finish()
                return texture

            t = measure(name + "_upload_sync", create)
            measure(name + "_mips_sync", lambda: (t.build_mipmaps(), ctx.finish()))
            t.release()

        for name in ("surface", "relief"):
            b = measure(name + "_read", (ASSETS / f"earth/{name}.png").read_bytes)
            im = Image.open(io.BytesIO(b))
            measure(name + "_decode", im.load)

            def prepare():
                if im.width == w:
                    return im.tobytes()

                def resize(c):
                    return c.resize((w, w // 2), Image.Resampling.BOX)

                return (
                    Image.merge("RGBA", list(map(resize, im.split())))
                    if im.mode == "RGBA"
                    else resize(im)
                ).tobytes()

            upload(
                name,
                measure(name + "_prepare", prepare),
                (w, w // 2),
                len(im.getbands()),
            )

        def dem():
            return np.asarray(
                Image.fromarray(s.heights.astype("f4") * 0.001).resize(
                    (w, w // 2), Image.Resampling.BOX
                ),
                "f2",
            ).tobytes()

        upload("dem", measure("dem_prepare", dem), (w, w // 2), 1, "f2")
        data = measure("mesh_read", (ASSETS / "models/sphere_0.npz").read_bytes)
        with np.load(io.BytesIO(data), allow_pickle=False) as z:
            v, i = measure("mesh_parse", lambda: (z["vertices"], z["indices"]))
        vb, ib = measure(
            "mesh_prepare", lambda: (v.astype("f4").tobytes(), i.astype("u4").tobytes())
        )
        a, b, _ = measure(
            "mesh_upload_sync", lambda: (ctx.buffer(vb), ctx.buffer(ib), ctx.finish())
        )
        a.release()
        b.release()
        measure(
            "cache_lookup_10000",
            lambda: [s.meshes.get(("sphere", 0)) for _ in range(10000)],
        )
        measure("allocate_touch_32MiB", lambda: np.ones(2**25, dtype="u1"))
        measure("forced_gc", gc.collect)
        measure(
            "ui_switch_render_sync",
            lambda: (s.render(View(quality=q), (960, 540)), ctx.finish()),
        )
    s.release()
    assert ctx.error == "GL_NO_ERROR"
    ctx.release()
    with Path(out).open("w", newline="") as f:
        csv.writer(f).writerows(
            [("cycle", "stage", "ms", "rss_bytes", "tracemalloc_peak_bytes"), *stats]
        )


if __name__ == "__main__":
    arg = argparse.ArgumentParser()
    arg.add_argument("out")
    run(arg.parse_args().out)
