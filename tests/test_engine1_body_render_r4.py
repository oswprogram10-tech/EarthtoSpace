"""M5-D render hook R4: GL errors left by earlier work are not a model's failure.

The Windows review of R3 found that render.py read the GL error state once before a model's upload and once before
its draw. With two stale errors queued (left by earlier, unrelated GL work), the second one was then read after the
model's own work and blamed on it: a sound Earth LOD1 was recorded as failed and dropped to LOD2, at upload and at
draw. A real AMD driver returned one stale error; several were reproduced by mock injection.

R4: before a model's upload and before its draw, the pending errors are read until GL_NO_ERROR, at most
GL_ERROR_DRAIN times (the stale ones, counted in ``gl_stale_errors``); only errors that appear after the model's own
work are its failure. Errors that do not stop within GL_ERROR_DRAIN reads are a fault of the context or frame
(``gl_fault``): nothing is recorded against any model, the rest of the frame is drawn without models (a pass that
had drawn part of a model is dropped as in R3), and the next frame tries the same models again.

GL errors are injected with a mock of moderngl.Context.error (an error queue, or errors that never stop); the frames
are compared with clean references in all four targets (image, lit, emissive, depth). Synthetic GLBs only.
"""

from __future__ import annotations

import dataclasses

import moderngl
import pytest

from game.engine1.adapters import model_view as V
from test_engine1_body_render_r2 import GLTrack, ctx  # noqa: F401 - the same GL context and object counter
from test_engine1_body_render_r3 import SIZE, differing, folder, source, table, without  # noqa: F401

STALE, NEW, STUCK = "GL_INVALID_VALUE", "GL_OUT_OF_MEMORY", "GL_INVALID_OPERATION"


class Errors:
    """A mock of the GL error state: queued errors first, then (``stuck``) the same error forever, then the real
    state. ``reads`` counts every read."""

    def __init__(self, mp):
        real = moderngl.Context.error
        self.queue, self.stuck, self.reads = [], False, 0

        def error(c):
            self.reads += 1
            if self.stuck:
                return STUCK
            if self.queue:
                return self.queue.pop(0)
            return real.fget(c)

        mp.setattr(moderngl.Context, "error", property(error))


def frame_of(ms, body="earth", level=1):
    return V.inspection_frame(ms, body, level, V.SHOTS[2], SIZE, SIZE)


def shoot(ctx, r, fr, errors=None):
    """(image, lit, emissive, depth); errors that never stop are switched off before the targets are read."""
    from game.engine1.render import render_offscreen

    img = render_offscreen(fr, None, {}, {}, ctx=ctx, renderer=r)
    if errors is not None:
        errors.stuck = False
        errors.queue.clear()
    lit, emis = r.read_targets()
    return img, lit, emis, r.read_depth()


def clean(ctx, fr):
    from game.engine1.render import EngineRenderer

    r = EngineRenderer(ctx, None)
    try:
        return shoot(ctx, r, fr), list(r.models_drawn)
    finally:
        r.release()


def no_models(fr):
    return dataclasses.replace(fr, bodies=[dataclasses.replace(b, model=None) for b in fr.bodies], model_keys=frozenset())


def same(got, ref):
    for name, a, b in zip(("image", "lit", "emissive", "depth"), got, ref):
        assert differing(a, b) == 0, (name, differing(a, b))


def before(r, name, body, fn):
    """Call ``fn()`` once, right before the renderer's ``name`` step (_model: the upload, _try_model: the draw)
    for ``body``."""
    real = getattr(r, name)
    done = []

    def hooked(fr, x, *a, **k):
        bid = x.body_id if name == "_model" else x.id
        if bid == body and not done:
            done.append(1)
            fn()
        return real(fr, x, *a, **k)
    setattr(r, name, hooked)


def after_draw(r, body, fn, raise_after=False):
    real = r._draw_model
    done = []

    def hooked(fr, bd, g, tfbo):
        real(fr, bd, g, tfbo)
        if bd.id == body and not done:
            done.append(1)
            fn()
            if raise_after:
                raise RuntimeError("draw failed (test)")
    r._draw_model = hooked


# ---------------------------------------------------------------------------------------------- stale errors
@pytest.mark.parametrize("where", ["_model", "_try_model"])  # before the upload, before the draw
@pytest.mark.parametrize("n", [0, 1, 2, 7, 15])
def test_stale_errors_are_not_blamed_on_a_sound_model(ctx, folder, monkeypatch, where, n):
    from game.engine1.render import GL_ERROR_DRAIN, EngineRenderer

    assert n < GL_ERROR_DRAIN
    ms = source(folder)
    fr = frame_of(ms)
    ref, ref_drawn = clean(ctx, fr)
    track = GLTrack(monkeypatch)
    errors = Errors(monkeypatch)
    r = EngineRenderer(ctx, None)
    before(r, where, "earth", lambda: errors.queue.extend([STALE] * n))
    got = shoot(ctx, r, fr)
    same(got, ref)
    assert r.models_drawn == ref_drawn and "earth" in r.models_drawn and r.frame_passes == 1
    assert r.model_failures == {} and "실패" not in ms.status("earth") and r.gl_fault == ""
    assert r.gl_stale_errors == n and errors.queue == []
    assert ms.resolve("earth", 1).lod == 1  # not dropped to LOD2
    r.release()
    assert track.live() == [] and track.released_more_than_once() == []


