"""PR #37 HOLD: the open "날짜 정보" panel kept an old date.

Reproduction (also on main before this fix): open the explore page at 2035-01-01 with the date panel open, preview
+24 h -> strip 01-02 but panel 01-01; the game advances one week -> strip 01-08, panel still 01-01; only closing
and reopening the panel showed 01-08. Cause: the panel was refilled only when ``sky_state`` changed
(DATED <-> schematic).

Fix (game/engine1/widget.py ``_show_time``): whenever the strip's date line changes, the open panel's FIRST LINE is
replaced by the same text; the rest of the report (files, periods, body lists) is rebuilt only when the state
changes or the panel is opened. No kernel is hashed or listed again.

SYNTHETIC kernels only (tests/sky_kernel_fixture.py): positions are invented, but the dates, the 52-week labels,
the supported window and the DATED / fallback switch are the real code paths.
"""

from __future__ import annotations

import os
import socket
from pathlib import Path

import pytest

import sky_kernel_fixture as F
from game.engine1.adapters import dated_sky as D
from game.engine1.session import ExploreSession
from game.sky import provider as P
from game.sky import status as S

pytest.importorskip("PySide6")
KDIR = os.environ.get(P.ENV_KERNEL_DIR)  # read before the fixture hides it, as in test_sky_kernel_status.py


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def no_network(*a, **k):
        raise AssertionError("network use attempted")

    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(socket, "getaddrinfo", no_network)
    monkeypatch.delenv(P.ENV_KERNEL_DIR, raising=False)
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture()
def kdir(tmp_path, monkeypatch):
    return F.write(tmp_path, monkeypatch)


class Page:
    """An explore page driven like the game drives it: ``week`` is what the game's week function returns."""

    def __init__(self, source, start_year: int, week: int = 0):
        from PySide6.QtWidgets import QApplication

        from game.engine1.widget import Engine1Page

        self.app = QApplication.instance() or QApplication([])
        self.week = week
        self.ses = ExploreSession(week=week, source=source, start_year=start_year)
        self.page = Engine1Page(self.ses, week_fn=lambda: self.week, year_fn=lambda: start_year)
        self.page.show()

    def open_panel(self, on: bool = True) -> None:
        self.page.btn_sky.setChecked(on)

    def advance(self, weeks: int = 1) -> None:
        self.week += weeks
        self.page._tick()

    def strip(self) -> str:
        return self.page.lbl_date.full_text()

    def panel_first(self) -> str:
        return self.page.sky_panel.toPlainText().split("\n", 1)[0]

    def panel(self) -> str:
        return self.page.sky_panel.toPlainText()

    def close(self) -> None:
        self.page.release()
        self.page.deleteLater()
        self.app.processEvents()


@pytest.fixture()
def pages():
    made = []

    def make(*a, **k) -> Page:
        made.append(Page(*a, **k))
        return made[-1]

    yield make
    for p in made:
        p.close()


def _in_sync(p: Page) -> None:
    assert p.panel_first() == p.strip() == p.ses.date_line()


def test_reported_sequence_2035(kdir, pages):
    p = pages(D.load_source(kdir), 2035)
    p.open_panel()
    assert "하늘 2035-01-01 00:00 TDB" in p.panel_first()
    _in_sync(p)
    p.page.set_hour(24)  # preview +24 h
    assert "하늘 2035-01-02 00:00 TDB" in p.strip() and "미리보기 +1.00일(표시만)" in p.strip()
    _in_sync(p)
    p.page.reset_preview()
    p.advance()  # the game moves on one week
    assert "하늘 2035-01-08 00:00 TDB" in p.strip() and "게임 2035년 W02" in p.strip()
    _in_sync(p)
    p.open_panel(False)
    p.open_panel(True)  # reopen: same text as before closing
    _in_sync(p)
    assert "하늘 2035-01-08" in p.panel_first()


def test_week_advance_with_preview_still_set(kdir, pages):
    """The game advancing while a preview is set: strip and panel move together (the preview hour is kept)."""
    p = pages(D.load_source(kdir), 2035)
    p.open_panel()
    p.page.set_hour(24)
    p.advance()
    assert "하늘 2035-01-09 00:00 TDB" in p.strip()
    _in_sync(p)


def test_every_hour_of_a_day_and_scroll_is_kept(kdir, pages):
    p = pages(D.load_source(kdir), 2035)
    p.open_panel()
    bar = p.page.sky_panel.verticalScrollBar()
    bar.setValue(bar.maximum())
    end, rest = bar.value(), p.panel().split("\n", 1)[1]
    for h in range(0, 25):
        p.page.set_hour(h)
        _in_sync(p)
        assert f"2035-01-0{1 + h // 24} {h % 24:02d}:00 TDB" in p.panel_first()
        assert p.panel().split("\n", 1)[1] == rest  # only the first line moves
    assert bar.value() == end  # the reader's place in the list is not reset


