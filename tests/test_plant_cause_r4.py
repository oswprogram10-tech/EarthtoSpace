"""ETS-M4-POWER-OUTAGE-CAUSE-R4: what this week holds (fuel received, heat rejection) never passes for last week's fuel, and
"as ordered" is only said of an order that came in full.

Windows review of R3, 2035 Arcadia, W198 at 35 % fuel: A. radiators without crew in W199 stopped the generation and the screen
said "last week 0 %"; B. 4.32 of 4.5 received was called "as ordered". Its table (7 last weeks x 17 this weeks, rules on and
off) is rebuilt here and every line is held against what the week before really recorded."""

from __future__ import annotations

import copy
import html
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

from test_m5b_arcadia_ui import game_font  # noqa: E402,F401
from test_m5b_power_rules import _core, _reactor, _week  # noqa: E402
from test_plant_cause_r2 import START_WEEK  # noqa: E402

from game.core import plant_cause as pc  # noqa: E402
from game.core.constants import GOOD_ID_BY_CODE, LOCAL_ELECTRICITY, STOCKPILE_OFFSET, TIER_RADIATOR  # noqa: E402
from game.core.experiment_save import context_of  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402
from game.core.state_diff import build_state_diff  # noqa: E402

FUEL = int(GOOD_ID_BY_CODE["goods.nuclear_fuel"])
SP = FUEL - STOCKPILE_OFFSET
UNKNOWN_PAST = "지난주 투입은 이번 주 기록만으로 알 수 없음"
AS_ORDERED = "이번 주에는 주문대로 받아"


class Site:
    """Arcadia's reactor and radiators in one copy of the game."""

    def __init__(self, core):
        self.core, self.st = core, core.state
        self.r = int(self.st.region_code_to_idx["mars_arcadia"])
        self.b = _reactor(self.st, self.r)
        self.rads = [i for i in range(self.st.bldg_id.shape[0])
                     if int(self.st.bldg_region_id[i]) == self.r and int(self.st.bldg_tier[i]) == TIER_RADIATOR]
        assert self.rads

    def copy(self) -> Site:
        return Site(copy.deepcopy(self.core))

    def store(self, x: float) -> None:
        self.st.region_stockpile[self.r, SP] = x

    def money_for(self, share: float) -> None:
        st, b = self.st, self.b
        price = float(st.market_prev_price[int(st.region_market_id[self.r]), FUEL])
        need = 4.5 / 3.0 * float(st.bldg_level[b]) * float(st.bldg_employment_ratio[b])
        st.bldg_cash_reserve[b] = float(st.bldg_employed_by_prof[b].sum()) * float(st.bldg_wage_rate[b]) + share * need * price

    def rad(self, field: str, value) -> None:
        getattr(self.st, field)[self.rads] = value

    def plant(self, field: str, value) -> None:
        getattr(self.st, field)[self.b] = value

    def lines(self) -> tuple[str, ...]:
        return pc.base_lines(self.st, self.r)

    def generation_line(self) -> str:
        return next((x for x in self.lines() if x.startswith("이번 주 발전")), "")

    def generation(self) -> float:
        return float(self.st.region_local_goods[self.r, LOCAL_ELECTRICITY, 0])


