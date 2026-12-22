"""ETS-M4-TECH-ERA-EVIDENCE-R1: the evidence table says only what its sources say, and the gaps it reports are real."""

from __future__ import annotations

import importlib.util
import json
import re
from collections import Counter
from pathlib import Path

from game.core.engine import SimulationCore

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("m4_tech_era", ROOT / "tools" / "m4_tech_era_evidence.py")
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


def test_committed_table_is_the_current_data():
    assert tool.CSV_PATH.read_text(encoding="utf-8-sig") == tool.table()
    rows = tool.rows()
    assert len(rows) == 124 and [r["번호"] for r in rows] == list(range(1, 125))
    for column in ("영구 ID", "정확한 선행 ID", "개별 비용"):  # not one of them is approved, and the table does not pretend
        assert {r[column] for r in rows} == {"빈칸"}
    grade = {era: Counter(r["선행 근거"][0] for r in rows if r["시대"] == era) for era in range(1, 7)}
    assert {e: dict(c) for e, c in grade.items()} == {1: {"D": 18}, 2: {"D": 18}, 3: {"D": 18, "B": 2},
                                                     4: {"A": 8, "D": 10, "B": 6}, 5: {"A": 12, "D": 6, "B": 2, "C": 3},
                                                     6: {"D": 18, "C": 3}}


def test_link_sentences_are_the_design_text():
    text = (ROOT / "docs" / "design" / "master_design_v4.1.md").read_text(encoding="utf-8").replace("\\", "")
    links = json.loads((tool.FOLDER / "design_links.json").read_text(encoding="utf-8"))["links"]
    design = {r["review_key"]: r for r in tool.load_registry()["rows"]}
    assert set(links) == {k for k, r in design.items() if r["v36_military_addition"] is not None}
    for k, ln in links.items():
        own = re.search(re.escape(design[k]["name_ko"]) + r" — ([^①-⑯]*)", text)
        assert own and own[1].startswith(ln["phrase"]), k
        for other in ln["named"]:
            assert design[other]["name_ko"] in ln["phrase"] and design[other]["era"] <= design[k]["era"], (k, other)


def test_1836_can_research_nothing_and_the_default_game_never_changes_era(monkeypatch):
    facts = tool.scenarios()
    assert facts["scenario_1836"]["era"] == 1 and set(facts["scenario_1836"]["researchable_per_country"]) == {0}
    assert all(min(facts[s]["researchable_per_country"]) > 0 for s in ("scenario_1957", "scenario_2035"))
    assert len(facts["scenario_1836"]["building_types"]) == 6 and len(facts["scenario_1836"]["market_goods_made"]) == 11
    monkeypatch.delenv("ETS_M4_ERA_CALENDAR", raising=False)  # the separate opt-in candidate, if it is merged as well
    core = SimulationCore.load_scenario(ROOT / "data" / "scenario_1836.json")
    core.state.current_week = 52 * (1870 - 1836) - 1
    core.step_week()
    core.step_week()
    assert int(core.state.era) == 1  # 1870 has come, and the scenario's era stays
