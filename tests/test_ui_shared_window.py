"""ETS-UI-SHARED-WINDOW-R1: the 1957 procurement notice, the old 1836 queue text and the 2035 outage causes in ONE window.

Each screen is a process of its own (screen size and QT_SCALE_FACTOR must be set before Qt starts). In it the real
MainWindow shows, one after the other, two Moon orders of 1957, Arcadia in W198/W199 of 2035 and an 1836 save with an old
stuck queue: normal, maximized, restored, saved and loaded, maximized, restored. The mouse wheel, clicks and the Tab and
Page Down keys go to the widget that is really under them or has the focus. "Seen" is the widget's whole global rectangle
on the screen's free area with nothing cut off, never ``isVisible`` alone. Real Windows frames stay a Windows check."""

from __future__ import annotations

import html
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from test_small_screen_window import SCREENS, STATES, _korean_font  # noqa: E402

SCENES = ("1957 moon", "2035 arcadia", "1836 old queue")
PLANT, FARM = "building.life_support_plant", "building.earth_farm"


class Hand:
    """What a player's mouse and keyboard do to one game window."""

    def __init__(self, app, w) -> None:
        self.app, self.w, self.panel = app, w, w.region_inspector
        self.area = w.screen().availableGeometry()

    def settle(self) -> None:
        for _ in range(4):
            self.app.processEvents()

    def seen(self, x) -> bool:
        from PySide6.QtCore import QPoint, QRect

        rect = QRect(x.mapToGlobal(QPoint(0, 0)), x.size())
        return x.isVisible() and x.visibleRegion().boundingRect() == x.rect() and self.area.contains(rect)

    def page(self):
        return self.w._panel_stack.currentWidget()

    def under(self, x):
        """The widget a click in the middle of ``x`` really hits."""
        return self.w.childAt(x.mapTo(self.w, x.rect().center()))

    def wheel(self, over, until, bars) -> bool:
        """Turn the wheel over the visible middle of ``over`` until ``until()`` or until nothing moves any more."""
        from PySide6.QtCore import QPoint, QPointF
        from PySide6.QtTest import QTest

        still = 0
        for _ in range(200):
            if until():
                return True
            at = over.mapTo(self.w, over.visibleRegion().boundingRect().center())
            where = [b.value() for b in bars]
            QTest.wheelEvent(self.w.windowHandle(), QPointF(at), QPoint(0, -120))  # Qt itself finds what is under it
            self.settle()
            still = still + 1 if where == [b.value() for b in bars] else 0
            if still > 2:
                break
        return until()

    def key(self, name: str) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        QTest.keyClick(self.app.focusWidget() or self.w, getattr(Qt.Key, name))
        self.settle()

    def click(self, x, at=None) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        QTest.mouseClick(x, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at or x.rect().center())
        self.settle()

    def open_tab(self, index: int) -> None:
        self.w.switch_panel(0)
        self.settle()
        self.page().verticalScrollBar().setValue(0)
        bar = self.panel._tabs.tabBar()
        self.click(bar, bar.tabRect(index).center())
        assert self.panel._tabs.currentIndex() == index

    def click_row(self, key: str) -> None:
        t = self.panel._bldg_table
        row = [t.item(r, 0).data(256).key for r in range(t.rowCount())].index(key)
        t.scrollToItem(t.item(row, 0))
        self.settle()
        at = t.visualItemRect(t.item(row, 0)).center()
        self.click(t.viewport(), at)
        assert t.currentRow() == row

    def look(self, key: str) -> dict:
        from PySide6.QtCore import QPoint, QRect
        from PySide6.QtWidgets import QLabel, QPushButton, QScrollArea, QTabWidget

        self.settle()
        w, p = self.w, self.panel
        got = {"size": [w.width(), w.height()], "hint": [w.minimumSizeHint().width(), w.minimumSizeHint().height()],
               "client_inside": self.area.contains(QRect(w.mapToGlobal(QPoint(0, 0)), w.size()))}
        self.open_tab(0)
        page, over = self.page(), p._overview_scroll
        strip = p._space_strip
        got["strip"] = None if strip.isHidden() else [strip.height(), strip.minimumSizeHint().height(),
                                                      all(self.seen(b) and self.seen(x) for x, b, *_ in strip.bars)]
        bar, label = over.verticalScrollBar(), p._overview_lbl
        # first the text, then (150 %, with a long note on the other tab) the last few px of the page under it
        got["overview_end"] = self.wheel(over.viewport(), lambda: bar.value() == bar.maximum() and self.seen(over.viewport()),
                                         [bar, page.verticalScrollBar()]) and (label.mapTo(over.viewport(), QPoint(0, label.height())).y() <= over.viewport().height())

        self.open_tab(1)
        self.click_row(key)
        t, box, note = p._bldg_table, p._build_note_box, p._build_note_lbl
        got["note"] = note.text()
        got["boxes"] = [len(w.findChildren(QScrollArea, "BuildNoteScroll")), len(w.findChildren(QLabel, "BuildNote"))]
        got["rows"] = t.viewport().height() - sum(sorted((t.rowHeight(r) for r in range(t.rowCount())), reverse=True)[:3])
        got["efficiency"] = t.columnWidth(4)
        btns = [b for b in (p._btn_upgrade, p._btn_pm) if b.isEnabled()]
        got["buttons"] = [b.text() for b in btns]
        bars = [page.verticalScrollBar(), box.verticalScrollBar(), t.verticalScrollBar()]
        inner = box.verticalScrollBar()
        if note.text():
            got["wheel_note"] = self.wheel(page.viewport(), lambda: self.seen(box), bars) and (
                self.wheel(box, lambda: inner.value() == inner.maximum(), bars)) and self.seen(box) and (
                note.mapTo(box.viewport(), QPoint(0, note.height())).y() <= box.viewport().height())
        got["wheel_buttons"] = [self.wheel(box if note.text() else p._btn_pm, lambda b=b: self.seen(b), bars) and self.under(b) is b
                                for b in (p._btn_upgrade, p._btn_pm)]

        # the keyboard alone, from the clicked row
        page.verticalScrollBar().setValue(0)
        inner.setValue(0)
        self.click_row(key)
        t.setFocus()
        met, keys_note = [], None
        for _ in range(12):
            self.key("Key_Tab")
            f = self.app.focusWidget()
            if f is box:
                for _ in range(40):
                    if inner.value() == inner.maximum():
                        break
                    self.key("Key_PageDown")
                keys_note = inner.value() == inner.maximum() and self.seen(box)
            if f in btns:
                met.append([f.text(), self.seen(f)])
            if len(met) == len(btns):
                break
        got["keys_note"], got["keys_buttons"] = keys_note, met

        w.switch_panel(1)  # the technology list of PR #53 in the same shell
        self.settle()
        a = w.space_agency_panel
        got["sideways"], got["cut"] = [], []
        for i in range(4):
            w.switch_panel(i)
            self.settle()
            q = self.page()
            got["sideways"].append([q.horizontalScrollBar().maximum(), q.panel.width() - q.viewport().width()])
            tabs = q.panel._tabs if hasattr(q.panel, "_tabs") else q.panel.findChild(QTabWidget)
            was = tabs.currentIndex()
            for k in range(tabs.count()):
                tabs.setCurrentIndex(k)
                self.settle()
                got["cut"] += [[tabs.tabText(k), b.text()] for b in tabs.widget(k).findChildren(QPushButton)
                               if b.isVisible() and b.width() < b.minimumSizeHint().width()]
            tabs.setCurrentIndex(was)
        tech = [x for x in a.findChildren(type(t)) if x.columnCount() and any(
            x.horizontalHeaderItem(c) and x.horizontalHeaderItem(c).text() == "진척도" for c in range(x.columnCount()))]
        got["tech"] = [x.columnWidth(c) for x in tech for c in range(x.columnCount()) if x.horizontalHeaderItem(c).text() == "진척도"]
        w.switch_panel(0)
        self.settle()
        return got


