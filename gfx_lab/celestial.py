"""Display-only body frames and lighting parameters; never step simulation time."""

import json
from pathlib import Path
import numpy as np

POLES = json.loads(Path(__file__).with_name("poles.json").read_text())["records"]
# IAU +X prime, +Y east, +Z north -> viewer +Z prime, +X east, +Y north.
PERM = np.eye(3)[[1, 2, 0]]
FRAMES = {
    body: PERM @ np.array(p["iau_to_j2000"]) @ PERM.T for body, p in POLES.items() if p
}
IDENTITY = np.eye(3)


def rotation(body, enabled):
    # Keep Earth geodetic in this inspection mode. Map patches, labels,
    # navigation and cursor anchors use the same geographic camera.
    if not enabled or body == "earth":
        return IDENTITY
    return FRAMES.get(body, IDENTITY)


# RGB atmosphere tint, specular weight, exponent, projected-radius multiplier.
# Artistic choices, not spectral measurements. Never coarsen the legacy LOD.
PROFILES = {
    "earth": ((0, 0, 0), 0.18, 64, 1.0),
    "moon": ((0, 0, 0), 0.019, 13, 1.1),
    "mars": ((0.32, 0.13, 0.07), 0.026, 17, 1.1),
    "venus": ((0.93, 0.65, 0.3), 0.23, 28, 1.0),
    "mercury": ((0, 0, 0), 0.017, 15, 1.0),
    "saturn": ((0.50, 0.39, 0.24), 0.09, 21, 1.3),
    "jupiter": ((0.42, 0.33, 0.3), 0.11, 22, 1.1),
    "uranus": ((0.15, 0.51, 0.55), 0.12, 27, 1.0),
    "neptune": ((0.12, 0.23, 0.61), 0.14, 32, 1.0),
    "ceres": ((0, 0, 0), 0.018, 11, 1.12),
    "pluto": ((0.11, 0.16, 0.21), 0.057, 23, 1.13),
    "bennu": ((0, 0, 0), 0.008, 10, 1.5),
    "ryugu": ((0, 0, 0), 0.006, 8, 1.5),
    "phobos": ((0, 0, 0), 0.01, 12, 1.6),
    "haumea": ((0, 0, 0), 0.11, 35, 1.65),
    "sun": ((0, 0, 0), 0, 1, 1.0),
}
