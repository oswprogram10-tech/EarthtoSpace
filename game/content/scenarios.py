"""The scenarios a new game can be started from (ETS-20-E01).

A scenario is a definition with a permanent id, its file in ``data/`` and its name on the start screen. The start screen asks
``offered`` and knows no scenario itself, so another scenario is another definition: here, or in a data pack of a module set
(``game.content.host.catalogs``).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from game.kernel.catalog import Catalog, Definition, Schema

DEFAULT_FILE = "data/scenario_2035.json"  # what the program starts with when nobody chose

SCHEMA = Schema("scenario", required={"file": str, "label": str, "order": int}, optional={"offer": str})

SCENARIOS = Catalog(SCHEMA, (
    Definition("scenario", "scenario_2035", {"order": 10, "file": "scenario_2035.json", "label": "2035년 태양계 산업화 (M2/M3)"}),
    Definition("scenario", "scenario_1957", {"order": 20, "file": "scenario_1957.json", "label": "1957년 냉전 우주 경쟁 (M3)"}),
    Definition("scenario", "scenario_1836", {"order": 30, "file": "scenario_1836.json",
                                             "label": "1836년 지구 지도 시작 (M4-2 시험판, 6개국)"}),
    # M4-6: opt-in only (ETS_M46_BELGIUM_PILOT=1), never by default
    Definition("scenario", "scenario_1836_belgium_pilot", {
        "order": 40, "file": "scenario_1836_belgium_pilot.json", "offer": "belgium_pilot",
        "label": "1836년 벨기에 플레이 파일럿 (M4-6 시험판, 7개국)"}),
))


def _belgium_pilot() -> bool:
    from game.history import belgium_pilot

    return belgium_pilot.enabled()


OFFERS: dict[str, Callable[[], bool]] = {"belgium_pilot": _belgium_pilot}  # who decides about a scenario with an "offer"


@dataclass(frozen=True)
class StartChoice:
    """One line of the start screen."""

    label: str
    path: Path
    variant: str = ""  # start variant of ``SimulationCore.load_scenario(m5b_settlement=...)``; "" = the normal start


def offered(folder: str | Path, catalog: Catalog = SCENARIOS) -> list[StartChoice]:
    """The starts to choose from, in their order: the scenarios whose file is in ``folder``, then the settlement test starts."""
    folder, out = Path(folder), []
    for d in sorted(catalog, key=lambda d: (d.data["order"], d.id)):
        gate = OFFERS.get(d.data["offer"], lambda: False) if "offer" in d.data else lambda: True
        path = folder / d.data["file"]
        if gate() and path.exists():
            out.append(StartChoice(d.data["label"], path))
    from game.space import settlement  # M5-B: opt-in only (ETS_M5B_SETTLEMENT=1), never by default

    p2035 = folder / "scenario_2035.json"
    if settlement.env_offered() and p2035.exists():
        # Shackleton (uncrewed start), Arcadia (normal start + passengers)
        out.extend(StartChoice(site.label, p2035, site.variant) for site in settlement.SITES)
    return out