def _moon_1957(folder):
    from game.core.commands import BuildModuleCommand
    from game.core.engine import SimulationCore

    core = SimulationCore.load_scenario(str(ROOT / "data" / "scenario_1957.json"), seed=1000)
    moon = int(core.state.region_code_to_idx["luna_shackleton"])
    for _ in range(2):
        core.enqueue_commands([BuildModuleCommand(country_id=0, site_id=moon, module_type_id=PLANT)])
        core.step_week()
    yield core, "scenario_1957", moon, PLANT, 0


def _arcadia_2035(folder):
    from test_m5b_power_rules import _core, _week
    from test_plant_cause_r4 import Site

    core = _core(False, seed=1000)
    for _ in range(197):
        _week(core)
    s = Site(core)
    s.store(0.044999982)
    _week(core)
    key = core.state.bldg_idx_to_key[s.b]
    yield core, "scenario_2035", s.r, key, int(core.state.region_owner_country_id[s.r])
    s.store(900.0)
    _week(core)
    yield core, "scenario_2035", s.r, key, int(core.state.region_owner_country_id[s.r])


def _old_queue_1836(folder):
    from game.core.persistence import load_simulation

    core = load_simulation(ROOT / "tests" / "fixtures" / "m4_stuck_1836" / "brazil_w3.sav")
    yield core, "scenario_1836", int(core.state.region_code_to_idx["hist1836.BRZ_PARAIBA"]), FARM, 0


