"""Frame planner for the streamed pass. Views contain display state only."""

from dataclasses import dataclass
import math, time
import numpy as np
import moderngl as gl
from game.renderer.globe.camera import (
    CameraSnapshot,
    basis,
    eye_position,
    latlon_at_ndc,
    mvp_matrix,
    wrap_deg,
    unit_of_latlon,
)
from . import reference, orbits, tiles
from .reference import (
    ASSETS,
    HERE,
    QUALITY as QUALITY,
    SCREEN as SCREEN,
    level as level,
    patch_grid as patch_grid,
)
from .stream import Stream, read_cache
from .models import ellipsoid
from .celestial import PROFILES, rotation


@dataclass
class View(reference.View):
    debug: bool = False
    prefetch: bool = True
    atmosphere: bool = True
    rings: bool = True
    shadow: bool = True
    reflect: bool = True
    direct_tiles: bool = True
    smooth_coast: bool = True
    j2000: bool = False

    def zoom(self, distance, cursor=(0.0, 0.0), aspect=1.0):
        """Solve latitude in the camera meridian, then longitude about the pole."""
        if not math.isfinite(distance):
            return
        target = (
            latlon_at_ndc(self.snap(), *cursor, aspect) if self.distance < 6 else None
        )
        self.distance = min(orbits.OVERVIEW, max(0.04, distance))
        if target is None or self.distance > 6:
            return
        local = latlon_at_ndc(CameraSnapshot(0, 0, self.distance, 45), *cursor, aspect)
        if local is None:
            return
        x, y, z = unit_of_latlon(*local)
        s = math.sin(math.radians(target[0])) / math.hypot(y, z)
        if abs(s) > 1:
            return
        a = math.degrees(math.asin(s))
        b = math.degrees(math.atan2(y, z))
        candidates = [wrap_deg(t - b) for t in (a, 180 - a)]
        pitches = [p for p in candidates if abs(p) <= 89.9]
        if not pitches:
            return
        self.pitch = min(pitches, key=lambda p: abs(p - self.pitch))
        r = math.radians(self.pitch)
        self.yaw = wrap_deg(
            target[1] - math.degrees(math.atan2(x, z * math.cos(r) - y * math.sin(r)))
        )


def light_direction(name, angle):
    body = orbits.BODIES[name]
    parent = orbits.BODIES[body.parent] if body.parent not in (None, "sun") else body
    return tuple(
        eye_position(CameraSnapshot(angle + wrap_deg(parent.phase - 325) * 0.33, 35, 0))
    )


