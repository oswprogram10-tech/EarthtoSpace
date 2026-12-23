"""ETS-M4-POWER-OUTAGE-CAUSE-R5: zero, a trace, almost all and all are four different things on the screen.

Windows review of R4, 2035 Arcadia, seed 1000: W198 ordered 4.5 and received 0.000018, W199 generated 0.00144, and the screen
said "0 %" and "0 received"; 4.499999999999999 of 4.5 was shown as 4.5 of 4.5."""

from __future__ import annotations

import html
import json
import math
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

from test_m5b_arcadia_ui import game_font  # noqa: E402,F401
from test_m5b_power_rules import REVIEW_START, _core, _week  # noqa: E402
from test_plant_cause_r4 import AS_ORDERED, Site  # noqa: E402

from game.core import plant_cause as pc  # noqa: E402
from game.core.experiment_save import context_of  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402
from game.core.state_diff import build_state_diff  # noqa: E402

ALMOST = "주문 4.5 중 전량보다 0.000001 미만 모자라게 받음"


# ------------------------------------------------------------------------------------------------ the formats alone
@pytest.mark.parametrize("x,text", [
    (0.0, "0"), (5e-324, "0.001 미만"), (1e-12, "0.001 미만"), (0.000018, "0.001 미만"), (0.000499, "0.001 미만"),
    (0.0006, "0.001"), (0.001, "0.001"), (0.00144, "0.001"), (0.045, "0.045"), (1.40564, "1.406"), (4.5, "4.5"), (10.0, "10"),
    (99.5, "99.5"), (100.0, "100"), (1234.4, "1,234")])
def test_amounts(x, text):
    assert pc._n(x) == text


@pytest.mark.parametrize("x", [-1.5, -0.0001, math.nan, math.inf, -math.inf])
def test_amounts_that_are_no_amounts_look_as_before(x):
    before = f"{x:,.0f}" if x >= 100.0 else f"{x:,.3f}".rstrip("0").rstrip(".")
    assert pc._n(x) == pc._left(x) == before


def test_rounding_dust_in_a_store_is_no_stock():
    assert pc._left(0.0) == pc._left(0.1 + 0.2 - 0.3) == pc._left(1e-9) == "0"
    assert pc._left(0.0002) == "0.001 미만" and pc._left(3.59436) == "3.594"


@pytest.mark.parametrize("x,text", [
    (0.0, "0%"), (5e-324, "1% 미만"), (4e-6, "1% 미만"), (4.9e-6, "1% 미만"), (0.005, "1% 미만"), (0.00999, "1% 미만"),
    (0.0099999, "1% 미만"), (0.01, "1%"), (0.0101, "1%"), (0.35, "35%"), (0.9499, "95%"), (1.0, "100%")])
def test_ratios_also_after_the_7_digits_they_are_stored_with(x, text):
    assert pc._pct(pc._ratio(x)) == text
    assert pc._pct(pc._ratio(float(np.float32(x)))) == text or x == 5e-324  # float32 has no such number: it is a real 0


def test_taking_off_the_storage_error_never_makes_or_loses_a_zero():
    for x in [0.0, *(10.0 ** -e * m for e in range(1, 40) for m in (1.0, 2.5, 4.9, 9.99999))]:
        y = pc._ratio(x)
        assert (y > 0.0) == (x > 0.0) and y == pytest.approx(x, rel=1e-6, abs=0.0)


@pytest.mark.parametrize("order,got,text", [
    (4.5, 4.5, "주문 4.5 중 4.5"), (4.5, 0.0, "주문 4.5 중 0"), (4.5, 0.000018, "주문 4.5 중 0.001 미만"),
    (4.5, 4.32, "주문 4.5 중 4.32"), (4.5, 4.4999, "주문 4.5 중 4.4999"), (4.5, 4.499998, "주문 4.5 중 4.499998"),
    (4.5, math.nextafter(4.5, 0.0), "주문 4.5 중 전량보다 0.000001 미만 모자라게"),
    (4.5, 4.499999999999999, "주문 4.5 중 전량보다 0.000001 미만 모자라게"),
    (450.0, 449.7, "주문 450 중 449.7"), (0.0009, 1e-9, "주문 0.001 중 0.001 미만"), (0.0004, 1e-9, "주문 0.0004 중 0.0001 미만"),
    (1e-7, 5e-8, "주문 0.000001 미만 중 전량보다 0.000001 미만 모자라게"), (1e-7, 1e-7, "주문 0.001 미만 중 0.001 미만")])
def test_order_and_receipt(order, got, text):
    assert pc._of(order, got) == text


def test_a_partial_receipt_never_looks_like_a_full_one():
    for order in (1e-6, 0.0005, 0.045, 2.25, 4.5, 99.9999, 100.0, 450.0, 12345.678):
        full = pc._of(order, order)
        for less in (0.0, order * 1e-9, order * 0.5, order * 0.96, order * (1 - 1e-7), math.nextafter(order, 0.0)):
            text = pc._of(order, less)
            assert text != full and text.split(" 중 ")[1] != text.split(" 중 ")[0].removeprefix("주문 "), (order, less, text)
            assert text.endswith(" 중 0") == (less == 0.0), (order, less, text)


