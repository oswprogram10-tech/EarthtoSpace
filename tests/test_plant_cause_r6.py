"""ETS-M4-POWER-OUTAGE-CAUSE-R6: which side of 1 % and of 95 % a plant was on is read from the amounts, not from the rounded
ratio, and is left open where the stored float32 cannot tell.

Windows review of R5, 2035 Arcadia, seed 1000: 0.044999982 of 4.5 (0.9999996 %) was shown as 1 % in both weeks; 4.275 of 4.5
(exactly 95 %, stored as 0.949999988) was told "it had no money and ordered less than it needs"."""

from __future__ import annotations

import html
import json
import math
import os
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

from test_m5b_arcadia_ui import game_font  # noqa: E402,F401
from test_m5b_power_rules import _core, _week  # noqa: E402
from test_plant_cause_r4 import AS_ORDERED, FUEL, Site  # noqa: E402

from game.core import plant_cause as pc  # noqa: E402
from game.core.constants import LOCAL_ELECTRICITY  # noqa: E402
from game.core.experiment_save import context_of  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402
from game.core.state_diff import build_state_diff  # noqa: E402

ORDERED_LESS = "돈이 모자라 필요한 양보다 적게 주문"
STORE = "창고 재고가 주문보다 적었음"
EDGE_1 = "(저장 정밀도로는 바로 아래와 구분 안 됨)"  # R7: the line says "1% 경계" first, as the 95 % one does
EDGE_95_NOW = "이번 주 투입이 95% 가동 기준의 경계(저장 정밀도로는 바로 아래와 구분 안 됨)"
EDGE_95_PAST = "지난주 투입이 95% 가동 기준의 경계였음(저장 정밀도로는 바로 아래와 구분 안 됨)"


@pytest.fixture(scope="module")
def w197():
    out = {}
    for rules in (True, False):
        core = _core(rules, seed=1000)
        for _ in range(197):
            _week(core)
        out[rules] = Site(core)
    return out


def _plant_line(s: Site) -> str:
    return next((x for x in s.lines() if x.startswith(s.st.bldg_display_names[s.b] + ":")), "")


def _slot(s: Site) -> int:
    return next(k for k in range(4) if int(s.st.bldg_in_good_ids[s.b, k]) == FUEL)


# store at the start of W198, what W198 says of its own input, what W199 says of last week's
BOUNDARIES = {
    "zero": (0.0, "이번 주 투입 0% →", "지난주 투입이 0%였기 때문."),
    "a trace": (0.000018, "이번 주 투입 1% 미만 →", "지난주 투입이 1% 미만이었기 때문."),
    "review, just below 1 %": (0.044999982, "이번 주 투입 1% 미만 →", "지난주 투입이 1% 미만이었기 때문."),
    "last number below 1 %": (math.nextafter(0.045, 0.0), "이번 주 투입 1% 미만 →", "지난주 투입이 1% 경계였기 때문" + EDGE_1),
    "exactly 1 %": (0.045, "이번 주 투입 1% →", "지난주 투입이 1% 경계였기 때문" + EDGE_1),
    "just above 1 %": (0.0450001, "이번 주 투입 1% →", "지난주 투입이 1%였기 때문."),
    "just below 95 %": (4.2749, "이번 주 투입 95% 미만 →", "지난주 투입이 95% 미만이었기 때문."),
    "last number below 95 %": (math.nextafter(4.275, 0.0), "이번 주 투입 95% 미만 →", EDGE_95_PAST),
    "exactly 95 %": (4.275, "", EDGE_95_PAST),
    "just above 95 %": (4.2751, "", ""),
    "review, almost all": (4.499999999999999, "", ""),
    "all": (4.5, "", ""),
    "more than ordered in store": (math.nextafter(4.5, 9.0), "", ""),
}


@pytest.mark.parametrize("case", BOUNDARIES)
def test_the_real_weeks_at_every_boundary(w197, case, tmp_path):
    """Rules on, where the receipt is the store; order and need are 4.5."""
    store, now, past = BOUNDARIES[case]
    s = w197[True].copy()
    s.store(store)
    _week(s.core)
    got = float(s.st.bldg_alloc_in_qty[s.b, _slot(s)])
    assert got == min(store, 4.5) and float(s.st.bldg_submitted_in_qty[s.b, _slot(s)]) == 4.5
    line = _plant_line(s)
    assert line.startswith(f"{s.st.bldg_display_names[s.b]}: {now}") if now else line == ""
    if now:  # the store was short; the plant had the money and ordered all it needs
        assert STORE in line and ORDERED_LESS not in line and "필요량" not in line
    for week in (198, 199):
        back = load_simulation(save_simulation(s.core, tmp_path / f"{week}.sav"), experiment=context_of(s.core))
        assert pc.base_lines(back.state, s.r) == s.lines()
        if week == 198:
            s.store(900.0)
            _week(s.core)
    line = s.generation_line()
    assert past in line and bool(line) == bool(past)
    assert AS_ORDERED in line or not past