PRIORS = {
    "full": lambda s: s.store(900.0),
    "35 %": lambda s: s.store(1.575),
    "50 %": lambda s: s.store(2.25),
    "96 %": lambda s: s.store(4.32),
    "nothing in store": lambda s: s.store(0.0),
    "no money": lambda s: s.money_for(0.0),
    "radiators unstaffed": lambda s: s.rad("bldg_employment_ratio", 0.0),
}
CURRENTS = {
    "same": lambda s: None,
    "half the money": lambda s: s.money_for(0.5),
    "no money": lambda s: s.money_for(0.0),
    "store 4.32": lambda s: s.store(4.32),
    "store 1": lambda s: s.store(1.0),
    "store 0": lambda s: s.store(0.0),
    "crew half": lambda s: s.plant("bldg_employment_ratio", 0.5),
    "crew 0": lambda s: s.plant("bldg_employment_ratio", 0.0),
    "level 3 to 2": lambda s: s.plant("bldg_level", 2),
    "switched off": lambda s: s.plant("bldg_throttle", 0.0),
    "bankrupt": lambda s: s.plant("bldg_is_bankrupt", 1),
    "radiators unstaffed": lambda s: s.rad("bldg_employment_ratio", 0.0),
    "radiators nearly unstaffed": lambda s: s.rad("bldg_employment_ratio", 0.1),
    "radiators bankrupt": lambda s: s.rad("bldg_is_bankrupt", 1),
    "radiators without input": lambda s: s.rad("bldg_min_input_ratio", 0.0),
    "radiators unstaffed, store 4.32": lambda s: (s.rad("bldg_employment_ratio", 0.0), s.store(4.32)),
    "radiators unstaffed, no money": lambda s: (s.rad("bldg_employment_ratio", 0.0), s.money_for(0.0)),
}


@pytest.fixture(scope="module", params=[True, False], ids=["power_rules_on", "power_rules_off"])
def last_weeks(request):
    """W198 (the week after START_WEEK) finished in seven ways, each with the input ratio it really recorded."""
    core = _core(request.param, seed=1000)
    for _ in range(START_WEEK[request.param]):
        _week(core)
    base, out = Site(core), {}
    for name, change in PRIORS.items():
        s = base.copy()
        change(s)
        _week(s.core)
        s.store(900.0)
        s.rad("bldg_employment_ratio", 1.0)
        out[name] = (s, float(s.st.bldg_min_input_ratio[s.b]))
    return out


def _case(last_weeks, prior: str, current: str) -> tuple[Site, float]:
    s0, was = last_weeks[prior]
    s = s0.copy()
    CURRENTS[current](s)
    _week(s.core)
    return s, was


def _shown_past(line: str) -> float | None:
    m = re.search(r"지난주 투입이 (?:평균 )?(\d+)%", line)
    return None if m is None else int(m[1]) / 100.0


def test_the_seven_last_weeks_are_what_they_say(last_weeks):
    rules = bool(last_weeks["full"][0].st.m5b_power)
    # rules off: the store holds 96 %, but the money set aside at the earlier price only buys 80.3 %
    assert {k: round(v, 3) for k, (_s, v) in last_weeks.items()} == {
        "full": 1.0, "35 %": 0.35, "50 %": 0.5, "96 %": 0.96 if rules else 0.803, "nothing in store": 0.0, "no money": 0.0,
        "radiators unstaffed": 1.0}


@pytest.mark.parametrize("prior", PRIORS)
def test_every_line_matches_the_recorded_weeks(last_weeks, prior):
    """All 17 this weeks: the past share is the recorded one or is not given; "as ordered" means exactly that."""
    wrong = []
    for current in CURRENTS:
        s, was = _case(last_weeks, prior, current)
        line, past = s.generation_line(), _shown_past(s.generation_line())
        order, got = float(s.st.bldg_submitted_in_qty[s.b].sum()), float(s.st.bldg_alloc_in_qty[s.b].sum())
        if past is not None and abs(past - was) > 0.00501:
            wrong.append((current, "past", past, was))
        if past is not None and "때문" in line and was >= pc.FULL:
            wrong.append((current, "blamed a full week", past, was))
        if AS_ORDERED in line and not (order > 0.0 and got == order):
            wrong.append((current, "as ordered", got, order))
        if "발전소에 필요한 양의" in line and float(s.st.bldg_efficiency[s.b]) >= pc.FULL:
            wrong.append((current, "heat", float(s.st.bldg_efficiency[s.b])))
        if float(s.st.region_local_goods[s.r, LOCAL_ELECTRICITY, 3]) > 0.0 and not line:
            wrong.append((current, "silent in a short week"))
    assert not wrong, wrong


