"""M5-D render hook R2: the three P1 findings of the Windows review of R1 (126 real GLB, 378 draws) and the Haumea
radius check. Synthetic GLBs only (tests/body_render_fixtures.py); the real files are NOT used here.

1. The real Sun file has a black base colour and gets its light from emissiveTexture x emissiveFactor: R1 drew it
   with 0 emission, and the existing disc under it hid that. Now: glTF emission (factor, texture,
   KHR_materials_emissive_strength) for every model; for a star model the existing picture draws the glow only and
   never the disc, so the disc pixels are the model's own emission (checked by the emission map's own pattern, and by
   a model that emits ~0 showing a dark disc). A star model without emission is refused (the existing picture).
2. The model program used to be compiled in the renderer's constructor: a compile failure broke the renderer even
   with the hook OFF and left 15 GL objects alive. Now it is made on first use; the constructor releases what it
   made when anything fails (0 live).
3. A model that fails to draw (exception or GL error) used to stop the frame, unrecorded. Now: recorded per body,
   GL state set again, that body drawn the existing way in the same frame; upload and draw failures release that
   model's GL objects exactly once.
4. Haumea: the mean vertex distance of a tri-axial mesh is not its radius; the check fits an ellipsoid.
"""

from __future__ import annotations

import dataclasses
from collections import Counter
from pathlib import Path

import numpy as np
import pytest

import body_asset_fixtures as F
import body_render_fixtures as RF
from game.body_assets import contract as C
from game.engine1 import shaders as S
from game.engine1.adapters import model_view as V
from game.engine1.adapters.body_models import ModelSource
from game.engine1.body_mesh import MeshError, load_mesh, sample_surface

NOWHERE = Path("/nonexistent-app-root")
HAUMEA_KM = (852.0, 513.0, 1161.0)  # x (lon 90 E), y (pole: the shortest), z (lon 0)


@pytest.fixture(scope="module", autouse=True)
def table():
    t = F.synthetic_table()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(C, "body_table", lambda: t)
        yield t


@pytest.fixture(scope="module")
def folder(tmp_path_factory, table):
    root = tmp_path_factory.mktemp("models")
    return root, RF.registered(root, {"earth": {"texture": RF.earth_texture()}, "saturn": {"ring": (1.18, 2.25)},
                                      "moon": {"texture": RF.marked_texture(near_dark=True)},
                                      "haumea": {"axes_km": HAUMEA_KM}})


def source(root) -> ModelSource:
    return ModelSource.from_env(RF.env(root), app_root=NOWHERE, release=False)


def rebuilt(folder, tmp_path, bodies: dict) -> ModelSource:
    """A private copy of the registered folder with ``bodies`` rebuilt by body_glb(**kwargs)."""
    import hashlib
    import json
    import shutil

    root = tmp_path / "own"
    shutil.copytree(folder[0], root)
    doc = json.loads(json.dumps(folder[1]))
    for b, kw in bodies.items():
        row = next(r for r in doc["models"] if r["body_id"] == b)
        for x in row["lods"]:
            data = RF.body_glb(b, x["lod"], row["metres_per_unit"], **kw)
            (root / x["file"]).write_bytes(data)
            x["bytes"], x["sha256"] = len(data), hashlib.sha256(data).hexdigest()
    (root / C.MANIFEST_NAME).write_text(json.dumps(doc), encoding="utf-8")
    return source(root)


# ---------------------------------------------------------------------------------------------- glTF emission (CPU)
def test_sun_like_material_is_read_as_emission():
    m = load_mesh(RF.body_glb("sun", 2, 1e6))
    p = m.parts[0]
    assert p.base_color == (0.0, 0.0, 0.0, 1.0) and p.image is None  # black base colour, no base texture
    assert p.emissive == (1.0, 1.0, 1.0) and p.emissive_image is not None and m.emits
    e = sample_surface(m, np.array([0.0, 0.0]), np.array([0.0, 90.0]), channel="emissive")
    assert e[0, 1] > 0.9 and e[0, 0] < 0.1  # the green band around longitude 0
    assert e[1, 0] > 0.9 and e[1, 2] < 0.1  # yellow elsewhere
    assert np.allclose(sample_surface(m, np.array([0.0]), np.array([0.0]))[0, :3], 0.0)  # the base colour is black


