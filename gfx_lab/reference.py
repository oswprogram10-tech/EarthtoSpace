"""Qt-independent ModernGL 3.3 pass. No tick, scenario, save or simulation state."""

import math
import os
from dataclasses import dataclass, field
from pathlib import Path

import moderngl as gl
import numpy as np
from PIL import Image

from game.geo.schema import dense_id_map, latlon_of_pixel, load_geo
from game.renderer.globe.camera import (
    CameraSnapshot,
    basis,
    eye_position,
    latlon_at_ndc,
    mvp_matrix,
    wrap_deg,
)

from . import orbits
from .themes import get_theme, lens_table

HERE = Path(__file__).resolve().parent
GEO = HERE.parent / "assets/maps/earth"
ASSETS = Path(os.environ.get("GFX_ASSETS", HERE.parent / "gfx_assets"))
QUALITY = (1024, 2048, 4096)
SCREEN = """#version 330
out vec2 st;
void main(){
    st=vec2((gl_VertexID<<1)&2,gl_VertexID&2);
    gl_Position=vec4(st*2.-1.,0.,1.);
}"""


@dataclass
class View:
    body: str = "earth"
    yaw: float = 43.0
    pitch: float = 27.0
    distance: float = 2.08
    era: int = 4
    pin: str = "auto"
    lens: int = 0
    quality: int = 1
    lod: int = -1
    clouds: bool = True
    exaggeration: float = 7.0
    light: float = 8.0
    stress: bool = False
    labels: bool = True
    marks: dict = field(default_factory=dict)
    poses: dict = field(default_factory=dict)

    def snap(self):
        return CameraSnapshot(self.yaw, self.pitch, self.distance, 45.0)

    def focus(self, body):
        if self.body != body:
            self.poses[self.body] = self.yaw, self.pitch
            self.body = body
            self.yaw, self.pitch = self.poses.get(body, (16.0, 22.0))

    def zoom(self, distance, cursor=(0.0, 0.0), aspect=1.0):
        target = (
            latlon_at_ndc(self.snap(), *cursor, aspect) if self.distance < 6 else None
        )
        self.distance = np.clip(distance, 0.04, orbits.OVERVIEW).item()
        if target is None:
            return
        for _ in range(10):
            now = latlon_at_ndc(self.snap(), *cursor, aspect)
            if now is None:
                return
            la, lo = target[0] - now[0], wrap_deg(target[1] - now[1])
            self.pitch = max(-89.9, min(89.9, self.pitch + la))
            self.yaw = wrap_deg(self.yaw + lo)
            if abs(la) + abs(lo) < 0.00001:
                break


def level(radius, previous, quality):
    # Hysteresis on projected radius, independent of the camera's unit.
    if radius > (156 if previous == 0 else 190):
        return 0 if quality else 1
    if radius > (27 if previous in (0, 1) else 35):
        return 1
    return 2


def patch_grid(count):
    a = np.linspace(-1.0, 1.0, count + 1, dtype="f4")
    v = np.zeros((len(a), len(a), 8), "f4")
    v[:, :, 0], v[:, :, 1] = np.meshgrid(a, a)
    i = np.arange(len(a) ** 2, dtype="u4").reshape(v.shape[:2])[:-1, :-1, None]
    return v, i + np.array([0, 1, count + 1, 1, count + 2, count + 1], "u4")


