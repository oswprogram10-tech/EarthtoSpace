"""Draw the reference figure only. Borders and clicks consume the same integer attachment."""

import math

import moderngl as gl
import numpy as np

from game.renderer.asteroids.render import Renderer, SCREEN
from game.renderer.globe.camera import view_matrix


FRAGMENT = """#version 330
in vec2 uv;
uniform usampler2DArray grid;
uniform sampler2D candidates;
uniform sampler2D authalic;
uniform int region;
uniform vec3 axes;
uniform mat3 eye;
uniform vec3 camera;
uniform vec3 twists[6];
uniform vec2 span;
uniform float count;
uniform uint selected;
layout(location=0) out vec4 color;
layout(location=1) out uvec2 identity;
const float PI = 3.141592653589793;
void twist(inout vec3 v,int axis,float a){
    int j=(axis+1)%3,k=(axis+2)%3;
    vec2 p=vec2(v[j],v[k]);
    v[j]=cos(a)*p.x-sin(a)*p.y;
    v[k]=sin(a)*p.x+cos(a)*p.y;
}
// Inverse maps of the approved partitions, in their original seed frames.
vec3 parameter(vec3 p) {
    if(region==1){ // Galilean moons, game YZX
        float scale=sqrt(count/40115.);
        vec3 f=scale*vec3(-41.,247.,97.);
        return normalize(p+.00101/scale*sin(vec3(dot(f,p),dot(f,p.yzx),dot(f,p.zxy))));
    }
    if(region==2){ // Saturn, game YZX
        vec3 v=normalize(p/axes);
        for(int j=5;j>=0;j--){
            int k=int(twists[j].x);
            twist(v,k,-twists[j].y*sin(v[k]*twists[j].z));
        }
        return v;
    }
    vec3 v=p.zxy; // Kuiper, source XYZ
    if(region==4){ // Haumea only
        v=normalize(v/axes.zxy);
        vec2 q=vec2(fract(atan(v.y,v.x)/(2.*PI)+1.),(v.z+1.)*.5);
        vec2 a=textureLod(authalic,(q*vec2(1024,2048)+.5)/vec2(1025,2049),0.).rg;
        v=vec3(sqrt(max(0.,1.-a.y*a.y))*vec2(cos(a.x),sin(a.x)),a.y);
    }
    float stepSize=sqrt(4.*PI/count);
    for(int k=2;k>=0;k--)
        twist(v,k,-.072*stepSize*sin(3.35*v[k]/stepSize+.83*float(k)+1.9));
    return v;
}
uint nearest(uint id,vec3 q){
    // The containing grid cell seeds a descent over the original dual graph.
    for(int j=0;j<8;j++){
        uint best=id;
        float dist=1e9;
        for(int i=0;i<textureSize(candidates,0).x/32;i++){
            vec4 v=texelFetch(candidates,ivec2(i*32+int(id-1u)%32,int(id-1u)/32),0);
            if(v.w==0.)break;
            vec3 delta=q-v.xyz;
            float r=dot(delta,delta);
            if(r<dist || (r==dist && uint(v.w)<best)){dist=r;best=uint(v.w);}
        }
        if(best==id) break;
        id=best;
    }
    return id;
}
void main(){
    vec3 ray=transpose(eye)*vec3((uv*2.-1.)*span,-1.);
    vec3 d=normalize(ray/axes);
    vec3 o=camera/axes;
    vec3 q=o-dot(o,d)*d;
    float h=1.-dot(q,q);
    if(h<0.)discard;
    vec3 local=q-sqrt(h)*d;
    vec3 p=normalize(local*axes);
    vec3 n=eye*normalize(local/axes);
    float lng=length(p.xz)<1e-7?0.:atan(p.x,p.z);
    vec2 ll=vec2(fract(.5+lng/(2.*PI)),.5-atan(p.y,length(p.xz))/PI);
    ivec3 dims=textureSize(grid,0);
    ivec2 size=ivec2(dims.x*dims.z,dims.y);
    ivec2 xy=clamp(ivec2(ll*vec2(size)),ivec2(0),size-1);
    uint id=texelFetch(grid,ivec3(xy.x%dims.x,xy.y,xy.x/dims.x),0).r;
    if(region!=0) id=nearest(id,parameter(p));
    identity=uvec2(id,region==0?uint(xy.y*size.x+xy.x+1):id);
    float light=max(0.,dot(n,normalize(vec3(-.53,.58,.74))));
    float tone=.84+.16*fract(.618034*float(id));
    vec3 base=mix(vec3(.21,.34,.42),vec3(.73,.88,.9),sqrt(light))*tone;
    if(id==selected)base=mix(base,vec3(1.,.63,.2),.8);
    color=vec4(base,1.);
}
"""


