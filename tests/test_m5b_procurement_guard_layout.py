"""ETS-M5B-1957-PROCUREMENT-GUARD-R2: the notice of the building tab stays reachable at 100 / 125 / 150 % and in small windows.

Windows review of R1: at 150 % in a normal window the action button was visible but the notice below it had height 0
(below the work area); after maximising and reloading, the status line was clipped. The notice now sits directly above
the action buttons in its own scrolled area (``WrappedLabelFit``, as the other text tabs), with a minimum height; the
table gives way before it. Measured right after each change, as the other fit checks do. No full-screen is forced.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from test_m5b_arcadia_ui import game_font  # noqa: E402,F401

# (width, height): normal, narrow, short (the work area of a scaled laptop), narrow and short
SIZES = ((520, 700), (260, 700), (520, 380), (260, 330))
KEY = "building.life_support_plant"


def _row(panel, app, tag, size) -> dict:
    for _ in range(6):  # let every layout request settle (a real window answers them one event at a time)
        app.processEvents()
    sc, lbl, fit, btn = panel.build_note_scroll(), panel._build_note_lbl, panel.build_note_fit(), panel._btn_upgrade
    vp = sc.viewport()
    p = lambda w: w.mapTo(panel, w.rect().topLeft())  # noqa: E731
    sy, by = p(sc).y(), p(btn).y()
    vb = sc.verticalScrollBar()
    return {
        "scale": os.environ.get("QT_SCALE_FACTOR", "1"), "size": list(size), "step": tag, "shown": panel.build_note_shown(),
        "scroll_h": sc.height(), "scroll_top": sy, "scroll_bottom": sy + sc.height(), "btn_top": by, "btn_bottom": by + btn.height(),
        "panel_h": panel.height(), "btn_visible": btn.isVisible(), "label_h": lbl.height(), "needed": fit.needed_height_now(lbl),
        "vbar_max": vb.maximum(), "page": vb.pageStep(), "viewport_h": vp.height(), "label_wh": [lbl.width(), vp.width()],
        "text_lines": panel.build_note_text().count("\n") + 1,
        "min_h_shown": panel.minimumSizeHint().height(), "min_h_hidden": _min_h_hidden(panel, app),
    }


def _min_h_hidden(panel, app) -> int:
    sc = panel.build_note_scroll()
    sc.setVisible(False)
    app.processEvents()
    h = panel.minimumSizeHint().height()
    sc.setVisible(True)
    panel.build_note_fit().fit()
    app.processEvents()
    return h


def measure() -> list[dict]:
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from game.core.commands import BuildModuleCommand
    from game.core.engine import SimulationCore
    from game.core.state_diff import build_state_diff
    from game.ui.panel_page import PanelPage
    from game.ui.panels.region_inspector import RegionInspectorPanel

    core = SimulationCore.load_scenario(ROOT / "data" / "scenario_1957.json", seed=1000)
    st = core.state
    moon = int(st.region_code_to_idx["luna_shackleton"])
    for _ in range(2):  # two orders: the longest text this notice shows
        core.enqueue_commands([BuildModuleCommand(country_id=0, site_id=moon, module_type_id=KEY)])
        core.step_week()
    diff = build_state_diff(core, player_country_id=0)
    rows = []
    for w, h in SIZES:
        # In the page the game shows it in. On its own it is a top-level window that Qt keeps at the last minimum: made
        # smaller again it stayed 33 px higher than at first, so "the same window" below was not the same.
        panel = RegionInspectorPanel()
        page = PanelPage(panel)
        page.resize(w, h)
        page.show()
        panel.update_state(diff)
        panel.set_selected_region(moon)
        panel.update_state(diff)
        panel._tabs.setCurrentIndex(1)
        panel._bldg_table.setCurrentCell(2, 0)  # the life support plant
        rows.append(_row(panel, app, "first", (w, h)))
        page.resize(1000, 900)  # "maximised" ...
        app.processEvents()
        page.resize(w, h)  # ... back to the normal window ...
        panel.update_state(diff)  # ... and a reload (the screen data is rebuilt and shown again)
        panel._tabs.setCurrentIndex(1)
        panel._bldg_table.setCurrentCell(2, 0)
        rows.append(_row(panel, app, "after_maximise_reload", (w, h)))
        assert (page.width(), page.height()) == (w, h)
        page.close()
        page.deleteLater()
        app.processEvents()
    return rows


def check(rows: list[dict]) -> None:
    from game.ui.panels.region_inspector import BUILD_NOTE_MIN_H

    assert len(rows) == 2 * len(SIZES)
    for r in rows:
        assert r["shown"] and r["btn_visible"], r
        # never collapsed: at least the minimum height, and the whole notice lies inside the window, above the button
        assert r["scroll_h"] >= BUILD_NOTE_MIN_H, r
        assert r["scroll_top"] >= 0 and r["scroll_bottom"] <= r["btn_top"] and r["btn_bottom"] <= r["panel_h"], r
        # the notice adds nothing to the panel's own minimum height (a window can not get taller than the work area
        # because of it): measured with the notice shown and hidden, same selection
        assert r["min_h_shown"] == r["min_h_hidden"], r
        # the label is exactly as tall as its text needs at this width and every line can be reached by scrolling
        assert r["label_h"] == r["needed"] > 0, r
        assert r["vbar_max"] + r["page"] >= r["label_h"], r
        assert r["label_wh"][0] <= r["label_wh"][1], r  # wraps, never sideways
        assert r["text_lines"] >= 4, r  # header + two orders + the warning
    for step in ("first", "after_maximise_reload"):  # the same window gives the same result before and after
        a = {tuple(x["size"]): x for x in rows if x["step"] == step}
        b = {tuple(x["size"]): x for x in rows if x["step"] == "first"}
        for size in SIZES:
            assert a[size]["label_h"] == b[size]["label_h"] and a[size]["scroll_h"] == b[size]["scroll_h"], (step, size)


@pytest.fixture
def font_ready(game_font):  # noqa: F811
    pytest.importorskip("PySide6")


def test_notice_is_reachable_at_100_percent(font_ready):
    check(measure())


@pytest.mark.parametrize("scale", ["1.25", "1.5"])
def test_notice_is_reachable_at_125_and_150_percent_in_their_own_process(scale):
    """QT_SCALE_FACTOR must be set before Qt starts, so each scale runs the same check in a fresh process."""
    pytest.importorskip("PySide6")
    env = dict(os.environ, QT_SCALE_FACTOR=scale, QT_QPA_PLATFORM="offscreen")
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(ROOT), env.get("PYTHONPATH", "")) if p)
    res = subprocess.run([sys.executable, str(Path(__file__))], cwd=ROOT, env=env, capture_output=True, text=True, timeout=900)
    assert res.returncode == 0, res.stdout[-2000:] + res.stderr[-2000:]
    rows = [json.loads(ln) for ln in res.stdout.splitlines() if ln.startswith("{")]
    assert rows and all(r["scale"] == scale for r in rows)
    check(rows)


if __name__ == "__main__":
    for row in measure():
        print(json.dumps(row, ensure_ascii=False))