# ---------------------------------------------------------------------------------------------- new errors
@pytest.mark.parametrize("stale", [0, 2])
def test_a_new_upload_error_is_the_models_own(ctx, folder, monkeypatch, stale):
    from game.engine1.render import EngineRenderer

    ms = source(folder)
    fr = frame_of(ms)
    ref, _ = clean(ctx, without(fr, "earth"))
    track = GLTrack(monkeypatch)
    errors = Errors(monkeypatch)
    r = EngineRenderer(ctx, None)
    before(r, "_model", "earth", lambda: errors.queue.extend([STALE] * stale))
    real_get = ms.get

    def get(ref_):  # after the stale ones were cleared and the mesh handed out: this upload's own error
        mesh = real_get(ref_)
        if ref_.body_id == "earth":
            errors.queue.append(NEW)
        return mesh
    monkeypatch.setattr(ms, "get", get)
    got = shoot(ctx, r, fr)
    same(got, ref)
    assert r.frame_passes == 1 and "earth" not in r.models_drawn and r.gl_fault == ""
    st = ms.status("earth")
    assert "GPU 올리기 실패" in st and NEW in st and STALE not in st and r.gl_stale_errors == stale
    assert [k[1] for k in r.model_failures] == ["earth"]
    r.release()
    assert track.live() == [] and track.released_more_than_once() == []


@pytest.mark.parametrize("stale", [0, 2])
def test_a_new_draw_error_is_the_models_own(ctx, folder, monkeypatch, stale):
    from game.engine1.render import EngineRenderer

    ms = source(folder)
    fr = frame_of(ms)
    ref, ref_drawn = clean(ctx, without(fr, "earth"))
    track = GLTrack(monkeypatch)
    errors = Errors(monkeypatch)
    r = EngineRenderer(ctx, None)
    before(r, "_try_model", "earth", lambda: errors.queue.extend([STALE] * stale))
    after_draw(r, "earth", lambda: errors.queue.extend([NEW, STUCK]))  # two errors of its own: both read
    got = shoot(ctx, r, fr)
    same(got, ref)  # it had drawn: the pass was dropped (R3), nothing of it is left
    assert r.frame_passes == 2 and r.models_drawn == ref_drawn and r.gl_fault == ""
    st = ms.status("earth")
    assert "그리기 실패" in st and NEW in st and STUCK in st and STALE not in st
    assert [k[1] for k in r.model_failures] == ["earth"] and r.gl_stale_errors == stale
    r.release()
    assert track.live() == [] and track.released_more_than_once() == []


def test_several_real_model_failures_in_one_frame(ctx, folder, monkeypatch):
    """Earth and Mars both fail for real (one by an exception, one by its own GL error) among stale errors."""
    from game.engine1.render import EngineRenderer
    from game.engine1.session import ExploreSession

    ms = source(folder)
    on = ExploreSession(week=0)
    on.models = ms
    fr = on.frame(0.0, SIZE, SIZE)
    ref_fr = without(without(fr, "earth"), "mars")
    from test_engine1_body_render_r3 import shoot as shoot_with_assets

    rr = EngineRenderer(ctx, None)
    ref = shoot_with_assets(ctx, rr, ref_fr, on)
    ref_drawn = list(rr.models_drawn)
    rr.release()
    track = GLTrack(monkeypatch)
    errors = Errors(monkeypatch)
    r = EngineRenderer(ctx, None)
    before(r, "_try_model", "mars", lambda: errors.queue.extend([STALE] * 3))
    after_draw(r, "mars", lambda: errors.queue.append(NEW))
    after_draw(r, "earth", lambda: None, raise_after=True)
    got = shoot_with_assets(ctx, r, fr, on)
    same(got, ref)
    assert r.frame_passes == 3 and sorted(r.models_drawn) == sorted(ref_drawn) and len(ref_drawn) >= 7
    assert sorted(k[1] for k in r.model_failures) == ["earth", "mars"] and r.gl_fault == ""
    assert NEW in ms.status("mars") and STALE not in ms.status("mars") and "draw failed (test)" in ms.status("earth")
    r.release()
    assert track.live() == [] and track.released_more_than_once() == []


