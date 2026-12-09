"""Deterministic screen-space projection and O(1) click hit-testing across 3 layers."""

from __future__ import annotations

import math
from dataclasses import dataclass

from game.core.constants import LAYER_DEEP_SPACE, LAYER_EARTH, LAYER_GEO, LAYER_LEO
from game.core.state_diff import RendererFrameData


VIEW_LAYER_EARTH = LAYER_EARTH
VIEW_LAYER_ORBIT = LAYER_LEO
VIEW_LAYER_SOLAR = LAYER_DEEP_SPACE


@dataclass(frozen=True, slots=True)
class ScreenNode:
    region_idx: int
    px: float
    py: float
    radius_px: float
    name: str
    explored: bool
    has_alert: bool


def node_visible_in_view(node_layer: int, view_layer: int) -> bool:
    """Return True if a RegionNode layer should be displayed on the active view tab."""
    if view_layer == VIEW_LAYER_EARTH:
        return node_layer == LAYER_EARTH
    if view_layer == VIEW_LAYER_ORBIT:
        return node_layer in (LAYER_LEO, LAYER_GEO)
    if view_layer == VIEW_LAYER_SOLAR:
        return node_layer == LAYER_DEEP_SPACE
    return False


def compute_node_screen_positions(
    frame: RendererFrameData,
    view_layer: int,
    width: int,
    height: int,
    zoom: float = 1.0,
    pan_x: float = 0.0,
    pan_y: float = 0.0,
) -> list[ScreenNode]:
    """Project visible nodes in the active layer to pixel coordinates.

    zoom scales distances from the view centre; pan_x/pan_y shift the centre in pixels (map zoom/pan).
    Node radii stay in pixels so nodes remain clickable at any zoom.
    """
    w = max(1, int(width))
    h = max(1, int(height))
    z = float(zoom)
    cx = w * 0.5 + float(pan_x)
    cy = h * 0.5 + float(pan_y)
    scale = min(w, h) * 0.42 * z
    n_r = int(frame.region_ids.shape[0])
    out: list[ScreenNode] = []

    for i in range(n_r):
        n_layer = int(frame.node_layer[i])
        if not node_visible_in_view(n_layer, view_layer):
            continue
        flags = int(frame.node_flags[i])
        explored = bool(flags & 1)
        has_alert = bool(flags & 2)

        if view_layer == VIEW_LAYER_EARTH:
            vx = float(frame.node_visual_xy[i, 0])
            vy = float(frame.node_visual_xy[i, 1])
            px = cx + vx * w * 0.42 * z
            py = cy + vy * h * 0.42 * z
            rad = 17.0
        else:
            r_norm = float(frame.node_orbit_radius[i])
            ang_rad = math.radians(float(frame.node_orbit_angle_deg[i]))
            px = cx + r_norm * scale * math.cos(ang_rad)
            py = cy + r_norm * scale * math.sin(ang_rad)
            rad = 15.0 if explored else 13.0

        out.append(
            ScreenNode(
                region_idx=i,
                px=px,
                py=py,
                radius_px=rad,
                name=frame.node_names[i] if i < len(frame.node_names) else frame.node_codes[i],
                explored=explored,
                has_alert=has_alert,
            )
        )
    return out


def pick_node(
    positions: list[ScreenNode],
    mouse_x: float,
    mouse_y: float,
    pad_px: float = 10.0,
) -> int | None:
    """Return the closest RegionNode index under the cursor, or None."""
    best_idx: int | None = None
    best_dist_sq = float("inf")
    for node in positions:
        dx = mouse_x - node.px
        dy = mouse_y - node.py
        d_sq = dx * dx + dy * dy
        hit_r = node.radius_px + pad_px
        if d_sq <= hit_r * hit_r and d_sq < best_dist_sq:
            best_dist_sq = d_sq
            best_idx = node.region_idx
    return best_idx