def _globe(app, w, out) -> None:
    """The narrowest map this screen gives: the globe and the engine 1.0 path line, then back."""
    from PySide6.QtWidgets import QPushButton

    hand = Hand(app, w)
    w.resize(w.minimumSizeHint().width(), w.height())
    w.switch_layer(100)
    hand.settle()
    out["globe"] = [w._view_stack.currentWidget() is w.globe and hand.seen(w.globe), w.globe.width(), w.globe.minimumWidth()]
    from game.engine1 import install

    ctl = install(w, force=True)
    page = ctl.open() if ctl is not None else None
    page = page if page is not None and hasattr(page, "crumbs") else getattr(ctl, "page", None)
    if page is None:  # no OpenGL 3.3 here: the entry says so and the game stays as it was
        out["path"] = None
        return
    nav, ses, steps = page.session.nav, page.session, []
    page.timer.stop()
    for _ in range(4):
        page._rebuild_bar()
        hand.settle()
        crumbs = [page.crumbs.itemAt(i).widget() for i in range(page.crumbs.count())]
        steps.append([len(nav.stack), [b.text() for b in crumbs if isinstance(b, QPushButton)], all(hand.seen(x) for x in crumbs),
                      hand.seen(page.btn_exit), w.width() <= hand.area.width()])
        to = list(nav.targets(t_s=ses.t_s))
        if not to:
            break
        nav.stack.append(to[0])
    out["path"] = steps


