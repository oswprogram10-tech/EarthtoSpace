"""Registered body models in the Engine 1.0 renderer (M5-D render hook R1). Synthetic GLBs only.

What is checked here: the two switches and the rights gate (local development vs. packaged game, HOLD, rights
changed while drawing), the level direction (engine 0 = coarsest, file LOD0 = finest), units (P/M 1000 km, S 1 m)
and display scale, rings / prime meridian / poles / near side checks with right and wrong files, the GL path
(drawn, light channels, size on screen, fallback on failure, release) and that nothing changes when it is off.
Real files: NOT checked here (not readable in the cloud); see tools/m5d_body_render_check.py.
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

import body_asset_fixtures as F
import body_render_fixtures as RF
from game.body_assets import contract as C
from game.engine1.adapters import model_view as V
from game.engine1.adapters.body_models import ENV_RENDER, ModelSource, release_build
from game.engine1.body_mesh import BLEND, MeshError, load_mesh, sample_surface
from game.engine1.lod import LEGACY

NOWHERE = Path("/nonexistent-app-root")
SPECIAL = {"earth": {"texture": RF.earth_texture()}, "saturn": {"ring": (1.18, 2.25)},
           "moon": {"texture": RF.marked_texture(near_dark=True)}}


@pytest.fixture(scope="module", autouse=True)
def table():
    t = F.synthetic_table()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(C, "body_table", lambda: t)
        yield t


@pytest.fixture(scope="module")
def folder(tmp_path_factory, table):
    root = tmp_path_factory.mktemp("models")
    return root, RF.registered(root, SPECIAL)


def source(root, clock=None, **kw) -> ModelSource:
    ms = ModelSource.from_env(RF.env(root), app_root=NOWHERE, release=kw.pop("release", False))
    if clock is not None:
        ms.clock = clock
    return ms


def own(folder, tmp_path, change=None, bodies=None) -> Path:
    """A private copy of the folder (optionally with a changed manifest or rebuilt bodies)."""
    import shutil

    root = tmp_path / "own"
    shutil.copytree(folder[0], root)
    doc = copy.deepcopy(folder[1])
    for b, kw in (bodies or {}).items():
        row = next(r for r in doc["models"] if r["body_id"] == b)
        for x in row["lods"]:
            data = RF.body_glb(b, x["lod"], row["metres_per_unit"], **kw)
            (root / x["file"]).write_bytes(data)
            x["bytes"], x["sha256"] = len(data), hashlib.sha256(data).hexdigest()
    if change:
        change(doc)
    (root / C.MANIFEST_NAME).write_text(json.dumps(doc), encoding="utf-8")
    return root


# ---------------------------------------------------------------------------------------------- switches, rights
def test_off_unless_both_switches(folder):
    root = folder[0]
    assert ModelSource.from_env({}, app_root=NOWHERE) is None
    assert ModelSource.from_env(RF.env(root, render=False), app_root=NOWHERE) is None  # registry on, hook off
    ms = ModelSource.from_env({ENV_RENDER: "1"}, app_root=NOWHERE)  # hook on, registry off
    assert ms is not None and ms.resolve("earth", 2) is None and ms.status("earth").startswith("기존 그림")
    for v in ("", "0", "true", "on", "yes"):
        assert ModelSource.from_env({**RF.env(root), ENV_RENDER: v}, app_root=NOWHERE) is None


def test_session_default_is_off_and_frames_unchanged():
    from game.engine1.session import ExploreSession

    a, b = ExploreSession(week=3, models_env={}), ExploreSession(week=3)
    assert a.models is None and b.models is None
    fa, fb = a.frame(0.0, 320, 180), b.frame(0.0, 320, 180)
    assert fa.model_keys is None and all(bd.model is None for bd in fa.bodies)
    assert [(bd.id, bd.lod, bd.ro) for bd in fa.bodies] == [(bd.id, bd.lod, bd.ro) for bd in fb.bodies]


def test_all_42_resolve_with_the_right_level_direction(folder):
    ms = source(folder[0])
    for b in C.body_table():
        for want in range(3):
            ref = ms.resolve(b, want)
            assert ref is not None, (b, ms.status(b))
            assert ref.level == want and ref.lod == 2 - want  # engine 0 = coarsest = file LOD2
    assert ms.resolve("earth", 7).lod == 0  # above the top: the finest there is


def test_units_are_the_packs(folder):
    ms = source(folder[0])
    assert ms.resolve("earth", 0).metres_per_unit == 1e6 and ms.resolve("io", 0).metres_per_unit == 1e6
    assert ms.resolve("bennu", 0).metres_per_unit == 1.0
    t = C.body_table()
    for b in ("earth", "io", "bennu", "psyche"):
        ref = ms.resolve(b, 0)
        assert V.scale_check(ms.get(ref), ref.metres_per_unit, t[b])["ok"]
    # the same Bennu file read with the P unit would be 1,000,000 times too big: the check says so
    ref = ms.resolve("bennu", 0)
    assert not V.scale_check(ms.get(ref), 1e6, t["bennu"])["ok"]


def test_a_missing_level_steps_down_to_a_coarser_one(folder, tmp_path):
    root = own(folder, tmp_path)
    row = next(r for r in folder[1]["models"] if r["body_id"] == "io")
    lod0 = next(x for x in row["lods"] if x["lod"] == 0)
    (root / lod0["file"]).write_bytes(b"not a model")  # registry: hash mismatch, LOD0 dropped
    ms = source(root)
    ref = ms.resolve("io", 2)
    assert ref is not None and ref.lod == 1 and ref.level == 1


def test_model_folder_inside_the_game_folder_is_refused(folder):
    ms = ModelSource.from_env(RF.env(folder[0]), app_root=folder[0].parent)
    assert ms is not None and ms.resolve("earth", 0) is None and "게임 폴더" in ms.why


def test_packaged_game_needs_redistribution_approval(folder, tmp_path):
    assert release_build() is False  # the tests run from source
    assert source(folder[0], release=True).resolve("earth", 0) is None  # NOT_APPROVED in every pack
    root = own(folder, tmp_path, lambda d: d["rights"]["P"].update(redistribution="APPROVED"))
    ms = source(root, release=True)
    assert ms.resolve("earth", 0) is not None and ms.resolve("io", 0) is None  # only the approved pack
    assert "배포 승인" in ms.status("io")


@pytest.mark.parametrize("change", [
    lambda d: d["rights"]["S"].update(hold="two documents"), lambda d: d["rights"]["S"].update(provenance="AMBIGUOUS"),
    lambda d: d["rights"]["S"].update(status="UNCONFIRMED"), lambda d: d["rights"]["S"].update(valid_until="2001-01-01")])
def test_rights_on_hold_or_unconfirmed_are_never_drawn(folder, tmp_path, change):
    ms = source(own(folder, tmp_path, change))
    assert ms.resolve("bennu", 0) is None and ms.resolve("vesta", 2) is None
    assert ms.resolve("earth", 0) is not None  # other packs are not touched


def test_rights_change_while_drawing_drops_the_pack(folder, tmp_path):
    root = own(folder, tmp_path)
    now = [0.0]
    ms = source(root, clock=lambda: now[0])
    ref = ms.resolve("io", 0)
    assert ms.get(ref) is not None and ref.key in ms.live_keys()
    before = {p: p.read_bytes() for p in root.rglob("*.glb")}
    (root / "M/THIRD_PARTY_ASSETS.md").write_bytes(b"another text")
    assert ms.resolve("io", 0) is not None  # inside RECHECK_S: not read again yet
    now[0] = 10.0
    assert ms.resolve("io", 0) is None and ms.resolve("europa", 0) is None and ms.get(ref) is None
    assert ref.key not in ms.live_keys() and ms.resolve("earth", 0) is not None
    assert {p: p.read_bytes() for p in root.rglob("*.glb")} == before  # nothing was moved or changed


def test_stale_and_unknown_references(folder):
    ms = source(folder[0])
    assert ms.resolve("neo_bennu", 0) is None and ms.resolve("", 0) is None
    ref = ms.resolve("earth", 0)
    ms.block("earth", "test")
    assert ms.get(ref) is None and ms.resolve("earth", 0) is None


def test_ringed_body_needs_a_ring_part(folder, tmp_path):
    ms = source(own(folder, tmp_path, bodies={"saturn": {}}))  # no ring in the files
    assert ms.resolve("saturn", 0, needs_ring=True) is None and "고리" in ms.status("saturn")
    assert source(folder[0]).resolve("saturn", 0, needs_ring=True) is not None


def test_undrawable_files_fall_back_with_a_reason(folder, tmp_path, table):
    # the registry fixture's embedded PNG has a wrong IDAT length: valid signature, not decodable
    root = tmp_path / "plain"
    doc = F.build(root)
    (root / C.MANIFEST_NAME).write_text(json.dumps(doc), encoding="utf-8")
    ms = source(root)
    assert ms.resolve("io", 0) is None and "PNG" in ms.status("io")
    for kind in F.CORRUPT:
        with pytest.raises(MeshError):
            load_mesh(F.corrupt(kind))


# ---------------------------------------------------------------------------------------------- mesh and checks
def test_mesh_parts_units_and_kinds(folder):
    ms = source(folder[0])
    m = ms.mesh("saturn", 2)
    assert {p.kind for p in m.parts} == {"body", "ring"} and m.ring is not None
    ring = next(p for p in m.parts if p.kind == "ring")
    assert ring.alpha_mode == BLEND and ring.double_sided
    eq = C.body_table()["saturn"].radius_m / 1e6
    assert m.extent("body")[0] == pytest.approx(eq, rel=1e-4)
    assert m.extent("body")[1] == pytest.approx(eq * (1 - C.body_table()["saturn"].flattening), rel=1e-4)
    assert m.images[0].rgba.shape[2] == 4 and m.images[0].srgb


def test_ring_check(folder, tmp_path):
    spec = V.spec_rings("saturn")
    ms = source(folder[0])
    assert V.ring_check(ms.mesh("saturn", 2), spec)["ok"]
    wrong = load_mesh(RF.body_glb("saturn", 2, 1e6, ring=(1.6, 3.4)))
    assert not V.ring_check(wrong, spec)["ok"]
    tilted = load_mesh(RF.body_glb("saturn", 2, 1e6, ring=(1.18, 2.25), ring_tilt=27.0))
    assert tilted.ring is None and not V.ring_check(tilted, spec)["ok"]  # out of the equatorial plane: not a ring


@pytest.mark.parametrize("roll, mirror, best", [(0, False, "as_is"), (64, False, "lon+180"), (32, False, None),
                                                (0, True, None)])
def test_prime_meridian_and_handedness(roll, mirror, best):
    m = load_mesh(RF.body_glb("earth", 1, 1e6, texture=RF.earth_texture(roll=roll, mirror=mirror)))
    r = V.orientation_check(m, V.earth_reference)
    assert r["ok"] is (best == "as_is")
    if best is not None:
        assert r["best"] == best
    else:
        assert r["best"] != "as_is"


def test_upside_down_globe_is_caught():
    tex = RF.earth_texture()[::-1].copy()
    r = V.orientation_check(load_mesh(RF.body_glb("earth", 1, 1e6, texture=tex)), V.earth_reference)
    assert not r["ok"] and r["best"].startswith("upside_down")


def test_moon_near_side_and_poles():
    good = load_mesh(RF.body_glb("moon", 1, 1e6, texture=RF.marked_texture(near_dark=True)))
    turned = load_mesh(RF.body_glb("moon", 1, 1e6, texture=np.roll(RF.marked_texture(near_dark=True), 32, axis=1)))
    assert V.near_far_check(good)["ok"] and not V.near_far_check(turned)["ok"]
    assert V.pole_check(good, 0.0)["ok"]
    sat = load_mesh(RF.body_glb("saturn", 1, 1e6))
    assert V.pole_check(sat, C.body_table()["saturn"].flattening)["ok"] and not V.pole_check(sat, 0.0)["ok"]


def test_surface_sampling_reads_lon0_at_plus_z():
    tex = np.zeros((32, 64, 4), np.uint8)
    tex[..., 3] = 255
    tex[:, 31:33, 0] = 255  # a red stripe at longitude 0 (u = 0.5)
    tex[:, 47:49, 1] = 255  # green at longitude 90 E (u = 0.75)
    m = load_mesh(RF.body_glb("io", 0, 1e6, texture=tex))
    c = sample_surface(m, np.array([0.0, 0.0, 0.0, 45.0]), np.array([0.0, 90.0, -90.0, 0.0]))
    assert c[0, 0] > 0.9 and c[0, 1] < 0.1  # +Z: longitude 0
    assert c[1, 1] > 0.9 and c[1, 0] < 0.1  # +X: 90 E
    assert c[2, :3].max() < 0.1 and c[3, 0] > 0.9


# ---------------------------------------------------------------------------------------------- GL
@pytest.fixture(scope="module")
def gl():
    moderngl = pytest.importorskip("moderngl")
    try:
        ctx = moderngl.create_standalone_context(require=330, backend="egl")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"no EGL context: {exc}: model GL path NOT checked here")
    from game.engine1.render import EngineRenderer

    r = EngineRenderer(ctx, None)
    yield ctx, r
    r.release()
    ctx.release()


def draw(gl, fr, ses=None):
    from game.engine1.render import render_offscreen

    ctx, r = gl
    r.assets = ses.assets if ses is not None else None  # an explore session's own maps (Earth, Moon)
    if ses is not None:
        r.set_site_sizes(ses.halfs)
    img = render_offscreen(fr, r.assets, ses.halfs if ses else {}, ses.radii if ses else {}, ctx=ctx, renderer=r)
    lit, emis = r.read_targets()
    return img, lit, emis


def cover(img) -> int:
    return int((img.sum(-1) > 0.02).sum())


def test_every_one_of_the_42_draws_at_every_level(gl, folder):
    ms = source(folder[0])
    _, r = gl
    for b in C.body_table():
        for k in range(3):
            img, _, _ = draw(gl, V.inspection_frame(ms, b, k, V.SHOTS[2], 96, 96))
            assert b in r.models_drawn and np.isfinite(img).all() and cover(img) > 200, (b, k, ms.status(b))


def test_planet_light_only_lit_star_only_emissive(gl, folder):
    ms = source(folder[0])
    img, lit, emis = draw(gl, V.inspection_frame(ms, "earth", 1, V.SHOTS[0], 128, 128))
    c = 64
    assert lit[c, c, :3].max() > 0.0 and emis[c, c, :3].max() == 0.0
    img, lit, emis = draw(gl, V.inspection_frame(ms, "sun", 1, V.SHOTS[0], 128, 128))
    assert emis[c, c, :3].max() > 0.3 and lit[c, c, :3].max() == 0.0


@pytest.mark.parametrize("body", ["earth", "io", "bennu", "apophis"])
def test_drawn_size_matches_the_physical_radius(gl, folder, body):
    """P (1 unit = 1000 km) and S (1 unit = 1 m) bodies cover what an analytic sphere of main's radius covers."""
    ms = source(folder[0])
    dist = C.body_table()[body].mean_radius_m * 4.0
    a = cover(draw(gl, V.inspection_frame(ms, body, 2, V.SHOTS[0], 160, 160, dist))[0])
    b = cover(draw(gl, V.inspection_frame(None, body, 2, V.SHOTS[0], 160, 160, dist))[0])
    assert abs(a / b - 1.0) < 0.04, (a, b)