def test_emission_factor_strength_and_defaults():
    m = load_mesh(RF.body_glb("sun", 2, 1e6, material={**RF.SUN_LIKE, "emissive": (0.5, 0.25, 0.0),
                                                       "emissive_strength": 4.0}))
    assert m.parts[0].emissive == (2.0, 1.0, 0.0) and m.parts[0].emissive_image is None
    # glTF default emissiveFactor is 0: a texture without a factor emits nothing
    m = load_mesh(RF.body_glb("sun", 2, 1e6, material={"base_factor": (0, 0, 0, 1), "base_texture": False,
                                                       "emissive_image": RF.sun_texture()}))
    assert not m.emits and m.parts[0].emissive_image is not None
    assert not load_mesh(RF.body_glb("earth", 2, 1e6)).emits  # planets: unchanged, no emission


@pytest.mark.parametrize("material, why", [
    ({"emissive": (1.0, -1.0, 0.0)}, "emissiveFactor"),
    ({"emissive": (1.0, 1.0, 1.0), "emissive_image": RF.sun_texture(), "emissive_uv": 1, "uv1": True},
     "different UV sets"),
])
def test_bad_emission_is_refused(material, why):
    with pytest.raises(MeshError, match=why):
        load_mesh(RF.body_glb("earth", 2, 1e6, material=material))


# ---------------------------------------------------------------------------------------------- Haumea (CPU)
@pytest.mark.parametrize("lod", [0, 1, 2])
def test_haumea_radius_is_judged_by_its_ellipsoid(table, lod):
    m = load_mesh(RF.body_glb("haumea", lod, 1e6, axes_km=HAUMEA_KM))
    before = [p.vertices.copy() for p in m.parts]
    sc = V.scale_check(m, 1e6, table["haumea"])
    assert sc["method"] == "ellipsoid_geometric_mean" and abs(sc["ratio"] - 1.0) < 0.002 and sc["ok"]
    assert np.allclose(sc["ellipsoid_semi_axes_m"], [1161e3, 852e3, 513e3], rtol=0.002)
    assert abs((1161 * 852 * 513) ** (1 / 3) * 1e3 / table["haumea"].mean_radius_m - 1.0) < 1e-4  # main = geo. mean
    if lod == 2:  # R1's mean vertex distance misjudged the coarsest level (the Windows finding)
        assert not (V.ROUND_SCALE[0] <= sc["mean_vertex_ratio"] <= V.ROUND_SCALE[1])
    assert all(np.array_equal(a, p.vertices) for a, p in zip(before, m.parts))  # the model is not rescaled
    wrong = V.scale_check(m, 1e6 * 1.1, table["haumea"])  # a 10 % size error is still caught
    assert not wrong["ok"]


def test_every_synthetic_body_passes_the_scale_check(folder, table):
    ms = source(folder[0])
    for b in table:
        for k in range(3):
            ref = ms.resolve(b, k)
            sc = V.scale_check(ms.get(ref), ref.metres_per_unit, table[b])
            assert sc["ok"] and sc["method"] == "ellipsoid_geometric_mean", (b, k, sc["ratio"])


def test_points_that_are_not_an_ellipsoid_use_the_vertex_distance():
    assert V.fit_ellipsoid(np.random.default_rng(1).normal(size=(5, 3))) is None  # too few
    flat = np.random.default_rng(2).normal(size=(200, 3)) * (1.0, 1.0, 0.0)
    assert V.fit_ellipsoid(flat) is None


