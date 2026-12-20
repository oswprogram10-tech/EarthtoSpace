"""ETS-M4-6: 1836 Belgium playable pilot (opt-in, OFF by default).

The 1836 world layer already names Belgium's eight provinces (86 pieces) as read-only historical states
(assets/maps/history/bindings/EUR/state_binding_1836.json, entity "BELGIUM", link "readonly"). This pilot
makes that one country playable in a separate scenario file, data/scenario_1836_belgium_pilot.json, built by
``tools/build_scenario_1836.py --belgium-pilot`` from data/history/1836/belgium_pilot.json:

  - the default data/scenario_1836.json (six countries) is not changed, byte for byte;
  - the pilot file is the default scenario plus BEL appended at the end: every existing country, market,
    region, pop and building keeps its id and permanent UID; BEL's eight regions use the binding's codes, so
    their permanent region UIDs are the binding's (crc32 of the code, e.g. 397321009 for Antwerp);
  - the scenario is offered in the start dialog only when ETS_M46_BELGIUM_PILOT=1, and a save that contains
    BEL is opened only in such a session;
  - the map files are not changed: in a session whose running game has these play regions, the read-only
    binding rows with the same code and uid are linked to them in memory (``promote_bindings``).

Nothing here is a simulation rule: the pilot uses the existing market, AI, production and save code.
"""

from __future__ import annotations

import os
from dataclasses import replace

ENV_FLAG = "ETS_M46_BELGIUM_PILOT"
SCENARIO_ID = "scenario_1836_belgium_pilot"
SCENARIO_FILE = "scenario_1836_belgium_pilot.json"
COUNTRY_CODE = "BEL"
DISPLAY_ENTITY = "BELGIUM"
# The read-only binding rows of the 1836 EUR team file that the pilot plays (code -> permanent region uid).
STATE_UIDS = {
    "hist1836.EUR.BEL_ANTWERP": 397321009,
    "hist1836.EUR.BEL_BRABANT": 2072442251,
    "hist1836.EUR.BEL_EAST_FLANDERS": 1475449333,
    "hist1836.EUR.BEL_HAINAUT": 153412883,
    "hist1836.EUR.BEL_LIEGE": 650574517,
    "hist1836.EUR.BEL_LIMBURG": 2126415520,
    "hist1836.EUR.BEL_NAMUR": 1820730774,
    "hist1836.EUR.BEL_WEST_FLANDERS": 11319579,
}
STATE_CODES = tuple(sorted(STATE_UIDS))
REFUSE_LOAD_KO = ("벨기에 플레이 파일럿(M4-6 시험판) 저장입니다. ETS_M46_BELGIUM_PILOT=1 로 시작한 세션에서만 "
                  "열 수 있습니다")


def enabled() -> bool:
    """The start dialog offers the pilot scenario only with ETS_M46_BELGIUM_PILOT=1."""
    return os.environ.get(ENV_FLAG, "") == "1"


def has_pilot_country(country_codes) -> bool:
    return COUNTRY_CODE in {str(c) for c in country_codes}


def load_refusal(country_codes) -> str:
    """"" when a loaded game may replace the running one, else the reason (a BEL save in an OFF session)."""
    if has_pilot_country(country_codes) and not enabled():
        return REFUSE_LOAD_KO
    return ""


def promoted_uids(game_codes: dict[str, int]) -> set[int]:
    """Play-region uids of the running game that are pilot states with the binding's own uid."""
    return {int(u) for c, u in game_codes.items() if STATE_UIDS.get(str(c)) == int(u)}


def promote_bindings(bindings, game_codes: dict[str, int]):
    """The year's bindings with each read-only pilot row whose code and uid equal a play region of the running
    game shown as linked to it (in memory only; the approved files are unchanged). Other rows are untouched."""
    if bindings is None:
        return None
    up = promoted_uids(game_codes)
    if not up:
        return bindings
    states = tuple(replace(s, link="game") if (s.kind == "state" and s.link == "readonly" and s.region_uid in up
                                               and game_codes.get(s.code) == s.region_uid) else s
                   for s in bindings.states)
    return replace(bindings, states=states)


__all__ = ["COUNTRY_CODE", "DISPLAY_ENTITY", "ENV_FLAG", "SCENARIO_FILE", "SCENARIO_ID", "STATE_CODES", "STATE_UIDS",
           "enabled", "has_pilot_country", "load_refusal", "promote_bindings", "promoted_uids"]