def test_ringed_model_draws_its_rings(gl, folder):
    ms = source(folder[0])
    img, lit, _ = draw(gl, V.inspection_frame(ms, "saturn", 2, V.SHOTS[2], 192, 192))
    noring = source(Path(folder[0]))
    noring.mesh("saturn", 0).parts[:] = [p for p in noring.mesh("saturn", 0).parts if p.kind != "ring"]  # engine 2 = LOD0
    img2, _, _ = draw(gl, V.inspection_frame(noring, "saturn", 2, V.SHOTS[2], 192, 192))
    assert cover(img) > cover(img2) * 1.3


def test_explore_page_uses_the_models_and_keeps_its_fallbacks(gl, folder):
    from game.engine1.nav import BODY
    from game.engine1.session import ExploreSession

    on = ExploreSession(week=0, models_env={**RF.env(folder[0])})
    on.models = source(folder[0])  # (the test's app root)
    off = ExploreSession(week=0)
    _, r = gl
    for path in ((), ((BODY, "earth"),), ((BODY, "earth"), (BODY, "moon")), ((BODY, "saturn"),)):
        for ses in (on, off):
            ses.nav.stack = ses.nav.stack[:1]
            ses.nav.orbits.clear()
            for v in path:
                assert ses.open(v[0], v[1], 0.0)
                ses.nav.finish(ses.t_s)
        fo, fx = on.frame(0.0, 200, 120), off.frame(0.0, 200, 120)
        io, _, _ = draw(gl, fo, on)
        drawn = list(r.models_drawn)
        ix, _, _ = draw(gl, fx, off)
        assert r.models_drawn == [] and fo.legacy is None and fx.legacy is None
        assert set(drawn) == {bd.id for bd in fo.bodies if bd.model is not None and bd.style != "star"} | (
            {"sun"} if any(bd.id == "sun" and bd.model is not None for bd in fo.bodies) else set())
        assert drawn and np.isfinite(io).all() and not np.array_equal(io, ix)


