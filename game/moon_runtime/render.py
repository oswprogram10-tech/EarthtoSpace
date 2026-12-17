"""A body-local specialization. Reuses the host ray, ID encoding, edge and pick paths."""

from time import perf_counter

import moderngl as gl
import numpy as np
from game.renderer.globe.gpu import (
    FRAGMENT_SHADER,
    TEX_W,
    VERTEX_SHADER,
    GlobeRenderer,
    rows_for,
)
from game.themes.style import LodRules, MapStyle

STYLE = MapStyle(
    theme_id="moon.local",
    display_name="달 고도",
    background=(0.025, 0.043, 0.066, 1),
    selection=(1.0, 0.55, 0.04, 1),
    hover=(0.68, 1.0, 0.95, 0.85),
    province_border=(0.06, 0.11, 0.15, 0.61),
    province_border_px=1.15,
    lod=LodRules(enter=(2.0, 1.32, 0.05)),
)

TERRAIN = """
uniform sampler2D u_lola;
uniform sampler2D u_local;
uniform vec4 u_crop;
uniform vec2 u_cap;
uniform int u_near;
uniform vec3 u_lm;
uniform float u_lm_scale;
vec3 relief(sampler2D dem, vec2 uv, vec2 step_m, bool local) {
    vec2 px = 1.0/vec2(textureSize(dem,0));
    float z=textureLod(dem,uv,0.0).r;
    float dx=textureLod(dem,uv+vec2(px.x,0),0.0).r-textureLod(dem,uv-vec2(px.x,0),0.0).r;
    float dy=textureLod(dem,uv+vec2(0,px.y),0.0).r-textureLod(dem,uv-vec2(0,px.y),0.0).r;
    vec2 slope=vec2(dx,dy)/(2.0*step_m);
    if (!local) {
        float cap=max(0.,1.-min(uv.y,1.-uv.y)*2./px.y);
        z=mix(z,uv.y<.5?u_cap.x:u_cap.y,cap);
        slope*=1.-cap;
    }
    float t=clamp(local ? (z+70.)/60. : (z+8500.)/18000.,0.,1.);
    vec3 base=mix(vec3(.19,.29,.42),vec3(.66,.74,.77),min(t*2.,1.));
    base=mix(base,vec3(1.,.90,.73),max(t*2.-1.,0.));
    return base*clamp(.98+dot(slope,vec2(.8,.6))*(local?3.8:4.5),.29,1.55);
}
"""
SHADE = """
    vec2 lunar_uv=tc/vec2(u_map_size);
    vec2 post=(vec2(lon,lat)-u_crop.xy)/u_crop.zw;
    if (u_near!=0 && all(greaterThanEqual(post,vec2(0.))) && all(lessThanEqual(post,vec2(800.)))) {
        col.rgb*=relief(u_local,(post+.5)/801.,vec2(2.),true);
    } else {
        col.rgb*=relief(u_lola,lunar_uv,3790.4188*vec2(max(.08,cos(radians(lat))),1.),false);
    }
"""

EDGES = """
// 3x3 quadratic coverage of the two leading local labels. Draw a sub-texel
// stroke over the authoritative categorical grid (never interpolate the IDs).
float lunar_border(vec2 tc,vec2 tpp) {
    ivec4 labels=ivec4(-1);
    vec4 weights=vec4(0.);
    vec2 f=fract(tc)-.5;
    vec2 left=.5*(.5-f)*(.5-f), right=.5*(.5+f)*(.5+f), mid=.75-f*f;
    for(int y=-1;y<=1;y++) {
        float wy=y<0?left.y:(y>0?right.y:mid.y);
        for(int x=-1;x<=1;x++) {
            float wx=x<0?left.x:(x>0?right.x:mid.x);
            int key=id_at(tc+vec2(x,y));
            for(int i=0;i<4;i++) {
                if(labels[i]<0 || labels[i]==key) {
                    labels[i]=key;weights[i]+=wx*wy;break;
                }
            }
        }
    }
    float a=0.,b=0.;
    for(int i=0;i<4;i++) {
        b=max(b,min(a,weights[i]));a=max(a,weights[i]);
    }
    float width=clamp(min(tpp.x,tpp.y)*1.25,.045,.62);
    return 1.-smoothstep(width*.35,width*1.4,a-b);
}
"""
MARKER = """
    float separation=length(n-u_lm)/max(u_lm_scale,1e-9);
    if (hit && separation<10.) {
        if (separation<3. || abs(separation-7.)<1.3) f_color.rgb=vec3(1.,.71,.28);
        else if (separation<4. || separation>4.8) f_color.rgb=vec3(.06,.11,.16);
    }
"""