# ------------------------------------------------------------------------------------------------ the two counterexamples
@pytest.mark.parametrize("prior", ["35 %", "96 %", "full"])
def test_a_generation_stopped_by_the_radiators_is_not_blamed_on_last_weeks_fuel(last_weeks, prior, tmp_path):
    s, was = _case(last_weeks, prior, "radiators unstaffed")
    assert was > 0.3 and s.generation() == 0.0 and float(s.st.bldg_alloc_in_qty[s.b].sum()) > 0.0
    line = s.generation_line()
    assert _shown_past(line) is None and UNKNOWN_PAST in line
    assert line.startswith("이번 주 발전 0, 수요 ") and "이번 주 방열이 발전소에 필요한 양의 0%였음" in line
    back = load_simulation(save_simulation(s.core, tmp_path / "a.sav"), experiment=context_of(s.core))
    assert pc.base_lines(back.state, s.r) == s.lines()


def test_a_dark_week_with_working_radiators_still_proves_no_fuel(last_weeks):
    for prior in ("nothing in store", "no money"):
        s, _was = _case(last_weeks, prior, "same")
        assert s.generation() == 0.0 and float(s.st.bldg_efficiency[s.b]) == 1.0
        assert _shown_past(s.generation_line()) == 0.0 and "발전소에 필요한 양의" not in s.generation_line()


def test_4_32_of_4_5_is_not_as_ordered(last_weeks, tmp_path):
    s, _was = _case(last_weeks, "35 %", "store 4.32")
    order, got = float(s.st.bldg_submitted_in_qty[s.b].sum()), float(s.st.bldg_alloc_in_qty[s.b].sum())
    line = s.generation_line()
    assert order == pytest.approx(4.5) and _shown_past(line) == 0.35 and AS_ORDERED not in line
    if got == pytest.approx(4.32):  # 96 %: above the running line, so the plant has no line of its own
        assert "이번 주 핵연료 주문 4.5 중 4.32 받음(다음 주 발전에 쓰임)" in line and len(s.lines()) == 1
    else:  # rules off: the price cut the receipt further, the plant's own line gives the amounts
        assert any("주문 4.5 중" in x for x in s.lines()[1:])
    back = load_simulation(save_simulation(s.core, tmp_path / "b.sav"), experiment=context_of(s.core))
    assert pc.base_lines(back.state, s.r) == s.lines()


def test_a_tiny_shortfall_is_never_rounded_into_a_full_order(last_weeks):
    s, _was = _case(last_weeks, "35 %", "same")
    k = next(k for k in range(4) if int(s.st.bldg_in_good_ids[s.b, k]) == FUEL)
    s.st.bldg_submitted_in_qty[s.b, k], s.st.bldg_alloc_in_qty[s.b, k], s.st.bldg_min_input_ratio[s.b] = 4.5, 4.49996, 0.99999
    assert AS_ORDERED not in s.generation_line() and "주문 4.5 중 4.49996 받음" in s.generation_line()
    s.st.bldg_submitted_in_qty[s.b, k], s.st.bldg_alloc_in_qty[s.b, k] = 450.0, 449.7
    assert "주문 450 중 449.7 받음" in s.generation_line()


def test_zero_percent_is_only_written_for_zero(last_weeks):
    s, _was = _case(last_weeks, "35 %", "same")
    s.st.region_local_goods[s.r, LOCAL_ELECTRICITY, 0] *= 0.004 / 0.35
    assert "지난주 투입이 1% 미만이었기 때문" in s.generation_line()


def test_a_plant_finished_this_week_is_no_sign_of_missing_heat_rejection(last_weeks):
    """Its heat rejection was never counted (it was not there in stage 2), so its stored 0 says nothing."""
    s, _was = _case(last_weeks, "full", "same")
    st, b = s.st, s.b
    for name in ("bldg_submitted_in_qty", "bldg_alloc_in_qty"):
        getattr(st, name)[b] = 0.0
    st.bldg_expected_wages[b] = st.bldg_efficiency[b] = st.bldg_min_input_ratio[b] = 0.0
    st.region_local_goods[s.r, LOCAL_ELECTRICITY] = (0.0, 190.0, 1.0, 1.0)
    line = s.generation_line()
    assert "발전 0, 수요 190" in line and "발전소에 필요한 양의" not in line and _shown_past(line) is None