def test_overview_scale_follows_the_display_radius(gl, folder):
    from game.engine1.session import ExploreSession

    on = ExploreSession(week=0)
    on.models = source(folder[0])
    off = ExploreSession(week=0)
    fo, fx = on.frame(0.0, 320, 200), off.frame(0.0, 320, 200)
    e_on = next(bd for bd in fo.bodies if bd.id == "earth")
    assert e_on.model is not None and e_on.display < 1e-3  # the overview draws Earth far larger than physical
    io, _, _ = draw(gl, fo, on)
    ix, _, _ = draw(gl, fx, off)
    # the same bodies in the same places: lit pixels agree to a few percent (only the surfaces differ)
    assert abs(cover(io) / cover(ix) - 1.0) < 0.1
    # every body of the overview at once: later frames neither read the files again nor upload again
    _, r = gl
    assert r.model_gpu == {}  # the frame without models released them all
    reads, real = [], on.models.registry.read
    on.models.registry.read = lambda m: reads.append(m) or real(m)
    draw(gl, on.frame(0.0, 320, 200), on)
    assert len(reads) <= len(r.model_gpu)  # each file read at most once more (the CPU cache is small)
    reads.clear()
    gpu = dict(r.model_gpu)
    for t in (0.5, 1.0, 1.5):
        draw(gl, on.frame(t, 320, 200), on)
    assert reads == [] and r.model_gpu == gpu and len(gpu) == len(fo.bodies) >= 9  # (the Moon is culled at this size)
    assert all(bd.model is not None for bd in fo.bodies)


