"""Build static IAU body rotations at ET=0. SpiceyPy is a build-only dependency."""

import argparse, hashlib, json
from pathlib import Path
import numpy as np

PCK_URL = "https://naif.jpl.nasa.gov/pub/naif/generic_kernels/pck/pck00011.tpc"
PCK_SHA = "3dff7b1dbeceaa01f25467767d3fa25816051c85d162d1edf04acb310ee28bb1"
NAMES = """sun earth moon mars venus jupiter saturn bennu phobos ceres pluto mercury uranus neptune
deimos io europa ganymede callisto titan enceladus rhea iapetus mimas tethys dione miranda ariel
umbriel titania oberon triton charon vesta psyche pallas hygiea ryugu apophis haumea makemake eris""".split()


def build(pck, out):
    import spiceypy as sp

    if hashlib.sha256(pck.read_bytes()).hexdigest() != PCK_SHA:
        raise ValueError("Unexpected planetary constants")
    sp.kclear()
    sp.furnsh(str(pck))
    records = {}
    try:
        for name in NAMES:
            frame = "IAU_" + name.upper()
            try:
                r = sp.pxform(frame, "J2000", 0.0)
            except (
                sp.utils.exceptions.SpiceUNKNOWNFRAME,
                sp.utils.exceptions.SpiceFRAMEDATANOTFOUND,
            ):
                records[name] = None
                continue
            unit = sp.pxform("J2000", frame, 0.0) @ r
            np.testing.assert_allclose(unit, np.eye(3), atol=1e-12)
            x, y, z = r[:, 2]
            # Nominal secular prime-meridian rate, separate from true instantaneous rate.
            records[name] = dict(
                naif=sp.bodn2c(name),
                pole_ra_deg=float(np.rad2deg(np.arctan2(y, x)) % 360)
                if np.hypot(x, y) > 1e-12
                else None,
                pole_dec_deg=float(np.rad2deg(np.arcsin(z))),
                pm_rate_deg_per_day=float(sp.bodvrd(name.upper(), "PM", 3)[1][1]),
                iau_to_j2000=r.tolist(),
            )
    finally:
        sp.kclear()
    out.write_text(
        json.dumps(
            dict(kernel=PCK_URL, sha256=PCK_SHA, et_seconds=0, records=records),
            indent=2,
            allow_nan=False,
        )
        + "\n"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("pck", type=Path)
    p.add_argument("--out", type=Path, default=Path(__file__).with_suffix(".json"))
    build(**vars(p.parse_args()))