# ---------------------------------------------------------------------------------------------- errors that never stop
def test_errors_that_never_stop_before_an_upload(ctx, folder, monkeypatch):
    from game.engine1.render import GL_ERROR_DRAIN, EngineRenderer

    ms = source(folder)
    fr = frame_of(ms)
    ref, _ = clean(ctx, without(fr, "earth"))  # the Sun (drawn before) keeps its model
    ok_ref, ok_drawn = clean(ctx, fr)
    track = GLTrack(monkeypatch)
    errors = Errors(monkeypatch)
    r = EngineRenderer(ctx, None)

    def stuck():
        errors.stuck, errors.reads = True, 0
    before(r, "_model", "earth", stuck)
    got = shoot(ctx, r, fr, errors)
    same(got, ref)
    assert r.frame_passes == 1 and "earth" not in r.models_drawn and "sun" in r.models_drawn
    assert r.gl_fault and r.model_failures == {} and "실패" not in ms.status("earth")
    assert errors.reads <= GL_ERROR_DRAIN + 2  # read once until the bound, then never again in this frame
    # the errors stopped: the next frame draws the same level, nothing was held against the model
    same(shoot(ctx, r, fr), ok_ref)
    assert r.models_drawn == ok_drawn and r.gl_fault == "" and ms.resolve("earth", 1).lod == 1
    r.release()
    assert track.live() == [] and track.released_more_than_once() == []


def test_errors_that_never_stop_during_an_upload(ctx, folder, monkeypatch):
    from game.engine1.render import EngineRenderer

    ms = source(folder)
    fr = frame_of(ms)
    ref, _ = clean(ctx, without(fr, "earth"))
    track = GLTrack(monkeypatch)
    errors = Errors(monkeypatch)
    r = EngineRenderer(ctx, None)
    real_get = ms.get

    def get(ref_):
        mesh = real_get(ref_)
        if ref_.body_id == "earth":
            errors.stuck = True
        return mesh
    monkeypatch.setattr(ms, "get", get)
    got = shoot(ctx, r, fr, errors)
    same(got, ref)
    assert r.gl_fault and r.model_failures == {} and not any(k[1] == "earth" for k in r.model_gpu)
    made = [o for o in track.made if track.releases[id(o)]]  # the upload's objects: released once, at once
    assert made and all(track.releases[id(o)] == 1 for o in made)
    monkeypatch.setattr(ms, "get", real_get)
    shoot(ctx, r, fr)
    assert "earth" in r.models_drawn and ms.resolve("earth", 1).lod == 1
    r.release()
    assert track.live() == [] and track.released_more_than_once() == []


@pytest.mark.parametrize("raise_too", [False, True])
def test_errors_that_never_stop_after_a_draw(ctx, folder, monkeypatch, raise_too):
    """The model drew, then the errors never stopped (with or without an exception): the pass is dropped and the
    frame drawn again without any model; nothing is held against the model, whose GL objects stay for later."""
    from game.engine1.render import GL_ERROR_DRAIN, MODEL_PASSES, EngineRenderer

    ms = source(folder)
    fr = frame_of(ms)
    ref, _ = clean(ctx, no_models(fr))
    ok_ref, _ = clean(ctx, fr)
    track = GLTrack(monkeypatch)
    errors = Errors(monkeypatch)
    r = EngineRenderer(ctx, None)

    def stuck():
        errors.stuck, errors.reads = True, 0
    after_draw(r, "earth", stuck, raise_after=raise_too)
    got = shoot(ctx, r, fr, errors)
    same(got, ref)
    assert r.frame_passes == 2 < MODEL_PASSES + 1 and r.models_drawn == [] and r.gl_fault
    assert r.model_failures == {} and "실패" not in ms.status("earth") and any(k[1] == "earth" for k in r.model_gpu)
    assert errors.reads <= GL_ERROR_DRAIN + 2
    same(shoot(ctx, r, fr), ok_ref)  # next frame: the same models, in one pass
    assert r.frame_passes == 1 and "earth" in r.models_drawn and ms.resolve("earth", 1).lod == 1
    r.release()
    assert track.live() == [] and track.released_more_than_once() == []


def test_errors_that_never_stop_for_many_frames_stay_bounded(ctx, folder, monkeypatch):
    from game.engine1.render import GL_ERROR_DRAIN, EngineRenderer
    from game.engine1.session import ExploreSession
    from test_engine1_body_render_r3 import shoot as shoot_with_assets

    ms = source(folder)
    on = ExploreSession(week=0)
    on.models = ms
    fr = on.frame(0.0, SIZE, SIZE)
    rr = EngineRenderer(ctx, None)
    ref = shoot_with_assets(ctx, rr, no_models(fr), on)
    rr.release()
    track = GLTrack(monkeypatch)
    errors = Errors(monkeypatch)
    r = EngineRenderer(ctx, None)
    r.assets = on.assets
    from game.engine1.render import render_offscreen

    for _ in range(5):
        errors.stuck, errors.reads = True, 0
        img = render_offscreen(fr, on.assets, on.halfs, on.radii, ctx=ctx, renderer=r)
        assert errors.reads <= GL_ERROR_DRAIN + 2 and r.frame_passes == 1 and r.models_drawn == []
        assert r.gl_fault and r.model_failures == {}
    errors.stuck = False
    lit, emis = r.read_targets()
    same((img, lit, emis, r.read_depth()), ref)
    assert r.gl_faults == 5 and all("실패" not in ms.status(b.id) for b in fr.bodies if b.model is not None)
    r.release()
    assert track.live() == [] and track.released_more_than_once() == []
