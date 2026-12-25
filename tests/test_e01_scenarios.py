"""ETS-20-E01: the start screen offers what the catalog holds, and nothing else decides about it."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from game.content.scenarios import DEFAULT_FILE, SCENARIOS, offered
from game.kernel.catalog import Definition
from game.kernel.errors import RegistrationError
from game.space.settlement import SITES

ROOT = Path(__file__).resolve().parents[1]
STOCK = [("2035년 태양계 산업화 (M2/M3)", "scenario_2035.json"), ("1957년 냉전 우주 경쟁 (M3)", "scenario_1957.json"),
         ("1836년 지구 지도 시작 (M4-2 시험판, 6개국)", "scenario_1836.json")]


@pytest.fixture(autouse=True)
def _no_test_starts(monkeypatch):
    for name in ("ETS_M46_BELGIUM_PILOT", "ETS_M5B_SETTLEMENT"):
        monkeypatch.delenv(name, raising=False)


def _shown(**kw):
    return [(c.label, c.path.name) for c in offered(ROOT / "data", **kw)]


def test_the_starts_of_1_0_in_their_order():
    assert _shown() == STOCK and (ROOT / DEFAULT_FILE).is_file()
    assert all(c.variant == "" for c in offered(ROOT / "data"))


def test_every_registered_scenario_is_a_real_file_with_that_id():
    for d in SCENARIOS:
        assert json.loads((ROOT / "data" / d.data["file"]).read_text(encoding="utf-8"))["scenario_id"] == d.id


def test_the_test_starts_come_last_and_only_when_asked_for(monkeypatch):
    monkeypatch.setenv("ETS_M46_BELGIUM_PILOT", "1")
    monkeypatch.setenv("ETS_M5B_SETTLEMENT", "1")
    got = offered(ROOT / "data")
    assert [c.path.name for c in got[:4]] == [n for _l, n in STOCK] + ["scenario_1836_belgium_pilot.json"]
    assert [(c.label, c.path.name, c.variant) for c in got[4:]] == [(s.label, "scenario_2035.json", s.variant) for s in SITES]


def test_another_scenario_is_another_definition_and_the_start_screen_shows_it(tmp_path, monkeypatch):
    extra = Definition("scenario", "mod.demo", {"order": 5, "file": "demo.json", "label": "시험용 시나리오"}, "mod.demo")
    more = SCENARIOS.plus([extra])
    assert _shown(catalog=more) == STOCK  # its file is not there: not offered
    for name in ("scenario_2035.json", "demo.json"):
        shutil.copy(ROOT / "data/m1_scenario.json", tmp_path / name)
    assert [(c.label, c.path.name) for c in offered(tmp_path, more)] == [("시험용 시나리오", "demo.json"), STOCK[0]]
    assert [d.id for d in more.without("mod.demo")] == [d.id for d in SCENARIOS]  # removed again: as before

    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from game.ui import country_select

    QApplication.instance() or QApplication([])
    monkeypatch.setattr(country_select, "offered", lambda folder: offered(folder, more))
    d = country_select.CountrySelectDialog(scenario_path=tmp_path / "scenario_2035.json")
    assert [d._scen_combo.itemText(i) for i in range(d._scen_combo.count())] == ["시험용 시나리오", STOCK[0][0]]


@pytest.mark.parametrize("data", [{"file": "x.json", "label": "이름"}, {"file": 3, "label": "이름", "order": 1},
                                  {"file": "x.json", "label": "이름", "order": 1, "run": "os.system"}])
def test_an_incomplete_or_strange_definition_is_refused(data):
    with pytest.raises(RegistrationError):
        SCENARIOS.plus([Definition("scenario", "mod.bad", data, "mod.bad")])
