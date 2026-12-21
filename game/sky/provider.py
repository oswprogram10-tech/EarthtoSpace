"""Dated sky provider: where the Sun, eight planets and the Moon are, and how they are turned, at a game date.

Independent of the game: it imports nothing from game state, rendering or saves, and it never downloads.
Kernels come from an explicit directory or ``EARTHTOSPACE_SKY_KERNEL_DIR``; without them the provider raises
``SkyDataUnavailable`` (the caller must then hide the dated sky, not invent positions).

Sources (see assets/sky/kernel_manifest.json for sizes, SHA-256 and URLs):
  positions  JPL DE440 full ``de440.bsp`` (1549-12-31 .. 2650-01-25 TDB)
  spin       NAIF ``pck00011.tpc`` (IAU WGCCRE 2015 models + radii), ``moon_pa_de440_200625.bpc`` +
             ``moon_de440_250416.tf`` (lunar PA/ME frames)
  time       ``naif0012.tls`` DELTET constants (in timescale.py), Espenak & Meeus Delta T polynomials
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import contract as C
from .daf import BinaryPck, DafError, SpkKernel
from .naif_text import load_text_kernel
from .orientation import ARCSEC, EarthSpinPolicy, IauModel, earth_gmst_matrix, euler_313_matrix, sub_point_lon_lat, tk_matrix
from .timescale import RANGE_END_ET, RANGE_START_ET, SkyInstant, TimeRangeError, instant_from_et

ENV_KERNEL_DIR = "EARTHTOSPACE_SKY_KERNEL_DIR"
MANIFEST_PATH = Path(__file__).resolve().parents[2] / "assets" / "sky" / "kernel_manifest.json"

REQUIRED_FILES = ("de440.bsp", "pck00011.tpc", "moon_pa_de440_200625.bpc", "moon_de440_250416.tf")
MOON_PA_CLASS = 31008
MOON_ME_TK = "31009"

SSB = 0
SUN = 10
EMB = 3


class SkyDataUnavailable(RuntimeError):
    """Kernel files are not present (or fail their size/hash check). No download is ever attempted."""


class SkyRangeError(TimeRangeError):
    """Instant outside [1836-01-01, 2101-01-01) TDB, the window this provider is validated for."""


@dataclass(frozen=True)
class BodyInfo:
    key: str
    naif_id: int  # id used for the PCK model (planet centre id)
    spk_id: int  # id whose DE440 position is returned
    center_kind: str
    center_offset_bound_km: float | None  # max |planet centre - barycentre| sampled from Horizons (see report)


# Offsets measured with JPL Horizons (planet centre wrt system barycentre, 3 h steps over 1836, 1957, 2035, 2100;
# tests/data/sky/horizons_vectors.json "centre_offsets"); rounded up to the next km (Mars: < 1 m).
BODIES: dict[str, BodyInfo] = {
    "sun": BodyInfo("sun", 10, 10, C.CENTER_BODY, None),
    "mercury": BodyInfo("mercury", 199, 199, C.CENTER_BODY, None),
    "venus": BodyInfo("venus", 299, 299, C.CENTER_BODY, None),
    "earth": BodyInfo("earth", 399, 399, C.CENTER_BODY, None),
    "moon": BodyInfo("moon", 301, 301, C.CENTER_BODY, None),
    "mars": BodyInfo("mars", 499, 4, C.CENTER_BARYCENTER, 0.001),
    "jupiter": BodyInfo("jupiter", 599, 5, C.CENTER_BARYCENTER, 221.0),
    "saturn": BodyInfo("saturn", 699, 6, C.CENTER_BARYCENTER, 312.0),
    "uranus": BodyInfo("uranus", 799, 7, C.CENTER_BARYCENTER, 45.0),
    "neptune": BodyInfo("neptune", 899, 8, C.CENTER_BARYCENTER, 75.0),
}
BARYCENTERS = {"ssb": 0, "mercury_bary": 1, "venus_bary": 2, "emb": 3, "mars_bary": 4, "jupiter_bary": 5,
               "saturn_bary": 6, "uranus_bary": 7, "neptune_bary": 8}


def resolve_kernel_dir(kernel_dir: str | os.PathLike | None = None) -> Path:
    raw = kernel_dir if kernel_dir is not None else os.environ.get(ENV_KERNEL_DIR)
    if not raw:
        raise SkyDataUnavailable(f"no kernel directory given and {ENV_KERNEL_DIR} is not set")
    p = Path(raw)
    missing = [f for f in REQUIRED_FILES if not (p / f).is_file()]
    if missing:
        raise SkyDataUnavailable(f"kernel files missing in {p}: {', '.join(missing)}")
    return p


def _load_manifest() -> dict:
    try:
        return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    except OSError:
        return {}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class SkyProvider:
    def __init__(self, kernel_dir: str | os.PathLike | None = None, *,
                 earth_policy: EarthSpinPolicy = EarthSpinPolicy.GMST_UT, verify: str = "size"):
        """``verify``: "size" (default, cheap), "sha256" (reads every file) or "none"."""
        self.kernel_dir = resolve_kernel_dir(kernel_dir)
        self.earth_policy = EarthSpinPolicy(earth_policy)
        self._check_files(verify)
        try:
            self.spk = SpkKernel(self.kernel_dir / "de440.bsp")
            self.moon_pck = BinaryPck(self.kernel_dir / "moon_pa_de440_200625.bpc")
        except DafError as e:
            raise SkyDataUnavailable(str(e)) from e
        pck = load_text_kernel(self.kernel_dir / "pck00011.tpc")
        fk = load_text_kernel(self.kernel_dir / "moon_de440_250416.tf")
        self.models = {b.key: IauModel.from_pck(pck, b.naif_id) for b in BODIES.values()}
        if fk.get(f"TKFRAME_{MOON_ME_TK}_UNITS") != ["ARCSECONDS"] or fk.get(f"TKFRAME_{MOON_ME_TK}_RELATIVE") != ["MOON_PA_DE440"]:
            raise SkyDataUnavailable("moon_de440_250416.tf: unexpected MOON_ME definition")
        self._pa_to_me = tk_matrix(fk[f"TKFRAME_{MOON_ME_TK}_ANGLES"],
                                   [int(a) for a in fk[f"TKFRAME_{MOON_ME_TK}_AXES"]], ARCSEC)

    # -- files ---------------------------------------------------------------------------------------------
    def _check_files(self, verify: str) -> None:
        if verify == "none":
            return
        entries = {e["file"]: e for e in _load_manifest().get("files", [])}
        for name in REQUIRED_FILES:
            e = entries.get(name)
            if e is None:
                raise SkyDataUnavailable(f"{name} is not listed in {MANIFEST_PATH.name}")
            path = self.kernel_dir / name
            if path.stat().st_size != int(e["bytes"]):
                raise SkyDataUnavailable(f"{name}: size {path.stat().st_size} != manifest {e['bytes']}")
            if verify == "sha256" and _sha256(path) != e["sha256"]:
                raise SkyDataUnavailable(f"{name}: SHA-256 does not match the manifest")

    # -- time ----------------------------------------------------------------------------------------------
    @staticmethod
    def _et(t: SkyInstant | float) -> float:
        et = t.et if isinstance(t, SkyInstant) else float(t)
        if not (RANGE_START_ET <= et < RANGE_END_ET):
            raise SkyRangeError(f"ET {et} s is outside the validated window 1836-01-01 .. 2101-01-01 TDB")
        return et

    # -- positions -----------------------------------------------------------------------------------------
    def _ssb_state(self, spk_id: int, et: float) -> tuple[np.ndarray, np.ndarray]:
        if spk_id == SSB:
            return np.zeros(3), np.zeros(3)
        if spk_id < 11:  # barycentres 1..9 and the Sun are stored wrt the SSB
            return self.spk.state(spk_id, SSB, et)
        parent = spk_id // 100 if spk_id not in (301, 399) else EMB
        p0, v0 = self.spk.state(parent, SSB, et)
        p1, v1 = self.spk.state(spk_id, parent, et)
        return p0 + p1, v0 + v1

    def state(self, body: str, t: SkyInstant | float, center: str = "ssb") -> tuple[np.ndarray, np.ndarray]:
        """(position km, velocity km/s), ICRF, geometric, ``body`` relative to ``center`` (a body or barycentre key)."""
        et = self._et(t)
        p, v = self._ssb_state(self._spk_id(body), et)
        if center != "ssb":
            pc, vc = self._ssb_state(self._spk_id(center), et)
            p, v = p - pc, v - vc
        return p, v

    @staticmethod
    def _spk_id(key: str) -> int:
        if key in BODIES:
            return BODIES[key].spk_id
        if key in BARYCENTERS:
            return BARYCENTERS[key]
        raise KeyError(f"unknown body or barycentre {key!r}")

    def trajectory(self, body: str, center: str, times) -> np.ndarray:
        """(N, 3) float64 km positions over ``times`` (SkyInstants or ET seconds): the dated orbit line, from the
        same data as the bodies themselves (replacement for the flat circular guide in the Engine 1.0 ``frame.py``)."""
        return np.array([self.state(body, t, center)[0] for t in times], dtype=np.float64)

    # -- orientation ---------------------------------------------------------------------------------------
    def icrf_to_body(self, body: str, t: SkyInstant | float) -> np.ndarray:
        et = self._et(t)
        if body == "moon":
            phi_delta_psi, _ = self.moon_pck.angles(MOON_PA_CLASS, et)
            return self._pa_to_me @ euler_313_matrix(*phi_delta_psi)
        if body == "earth" and self.earth_policy is EarthSpinPolicy.GMST_UT:
            inst = t if isinstance(t, SkyInstant) else instant_from_et(et)
            return earth_gmst_matrix(inst.jd_tt, inst.delta_t_s)
        return self.models[body].matrix(et)

    def orientation_source(self, body: str) -> str:
        if body == "moon":
            return "MOON_ME_DE440_ME421 (moon_pa_de440_200625.bpc + moon_de440_250416.tf)"
        if body == "earth":
            if self.earth_policy is EarthSpinPolicy.GMST_UT:
                return "Earth GMST(UT1 = TT - Delta T, Espenak-Meeus) x IAU 1976 precession; no nutation/polar motion"
            return "IAU_EARTH pck00011 at TDB"
        return f"IAU_{body.upper()} pck00011"

    def moon_libration(self, t: SkyInstant | float) -> tuple[float, float]:
        """Sub-Earth point on the Moon in the ME map frame (deg lon east, deg lat): the geometric optical+physical
        libration seen from Earth's centre."""
        m = self.icrf_to_body("moon", t)
        p_moon, _ = self.state("moon", t, "earth")
        return sub_point_lon_lat(m, -p_moon)

    # -- renderer contract ---------------------------------------------------------------------------------
    def body_state(self, body: str, t: SkyInstant | float) -> C.BodyRenderState:
        info = BODIES[body]
        pos, vel = self.state(body, t)
        sun_pos, _ = self.state("sun", t)
        model = self.models[body]
        if body == "sun":
            sdir, sdist, irr = np.zeros(3), 0.0, None
        else:
            d = sun_pos - pos
            sdist = float(np.linalg.norm(d))
            sdir, irr = d / sdist, C.irradiance_w_m2(sdist)
        return C.BodyRenderState(
            body_id=info.naif_id, name=body, position_km=np.asarray(pos, np.float64),
            velocity_km_s=np.asarray(vel, np.float64), icrf_to_body=np.asarray(self.icrf_to_body(body, t), np.float64),
            radii_km=model.radii_km, flattening=C.flattening(model.radii_km), sun_direction=np.asarray(sdir, np.float64),
            sun_distance_km=sdist, irradiance_w_m2=irr, emissive=(body == "sun"), center_kind=info.center_kind,
            center_offset_bound_km=info.center_offset_bound_km,
            position_source=(f"DE440 {info.spk_id} wrt SSB" if info.center_kind == C.CENTER_BODY
                             else f"DE440 barycentre {info.spk_id} wrt SSB (planet centre within {info.center_offset_bound_km} km)"),
            orientation_source=self.orientation_source(body))

    def snapshot(self, t: SkyInstant) -> C.SkySnapshot:
        if not isinstance(t, SkyInstant):
            raise TypeError("snapshot needs a SkyInstant")
        self._et(t)
        return C.SkySnapshot(et_tdb_s=t.et, iso_tdb=t.iso_tdb(), iso_tt=t.iso_tt(), source=t.source,
                             bodies={k: self.body_state(k, t) for k in BODIES})