class MoonRenderer(GlobeRenderer):
    def __init__(self, ctx, surface):
        super().__init__(ctx)
        self.surface = surface
        self.borders = True
        self.patch_tex = None
        # Derive a private program without mutating the host shader, class or theme.
        anchor = "    if (i0.z == 1.0 || cmw)"
        if FRAGMENT_SHADER.count(anchor) != 1:
            raise RuntimeError("Moon shader host contract changed")
        frag = FRAGMENT_SHADER.replace("void main() {", TERRAIN + "\nvoid main() {").replace(
            anchor, SHADE + anchor
        )
        old = "else if (u_show_province == 1 && edge_within(tc, tpp, u_widths.z * 0.5, d0, i0, 1) >= 1) col = mix(col, u_province, u_province.a);"
        if old not in frag:
            raise RuntimeError("Moon edge shader host contract changed")
        frag = frag.replace(
            old,
            "else if (u_show_province == 1) col = mix(col, u_province, u_province.a*lunar_border(tc,tpp));",
        )
        frag = frag.replace("void main() {", EDGES + "\nvoid main() {")
        frag = frag.replace("u_selection.rgb, 0.35", "u_selection.rgb, u_near==1?.065:.35")
        frag = frag.rsplit("}", 1)[0] + MARKER + "}"
        self.vao.release()
        self.prog.release()
        self.prog = ctx.program(vertex_shader=VERTEX_SHADER, fragment_shader=frag)
        self.vao = ctx.vertex_array(self.prog, [])
        from game.renderer.globe.camera import unit_of_latlon

        self.prog["u_lm"].value = tuple(unit_of_latlon(surface.marker["lat"], surface.marker["lon"]))
        self.lola_tex = self._height(surface.lola, 0.5, True)
        p = surface.terrain["patch"]
        self.prog["u_crop"].value = tuple(p["firstCenterLonLat_deg"] + p["stepLonLat_deg"])
        self.prog["u_cap"].value = tuple(float(z.mean()) * 0.5 for z in (surface.lola[0], surface.lola[-1]))

    def _height(self, src, scale, wrap):
        # GPU visualisation only. Keep the CPU samples in their original integer encoding.
        data = (src.astype(np.float32) * scale).astype(np.float16)
        t = self.ctx.texture(src.shape[::-1], 1, data, dtype="f2")
        t.filter = (gl.LINEAR, gl.LINEAR)
        t.repeat_x = wrap
        t.repeat_y = False
        return t

    def set_geo(self, geo, dense_map):
        start = perf_counter()
        for t in (self.id_tex, self.info_tex, self.color_tex):
            if t is not None:
                t.release()
        self.id_tex = self.ctx.texture(dense_map.shape[::-1], 1, dense_map, dtype="i2")
        self.id_tex.filter = (gl.NEAREST, gl.NEAREST)
        size = (TEX_W, rows_for(geo.n_provinces))
        self.color_tex = self.ctx.texture(size, 4, dtype="f4")
        self.info_tex = self.ctx.texture(size, 4, dtype="f4")
        self.geo = geo
        self._color_key = self._info_key = b""
        self.upload_ms = (perf_counter() - start) * 1000

    def _bind_map(self, mode):
        super()._bind_map(mode)
        # Earth #5 reserves units 4–6 for overlay and coast masks.
        self.lola_tex.use(7)
        (self.patch_tex or self.lola_tex).use(8)
        self.prog["u_lola"].value = 7
        self.prog["u_local"].value = 8

    def render(self, fbo, viewport, snapshot, style, lod_level, **kwargs):
        self.prog["u_lm_scale"].value = float(
            2 * np.tan(np.radians(snapshot.fov_deg) * 0.5) * snapshot.distance / viewport[3]
        )
        near = snapshot.distance < 0.035
        if near and self.patch_tex is None:
            p = self.surface.terrain["patch"]
            if (
                abs(snapshot.pitch_deg - p["firstCenterLonLat_deg"][1]) < 3
                and abs(snapshot.yaw_deg - p["firstCenterLonLat_deg"][0]) < 3
            ):
                self.patch_tex = self._height(self.surface.nac, 0.01, False)
        self.prog["u_near"].value = int(near and self.patch_tex is not None)
        return super().render(fbo, viewport, snapshot, style, lod_level if self.borders else 0, **kwargs)

    def release(self):
        for tex in (self.lola_tex, self.patch_tex):
            if tex is not None:
                tex.release()
        super().release()


def state_arrays(n):
    # Red component used only as local selection mask. No simulation region links.
    table = np.zeros((n, 4), np.float32)
    table[:, 0] = np.arange(n)
    return np.ones((n, 4), np.float32), table
