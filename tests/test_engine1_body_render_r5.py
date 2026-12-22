"""M5-D render hook R5: an allocation that fails together with GL errors that never stop is the context's fault.

The Windows review of R4 (real AMD driver) found: when GL errors that never stop come with an exception from an
allocation (the model shader, a texture, a buffer or a VAO), R4 recorded the exception as the model's own failure.
A sound Earth LOD1 was marked failed for good and dropped to LOD2; with the shader, the failure was cached, so in the
next frame a sound Mars failed too (28,309 px off). Errors that never stop alone were handled (drained 16 times, the
frame drawn without models, recovered); an allocation exception alone is rightly the model's failure.

R5: after such an exception the pending GL errors are read (at most GL_ERROR_DRAIN times). If they stop, it is the
model's (or the shader's) own failure, as before. If they do not, it is a context/frame fault: nothing is recorded
against the model, the shader failure is not cached, the objects that upload had made are released once, the rest
of the frame is drawn without models, and the next frame tries the same models at the same level.

Allocations are refused by a mock of moderngl.Context.{program,texture,buffer,vertex_array}; GL errors by the mock of
R4. Synthetic GLBs only.
"""

from __future__ import annotations

import moderngl
import pytest

from game.engine1 import shaders as S
from test_engine1_body_render_r2 import GLTrack, ctx  # noqa: F401 - the same GL context and object counter
from test_engine1_body_render_r3 import folder, source, table, without  # noqa: F401
from test_engine1_body_render_r4 import Errors, before, clean, frame_of, no_models, same, shoot

KINDS = ("program", "texture", "buffer", "vertex_array")


class Refuse:
    """The next allocation of ``kind`` (for "program": the model program only) raises; with ``stuck``, GL errors
    that never stop start at that moment (a lost or reset context)."""

    def __init__(self, mp, errors: Errors):
        self.kind, self.stuck, self.fired = None, False, 0
        for name in KINDS:
            real = getattr(moderngl.Context, name)

            def make(c, *a, _name=name, _real=real, **k):
                if self.kind == _name and (_name != "program" or k.get("fragment_shader") == S.MODEL_FS):
                    self.kind = None
                    self.fired += 1
                    if self.stuck:
                        errors.stuck, errors.reads = True, 0
                    raise moderngl.Error(f"{_name} allocation refused (test)")
                return _real(c, *a, **k)
            mp.setattr(moderngl.Context, name, make)


def arm(r, refuse, kind, stuck):
    """The model program is made on the first model of a frame (the Sun, before the Earth); the other three are
    refused during the Earth's own upload."""
    refuse.stuck = stuck
    if kind == "program":
        refuse.kind = kind
    else:
        before(r, "_model", "earth", lambda: setattr(refuse, "kind", kind))


@pytest.mark.parametrize("kind", KINDS)
def test_an_allocation_failing_with_errors_that_never_stop_is_not_the_models(ctx, folder, monkeypatch, kind):
    from game.engine1.render import GL_ERROR_DRAIN, EngineRenderer

    ms = source(folder)
    fr = frame_of(ms)
    # a refused model program: no model in the frame; else the Sun (uploaded before the Earth) keeps its model
    ref, _ = clean(ctx, no_models(fr) if kind == "program" else without(fr, "earth"))
    ok_ref, ok_drawn = clean(ctx, fr)
    mars_fr = frame_of(ms, "mars")
    mars_ref, mars_drawn = clean(ctx, mars_fr)
    track = GLTrack(monkeypatch)
    errors = Errors(monkeypatch)
    refuse = Refuse(monkeypatch, errors)
    r = EngineRenderer(ctx, None)
    n0 = len(track.made)
    arm(r, refuse, kind, stuck=True)
    got = shoot(ctx, r, fr, errors)
    assert refuse.fired == 1 and errors.reads <= GL_ERROR_DRAIN + 2
    same(got, ref)
    assert r.frame_passes == 1 and r.gl_fault and "earth" not in r.models_drawn
    assert r.model_failures == {} and r.model_program_error == ""  # nothing held against a model or the shader
    assert all("실패" not in ms.status(b) for b in ("sun", "earth"))
    assert not any(k[1] == "earth" for k in r.model_gpu)
    made = track.made[n0:]  # what this frame made; the Earth's partial upload among it, released once
    assert all(track.releases[id(o)] <= 1 for o in made)
    if kind != "program":
        assert any(track.releases[id(o)] == 1 for o in made)
    # the errors stopped: the next frame draws the same models at the same level, the shader is made then
    same(shoot(ctx, r, fr), ok_ref)
    assert r.models_drawn == ok_drawn and "earth" in r.models_drawn and r.frame_passes == 1 and r.gl_fault == ""
    assert ms.resolve("earth", 1).lod == 1 and r.p_model is not None
    same(shoot(ctx, r, mars_fr), mars_ref)  # another body with the shared shader: normal too
    assert r.models_drawn == mars_drawn and "mars" in r.models_drawn and r.model_failures == {}
    r.release()
    assert track.live() == [] and track.released_more_than_once() == []


