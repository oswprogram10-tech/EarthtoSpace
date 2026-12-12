"""One CPU worker, immutable payloads, one context owner. No OpenGL on worker."""

import hashlib, io, json, os, threading, tempfile, mmap
from collections import Counter, OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter as clock

import numpy as np
from PIL import Image
from . import tiles

MIB = 1 << 20
STRIPE = 4 * MIB
VERSION = "r3"
EARTH = ("earth/surface.png", "earth/relief.png", "earth/height.png")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def catalog(root):
    files = {
        p.relative_to(root).as_posix(): digest(p.read_bytes())
        for p in root.rglob("*")
        if p.suffix in (".npz", ".png", ".jpg")
    }
    packets = []
    for src in EARTH[:2]:
        with Image.open(root / src) as im:
            packets.append(resize(im, 512).tobytes())
    with Image.open(root / EARTH[2]) as im:
        z = (np.asarray(im, "f4") - 32768) * 0.001
        packets.append(np.asarray(resize(Image.fromarray(z), 512), "f2").tobytes())
    store_cache(root / "preview.bin", packets)
    files["preview.bin"] = digest((root / "preview.bin").read_bytes())
    (root / "catalog.json").write_text(json.dumps(files, sort_keys=True))
    return files


def resize(im, w):
    if im.width <= w:
        return im

    def box(c):
        return c.resize((w, w // 2), Image.Resampling.BOX)

    if im.mode == "RGBA":
        return Image.merge("RGBA", list(map(box, im.split())))
    return box(im)


def read_cache(path, size):
    with path.open("rb") as f:
        header = f.read(32)
        data = f.read(size + 1)
    if len(data) != size or hashlib.sha256(data).digest() != header:
        raise ValueError("damaged disk entry")
    return data


def mapped_cache(path, size):
    """Read-only slices hold the mapping only through final upload."""
    with path.open("rb") as f:
        if os.fstat(f.fileno()).st_size != 32 + size:
            raise ValueError("damaged disk entry")
        mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
    data = memoryview(mm)[32:]
    if hashlib.sha256(data).digest() != mm[:32]:
        data.release()
        mm.close()
        raise ValueError("damaged disk entry")
    return data


def store_cache(path, blocks):
    path.parent.mkdir(exist_ok=True, parents=True)
    checksum = hashlib.sha256()
    for b in blocks:
        checksum.update(b)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(checksum.digest())
        tmp.writelines(blocks)
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


class Cache:
    """Byte bounded; over-budget requests are declined, never evict live resources."""

    def __init__(self, budget, policy="visible"):
        self.budget, self.policy = budget, policy
        self.data = OrderedDict()
        self.used = self.evictions = self.hits = self.misses = 0

    def lookup(self, k):
        if k in self.data:
            self.hits += 1
            self.data.move_to_end(k)
            return self.data[k][0]
        self.misses += 1

    def drop(self, k):
        obj, n, release = self.data.pop(k)
        self.used -= n
        release()
        self.evictions += 1

    def reserve(self, n, live, visible):
        while self.used + n > self.budget:
            eligible = [k for k in self.data if k not in live]
            if not eligible:
                return False
            k = min(eligible, key=lambda k: self.policy == "visible" and k in visible)
            self.drop(k)
        return True

    def put(self, k, obj, n, release=lambda: None):
        assert k not in self.data and self.used + n <= self.budget
        self.data[k] = obj, n, release
        self.used += n

    def clear(self):
        while self.data:
            self.drop(next(iter(self.data)))


def cache_dir():
    return (
        Path(
            os.getenv("LOCALAPPDATA")
            or os.getenv("XDG_CACHE_HOME")
            or Path.home() / ".cache"
        )
        / "EarthtoSpaceLab"
    )


class Decoder:
    def __init__(self, root, heights, cache):
        self.root, self.heights, self.cache = root, heights, cache
        try:
            self.index = json.loads((root / "catalog.json").read_bytes())
        except (OSError, ValueError):
            self.index = {}
        self.version = (
            VERSION + digest(json.dumps(self.index, sort_keys=True).encode())[:16]
        )
        self.research = os.environ.get("GFX_RESEARCH_MODELS")

    def decode(self, key):
        kind, name, j, version = key
        costs = Counter()
        t = clock()

        def mark(stage):
            nonlocal t
            end = clock()
            costs[stage] += 1000 * (end - t)
            t = end

        def data(path):
            buf = (self.root / path).read_bytes()
            mark("read_ms")
            if self.index and digest(buf) != self.index.get(path):
                raise ValueError("checksum " + path)
            mark("verify_ms")
            return io.BytesIO(buf)

        def image(path):
            im = Image.open(data(path))
            im.decodermaxblock = 16 * MIB
            im.load()
            mark("decode_ms")
            return im

        if kind == "earth":
            w = 1024 << j
            size = w * w // 2
            path = self.cache / (version + f"-{j}.bin")
            if self.index:
                try:
                    raw = mapped_cache(path, 9 * size)
                    mark("disk_ms")
                    costs["disk_hits"] = 1
                    return (
                        raw[: 3 * size],
                        raw[3 * size : 7 * size],
                        raw[7 * size :],
                    ), costs
                except ValueError:
                    costs["corrupt"] += 1
                except OSError:
                    pass
            blocks = []
            for src in EARTH[:2]:
                im = image(src)
                with im:
                    blocks.append(resize(im, w).tobytes())
                mark("prepare_ms")
            m = Image.fromarray(self.heights.astype("f4") * 0.001).resize(
                (w, w // 2), Image.Resampling.BOX
            )
            blocks.append(np.asarray(m, "f2").tobytes())
            mark("prepare_ms")
            if list(map(len, blocks)) != [size * 3, size * 4, size * 2]:
                raise ValueError("Earth layout")
            if self.index:
                try:
                    store_cache(path, blocks)
                except OSError:
                    costs["cache_write_error"] += 1
                mark("disk_ms")
        elif kind == "tile":
            coast = f"shore/{name}_{j}.png"
            blocks = [
                tiles.decode(
                    image(f"tiles/{name}_{j}.png"),
                    j,
                    name,
                    image(coast) if coast in self.index else None,
                )
            ]
        elif kind == "mask":
            blocks = [image("earth/lakes.png").convert("L").tobytes()]
        elif kind == "map":
            b = resize(image(f"textures/{name}.jpg").convert("RGB"), j)
            if b.size != (j, j // 2):
                raise ValueError("image resolution")
            blocks = [b.tobytes()]
        else:
            if name == "patch":
                from .scene import patch_grid

                v, i = patch_grid((192, 88, 28)[j])
                v = v.reshape(-1, 8)
            else:
                if name.startswith("research_"):
                    src = Path(self.research) / (
                        name.removeprefix("research_") + f"_{j}.npz"
                    )
                    stream = io.BytesIO(src.read_bytes())
                    mark("read_ms")
                else:
                    stream = data(f"models/{name}_{j}.npz")
                with np.load(stream, allow_pickle=False) as z:
                    v, i = z["vertices"], z["indices"]
                mark("mesh_ms")
            if (
                v.shape[1:] != (8,)
                or i.size % 3
                or i.min() < 0
                or i.max() >= len(v)
                or not np.isfinite(v).all()
            ):
                raise ValueError("mesh")
            blocks = [v.astype("f4").tobytes(), i.astype("u4").tobytes()]
        mark("prepare_ms")
        return tuple(blocks), costs


class Stream:
    def __init__(self, scene, cache=None, gpu_mib=192, cpu_mib=112, policy="visible"):
        self.owner = threading.get_ident()
        self.scene = scene
        self.ctx = scene.ctx
        cache = cache or cache_dir()
        self.decoder = Decoder(scene.root, scene.heights, cache)
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="decode")
        self.cpu = Cache(cpu_mib * MIB, policy)
        self.slot_bytes = tiles.SIDE**2 * 8
        self.gpu = Cache(gpu_mib * MIB - tiles.SLOTS * self.slot_bytes, policy)
        self.atlas = scene.own(
            self.ctx.texture_array((tiles.SIDE, tiles.SIDE, tiles.SLOTS), 4, dtype="f2")
        )
        self.slots = set(range(tiles.SLOTS))
        self.job = self.stage = None
        self.stats = Counter()
        self.fail = set()
        self.pending = {}
        self.disposed = False

    def key(self, *args):
        return (*args, self.decoder.version)

    def check(self):
        if self.disposed or threading.get_ident() != self.owner:
            raise RuntimeError("GL owner required")

    def discard(self):
        if self.stage:
            for obj in self.stage["objects"][::-1]:
                obj.release()
            self.stage = None
            self.stats["discarded"] += 1

    def cancel(self, requests):
        if self.stage and self.stage["key"] not in requests:
            self.discard()
        if self.job and self.job[1].done():
            k, future = self.job
            self.job = None
            try:
                blocks, costs = future.result()
                self.stats.update(costs)
                self.stats["decoded"] += 1
                if k not in requests:
                    self.stats["discarded"] += 1
                else:
                    n = sum(map(len, blocks))
                    live = {self.stage["key"]} if self.stage else set()
                    if not self.cpu.reserve(n, live, requests):
                        raise ValueError("CPU capacity")
                    self.cpu.put(k, blocks, n)
            except Exception as exc:
                self.failure(k, exc)

    def failure(self, k, exc):
        self.fail.add(k)
        self.stats["failed"] += 1
        self.scene.issues.add(f"{k[1]} {k[2]} {type(exc).__name__}")

    def pump(self, requests, live):
        self.check()
        start = clock()
        self.bytes = self.upload_ms = 0
        self.cancel(requests)
        self.pending = {}
        for k in sorted(requests, key=requests.get):
            if k not in self.fail and self.gpu.lookup(k) is None:
                self.pending[k] = requests[k]
        self.stats["lookup_ms"] += 1000 * (clock() - start)
        if not self.job:
            for k in self.pending:
                if self.cpu.lookup(k) is None:
                    self.job = k, self.pool.submit(self.decoder.decode, k)
                    break
        if not self.stage:
            for k in self.pending:
                if k not in self.cpu.data:
                    continue
                blocks = self.cpu.lookup(k)
                total = sum(map(len, blocks))
                n = (
                    0
                    if k[0] == "tile"
                    else total
                    if k[0] == "mesh"
                    else (total * 4 + 2) // 3
                )
                before = clock()
                if not self.gpu.reserve(n, live, requests):
                    self.failure(k, MemoryError())
                    break
                if k[0] == "tile" and not self.slots:
                    victim = next(
                        (
                            x
                            for x in self.gpu.data
                            if x[0] == "tile" and x not in live and x not in requests
                        ),
                        None,
                    )
                    if victim is None:
                        continue
                    self.gpu.drop(victim)
                self.stats["evict_ms"] += 1000 * (clock() - before)
                self.stage = dict(
                    key=k, objects=[], blocks=blocks, n=n, offset=0, part=0
                )
                break
        if self.stage:
            before = clock()
            k = self.stage["key"]
            try:
                self.upload()
            except Exception as exc:
                self.discard()
                self.failure(k, exc)
            self.upload_ms = 1000 * (clock() - before)
            self.stats["upload_ms"] += self.upload_ms
            self.stats["bytes"] += self.bytes
        self.block_ms = 1000 * (clock() - start)

    def upload(self):
        a = self.stage
        k = a["key"]
        kind, name, j, _ = k
        part = a["part"]
        b = a["blocks"][part]
        objects = a["objects"]

        def release():
            for obj in objects[::-1]:
                obj.release()

        if kind == "tile":
            slot = min(self.slots)
            self.atlas.write(b, viewport=(0, 0, slot, tiles.SIDE, tiles.SIDE, 1))
            self.slots.remove(slot)
            self.gpu.put(k, slot, 0, lambda: self.slots.add(slot))
            self.bytes = len(b)
        elif kind == "mesh":
            if sum(map(len, a["blocks"])) > STRIPE:
                raise ValueError("mesh budget")
            for block in a["blocks"]:
                objects.append(self.ctx.buffer(block))
                self.bytes += len(block)
            vb, ib = objects
            fmt = (
                (self.scene.stations, [(vb, "3f 20x", "p")])
                if name == "station"
                else (self.scene.prog, [(vb, "3f 3f 2f", "pos", "normal", "uv")])
            )
            vao = self.ctx.vertex_array(*fmt, index_buffer=ib)
            objects.append(vao)
            self.gpu.put(k, (vao, len(a["blocks"][1]) // 12), a["n"], release)
        else:
            w = (1024 << j) if kind == "earth" else 4096 if kind == "mask" else j
            channels = 1 if kind == "mask" else (3, 4, 1)[part]
            stride = w if kind == "mask" else w * (3, 4, 2)[part]
            y = a["offset"]
            if y == 0:
                tex = self.ctx.texture(
                    (w, w // 2), channels, dtype="f2" if part == 2 else "f1"
                )
                tex.repeat_y = False
                objects.append(tex)
            tex = objects[-1]
            if y < w // 2:
                end = min(y + STRIPE // stride, w // 2)
                view = memoryview(b)[y * stride : end * stride]
                tex.write(view, viewport=(0, y, w, end - y))
                self.bytes = len(view)
                a["offset"] = end
                return
            # One indivisible driver call per frame. Time is measured, not guaranteed.
            tex.build_mipmaps()
            a["offset"] = 0
            a["part"] += 1
            if a["part"] < len(a["blocks"]):
                return
            self.gpu.put(k, tuple(objects), a["n"], release)
        # Keep GPU residents and avoid a redundant CPU copy of global layers.
        if kind in ("earth", "mask"):
            self.cpu.drop(k)
        # Payloads over the steady target may be staged within the hard limit.
        # Do not remove a waiting upload, only already published duplicates.
        for old in list(self.cpu.data):
            if self.cpu.used <= 32 * MIB:
                break
            if old in self.gpu.data or old not in self.pending:
                self.cpu.drop(old)
        self.stage = None
        self.stats["uploads"] += 1
        self.pending.pop(k, None)

    def get(self, *args):
        k = self.key(*args)
        if k in self.gpu.data:
            return self.gpu.data[k][0]

    def close(self):
        self.check()
        self.pool.shutdown(wait=True, cancel_futures=True)
        self.job = None
        self.discard()
        self.cpu.clear()
        self.gpu.clear()
        self.disposed = True
        self.decoder.heights = None
        self.scene = None


if __name__ == "__main__":
    import argparse

    args = argparse.ArgumentParser()
    args.add_argument("root", type=Path)
    catalog(args.parse_args().root)
