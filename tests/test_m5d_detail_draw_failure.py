"""M5-D DETAIL-DRAW-FALLBACK-R1: a detail map that cannot start or stops drawing says so, frees its GPU objects once and
lets the player go back and in again. The first part needs no display (made-up renderers and contexts); the last test
runs the real app with real GL (tools/m5d_detail_draw_failure.py) under an X display or xvfb-run and is skipped, not
passed, where neither exists."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_m5d_detail_map_view import S1836, _app, _select_jeolla, synthetic  # noqa: F401 - synthetic is a fixture

ROOT = Path(__file__).resolve().parents[1]
SECRET = r"GL_OUT_OF_MEMORY C:\Users\someone\EarthtoSpace\local_data\m5d_detail_kit\house.glb"


# ------------------------------------------------------------------ a renderer that is only half made
class _Obj:
    def __init__(self, log):
        self.released, self.anisotropy = 0, 1.0
        log.append(self)

    def release(self):
        self.released += 1

    def build_mipmaps(self):
        pass


class _Ctx:
    """Makes objects like a moderngl context until the n-th one fails."""

    def __init__(self, fail_at):
        self.made, self.fail_at = [], fail_at

    def _make(self, *a, **k):
        if len(self.made) == self.fail_at:
            raise RuntimeError(SECRET)
        return _Obj(self.made)

    program = buffer = texture = vertex_array = _make


def test_a_renderer_that_fails_half_way_frees_what_it_made(synthetic):
    from game.renderer.detail_map import scene as sc
    from game.renderer.detail_map.renderer import DetailRenderer

    scene = sc.load_scene(*synthetic, "test_scene")
    sc.reset_counters()
    whole = _Ctx(None)
    r = DetailRenderer(whole, scene)
    total = len(whole.made)
    assert total == 22 and all(o.released == 0 for o in whole.made)
    r.release()
    r.release()
    assert all(o.released == 1 for o in whole.made)
    for n in range(total):  # every place it can fail
        ctx = _Ctx(n)
        with pytest.raises(RuntimeError, match="GL_OUT_OF_MEMORY"):  # the real reason, not one from the cleaning up
            DetailRenderer(ctx, scene)
        assert len(ctx.made) == n and all(o.released == 1 for o in ctx.made), n
    assert sc.COUNTERS["renderers_created"] == sc.COUNTERS["renderers_released"] == 1


# ------------------------------------------------------------------ the page
_shared: list = []


@pytest.fixture()
def win1836():
    """The 1836 window, one for all tests here (each new one costs 5 s and 400 MB); a test that closed it leaves the
    next one a new window."""
    _app()
    from game.ui.main_window import MainWindow

    if not _shared or not _shared[-1].isVisible():
        codes = [c["code"] for c in json.loads(S1836.read_text(encoding="utf-8"))["countries"]]
        w = MainWindow(str(S1836), player_country_id=codes.index("GBR"), start_worker=False)
        w.resize(1460, 900)
        w.show()
        _shared[:] = [w]
    yield _shared[-1]
    _shared[-1].exit_detail_map()


@pytest.fixture(scope="module", autouse=True)
def _close_the_window():
    yield
    while _shared:
        _shared.pop().close()


class _Renderer:
    """Draws for ``good`` frames, then fails every time."""

    def __init__(self, good=0, release_error=False):
        self.good, self.calls, self.releases, self.release_error = good, 0, 0, release_error

    def render(self, *_a):
        self.calls += 1
        if self.calls > self.good:
            raise RuntimeError(SECRET)
        return {"draw_calls": 1}

    def release(self):
        self.releases += 1
        if self.release_error:
            raise RuntimeError(SECRET)


class _QCtx:
    """A context as GpuObjects sees it."""

    def __init__(self, valid=True, current=True):
        self.valid, self.can, self.calls = valid, current, []

    def isValid(self):  # noqa: N802
        return self.valid

    def makeCurrent(self, _surface):  # noqa: N802
        self.calls.append("make")
        return self.can

    def doneCurrent(self):  # noqa: N802
        self.calls.append("done")

    def extraFunctions(self):  # noqa: N802
        return SimpleNamespace(glUseProgram=lambda n: None, glBindVertexArray=lambda n: None)


def _start(v, renderer, qctx=None, lookup=None):
    """What initializeGL leaves behind, without a display."""
    gl = v.gl
    gl._gpu.renderer = renderer
    gl._gpu.context = qctx or _QCtx()
    gl._gpu.surface = SimpleNamespace(destroy=lambda: None)
    gl.ctx = SimpleNamespace(detect_framebuffer=lookup or (lambda _id: SimpleNamespace(size=(800, 600))))
    gl.camera = object()
    return gl


def _pump():
    from PySide6.QtWidgets import QApplication

    QApplication.processEvents()


@pytest.mark.parametrize("where,good", [("framebuffer", 0), ("render", 0), ("render", 3)])
def test_a_drawing_fault_becomes_a_message_and_the_way_back_and_in_again_work(synthetic, win1836, monkeypatch, where, good):
    from game.renderer.detail_map.view import DRAW_FAILED_MESSAGE, GL_FAILED_MESSAGE

    w, g = win1836, win1836.globe
    monkeypatch.setenv("EARTHTOSPACE_DETAIL_MAP", "1")
    _select_jeolla(w)

    def state():
        return ((g.camera.yaw_deg, g.camera.pitch_deg, g.camera.distance), g.selected_readonly_uid(),
                w._layer_group.checkedId(), w._view_stack.currentWidget() is g, w._btn_detail_map.isHidden())

    state0, h0 = state(), w.worker._core.state.compute_state_hash()
    assert w.enter_detail_map() is True
    v, r = w._detail_view, _Renderer(good if where == "render" else 99)

    def lookup(_id):
        raise RuntimeError(SECRET)

    gl = _start(v, r, lookup=lookup if where == "framebuffer" else None)
    told = []
    v.failed.connect(told.append)
    for _ in range(good):
        gl.paintGL()
    assert gl.error == "" and gl.renderer is r and v.failure == ""  # normal frames
    gl.paintGL()  # does not raise
    assert SECRET in gl.error and gl.draw_failed and gl.renderer is None and r.releases == 1 == gl.gpu_releases
    assert v.failure == ""  # the page changes after Qt's paint call has returned
    for size in ((640, 480), (333, 251)):  # the fault stays: painting, resizing or starting again never reaches it
        gl.resize(*size)
        gl.paintGL()
        gl.initializeGL()
    _pump()
    assert told == [DRAW_FAILED_MESSAGE] and r.releases == 1 and r.calls == (good + 1 if where == "render" else 0)
    assert v.failure == DRAW_FAILED_MESSAGE == w._lbl_status.text() == w.detail_map_error == v.lbl_message.text()
    assert v.failure != GL_FAILED_MESSAGE and not v.lbl_message.isHidden() and gl.isHidden()
    assert "그리는 도중 멈췄습니다" in v.lbl_title.text() and "표시 전용" not in v.lbl_title.text()
    for text in (v.lbl_title.text(), v.lbl_message.text(), w._lbl_status.text(), w._lbl_status.toolTip()):
        assert not any(x in text for x in ("GL_OUT", "Users", "local_data", "RuntimeError", ":\\", "/"))
    v.btn_back.click()
    assert w._detail_view is None and state() == state0 and r.releases == 1
    assert w._lbl_status.text() == "지구본으로 돌아왔습니다"
    assert w.enter_detail_map() is True  # a new page: no trace of the failure
    v2 = w._detail_view
    r2 = _Renderer(99)
    _start(v2, r2).paintGL()
    _pump()
    assert v2 is not v and v2.failure == "" == w.detail_map_error and v2.gl.last_stats and "표시 전용" in w._lbl_status.text()
    v2.btn_back.click()
    assert r2.releases == 1 and state() == state0 and w.worker._core.state.compute_state_hash() == h0


def test_a_late_report_of_a_left_page_never_reaches_the_next_one(synthetic, win1836, monkeypatch):
    w = win1836
    monkeypatch.setenv("EARTHTOSPACE_DETAIL_MAP", "1")
    _select_jeolla(w)
    w.enter_detail_map()
    v = w._detail_view
    _start(v, _Renderer()).paintGL()  # its report is on the way
    v.btn_back.click()
    assert w.enter_detail_map() is True
    _pump()
    assert v.failure == "" and w._detail_view.failure == "" and w.detail_map_error == "" and "표시 전용" in w._lbl_status.text()


@pytest.mark.parametrize("qctx,note", [(_QCtx(valid=False), "컨텍스트 없음"), (_QCtx(current=False), "현재로 만들 수 없음")])
def test_with_a_dead_context_no_gl_call_is_made_and_the_page_still_says_so(synthetic, win1836, monkeypatch, qctx, note):
    from game.renderer.detail_map.view import DRAW_FAILED_MESSAGE

    w = win1836
    monkeypatch.setenv("EARTHTOSPACE_DETAIL_MAP", "1")
    _select_jeolla(w)
    w.enter_detail_map()
    v, r = w._detail_view, _Renderer()
    gl = _start(v, r, qctx)
    gl.paintGL()
    _pump()
    assert v.failure == DRAW_FAILED_MESSAGE and r.releases == 0 == gl.gpu_releases and note in gl.release_note
    v.btn_back.click()
    assert w._detail_view is None and w._view_stack.currentWidget() is w.globe and r.releases == 0


def test_a_left_page_starts_nothing_again(synthetic, win1836, monkeypatch):
    import moderngl

    w = win1836
    monkeypatch.setenv("EARTHTOSPACE_DETAIL_MAP", "1")
    _select_jeolla(w)
    w.enter_detail_map()
    gl = w._detail_view.gl
    w.exit_detail_map()
    made = []
    monkeypatch.setattr(moderngl, "create_context", lambda *a, **k: made.append(1))
    gl.initializeGL()
    assert made == [] and gl.error == "" and gl.renderer is None


@pytest.mark.parametrize("failed_before", [False, True])
def test_the_window_closes_and_the_simulation_stops_when_freeing_fails(synthetic, win1836, monkeypatch, failed_before):
    """On main this raised out of closeEvent before worker.stop(): the running thread then aborted the program."""
    w = win1836
    monkeypatch.setenv("EARTHTOSPACE_DETAIL_MAP", "1")
    _select_jeolla(w)
    w.enter_detail_map()
    v, r = w._detail_view, _Renderer(0 if failed_before else 99, release_error=True)
    gl = _start(v, r)
    stopped = []
    real = w.worker.stop
    monkeypatch.setattr(w.worker, "stop", lambda: (stopped.append(1), real()))
    if failed_before:
        gl.paintGL()  # its report is still queued when the window closes
    assert w.close() and not w.isVisible() and stopped == [1] and w._detail_view is None
    assert r.releases == 1 and gl.renderer is None and gl.gpu_releases == 0 and "해제 실패" in gl.release_note
    _pump()
    assert v.failure == ""


# ------------------------------------------------------------------ the real app with real GL
def test_faults_at_every_stage_in_the_real_app(tmp_path):
    out = tmp_path / "faults.json"
    cmd = [sys.executable, str(ROOT / "tools" / "m5d_detail_draw_failure.py"), "--jobs", "2", "--json", str(out)]
    if not os.environ.get("DISPLAY"):
        if shutil.which("xvfb-run") is None:
            pytest.skip("no X display and no xvfb-run: real GL faults NOT checked here")
        cmd = ["xvfb-run", "-a", "-s", "-screen 0 1700x1100x24", *cmd]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=900, cwd=str(ROOT),
                       env=dict(os.environ, QT_QPA_PLATFORM="xcb", PYTHONPATH=str(ROOT)))
    assert out.exists(), r.stdout[-2000:] + r.stderr[-3000:]
    rows = json.loads(out.read_text(encoding="utf-8"))
    assert [x["case"] for x in rows] == ["rounds", "close_failing", "close_release"]
    assert all(not x["problems"] for x in rows), [x["problems"] for x in rows]
    rep = rows[0]["report"]
    # objects really made on the GPU (counted at moderngl, not in the renderer's list) when each stage fails
    made = {"before_program": 0, "before_buffer": 2, "before_vertex_array": 4, "before_texture": 5, "after_texture": 6,
            "framebuffer": 22, "first_frame": 22, "mid_draw": 22, "after_resize": 22}
    assert {k: v["freed"] for k, v in rep["stages"].items()} == {
        k: [{"made": n, "alive_before": n, "alive_after": 0, "released_once": n}] for k, n in made.items()}
    assert [(x["made"], x["released_once"], x["alive_after"], x["names_left"]) for x in rep["every_allocation"]] == [
        (n, n, 0, []) for n in range(22)]
    assert {x["before"] for x in rep["every_allocation"]} == {"Program", "Buffer", "VertexArray", "Texture"}
    assert rep["gpu"]["made"] == rep["gpu"]["released_once"] > 0
    assert rep["new_context"]["destroyed"] >= 1 and r.returncode == 0
