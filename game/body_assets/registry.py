"""Fail-closed access to the registered models. OFF by default; every problem answers "use the existing view".

The answers fit the explore engine's asset store without importing or changing it: ``available(body)`` is indexed by
engine level (0 = coarsest), which is what ``AssetLevels``/``Provider.available`` expect.

R3: a ``BodyModel`` is a receipt from the registry that issued it. It carries that registry's ``issuer`` token, the
body's ``generation`` (Report.epoch when it was issued) and a ``fingerprint`` of what it stands for (manifest, file
size and SHA-256, rights record and document, unit, radii, credit). ``read`` answers only a receipt that is exactly
the one this registry would issue now: one from another registry, an older one (a level or the pack was taken away
since), one whose level and LOD do not belong together, or one with any field changed answers None.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

from . import contract as C
from .contract import Issue
from .validate import Report, validate


def enabled(env=None) -> bool:
    return (os.environ if env is None else env).get(C.ENV_SWITCH, "") == "1"


@dataclass(frozen=True)
class BodyModel:
    """One verified level. Physical sizes are metres and never change with how large the body is drawn."""

    body_id: str
    lod: int  # in the files: 0 = finest
    level: int  # in the explore engine: 0 = coarsest
    metres_per_unit: float
    equatorial_radius_m: float | None
    representative_radius_m: float | None
    framing_radius_m: float | None
    credit: str
    issuer: str = field(default="", repr=False)  # the issuing registry's token (R3)
    generation: int = -1  # the body's Report.epoch when issued
    fingerprint: str = ""  # SHA-256 of what this level stands for; see BodyAssetRegistry._fingerprint

    def display_scale(self, display_radius: float, basis: str) -> float:
        """Model units -> display units so that the chosen radius is drawn as ``display_radius``. Presentation only.

        ``basis`` is "equatorial" or "representative" and must be named: on Saturn they differ by 3.5 %."""
        r = {"equatorial": self.equatorial_radius_m, "representative": self.representative_radius_m}[basis]
        if r is None:
            raise ValueError(f"{self.body_id}: no {basis} radius is registered")
        return display_radius * self.metres_per_unit / r


class BodyAssetRegistry:
    def __init__(self, report: Report | None = None, why: str = ""):
        self._rep = report
        self._why = why
        self._token = secrets.token_hex(16)  # never shared between registries, never reused

    @classmethod
    def from_env(cls, env=None) -> "BodyAssetRegistry":
        env = os.environ if env is None else env
        if not enabled(env):
            return cls(why=f"OFF ({C.ENV_SWITCH} is not 1)")
        folder = env.get(C.ENV_DIR, "").strip()
        if not folder:
            return cls(why=f"{C.ENV_DIR} is not set")
        root = Path(folder)
        if not root.is_dir():
            return cls(why=f"{C.ENV_DIR} is not a folder")
        manifest = env.get(C.ENV_MANIFEST, "").strip() or root / C.MANIFEST_NAME
        try:
            return cls(validate(root, manifest))
        except Exception as exc:  # noqa: BLE001 - optional art must never stop the game
            return cls(why=f"{type(exc).__name__}: {exc}")

    def available(self, body_id: str) -> tuple[bool, ...]:
        """By engine level, coarsest first. All False means: draw what the game draws today."""
        lods: tuple[int, ...] = ()
        if self._rep is not None:
            try:
                lods = self._rep.check_files(body_id)
            except Exception as exc:  # noqa: BLE001 - optional art must never stop the game
                if isinstance(body_id, str):
                    self._rep.drop(body_id)
                    self._rep.add("CHECK_FAILED", "body", f"{type(exc).__name__}: {exc}", body_id)
        return tuple(C.glb_lod(k) in lods for k in range(len(C.GLB_LODS)))

    def model(self, body_id: str, level: int) -> BodyModel | None:
        """The wanted engine level or the next coarser one that exists; None means the existing view."""
        if isinstance(level, bool) or not isinstance(level, int):
            return None
        have = self.available(body_id)
        for k in range(min(level, len(have) - 1), -1, -1):
            if have[k]:
                return self._issue(body_id, k)
        return None

    def _issue(self, body_id: str, level: int) -> BodyModel | None:
        """The receipt for one usable engine level as this registry would issue it now, or None."""
        try:
            lod = C.glb_lod(level)
            if lod not in self._rep.check_files(body_id):
                return None
            m = self._rep.models[body_id]
            row, rights = m.lods[lod], self._rep.rights[m.rights_id]
            base = BodyModel(body_id, lod, level, m.metres_per_unit, m.equatorial_radius_m,
                             m.representative_radius_m, m.framing_radius_m, rights["credit"], self._token,
                             self._rep.epoch.get(body_id, 0))
            fp = self._fingerprint(base, m.rights_id, row, rights)
            return BodyModel(**{**base.__dict__, "fingerprint": fp})
        except Exception:  # noqa: BLE001 - optional art must never stop the game
            return None

    def _fingerprint(self, b: BodyModel, rights_id: str, row, rights: dict) -> str:
        doc = rights.get("third_party_doc") or {}
        what = [self._rep.manifest_sha256, b.body_id, b.lod, b.level, repr(b.metres_per_unit),
                repr(b.equatorial_radius_m), repr(b.representative_radius_m), repr(b.framing_radius_m), b.credit,
                rights_id, rights.get("status"), rights.get("valid_until"), doc.get("file"), doc.get("sha256"),
                row.file, row.bytes, row.sha256]
        return hashlib.sha256(json.dumps(what, ensure_ascii=True).encode()).hexdigest()

    def _genuine(self, model) -> bool:
        """Exactly the receipt this registry would issue now (issuer, generation, fingerprint and every field)."""
        if type(model) is not BodyModel or not isinstance(model.body_id, str) or model.issuer != self._token:
            return False
        # R4: exact ints in range, before anything is looked up. False == 0 == 0.0, so the comparison below would take
        # them for the issued numbers, and Report.read would refuse the odd LOD at the cost of the real level.
        level, lod, generation = model.level, model.lod, model.generation
        if not (type(level) is type(lod) is type(generation) is int
                and 0 <= level < len(C.GLB_LODS) and lod in C.GLB_LODS and generation >= 0):
            return False
        return model == self._issue(model.body_id, level)

    def read(self, model: BodyModel) -> bytes | None:
        """The GLB bytes, checked again as they are read: the receipt must be genuine and current (see the module
        note), the level still usable, the rights still the checked ones and the file still the registered one,
        and all of that once more just before the bytes are returned. Otherwise None (and that level, or for
        rights the whole pack, is dropped). Never an exception."""
        if self._rep is None or not self._genuine(model):
            return None
        try:
            data = self._rep.read(model.body_id, model.lod)
            if data is not None and not self._genuine(model):  # anything taken away while the file was read
                data = None
        except Exception as exc:  # noqa: BLE001 - optional art must never stop the game
            self._rep.add("CHECK_FAILED", "lod", f"{type(exc).__name__}: {exc}", model.body_id, model.lod)
            data = None
        if data is None:
            self._rep.drop(model.body_id, model.lod)
        return data

    def why(self, body_id: str) -> list[str]:
        """Reasons a level is not used, for a log or a report."""
        if self._rep is None:
            return [self._why]
        self.available(body_id)
        return [_text(i) for i in self._rep.of(body_id)]


def _text(i: Issue) -> str:
    return f"{i.code}{'' if i.lod is None else f' LOD{i.lod}'}: {i.text}"
