"""Dated sky (ETS-M5D-DATED-SKY-R1): Sun, eight planets and the Moon at real dates, from JPL DE440 + NAIF PCK/FK.

Independent API only. Nothing in the game imports this package yet; no screen hookup, no default activation.
Kernels are local files (``EARTHTOSPACE_SKY_KERNEL_DIR``), never downloaded by the game.
"""

from .contract import BodyRenderState, SkySnapshot, engine_body_to_world, engine_world_m
from .orientation import EarthSpinPolicy
from .provider import BODIES, SkyDataUnavailable, SkyProvider, SkyRangeError
from .timescale import (REFERENCE_POLICY, SkyInstant, instant_from_et, instant_from_game_week,
                        instant_from_tdb_calendar, week_of_hud_label)

__all__ = ["BODIES", "BodyRenderState", "EarthSpinPolicy", "SkyDataUnavailable", "SkyInstant", "SkyProvider",
           "REFERENCE_POLICY", "SkyRangeError", "SkySnapshot", "engine_body_to_world", "engine_world_m",
           "instant_from_et", "instant_from_game_week", "instant_from_tdb_calendar", "week_of_hud_label"]
