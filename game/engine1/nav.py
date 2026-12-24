"""Navigation between levels: system overview -> body -> site detail, and back.

Each view has its own space and camera:
* SYSTEM: display units (coords.DisplayMapping), focus = the star;
* BODY: real metres relative to the body centre, world axes (inertial: a body's spin never moves its children);
* SITE: real metres in the site's ENU frame.
The stack is the user's path (e.g. system -> planet -> satellite -> site). It is NOT a spatial hierarchy: a
satellite view is entered from its planet's view through world coordinates (both are BODY spaces, world axes,
origins at each body centre); nothing about the planet view's camera, spin or globe frame enters the
satellite's position.

Transitions keep the picture continuous:
* SYSTEM <-> BODY: a two-phase hand-off. The camera reaches the body's display disc at angular radius
  HANDOFF_RAD in display space, then continues in real space from the point where the real body has the same
  angular radius, in the same direction: the body is drawn at the same place and size on both sides.
* BODY <-> BODY and BODY <-> SITE: one flight in the source body's real space (float64, camera-relative), then
  the space is switched at the end (a pure change of frame: the same image).
Leaving a view stores its camera; coming back restores it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from .camera import Camera, CameraPath, OrbitState, orbit_camera
from .coords import DisplayMapping
from .scene import Scene

SYSTEM, BODY, SITE = "system", "body", "site"
HANDOFF_RAD = 0.16  # angular radius of the body at the system/body hand-off. TODO(balance): presentation
TRANSITION_S = 1.4  # seconds per hop. TODO(balance): presentation


@dataclass(frozen=True)
class View:
    level: str
    focus: str


class Space:
    kind = ""

    def point(self, world) -> np.ndarray:
        raise NotImplementedError

    def direction(self, d_world) -> np.ndarray:
        return np.asarray(d_world, np.float64)


@dataclass
class SystemSpace(Space):
    scene: Scene
    mapping: DisplayMapping
    t_s: float
    kind: str = SYSTEM

    def body_point(self, body: str) -> np.ndarray:
        sc, b = self.scene, self.scene.bodies[body]
        star = sc.position(sc.star, self.t_s)
        if b.kind == "star":
            return np.zeros(3)
        parent = sc.bodies[b.orbit_parent]
        if parent.kind == "star":
            return self.mapping.point(sc.position(body, self.t_s) - star)
        pp = self.body_point(parent.id)
        return self.mapping.child_point(pp, self.body_radius(parent.id),
                                        sc.position(body, self.t_s) - sc.position(parent.id, self.t_s))

    def body_radius(self, body: str) -> float:
        b = self.scene.bodies[body]
        if b.kind == "star":
            return self.mapping.min_radius * 2.2
        r = self.mapping.radius(b.radius_m)
        return r * 0.6 if b.kind == "satellite" else r


@dataclass
class BodySpace(Space):
    scene: Scene
    body: str
    t_s: float
    kind: str = BODY

    def __post_init__(self) -> None:
        self.origin = self.scene.position(self.body, self.t_s)

    def point(self, world) -> np.ndarray:
        return np.asarray(world, np.float64) - self.origin


@dataclass
class SiteSpace(Space):
    scene: Scene
    site: str
    t_s: float
    kind: str = SITE

    def __post_init__(self) -> None:
        self.origin, self.basis = self.scene.site_frame(self.site, self.t_s)

    def point(self, world) -> np.ndarray:
        return self.basis.T @ (np.asarray(world, np.float64) - self.origin)

    def direction(self, d_world) -> np.ndarray:
        return self.basis.T @ np.asarray(d_world, np.float64)


@dataclass
class Hop:
    """One transition. phases: list of (space_view, CameraPath, fraction of the duration)."""

    src: View
    dst: View
    start: float
    duration: float
    phases: list = field(default_factory=list)

    def sample(self, now: float) -> tuple[View, Camera, float]:
        s = min(1.0, max(0.0, (now - self.start) / self.duration))
        acc = 0.0
        for i, (sv, path, frac) in enumerate(self.phases):
            last = i == len(self.phases) - 1
            if s <= acc + frac or last:
                local = 1.0 if frac <= 0 else min(1.0, max(0.0, (s - acc) / frac))
                return sv, path.at(local), s
            acc += frac
        sv, path, _ = self.phases[-1]
        return sv, path.at(1.0), s

    def done(self, now: float) -> bool:
        return now >= self.start + self.duration


class Navigator:
    def __init__(self, scene: Scene, mapping: DisplayMapping | None = None, transition_s: float = TRANSITION_S):
        self.scene = scene
        self.mapping = mapping or DisplayMapping()
        self.transition_s = transition_s
        self.stack: list[View] = [View(SYSTEM, scene.star)]
        self.orbits: dict[View, OrbitState] = {}
        self.hop: Hop | None = None
        self._queue: list[int] = []  # pending pops (breadcrumb jumps), processed one hop at a time
        self.hops_done = 0

    # ------------------------------------------------------------------ views
    @property
    def current(self) -> View:
        return self.stack[-1]

    def space(self, view: View, t_s: float) -> Space:
        if view.level == SYSTEM:
            return SystemSpace(self.scene, self.mapping, t_s)
        if view.level == BODY:
            return BodySpace(self.scene, view.focus, t_s)
        return SiteSpace(self.scene, view.focus, t_s)

    def body_of(self, view: View) -> str:
        if view.level == SITE:
            return self.scene.sites[view.focus].body
        return view.focus

    def limits(self, view: View) -> tuple[float, float]:
        if view.level == SYSTEM:
            return 1.2, 14.0
        if view.level == BODY:
            r = self.scene.bodies[view.focus].radius_m
            rings = self.scene.bodies[view.focus].rings
            return r * 1.08, r * (60.0 if rings is None else 90.0)
        h = self.scene.sites[view.focus].half_size_m
        return h * 0.02, h * 3.0

    def default_orbit(self, view: View, t_s: float) -> OrbitState:
        sc = self.scene
        if view.level == SYSTEM:
            return OrbitState(-28.0, 38.0, 7.2, 40.0)
        if view.level == BODY:
            b = sc.bodies[view.focus]
            sun = sc.position(sc.star, t_s) - sc.position(b.id, t_s)
            yaw = math.degrees(math.atan2(sun[0], sun[2])) + 40.0  # sunlit side, a little off the subsolar point
            dist = b.radius_m * (7.5 if b.rings is not None else 3.2)  # rings (to ~2.3 R) stay in frame
            return OrbitState(yaw, 18.0 if b.rings is None else 24.0, dist, 40.0)
        s = sc.sites[view.focus]
        sp = SiteSpace(sc, view.focus, t_s)
        sun = sp.direction(sc.position(sc.star, t_s) - sp.origin)
        yaw = math.degrees(math.atan2(sun[0], sun[2])) + 150.0  # look across the lit slopes
        if s.look_azimuth_deg is not None:  # the adapter's preferred direction (the camera sits opposite)
            yaw = s.look_azimuth_deg + 180.0
        return OrbitState(yaw, s.view_pitch_deg, s.half_size_m * s.view_distance_halfs, 45.0)

    def orbit(self, view: View, t_s: float) -> OrbitState:
        st = self.orbits.get(view)
        if st is None:  # first visit: the default is kept, so moving the sun later does not turn the camera
            st = self.orbits[view] = self.default_orbit(view, t_s).clamped(*self.limits(view))
        return st.clamped(*self.limits(view))

    def set_orbit(self, st: OrbitState, t_s: float) -> None:
        if self.hop is None:
            self.orbits[self.current] = st.clamped(*self.limits(self.current))

    def camera(self, view: View, t_s: float, st: OrbitState | None = None) -> Camera:
        return orbit_camera(np.zeros(3), np.eye(3), st or self.orbit(view, t_s))

    # ------------------------------------------------------------------ what can be opened from here
    def targets(self, view: View | None = None, t_s: float | None = None) -> list[View]:
        """With ``t_s``: only bodies the scene places at that instant (``Scene.drawn``)."""
        v = view or self.current
        sc = self.scene
        if v.level == SYSTEM:  # P1 R2: Pluto without a place now is neither marked nor opened (the planets always are)
            return [View(BODY, b) for b in sc.children(sc.star) if t_s is None or sc.drawn(b, t_s)]
        if v.level == BODY:
            out = [View(BODY, b) for b in sc.children(v.focus) if t_s is None or sc.drawn(b, t_s)]
            out += [View(SITE, s) for s in sorted(sc.sites) if sc.sites[s].body == v.focus]
            return out
        return []

    # ------------------------------------------------------------------ hops
    def active(self, now: float, t_s: float) -> tuple[View, Camera]:
        """The space to draw in and the camera, at wall time ``now`` and scene time ``t_s``."""
        self._advance(now, t_s)
        if self.hop is not None:
            sv, cam, _ = self.hop.sample(now)
            return sv, cam
        return self.current, self.camera(self.current, t_s)

    def busy(self) -> bool:
        return self.hop is not None or bool(self._queue)

    def _advance(self, now: float, t_s: float) -> None:
        if self.hop is not None and self.hop.done(now):
            self.hop = None
            self.hops_done += 1
        if self.hop is None and self._queue:
            self._queue.pop(0)
            self._pop(now, t_s)

    def open(self, view: View, now: float, t_s: float) -> bool:
        self._advance(now, t_s)
        if self.busy() or view not in self.targets(t_s=t_s):
            return False
        src_view, src_cam = self.current, self.camera(self.current, t_s)
        self.stack.append(view)
        self.hop = self._plan(src_view, src_cam, view, self.camera(view, t_s), now, t_s)
        return True

    def back(self, now: float, t_s: float) -> bool:
        self._advance(now, t_s)
        if self.busy() or len(self.stack) < 2:
            return False
        self._pop(now, t_s)
        return True

    def go_to(self, depth: int, now: float, t_s: float) -> bool:
        """Back to the view at stack index ``depth`` (breadcrumb), one hop per level."""
        self._advance(now, t_s)
        n = len(self.stack) - 1 - depth
        if self.busy() or depth < 0 or n <= 0:
            return False
        self._queue = [0] * (n - 1)
        self._pop(now, t_s)
        return True

    def _pop(self, now: float, t_s: float) -> None:
        src = self.stack.pop()
        dst = self.current
        self.hop = self._plan(src, self.camera(src, t_s), dst, self.camera(dst, t_s), now, t_s)

    def finish(self, t_s: float) -> None:
        """Complete every pending hop at once (tests, captures)."""
        while self.busy():
            if self.hop is not None:
                self.hop = None
                self.hops_done += 1
            if self._queue:
                self._queue.pop(0)
                self._pop(0.0, t_s)
                self.hop = None
                self.hops_done += 1

    # ------------------------------------------------------------------ planning
    def to_body_space(self, view: View, p, body: str, t_s: float) -> np.ndarray:
        """A point given in ``view``'s real space (BODY or SITE), expressed in BODY(body) space."""
        sc = self.scene
        if view.level == BODY:
            world = sc.position(view.focus, t_s) + np.asarray(p, np.float64)
        else:
            sp = SiteSpace(sc, view.focus, t_s)
            world = sp.origin + sp.basis @ np.asarray(p, np.float64)
        return world - sc.position(body, t_s)

    def _cam_in_body(self, view: View, cam: Camera, body: str, t_s: float) -> Camera:
        e = self.to_body_space(view, cam.eye64, body, t_s)
        g = self.to_body_space(view, cam.target64, body, t_s)
        up = np.asarray(cam.up, np.float64)
        if view.level == SITE:
            up = SiteSpace(self.scene, view.focus, t_s).basis @ up
        return Camera(tuple(e), tuple(g), tuple(up), cam.fov_deg)

    def handoff_cameras(self, body: str, direction, fov: float, t_s: float) -> tuple[Camera, Camera]:
        """(system-space camera, body-space camera) showing the body at the same place and angular size."""
        d = np.asarray(direction, np.float64)
        d /= np.linalg.norm(d)
        ss = SystemSpace(self.scene, self.mapping, t_s)
        p, rd = ss.body_point(body), ss.body_radius(body)
        k = 1.0 / math.sin(HANDOFF_RAD)
        cs = Camera(tuple(p + d * rd * k), tuple(p), (0.0, 1.0, 0.0), fov)
        cb = Camera(tuple(d * self.scene.bodies[body].radius_m * k), (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), fov)
        return cs, cb

    def _plan(self, src: View, src_cam: Camera, dst: View, dst_cam: Camera, now: float, t_s: float) -> Hop:
        hop = Hop(src, dst, now, self.transition_s)
        if src.level == SYSTEM and dst.level == BODY:
            cs, cb = self.handoff_cameras(dst.focus, dst_cam.eye64 - dst_cam.target64, src_cam.fov_deg, t_s)
            hop.phases = [(src, CameraPath(src_cam, cs), 0.5), (dst, CameraPath(cb, dst_cam), 0.5)]
        elif src.level == BODY and dst.level == SYSTEM:
            cs, cb = self.handoff_cameras(src.focus, src_cam.eye64 - src_cam.target64, dst_cam.fov_deg, t_s)
            hop.phases = [(src, CameraPath(src_cam, cb), 0.5), (dst, CameraPath(cs, dst_cam), 0.5)]
        else:
            # real space to real space: fly in the source body's space, switch frame at the end
            body = self.body_of(src) if src.level == SITE else src.focus
            fly = View(BODY, body)
            a = self._cam_in_body(src, src_cam, body, t_s)
            b = self._cam_in_body(dst, dst_cam, body, t_s)
            gap = float(np.linalg.norm(a.target64 - b.target64))
            ref = max(float(np.linalg.norm(a.eye64 - a.target64)), float(np.linalg.norm(b.eye64 - b.target64)))
            pull = min(3.0, 0.6 * gap / ref) if gap > ref else 0.0
            hop.phases = [(fly, CameraPath(a, b, pull_back=pull), 1.0)]
            if dst.level != BODY or dst.focus != body:
                hop.phases.append((dst, CameraPath(dst_cam, dst_cam), 0.0))
        return hop