def measure(folder: Path) -> dict:
    from PySide6.QtWidgets import QApplication

    app = QApplication([])
    _korean_font()
    from game.core.persistence import save_simulation
    from game.surface_hub import install
    from game.ui.main_window import MainWindow
    from game.ui.window_fit import fit_to_screen

    out: dict = {}
    for scene, make in zip(SCENES, (_moon_1957, _arcadia_2035, _old_queue_1836)):
        got = out[scene] = {"states": {}, "overview": []}
        w = None
        for core, name, region, key, player in make(folder):
            if w is None:
                w = MainWindow(str(ROOT / "data" / f"{name}.json"), player_country_id=player, start_worker=False)
                install(w)
                w.worker._core = core
                hand = Hand(app, w)
                first = True
            w._on_state_diff(w.worker.request_initial_snapshot())
            w.switch_panel(0)
            w.region_inspector.set_selected_region(region)
            if first:
                fit_to_screen(w)
                w.show()
                w.activateWindow()
                first = False
            hand.settle()
            got["overview"].append(html.unescape(w.region_inspector.overview_text()))

        def tour(prefix: str) -> None:
            for state, show in ((prefix or "normal", None), (f"{prefix} maximized".strip(), w.showMaximized),
                                (f"{prefix} restored".strip(), w.showNormal)):
                if show is not None:
                    show()
                    hand.settle()
                got["states"][state] = hand.look(key)

        tour("")
        path = folder / f"{scene[:4]}.sgs"
        before = core.get_state_hash()
        save_simulation(core, path)
        assert w.worker._try_load(str(path), player, 1) == player
        hand.settle()
        w.region_inspector.set_selected_region(region)
        hand.settle()
        got["overview"].append(html.unescape(w.region_inspector.overview_text()))
        tour("loaded")
        got["same_game"] = before == core.get_state_hash() == w.worker._core.get_state_hash()  # looking changed nothing
        # the action itself, by a click and by the space bar
        sent = []
        w.region_inspector.command_emitted.connect(lambda c: sent.append(type(c).__name__))
        hand.open_tab(1)
        hand.click_row(key)
        btn = next((b for b in (w.region_inspector._btn_upgrade, w.region_inspector._btn_pm) if b.isEnabled()), None)
        if btn is not None:
            hand.page().ensureWidgetVisible(btn)
            hand.settle()
            hand.click(btn)
            btn.setFocus()
            hand.key("Key_Space")
        got["sent"] = sent
        shot = os.environ.get("ETS_WINDOW_SHOT")
        if shot:
            w.grab().save(str(Path(shot) / f"{Path(folder).name}_{scene[:4]}.png"))
        if scene.startswith("2035"):
            _globe(app, w, got)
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
            cfg.write_text(json.dumps({"windowFrameMargins": False, "screens": [{
                "name": "s", "x": 0, "y": 0, "width": wide, "height": high, "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1}]}))
            env = dict(os.environ, QT_SCALE_FACTOR=scale, QT_QPA_PLATFORM="offscreen:configfile=" + cfg.name)
            env["PYTHONPATH"] = os.pathsep.join([str(ROOT), str(ROOT / "tests"), str(ROOT / "tools"), env.get("PYTHONPATH", "")])
            (folder / name).mkdir()
            started.append((name, subprocess.Popen([sys.executable, str(Path(__file__).resolve()), str(folder / name)], cwd=folder,
                                                   env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)))
        waiting = waiting[2:]
        for name, p in started:
            stdout, stderr = p.communicate(timeout=900)
            assert p.returncode == 0, stderr.decode("utf-8", "replace")[-4000:]
            out[name] = json.loads([x for x in stdout.decode("ascii").splitlines() if x.startswith("{")][-1])
    return out


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("scene", SCENES)
@pytest.mark.parametrize("screen", SCREENS)
def test_mouse_and_keyboard_reach_the_last_line_and_the_buttons(runs, screen, scene, state):
    x = runs[screen][scene]["states"][state]
    scale, wide, high = SCREENS[screen]
    free = round(wide / float(scale)), round(high / float(scale))
    assert x["client_inside"] and x["hint"][0] <= free[0] and x["hint"][1] + 32 <= free[1], x
    assert x["overview_end"] and x["wheel_buttons"] == [True, True], x
    assert x["buttons"] and [b for b, _ in x["keys_buttons"]] == x["buttons"] and all(ok for _, ok in x["keys_buttons"]), x
    if x["note"]:
        assert x["wheel_note"] and x["keys_note"], x


@pytest.mark.parametrize("scene", SCENES)
@pytest.mark.parametrize("screen", SCREENS)
def test_one_note_whole_rows_and_the_same_shape_in_every_state(runs, screen, scene):
    states = runs[screen][scene]["states"]
    for state, x in states.items():
        assert x["boxes"] == [1, 1] and x["efficiency"] >= 100, (state, x)
        assert not x["note"] or x["rows"] >= 0, (state, x)  # beside a note the table keeps its three tallest rows whole
        assert x["cut"] == [], (state, x["cut"])  # every button of every tab is as wide as its words need
        assert x["tech"] and min(x["tech"]) >= 160 and x["sideways"] == [[0, 0]] * 4, (state, x)
        assert x["strip"] is None if scene.startswith("1836") else (x["strip"][0] >= x["strip"][1] and x["strip"][2]), (state, x)
        assert x["note"] == states["normal"]["note"], state
        size = "maximized" if state.endswith("maximized") else "normal"
        assert (x["size"], x["strip"]) == (states[size]["size"], states[size]["strip"]), state
    assert runs[screen][scene]["same_game"]


@pytest.mark.parametrize("screen", SCREENS)
def test_each_note_says_its_own_thing_once(runs, screen):
    moon = runs[screen]["1957 moon"]["states"]["loaded"]["note"]
    assert moon.count("주문 2건 접수됨 · 예치금 합계 $11,250.974") == 1 and "자재 조달 안내" in moon and "증설 공사" not in moon
    old = runs[screen]["1836 old queue"]["states"]["loaded"]["note"]
    assert old.count("증설 공사") == 1 and "멈춤" in old and "접수됨" not in old and "조달 안내" not in old
    first, second, loaded = runs[screen]["2035 arcadia"]["overview"]
    assert "이번 주 투입 1% 미만" in first and "0.044999982 받음" in first
    assert "지난주 투입이 1% 미만이었기 때문" in second and loaded == second


def test_the_two_texts_keep_to_their_own_buildings_and_a_lifted_pause_is_not_shown_as_one():
    from game.core.state_diff import build_state_diff

    core, _name, moon, key, player = next(_moon_1957(None))
    st = core.state
    sites = {int(st.region_code_to_idx[c]) for c in ("earth_leo_hub", "luna_shackleton", "mars_arcadia", "asteroid_ceres")}
    farm = next(b for b, r in enumerate(st.bldg_region_id.tolist())  # any building of the player on the ground
                if r not in sites and int(st.region_owner_country_id[r]) == player)
    ground = st.bldg_idx_to_key[farm]
    st.construction_queue.append(dict(st.construction_queue[0], queue_id=900, region_id=int(st.bldg_region_id[farm]), building_id=farm,
                                      stalled_reason="PAUSED"))

    def note(region, building, viewer=player):
        d = build_state_diff(core, player_country_id=viewer)
        found = [b.build_note for r in d.regions if r.region_id == region for b in r.buildings if b.key == building]
        assert found or viewer != player  # another country's building may not be listed at all
        return "".join(found)

    home = int(st.bldg_region_id[farm])
    assert note(home, ground).startswith("증설 공사") and "조달" not in note(home, ground)
    assert note(moon, key).startswith("주문 2건 접수됨") and "증설 공사" not in note(moon, key)
    assert note(moon, key, viewer=1) == note(home, ground, viewer=1) == ""  # another country's orders are never told
    for q in st.construction_queue[:2]:
        q["stalled_reason"] = "PAUSED"
    st.country_construction_paused[player] = 1
    assert note(moon, key).count("대기: 국가 건설 일시중지") == 2
    st.country_construction_paused[player] = 0
    assert "일시중지" not in note(moon, key) and note(moon, key).count("대기: 자재 부족") == 2


@pytest.mark.parametrize("scene", SCENES)
@pytest.mark.parametrize("screen", SCREENS)
def test_the_button_sends_its_order_by_click_and_by_key(runs, screen, scene):
    sent = runs[screen][scene]["sent"]
    assert len(sent) == 2 and sent[0] == sent[1], sent


@pytest.mark.parametrize("screen", SCREENS)
def test_the_narrow_map_keeps_its_own_width_and_its_path_line(runs, screen):
    run = runs[screen]["2035 arcadia"]
    assert run["globe"][0] and run["globe"][1] >= run["globe"][2] == 460, run["globe"]
    if run["path"] is None:
        pytest.skip("no OpenGL 3.3 on this machine: engine 1.0 did not start")
    assert max(s[0] for s in run["path"]) >= 4 and all(s[2] and s[3] and s[4] for s in run["path"]), run["path"]


@pytest.mark.parametrize("size", [(380, 400), (300, 260), (520, 380)])
def test_a_region_window_that_is_too_low_scrolls_and_nothing_overlaps(size):
    """R4's open P2: the bare panel in 380 x 400 put the note over the buttons. In the game's page it cannot."""
    pytest.importorskip("PySide6")
    code = "import sys; from test_ui_shared_window import low_page; low_page(int(sys.argv[1]), int(sys.argv[2]))"
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT), str(ROOT / "tests"), str(ROOT / "tools"), env.get("PYTHONPATH", "")])
    done = subprocess.run([sys.executable, "-c", code, *map(str, size)], cwd=ROOT, env=env, capture_output=True, timeout=300)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")[-3000:]


def low_page(wide: int, high: int) -> None:
    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtWidgets import QApplication

    app = QApplication([])
    _korean_font()
    from game.core.state_diff import build_state_diff
    from game.ui.panel_page import PanelPage
    from game.ui.panels.region_inspector import RegionInspectorPanel

    core, _name, region, key, player = next(_old_queue_1836(None))
    queue = core.state.construction_queue
    mine = next(q for q in queue if q["region_id"] == region and core.state.bldg_idx_to_key[q["building_id"]] == key)
    queue += [dict(mine, queue_id=1000 + i) for i in range(11)]
    panel = RegionInspectorPanel()
    page = PanelPage(panel)
    page.resize(wide, high)
    page.show()
    panel.update_state(build_state_diff(core, player_country_id=player))
    panel.set_selected_region(region)
    panel._tabs.setCurrentIndex(1)
    t = panel._bldg_table
    t.selectRow([t.item(r, 0).data(256).key for r in range(t.rowCount())].index(key))
    for _ in range(4):
        app.processEvents()
    box, btn = panel._build_note_box, panel._btn_upgrade
    assert panel._build_note_lbl.text().count("증설 공사") == 12
    # 380 x 400 needs 425 px with the Nanum font here and fits with the CI runner's: it scrolls by exactly what is missing
    need = max(panel.layout().totalMinimumHeightForWidth(panel.width()), panel.minimumSizeHint().height())
    assert (page.width(), page.height()) == (wide, high) and panel.height() == max(high, need)
    assert page.verticalScrollBar().maximum() == max(0, need - high) and (high > 260 or need > high), (need, high)
    assert t.geometry().bottom() < box.geometry().top() and box.geometry().bottom() < btn.geometry().top()
    assert btn.geometry().bottom() < panel._tabs.widget(1).height()
    for x in (box, btn, panel._btn_pm):
        page.ensureWidgetVisible(x)
        app.processEvents()
        view = page.viewport()  # by position: the note's own opaque inside counts as "covering" it in visibleRegion()
        assert view.rect().contains(QRect(x.mapTo(view, QPoint(0, 0)), x.size())), x


if __name__ == "__main__":
    print(json.dumps(measure(Path(sys.argv[1]))))
