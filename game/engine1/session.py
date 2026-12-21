"""One explore session: adapter scene + navigator + assets + LOD state. Shared by the Qt page, the tools and the
tests (no Qt import here)."""

from __future__ import annotations

import dataclasses
import math

from .adapters import earthtospace as A
from .frame import LodState, RenderFrame, build_frame
from .nav import BODY, SITE, SYSTEM, Navigator, View


class ExploreSession:
    def __init__(self, snapshot=None, week: int = 0, hour: float = 0.0, spec: dict | None = None):
        self.spec = spec or A.load_spec()
        self.snapshot = snapshot
        self.labels = dict(self.spec["labels_ko"])
        self.labels.update(A.site_labels(snapshot, self.spec))
        self.scene = A.build_scene(self.spec, A.site_props(snapshot, self.spec))
        self.nav = Navigator(self.scene)
        self.assets = A.make_assets(self.scene)
        self.lod = LodState()
        self.week = int(week)
        self.hour = float(hour)

    def refresh(self, snapshot=None, week: int | None = None) -> None:
        """New game snapshot (labels, site structures) and week; keeps the navigation, cameras and asset cache."""
        if week is not None:
            self.week = int(week)
        if snapshot is not None:
            self.snapshot = snapshot
            self.labels.update(A.site_labels(snapshot, self.spec))
            props = A.site_props(snapshot, self.spec)
            for k, s in list(self.scene.sites.items()):
                self.scene.sites[k] = dataclasses.replace(s, props=tuple(props.get(k, ())))

    def reset_path(self, views=()) -> None:
        """Start again from the overview (then open ``views`` at once); stored cameras are kept."""
        self.nav.hop, self.nav._queue = None, []
        del self.nav.stack[1:]
        for v in views:
            if self.nav.open(v, 0.0, self.t_s):
                self.nav.finish(self.t_s)

    def sun_elevation_deg(self, site_id: str) -> float:
        sc = self.scene
        o, b = sc.site_frame(site_id, self.t_s)
        d = sc.position(sc.star, self.t_s) - o
        return math.degrees(math.asin(float(b[:, 1] @ d) / float((d @ d) ** 0.5)))

    def label(self, view) -> str:
        if view.level == SYSTEM:
            return "태양계"
        if view.level == SITE and view.focus not in self.labels:
            return self.scene.sites[view.focus].label
        return self.labels.get(view.focus, view.focus)

    @property
    def t_s(self) -> float:
        return A.scene_time(self.week, self.hour, self.spec)

    @property
    def halfs(self) -> dict:
        return {k: s.half_size_m for k, s in self.scene.sites.items()}

    @property
    def radii(self) -> dict:
        return {k: self.scene.bodies[s.body].radius_m for k, s in self.scene.sites.items()}

    def frame(self, now: float, w: int, h: int, anim_s: float = 0.0) -> RenderFrame:
        view, cam = self.nav.active(now, self.t_s)
        return build_frame(self.nav, view, cam, self.t_s, w, h, self.lod, self.assets, anim_s, self.labels)

    def open(self, level: str, focus: str, now: float) -> bool:
        return self.nav.open(View(level, focus), now, self.t_s)

    def back(self, now: float) -> bool:
        return self.nav.back(now, self.t_s)

    def breadcrumb(self) -> list[str]:
        return [self.label(v) for v in self.nav.stack]


__all__ = ["ExploreSession", "SYSTEM", "BODY", "SITE", "View"]