def test_off_draws_pixel_identical(gl, folder, tmp_path):
    from game.engine1.session import ExploreSession

    held = source(own(folder, tmp_path, lambda d: [r.update(status="UNCONFIRMED") for r in d["rights"].values()]))
    a, b = ExploreSession(week=5), ExploreSession(week=5)
    a.models = held  # switches on, every pack HOLD: exactly the existing picture
    ia, _, _ = draw(gl, a.frame(0.0, 200, 120), a)
    ib, _, _ = draw(gl, b.frame(0.0, 200, 120), b)
    assert np.array_equal(ia, ib)


def test_upload_failure_falls_back_in_the_same_frame(gl, folder):
    ms = source(folder[0])
    ctx, r = gl
    fr = V.inspection_frame(ms, "mars", 1, V.SHOTS[0], 96, 96)
    draw(gl, V.inspection_frame(None, "mars", 1, V.SHOTS[0], 96, 96))  # render targets of this size exist

    def broken(*a, **k):
        raise RuntimeError("out of memory (test)")

    r.ctx = type("Ctx", (), {"__getattr__": lambda s, n: getattr(ctx, n), "texture": broken})()
    try:
        img, _, _ = draw(gl, fr)
    finally:
        r.ctx = ctx
    assert "mars" not in r.models_drawn and cover(img) > 200  # the analytic sphere instead
    assert any(k[1] == "mars" for k in r.model_failures) and "GPU" in ms.status("mars")
    img, _, _ = draw(gl, V.inspection_frame(ms, "venus", 1, V.SHOTS[0], 96, 96))  # the others still draw
    assert "venus" in r.models_drawn and ms.resolve("mars", 1).lod == 2  # the failed level is skipped: next coarser