# ---------------------------------------------------------------------------------------------- GL helpers
class GLTrack:
    """Counts the GL objects the renderer makes and every release() call on each (by patching moderngl classes).
    Timer queries are not counted: moderngl 5.13 gives them no release() (the driver frees them with the context)."""

    MAKERS = ("program", "buffer", "vertex_array", "texture", "framebuffer", "renderbuffer", "depth_renderbuffer",
              "simple_framebuffer")

    def __init__(self, mp):
        import moderngl

        self.mgl = moderngl
        self.made, self.releases, self.held = [], Counter(), {}
        for name in self.MAKERS:
            real = getattr(moderngl.Context, name)

            def maker(ctx, *a, _real=real, **k):
                o = _real(ctx, *a, **k)
                self.made.append(o)
                return o
            mp.setattr(moderngl.Context, name, maker)
        for cls in (moderngl.Buffer, moderngl.Program, moderngl.VertexArray, moderngl.Texture, moderngl.Framebuffer,
                    moderngl.Renderbuffer):
            real = cls.release

            def rel(obj, _real=real):
                self.held[id(obj)] = obj  # held: an id is never reused for another object while counted
                self.releases[id(obj)] += 1
                return _real(obj)
            mp.setattr(cls, "release", rel)

    def live(self) -> list:
        return [o for o in self.made if not isinstance(o.mglo, self.mgl.InvalidObject)]

    def kinds(self, objs) -> dict:
        return dict(Counter(type(o).__name__ for o in objs))

    def released_more_than_once(self) -> list:
        return [o for o in self.held.values() if self.releases[id(o)] > 1]


@pytest.fixture()
def ctx():
    moderngl = pytest.importorskip("moderngl")
    try:
        c = moderngl.create_standalone_context(require=330, backend="egl")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"no EGL context: {exc}: model GL path NOT checked here")
    yield c
    c.release()


def render(ctx, r, fr, ses=None):
    from game.engine1.render import render_offscreen

    r.assets = ses.assets if ses is not None else None  # an explore session's own maps (Earth, Moon)
    img = render_offscreen(fr, r.assets, ses.halfs if ses else {}, ses.radii if ses else {}, ctx=ctx, renderer=r)
    lit, emis = r.read_targets()
    return img, lit, emis


def disc_px(fr, scale: float = 1.0):
    """Pixel mask of the sun's disc (radius x scale) in an inspection frame of the sun alone."""
    bd = next(b for b in fr.bodies if b.id == "sun")
    h, w = fr.height, fr.width
    t = np.tan(np.radians(fr.camera.fov_deg) * 0.5)
    d = float(np.linalg.norm(bd.ro))  # eye distance in radii
    ang = np.arcsin(min(1.0, scale / d))
    rpx = np.tan(ang) / t * h * 0.5
    yy, xx = np.mgrid[0:h, 0:w]
    return np.hypot(xx - (w - 1) / 2, yy - (h - 1) / 2), rpx


# ---------------------------------------------------------------------------------------------- 1. the Sun
def test_sun_disc_is_the_models_own_emission(ctx, folder):
    from game.engine1.render import STAR_EMIS_GAIN, EngineRenderer

    ms = source(folder[0])
    r = EngineRenderer(ctx, None)
    try:
        fr = V.inspection_frame(ms, "sun", 0, V.SHOTS[0], 160, 160)
        _, lit, emis = render(ctx, r, fr)
        assert "sun" in r.models_drawn
        rr, rpx = disc_px(fr)
        inside, ring = rr < rpx * 0.15, (rr > rpx * 1.08) & (rr < rpx * 1.25)
        e = emis[inside, :3].mean(0)
        # the emission map's green band faces the camera (longitude 0): never the existing disc's colour
        assert e[1] > 0.9 * STAR_EMIS_GAIN * 0.8 and e[0] < 0.15 and lit[inside, :3].max() == 0.0, e
        assert emis[ring, :3].max(1).mean() > 0.2  # the existing glow stays, around the model's limb
        side = V.inspection_frame(ms, "sun", 0, V.Shot("lon90", 90.0, 0.0), 160, 160)
        _, _, emis2 = render(ctx, r, side)
        e2 = emis2[inside, :3].mean(0)
        assert e2[0] > 0.9 and e2[1] > 0.6 and e2[2] < 0.15, e2  # yellow away from the band: it is the texture
        # the existing picture (no models) has a flat-coloured disc: different from the model's
        _, _, emis0 = render(ctx, r, V.inspection_frame(None, "sun", 0, V.SHOTS[0], 160, 160))
        assert emis0[inside, 1].mean() < e[1] * 0.9 and emis0[inside, 0].mean() > 0.5
    finally:
        r.release()