# ------------------------------------------------------------------------------------------------ the panel at 100 % and 125 %
SIZES = ((520, 700), (260, 700), (260, 260))


def measure() -> list[dict]:
    """Both counterexamples on the screen, before and after a save and load."""
    from tempfile import TemporaryDirectory

    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    import m46_1836_closeout_r2_23 as r2

    from game.ui.panels.region_inspector import RegionInspectorPanel

    core = _core(True, seed=42)
    for _ in range(3):
        core.step_week()
    base = Site(core)
    base.store(1.575)
    base.core.step_week()
    base.store(900.0)
    rows = []
    for case in ("radiators unstaffed", "store 4.32"):
        s = base.copy()
        CURRENTS[case](s)
        s.core.step_week()
        with TemporaryDirectory() as d:
            back = load_simulation(save_simulation(s.core, Path(d) / "ui.sav"), experiment=context_of(s.core))
        for loaded, c in ((False, s.core), (True, back)):
            diff = build_state_diff(c, player_country_id=int(c.state.region_owner_country_id[s.r]))
            for w, h in SIZES:
                panel = RegionInspectorPanel()
                panel.update_state(diff)
                panel.resize(w, h)
                panel.show()
                app.processEvents()
                panel._tabs.setCurrentIndex(0)
                panel.set_selected_region(s.r)
                m = r2.overview_metrics(panel)
                m.pop("tabs")
                rows.append({"scale": os.environ.get("QT_SCALE_FACTOR", "1"), "case": case, "loaded": loaded, "size": [w, h],
                             "text": html.unescape(panel.overview_text()), "label_width": panel._overview_lbl.width(),
                             "viewport_width": panel._overview_scroll.viewport().width(), **m})
                panel.close()
                panel.deleteLater()
                app.processEvents()
    return rows


def check(rows: list[dict]) -> None:
    assert len(rows) == 12
    for x in rows:
        assert x["label_height"] == x["needed"] > 0 and x["full_height"] and x["last_line_reachable"], x
        assert not x["hbar_visible"] and x["label_width"] <= x["viewport_width"], x
        if x["case"] == "store 4.32":
            assert "주문 4.5 중 4.32 받음(다음 주 발전에 쓰임)" in x["text"] and AS_ORDERED not in x["text"], x
            assert "지난주 투입이 35%" in x["text"], x
        else:
            assert "이번 주 발전 0" in x["text"] and UNKNOWN_PAST in x["text"] and "지난주 투입이" not in x["text"], x
            assert "이번 주 방열이 발전소에 필요한 양의 0%였음" in x["text"], x


@pytest.fixture
def font_ready(game_font):  # noqa: F811
    pytest.importorskip("PySide6")


def test_both_cases_on_the_screen_at_100_percent(font_ready):
    check(measure())


def test_both_cases_on_the_screen_at_125_percent_in_its_own_process():
    """QT_SCALE_FACTOR must be set before Qt starts, so this runs the same check in a fresh process."""
    pytest.importorskip("PySide6")
    env = dict(os.environ, QT_SCALE_FACTOR="1.25", QT_QPA_PLATFORM="offscreen")
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(ROOT), env.get("PYTHONPATH", "")) if p)
    res = subprocess.run([sys.executable, str(Path(__file__))], cwd=ROOT, env=env, capture_output=True, text=True,
                         timeout=600)
    assert res.returncode == 0, res.stdout[-2000:] + res.stderr[-2000:]
    rows = [json.loads(ln) for ln in res.stdout.splitlines() if ln.startswith("{")]
    assert rows and all(x["scale"] == "1.25" for x in rows)
    check(rows)


if __name__ == "__main__":
    for item in measure():
        print(json.dumps(item))
