"""Registered body models in the Engine 1.0 renderer: who may draw them, which level, at what scale. Default OFF.

Two switches, both needed, nothing else turns this on:
  ETS_M5D_BODY_ASSETS=1 (+ EARTHTOSPACE_BODY_ASSET_DIR)   the body-asset registry (game/body_assets, fail-closed)
  ETS_M5D_BODY_RENDER=1                                    this hook: draw what the registry hands out
Without either, ``ModelSource.from_env`` answers None and the engine draws exactly what it drew before.

Rights, two levels kept apart:
* local development (a source checkout): the registry's own rule, i.e. the pack's rights CONFIRMED with its
  third-party document unchanged and not on hold or expired. Checked again while drawing (every RECHECK_S seconds
  and on every file read); a change drops the models of that pack and the existing view returns.
* a packaged game (PyInstaller / Nuitka): additionally the pack's ``redistribution`` must be "APPROVED". No pack
  has that today, so a packaged game never draws these models.
The model folder must lie outside the game's own folder (the packaged build copies assets/ wholesale), and nothing
here copies, moves or writes a model file. A model is read only through ``BodyAssetRegistry.read`` (size, SHA-256
and rights checked at that moment).

Scale: model units -> metres by the pack's registered unit (P/M: 1 unit = 1000 km, S: 1 unit = 1 m), never by the
engine's radius. In a body view one render unit is one metre; in the system overview the engine draws bodies at a
display radius, and the model is scaled by the same display factor (display radius / engine physical radius), so
its own physical shape (flattening, rings, irregular small bodies) is kept and only the overview zoom changes.

Levels: the engine's level (0 = coarsest) is resolved against the levels the registry passed, then turned into
the file's LOD (0 = finest) by the contract (game.body_assets.contract.glb_lod).
"""

from __future__ import annotations

import itertools
import os
import sys
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

from game.body_assets import contract as C
from game.body_assets.registry import BodyAssetRegistry

from ..body_mesh import BodyMesh, MeshError, load_mesh
from ..lod import LEGACY, AssetLevels

ENV_RENDER = "ETS_M5D_BODY_RENDER"
RECHECK_S = 2.0  # rights / manifest checked again at most this often while drawing. TODO(balance): presentation
CACHE = 4  # parsed meshes kept on the CPU until the renderer has uploaded them. TODO(balance): memory
_TOKENS = itertools.count(1)  # one per ModelSource: GPU objects of one source are never reused for another
APP_ROOT = Path(__file__).resolve().parents[3]


def render_enabled(env=None) -> bool:
    return (os.environ if env is None else env).get(ENV_RENDER, "") == "1"


def release_build() -> bool:
    """True in a packaged game (PyInstaller sets sys.frozen; Nuitka compiles modules with __compiled__)."""
    return bool(getattr(sys, "frozen", False)) or "__compiled__" in globals()


@dataclass(frozen=True)
class ModelRef:
    """One registered level, ready for one frame."""

    body_id: str
    lod: int  # file LOD (0 = finest)
    level: int  # engine level (0 = coarsest)
    metres_per_unit: float
    key: tuple  # (source token, body_id, lod): the renderer's GPU cache key
    credit: str