class Scene(reference.Scene):
    folder = HERE
    extended = True

    def shader(self, name):
        return (
            super()
            .shader("surface10.frag" if name == "surface.frag" else name)
            .replace("// TILE_FUNCTIONS", super().shader("tile.glsl"))
        )

    def __init__(self, ctx, root=ASSETS, **settings):
        super().__init__(ctx, root)
        self.stream = Stream(self, **settings)
        self.active = self.previous = None
        self.fade = 1.0
        self.last = None
        self.weights = {}
        self.region = None
        self.tile_count = 0
        self.preview = [
            self.own(ctx.texture((1, 1), 3, bytes([105, 126, 83]))),
            self.own(ctx.texture((1, 1), 4, bytes([128, 0, 0, 0]))),
            self.own(ctx.texture((1, 1), 1, bytes(2), dtype="f2")),
        ]
        try:
            size = 512 * 256
            raw = read_cache(self.root / "preview.bin", size * 9)
            self.preview = [
                self.own(ctx.texture((512, 256), 3, raw[: size * 3])),
                self.own(ctx.texture((512, 256), 4, raw[3 * size : 7 * size])),
                self.own(ctx.texture((512, 256), 1, raw[7 * size :], dtype="f2")),
            ]
            for tex in self.preview:
                tex.repeat_y = False
                tex.build_mipmaps()
        except (OSError, ValueError):
            self.issues.add("preview")
        self.neutral = self.own(ctx.texture((1, 1), 3, bytes([183, 174, 163])))
        self.lakes = self.own(ctx.texture((1, 1), 1, bytes(1)))
        self.bootstrap = super().mesh_from_arrays(*ellipsoid(2))
        for i, k in enumerate(("priorSurface", "priorRelief", "priorDem", "lakes"), 7):
            self.prog[k].value = i
        self.prog["localDem"].value = 6

    def model(self, name):
        if self.stream.decoder.research and name in ("phobos", "ryugu"):
            return "research_" + ("ryugu.obj" if name == "ryugu" else "phobos.bds")
        return name if name in ("bennu", "phobos", "haumea") else "sphere"

    def mesh(self, name, lod):
        for j in (lod, 2, 1, 0):
            value = self.stream.get("mesh", name, j)
            if value:
                return value
        return (None, 0) if name in ("station", "ring") else self.bootstrap

    def albedo(self, name, radius):
        width = 256 if radius < 64 else min(2048, QUALITY[self.requested])
        for res in (width, 256, 1024, 2048):
            data = self.stream.get("map", name, res)
            if data:
                return data[0]
        return self.neutral

    def prepare(self, view, w, h):
        s = self.stream
        self.requested = view.quality
        key = s.key
        wanted = {}
        plans = {}
        for disk in self.disks:
            name = disk.name
            main = name == view.body
            lod = level(disk.r * PROFILES[name][3], self.levels.get(name), view.quality)
            self.levels[name] = lod
            if main and view.lod >= 0:
                lod = view.lod
            d = math.hypot(1.0, h * orbits.FOCAL / disk.r) - 1.0
            patch = name == "earth" and d < 0.28 and w / h < 3
            shape = "patch" if patch else self.model(name)
            plans[name] = (shape, lod, d)
            wanted[key("mesh", shape, lod)] = 0 if main else 4
            if name == "earth":
                wanted[key("earth", "earth", view.quality)] = 1
                wanted[key("mask", "lakes", 0)] = 3
            elif name not in ("bennu", "phobos", "haumea", "ceres", "pluto", "ryugu"):
                width = 256 if disk.r < 64 else min(2048, QUALITY[view.quality])
                wanted[key("map", name, width)] = 1 if main else 5
            if name == "saturn" and view.rings:
                wanted[key("mesh", "ring", 1)] = 1
        if view.stress:
            wanted[key("mesh", "station", 2)] = 2
        region, visible, error = (
            tiles.select(view.yaw, view.pitch, view.distance, w, h, view.quality)
            if view.body == "earth"
            else (None, {}, 0)
        )
        for j, (depth, delta) in visible.items():
            wanted[key("tile", region, j)] = 2 + depth + delta * 0.01
        if view.prefetch and self.last and region:
            dx = wrap_deg(view.yaw - self.last[0])
            dy = view.pitch - self.last[1]
            if 0.0005 < math.hypot(dx, dy) < 1.5:
                nxt, forecast, _ = tiles.select(
                    view.yaw + 6 * dx,
                    view.pitch + 6 * dy,
                    view.distance,
                    w,
                    h,
                    view.quality,
                )
                if nxt == region:
                    for j in forecast:
                        wanted.setdefault(key("tile", region, j), 10)
        self.last = view.yaw, view.pitch
        live = {k for k, v in wanted.items() if v < 10}
        for q in (self.active, self.previous):
            if q is not None:
                live.add(key("earth", "earth", q))
        s.pump(wanted, live)
        self.plans = plans
        if (
            s.get("earth", "earth", view.quality)
            and view.quality != self.active
            and self.fade >= 1
        ):
            self.previous, self.active = self.active, view.quality
            self.fade = 0.0
        self.fade = min(1.0, self.fade + 0.125)
        if self.fade == 1:
            self.previous = None
        self.quality = self.active
        self.earth = s.get("earth", "earth", self.active) or self.preview
        before = s.get("earth", "earth", self.previous) or self.preview
        for unit, tex in enumerate(before, 7):
            tex.use(unit)
        (s.get("mask", "lakes", 0) or (self.lakes,))[0].use(10)
        self.prog["transition"].value = self.fade
        self.prog["localOn"].value = int(bool(region))
        self.prog["inspect"].value = int(view.debug)
        self.prog["effect"].value = tuple(
            map(float, (view.atmosphere, view.reflect, view.shadow, view.rings))
        )
        self.prog["region"].value = tiles.REGIONS[region][:2] if region else (0, 0)
        s.atlas.use(6)
        entries = np.zeros((21, 2), "f4")
        weights = {}
        for j, (depth, _) in visible.items():
            slot = s.get("tile", region, j)
            if slot is None:
                continue
            progress = min(1.0, self.weights.get((region, j), 0) + 0.125)
            weights[region, j] = progress
            scale = (
                1
                if not depth
                else np.clip((error / (2 ** (depth - 1)) - 0.85) / 0.4, 0, 1)
            )
            entries[j] = (slot, progress * scale)
        self.full_depth = -1
        if (
            view.direct_tiles
            and len(visible) in (1, 5, 21)
            and len(weights) == len(visible)
        ):
            if np.all(entries[: len(visible), 1] == 1):
                self.full_depth = {1: 0, 5: 1, 21: 2}[len(visible)]
        self.prog["fullDepth"].value = self.full_depth
        self.prog["softShore"].value = int(view.smooth_coast)
        self.weights = weights
        self.region = region
        self.tile_count = len(weights)
        self.prog["pages"].write(entries.tobytes())
        self.ready = (
            not any(v < 10 for v in s.pending.values())
            and self.fade == 1
            and all(t == 1 for t in weights.values())
            and (
                "earth" not in plans
                or self.active == view.quality
                or key("earth", "earth", view.quality) in s.fail
            )
        )

    def body(self, view, disk, w, h):
        p = self.prog
        name = disk.name
        main = name == view.body
        shape, lod, d = self.plans[name]
        snap = CameraSnapshot(
            *((view.yaw, view.pitch) if main else (16.0, 22.0)), d, 45.0
        )
        proj = mvp_matrix(snap, w / h)
        proj[0] += (disk.x * 2 / w - 1) * proj[3]
        proj[1] += (1 - disk.y * 2 / h) * proj[3]
        # Independent near/far ranges cannot be compared across bodies.
        # Reserve a front depth interval for the focused object.
        if len(self.disks) > 1:
            proj[2] = 0.48 * proj[2] + (-0.5 if main else 0.5) * proj[3]
        # Keep normals, UV, ring-plane shadows and picking in local coordinates.
        r = rotation(name, view.j2000)
        proj[:, :3] = proj[:, :3] @ r
        p["matrix"].write(proj.T.astype("f4").tobytes())
        p["eye"].value = tuple(r.T @ eye_position(snap))
        p["sun"].value = tuple(r.T @ light_direction(name, view.light))
        air, sheen, exponent, _ = PROFILES[name]
        p["airSheen"].value = (*air, sheen)
        p["exponent"].value = exponent
        patch = shape == "patch" and self.mesh(shape, lod) != self.bootstrap
        p["patchScale"].value = (d * 0.76 * w / h, d * 0.76) if patch else (0.0, 0.0)
        if patch:
            right, up, forward = basis(snap)
            p["frame"].write(np.array([right, up, -forward], "f4").tobytes())
        p["mode"].value = 1 if name == "earth" else 3 if name == "sun" else 0
        p["material"].value = {
            "venus": 1,
            "ceres": 7,
            "pluto": 8,
            "mars": 2,
            "saturn": 3,
            "haumea": 4,
            "ryugu": 5,
            "bennu": 5,
            "phobos": 5,
        }.get(name, 6 if orbits.BODIES[name].gas else 0)
        self.albedo(name, disk.r).use(5)
        if main:
            self.lod, self.shape = lod, shape
        if name == "earth":
            self.ctx.enable(gl.CULL_FACE)
        self.draw(shape, lod)
        if name == "earth":
            self.ctx.disable(gl.CULL_FACE)
        if name == "saturn" and view.rings:
            p["mode"].value = 2
            self.draw("ring", 1)

    def settle(self, v, size):
        """Only for tests or still export. The widget never waits for a decode."""
        deadline = time.monotonic() + 60
        # Warm publication, not the driver command queue. Only submit the
        # displayed frame. Interactive paint still renders every visible step.
        self.disks, _ = orbits.layout(v.body, v.distance, *size)
        while True:
            self.prepare(v, *size)
            if self.ready:
                return self.render(v, size)
            if time.monotonic() > deadline:
                raise TimeoutError(self.stream.pending)
            time.sleep(0.001)

    def release(self):
        if self.stream.disposed:
            return
        self.stream.close()
        self.earth = []
        super().release()
