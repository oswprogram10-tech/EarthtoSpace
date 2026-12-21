"""One explore session: adapter scene + navigator + assets + LOD state. Shared by the Qt page, the tools and the
tests (no Qt import here)."""

from __future__ import annotations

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
        out = []
        for v in self.nav.stack:
            if v.level == SYSTEM:
                out.append("태양계")
            else:
                out.append(self.labels.get(v.focus, v.focus))
        return out


__all__ = ["ExploreSession", "SYSTEM", "BODY", "SITE", "View"]