def test_gpu_objects_released(gl, folder):
    import moderngl

    ms = source(folder[0])
    ctx, _ = gl
    from game.engine1.render import EngineRenderer

    r = EngineRenderer(ctx, None)
    from game.engine1.render import render_offscreen

    objs = {}
    for b in ("earth", "saturn", "bennu"):  # only the models of the frame stay on the GPU
        render_offscreen(V.inspection_frame(ms, b, 1, V.SHOTS[0], 64, 64), None, {}, {}, ctx=ctx, renderer=r)
        assert {k[1] for k in r.model_gpu} == {"sun", b}
        objs[b] = [o for k, g in r.model_gpu.items() if k[1] == b for o in g["objs"]]
    assert all(isinstance(o.mglo, moderngl.InvalidObject) for b in ("earth", "saturn") for o in objs[b])
    render_offscreen(V.inspection_frame(ms, "bennu", 1, V.SHOTS[0], 64, 64), None, {}, {}, ctx=ctx, renderer=r)
    assert r.uploads_ms and objs["bennu"] == [o for k, g in r.model_gpu.items() if k[1] == "bennu" for o in g["objs"]]
    ms.block("bennu", "test")  # rights withdrawn: released at the next frame, the existing view instead
    render_offscreen(V.inspection_frame(ms, "bennu", 1, V.SHOTS[0], 64, 64), None, {}, {}, ctx=ctx, renderer=r)
    assert {k[1] for k in r.model_gpu} == {"sun"} and "bennu" not in r.models_drawn
    assert all(isinstance(o.mglo, moderngl.InvalidObject) for o in objs["bennu"])
    objs = [o for g in r.model_gpu.values() for o in g["objs"]]
    r.release()
    r.release()  # twice: nothing more happens
    assert r.model_gpu == {} and all(isinstance(o.mglo, moderngl.InvalidObject) for o in objs)


