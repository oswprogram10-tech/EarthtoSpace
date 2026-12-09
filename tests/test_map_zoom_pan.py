"""Map zoom/pan on the strategic viewport (Windows smoke item "지도 확대·이동", design v3.9 11.7.1)."""

from __future__ import annotations

import os

import pytest

from game.core.engine import SimulationCore
from game.core.state_diff import build_state_diff
from game.renderer.picking import VIEW_LAYER_ORBIT, compute_node_screen_positions, pick_node


def _frame():
    return build_state_diff(SimulationCore.load_scenario("data/scenario_2035.json"), player_country_id=0).render_frame


def test_zoom_and_pan_move_nodes_and_picking_follows():
    frame = _frame()
    base = {n.region_idx: n for n in compute_node_screen_positions(frame, VIEW_LAYER_ORBIT, 800, 600)}
    moved = compute_node_screen_positions(frame, VIEW_LAYER_ORBIT, 800, 600, zoom=2.0, pan_x=40.0, pan_y=-30.0)
    for n in moved:
        b = base[n.region_idx]
        assert n.px == pytest.approx(400 + 40 + (b.px - 400) * 2.0)
        assert n.py == pytest.approx(300 - 30 + (b.py - 300) * 2.0)
        assert n.radius_px == b.radius_px
        assert pick_node(moved, n.px + 1.0, n.py - 1.0) == n.region_idx


def test_default_view_is_unchanged():
    frame = _frame()
    a = compute_node_screen_positions(frame, VIEW_LAYER_ORBIT, 800, 600)
    b = compute_node_screen_positions(frame, VIEW_LAYER_ORBIT, 800, 600, 1.0, 0.0, 0.0)
    assert [(n.px, n.py) for n in a] == [(n.px, n.py) for n in b]


def test_viewport_zoom_keeps_cursor_point_fixed_and_resets():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from game.renderer.viewport import SpaceViewportWidget

    _app = QApplication.instance() or QApplication([])
    w = SpaceViewportWidget()
    w.resize(800, 600)
    frame = _frame()
    before = {n.region_idx: n for n in compute_node_screen_positions(frame, VIEW_LAYER_ORBIT, 800, 600)}
    target = next(iter(before.values()))
    w.zoom_at(2.0, target.px, target.py)
    z, px, py = w.view_transform()
    assert z == pytest.approx(2.0)
    after = {n.region_idx: n for n in compute_node_screen_positions(frame, VIEW_LAYER_ORBIT, 800, 600, z, px, py)}
    assert after[target.region_idx].px == pytest.approx(target.px)
    assert after[target.region_idx].py == pytest.approx(target.py)
    w.zoom_at(100.0, 400, 300)
    assert w.view_transform()[0] == w.ZOOM_MAX
    w.pan_by(25, -10)
    w.reset_view()
    assert w.view_transform() == (1.0, 0.0, 0.0)
