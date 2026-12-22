"""M5-D render hook R6: an allocation exception with an empty message no longer breaks the frame.

The Windows review of R5 (real AMD driver, WGL 100 % and 125 %, 12/12) found: when the model shader could not be made
and the exception carried no text (``gl.Error("")``, a message of blanks only, or ``MemoryError()``), the reason was
built with ``str(exc).strip().splitlines()[0]``, which raised IndexError, with or without GL errors that never stop.

R6 keeps the first line of the message when there is one and else the exception's type alone. R5's handling stays as
it was: the pending GL errors are read (at most GL_ERROR_DRAIN times); if they stop it is the shader's own failure,
kept, and every model is drawn the existing way; if they do not it is a frame fault, nothing is held against the
shader, and the next frame makes it and draws the models (the shared shader serves the next body too).

The other allocations (texture, buffer, vertex array) already formatted the exception without taking a line; they
are checked with the same three messages so that none of them regresses. Synthetic GLBs only.
"""

from __future__ import annotations

import moderngl
import pytest

from game.engine1 import shaders as S
from test_engine1_body_render_r2 import GLTrack, ctx  # noqa: F401 - the same GL context and object counter
from test_engine1_body_render_r3 import folder, source, table, without  # noqa: F401
from test_engine1_body_render_r4 import Errors, before, clean, frame_of, no_models, same, shoot
from test_engine1_body_render_r5 import KINDS

EMPTY = {  # what the driver raised on Windows: no text, blanks only, an allocation with no message
    "empty": lambda kind: moderngl.Error(""),
    "blank": lambda kind: moderngl.Error("  \n\t \n "),
    "memory": lambda kind: MemoryError(),
}
TYPE = {"empty": "Error", "blank": "Error", "memory": "MemoryError"}


class RefuseWith:
    """As R5's Refuse, but the refused allocation raises ``make(kind)``."""

    def __init__(self, mp, errors: Errors, make):
        self.kind, self.stuck, self.fired = None, False, 0
        for name in KINDS:
            real = getattr(moderngl.Context, name)

            def alloc(c, *a, _name=name, _real=real, **k):
                if self.kind == _name and (_name != "program" or k.get("fragment_shader") == S.MODEL_FS):
                    self.kind = None
                    self.fired += 1
                    if self.stuck:
                        errors.stuck, errors.reads = True, 0
                    raise make(_name)
                return _real(c, *a, **k)
            mp.setattr(moderngl.Context, name, alloc)


def arm(r, refuse, kind, stuck):
    refuse.stuck = stuck
    if kind == "program":
        refuse.kind = kind
    else:
        before(r, "_model", "earth", lambda: setattr(refuse, "kind", kind))


@pytest.mark.parametrize("message", list(EMPTY))
@pytest.mark.parametrize("kind", KINDS)
def test_no_message_with_errors_that_never_stop_is_a_frame_fault_and_the_next_frame_recovers(
        ctx, folder, monkeypatch, kind, message):
    from game.engine1.render import GL_ERROR_DRAIN, EngineRenderer

    ms = source(folder)
    fr = frame_of(ms)
    ref, _ = clean(ctx, no_models(fr) if kind == "program" else without(fr, "earth"))
    ok_ref, ok_drawn = clean(ctx, fr)
    mars_fr = frame_of(ms, "mars")
    mars_ref, mars_drawn = clean(ctx, mars_fr)
    track = GLTrack(monkeypatch)
    errors = Errors(monkeypatch)
    refuse = RefuseWith(monkeypatch, errors, EMPTY[message])
    r = EngineRenderer(ctx, None)
    arm(r, refuse, kind, stuck=True)
    got = shoot(ctx, r, fr, errors)  # R5: IndexError for the program
    assert refuse.fired == 1 and errors.reads <= GL_ERROR_DRAIN + 2
    same(got, ref)
    assert r.frame_passes == 1 and r.gl_fault and TYPE[message] in r.gl_fault and "earth" not in r.models_drawn
    assert r.model_failures == {} and r.model_program_error == ""
    assert all("실패" not in ms.status(b) for b in ("sun", "earth"))
    # the errors stopped: the same models at the same level, the shared shader made now and used for Mars too
    same(shoot(ctx, r, fr), ok_ref)
    assert r.models_drawn == ok_drawn and "earth" in r.models_drawn and r.gl_fault == "" and r.p_model is not None
    assert ms.resolve("earth", 1).lod == 1
    same(shoot(ctx, r, mars_fr), mars_ref)
    assert r.models_drawn == mars_drawn and "mars" in r.models_drawn and r.model_failures == {}
    r.release()
    assert track.live() == [] and track.released_more_than_once() == []


@pytest.mark.parametrize("message", list(EMPTY))
@pytest.mark.parametrize("kind", KINDS)
def test_no_message_alone_is_still_the_allocations_own_failure(ctx, folder, monkeypatch, kind, message):
    from game.engine1.render import EngineRenderer

    ms = source(folder)
    fr = frame_of(ms)
    ref, _ = clean(ctx, no_models(fr) if kind == "program" else without(fr, "earth"))
    track = GLTrack(monkeypatch)
    errors = Errors(monkeypatch)
    refuse = RefuseWith(monkeypatch, errors, EMPTY[message])
    r = EngineRenderer(ctx, None)
    arm(r, refuse, kind, stuck=False)
    got = shoot(ctx, r, fr, errors)  # R5: IndexError for the program
    assert refuse.fired == 1
    same(got, ref)
    assert r.frame_passes == 1 and r.gl_fault == "" and "earth" not in r.models_drawn
    if kind == "program":  # the shader's own failure, named by its type alone: kept, every model the existing way
        assert r.model_program_error == TYPE[message]
        assert all(ms.status(b).endswith(f"모델 셰이더를 만들 수 없음: {TYPE[message]}") for b in ("sun", "earth"))
        same(shoot(ctx, r, fr), ref)  # the next frame: drawn, the existing way
        assert r.models_drawn == [] and r.p_model is None and r.gl_fault == ""
    else:  # the Earth's own failure: recorded, a coarser level in the next frame
        assert [k[1] for k in r.model_failures] == ["earth"] and TYPE[message] in ms.status("earth")
        shoot(ctx, r, frame_of(ms))
        assert "earth" in r.models_drawn and ms.resolve("earth", 1).lod == 2
    r.release()
    assert track.live() == [] and track.released_more_than_once() == []


@pytest.mark.parametrize("text, why", [
    ("program link failed\nERROR: 0:12 'x' undeclared", "Error: program link failed"),
    ("\n\n  second line first  \nthird", "Error: second line first  "),  # as before: the line kept as it is
    ("x" * 300, "Error: " + "x" * 200),
])
def test_a_message_keeps_its_first_line_cut_to_200(ctx, folder, monkeypatch, text, why):
    """As before R6 for a message with text."""
    from game.engine1.render import EngineRenderer

    ms = source(folder)
    errors = Errors(monkeypatch)
    refuse = RefuseWith(monkeypatch, errors, lambda kind: moderngl.Error(text))
    r = EngineRenderer(ctx, None)
    arm(r, refuse, "program", stuck=False)
    shoot(ctx, r, frame_of(ms), errors)
    assert r.model_program_error == why
    r.release()
