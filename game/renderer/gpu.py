"""ModernGL GPU drawing for the strategic viewport, independent of Qt (Alpha Test 1 D04).

The widget owns the Qt surface; this class owns every GL object and draws into whatever framebuffer
it is given, so tests can render into an offscreen framebuffer of a standalone context and read the
pixels back.
"""

from __future__ import annotations

import moderngl
import numpy as np

from game.core.state_diff import RendererFrameData
from game.renderer.picking import ScreenNode
from game.renderer.shaders import (
    LINE_FRAGMENT_SHADER,
    LINE_VERTEX_SHADER,
    NODE_FRAGMENT_SHADER,
    NODE_VERTEX_SHADER,
)

BACKGROUND_RGBA = (0.031, 0.055, 0.102, 1.0)
_INSTANCE_DTYPE = np.dtype([("cx", "f4"), ("cy", "f4"), ("rad", "f4"), ("idx", "i4")])


def pack_region_state(frame: RendererFrameData) -> np.ndarray:
    """Per-region state as a (regions, 2, 4) float32 block: [owner rgba], [launch, life support, resources, flags]."""
    n_r = int(frame.region_ids.shape[0])
    data = np.zeros((max(1, n_r), 2, 4), dtype=np.float32)
    if n_r:
        data[:n_r, 0, :] = frame.node_owner_rgba[:n_r]
        data[:n_r, 1, 0:3] = frame.node_lens_scalars[:n_r, 1:4]
        data[:n_r, 1, 3] = frame.node_flags[:n_r].astype(np.float32)
    return data


def pack_instances(nodes: list[ScreenNode], w: int, h: int) -> np.ndarray:
    inst = np.zeros(len(nodes), dtype=_INSTANCE_DTYPE)
    for k, sn in enumerate(nodes):
        inst[k]["cx"] = 2.0 * sn.px / w - 1.0
        inst[k]["cy"] = 1.0 - 2.0 * sn.py / h
        inst[k]["rad"] = (sn.radius_px * 2.0) / float(w)
        inst[k]["idx"] = sn.region_idx
    return inst


class GpuNodeRenderer:
    """Compiles the shaders and creates every buffer/texture up front; raises if any of it fails."""

    def __init__(self, ctx: moderngl.Context) -> None:
        self.ctx = ctx
        self.line_prog = ctx.program(vertex_shader=LINE_VERTEX_SHADER, fragment_shader=LINE_FRAGMENT_SHADER)
        self.node_prog = ctx.program(vertex_shader=NODE_VERTEX_SHADER, fragment_shader=NODE_FRAGMENT_SHADER)
        quad = np.array(
            [[-1.0, -1.0], [1.0, -1.0], [-1.0, 1.0], [1.0, -1.0], [1.0, 1.0], [-1.0, 1.0]],
            dtype=np.float32,
        )
        self.quad_vbo = ctx.buffer(quad.tobytes())
        self.inst_vbo = ctx.buffer(reserve=4096)
        self.line_vbo = ctx.buffer(reserve=32768)
        self.state_tex = self._make_state_texture(64)
        self.node_vao = ctx.vertex_array(
            self.node_prog,
            [
                (self.quad_vbo, "2f", "in_quad"),
                (self.inst_vbo, "2f 1f 1i /i", "in_center_ndc", "in_radius_ndc", "in_region_idx"),
            ],
        )
        self.line_vao = ctx.vertex_array(self.line_prog, [(self.line_vbo, "2f 4f", "in_pos", "in_color")])
        self.frames_drawn = 0

    def _make_state_texture(self, rows: int) -> moderngl.Texture:
        # alignment=4 is the GL default. ModernGL leaves GL_UNPACK_ALIGNMENT at whatever the last upload
        # used, and QPainter's glyph cache (drawn into the same context right after) assumes 4: with 1
        # every label came out scrambled.
        tex = self.ctx.texture((2, rows), 4, dtype="f4", alignment=4)
        tex.filter = (moderngl.NEAREST, moderngl.NEAREST)
        tex.repeat_x = False
        tex.repeat_y = False
        return tex

    def render(
        self,
        fbo: moderngl.Framebuffer,
        viewport: tuple[int, int, int, int],
        frame: RendererFrameData | None,
        nodes: list[ScreenNode],
        line_vertices: np.ndarray,
        w: int,
        h: int,
        lens_mode: int,
        selected_region_id: int,
    ) -> None:
        ctx = self.ctx
        fbo.use()
        ctx.viewport = viewport
        ctx.enable(moderngl.BLEND)
        ctx.blend_func = (moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA)
        fbo.clear(*BACKGROUND_RGBA)

        if line_vertices.shape[0] > 0:
            if line_vertices.nbytes > self.line_vbo.size:
                self.line_vbo.orphan(size=line_vertices.nbytes * 2)
            self.line_vbo.write(line_vertices.astype(np.float32).tobytes())
            self.line_vao.render(moderngl.LINES, vertices=int(line_vertices.shape[0]))

        if frame is not None and nodes:
            state = pack_region_state(frame)
            rows = state.shape[0]
            if rows > self.state_tex.height:
                self.state_tex.release()
                self.state_tex = self._make_state_texture(rows * 2)
            self.state_tex.write(state.tobytes(), viewport=(0, 0, 2, rows), alignment=4)
            self.state_tex.use(location=0)
            self.node_prog["u_state_tex"] = 0
            self.node_prog["u_lens_mode"] = int(lens_mode)
            self.node_prog["u_selected_idx"] = int(selected_region_id)
            self.node_prog["u_aspect_scale"] = (1.0, w / float(h))
            inst = pack_instances(nodes, w, h)
            if inst.nbytes > self.inst_vbo.size:
                self.inst_vbo.orphan(size=inst.nbytes * 2)
            self.inst_vbo.write(inst.tobytes())
            self.node_vao.render(moderngl.TRIANGLES, instances=len(nodes))
        ctx.disable(moderngl.BLEND)
        self.frames_drawn += 1
