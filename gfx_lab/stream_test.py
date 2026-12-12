"""Streaming regression tests, including ownership and recovery."""

import os, sys, time, threading
from concurrent.futures import ThreadPoolExecutor
import moderngl
import numpy as np
import pytest
from PIL import Image
from .scene import ASSETS, Scene, View
from .stream import Cache, STRIPE, read_cache, store_cache
from . import tiles
from game.renderer.globe.camera import latlon_at_ndc
from game.renderer.globe.picking import dense_at_latlon


@pytest.fixture(scope="module")
def lab(tmp_path_factory):
    if not (ASSETS / "tiles/index.json").is_file():
        pytest.skip("requires 07–09 assets")
    ctx = moderngl.create_standalone_context(
        require=330,
        **(
            {"backend": "egl"}
            if sys.platform == "linux" and not os.getenv("DISPLAY")
            else {}
        ),
    )
    s = Scene(ctx, cache=tmp_path_factory.mktemp("ee"), cpu_mib=110, gpu_mib=155)
    yield s
    assert ctx.error == "GL_NO_ERROR"
    s.release()
    assert (
        not s.stream.gpu.data
        and not s.stream.cpu.data
        and len(s.stream.slots) == tiles.SLOTS
    )
    with pytest.raises(RuntimeError):
        s.stream.check()
    ctx.release()


def test_owner(lab):
    with ThreadPoolExecutor(1) as pool:
        with pytest.raises(RuntimeError):
            pool.submit(lab.stream.pump, {}, set()).result()


@pytest.mark.parametrize("policy", ["visible", "lru"])
def test_replacement(policy):
    freed = []
    c = Cache(3, policy)
    for k in range(3):
        c.put(k, k, 1, lambda k=k: freed.append(k))
    assert c.reserve(1, {0}, {0, 1})
    assert freed == ([2] if policy == "visible" else [1])
    assert not c.reserve(3, {0}, {})
    assert c.lookup(0) == 0
    c.clear()
    assert sorted(freed) == [0, 1, 2]


def test_corrupt(tmp_path):
    path = tmp_path / "entry"
    data = (b"page1", b"page2")
    store_cache(path, data)
    before = path.read_bytes()
    path.write_bytes(before[:-1] + b"0")
    with pytest.raises(ValueError):
        read_cache(path, 10)
    store_cache(path, data)
    assert path.read_bytes() == before
    assert read_cache(path, 10) == b"".join(data)


def test_stale_and_deduplicate(lab, monkeypatch):
    s = lab.stream
    original = s.decoder.decode
    gate = threading.Event()
    hits = []

    def slow(k):
        hits.append(k)
        gate.wait(3)
        return original(k)

    monkeypatch.setattr(s.decoder, "decode", slow)
    k = s.key("map", "mars", 256)
    for _ in range(12):
        s.pump({k: 1}, set())
    gate.set()
    s.job[1].result(10)
    s.pump({}, set())
    assert (
        hits == [k]
        and k not in s.gpu.data
        and k not in s.cpu.data
        and s.stats["discarded"]
    )


def test_rebuild_and_budget(lab):
    s = lab.stream
    entry = s.decoder.cache / (s.decoder.version + "-1.bin")
    entry.write_bytes(b"bad")
    v = View(quality=1)
    for _ in range(1800):
        lab.render(v, (241, 161))
        assert (
            s.bytes <= STRIPE
            and s.gpu.used <= s.gpu.budget
            and s.cpu.used <= s.cpu.budget
        )
        if lab.ready:
            break
        time.sleep(0.002)
    assert s.stats["corrupt"] == 1 and lab.ready
    assert read_cache(entry, 2048 * 1024 * 9)
    n = s.stats["uploads"]
    for _ in range(4):
        lab.render(v, (241, 161))
    assert s.stats["uploads"] == n


