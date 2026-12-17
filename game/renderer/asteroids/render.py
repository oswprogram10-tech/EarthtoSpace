"""ModernGL 3.3, indexed geometry. The visible triangle drives both color and selection."""

import numpy as np
import moderngl as gl
from game.renderer.globe.camera import mvp_matrix, view_matrix

VERT = """#version 330
uniform mat4 clip;
uniform mat3 eye;
in vec3 position;
in vec3 normal;
out vec3 N;
void main(){
    gl_Position=clip*vec4(position,1.);
    N=eye*normal;
}"""
FRAG = """#version 330
uniform usampler2D labels;
uniform uint selected;
in vec3 N;
layout(location=0) out vec4 color;
layout(location=1) out uvec2 identity;
void main(){
    int i=gl_PrimitiveID;
    uint id=texelFetch(labels,ivec2(i%1024,i/1024),0).r;
    identity=uvec2(id,uint(i+1));
    vec3 n=normalize(N);
    float diff=max(0.,dot(n,normalize(vec3(-.65,.54,.52))));
    float rim=pow(1.-clamp(n.z,0.,1.),3.);
    float tone=.87+.085*fract(float(id)*.618034);
    vec3 rock=vec3(.13,.16,.21)+vec3(.79,.77,.73)*sqrt(diff)*tone+rim*vec3(.04,.08,.11);
    if(selected==id) rock=mix(rock,vec3(1.,.64,.22)*(.55+.45*diff),.47);
    color=vec4(rock,1.);
}"""
SCREEN = """#version 330
out vec2 uv;
void main(){
    uv=vec2((gl_VertexID<<1)&2,gl_VertexID&2);
    gl_Position=vec4(uv*2.-1.,0.,1.);
}"""
POST = """#version 330
uniform sampler2D image;
uniform usampler2D ids;
uniform bool borders;
uniform uint selected;
in vec2 uv;
out vec4 outColor;
uint province(ivec2 p){
    return texelFetch(ids,clamp(p,ivec2(0),textureSize(ids,0)-1),0).r;
}
void main(){
    ivec2 p=ivec2(uv*vec2(textureSize(ids,0)));
    uint a=province(p);
    if(a==0u){
        outColor=vec4(mix(vec3(.024,.044,.075),vec3(.10,.17,.22),max(0.,1.-1.65*length(uv-.5))),1.);
        return;
    }
    vec3 c=texture(image,uv).rgb;
    if(borders){
        uint b=province(p+ivec2(1,0)),d=province(p+ivec2(0,1));
        if((b!=a&&b!=0u)||(d!=a&&d!=0u)){
            bool activeLine=selected>0u&&(a==selected||b==selected||d==selected);
            c=activeLine?vec3(1.,.82,.39):mix(c,vec3(.10,.28,.31),.75);
        }
    }
    outColor=vec4(c,1.);
}"""


class Renderer:
    vertex = VERT
    fragment = FRAG

    def __init__(self, ctx):
        self.ctx = ctx
        self.shader = ctx.program(vertex_shader=self.vertex, fragment_shader=self.fragment)
        self.post = ctx.program(vertex_shader=SCREEN, fragment_shader=POST)
        self.screen = ctx.vertex_array(self.post, [])
        self.mesh = []
        self.targets = []
        self.size = None
        self.surface = None

    def bind(self, surface):
        v = surface.vertices_km
        f = surface.triangles
        # Native XYZ -> GlobeViewport world YZX. A single scalar preserves physical ratios.
        self.world_km = float(np.max(np.linalg.norm(v, axis=1)))
        xyz = np.ascontiguousarray(v[:, [1, 2, 0]] / self.world_km)
        # Bound temporary storage on dense meshes (Phobos has over 3M faces).
        n = np.zeros_like(xyz)
        for start in range(0, len(f), 65536):
            block = f[start : start + 65536]
            a, b, c = xyz[block].transpose(1, 0, 2)
            ns = np.cross(b - a, c - a)
            for j in range(3):
                np.add.at(n, block[:, j], ns)
        n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-16)
        packed = np.ascontiguousarray(np.column_stack((xyz, n)), dtype="f4")
        labels = np.zeros(((len(f) + 1023) // 1024, 1024), np.uint16)
        labels.flat[: len(f)] = surface.face_province_index
        for obj in self.mesh:
            obj.release()
        self.mesh = []
        vb = self.ctx.buffer(packed)
        ib = self.ctx.buffer(np.ascontiguousarray(f, dtype="u4"))
        self.vao = self.ctx.vertex_array(self.shader, [(vb, "3f 3f", "position", "normal")], ib)
        self.labels = self.ctx.texture((1024, len(labels)), 1, labels, dtype="u2")
        self.labels.filter = gl.NEAREST, gl.NEAREST
        self.mesh = [self.vao, ib, vb, self.labels]
        self.mesh_bytes = packed.nbytes + f.nbytes + labels.nbytes
        self.surface = surface
        self.valid = False

    def render(self, target, snap, selected=0, borders=True, moving=False):
        W, H = target.size
        self.full = (W, H)
        size = (max(1, W // 2), max(1, H // 2)) if moving else self.full
        ctx = self.ctx
        if self.size != size:
            for obj in self.targets:
                obj.release()
            self.color = ctx.texture(size, 4)
            self.face = ctx.texture(size, 2, dtype="u4")
            self.face.filter = gl.NEAREST, gl.NEAREST
            self.depth = ctx.depth_renderbuffer(size)
            self.fbo = ctx.framebuffer([self.color, self.face], self.depth)
            self.targets = [self.fbo, self.depth, self.face, self.color]
            self.size = size
        self.fbo.use()
        ctx.viewport = (0, 0, *size)
        ctx.enable_only(gl.DEPTH_TEST | gl.CULL_FACE)
        ctx.front_face = "ccw"
        ctx.cull_face = "back"
        self.fbo.clear(0, 0, 0, 0, depth=1)
        self.draw(snap, W / H, selected)
        target.use()
        ctx.viewport = (0, 0, W, H)
        ctx.enable_only(0)
        self.color.use(0)
        self.face.use(1)
        self.post["image"] = 0
        self.post["ids"] = 1
        self.post["borders"] = bool(borders)
        self.post["selected"] = int(selected)
        self.screen.render(vertices=3)
        self.valid = not moving

    def draw(self, snap, aspect, selected):
        self.shader["clip"].write(mvp_matrix(snap, aspect).T.astype("f4").tobytes())
        self.shader["eye"].write(view_matrix(snap)[:3, :3].T.astype("f4").tobytes())
        self.labels.use(0)
        self.shader["labels"] = 0
        self.shader["selected"] = int(selected)
        self.vao.render()

    def pick(self, x, y):
        """Device pixels from top left. Never return a stale moving frame."""
        if not self.valid:
            return None
        w, h = self.size
        if not (0 <= x < w and 0 <= y < h):
            return None
        data = self.fbo.read(viewport=(int(x), h - 1 - int(y), 1, 1), attachment=1, components=2, dtype="u4")
        # Separate 32-bit channels preserve face and province IDs without bit truncation.
        index, sample = map(int, np.frombuffer(data, dtype=np.uint32))
        if index == 0:
            return None
        hit = self.surface.hit(sample - 1)
        if hit["index"] != index:
            raise RuntimeError("pick buffer mismatch")
        return hit

    def close(self):
        for obj in self.mesh + self.targets + [self.screen, self.post, self.shader]:
            obj.release()
        self.mesh = []
        self.targets = []
