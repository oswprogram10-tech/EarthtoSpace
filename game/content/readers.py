"""The values a condition of a journal entry, a decision or an event may ask for (``game.kernel.triggers``).

Reading only. A country is a row here and a permanent code everywhere it is stored. The two dates are marked: a condition that a date
alone can fulfil is found by ``date_alone``, because history here follows from the state and is never forced by the calendar.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from game.core.week_label import WEEKS_PER_YEAR
from game.kernel.triggers import Reader
from game.politics.laws import resolve_law_option
from game.space.tech import TECH_INDEX_BY_ID


def _people(st: Any, c: int, of: Any) -> int:
    return int(st.pop_size[np.asarray(st.region_owner_country_id)[st.pop_region_id] == c].sum())


def _knows(st: Any, c: int, of: Any) -> bool:
    t = TECH_INDEX_BY_ID.get(of["id"], -1)
    return 0 <= t < st.country_tech_owned.shape[1] and bool(st.country_tech_owned[c, t])


def _law(st: Any, c: int, of: Any) -> bool:
    opt = resolve_law_option(of["id"])
    return opt is not None and opt.group_idx < st.country_laws.shape[1] and int(st.country_laws[c, opt.group_idx]) == opt.value


READERS: dict[str, Reader] = {
    "date.year": Reader(lambda st, c, of: int(st.start_year) + int(st.current_week) // WEEKS_PER_YEAR, int, is_date=True),
    "date.weeks_played": Reader(lambda st, c, of: int(st.current_week), int, is_date=True),
    "world.era": Reader(lambda st, c, of: int(st.era), int, is_date=True),  # follows the year table while the era calendar is on
    "country.code": Reader(lambda st, c, of: str(st.country_idx_to_code[c]), str),
    "country.treasury": Reader(lambda st, c, of: float(st.country_treasury[c]), float),
    "country.prestige": Reader(lambda st, c, of: float(st.country_prestige[c]), float),
    "country.population": Reader(_people, int),
    "country.regions": Reader(lambda st, c, of: int((st.region_owner_country_id == c).sum()), int),
    "country.technology": Reader(_knows, bool, {"id": str}),
    "country.law": Reader(_law, bool, {"id": str}),
    "country.missions_launched": Reader(lambda st, c, of: int(st.country_missions_launched[c]), int),
}