# ------------------------------------------------------------------------------------------------ the real weeks
@pytest.fixture(scope="module", params=[True, False], ids=["power_rules_on", "power_rules_off"])
def w197(request):
    core = _core(request.param, seed=1000)
    for _ in range(REVIEW_START[request.param]):
        _week(core)
    return Site(core)


def _two_weeks(base: Site, store: float) -> tuple[tuple[str, ...], Site]:
    """W198 with this much fuel, then a W199 with plenty: (W198's lines, the site after W199)."""
    s = base.copy()
    s.store(store)
    _week(s.core)
    first = s.lines()
    s.store(900.0)
    _week(s.core)
    return first, s


def test_a_trace_of_fuel_is_neither_zero_received_nor_zero_percent(w197, tmp_path):
    first, s = _two_weeks(w197, 0.000018)
    assert "이번 주 투입 1% 미만" in first[0] and "주문 4.5 중 0.001 미만 받음" in first[0] and "중 0 받음" not in first[0]
    assert s.generation() == pytest.approx(0.00144, rel=1e-6)
    assert "이번 주 발전 0.001" in s.generation_line() and "지난주 투입이 1% 미만이었기 때문" in s.generation_line()
    assert "0%였" not in s.generation_line()
    back = load_simulation(save_simulation(s.core, tmp_path / "trace.sav"), experiment=context_of(s.core))
    assert pc.base_lines(back.state, s.r) == s.lines()


def test_a_real_zero_stays_zero(w197):
    first, s = _two_weeks(w197, 0.0)
    assert "이번 주 투입 0%" in first[0] and "주문 4.5 중 0 받음" in first[0]
    assert s.generation() == 0.0 and "이번 주 발전 0, " in s.generation_line() and "지난주 투입이 0%였기 때문" in s.generation_line()


@pytest.mark.parametrize("store,text", [(0.045, "1%"), (0.044999, "1% 미만"), (0.0495, "1%")])
def test_both_weeks_agree_around_one_percent(w197, store, text):
    first, s = _two_weeks(w197, store)
    assert f"이번 주 투입 {text} →" in first[0]
    past = "1% 경계" if store == 0.045 else text  # R7: exactly 1 % and the number just below it are stored alike
    assert f"지난주 투입이 {past}{'이었' if '미만' in past else '였'}기 때문" in s.generation_line()


def test_almost_the_whole_order_is_not_as_ordered():
    """Last week 35 %, this week 4.499999999999999 of 4.5 (rules on: the money is there)."""
    core = _core(True, seed=1000)
    for _ in range(3):
        _week(core)
    s = Site(core)
    s.store(1.575)
    _week(s.core)
    part, full = s.copy(), s.copy()
    part.store(4.499999999999999)
    full.store(4.5)
    for x in (part, full):
        _week(x.core)
    assert float(part.st.bldg_alloc_in_qty[part.b].sum()) == 4.499999999999999
    assert "핵연료 " + ALMOST in part.generation_line() and AS_ORDERED not in part.generation_line()
    assert AS_ORDERED in full.generation_line() and "모자라게" not in full.generation_line()


def test_the_95_percent_line_did_not_move(w197):
    """A plant gets its own line below 95 % of its inputs, not from there on."""
    s = w197.copy()
    for ratio, shown in ((0.9499, True), (0.95, False), (0.9501, False), (1.0, False)):
        s.st.bldg_min_input_ratio = s.st.bldg_min_input_ratio.astype(np.float64)
        s.st.bldg_min_input_ratio[s.b] = ratio
        s.st.bldg_alloc_in_qty[s.b] = ratio * s.st.bldg_submitted_in_qty[s.b]
        name = s.st.bldg_display_names[s.b]
        assert any(x.startswith(name + ":") for x in s.lines()) == shown, ratio


# ------------------------------------------------------------------------------------------------ the panel at 100 % and 125 %
def measure() -> list[dict]:
    """W5 after a W4 with a trace of fuel, and W4 itself."""
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    import m46_1836_closeout_r2_23 as r2

    from game.ui.panels.region_inspector import RegionInspectorPanel

    core = _core(True, seed=42)
    for _ in range(3):
        core.step_week()
    s = Site(core)
    rows = []
    for week, store in enumerate((0.000018, 4.499999999999999)):
        s.store(store)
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
            rows.append({"scale": os.environ.get("QT_SCALE_FACTOR", "1"), "week": week,
                         "text": html.unescape(panel.overview_text()), **m})
            panel.close()
            panel.deleteLater()
            app.processEvents()
    return rows


def check(rows: list[dict]) -> None:
    assert len(rows) == 4
    for x in rows:
        assert x["label_height"] == x["needed"] > 0 and x["full_height"] and x["last_line_reachable"] and not x["hbar_visible"], x
        if x["week"] == 0:
            assert "이번 주 투입 1% 미만" in x["text"] and "주문 4.5 중 0.001 미만 받음" in x["text"], x
        else:
            assert "지난주 투입이 1% 미만이었기 때문" in x["text"] and ALMOST in x["text"] and AS_ORDERED not in x["text"], x


@pytest.fixture
def font_ready(game_font):  # noqa: F811
    pytest.importorskip("PySide6")


def test_the_boundary_texts_at_100_percent(font_ready):
    check(measure())


def test_the_boundary_texts_at_125_percent_in_its_own_process():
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
