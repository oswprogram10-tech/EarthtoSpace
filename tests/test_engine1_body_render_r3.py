"""M5-D render hook R3: a model that fails after it has drawn something must leave nothing behind.

The Windows review of R2 (real files, 192 x 192 frames) found pixels of a failed model left in the frame it failed
in: Mars with its second VAO failing (18,462 px), Mars with a GL error after drawing (18,747 px), Earth (16,789 px)
and Saturn (8,049 px); the next frame was clean. R2 set the GL state back but not what the model had already written
to the colour, emission and depth targets.

R3: a pass in which a model fails is dropped before it reaches the screen, and the frame is drawn again from a clean
clear with that model drawn the existing way (the failure is already recorded). At most MODEL_PASSES passes draw
models and one more draws none, so a frame always ends. Checked here, on synthetic GLBs only (the real files are not
readable in this environment), by injecting the two failures the review found:

* the second VAO of the body raising after the first one has drawn (split globes for Mars and Earth, body + ring for
  Saturn);
* a GL error reported right after the whole model has drawn.

Each is compared with a clean reference frame where that body never had a model: the composited image, the lit and
emissive targets and the depth target must be identical, other bodies keep their models, and the failed model's GL
objects are released exactly once.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import numpy as np
import pytest

import body_asset_fixtures as F
import body_render_fixtures as RF
from game.body_assets import contract as C
from game.engine1.adapters import model_view as V
from game.engine1.adapters.body_models import ModelSource
from test_engine1_body_render_r2 import GLTrack, ctx  # noqa: F401 - the same GL context and object counter

NOWHERE = Path("/nonexistent-app-root")
SIZE = 192  # the review's frame size
RELIEF = 1.02
CASES = [("mars", "vao2"), ("mars", "gl_after"), ("earth", "vao2"), ("earth", "gl_after"), ("saturn", "vao2"),
         ("saturn", "gl_after")]


@pytest.fixture(scope="module", autouse=True)
def table():
    t = F.synthetic_table()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(C, "body_table", lambda: t)
        yield t


@pytest.fixture(scope="module")
def folder(tmp_path_factory, table):
    root = tmp_path_factory.mktemp("models")
    # 2 % larger than main (inside the +-3 % size check), like a real mesh whose relief stands above the analytic
    # sphere: the existing picture drawn afterwards cannot cover what the model wrote (with an exactly equal sphere
    # it can, and R2's leftovers would not show here; they did on the real files)
    big = {"scale_error": RELIEF}
    RF.registered(root, {"earth": {"texture": RF.earth_texture(), "split": True, **big}, "mars": {"split": True, **big},
                         "saturn": {"ring": (1.18, 2.25), **big}})
    return root


def source(root) -> ModelSource:
    return ModelSource.from_env(RF.env(root), app_root=NOWHERE, release=False)


def without(fr, body: str):
    """The same frame with ``body`` never having a model: the clean fallback the failed frame must equal."""
    bodies = [dataclasses.replace(b, model=None) if b.id == body else b for b in fr.bodies]
    keys = frozenset(k for k in (fr.model_keys or ()) if k[1] != body)
    return dataclasses.replace(fr, bodies=bodies, model_keys=keys)


def shoot(ctx, r, fr, ses=None):
    """(image, lit, emissive, depth) of one frame."""
    from game.engine1.render import render_offscreen

    r.assets = ses.assets if ses is not None else None
    img = render_offscreen(fr, r.assets, ses.halfs if ses else {}, ses.radii if ses else {}, ctx=ctx, renderer=r)
    lit, emis = r.read_targets()
    depth = r.read_depth()
    assert ctx.error == "GL_NO_ERROR"  # reading leaves no error for the next frame's checks to find
    return img, lit, emis, depth


def reference(ctx, fr, body, ses=None):
    from game.engine1.render import EngineRenderer

    r = EngineRenderer(ctx, None)
    try:
        out = shoot(ctx, r, without(fr, body), ses)
        return out, list(r.models_drawn)
    finally:
        r.release()


def differing(a, b) -> int:
    """Pixels that are not bit-identical (any channel)."""
    d = a != b
    return int(d.reshape(d.shape[0], d.shape[1], -1).any(-1).sum())


class Inject:
    """One failure for ``body`` in the next frame: ``vao2`` = its second VAO raises after the first has drawn;
    ``gl_after`` = a GL error is reported right after the whole model has drawn. Also keeps the failed model's GL
    objects, to check that each is released exactly once."""

    def __init__(self, mp, r, body: str, how: str):
        import moderngl

        self.body, self.how, self.objs, self.fired, self.calls = body, how, [], 0, 0
        self.active = self.armed = False
        real_draw, real_render, real_error = r._draw_model, moderngl.VertexArray.render, moderngl.Context.error

        def draw(fr, bd, g, tfbo):
            self.calls += 1
            mine = bd.id == self.body and not self.fired
            if mine:
                self.objs = list(g["objs"])
                self.before = r.read_targets()[0]
            self.active, self.vaos = mine, 0
            try:
                real_draw(fr, bd, g, tfbo)
            finally:
                self.active = False
            if mine and self.how == "gl_after":
                self.fired += 1
                self.after = r.read_targets()[0]
                self.armed = True

        def render(vao, *a, **k):
            if self.active and self.how == "vao2":
                self.vaos += 1
                if self.vaos == 2:
                    self.fired += 1
                    self.after = r.read_targets()[0]
                    raise moderngl.Error("injected: second VAO failed")
            return real_render(vao, *a, **k)

        def error(c):
            e = real_error.fget(c)
            if self.armed:
                self.armed = False
                return "GL_INVALID_OPERATION"
            return e

        r._draw_model = draw
        mp.setattr(moderngl.VertexArray, "render", render)
        mp.setattr(moderngl.Context, "error", property(error))


@pytest.mark.parametrize("body, how", CASES)
def test_a_model_failing_after_it_drew_leaves_nothing_in_that_frame(ctx, folder, monkeypatch, body, how):
    from game.engine1.render import EngineRenderer

    ms = source(folder)
    fr = V.inspection_frame(ms, body, 2, V.SHOTS[2], SIZE, SIZE)  # finest level: the most pixels
    (ref, ref_drawn) = reference(ctx, fr, body)
    track = GLTrack(monkeypatch)
    r = EngineRenderer(ctx, None)
    inj = Inject(monkeypatch, r, body, how)
    got = shoot(ctx, r, fr)
    assert inj.fired == 1 and inj.objs  # the failure really happened, on a model that had been drawing
    written = differing(inj.before, inj.after)  # what the failed model wrote in the pass that was then dropped
    assert written > 2000, written
    for name, a, b in zip(("image", "lit", "emissive", "depth"), got, ref):
        assert differing(a, b) == 0, (name, differing(a, b))  # bit-identical to the clean fallback
    assert r.frame_passes == 2 and r.models_drawn == ref_drawn and "sun" in r.models_drawn and body not in r.models_drawn
    assert [k[1] for k in r.model_failures] == [body] and "그리기 실패" in ms.status(body)
    assert ("second VAO" if how == "vao2" else "GL_INVALID_OPERATION") in ms.status(body)
    assert all(track.releases[id(o)] == 1 for o in inj.objs)  # released once, at the failure
    # the next frame: the failed level is not tried again; the next coarser level draws, in one pass
    shoot(ctx, r, V.inspection_frame(ms, body, 2, V.SHOTS[2], SIZE, SIZE))
    assert r.frame_passes == 1 and body in r.models_drawn and ms.resolve(body, 2).lod == 1
    r.release()
    assert track.live() == [] and track.released_more_than_once() == []
    assert all(track.releases[id(o)] == 1 for o in inj.objs)


def test_the_overview_keeps_every_other_model_and_its_lighting(ctx, folder, monkeypatch):
    from game.engine1.render import EngineRenderer
    from game.engine1.session import ExploreSession

    ms = source(folder)
    on = ExploreSession(week=0)
    on.models = ms
    fr = on.frame(0.0, SIZE, SIZE)
    assert sum(b.model is not None for b in fr.bodies) >= 9
    (ref, ref_drawn) = reference(ctx, fr, "mars", on)
    track = GLTrack(monkeypatch)
    r = EngineRenderer(ctx, None)
    inj = Inject(monkeypatch, r, "mars", "gl_after")  # small here: its leftovers in numbers are the tests above
    got = shoot(ctx, r, fr, on)
    assert inj.fired == 1 and differing(inj.before, inj.after) > 0
    for name, a, b in zip(("image", "lit", "emissive", "depth"), got, ref):
        assert differing(a, b) == 0, (name, differing(a, b))
    assert r.frame_passes == 2 and sorted(r.models_drawn) == sorted(ref_drawn) and len(ref_drawn) >= 8
    r.release()
    assert track.live() == [] and track.released_more_than_once() == []


def test_a_frame_where_every_model_fails_still_ends(ctx, folder, monkeypatch):
    """No endless retry: MODEL_PASSES passes with models, then one with none; the result is the existing picture."""
    from game.engine1.render import MODEL_PASSES, EngineRenderer
    from game.engine1.session import ExploreSession

    ms = source(folder)
    on = ExploreSession(week=0)
    on.models = ms
    fr = on.frame(0.0, SIZE, SIZE)
    clean = dataclasses.replace(fr, bodies=[dataclasses.replace(b, model=None) for b in fr.bodies],
                                model_keys=frozenset())
    ref_r = EngineRenderer(ctx, None)
    ref = shoot(ctx, ref_r, clean, on)
    ref_r.release()
    track = GLTrack(monkeypatch)
    r = EngineRenderer(ctx, None)
    real = r._draw_model
    calls = []

    def always(fr_, bd, g, tfbo):
        calls.append(bd.model.key)
        real(fr_, bd, g, tfbo)  # draws, then fails: the worst case for leftovers
        raise RuntimeError("always fails (test)")

    r._draw_model = always
    got = shoot(ctx, r, fr, on)
    assert r.frame_passes == MODEL_PASSES + 1 and len(calls) == MODEL_PASSES and r.models_drawn == []
    for name, a, b in zip(("image", "lit", "emissive", "depth"), got, ref):
        assert differing(a, b) == 0, (name, differing(a, b))
    assert len(r.model_failures) == MODEL_PASSES and len(set(calls)) == MODEL_PASSES  # each model tried once only
    tried = list(calls)
    for _ in range(4):  # later frames: bounded the same way; a failed model level is never tried again
        calls.clear()
        shoot(ctx, r, on.frame(0.0, SIZE, SIZE), on)
        assert r.frame_passes <= MODEL_PASSES + 1 and len(calls) <= MODEL_PASSES and r.models_drawn == []
        assert not set(calls) & set(tried)
        tried += calls
    r.release()
    assert track.live() == [] and track.released_more_than_once() == []


def test_an_upload_failure_needs_no_second_pass(ctx, folder, monkeypatch):
    """Nothing is drawn before an upload is checked: the frame is the clean fallback in one pass (R2 behaviour)."""
    from game.engine1.render import EngineRenderer

    ms = source(folder)
    fr = V.inspection_frame(ms, "mars", 2, V.SHOTS[2], SIZE, SIZE)
    (ref, _) = reference(ctx, fr, "mars")
    import moderngl

    r = EngineRenderer(ctx, None)
    real_get, real_error, armed = ms.get, moderngl.Context.error, []

    def get(ref_):  # the next GL error check after Mars's mesh is handed out is its upload's
        mesh = real_get(ref_)
        if ref_.body_id == "mars":
            armed.append(1)
        return mesh

    def error(c):
        e = real_error.fget(c)
        return "GL_OUT_OF_MEMORY" if armed and not armed.pop() is None else e

    monkeypatch.setattr(ms, "get", get)
    monkeypatch.setattr(moderngl.Context, "error", property(error))
    try:
        got = shoot(ctx, r, fr)
        assert r.frame_passes == 1 and "mars" not in r.models_drawn and "GPU 올리기 실패" in ms.status("mars")
        for name, a, b in zip(("image", "lit", "emissive", "depth"), got, ref):
            assert differing(a, b) == 0, (name, differing(a, b))
    finally:
        r.release()