class Scene:
    """01–06 renderer and common framebuffer / picking implementation."""

    folder = HERE / "reference"
    extended = False

    def shader(self, name):
        return (self.folder / name).read_text()

    def __init__(self, ctx, root=ASSETS, shared=None):
        self.ctx, self.root = ctx, Path(root)
        self.keep, self.meshes, self.maps, self.levels = [], {}, {}, {}
        self.issues, self.target, self.buffers = set(), None, []
        if shared is not None:
            if shared.ctx is not ctx or shared.root != self.root:
                raise ValueError("comparison must use the same context and source")
            self.geo, self.dense, self.heights = (
                shared.geo,
                shared.dense,
                shared.heights,
            )
        else:
            self.geo, uid = load_geo(GEO)
            # Only dense indices are compacted. Preserve the official UID table.
            dtype = "i2" if self.geo.n_provinces <= 32768 else "i4"
            self.dense = np.empty(uid.shape, dtype)
            for y in range(0, len(uid), 64):
                self.dense[y : y + 64] = dense_id_map(uid[y : y + 64], self.geo)
            del uid
            with Image.open(self.root / "earth/height.png") as im:
                self.heights = np.array(im, dtype="u2").view("i2")
                np.bitwise_xor(self.heights, np.int16(-32768), out=self.heights)
            if self.heights.shape != (2048, 4096):
                raise ValueError("Expected 4096 x 2048 height.png")
            self.dense.flags.writeable = self.heights.flags.writeable = False
        self.prog = self.own(
            ctx.program(
                vertex_shader=self.shader("surface.vert"),
                fragment_shader=self.shader("surface.frag"),
            )
        )
        self.bg = self.own(
            ctx.program(
                vertex_shader=SCREEN,
                fragment_shader=(HERE / "background.frag").read_text(),
            )
        )
        self.sky = self.own(ctx.vertex_array(self.bg, []))
        self.lines = self.own(
            ctx.program(
                vertex_shader="""#version 330
            in vec2 p;void main(){gl_Position=vec4(p,0.,1.);}""",
                fragment_shader="""#version 330
            layout(location=0) out vec4 c;layout(location=1) out vec4 hit;
            void main(){ c=vec4(.16,.25,.34,1.);hit=vec4(0.);}""",
            )
        )
        self.rails = self.own(ctx.buffer(reserve=128 * 1024))
        self.paths = self.own(ctx.vertex_array(self.lines, [(self.rails, "2f", "p")]))
        self.ids = (
            shared.ids
            if shared is not None
            else self.own(ctx.texture((4096, 2048), 1, self.dense, dtype=dtype))
        )
        self.table = self.own(
            ctx.texture((1024, math.ceil(self.geo.n_provinces / 1024)), 4, dtype="f4")
        )
        for unit, name in enumerate(
            ("ids", "states", "surface", "relief", "dem", "albedo", "localDem")
        ):
            self.prog[name].value = unit
        self.local = None
        self.earth, self.quality, self.lens = [], None, None
        self.stations = self.own(
            ctx.program(
                vertex_shader="""#version 330
            in vec3 p; uniform float aspect;
            void main(){
                float i=float(gl_InstanceID), a=i*2.399963;
                float r=.16+.78*sqrt(i/512.);
                vec2 center=vec2(cos(a)*r,sin(a)*r);
                gl_Position=vec4(center+p.xy*vec2(.022/aspect,.022),0.,1.);
            }""",
                fragment_shader="""#version 330
            layout(location=0) out vec4 c;layout(location=1) out vec4 hit;
            void main(){c=vec4(.59,.76,.89,1.);hit=vec4(0.);}""",
            )
        )

    def own(self, obj):
        self.keep.append(obj)
        return obj

    def unbind_target(self):
        # ModernGL restores the last bound object after FBO creation.
        # Do not let it restore a deleted name after a resize or scene swap.
        if self.target is not None and self.ctx.fbo is self.target:
            self.ctx.detect_framebuffer(0).use()

    def resize(self, size):
        if self.target and self.target.size == size:
            return
        self.unbind_target()
        for b in self.buffers[::-1]:
            b.release()
        self.buffers = [
            self.ctx.texture(size, 4),
            self.ctx.texture(size, 4),
            self.ctx.depth_renderbuffer(size),
        ]
        self.target = self.ctx.framebuffer(self.buffers[:2], self.buffers[2])
        self.buffers.append(self.target)

    def texture(self, im, width):
        if im.width > width:
            if im.mode == "RGBA":  # four unrelated fields, no premultiplication
                im = Image.merge(
                    "RGBA",
                    [
                        c.resize((width, width // 2), Image.Resampling.BOX)
                        for c in im.split()
                    ],
                )
            else:
                im = im.resize((width, width // 2), Image.Resampling.BOX)
        t = self.ctx.texture(im.size, len(im.getbands()), im.tobytes(), alignment=1)
        t.repeat_y = False
        t.build_mipmaps()
        return t

    def upload(self, q):
        for t in self.earth:
            t.release()
        w = QUALITY[q]
        self.earth = []
        for name in ("surface", "relief"):
            with Image.open(self.root / f"earth/{name}.png") as im:
                self.earth.append(self.texture(im, w))
        m = Image.fromarray(self.heights.astype("f4") * 0.001).resize(
            (w, w // 2), Image.Resampling.BOX
        )
        dem = self.ctx.texture(m.size, 1, np.asarray(m, "f2").tobytes(), dtype="f2")
        dem.repeat_y = False
        dem.build_mipmaps()
        self.earth.append(dem)
        self.quality = q

    def albedo(self, name, radius):
        width = 256 if radius < 64 else min(2048, QUALITY[self.quality])
        key = name, width
        if key not in self.maps:
            try:
                with Image.open(self.root / f"textures/{name}.jpg") as img:
                    im = img.convert("RGB")
            except OSError:
                if name not in ("earth", "bennu", "phobos", "ceres", "pluto"):
                    self.issues.add(name + " texture")
                im = Image.new(
                    "RGB",
                    (2, 1),
                    (161, 142, 119) if name == "bennu" else (183, 174, 163),
                )
            self.maps[key] = self.own(self.texture(im, width))
        return self.maps[key]

    def mesh(self, name, lod):
        key = name, lod
        if key not in self.meshes:
            if name == "patch":
                v, i = patch_grid((192, 88, 28)[lod])
            else:
                try:
                    with np.load(
                        self.root / f"models/{name}_{lod}.npz", allow_pickle=False
                    ) as data:
                        v, i = data["vertices"], data["indices"]
                    if (
                        v.shape[1:] != (8,)
                        or i.max() >= len(v)
                        or not np.isfinite(v).all()
                    ):
                        raise ValueError("invalid geometry")
                except (OSError, ValueError, KeyError):
                    self.issues.add(f"{name}_{lod}")
                    if name in ("station", "ring"):
                        return None, 0
                    from .models import ellipsoid

                    v, i = ellipsoid(lod)
            vb, ib = (
                self.own(self.ctx.buffer(v.astype("f4").tobytes())),
                self.own(self.ctx.buffer(i.astype("u4").tobytes())),
            )
            fmt = (
                (self.stations, [(vb, "3f 20x", "p")])
                if name == "station"
                else (self.prog, [(vb, "3f 3f 2f", "pos", "normal", "uv")])
            )
            self.meshes[key] = (
                self.own(self.ctx.vertex_array(*fmt, index_buffer=ib)),
                i.size // 3,
            )
        return self.meshes[key]

    def mesh_from_arrays(self, v, i):
        vb = self.own(self.ctx.buffer(v.tobytes()))
        ib = self.own(self.ctx.buffer(i.tobytes()))
        return self.own(
            self.ctx.vertex_array(
                self.prog, [(vb, "3f 3f 2f", "pos", "normal", "uv")], index_buffer=ib
            )
        ), i.size // 3

    def draw(self, name, lod, count=1):
        vao, triangles = self.mesh(name, lod)
        if vao is not None:
            vao.render(instances=count)
            self.calls += 1
            self.triangles += triangles * count

    def prepare(self, view, w, h):
        if view.quality != self.quality:
            self.upload(view.quality)

    def render(self, view, size):
        self.resize(size)
        w, h = size
        self.calls, self.triangles = 1, 1
        self.target.use()
        c = self.ctx
        c.enable_only(0)
        c.viewport = 0, 0, w, h
        self.target.clear()
        self.disks, rails = orbits.layout(view.body, view.distance, w, h, self.extended)
        theme = get_theme(view.era, view.pin)
        self.bg["size"].value = size
        self.bg["glow"].value = (1, 0.6, 0.2) if view.body == "sun" else theme["sky"]
        self.bg["halo"].value = w * 0.5, h * 0.5, self.disks[-1].r
        self.sky.render(vertices=3)
        if rails:
            pts = np.concatenate(
                [np.stack([r.points[:-1], r.points[1:]], axis=1) for r in rails]
            )
            self.rails.write((pts * (2 / w, -2 / h) + (-1, 1)).astype("f4").tobytes())
            self.paths.render(gl.LINES, vertices=pts.size // 2)
            self.calls += 1
        self.prepare(view, w, h)
        if view.lens != self.lens:
            self.table.write(
                np.pad(
                    lens_table(self.geo, view.lens),
                    ((0, self.table.height * 1024 - self.geo.n_provinces), (0, 0)),
                ).tobytes()
            )
            self.lens = view.lens
        for unit, t in enumerate([self.ids, self.table, *self.earth]):
            t.use(unit)
        p = self.prog
        for key in (
            "land",
            "ocean",
            "deep",
            "ink",
            "accent",
            "river",
            "coast",
            "sky",
            "tint",
        ):
            p[key].value = theme[key]
        p["style"].value = "ABCD".index(theme["key"])
        p["lens"].value = view.lens
        p["selected"].value = view.marks.get("earth", (-1,))[0]
        p["border"].value = theme["border_px"]
        p["detail"].value = max(0.0, min(1.0, 1.3 - view.distance))
        p["clouds"].value = float(view.clouds)
        p["exaggeration"].value = view.exaggeration
        p["sun"].value = tuple(eye_position(CameraSnapshot(view.light, 35, 0)))
        c.enable(gl.DEPTH_TEST)
        for disk in self.disks:
            self.body(view, disk, w, h)
        if view.stress:
            c.disable(gl.DEPTH_TEST)
            self.stations["aspect"].value = w / h
            self.draw("station", 2, 512)
        return self.target

    def body(self, view, disk, w, h):
        p = self.prog
        name = disk.name
        main = name == view.body
        lod = level(disk.r, self.levels.get(name), view.quality)
        self.levels[name] = lod
        if main and view.lod >= 0:
            lod = view.lod
        d = math.hypot(1.0, h * orbits.FOCAL / disk.r) - 1.0
        snap = CameraSnapshot(
            *((view.yaw, view.pitch) if main else (16.0, 22.0)), d, 45.0
        )
        proj = mvp_matrix(snap, w / h)
        proj[0] += (disk.x * 2 / w - 1) * proj[3]
        proj[1] += (1 - disk.y * 2 / h) * proj[3]
        p["matrix"].write(proj.T.astype("f4").tobytes())
        p["eye"].value = tuple(eye_position(snap))
        patch = name == "earth" and d < 0.28 and w / h < 3
        p["patchScale"].value = (d * 0.76 * w / h, d * 0.76) if patch else (0.0, 0.0)
        if patch:
            right, up, forward = basis(snap)
            p["frame"].write(np.array([right, up, -forward], "f4").tobytes())
        use_detail = (
            patch
            and 79 < snap.yaw_deg < 91
            and 23 < snap.pitch_deg < 31
            and view.quality > 0
        )
        if use_detail and self.local is None:
            path = self.root / "earth/himalaya.png"
            if path.exists():
                with Image.open(path) as im:
                    z = np.asarray(im, "f4") - 32768
                sy, sx = np.gradient(z)
                sx /= 412
                sy /= 463
                light = (0.65 + 0.53 * sx - 0.55 * sy) / np.sqrt(1 + sx * sx + sy * sy)
                buf = np.stack([z * 0.001, light - 0.65], axis=-1).astype("f2")
                self.local = self.own(
                    self.ctx.texture(im.size, 2, buf.tobytes(), dtype="f2")
                )
                self.local.repeat_x = self.local.repeat_y = False
                self.local.build_mipmaps()
            else:
                self.issues.add("detail tile")
        (self.local or self.earth[2]).use(6)
        p["localOn"].value = int(use_detail and self.local is not None)
        p["mode"].value = 1 if name == "earth" else 3 if name == "sun" else 0
        self.albedo(name, disk.r).use(5)
        shape = name if name in ("bennu", "phobos") else "patch" if patch else "sphere"
        if main:
            self.lod, self.shape = lod, shape
        self.draw(shape, lod)
        if name == "saturn":
            p["mode"].value = 2
            self.draw("ring", 1)

    def sample(self, x, y):
        # Read exactly the texel address emitted alongside the displayed fragment.
        w, h = self.target.size
        if not (0 <= x < w and 0 <= y < h):
            return None
        a, b, c, tag = self.target.read(
            viewport=(int(x), h - 1 - int(y), 1, 1), attachment=1, components=4
        )
        if not tag:
            return None
        i = (a | b << 8 | c << 16) - 1
        y, x = divmod(i, 4096)
        lat, lon = latlon_of_pixel(np.array([x]), np.array([y]), 4096, 2048)
        return (
            int(self.dense[y, x]) if tag == 255 else -1,
            float(lat[0]),
            float(lon[0]),
            int(self.heights[y, x]) if tag == 255 else None,
        )

    def release(self):
        self.unbind_target()
        for obj in (self.keep + self.earth + self.buffers)[::-1]:
            obj.release()
        self.keep.clear()
        self.buffers.clear()
        self.earth.clear()
        self.meshes.clear()
        self.maps.clear()
        self.target = self.local = None
