"""ETS-M5C policy UI truth follow-up: the overview of an unexplored foreign site is sized for its own text.

The unexplored-site branch of ``RegionInspectorPanel._refresh`` used to replace the overview text with a direct
``QLabel.setText`` after the full text had already been set and fitted. The label then kept the full text's height
(``game/ui/wrap_fit.py`` sizes it only through ``_set_overview_text``). It now goes through the same helper, so the
label is exactly as tall as the short text needs, in a normal and in a narrow window, at 100 % and at 125 %.
The hidden facts (owner, population, buildings) stay out of the text and the title. Measured right after each
change, without processing queued Qt events (the same rule as the M4-6 overview check).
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
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

from test_m5b_arcadia_ui import game_font  # noqa: E402,F401

# (width, height) of the region window: normal, narrow (the text wraps), narrow and short (it also scrolls)
SIZES = ((520, 700), (260, 700), (260, 260))
OWN, SECRET, OWNER_TAG = "luna_shackleton", "neo_bennu", "BRZ"


def measure() -> list[dict]:
    """Own open base, then the unexplored foreign site, then back, for each window size."""
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    import m46_1836_closeout_r2_23 as r2

    from game.ai.controller import evaluate_all_ai_countries
    from game.core.engine import SimulationCore
    from game.core.state_diff import build_state_diff
    from game.ui.panels.region_inspector import RegionInspectorPanel

    core = SimulationCore.load_scenario(ROOT / "data" / "scenario_2035.json", seed=42)
    core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(len(core.state.country_id)))))
    core.step_week()
    diff = build_state_diff(core, player_country_id=0)
    idx = core.state.region_code_to_idx
    rows = []
    for w, h in SIZES:
        panel = RegionInspectorPanel()
        panel.update_state(diff)
        panel.resize(w, h)
        panel.show()
        app.processEvents()
        panel._tabs.setCurrentIndex(0)
        app.processEvents()
        for step, code in enumerate((OWN, SECRET, OWN, SECRET)):
            panel.set_selected_region(int(idx[code]))
            m = r2.overview_metrics(panel)
            m.pop("tabs")
            rows.append({"scale": os.environ.get("QT_SCALE_FACTOR", "1"), "size": [w, h], "step": step, "shown": code,
                         "text": panel.overview_text(), "label_width": panel._overview_lbl.width(),
                         "viewport_width": panel._overview_scroll.viewport().width(), **m})
        panel.close()
        panel.deleteLater()
        app.processEvents()
    return rows


def check(rows: list[dict]) -> None:
    assert len(rows) == 4 * len(SIZES)
    for r in rows:
        # the label is exactly as tall as the text it shows (not the previous text), and every line can be reached
        assert r["label_height"] == r["needed"] > 0, r
        assert r["full_height"] and r["last_line_reachable"] and r["vbar_only_when_needed"], r
        assert not r["hbar_visible"] and r["label_width"] <= r["viewport_width"], r  # wraps, never scrolls sideways
    for r in (x for x in rows if x["shown"] == SECRET):
        text, title = r["text"], r["title"]
        assert "알 수 없음" in text and "미탐사" in title, r
        assert OWNER_TAG not in text + title and "소속:" not in text and "인구:" not in text, r  # still hidden
    for r in (x for x in rows if x["shown"] == OWN):
        assert "소속:" in r["text"] and "인구:" in r["text"], r
    by = {(tuple(r["size"]), r["step"]): r for r in rows}
    for size in SIZES:
        # the short unexplored text is shorter than the open base's text, and the same both times it is shown
        assert by[size, 1]["label_height"] < by[size, 0]["label_height"]
        assert by[size, 1]["label_height"] == by[size, 3]["label_height"]
        assert by[size, 0]["label_height"] == by[size, 2]["label_height"]
    # the narrow window wraps the unexplored text onto more lines than the normal one
    assert by[SIZES[1], 1]["label_height"] > by[SIZES[0], 1]["label_height"]
    assert any(by[SIZES[2], s]["vbar_visible"] for s in range(4))  # narrow and short: the overview scrolls


@pytest.fixture
def font_ready(game_font):  # noqa: F811  (Windows offscreen: the game's Korean font, as in the M4-6 check)
    pytest.importorskip("PySide6")


def test_unexplored_overview_is_fitted_at_100_percent(font_ready):
    check(measure())


def test_unexplored_overview_is_fitted_at_125_percent_in_its_own_process():
    """QT_SCALE_FACTOR must be set before Qt starts, so this runs the same check in a fresh process."""
    pytest.importorskip("PySide6")
    env = dict(os.environ, QT_SCALE_FACTOR="1.25", QT_QPA_PLATFORM="offscreen")
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(ROOT), env.get("PYTHONPATH", "")) if p)
    res = subprocess.run([sys.executable, str(Path(__file__))], cwd=ROOT, env=env, capture_output=True, text=True,
                         timeout=600)
    assert res.returncode == 0, res.stdout[-2000:] + res.stderr[-2000:]
    rows = [json.loads(ln) for ln in res.stdout.splitlines() if ln.startswith("{")]
    assert rows and all(r["scale"] == "1.25" for r in rows)
    check(rows)


if __name__ == "__main__":
    for row in measure():
        print(json.dumps(row, ensure_ascii=False))
