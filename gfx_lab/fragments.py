"""Interleave rendering policies. Force the same vertex path for all samples."""

import argparse, hashlib, random, sys, time
from pathlib import Path
import numpy as np
import moderngl
from PIL import Image
from .scene import Scene, View
from .evidence import write


class Probe(Scene):
    def shader(self, name):
        source = super().shader(name)
        if name == "surface.vert":
            return source.replace("if(fullDepth>=0)", "if(false)")
        return source.replace(
            "uniform int inspect", "uniform int probeMask;\nuniform int inspect"
        ).replace(
            "    vec2 x=dx*border",
            """    if(probeMask>0){
        float a=probeMask==1?(solid?1.:0.):mask;
        color=vec4(a,a,a,1.);return;
    }
    vec2 x=dx*border""",
        )


def steps(field):
    """Pixel edges belonging to uninterrupted horizontal/vertical runs >= 12 px."""
    runs = []
    for z in (field, field.T):
        for row in z[1:] != z[:-1]:
            toggle = np.diff(np.pad(row.astype("i4"), 1))
            runs.extend(np.flatnonzero(toggle == -1) - np.flatnonzero(toggle == 1))
    lengths = np.array(runs)
    return dict(
        edges=int(lengths.sum()),
        longest=int(lengths.max(initial=0)),
        fraction_ge12=round(
            float(lengths[lengths >= 12].sum() / max(1, lengths.sum())), 6
        ),
    )


def run(out, frames=60):
    rng = random.Random(10001)
    out.mkdir(parents=True, exist_ok=True)
    c = moderngl.create_standalone_context(
        require=330, **({"backend": "egl"} if sys.platform == "linux" else {})
    )
    s = Probe(c)
    size = (960, 540)
    rows = []
    metrics = []
    captures = []
    for region, x, y in (("Korea", 127, 37), ("Himalaya", 86, 27.5)):
        v = View(
            yaw=x,
            pitch=y,
            distance=0.068,
            light=x - 20,
            clouds=False,
            quality=2,
            labels=False,
            pin="C",
            lod=0,
        )
        s.settle(v, size)
        assert s.full_depth == 2 and s.tile_count == 21 and s.ready and not s.issues
        signals = {}
        for j, key in enumerate(("coarse", "regional"), 1):
            s.prog["probeMask"].value = j
            rgb = s.render(v, size).read()
            mask = np.frombuffer(rgb, "u1").reshape(size[1], size[0], 3)[::-1, :, 0]
            Image.fromarray(mask).save(out / f"{region}_{key}.png")
            metrics.append(dict(region=region, field=key, **steps(mask >= 128)))
        s.prog["probeMask"].value = 0
        variants = {
            "parents": (False, True),
            "direct": (True, True),
            "hard": (True, False),
        }
        for name, (direct, soft) in variants.items():
            v.direct_tiles, v.smooth_coast = direct, soft
            for _ in range(3):
                f = s.render(v, size)
            rgb = f.read()
            hit = f.read(attachment=1, components=4)
            signals[name] = (rgb, hit)
            Image.frombytes("RGB", size, rgb).transpose(
                Image.Transpose.FLIP_TOP_BOTTOM
            ).save(out / f"{region}_{name}.png")
            captures.append(
                dict(
                    region=region,
                    variant=name,
                    pixels=hashlib.sha256(rgb).hexdigest(),
                    hit=hashlib.sha256(hit).hexdigest(),
                    triangles=s.triangles,
                    pages=s.tile_count,
                )
            )
        assert len(set(hit for _, hit in signals.values())) == 1
        a, b = [
            np.frombuffer(signals[key][0], "u1").astype("i2")
            for key in ("direct", "parents")
        ]
        print(
            region,
            "max LSB",
            abs(a - b).max(),
            "changed channels",
            np.count_nonzero(a - b),
            flush=True,
        )
        assert abs(a - b).max() <= 1
        for i in range(frames):
            order = list(variants)
            rng.shuffle(order)
            for name in order:
                v.direct_tiles, v.smooth_coast = variants[name]
                timer = c.query(time=True)
                c.finish()
                start = time.perf_counter()
                with timer:
                    s.render(v, size)
                c.finish()
                ms = 1000 * (time.perf_counter() - start)
                rows.append(
                    dict(
                        region=region,
                        pair=i,
                        variant=name,
                        fenced_ms=round(ms, 5),
                        gl_elapsed_ns=timer.elapsed,
                        triangles=s.triangles,
                        pages=s.tile_count,
                    )
                )
                assert c.error == "GL_NO_ERROR" and s.ready and not s.issues
        write(out / "samples.csv", rows)
        write(out / "coverage.csv", metrics)
        write(out / "frames.csv", captures)
    s.release()
    c.release()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--frames", type=int, default=60)
    run(**vars(p.parse_args()))
