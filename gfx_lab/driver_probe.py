"""Repeat identical draws without new decodes or uploads. Vary fence cadence."""

import argparse, gc, sys, time, hashlib
from pathlib import Path
import moderngl, psutil
from PySide6.QtWidgets import QApplication
from gfx_lab.scene import Scene, View
from gfx_lab.evidence import write


def run(out, every, count):
    out.mkdir(parents=True, exist_ok=True)
    ctx = moderngl.create_standalone_context(
        require=330, **({"backend": "egl"} if sys.platform == "linux" else {})
    )
    proc = psutil.Process()
    s = Scene(ctx)
    size = (960, 540)
    v = View(quality=2)
    start = time.monotonic()
    rows = []

    def mark(stage, frame, digest=""):
        info = proc.memory_info()
        rows.append(
            dict(
                stage=stage,
                frame=frame,
                fence_every=every,
                elapsed_s=round(time.monotonic() - start, 5),
                rss_mib=round(info.rss / 2**20, 3),
                cpu=s.stream.cpu.used,
                gpu_est=s.stream.gpu.used,
                uploads=s.stream.stats["uploads"],
                pixels=digest,
            )
        )

    for _ in range(2000):
        f = s.render(v, size)
        ctx.finish()
        if s.ready:
            break
        time.sleep(0.002)
    assert s.ready and not s.issues
    before = hashlib.sha256(f.read()).hexdigest()
    mark("ready", 0, before)
    for i in range(1, count + 1):
        f = s.render(v, size)
        if every and i % every == 0:
            ctx.finish()
        assert s.stream.bytes == 0
        mark("submit", i)
        if rows[-1]["rss_mib"] > 1900:
            raise MemoryError("probe stopped at 1900 MiB")
    ctx.finish()
    after = hashlib.sha256(f.read()).hexdigest()
    mark("finished", count, after)
    assert before == after and ctx.error == "GL_NO_ERROR"
    s.release()
    ctx.release()
    gc.collect()
    mark("released", count)
    write(out / f"cadence_{every}.csv", rows)
    print(
        every,
        rows[0]["rss_mib"],
        max(x["rss_mib"] for x in rows),
        rows[-1]["rss_mib"],
        before,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--every", type=int, required=True)
    p.add_argument("--count", type=int, default=96)
    app = QApplication([])
    run(**vars(p.parse_args()))