# ---------------------------------------------------------------------------------------------- the Windows check tool
def _tool():
    import importlib.util

    spec = importlib.util.spec_from_file_location("m5d_body_render_check", Path(__file__).resolve().parents[1]
                                                  / "tools" / "m5d_body_render_check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_check_tool_passes_a_good_folder_and_names_no_path(gl, folder, tmp_path):
    T = _tool()
    code, rep = T.run(tmp_path / "out", RF.env(folder[0]), size=96, app_root=NOWHERE)
    assert code == 0, rep.get("failed") or rep.get("error")
    assert rep["summary"] == {"bodies": 42, "with_registered_levels": 42, "levels_drawn": 126, "failed": 0}
    assert all(v["ok"] for v in rep["representative"].values())
    text = (tmp_path / "out" / T.REPORT).read_text(encoding="utf-8")
    assert str(folder[0]) not in text and str(tmp_path) not in text
    assert len(list((tmp_path / "out").glob("*.png"))) == 126 * 3 + 42 * 3 + 2  # + bennu and (R2) sun checks


def test_check_tool_reports_wrong_files(gl, folder, tmp_path):
    T = _tool()
    root = own(folder, tmp_path, bodies={"earth": {"texture": RF.earth_texture(roll=64)},
                                         "saturn": {"ring": (1.6, 3.4)},
                                         "moon": {"texture": RF.marked_texture()}})
    code, rep = T.run(tmp_path / "out", RF.env(root), size=64, app_root=NOWHERE)
    assert code == 1
    r = rep["representative"]
    assert not r["earth_meridian_poles"]["ok"] and r["earth_meridian_poles"]["best"] == "lon+180"
    assert not r["saturn_rings"]["ok"] and not r["moon_near_side"]["ok"] and r["bennu_metre"]["ok"]


def test_check_tool_refuses_bad_places_and_switches(folder, tmp_path):
    T = _tool()
    assert T.run(folder[0] / "pictures", RF.env(folder[0]), app_root=NOWHERE)[0] == 2  # inside the model folder
    assert T.run(tmp_path / "o", RF.env(folder[0]), app_root=tmp_path)[0] == 2  # inside the game folder
    assert T.run(tmp_path / "o", RF.env(folder[0], render=False), app_root=NOWHERE)[0] == 2
    assert T.run(tmp_path / "o", {ENV_RENDER: "1"}, app_root=NOWHERE)[0] == 2
    assert not (folder[0] / "pictures").exists()


def test_switch_off_imports_neither_hook_nor_registry():
    import subprocess
    import sys

    code = ("import os, sys\n"
            "os.environ.pop('ETS_M5D_BODY_RENDER', None)\n"
            "os.environ['ETS_M5D_BODY_ASSETS'] = '1'\n"  # the registry's own switch alone does not pull it in
            "from game.engine1.session import ExploreSession\n"
            "s = ExploreSession(week=1); s.frame(0.0, 64, 48)\n"
            "print(s.models, sorted(m for m in sys.modules if 'body_assets' in m or 'body_models' in m"
            " or 'body_mesh' in m))\n")
    root = Path(__file__).resolve().parents[1]
    out = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.strip().splitlines()[-1] == "None []"
