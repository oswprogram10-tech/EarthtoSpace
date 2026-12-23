"""ETS-M4-POWER-OUTAGE-CAUSE-R7: the whole game window on 1920x1080 at 100, 125 and 150 % (task bar taken off).

Windows review of R6, 2035 Arcadia W199 at 150 % (1280x680 free): the window could not get smaller than about 1303x777, so
its lower part lay below the screen; the overview had nothing to scroll and its last line (the life support law) was only
reached by maximizing. Each case is the real MainWindow, started as build/m2_app.py does, in a process of its own (the
screen size and QT_SCALE_FACTOR must be set before Qt starts)."""

from __future__ import annotations

import html
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
# scale, free area in screen pixels: 1920x1080 less a task bar of 48 (100 %) or 60 px, and the 72 px one of Windows 11 at 150 %
SCREENS = {"100": ("1", 1920, 1032), "125": ("1.25", 1920, 1020), "150": ("1.5", 1920, 1020), "150 low": ("1.5", 1920, 1008)}
STATES = ("normal", "maximized", "restored", "loaded", "loaded maximized", "loaded restored")


def _korean_font() -> None:
    """Qt's offscreen platform on Windows sees no installed font (see game_font in tests/test_m5b_arcadia_ui.py)."""
    from PySide6.QtGui import QFontDatabase
    from test_m5b_arcadia_ui import _can_draw_korean

    if not _can_draw_korean():
        for name in ("malgun.ttf", "malgunbd.ttf"):
            QFontDatabase.addApplicationFont(str(Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / name))
    assert _can_draw_korean(), "no Korean font: the window cannot be measured (Linux: fonts-nanum)"


def measure(folder: Path) -> dict:
    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtWidgets import QApplication, QPushButton, QScrollArea

    app = QApplication([])
    _korean_font()
    from test_m5b_power_rules import _core, _week
    from test_plant_cause_r4 import Site

    from game.core.persistence import save_simulation
    from game.surface_hub import install
    from game.ui.main_window import MainWindow
    from game.ui.window_fit import fit_to_screen

    core = _core(False, seed=1000)  # every opt-in rule off: the game as it starts
    for _ in range(197):
        _week(core)
    s = Site(core)
    player = int(s.st.region_owner_country_id[s.r])
    w = MainWindow(str(ROOT / "data" / "scenario_2035.json"), player_country_id=player, start_worker=False)
    install(w)  # the menu line of the packaged game takes height as well

    def settle():
        for _ in range(4):
            app.processEvents()

    def show_game():
        w._on_state_diff(w.worker.request_initial_snapshot())
        w.switch_panel(0)
        w.region_inspector.set_selected_region(s.r)
        settle()

    w.worker._core = core
    area = w.screen().availableGeometry()
    out = {"area": [area.width(), area.height()], "text": {}, "states": {}}

    def seen(x) -> bool:
        """All of it drawn, inside the window and on the screen."""
        r = QRect(x.mapToGlobal(QPoint(0, 0)), x.size())
        return x.isVisible() and x.visibleRegion().boundingRect() == x.rect() and area.contains(r)

    def look() -> dict:
        settle()
        insp = w.region_inspector
        w.switch_panel(0)
        insp._tabs.setCurrentIndex(0)
        settle()
        area_w, label = insp._overview_scroll, insp._overview_lbl
        bar, view = area_w.verticalScrollBar(), area_w.viewport()
        bar.setValue(0)
        first = view.rect().contains(label.mapTo(view, QPoint(0, 0)))
        bar.setValue(bar.maximum())
        settle()
        end = label.mapTo(view, QPoint(0, label.height()))
        hidden = []
        got = {"frame": [w.x(), w.y(), w.width(), w.height()], "hint": [w.minimumSizeHint().width(), w.minimumSizeHint().height()],
               "client_inside": area.contains(QRect(w.mapToGlobal(QPoint(0, 0)), w.size())),
               "scroll": bar.maximum(), "first_line": first, "view_on_screen": seen(view), "view": view.height(),
               "last_line": end.y() <= view.height() and label.height() >= label.heightForWidth(label.width())}

        def check(name, widgets):
            for x in widgets:
                up = x.parentWidget()
                while up is not None and up is not w:
                    if isinstance(up, QScrollArea):
                        up.ensureWidgetVisible(x)
                    up = up.parentWidget()
                settle()
                if x.isVisible() and not seen(x):
                    hidden.append([name, x.text() if hasattr(x, "text") else type(x).__name__])

        check("top", [x for x in w._top_bar.findChildren(QPushButton)])
        check("rail", w._left_rail.findChildren(QPushButton))
        check("lens", w._center_box.findChildren(QPushButton))
        check("outliner", [w._out_missions, w._out_warnings])
        check("region", [insp._region_combo, insp._btn_split, insp._btn_rename])
        insp._tabs.setCurrentIndex(1)
        settle()
        check("buildings", [insp._bldg_table, insp._btn_upgrade, insp._btn_pm])
        insp._tabs.setCurrentIndex(0)
        w.switch_panel(3)
        w.politics_panel._tabs.setCurrentIndex(0)
        settle()
        page = w.politics_panel._tabs.widget(0)
        check("laws", [*page.findChildren(QPushButton), w.politics_panel._tax_spin, w.politics_panel._law_option_combo])
        w.switch_panel(0)
        settle()
        return got | {"hidden": hidden}

    s.store(0.044999982)
    _week(core)
    show_game()
    fit_to_screen(w)
    w.show()
    out["text"]["198"] = html.unescape(w.region_inspector.overview_text())
    s.store(900.0)
    _week(core)
    show_game()
    out["text"]["199"] = html.unescape(w.region_inspector.overview_text())

    def round_trip(prefix: str) -> None:
        out["states"][prefix + ("normal" if not prefix else "")] = look()
        w.showMaximized()
        out["states"][prefix + " maximized" if prefix else "maximized"] = look()
        w.showNormal()
        out["states"][prefix + " restored" if prefix else "restored"] = look()

    round_trip("")
    path = folder / "w199.sgs"
    save_simulation(core, path)
    assert w.worker._try_load(str(path), player, 1) == player
    settle()
    w.region_inspector.set_selected_region(s.r)
    settle()
    out["text"]["loaded"] = html.unescape(w.region_inspector.overview_text())
    round_trip("loaded")
    shot = os.environ.get("ETS_WINDOW_SHOT")
    if shot:
        bar = w.region_inspector._overview_scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        settle()
        w.grab().save(shot)
    w.close()
    return out


