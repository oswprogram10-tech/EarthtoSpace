"""Regional index and tile seam checks. Does not require a real global tile set."""

import argparse, csv, random, time
from pathlib import Path
import numpy as np
from PIL import Image
from . import tiles


def run(root, out):
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(20710)
    grid = [(x, y) for x in range(-180, 180, 6) for y in range(-84, 91, 6)]
    rng.shuffle(grid)
    # Reuse exactly the same path for every cardinality.
    route = [(rng.uniform(-540, 540), rng.uniform(-90, 90)) for _ in range(960)]
    route.extend(
        (yaw, lat)
        for yaw in (-540, -180, -179.99, 0, 179.99, 180, 540)
        for lat in (-90, -89.99, 89.99, 90)
    )
    queries = [
        (x, y, *tiles.footprint(y, rng.uniform(0.04, 0.279), 16 / 9)) for x, y in route
    ]
    with (out / "region_lookup.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            (
                "regions",
                "query_id",
                "yaw",
                "lat",
                "w_deg",
                "h_deg",
                "indexed",
                "linear",
                "indexed_us",
                "linear_us",
                "candidates",
            )
        )
        for count in (5, 100, 1000, 1800):
            idx = tiles.RegionIndex(dict(enumerate(grid[:count])))
            for j, q in enumerate(queries):
                t = time.perf_counter_ns()
                a = idx.closest(*q)
                m = time.perf_counter_ns()
                b = idx.closest(*q, linear=True)
                end = time.perf_counter_ns()
                w.writerow(
                    (
                        count,
                        j,
                        *q,
                        a,
                        b,
                        (m - t) / 1e3,
                        (end - m) / 1e3,
                        len(list(idx.candidates(*q))),
                    )
                )
                if a != b:
                    raise RuntimeError((q, a, b))
    with (out / "seams.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            (
                "region",
                "a",
                "b",
                "axis",
                "gutter_error_m",
                "normal_delta_max",
                "mask_delta_max",
            )
        )
        for name in tiles.REGIONS:
            for off, dim in ((1, 2), (5, 4)):
                maps = []
                for j in range(dim * dim):
                    with Image.open(root / f"tiles/{name}_{off + j}.png") as im:
                        with Image.open(root / f"shore/{name}_{off + j}.png") as mask:
                            data = np.frombuffer(
                                tiles.decode(im, off + j, name, mask), dtype="f2"
                            ).reshape(tiles.SIDE, tiles.SIDE, 4)
                        if not np.isfinite(data).all():
                            raise ValueError(name)
                        height = np.asarray(im, dtype="i4")
                        if im.width == tiles.SIDE + 2:
                            height = height[1:-1, 1:-1]
                        maps.append((height, data.astype("f4")))
                for j, (z, g) in enumerate(maps):
                    for axis, step in ((0, dim), (1, 1)):
                        if j // step % dim == dim - 1:
                            continue
                        zz, gg = maps[j + step]
                        error = np.abs(
                            z.take([-2, -1], axis) - zz.take([0, 1], axis)
                        ).max()
                        delta = np.abs(
                            g.take([-2, -1], axis)[..., 1:3]
                            - gg.take([0, 1], axis)[..., 1:3]
                        ).max()
                        mask_delta = np.abs(
                            g.take([-2, -1], axis)[..., 3]
                            - gg.take([0, 1], axis)[..., 3]
                        ).max()
                        w.writerow(
                            [
                                name,
                                j + off,
                                j + off + step,
                                axis,
                                error,
                                delta,
                                mask_delta,
                            ]
                        )
                        if error or delta or mask_delta:
                            raise ValueError(name)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    run(**vars(p.parse_args()))