def test_a_star_model_that_emits_nearly_nothing_shows_dark(ctx, folder, tmp_path):
    """The existing disc must not hide a model's missing light: the glow is drawn only outside the model."""
    from game.engine1.render import EngineRenderer

    ms = rebuilt(folder, tmp_path, {"sun": {"material": {**RF.SUN_LIKE, "emissive": (1e-4, 1e-4, 1e-4)}}})
    r = EngineRenderer(ctx, None)
    try:
        fr = V.inspection_frame(ms, "sun", 0, V.SHOTS[0], 160, 160)
        _, _, emis = render(ctx, r, fr)
        rr, rpx = disc_px(fr)
        assert "sun" in r.models_drawn
        assert emis[rr < rpx * 0.9, :3].max() < 0.01  # dark: the model's own (near zero) light, nothing under it
        assert emis[(rr > rpx * 1.08) & (rr < rpx * 1.25), :3].max(1).mean() > 0.2  # glow outside
    finally:
        r.release()


def test_a_star_model_without_emission_is_refused(ctx, folder, tmp_path):
    from game.engine1.render import EngineRenderer

    ms = rebuilt(folder, tmp_path, {"sun": {"material": {}}})  # R1's synthetic sun: grey base colour, no emission
    r = EngineRenderer(ctx, None)
    try:
        fr = V.inspection_frame(ms, "sun", 0, V.SHOTS[0], 160, 160)
        _, _, emis = render(ctx, r, fr)
        rr, rpx = disc_px(fr)
        assert "sun" not in r.models_drawn and "발광 재질 없음" in ms.status("sun")
        assert emis[rr < rpx * 0.5, :3].max(1).mean() > 0.5  # the existing disc, not a black one
    finally:
        r.release()


def test_emission_on_a_planet_model_adds_light(ctx, folder, tmp_path):
    from game.engine1.render import EngineRenderer

    ms = rebuilt(folder, tmp_path, {"mars": {"material": {"emissive": (0.3, 0.0, 0.0)}}})
    r = EngineRenderer(ctx, None)
    try:
        _, lit, emis = render(ctx, r, V.inspection_frame(ms, "mars", 1, V.SHOTS[0], 128, 128))
        assert "mars" in r.models_drawn and lit[64, 64, :3].max() > 0.0
        assert abs(emis[64, 64, 0] - 0.3) < 0.01 and emis[64, 64, 1:3].max() == 0.0
        _, _, emis = render(ctx, r, V.inspection_frame(source(folder[0]), "mars", 1, V.SHOTS[0], 128, 128))
        assert emis[64, 64, :3].max() == 0.0  # no emissiveFactor: no emission, as in R1
    finally:
        r.release()


# ---------------------------------------------------------------------------------------------- 2. the program
def _same(a, b) -> bool:
    return a.shape == b.shape and np.array_equal(a, b)


def test_model_program_failure_breaks_nothing_and_leaves_nothing(ctx, folder, monkeypatch):
    from game.engine1.render import EngineRenderer
    from game.engine1.session import ExploreSession

    off = ExploreSession(week=2)
    good = EngineRenderer(ctx, None)
    ref = render(ctx, good, off.frame(0.0, 160, 96), off)[0]
    good.release()
    track = GLTrack(monkeypatch)
    monkeypatch.setattr(S, "MODEL_FS", S.MODEL_FS.replace("void main() {", "void main() { this is not glsl;", 1))
    r = EngineRenderer(ctx, None)  # R1: this raised (the model program was made here)
    assert r.p_model is None
    img = render(ctx, r, off.frame(0.0, 160, 96), off)[0]
    assert _same(img, ref) and r.p_model is None and r.model_program_error == ""  # OFF: never even compiled
    ms = source(folder[0])
    img = render(ctx, r, V.inspection_frame(ms, "earth", 1, V.SHOTS[0], 96, 96))[0]
    assert r.models_drawn == [] and int((img.sum(-1) > 0.02).sum()) > 200  # the existing picture
    assert r.model_program_error and "모델 셰이더" in ms.status("earth")
    r.release()
    assert track.live() == [] and track.released_more_than_once() == []