def equal_area_lut(surface):
    """Same trapezoidal conditional longitude CDF as the Kuiper picker."""
    if surface.authalic is None:
        return np.zeros((1, 1, 2), np.float32)
    a, b, c = surface.axes[[2, 0, 1]]
    t = np.linspace(0, 2 * np.pi, 1025)
    z = np.linspace(-1, 1, 2049)[:, None]
    j = np.sqrt((1 - z * z) * ((np.cos(t) / a) ** 2 + (np.sin(t) / b) ** 2) + (z / c) ** 2)
    result = np.zeros((2049, 1025, 2), np.float32)
    cdf = np.cumsum((j[:, 1:] + j[:, :-1]) * np.diff(t) * 0.5, axis=1)
    result[:, 1:, 0] = cdf / cdf[:, -1:] * (2 * np.pi)
    result[:, :, 1] = surface.authalic[:, None]
    return result


def candidates(surface):
    if surface.seeds is None:
        return np.zeros((1, 32, 4), np.float32)
    n = surface.count
    degree = np.diff(surface.ptr)
    block = np.zeros((n, int(degree.max()) + 1, 4), np.float32)
    block[:, 0, :3] = surface.seeds
    block[:, 0, 3] = np.arange(1, n + 1)
    rows = np.repeat(np.arange(n), degree)
    cols = np.arange(len(rows)) - surface.ptr[rows] + 1
    block[rows, cols] = block[surface.neighbors, 0]
    packed = np.zeros(((n + 31) // 32, block.shape[1] * 32, 4), np.float32)
    i = np.arange(n)
    packed.reshape(len(packed), -1, 32, 4)[i // 32, :, i % 32] = block
    return packed


class EllipsoidRenderer(Renderer):
    vertex = SCREEN
    fragment = FRAGMENT

    def bind(self, surface):
        ctx, shader = self.ctx, self.shader
        h, w = surface.grid.shape
        layers = 2 if w > 4096 else 1
        pages = surface.grid.reshape(h, layers, w // layers).transpose(1, 0, 2)
        tex = ctx.texture_array(
            (w // layers, h, layers),
            1,
            np.ascontiguousarray(pages, dtype="u2"),
            dtype="u2",
        )
        tex.filter = gl.NEAREST, gl.NEAREST
        self.mesh = [ctx.vertex_array(shader, []), tex]
        for a in (candidates(surface), equal_area_lut(surface)):
            t = ctx.texture((a.shape[1], a.shape[0]), a.shape[2], a, dtype="f4")
            t.filter = (gl.LINEAR, gl.LINEAR) if a.shape[2] == 2 else (gl.NEAREST, gl.NEAREST)
            t.repeat_x = t.repeat_y = False
            self.mesh.append(t)
        shader["axes"].value = tuple(surface.axes / surface.axes.max())
        shader["region"].value = (
            4
            if surface.authalic is not None
            else {"outer": 0, "jovian": 1, "saturn": 2, "kuiper": 3}[surface.region]
        )
        shader["count"].value = float(surface.count)
        if surface.twists is not None:
            shader["twists"].write(surface.twists.astype("f4").tobytes())
        self.surface = surface
        self.valid = False

    def draw(self, snap, aspect, selected):
        m = view_matrix(snap)[:3, :3]
        t = math.tan(math.radians(snap.fov_deg) * 0.5)
        self.shader["eye"].write(m.T.astype("f4").tobytes())
        self.shader["span"].value = (t * aspect, t)
        self.shader["camera"].value = tuple(m[2] * (1 + snap.distance))
        self.shader["selected"].value = int(selected)
        for i, name in enumerate(("grid", "candidates", "authalic")):
            self.mesh[i + 1].use(i)
            self.shader[name].value = i
        self.mesh[0].render(vertices=3)
