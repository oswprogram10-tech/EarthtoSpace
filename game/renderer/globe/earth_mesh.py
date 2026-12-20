"""Optional near-Earth surface. Depth resolve shared by globe shading, hover and picking."""
from __future__ import annotations

import logging
import os

import moderngl
import numpy as np

from .camera import basis, mvp_matrix, unit_of_latlon
from .earth_relief import Relief

LOG = logging.getLogger(__name__)
SIDE = 321
MAX_PIXELS = 2560 * 1440

VERT = """
#version 330
uniform vec3 centre, east, north;
uniform mat4 mvp;
uniform float strength;
uniform isampler2D ids;
uniform usampler2D coast;
uniform sampler2D info;
uniform int masked;
uniform int u_r1;
uniform sampler2D world, mid, fine;
uniform vec3 u_r1_center;
uniform vec2 u_r1_origin;
out vec3 position;
// GEOGRAPHY

vec2 offset(vec2 a, vec2 b) {
    return vec2(mod(a.x-b.x+180.,360.)-180., b.y-a.y);
}
float get_height(vec2 ll, vec2 uv) {
    float h = textureLod(world, uv, 0.).r;
    vec2 local = .5 + offset(ll, u_r1_origin) / 45.;
    float fade = 1. - smoothstep(9.,14.,length(offset(ll,u_r1_center.xy)));
    if ((u_r1 & 2) != 0) {
        vec2 m = textureLod(mid, local, 0.).rg;
        h += fade*(m.r-m.g*h);
    }
    if ((u_r1 & 1) != 0) {
        vec2 m = textureLod(fine, local, 0.).rg;
        h += fade*(m.r-m.g*h);
    }
    return h;
}
// The distance to the nearest non-land cell in texels. Treat mixed coast cells
// conservatively as flat. Retain their actual land/water split in the final pass.
float land_weight(vec2 uv) {
    ivec2 sz=textureSize(ids,0);
    vec2 tc=uv*vec2(sz);
    float d=1.;
    for (int j=-1;j<=1;j++) for (int i=-1;i<=1;i++) {
        ivec2 src=ivec2(floor(tc))+ivec2(i,j);
        ivec2 p=ivec2((src.x+sz.x)%sz.x,clamp(src.y,0,sz.y-1));
        int id=texelFetch(ids,p,0).r;
        if (id<0 || texelFetch(info,ivec2(id%1024,id/1024),0).z!=0.
            || (masked!=0 && texelFetch(coast,p,0).r!=0u)) {
            d=min(d,length(max(abs(tc-vec2(src)-.5)-.5,vec2(0.))));
        }
    }
    return smoothstep(.18,1.,d);
}
vec3 vertex_at(vec2 index) {
    // A single connected tangent grid with denser sampling near the optical axis.
    vec2 st=index*2./float(SIDE-1)-1.;
    vec2 delta=st*(.042+.048*st*st);
    vec3 dir=normalize(centre+east*delta.x+north*delta.y);
    vec2 ll=lat_lon_deg(dir).yx;
    vec2 uv=vec2((ll.x+180.)/360.,(90.-ll.y)/180.);
    float fade=(1.-smoothstep(.063,.088,max(abs(delta.x),abs(delta.y))))*
               (1.-smoothstep(87.,89.8,abs(ll.y)));
    float h=clamp(get_height(ll,uv),0.,9000.)*strength*fade*land_weight(uv);
    return dir*(1.+h/6371000.);
}
// DRAW_GRID
void main(){
    position=vertex_at(vec2(gl_VertexID%SIDE,gl_VertexID/SIDE));
    gl_Position=mvp*vec4(position,1.);
}
""".replace("SIDE", str(SIDE))

FRAG = """
#version 330
in vec3 position;
out vec4 surface;
uniform vec3 sun;
void main(){
    vec3 n=normalize(cross(dFdx(position),dFdy(position)));
    float diffuse=dot(n,sun)-dot(normalize(position),sun);
    if (dot(position,position)<=1.0000004) discard;
    surface=vec4(position,clamp(1.+.43*diffuse,.65,1.28));
}
"""


def indices():
    start = np.arange(SIDE*SIDE, dtype="u4").reshape(SIDE, SIDE)[:-1, :-1].reshape(-1, 1)
    return start + np.array([0, 1, SIDE, SIDE, 1, SIDE+1], dtype="u4")