@pytest.fixture(scope="module")
def runs():
    """The processes run two at a time."""
    pytest.importorskip("PySide6")
    out, waiting, folder = {}, list(SCREENS.items()), Path(tempfile.mkdtemp())
    while waiting:
        started = []
        for name, (scale, wide, high) in waiting[:2]:
            cfg = folder / f"{name}.json"
            cfg.write_text(json.dumps({"windowFrameMargins": False, "screens": [{"name": "s", "x": 0, "y": 0, "width": wide, "height": high,
                                                    "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1}]}))
            env = dict(os.environ, QT_SCALE_FACTOR=scale, QT_QPA_PLATFORM="offscreen:configfile=" + cfg.name)
            env["PYTHONPATH"] = os.pathsep.join([str(ROOT), str(ROOT / "tests"), str(ROOT / "tools"), env.get("PYTHONPATH", "")])
            (folder / name).mkdir()
            started.append((name, subprocess.Popen([sys.executable, str(Path(__file__).resolve()), str(folder / name)], cwd=folder,
                                                   env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)))
        waiting = waiting[2:]
        for name, p in started:
            stdout, stderr = p.communicate(timeout=600)
            assert p.returncode == 0, stderr.decode("utf-8", "replace")[-3000:]
            out[name] = json.loads([x for x in stdout.decode("ascii").splitlines() if x.startswith("{")][-1])
    return out


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("screen", SCREENS)
def test_everything_is_on_the_screen_or_scrolls_onto_it(runs, screen, state):
    run = runs[screen]
    x = run["states"][state]
    scale, wide, high = SCREENS[screen]
    assert run["area"] == [round(wide / float(scale)), round(high / float(scale))]  # the screen is the one meant
    assert x["client_inside"] and x["hint"][0] <= run["area"][0] and x["hint"][1] + 32 <= run["area"][1], x
    assert x["view_on_screen"] and x["first_line"] and x["last_line"] and x["hidden"] == [], x
    if state.endswith("restored"):
        assert x["frame"] == run["states"][state.replace("restored", "normal") if state == "restored" else "loaded"]["frame"]


@pytest.mark.parametrize("screen", ["150", "150 low"])
def test_the_long_text_scrolls_in_the_window_that_starts_on_a_small_screen(runs, screen):
    for state in ("normal", "restored", "loaded", "loaded restored"):
        assert runs[screen]["states"][state]["scroll"] > 0, state


@pytest.mark.parametrize("screen", SCREENS)
def test_cause_and_law_are_the_text_that_is_reached(runs, screen):
    text = runs[screen]["text"]
    assert "이번 주 투입 1% 미만" in text["198"] and "0.044999982 받음" in text["198"]
    assert "지난주 투입이 1% 미만이었기 때문" in text["199"]
    assert text["loaded"] == text["199"]
    assert "법" in re.split(r"<br\s*/?>", text["199"])[-1]


def test_a_large_screen_keeps_the_usual_window(runs):
    assert runs["100"]["states"]["normal"]["frame"][2:] == [1460, 900]


if __name__ == "__main__":
    print(json.dumps(measure(Path(sys.argv[1]))))
