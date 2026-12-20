"""Delayed GPU feedback for stationary pointer and geographic annotations.

Never block paint waiting for a just-issued read. One in-flight buffer per stream.
"""
import numpy as np
import ctypes
from PySide6.QtGui import QOpenGLContext

from .camera import unit_of_latlon


class Fence:
    """GL 3.2 core sync objects. Qt does not expose these three functions directly."""
    def __init__(self):
        ctx = QOpenGLContext.currentContext()
        call = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
        ptr, enum = ctypes.c_void_p, ctypes.c_uint

        def load(name, *signature):
            address = ctx.getProcAddress(name)
            if not address:
                raise RuntimeError(f"Missing GL entry {name}")
            return call(*signature)(int(address))

        self.create = load(b"glFenceSync", ptr, enum, enum)
        self.poll = load(b"glClientWaitSync", enum, ptr, enum, ctypes.c_uint64)
        self.delete = load(b"glDeleteSync", None, ptr)
        self.handle = None

    def insert(self):
        self.handle = self.create(0x9117, 0)  # GL_SYNC_GPU_COMMANDS_COMPLETE
        if not self.handle:
            raise RuntimeError("Cannot fence globe feedback")

    def ready(self):
        status = self.poll(self.handle, 1, 0)  # FLUSH_COMMANDS_BIT, zero timeout
        if status == 0x911B:  # TIMEOUT_EXPIRED
            return False
        self.clear()
        if status not in (0x911A, 0x911C):  # ALREADY_SIGNALED, CONDITION_SATISFIED
            raise RuntimeError("Globe feedback fence failed")
        return True

    def clear(self):
        if self.handle:
            self.delete(self.handle)
            self.handle = None


class Feedback:
    def __init__(self, ctx, count):
        self.buffer = ctx.buffer(reserve=count*16)
        self.query = Fence()
        self.key = None

    def queue(self, fbo, key):
        assert self.key is None
        fbo.read_into(self.buffer, components=4, dtype="f4")
        self.query.insert()
        self.key = key

    def take(self, expected):
        if self.key is None or not self.query.ready():
            return None
        key, self.key = self.key, None
        if key == expected:
            return np.frombuffer(self.buffer.read(), "f4").reshape(-1, 4)
        return None

    def release(self):
        self.query.clear()
        self.buffer.release()


# The same functions that generate mesh vertices are used here. Invert the
# monotone tangent grid, intersect the anchor direction with its actual triangle,
# then compare to the foremost resolved surface to reject hidden labels.
PROJECT = """
uniform sampler2D anchors;
uniform sampler2D front;
uniform vec3 eye;
out vec4 result;
void main() {
    result=vec4(0.);
    vec3 dir=texelFetch(anchors,ivec2(int(gl_FragCoord.x),0),0).xyz;
    float facing=dot(dir,centre);
    if (facing < .97) return;
    vec2 xy=vec2(dot(dir,east),dot(dir,north))/facing;
    float radius=1.;
    if (max(abs(xy.x),abs(xy.y))<.09) {
        vec2 t=xy/.09;
        for(int k=0;k<6;++k)
            t -= (t*(.042+.048*t*t)-xy)/(.042+.144*t*t);
        vec2 cell=(t+1.)*float(SIDE-1)*.5;
        vec2 base=clamp(floor(cell),vec2(0.),vec2(SIDE-2));
        vec3 b=vertex_at(base+vec2(1.,0.));
        vec3 c=vertex_at(base+vec2(0.,1.));
        vec2 uv=cell-base;
        vec3 a=vertex_at(base+vec2(uv.x+uv.y>1.?1.:0.));
        vec3 plane=cross(b-a,c-a);
        radius=max(1.,dot(plane,a)/dot(plane,dir));
    }
    vec3 point=radius*dir;
    vec4 clip=mvp*vec4(point,1.);
    if (clip.w<=0. || any(greaterThanEqual(abs(clip.xy),vec2(clip.w)))) return;
    vec2 ndc=clip.xy/clip.w;
    ivec2 size=textureSize(front,0);
    vec4 visible=texelFetch(front,ivec2((.5+.5*ndc)*vec2(size)),0);
    float tolerance=2.*clip.w/float(size.y);
    if (visible.w>0. && distance(eye,visible.xyz)+tolerance<distance(eye,point)) return;
    if (visible.w==0. && radius>1.+tolerance) return;
    result=vec4(ndc,1.,radius);
}
"""


class AnchorBatch:
    LIMIT = 256

    def __init__(self, ctx, vertex, fullscreen, side):
        self.ctx = ctx
        src = vertex.split("// DRAW_GRID")[0].replace("out vec3 position;", "")
        self.program = ctx.program(vertex_shader=fullscreen,
                                   fragment_shader=src+PROJECT.replace("SIDE", str(side)))
        self.vao = ctx.vertex_array(self.program, [])
        self.input = ctx.texture((self.LIMIT, 1), 3, dtype="f4")
        self.target = ctx.simple_framebuffer((self.LIMIT, 1), components=4, dtype="f4")
        self.stream = Feedback(ctx, self.LIMIT)
        self.key = self.values = None

    def update(self, mesh, lat, lon):
        from .camera import eye_position

        data = unit_of_latlon(lat, lon).astype("f4")
        key = mesh.serial, data.tobytes()
        if self.key == key:
            return self.values
        values = self.stream.take(key)
        if values is not None:
            self.key, self.values = key, values[:len(lat)]
            return self.values
        if self.stream.key is None:
            p = self.program
            for name in ("centre", "east", "north", "strength", "masked", "ids", "info", "coast",
                         "world", "mid", "fine", "u_r1_center", "u_r1_origin", "u_r1", "mvp"):
                p[name].value = mesh.prog[name].value
            for unit, level in enumerate((4, 2, 1), 7):
                if level in mesh.heights.textures:
                    mesh.heights.textures[level].use(unit)
            p["eye"].value = tuple(eye_position(mesh.frame[0]))
            p["front"].value = 10
            p["anchors"].value = 11
            self.input.write(data, viewport=(0, 0, len(data), 1))
            self.input.use(11)
            self.target.use()
            self.ctx.viewport = (0, 0, len(data), 1)
            self.vao.render(vertices=3)
            self.stream.queue(self.target, key)
        return None

    def release(self):
        for obj in (self.stream, self.vao, self.input, self.target, self.program):
            obj.release()
