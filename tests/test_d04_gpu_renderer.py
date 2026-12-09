"""Alpha Test 1 D04: the ModernGL path must really create its GL objects and draw, not just compile shaders."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import moderngl
import numpy as np
import pytest

from game.core.engine import SimulationCore
from game.core.state_diff import build_state_diff
from game.renderer.gpu import BACKGROUND_RGBA, GpuNodeRenderer, pack_region_state
from game.renderer.picking import VIEW_LAYER_ORBIT, compute_node_screen_positions

W, H = 640, 480


@pytest.fixture(scope="module")
def ctx():
    try:
        c = moderngl.create_standalone_context(require=330)
    except Exception as exc:
        pytest.skip(f"OpenGL 3.3 Core standalone context unavailable on this machine: {exc}")
    yield c
    c.release()


def _frame_and_nodes():
    core = SimulationCore.load_scenario("data/scenario_2035.json")
    frame = build_state_diff(core, player_country_id=0).render_frame
    nodes = compute_node_screen_positions(frame, VIEW_LAYER_ORBIT, W, H)
    assert nodes
    return frame, nodes


def _draw(ctx, renderer, frame, nodes, lens=0, selected=-1) -> np.ndarray:
    fbo = ctx.simple_framebuffer((W, H), components=4)
    renderer.render(fbo, (0, 0, W, H), frame, nodes, np.zeros((0, 6), np.float32), W, H, lens, selected)
    img = np.frombuffer(fbo.read(components=4, dtype="f1"), dtype=np.uint8).reshape(H, W, 4)
    fbo.release()
    return img[::-1]  # GL rows start at the bottom


def _pixel(img: np.ndarray, sn) -> np.ndarray:
    return img[int(round(sn.py)), int(round(sn.px)), :3].astype(int)


def test_d04_gpu_renderer_creates_textures_and_buffers(ctx):
    renderer = GpuNodeRenderer(ctx)
    assert renderer.state_tex.size == (2, 64) and renderer.state_tex.dtype == "f4"
    assert renderer.inst_vbo.size > 0 and renderer.line_vbo.size > 0
    assert "u_state_tex" in renderer.node_prog


def test_d04_nodes_are_drawn_in_owner_colors(ctx):
    renderer = GpuNodeRenderer(ctx)
    frame, nodes = _frame_and_nodes()
    img = _draw(ctx, renderer, frame, nodes)
    bg = np.array([round(c * 255) for c in BACKGROUND_RGBA[:3]])
    explored = [sn for sn in nodes if sn.explored]
    assert explored
    for sn in explored:
        px = _pixel(img, sn)
        assert np.abs(px - bg).max() > 20, f"{sn.name} not drawn"
        owner = (frame.node_owner_rgba[sn.region_idx, :3] * 255).astype(int)
        # Centre shading multiplies the colour by about 1.08; allow for that and 8-bit rounding.
        assert np.abs(px - np.clip(owner * 1.08, 0, 255)).max() <= 12, (sn.name, px, owner)
    # Away from every node the background stays.
    assert np.abs(img[2, 2, :3].astype(int) - bg).max() <= 2
    assert renderer.frames_drawn == 1


def test_d04_lens_and_selection_change_the_picture(ctx):
    renderer = GpuNodeRenderer(ctx)
    frame, nodes = _frame_and_nodes()
    base = _draw(ctx, renderer, frame, nodes, lens=0)
    life = _draw(ctx, renderer, frame, nodes, lens=2)
    assert not np.array_equal(base, life)
    sn = next(n for n in nodes if n.explored)
    selected = _draw(ctx, renderer, frame, nodes, selected=sn.region_idx)
    ring_y = int(round(sn.py - sn.radius_px * 0.9))
    assert not np.array_equal(selected[ring_y, int(round(sn.px))], base[ring_y, int(round(sn.px))])


def test_d04_state_texture_grows_for_large_region_counts(ctx):
    """M4 maps will have far more regions; the texture must grow instead of failing."""
    renderer = GpuNodeRenderer(ctx)
    frame, nodes = _frame_and_nodes()
    big = pack_region_state(frame)
    assert big.shape[1:] == (2, 4)
    renderer.state_tex.release()
    renderer.state_tex = renderer._make_state_texture(1)
    _draw(ctx, renderer, frame, nodes)
    assert renderer.state_tex.height >= frame.region_ids.shape[0]


@pytest.mark.skipif(sys.platform != "win32", reason="real-window GPU check runs on Windows desktops only")
def test_d04_real_window_uses_gpu_path():
    """Open the real viewport widget in a window (not offscreen) and check it drew with ModernGL."""
    env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}
    env["PYTHONIOENCODING"] = "utf-8"
    out = subprocess.run(
        [sys.executable, "tools/check_gpu_viewport.py"],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    if out.returncode == 2:
        pytest.skip(f"no OpenGL 3.3 desktop context here: {out.stdout.strip()[-300:]}")
    assert out.returncode == 0, out.stdout + out.stderr


def test_d04_gpu_init_failure_is_recorded_not_hidden(monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from game.renderer import viewport as vp

    _app = QApplication.instance() or QApplication([])

    def _boom(**_kw):
        raise RuntimeError("no GL 3.3 here")

    monkeypatch.setattr(vp.moderngl, "create_context", _boom)
    w = vp.SpaceViewportWidget()
    w.initializeGL()
    status = w.renderer_status()
    assert status["gpu"] is False
    assert "no GL 3.3 here" in status["error"] and status["error"].startswith("초기화")