@pytest.mark.parametrize("kind", KINDS)
def test_an_allocation_failing_alone_is_still_the_models_failure(ctx, folder, monkeypatch, kind):
    from game.engine1.render import EngineRenderer

    ms = source(folder)
    fr = frame_of(ms)
    ref, _ = clean(ctx, no_models(fr) if kind == "program" else without(fr, "earth"))
    track = GLTrack(monkeypatch)
    errors = Errors(monkeypatch)
    refuse = Refuse(monkeypatch, errors)
    r = EngineRenderer(ctx, None)
    n0 = len(track.made)
    arm(r, refuse, kind, stuck=False)
    got = shoot(ctx, r, fr, errors)
    assert refuse.fired == 1
    same(got, ref)
    assert r.frame_passes == 1 and r.gl_fault == "" and "earth" not in r.models_drawn
    if kind == "program":  # the shader's own failure: kept, every model the existing way (R2)
        assert "allocation refused" in r.model_program_error
        assert all("모델 셰이더를 만들 수 없음" in ms.status(b) for b in ("sun", "earth"))
        shoot(ctx, r, fr)
        assert r.models_drawn == [] and r.p_model is None
    else:  # the Earth's own failure: recorded, its partial upload released once, a coarser level next frame
        assert [k[1] for k in r.model_failures] == ["earth"] and "allocation refused" in ms.status("earth")
        assert "GPU 올리기 실패" in ms.status("earth") and "sun" in r.models_drawn
        made = track.made[n0:]
        assert any(track.releases[id(o)] == 1 for o in made) and all(track.releases[id(o)] <= 1 for o in made)
        shoot(ctx, r, frame_of(ms))  # the next frame is built anew: the source now hands out the coarser level
        assert "earth" in r.models_drawn and ms.resolve("earth", 1).lod == 2
    r.release()
    assert track.live() == [] and track.released_more_than_once() == []


def test_the_shader_failing_with_errors_that_never_stop_in_the_overview(ctx, folder, monkeypatch):
    """Every body of the overview: none is held failed, and all draw with their models once the errors stop."""
    from game.engine1.render import EngineRenderer
    from game.engine1.session import ExploreSession
    from test_engine1_body_render_r3 import shoot as shoot_with_assets

    ms = source(folder)
    on = ExploreSession(week=0)
    on.models = ms
    fr = on.frame(0.0, 192, 192)
    rr = EngineRenderer(ctx, None)
    ok_ref = shoot_with_assets(ctx, rr, fr, on)
    ok_drawn = sorted(rr.models_drawn)
    rr.release()
    track = GLTrack(monkeypatch)
    errors = Errors(monkeypatch)
    refuse = Refuse(monkeypatch, errors)
    r = EngineRenderer(ctx, None)
    r.assets = on.assets
    refuse.kind, refuse.stuck = "program", True
    from game.engine1.render import render_offscreen

    render_offscreen(fr, on.assets, on.halfs, on.radii, ctx=ctx, renderer=r)
    errors.stuck = False
    assert refuse.fired == 1 and r.models_drawn == [] and r.model_failures == {} and r.model_program_error == ""
    assert all("실패" not in ms.status(b.id) for b in fr.bodies if b.model is not None)
    same(shoot_with_assets(ctx, r, fr, on), ok_ref)
    assert sorted(r.models_drawn) == ok_drawn and len(ok_drawn) >= 9
    r.release()
    assert track.live() == [] and track.released_more_than_once() == []