@pytest.mark.parametrize("region", tiles.REGIONS)
def test_pages_and_picking(lab, region):
    west, north = tiles.REGIONS[region][:2]
    v = View(yaw=west + 3, pitch=north - 3, distance=0.06)
    size = (401, 301)
    history = []
    for j in range(1200):
        v.pin = "ABCD"[j % 4]
        v.debug = bool(j % 2)
        f = lab.render(v, size)
        history.append(lab.tile_count)
        assert lab.stream.bytes <= STRIPE
        uid, y, x, m = lab.sample(200, 150)
        assert uid == dense_at_latlon(y, x, lab.dense)
        assert uid == dense_at_latlon(v.pitch, v.yaw, lab.dense)
        if lab.ready:
            break
        time.sleep(0.001)
    assert lab.ready and lab.tile_count >= 9 and not lab.issues
    assert 1 in history and history[-1] > 1
    hit = np.frombuffer(f.read(attachment=1, components=4), dtype="u1").reshape(-1, 4)
    assert (hit[:, 3] == 255).all()
    assert (
        len(set(lab.stream.get("tile", region, j) for r, j in lab.weights))
        == lab.tile_count
    )
    for a, b, axis in [(5, 6, 1), (5, 9, 0)]:

        def load(j):
            with Image.open(ASSETS / f"tiles/{region}_{j}.png") as im:
                return np.frombuffer(tiles.decode(im, j, region), dtype="f2").reshape(
                    tiles.SIDE, tiles.SIDE, 4
                )

        assert np.array_equal(
            np.take(load(a), [-2, -1], axis), np.take(load(b), [0, 1], axis)
        )


def test_missing_child(lab, monkeypatch):
    s = lab.stream
    original = s.decoder.decode
    key = s.key("tile", "Korea", 10)
    # Fault injection must reach the loader even if a previous test cached it.
    for cache in (s.cpu, s.gpu):
        if key in cache.data:
            cache.drop(key)

    def damaged(k):
        if k == key:
            raise OSError("absent")
        return original(k)

    monkeypatch.setattr(s.decoder, "decode", damaged)
    v = View(yaw=126.25, pitch=37.75, distance=0.047)
    lab.settle(v, (323, 243))
    assert key in s.fail and s.get("tile", "Korea", 1) is not None
    assert lab.sample(161, 121)[0] == dense_at_latlon(37.75, 126.25, lab.dense)
    s.fail.remove(key)
    lab.issues.clear()


def test_boundary_stress(lab):
    v = View()
    for j in range(80):
        v.yaw, v.pitch = [
            (124.0 + 0.002 * (-1) ** j, 37.0),
            (129.999, 36.0),
            (-179.99, 89.8),
            (179.99, -89.8),
            (86.0, 28.0),
        ][j % 5]
        v.distance = (0.041, 0.12, 0.279, 0.281, 2.08)[(j // 5) % 5]
        v.pin = "ABCD"[j % 4]
        lab.render(v, (323, 241))
        uid, y, x, m = lab.sample(161, 120)
        assert uid == dense_at_latlon(y, x, lab.dense)
    lab.settle(View(), (323, 241))
    assert lab.stream.gpu.evictions > 0 and not lab.issues


def test_focus_meridian():
    for pitch in (-70, 0, 70, 84):
        v = View(yaw=179.9, pitch=pitch, distance=0.22)
        cursor = (0.31, -0.24)
        goal = latlon_at_ndc(v.snap(), *cursor, 1.6)
        for d in np.geomspace(0.22, 0.04, 48):
            v.zoom(d, cursor, 1.6)
            np.testing.assert_allclose(
                latlon_at_ndc(v.snap(), *cursor, 1.6), goal, atol=1e-8
            )


def test_cap_and_wrap():
    assert tiles.footprint(89.99, 0.04, 1.6)[0] == 180
    assert tiles.footprint(-89.99, 0.04, 1.6)[0] == 180
    for y in (-90, -89.8, 89.8, 90):
        assert tiles.select(180, y, 0.05, 960, 540, 2)[0] is None
    a, b = [tiles.select(x, 66, 0.068, 960, 540, 2) for x in (-180, 180)]
    assert a == b and a[0] == "Bering"
    assert tiles.select(32, 79, 0.098, 960, 540, 2)[0] == "Svalbard"
    for lon in (-540, -180, 180, 540):
        for y in (-89.9, 0, 89.9):
            index = tiles.RegionIndex(
                {"n": (-180, 90), "s": (174, -84), "mesh": (177, 3)}
            )
            q = (lon, y, *tiles.footprint(y, 0.12, 1.6))
            assert index.closest(*q) == index.closest(*q, linear=True)


def test_alps_stitched():
    if not (ASSETS / "tiles/Alps_17.png").exists():
        pytest.skip("requires GFX10 assets")
    with Image.open(ASSETS / "tiles/Alps_17.png") as im:
        assert np.std(np.asarray(im)[-201:-1, 1:-1]) > 10
