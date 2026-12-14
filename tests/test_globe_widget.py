"""M4-1 GlobeViewport widget: real-window GPU/picking agreement (I03) and the 2D software fallback."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from game.geo.fixtures import write_synthetic_geo
from game.geo.schema import load_geo

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(sys.platform != "win32", reason="real-window GPU check runs on Windows desktops only")
def test_real_window_globe_image_and_picking_agree():
    env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}
    env["PYTHONIOENCODING"] = "utf-8"
    out = subprocess.run([sys.executable, "tools/check_globe_viewport.py"], cwd=ROOT, env=env, capture_output=True,
                         text=True, encoding="utf-8", timeout=180)
    if out.returncode == 2:
        pytest.skip(f"no OpenGL 3.3 desktop context here: {out.stdout.strip()[-300:]}")
    assert out.returncode == 0, out.stdout + out.stderr
    assert out.stdout.count(" OK ") == 5  # 4 camera views + theme switch


@pytest.fixture()
def fallback_widget(monkeypatch, tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    import moderngl

    from game.renderer.globe.widget import GlobeViewport

    _app = QApplication.instance() or QApplication([])

    def _boom(**_kw):
        raise RuntimeError("no GL 3.3 here")

    monkeypatch.setattr(moderngl, "create_context", _boom)
    write_synthetic_geo(tmp_path)
    geo, uid_map = load_geo(tmp_path)
    w = GlobeViewport()
    w.resize(800, 500)
    w.set_geo(geo, uid_map)
    w.initializeGL()
    yield w, geo
    w.close()


def test_gpu_failure_is_recorded_and_2d_picking_works(fallback_widget):
    w, geo = fallback_widget
    st = w.renderer_status()
    assert st["gpu"] is False and st["error"].startswith("초기화") and "no GL 3.3 here" in st["error"]
    # 800x500 widget -> map drawn 800x400 at y 50..450; pixel (400, 250) is lat 0, lon 0
    d = w.pick_at(400.5, 250.5)
    from game.renderer.globe.picking import dense_at_latlon

    assert d == dense_at_latlon(-0.2, 0.2, w.dense_map)
    assert w.pick_at(400, 10) == -1  # above the map


def test_click_selects_the_region_of_the_bound_map(fallback_widget):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent

    from game.core.state_diff import RendererFrameData

    w, geo = fallback_widget
    p = geo.n_provinces
    pri = np.where(geo.province_kind == 0, np.arange(p) % 5, -1).astype(np.int32)
    empty = np.zeros(0, np.float32)
    frame = RendererFrameData(
        week=0, region_ids=np.arange(5, dtype=np.int32), node_names=tuple("abcde"), node_codes=tuple("abcde"),
        node_layer=np.zeros(5, np.int32), node_visual_xy=np.zeros((5, 2), np.float32), node_orbit_radius=empty,
        node_orbit_angle_deg=empty, node_owner_rgba=np.ones((5, 4), np.float32), node_lens_scalars=np.zeros((5, 4), np.float32),
        node_flags=np.zeros(5, np.int32), edge_endpoints=np.zeros((0, 2), np.int32), edge_metrics=np.zeros((0, 3), np.float32),
        province_region_index=pri, region_owner_id=np.array([0, 0, 1, 1, 2], np.int32),
    )
    w.set_frame_data(frame)
    got: list[int] = []
    w.region_selected.connect(got.append)
    pos = QPointF(400.5, 250.5)
    expect = int(pri[w.pick_at(pos.x(), pos.y())])
    assert expect >= 0
    for kind in (QMouseEvent.Type.MouseButtonPress, QMouseEvent.Type.MouseButtonRelease):
        ev = QMouseEvent(kind, pos, pos, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        (w.mousePressEvent if kind == QMouseEvent.Type.MouseButtonPress else w.mouseReleaseEvent)(ev)
    assert got == [expect] and w.selected_region == expect


def test_click_reports_the_province_under_the_click_not_the_hovered_one(fallback_widget):
    """M4-1-REGION-EDIT-01 follow-up: province_clicked carries the province at the release point, even
    when the mouse never moved there (no hover event) and another province was hovered before."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent

    w, _geo = fallback_widget
    hover_at, click_at = QPointF(400.5, 250.5), QPointF(560.5, 180.5)
    d_hover, d_click = w.pick_at(hover_at.x(), hover_at.y()), w.pick_at(click_at.x(), click_at.y())
    assert d_hover >= 0 and d_click >= 0 and d_hover != d_click
    hovered: list[int] = []
    clicked: list[int] = []
    w.province_hovered.connect(hovered.append)
    w.province_clicked.connect(clicked.append)
    w.mouseMoveEvent(QMouseEvent(QMouseEvent.Type.MouseMove, hover_at, hover_at, Qt.MouseButton.NoButton,
                                 Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
    assert hovered == [d_hover]
    for kind, fn in ((QMouseEvent.Type.MouseButtonPress, w.mousePressEvent),
                     (QMouseEvent.Type.MouseButtonRelease, w.mouseReleaseEvent)):
        fn(QMouseEvent(kind, click_at, click_at, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                       Qt.KeyboardModifier.NoModifier))
    assert clicked == [d_click]
    # off the map: the click reports -1
    off = QPointF(400, 10)
    for kind, fn in ((QMouseEvent.Type.MouseButtonPress, w.mousePressEvent),
                     (QMouseEvent.Type.MouseButtonRelease, w.mouseReleaseEvent)):
        fn(QMouseEvent(kind, off, off, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                       Qt.KeyboardModifier.NoModifier))
    assert clicked == [d_click, -1]