class EarthMesh:
    def __init__(self, ctx):
        self.ctx = ctx
        self.heights = Relief(ctx, metres=True)
        self.active = bool(self.heights.textures)
        self.serial = 0
        self.origin = self.zoom_link = None
        self.anchors = None
        self.frame = None
        self.fbo = self.surface = self.depth = self.prog = self.ibo = self.vao = None
        self.compare = os.environ.get("ETS_EARTH_MESH_COMPARE") == "1"
        if self.active:
            try:
                from .gpu import GLOBE_COORDS
                vertex = self.vertex = VERT.replace("// GEOGRAPHY", GLOBE_COORDS)
                self.prog = ctx.program(vertex_shader=vertex, fragment_shader=FRAG)
                self.ibo = ctx.buffer(indices().tobytes())
                self.vao = ctx.vertex_array(self.prog, [], index_buffer=self.ibo)
            except Exception as exc:
                LOG.warning("Earth mesh disabled: %s", exc)
                self.release()

    def drop_frame(self):
        self.frame = None
        for obj in (self.fbo, self.depth, self.surface):
            if obj is not None:
                obj.release()
        self.fbo = self.depth = self.surface = None

    def release(self):
        self.active = False
        self.drop_frame()
        self.heights.release()
        if self.anchors is not None:
            self.anchors.release()
            self.anchors = None
        for obj in (self.vao, self.ibo, self.prog):
            if obj is not None:
                obj.release()
        self.vao = self.ibo = self.prog = None

    def draw(self, renderer, snap, size):
        if self.frame == (snap, size) and self.heights.pending is None and not self.compare:
            return
        self.frame = None
        if not self.active or self.compare or not snap.site or size[0]*size[1] > MAX_PIXELS:
            return
        try:
            self.resolve(renderer, snap, size)
            self.serial += 1
            self.frame = (snap, size)
        except Exception as exc:
            LOG.warning("Earth mesh fallback: %s", exc)
            self.release()

    def resolve(self, renderer, snap, size):
        ctx, p = self.ctx, self.prog
        if self.fbo is None or self.fbo.size != size:
            self.drop_frame()
            self.surface = ctx.texture(size, 4, dtype="f4")
            self.surface.filter = (moderngl.NEAREST, moderngl.NEAREST)
            self.depth = ctx.depth_renderbuffer(size)
            self.fbo = ctx.framebuffer([self.surface], self.depth)
        self.fbo.use()
        ctx.viewport = (0, 0, *size)
        ctx.disable(moderngl.CULL_FACE | moderngl.BLEND)
        ctx.enable(moderngl.DEPTH_TEST)
        ctx.depth_func = "<"
        self.fbo.clear(0, 0, 0, 0, depth=1)
        self.heights.bind(p, snap)
        # Recentring a 321-square grid changes its interpolated heights. During
        # wheel zoom keep the same triangles until the camera exits the inner patch.
        target = unit_of_latlon(snap.pitch_deg, snap.yaw_deg)
        if (self.origin is None or self.zoom_link != snap
                or np.linalg.norm(self.origin[0] - target) > .012):
            self.origin = target, basis(snap)[0]
        centre, east = self.origin
        north = np.cross(centre, east)
        sun = centre + north - east
        for key, value in (("centre", centre), ("east", east), ("north", north),
                           ("sun", sun / np.linalg.norm(sun))):
            p[key].value = tuple(value)
        p["mvp"].write(mvp_matrix(snap, size[0]/size[1]).T.astype("f4").tobytes())
        p["strength"].value = 1.5 * snap.lift
        renderer.id_tex.use(0)
        renderer.info_tex.use(2)
        coast = renderer.cmask_idx_tex
        (coast if coast is not None else renderer._cmask_dummy_idx).use(5)
        p["masked"].value = int(coast is not None)
        for key, value in (("ids", 0), ("info", 2), ("coast", 5), ("world", 7), ("mid", 8), ("fine", 9)):
            p[key].value = value
        self.vao.render(moderngl.TRIANGLES)

    def bind(self, p, snap, size):
        valid = self.frame == (snap, size)
        p["u_mesh"].value = int(valid)
        p["u_surface"].value = 10
        if valid:
            self.surface.use(10)
        return valid
