"""M5-D Pluto/Charon P1 R2, the GPU path of the reported crash (WGL "the buffer cannot be empty").

Through the real renderer (EngineRenderer, every pass) in a standalone EGL context; skipped without one (Windows CI).
Kept apart from tests/test_engine1_pluto_r2.py and run as its own pytest process: under xvfb + Mesa a live standalone EGL
context and a Qt GL widget in the same test process end the process (a test-process interaction; the game never makes a
standalone context). Cases and helpers: tests/test_engine1_pluto_r2.py.
"""

from __future__ import annotations

import socket

import numpy as np
import pytest
import test_engine1_pluto_r2 as R2
import test_engine1_pluto_system as PS

from game.engine1.adapters import dated_sky as D
from game.engine1.frame import RenderFrame

NO_PLACE = R2.NO_PLACE
_system_frame = R2._system_frame


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def no_network(*a, **k):
        raise AssertionError("network use attempted")

    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(socket, "getaddrinfo", no_network)


@pytest.fixture(scope="module")
def gl():
    moderngl = pytest.importorskip("moderngl")
    try:
        ctx = moderngl.create_standalone_context(require=330, backend="egl")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"no EGL context: {exc}: the GPU path is NOT checked here")
    yield ctx
    ctx.release()


def _render(ctx, ses, fr):
    """The frame through the real renderer (EngineRenderer, every pass): raises what the GPU path raises."""
    from game.engine1.render import EngineRenderer

    r = EngineRenderer(ctx, ses.assets)
    fbo = ctx.simple_framebuffer((fr.width, fr.height), components=4)
    try:
        r.render(fbo, (0, 0, fr.width, fr.height), fr)
        return np.frombuffer(fbo.read(components=3), np.uint8)
    finally:
        fbo.release()
        r.release()


@pytest.mark.parametrize("case", sorted(NO_PLACE) + ["sample_missing"])
def test_the_gpu_path_draws_the_overview_without_the_empty_buffer_error(gl, tmp_path, case):
    """The reported crash itself, through the real renderer: before R2 this raised
    "the buffer cannot be empty" (moderngl) for each case."""
    src = PS.source_with(tmp_path, PS.plu_files(tmp_path, PS.date_segments())) if case == "sample_missing" \
        else NO_PLACE[case](tmp_path)
    try:
        ses, t = PS.at(src, 2)
        ses.hour = t / 3600.0
        img = _render(gl, ses, _system_frame(ses))
        assert img.size == 320 * 200 * 3 and img.max() > 0  # something (the Sun, the planets) is drawn
    finally:
        D.release_source(src)


def test_the_renderer_skips_a_line_with_fewer_than_two_points(gl):
    """Defence in depth: even a frame that carries an empty or one-point line draws (nothing for that line)."""
    ses, _ = PS.at(D.SkySource(None), 2)
    fr = _system_frame(ses)
    base = _render(gl, ses, fr)
    bad = RenderFrame(**{**fr.__dict__, "orbit_lines": [*fr.orbit_lines, np.zeros((0, 3), np.float32),
                                                       np.zeros((1, 3), np.float32)]})
    assert np.array_equal(_render(gl, ses, bad), base)