@pytest.mark.parametrize("start", [1836, 1957, 2035])
def test_three_starts_and_the_end_of_the_supported_window(kdir, pages, start):
    last = D.last_week_on_or_before(start, 2100, 12, 31.0)
    p = pages(D.load_source(kdir), start)
    p.open_panel()
    assert f"하늘 {start}-01-01 00:00 TDB" in p.panel_first()
    p.page.set_hour(24)
    assert f"하늘 {start}-01-02 00:00 TDB" in p.panel_first()
    _in_sync(p)
    p.page.reset_preview()
    p.advance(last - p.week - 1)
    _in_sync(p)
    assert "실제 날짜 하늘: 사용 중" in p.panel()
    p.advance()  # the last supported week
    _in_sync(p)
    p.page.set_hour(10_000)  # the preview is held inside 2100-12-31 .. and stays dated
    _in_sync(p)
    assert p.ses.dated and "2101" not in p.panel_first().split("TDB")[0]
    p.page.reset_preview()
    p.advance()  # past 2100: schematic; the whole report changes once
    assert not p.ses.dated and "지원 기간 밖" in p.panel() and "도식" in p.panel_first()
    _in_sync(p)
    p.page.set_hour(24)  # previews in the schematic: still the same first line as the strip
    _in_sync(p)
    p.page.reset_preview()
    p.advance(-1)  # back inside (a load of an earlier save)
    assert p.ses.dated and "실제 날짜 하늘: 사용 중" in p.panel()
    _in_sync(p)


def test_fallback_without_kernels(pages):
    """No kernel folder: schematic all the time; the first line still follows preview and week."""
    p = pages(D.load_source(None), 1957)
    p.open_panel()
    assert not p.ses.dated and "도식" in p.panel_first() and "게임 1957년 W01" in p.panel_first()
    _in_sync(p)
    p.page.set_hour(24)
    _in_sync(p)
    p.advance()
    assert "게임 1957년 W02" in p.panel_first()
    _in_sync(p)
    p.open_panel(False)
    p.advance()
    p.open_panel(True)
    assert "게임 1957년 W03" in p.panel_first()
    _in_sync(p)


def test_no_kernel_rehash_and_no_report_rebuild_while_the_date_moves(kdir, pages, monkeypatch):
    p = pages(D.load_source(kdir), 2035)
    p.open_panel()
    calls = {"sha": 0, "open": 0, "report": 0}

    def count(name, fn):
        def wrapped(*a, **k):
            calls[name] += 1
            return fn(*a, **k)
        return wrapped

    monkeypatch.setattr(P, "_sha256", count("sha", P._sha256))
    monkeypatch.setattr(S, "open_sky", count("open", S.open_sky))
    monkeypatch.setattr(D, "load_source", count("open", D.load_source))
    monkeypatch.setattr(type(p.ses), "sky_report", count("report", type(p.ses).sky_report))
    for h in range(0, 48, 3):
        p.page.set_hour(h)
    for _ in range(5):
        p.advance()
    _in_sync(p)
    assert calls == {"sha": 0, "open": 0, "report": 0}
    p.advance(D.last_week_on_or_before(2035, 2100, 12, 31.0))  # leaves the window: one rebuild, no hashing
    assert calls == {"sha": 0, "open": 0, "report": 1}
    p.open_panel(False)
    p.open_panel(True)  # reopening rebuilds the text from the stored status only
    assert calls == {"sha": 0, "open": 0, "report": 2}


def test_closed_panel_is_not_written(kdir, pages):
    p = pages(D.load_source(kdir), 2035)
    p.open_panel()
    p.open_panel(False)
    before = p.panel()
    p.page.set_hour(24)
    p.advance()
    assert p.panel() == before  # hidden: nothing is computed for it; reopening refreshes it
    p.open_panel(True)
    _in_sync(p)


@pytest.mark.skipif(not KDIR, reason="no kernels: the REAL files are not checked here")
def test_reported_sequence_with_the_real_kernels(pages):
    """The reported sequence on the REAL four files."""
    p = pages(D.load_source(KDIR), 2035)
    p.open_panel()
    assert p.ses.dated and "실제 날짜 하늘: 사용 중" in p.panel()
    p.page.set_hour(24)
    assert "하늘 2035-01-02 00:00 TDB" in p.panel_first()
    _in_sync(p)
    p.page.reset_preview()
    p.advance()
    assert "하늘 2035-01-08 00:00 TDB" in p.panel_first()
    _in_sync(p)
    p.open_panel(False)
    p.open_panel(True)
    _in_sync(p)


@pytest.mark.parametrize("scenario,start", [("scenario_1836.json", 1836), ("scenario_1957.json", 1957),
                                            ("scenario_2035.json", 2035)])
def test_game_economy_and_save_untouched(kdir, pages, tmp_path, scenario, start):
    """Driving the open panel through previews, weeks and reopening never changes the game: same state hash,
    same money, byte-identical save, same week."""
    from game.core.engine import SimulationCore
    from game.core.persistence import save_simulation

    core = SimulationCore.load_scenario(str(Path(__file__).resolve().parents[1] / "data" / scenario), seed=42)
    core.step_week()
    before = (core.state.compute_state_hash(), core.state.total_system_money(), core.current_week,
              save_simulation(core, tmp_path / "a.sgs").read_bytes())
    p = pages(D.load_source(kdir), start, week=core.current_week)
    p.page.week_fn = lambda: core.current_week
    p.open_panel()
    for h in (0, 24, -24, 168, 0):
        p.page.set_hour(h)
        p.page._tick()
    p.open_panel(False)
    p.open_panel(True)
    _in_sync(p)
    after = (core.state.compute_state_hash(), core.state.total_system_money(), core.current_week,
             save_simulation(core, tmp_path / "b.sgs").read_bytes())
    assert after == before