@pytest.mark.parametrize("broken", ["SKY_FS", "PROP_FS", "COMPOSITE_FS"])
def test_a_failing_renderer_constructor_leaves_no_gl_object(ctx, monkeypatch, broken):
    from game.engine1.render import EngineRenderer

    track = GLTrack(monkeypatch)
    monkeypatch.setattr(S, broken, getattr(S, broken).replace("void main()", "void main() { nope; }\nvoid unused()", 1))
    with pytest.raises(Exception):  # noqa: B017 - the GLSL compiler's own error
        EngineRenderer(ctx, None)
    assert track.made and track.live() == [], track.kinds(track.live())
    assert track.released_more_than_once() == []


def test_the_constructor_makes_no_model_program(ctx, monkeypatch):
    from game.engine1.render import EngineRenderer

    track = GLTrack(monkeypatch)
    r = EngineRenderer(ctx, None)
    try:
        assert track.kinds(track.made).get("Program") == 8 and r.p_model is None  # R1 made 9 (the model's too)
    finally:
        r.release()
    assert track.live() == [] and track.released_more_than_once() == []


# ---------------------------------------------------------------------------------------------- 3. draw failures
def _without(fr, body: str):
    """The same frame with ``body`` drawn the existing way (the reference for a same-frame fallback)."""
    bodies = [dataclasses.replace(b, model=None) if b.id == body else b for b in fr.bodies]
    keys = frozenset(k for k in (fr.model_keys or ()) if k[1] != body)
    return dataclasses.replace(fr, bodies=bodies, model_keys=keys)


def test_a_draw_that_raises_falls_back_in_the_same_frame(ctx, folder, monkeypatch):
    from game.engine1.render import EngineRenderer

    ms = source(folder[0])
    fr = V.inspection_frame(ms, "mars", 1, V.SHOTS[2], 128, 128)
    ref_r = EngineRenderer(ctx, None)
    ref = render(ctx, ref_r, _without(fr, "mars"))[0]
    ref_r.release()
    track = GLTrack(monkeypatch)
    r = EngineRenderer(ctx, None)
    real = r._draw_model

    def bad(fr_, bd, g, tfbo):
        if bd.id != "mars":
            return real(fr_, bd, g, tfbo)
        tfbo.depth_mask = False  # leave the GL state as a half-finished draw would
        r.ctx.scissor = (0, 0, 1, 1)
        r.ctx.disable(r.mgl.BLEND | r.mgl.DEPTH_TEST)
        r.ctx.depth_func = ">"
        raise RuntimeError("draw failed (test)")

    r._draw_model = bad
    img = render(ctx, r, fr)[0]
    assert "mars" not in r.models_drawn and "sun" in r.models_drawn
    assert _same(img, ref)  # the existing Mars, the model Sun, everything else as if nothing had failed
    assert "그리기 실패" in ms.status("mars") and any(k[1] == "mars" for k in r.model_failures)
    mars = [o for o in track.made if track.releases[id(o)]]
    assert not any(k[1] == "mars" for k in r.model_gpu) and mars  # its GL objects were released
    r._draw_model = real
    render(ctx, r, V.inspection_frame(ms, "mars", 1, V.SHOTS[2], 128, 128))  # next frame: a coarser level draws
    assert "mars" in r.models_drawn and ms.resolve("mars", 1).lod == 2
    r.release()
    assert track.live() == [] and track.released_more_than_once() == []