@dataclass
class ModelSource:
    registry: BodyAssetRegistry
    release: bool = False  # packaged game: also needs redistribution APPROVED
    clock: object = time.monotonic
    why: str = ""
    _meshes: OrderedDict = field(default_factory=OrderedDict)  # (body, lod) -> BodyMesh (small LRU)
    _ok: dict = field(default_factory=dict)  # (body, lod) -> has a ring part; read once, kept small
    _failed: dict = field(default_factory=dict)  # (body, lod) -> reason (never retried in this session)
    _checked: dict = field(default_factory=dict)  # body -> last rights check time
    _blocked: dict = field(default_factory=dict)  # body -> reason
    token: int = field(default_factory=lambda: next(_TOKENS))

    # ------------------------------------------------------------------ creation
    @classmethod
    def from_env(cls, env=None, app_root: Path = APP_ROOT, release: bool | None = None) -> "ModelSource | None":
        """None unless both switches are on and the folder is outside the game's own folder."""
        env = os.environ if env is None else env
        if not render_enabled(env):
            return None
        folder = env.get(C.ENV_DIR, "").strip()
        if folder and _inside(Path(folder), app_root):
            return cls(BodyAssetRegistry(why="model folder inside the game folder"), why="모델 폴더가 게임 폴더 안에 있음")
        reg = BodyAssetRegistry.from_env(env)
        return cls(reg, release=release_build() if release is None else release, why=getattr(reg, "_why", ""))

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(C.body_table())

    # ------------------------------------------------------------------ rights
    def _pack_rights(self, body_id: str) -> dict:
        rep = getattr(self.registry, "_rep", None)
        m = rep.models.get(body_id) if rep is not None else None
        return rep.rights.get(m.rights_id, {}) if m is not None else {}

    release_refusal = "배포 승인(redistribution APPROVED) 없음: 배포판에서는 쓰지 않음"

    def release_ok(self, body_id: str) -> bool:
        """A packaged game draws a pack's models only with redistribution APPROVED (no pack has that today).
        adapters/body_slice.py replaces this for its one synthetic, test-only file set and nothing else."""
        return self._pack_rights(body_id).get("redistribution") == "APPROVED"

    def allowed(self, body_id: str, force: bool = False) -> bool:
        """Rights still as checked (and, in a packaged game, redistribution approved). Throttled to RECHECK_S."""
        if body_id in self._blocked:
            return False
        now = float(self.clock())
        last = self._checked.get(body_id)
        if not force and last is not None and now - last < RECHECK_S:
            return True
        self._checked[body_id] = now
        reason = ""
        rep = getattr(self.registry, "_rep", None)
        try:
            if rep is None:
                reason = self.why or "등록기가 꺼져 있음"
            elif self.release and not self.release_ok(body_id):
                reason = self.release_refusal
            elif not rep.rights_live(body_id):
                reason = "권리 재확인 실패"
        except Exception as exc:  # noqa: BLE001 - fail closed
            reason = f"{type(exc).__name__}: {exc}"
        if reason:
            self.block(body_id, reason)
            return False
        return True

    def block(self, body_id: str, reason: str) -> None:
        """Stop drawing a body for the rest of the session; its meshes are dropped, the existing view returns."""
        self._blocked[body_id] = reason
        for k in [k for k in self._meshes if k[0] == body_id]:
            del self._meshes[k]
        for k in [k for k in self._ok if k[0] == body_id]:
            del self._ok[k]  # not handed out again: the renderer releases its GPU objects at the next frame

    # ------------------------------------------------------------------ levels and meshes
    def levels(self, body_id: str) -> AssetLevels:
        try:
            return AssetLevels(tuple(bool(x) for x in self.registry.available(body_id)))
        except Exception:  # noqa: BLE001
            return AssetLevels((False,) * len(C.GLB_LODS))

    def resolve(self, body_id: str, wanted_level: int, needs_ring: bool = False) -> ModelRef | None:
        """The model to draw for ``body_id`` at the engine's wanted level, or None (draw the existing way).

        ``needs_ring``: the engine draws rings for this body; a model without a ring part is not used (it would
        silently drop the rings)."""
        if body_id not in C.body_table() or not self.allowed(body_id):
            return None
        level = self.levels(body_id).resolve(wanted_level)
        while level != LEGACY:
            lod = C.glb_lod(level)
            ok = (body_id, lod) in self._ok or (body_id, lod) not in self._failed and self.mesh(body_id, lod) is not None
            if ok and needs_ring and not self._ok[(body_id, lod)]:
                self._failed[(body_id, lod)] = "고리가 있는 천체인데 모델에 고리 부분이 없음"
                self._ok.pop((body_id, lod))
                ok = False
            if ok:
                m = self.registry.model(body_id, level)
                if m is None or m.lod != lod:
                    return None
                return ModelRef(body_id, lod, level, m.metres_per_unit, (self.token, body_id, lod), m.credit)
            level = self.levels(body_id).resolve(level - 1) if level > 0 else LEGACY
        return None

    def mesh(self, body_id: str, lod: int) -> BodyMesh | None:
        k = (body_id, lod)
        if k in self._meshes:
            self._meshes.move_to_end(k)
            return self._meshes[k]
        if k in self._failed:
            return None
        m = self.registry.model(body_id, C.engine_level(lod))
        data = self.registry.read(m) if m is not None and m.lod == lod else None  # rights + hash checked here
        if data is None:
            self._failed[k] = "등록기가 파일을 내주지 않음(권리·해시 재확인 실패)"
            self.allowed(body_id, force=True)  # a rights change blocks the whole body (and the registry, its pack)
            return None
        try:
            mesh = load_mesh(data)
        except MeshError as exc:
            self._failed[k] = f"그릴 수 없는 파일: {exc}"
            return None
        self._meshes[k] = mesh
        self._ok[k] = mesh.ring is not None
        while len(self._meshes) > CACHE:
            self._meshes.popitem(last=False)
        return mesh

    def get(self, ref: ModelRef) -> BodyMesh | None:
        """The mesh of a ref handed out by ``resolve`` (None if it was dropped since)."""
        if ref.key[0] != self.token or ref.body_id in self._blocked or (ref.body_id, ref.lod) in self._failed:
            return None
        return self.mesh(ref.body_id, ref.lod)

    def fail(self, ref: ModelRef, reason: str) -> None:
        """The renderer could not draw this level (e.g. GPU upload failed): never try it again this session."""
        self._failed[(ref.body_id, ref.lod)] = reason
        self._meshes.pop((ref.body_id, ref.lod), None)  # other bodies and levels are not touched
        self._ok.pop((ref.body_id, ref.lod), None)

    def live_keys(self) -> frozenset:
        """Keys this source would still hand out (read once, rights not withdrawn, not failed)."""
        return frozenset((self.token, b, lod) for (b, lod) in self._ok if b not in self._blocked)

    def status(self, body_id: str) -> str:
        """One line for the page / the check tool: why a body is (not) drawn with its model."""
        if body_id in self._blocked:
            return f"기존 그림 · {self._blocked[body_id]}"
        bad = [f"LOD{lod}: {r}" for (b, lod), r in sorted(self._failed.items()) if b == body_id]
        why = self.registry.why(body_id) if hasattr(self.registry, "why") else []
        passed = [k for k, ok in enumerate(self.levels(body_id).available) if ok]
        if not passed:
            return "기존 그림 · 등록기 통과 단계 없음" + (f" ({'; '.join(why)[:200]})" if why else "")
        if all((body_id, C.glb_lod(k)) in self._failed for k in passed):
            return f"기존 그림 · {'; '.join(bad)[:300]}"
        return "등록 모델" + (f" · 제외 {'; '.join(bad)[:200]}" if bad else "")


def _inside(p: Path, root: Path) -> bool:
    try:
        p.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False