@pytest.mark.parametrize("case", ["zero", "a trace", "review, just below 1 %", "exactly 1 %"])
def test_the_small_ones_without_the_power_rules(w197, case):
    store, now, past = BOUNDARIES[case]
    s = w197[False].copy()
    s.store(store)
    _week(s.core)
    assert now in _plant_line(s) and STORE in _plant_line(s)
    s.store(900.0)
    _week(s.core)
    assert past in s.generation_line()


# ------------------------------------------------------------------------------------------------ order, need and receipt apart
def _set(s: Site, *, order: float, got: float, need: float = 4.5, crew_moved: bool = False) -> str:
    """The finished week as the engine would leave it: the ratio is the float32 of received / needed."""
    st, b, k = s.st, s.b, _slot(s)
    assert need == 4.5 and float(st.bldg_in_qty_per_lvl[b, k]) * float(st.bldg_level[b]) == 4.5
    st.bldg_submitted_in_qty[b, k], st.bldg_alloc_in_qty[b, k] = order, got
    st.bldg_min_input_ratio[b] = np.float32(min(1.0, got / need))
    st.bldg_employment_ratio[b] = 0.75 if crew_moved else 1.0
    return _plant_line(s)


def test_ordered_less_is_only_said_of_an_order_below_the_need(w197):
    s = w197[True].copy()
    line = _set(s, order=4.0, got=3.9)  # 97.5 % of the order, 86.7 % of the need
    assert ORDERED_LESS in line and "주문 4 중 3.9 받음, 핵연료 필요량 4.5" in line and "이번 주 투입 87%" in line
    line = _set(s, order=4.0, got=4.0)
    assert ORDERED_LESS in line and "주문 4 중 4 받음, 핵연료 필요량 4.5" in line
    line = _set(s, order=4.0, got=2.0)  # both short: the receipt's own cause, and the need beside it
    assert ORDERED_LESS not in line and "주문 4 중 2 받음" in line and "핵연료 필요량 4.5" in line
    line = _set(s, order=4.5, got=4.0)
    assert ORDERED_LESS not in line and "필요량" not in line and "주문 4.5 중 4 받음" in line
    assert _set(s, order=4.275, got=4.275) == ""  # a cut order that still gives 95 % of the need: the plant runs
    assert ORDERED_LESS in _set(s, order=4.2749, got=4.2749)


def test_a_real_order_cut_by_money_names_the_need(w197):
    s = w197[True].copy()
    s.money_for(0.5)
    _week(s.core)
    assert float(s.st.bldg_submitted_in_qty[s.b, _slot(s)]) == pytest.approx(2.25)
    assert "핵연료 주문 2.25 중" in _plant_line(s) and "핵연료 필요량 4.5" in _plant_line(s)


def test_when_the_crew_moved_after_production_the_line_itself_stays_open(w197):
    """The need can no longer be worked out: only what the stored figures prove is said."""
    s = w197[True].copy()
    line = _set(s, order=4.5, got=4.275, crew_moved=True)
    assert EDGE_95_NOW in line and "핵연료 주문 4.5 중 4.275 받음" in line
    assert not any(x in line for x in (ORDERED_LESS, STORE, "모자람", "줄어듦"))
    below = _set(s, order=4.5, got=math.nextafter(4.275, 0.0), crew_moved=True)  # below 95 % even of the order
    assert "이번 주 투입 95% 미만" in below and EDGE_95_NOW not in below and ORDERED_LESS not in below
    assert "이번 주 투입 1% 경계" + EDGE_1 in _set(s, order=4.5, got=0.045, crew_moved=True)
    assert "이번 주 투입 1% 미만 →" in _set(s, order=4.5, got=0.044999982, crew_moved=True)
    assert "이번 주 투입 87%" in _set(s, order=4.0, got=3.9, crew_moved=True)


def test_no_side_is_ever_the_wrong_one(w197):
    """Amounts closer and closer to 1 % and 95 % from both sides, against exact arithmetic."""
    s = w197[True].copy()
    st, b, slots = s.st, s.b, [_slot(s)]
    rng = np.random.default_rng(3)
    left_open = 0
    for limit in (0.01, 0.95):
        for _ in range(1500):
            got = float(limit * 4.5 * (1.0 + rng.choice([-1.0, 1.0]) * 10.0 ** -rng.uniform(2.5, 16.5)))
            truth = Fraction(repr(got)) >= Fraction(repr(limit)) * Fraction(9, 2)
            _set(s, order=4.5, got=got)
            assert pc._reaches(st, b, slots, limit) is truth, got
            _set(s, order=4.5, got=got, crew_moved=True)
            assert pc._reaches(st, b, slots, limit) in (truth, None), got
            stored = float(st.bldg_min_input_ratio[b])  # all that is left of it a week later
            _set(s, order=4.5, got=4.5)
            past = pc._share_reaches(st, [b], stored, limit)
            assert past in (truth, None), got
            left_open += past is None
            if abs(got / 4.5 / limit - 1.0) > 2e-7:
                assert past is truth, got
    assert left_open > 100