@pytest.mark.parametrize("stage", ["upload", "draw"])
def test_a_gl_error_without_an_exception_is_a_failure_too(ctx, folder, monkeypatch, stage):
    import moderngl

    from game.engine1.render import EngineRenderer

    ms = source(folder[0])
    fr = V.inspection_frame(ms, "venus", 1, V.SHOTS[0], 96, 96)
    ref_r = EngineRenderer(ctx, None)
    ref = render(ctx, ref_r, _without(fr, "venus"))[0]
    ref_r.release()
    track = GLTrack(monkeypatch)
    r = EngineRenderer(ctx, None)
    real_error = moderngl.Context.error
    state = {"armed": False}

    def error(c):
        e = real_error.fget(c)
        if state["armed"]:
            state["armed"] = False
            return "GL_OUT_OF_MEMORY"
        return e

    monkeypatch.setattr(moderngl.Context, "error", property(error))
    if stage == "upload":  # the next GL error check after Venus's mesh is handed out is its upload's
        real_get = ms.get

        def get(ref):
            mesh = real_get(ref)
            if ref.body_id == "venus":
                state["armed"] = True
            return mesh
        monkeypatch.setattr(ms, "get", get)
    else:
        real_draw = r._draw_model

        def draw(fr_, bd, g, tfbo):
            real_draw(fr_, bd, g, tfbo)
            if bd.id == "venus":
                state["armed"] = True
        r._draw_model = draw
    img = render(ctx, r, fr)[0]
    assert "venus" not in r.models_drawn and "sun" in r.models_drawn
    word = "GPU 올리기 실패" if stage == "upload" else "그리기 실패"
    assert word in ms.status("venus") and "GL_OUT_OF_MEMORY" in ms.status("venus")
    if stage == "upload":
        assert _same(img, ref)  # nothing of the model was drawn: exactly the existing picture
    else:  # drawn, then reported: the existing Venus is drawn over it in the same frame
        assert int((img.sum(-1) > 0.02).sum()) > 200
    assert not any(k[1] == "venus" for k in r.model_gpu)
    r.release()
    assert track.live() == [] and track.released_more_than_once() == []


def test_normal_frames_release_every_object_exactly_once(ctx, folder, monkeypatch):
    from game.engine1.render import EngineRenderer
    from game.engine1.session import ExploreSession

    track = GLTrack(monkeypatch)
    ms = source(folder[0])
    r = EngineRenderer(ctx, None)
    on = ExploreSession(week=0)
    on.models = ms
    for b in ("earth", "saturn", "sun", "haumea"):
        render(ctx, r, V.inspection_frame(ms, b, 1, V.SHOTS[2], 96, 96))
    for t in (0.0, 0.5):  # the overview: every body with its model, then a size change of the targets
        render(ctx, r, on.frame(t, 200 + int(t * 40), 120), on)
    assert len(r.models_drawn) >= 9 and r.model_failures == {}
    r.release()
    r.release()
    assert track.live() == [] and track.released_more_than_once() == []
    assert track.kinds(track.made).get("Program") == 9  # the model program was made once, on first use


# ---------------------------------------------------------------------------------------------- the check tool
def test_check_tool_reports_sun_emission_and_haumea(ctx, folder, tmp_path):
    import importlib.util

    spec = importlib.util.spec_from_file_location("m5d_body_render_check", Path(__file__).resolve().parents[1]
                                                  / "tools" / "m5d_body_render_check.py")
    T = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(T)
    code, rep = T.run(tmp_path / "out", RF.env(folder[0]), size=64, app_root=NOWHERE)
    assert code == 0, rep.get("failed")
    rp = rep["representative"]
    assert rp["sun_emission"]["ok"] and rp["sun_emission"]["disc_emission_mean"] > 0.3
    assert rp["haumea_ellipsoid"]["ok"] and rp["haumea_ellipsoid"]["method"] == "ellipsoid_geometric_mean"
    # synthetic files are never reported as the real ones (main's table records real files by size and SHA-256)
    assert rep["source"] == {"recorded_real": 0, "differs_from_recorded": 0, "unrecorded": 126}
    assert set(rep["rights"]) == {"P", "M", "S"} and all(v["redistribution"] == "NOT_APPROVED" for v in rep["rights"].values())
    rebuilt(folder, tmp_path, {"sun": {"material": {**RF.SUN_LIKE, "emissive": (1e-4, 1e-4, 1e-4)}}})
    code, rep = T.run(tmp_path / "out2", RF.env(tmp_path / "own"), size=64, app_root=NOWHERE)
    assert code == 1 and not rep["representative"]["sun_emission"]["ok"]
    assert "representative sun_emission" in rep["failed"]