# ------------------------------------------------------------------------------------------------ no data
def test_without_data_nothing_is_claimed(w197):
    s = w197[True].copy()
    st, b = s.st, s.b
    st.bldg_submitted_in_qty[b] = st.bldg_alloc_in_qty[b] = 0.0
    st.bldg_min_input_ratio[b] = st.bldg_expected_wages[b] = st.bldg_efficiency[b] = 0.0
    st.region_local_goods[s.r, LOCAL_ELECTRICITY] = (0.0, 190.0, 1.0, 1.0)
    text = " ".join(s.lines())
    assert "이번 주 주문 없음" in text and "기록만으로 알 수 없음" in text
    assert not any(x in text for x in ("지난주 투입이", "경계", ORDERED_LESS, "필요량", "살 돈이 없어"))
    assert pc._need(st, b, pc._input_slots(st, b)) is None and pc._need(st, b, []) is None
    st.region_local_goods[s.r, LOCAL_ELECTRICITY] = 0.0
    assert "기록만으로 알 수 없음" in s.generation_line() and "때문" not in s.generation_line()  # nothing made, no reason named
    st.current_week = 0
    assert s.lines() == ()


def test_a_receipt_too_small_for_the_stored_ratio_is_no_zero(w197):
    s = w197[True].copy()
    line = _set(s, order=4.5, got=1e-60)
    assert float(s.st.bldg_min_input_ratio[s.b]) == 0.0
    assert "이번 주 투입 1% 미만" in line and "주문 4.5 중 0.001 미만 받음" in line
    assert "이번 주 투입 0%" in _set(s, order=4.5, got=0.0)


# ------------------------------------------------------------------------------------------------ the panel at 100, 125, 150 %
UI = {"below 1 %": 0.044999982, "exactly 1 %": 0.045, "below 95 %": math.nextafter(4.275, 0.0), "exactly 95 %": 4.275}


def measure() -> list[dict]:
    """The week itself and the week after, for each case."""
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    import m46_1836_closeout_r2_23 as r2

    from game.ui.panels.region_inspector import RegionInspectorPanel

    core = _core(True, seed=42)
    for _ in range(3):
        core.step_week()
    rows = []
    for case, store in UI.items():
        s = Site(core).copy()
        for week in (0, 1):
            s.store(900.0 if week else store)
            s.core.step_week()
            diff = build_state_diff(s.core, player_country_id=int(s.st.region_owner_country_id[s.r]))
            for w, h in ((520, 700), (260, 260)):
                panel = RegionInspectorPanel()
                panel.update_state(diff)
                panel.resize(w, h)
                panel.show()
                app.processEvents()
                panel._tabs.setCurrentIndex(0)
                panel.set_selected_region(s.r)
                m = r2.overview_metrics(panel)
                m.pop("tabs")
                rows.append({"scale": os.environ.get("QT_SCALE_FACTOR", "1"), "case": case, "week": week,
                             "text": html.unescape(panel.overview_text()), **m})
                panel.close()
                panel.deleteLater()
                app.processEvents()
    return rows


SHOWN = {("below 1 %", 0): "이번 주 투입 1% 미만 →", ("below 1 %", 1): "지난주 투입이 1% 미만이었기 때문",
         ("exactly 1 %", 0): "이번 주 투입 1% →", ("exactly 1 %", 1): "지난주 투입이 1% 경계였기 때문" + EDGE_1,
         ("below 95 %", 0): "이번 주 투입 95% 미만 →", ("below 95 %", 1): EDGE_95_PAST, ("exactly 95 %", 1): EDGE_95_PAST}


def check(rows: list[dict]) -> None:
    assert len(rows) == 16
    for x in rows:
        assert x["label_height"] == x["needed"] > 0 and x["full_height"] and x["last_line_reachable"] and not x["hbar_visible"], x
        assert ORDERED_LESS not in x["text"], x
        want = SHOWN.get((x["case"], x["week"]))
        assert want in x["text"] if want else "이번 주 투입" not in x["text"], x


@pytest.fixture
def font_ready(game_font):  # noqa: F811
    pytest.importorskip("PySide6")


def test_the_boundaries_on_the_screen_at_100_percent(font_ready):
    check(measure())


@pytest.mark.parametrize("scale", ["1.25", "1.5"])
def test_the_boundaries_on_the_screen_scaled_in_their_own_process(scale):
    """QT_SCALE_FACTOR must be set before Qt starts, so this runs the same check in a fresh process."""
    pytest.importorskip("PySide6")
    env = dict(os.environ, QT_SCALE_FACTOR=scale, QT_QPA_PLATFORM="offscreen")
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(ROOT), env.get("PYTHONPATH", "")) if p)
    res = subprocess.run([sys.executable, str(Path(__file__))], cwd=ROOT, env=env, capture_output=True, text=True,
                         timeout=600)
    assert res.returncode == 0, res.stdout[-2000:] + res.stderr[-2000:]
    rows = [json.loads(ln) for ln in res.stdout.splitlines() if ln.startswith("{")]
    assert rows and all(x["scale"] == scale for x in rows)
    check(rows)


if __name__ == "__main__":
    for item in measure():
        print(json.dumps(item))
