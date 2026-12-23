"""ETS-ENDGAME-UI-RAW-R1: the default-OFF product entry of the 2100 settlement preview (raw values only).

Checked here: the snapshot gives the collector exactly what the state gives; the player sees only what the screens'
visibility rule shows; prestige equality is named and never ranked; the notice and the window tell 2100 from the
sandbox after it on the three stock starts (2099 W52 -> 2101 W2, save and reopen); opening it changes no state, RNG,
money or save byte; unset, the app never imports it; nothing is cut at 100/125/150 % screen scale.
"""

from __future__ import annotations

import ast
import dataclasses
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from endgame.calendar import year_and_week
from endgame.player_view import LIMITS, OTHER_SCOPE, arrival_notice, build_player_view, phase_of, player_lines, shown
from endgame.raw_metrics import collect_raw_metrics
from endgame.score import WEIGHTS
from endgame.snapshot_view import SnapshotView
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation
from game.politics.polity_foundation import site_shown

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = {"1836": "data/scenario_1836.json", "1957": "data/scenario_1957.json", "2035": "data/scenario_2035.json"}
W01 = {"1836": 13728, "1957": 7436, "2035": 3380}
EUR, BRZ = 2, 4  # 2035 rows


def _core(path: str, weeks: int = 0, seed: int = 42) -> SimulationCore:
    core = SimulationCore.load_scenario(path, seed=seed)
    for _ in range(weeks):
        core.step_week()
    return core


def _fingerprint(core) -> tuple:
    st = core.state
    return core.get_state_hash(), int(st.rng_state), float(st.total_system_money()), int(st.current_week)


# ------------------------------------------------------------------------------------------------ snapshot reading
@pytest.mark.parametrize("path", [*SCENARIOS.values(), "data/m1_scenario.json"])
def test_the_snapshot_gives_the_collector_exactly_what_the_state_gives(path):
    core = _core(path)
    for _ in range(2):
        a = dataclasses.asdict(collect_raw_metrics(core.state))
        snap = core.create_snapshot()
        assert dataclasses.asdict(collect_raw_metrics(SnapshotView(snap))) == a
        for _ in range(6):
            core.step_week()


def test_the_new_snapshot_fields_are_read_only_copies_and_change_nothing(tmp_path):
    core = _core(SCENARIOS["2035"], weeks=2)
    st = core.state
    before = _fingerprint(core)
    p1 = save_simulation(core, tmp_path / "a.sgs").read_bytes()
    snap = core.create_snapshot()
    for name in ("country_prestige", "country_subject_type", "country_subject_of", "region_self_sufficiency_ema",
                 "region_explored"):
        arr = getattr(snap, name)
        assert not arr.flags.writeable and np.array_equal(arr, getattr(st, name)), name
        assert not np.shares_memory(arr, getattr(st, name)), name
        with pytest.raises(ValueError):
            arr[0] = arr[0]
    assert _fingerprint(core) == before
    assert save_simulation(core, tmp_path / "b.sgs").read_bytes() == p1


# ------------------------------------------------------------------------------------------------ what a player sees
@pytest.mark.parametrize("key", sorted(SCENARIOS))
def test_the_visibility_rule_is_the_screens_own(key):
    core = _core(SCENARIOS[key], weeks=1)
    st, snap = core.state, core.create_snapshot()
    for p in range(int(st.country_id.shape[0])):
        for r in range(int(st.region_id.shape[0])):
            assert shown(snap, p, r) == site_shown(st, p, r), (p, r)


def test_an_unexplored_foreign_base_is_not_told_to_the_player():
    core = _core(SCENARIOS["2035"], weeks=1)
    st, snap = core.state, core.create_snapshot()
    raw = collect_raw_metrics(st)
    bennu = int(st.region_code_to_idx["neo_bennu"])
    assert not site_shown(st, EUR, bennu) and int(st.region_owner_country_id[bennu]) == BRZ
    hidden_pop = int(snap.region_pop[bennu])
    assert hidden_pop > 0  # there is something to hide
    eu = build_player_view(snap, EUR)
    brz = next(r for r in eu.rows if r.tag == "BRZ")
    raw_brz = next(c for c in raw.countries if c.tag == "BRZ")
    assert brz.space_pop == raw_brz.non_earth_pop - hidden_pop and brz.scope == OTHER_SCOPE
    text = "\n".join(player_lines(eu))
    assert snap.region_display_names[bennu] not in text and "neo_bennu" not in text and "베누" not in text
    # every other row carries the same words, so no row tells whether something was left out
    assert {r.scope for r in eu.rows if not r.is_player} == {OTHER_SCOPE} and LIMITS[2] in text
    me = next(r for r in eu.rows if r.is_player)
    raw_eu = next(c for c in raw.countries if c.tag == "EUR")
    assert (me.gdp, me.space_pop, me.scope) == (raw_eu.gdp_weekly_value_added, raw_eu.non_earth_pop, "")
    assert all(b.name != snap.region_display_names[bennu] for b in eu.own_bases)
    # Brazil itself sees its base, complete
    own = build_player_view(snap, BRZ)
    me = next(r for r in own.rows if r.is_player)
    assert me.space_pop == raw_brz.non_earth_pop and any(b.pop == hidden_pop for b in own.own_bases)


def test_other_countries_gdp_counts_visible_places_only():
    core = _core(SCENARIOS["2035"], weeks=1)
    st, snap = core.state, core.create_snapshot()
    from endgame.raw_metrics import gdp_by_country

    full = gdp_by_country(st)
    for p in range(int(st.country_id.shape[0])):
        v = build_player_view(snap, p)
        for i, r in enumerate(v.rows):
            if r.is_player:
                assert r.gdp == full[i]
            else:
                assert r.gdp <= full[i] + 1e-9


def test_equal_prestige_is_named_and_nothing_is_ranked_or_scored():
    core = _core(SCENARIOS["2035"], weeks=1)
    st = core.state
    st.country_prestige[[0, 1, 3, 5]] = 310.0  # separate test fixture: this in-memory copy only
    v = build_player_view(core.create_snapshot(), EUR)
    names = {r.tag: r.name for r in v.rows}
    us = next(r for r in v.rows if r.tag == "USA")
    assert set(us.equal_prestige_with) == {names["CHI"], names["INI"], names["IDN"]}
    assert next(r for r in v.rows if r.tag == "EUR").equal_prestige_with == ()
    assert v.equal_prestige == (f"동일 위신 310: {names['USA']}, {names['CHI']}, {names['INI']}, {names['IDN']}. "
                                "위신이 같아도 합성 점수, 공동 순위, 승자는 아직 정하지 않습니다.",)
    assert all(r.rank is None and r.score is None for r in v.rows) and v.winner is None
    assert dict(v.weights) == WEIGHTS == {"prestige": 0.30, "gdp": 0.30, "space": 0.25, "milestone": 0.15}
    text = "\n".join(player_lines(v))
    assert "점수 미정" in text and "1위" not in text and "승자:" not in text
    assert v.sol == "태양계 통합 연방 조기 승리: 조건이 아직 정해지지 않아 판정하지 않습니다."


# ------------------------------------------------------------------------------------------------ 2100 and after
@pytest.mark.parametrize("key", sorted(SCENARIOS))
def test_phase_and_notice_tell_2100_from_the_sandbox_after_it(key):
    start = int(key)
    w = W01[key]
    assert (year_and_week(start, w - 1), phase_of(start, w - 1), arrival_notice("before", "x")) == ((2099, 52), "before", None)
    for week, ph in ((w, "during"), (w + 51, "during"), (w + 52, "after"), (w + 53, "after")):
        assert phase_of(start, week) == ph
    t, text = arrival_notice("during", "2100년 1주차")
    assert t == "2100년 결산 해" and text.startswith("이 알림이 뜬 시점: 2100년 1주차. 그때 게임은 결산 해(2100년 1주차~52주차) 안에")
    assert "자동으로 끝나거나 승자를 정하지 않습니다" in text and "지금은" not in text
    t, text = arrival_notice("after", "2101년 1주차")
    assert t == "결산 해가 지난 게임" and text.startswith("이 알림이 뜬 시점: 2101년 1주차. 그때 결산 해(2100년 1주차~52주차)는 이미 지났고")
    assert "2100년 당시의 값은 저장되어 있지 않아 보여 줄 수 없고" in text and "지금은" not in text
    assert arrival_notice("after", "2101년 1주차", loaded=True)[1].startswith("불러온 게임입니다. 이 알림이 뜬 시점: 2101년 1주차.")


# ------------------------------------------------------------------------------------------------ product entry
def test_only_the_app_entry_imports_it_and_only_behind_its_switch():
    """Since ETS-M5C-ENDGAME-2100-A there are two windows, each behind its own switch; the imports of the settlement
    record inside game/ are checked in tests/test_endgame_settlement.py."""
    hits = subprocess.run(["git", "grep", "-l", "-E", r"(from|import) endgame", "--", "build"], cwd=ROOT,
                          capture_output=True, text=True).stdout.split()
    assert hits == ["build/m2_app.py"]
    tree = ast.parse((ROOT / "build/m2_app.py").read_text(encoding="utf-8"))
    guarded = []
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and "EARTHTOSPACE_ENDGAME_" in ast.unparse(node.test):
            guarded += [n for n in ast.walk(node) if isinstance(n, ast.ImportFrom) and n.module.startswith("endgame")]
    every = [n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
             and "endgame" in ast.unparse(n)]
    assert every == guarded and [n.module for n in guarded] == ["endgame.ui", "endgame.settlement_ui"]


def test_unset_the_app_never_imports_it():
    env = {k: v for k, v in os.environ.items() if not k.startswith("EARTHTOSPACE_ENDGAME_")}
    env["QT_QPA_PLATFORM"] = "offscreen"
    out = subprocess.run([sys.executable, "-c", "import sys, build.m2_app; print(sorted(m for m in sys.modules "
                          "if m == 'endgame' or m.startswith('endgame.')))"], cwd=ROOT, env=env, capture_output=True,
                         text=True, timeout=300)
    assert out.returncode == 0 and out.stdout.strip().splitlines()[-1] == "[]", out.stderr[-2000:]


def test_switch_values():
    from endgame.ui import enabled

    assert [enabled({"EARTHTOSPACE_ENDGAME_PREVIEW": v}) for v in ("1", "on", "TRUE", " yes ")] == [True] * 4
    assert [enabled({"EARTHTOSPACE_ENDGAME_PREVIEW": v}) for v in ("", "0", "off", "no")] == [False] * 4
    assert enabled({}) is False


# ------------------------------------------------------------------------------------------------ in the main window
def _app():
    pytest.importorskip("PySide6")
    import game.core.engine  # noqa: F401  (before game.space: a pre-existing import order quirk)
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _settle(app):
    for _ in range(4):
        app.processEvents()


def _win(scenario: str, player: int, install: bool = True):
    app = _app()
    from game.ui.main_window import MainWindow

    w = MainWindow(scenario, player_country_id=player, start_worker=False)
    ctl = None
    if install:
        from endgame.ui import install as install_preview

        ctl = install_preview(w, force=True)
        assert ctl is not None and install_preview(w, force=True) is ctl
    w.resize(1460, 900)
    w.show()
    _settle(app)
    return app, w, ctl


def _week(w, app, player: int):
    d = w.worker._execute_one_week(False, 1, player)
    w.worker.state_diff_ready.emit(d)
    _settle(app)
    return d


def test_off_adds_nothing_to_the_window(monkeypatch):
    monkeypatch.delenv("EARTHTOSPACE_ENDGAME_PREVIEW", raising=False)
    app, w, _ = _win(SCENARIOS["2035"], EUR, install=False)
    try:
        from endgame.ui import MENU_TEXT, install

        assert install(w) is None and getattr(w, "endgame_preview", None) is None
        assert MENU_TEXT not in [a.text() for a in w.menuBar().actions()]
    finally:
        w.close()


def _view_dict(core, player):
    return dataclasses.asdict(build_player_view(core.create_snapshot(), player))


@pytest.mark.parametrize("key", sorted(SCENARIOS))
def test_2099w52_to_2101w2_in_the_window_with_save_and_reopen(key, tmp_path, game_font):  # noqa: F811
    player = 0
    app, w, ctl = _win(SCENARIOS[key], player)
    try:
        from endgame.ui import MENU_TEXT

        assert MENU_TEXT in [a.text() for a in w.menuBar().actions()]
        core = w.worker._core
        _week(w, app, player)
        assert ctl.notice is None and ctl.noticed == set()  # nothing in the opening years
        core.state.current_week = W01[key] - 1  # separate test fixture: this window's in-memory copy only
        dlg = ctl.open_preview()
        _settle(app)
        assert dlg.view.reference_date == "2099년 52주차" and dlg.view.phase == "before" and not dlg.stale.isVisible()
        assert "기준 시점: 2099년 52주차 (지금 값)" in dlg.body.toPlainText()
        _week(w, app, player)  # -> 2100 W01
        assert ctl.notice.isVisible() and ctl.notice.phase == "during" and ctl.noticed == {"during"}
        assert ctl.notice.text.text().startswith("이 알림이 뜬 시점: 2100년 1주차.") and ctl.notice.now.text() == "지금: 2100년 1주차"
        assert dlg.stale.isVisible() and "2099년 52주차 기준" in dlg.stale.text() and "지금은 2100년 1주차" in dlg.stale.text()
        assert dlg.view.reference_date == "2099년 52주차"  # the open window keeps its week until refreshed
        ctl.notice.continue_btn.click()
        _settle(app)
        assert not ctl.notice.isVisible() and int(core.state.current_week) == W01[key]  # dismissing changes nothing
        dlg.refresh_btn.click()
        _settle(app)
        assert dlg.view.reference_date == "2100년 1주차" and not dlg.stale.isVisible()
        before = _fingerprint(core)
        html1 = dlg.body.toHtml()
        for _ in range(3):  # repeated opening: same text, same state
            ctl.open_preview()
            _settle(app)
            assert dlg.body.toHtml() == html1
        assert _fingerprint(core) == before
        view_w01 = _view_dict(core, player)
        p = save_simulation(core, tmp_path / "w01.sgs")
        saved = p.read_bytes()
        for _ in range(51):  # -> 2100 W52: still the settlement year, no second notice
            _week(w, app, player)
        assert year_and_week(int(core.state.start_year), int(core.state.current_week)) == (2100, 52)
        assert ctl.noticed == {"during"} and not ctl.notice.isVisible()
        _week(w, app, player)  # -> 2101 W01: the sandbox after 2100
        assert ctl.notice.isVisible() and ctl.notice.phase == "after" and ctl.noticed == {"during", "after"}
        ctl.notice.open_btn.click()
        _settle(app)
        text = dlg.body.toPlainText()
        assert not ctl.notice.isVisible() and dlg.isVisible() and dlg.view.phase == "after"
        assert "지금은 2101년 1주차이고 게임은 계속 진행 중입니다." in text
        assert "아래 값은 2100년 당시의 값이 아니라 지금의 값입니다." in text and "기준 시점: 2101년 1주차 (지금 값)" in text
        _week(w, app, player)  # -> 2101 W02
        assert year_and_week(int(core.state.start_year), int(core.state.current_week)) == (2101, 2)
        assert dlg.stale.isVisible() and "지금은 2101년 2주차" in dlg.stale.text()
        # reopen the 2100 W01 save in the same window: its own values, its phase told once more, no 2101 values kept
        w.worker._try_load(str(p), player, 1)
        _settle(app)
        core2 = w.worker._core
        assert int(core2.state.current_week) == W01[key] and _view_dict(core2, player) == view_w01
        assert dlg.view.reference_date == "2100년 1주차" and dlg.body.toHtml() == html1
        assert ctl.notice.isVisible() and ctl.notice.phase == "during" and ctl.noticed == {"during"}
        assert ctl.notice.text.text().startswith("불러온 게임입니다. 이 알림이 뜬 시점: 2100년 1주차.")
        assert ctl.notice.now.text() == "지금: 2100년 1주차"
        assert p.read_bytes() == saved
        again = load_simulation(p)
        assert again.get_state_hash() == core2.get_state_hash() == before[0]
    finally:
        w.close()


def test_165_weeks_with_it_open_change_no_state_rng_money_or_any_of_12_saves(tmp_path):
    """One window with the preview opened and refreshed every week, one without it: 165 weeks, 12 saves."""
    app, a, ctl = _win(SCENARIOS["2035"], EUR)
    _, b, _ = _win(SCENARIOS["2035"], EUR, install=False)
    try:
        saves = 0
        for week in range(166):
            if week % 15 == 0:
                assert _fingerprint(a.worker._core) == _fingerprint(b.worker._core), week
                pa = save_simulation(a.worker._core, tmp_path / f"a{week}.sgs").read_bytes()
                pb = save_simulation(b.worker._core, tmp_path / f"b{week}.sgs").read_bytes()
                assert pa == pb, week
                saves += 1
            if week == 165:
                break
            _week(a, app, EUR)
            ctl.open_preview()
            ctl.refresh()
            _settle(app)
            _week(b, app, EUR)
        assert saves == 12 and int(a.worker._core.state.current_week) == 165
    finally:
        a.close()
        b.close()


def test_the_window_hides_the_unexplored_foreign_base(game_font):  # noqa: F811
    app, w, ctl = _win(SCENARIOS["2035"], EUR)
    try:
        _week(w, app, EUR)
        st = w.worker._core.state
        bennu = int(st.region_code_to_idx["neo_bennu"])
        name = str(st.region_display_names[bennu])
        text = ctl.open_preview().body.toPlainText()
        assert name not in text and "neo_bennu" not in text and "[보이는 지역만]" in text
    finally:
        w.close()


# ------------------------------------------------------------------------------------------------ notice regressions
def _save_at(path: str, week: int, out: Path) -> Path:
    """Separate test fixture: a stock game loaded and its week counter moved to ``week``, saved to ``out``."""
    core = _core(path, weeks=1)
    core.state.current_week = week
    return save_simulation(core, out)


@pytest.mark.parametrize("key", sorted(SCENARIOS))
def test_the_notice_follows_the_game_and_a_load_closes_it(key, tmp_path, game_font):  # noqa: F811
    player = 0
    app, w, ctl = _win(SCENARIOS[key], player)
    try:
        core = w.worker._core
        core.state.current_week = W01[key] - 1  # separate test fixture: this window's in-memory copy only
        p2099 = save_simulation(core, tmp_path / "2099w52.sgs")
        _week(w, app, player)  # -> 2100 W01: the notice appears
        n = ctl.notice
        assert n.isVisible() and n.phase == "during" and n.week == W01[key]
        for k in (2, 3):  # left open while the game goes on: it keeps the week it appeared and shows today
            _week(w, app, player)
            assert n.isVisible() and n.text.text().startswith("이 알림이 뜬 시점: 2100년 1주차.")
            assert n.now.text() == f"지금: 2100년 {k}주차" and "지금은" not in n.text.text()
        # rollback: the 2099 W52 save of the same game closes the notice; reaching 2100 again tells it again
        w.worker._try_load(str(p2099), player, 1)
        _settle(app)
        assert not n.isVisible() and ctl.noticed == set() and n.text.text() == "" and n.phase == ""
        assert int(w.worker._core.state.current_week) == W01[key] - 1
        _week(w, app, player)
        assert n.isVisible() and n.text.text().startswith("이 알림이 뜬 시점: 2100년 1주차.") and n.now.text() == "지금: 2100년 1주차"
        # cross-load: another start's 2101 W01 save closes this notice and tells its own phase with its own date
        other = sorted(k2 for k2 in SCENARIOS if k2 != key)
        pa = _save_at(SCENARIOS[other[0]], W01[other[0]] + 52, tmp_path / "other_2101.sgs")
        w.worker._try_load(str(pa), player, 1)
        _settle(app)
        assert ctl.start_year == int(other[0]) and n.isVisible() and n.phase == "after" and ctl.noticed == {"after"}
        assert n.text.text().startswith("불러온 게임입니다. 이 알림이 뜬 시점: 2101년 1주차.") and n.now.text() == "지금: 2101년 1주차"
        _week(w, app, player)
        assert n.now.text() == "지금: 2101년 2주차" and n.text.text().startswith("불러온 게임입니다. 이 알림이 뜬 시점: 2101년 1주차.")
        # cross-load into a third start's 2099: no notice is left over and none is due
        pb = _save_at(SCENARIOS[other[1]], W01[other[1]] - 1, tmp_path / "third_2099.sgs")
        w.worker._try_load(str(pb), player, 1)
        _settle(app)
        assert ctl.start_year == int(other[1]) and not n.isVisible() and ctl.noticed == set()
        dlg = ctl.open_preview()
        _settle(app)
        assert dlg.view.reference_date == "2099년 52주차" and dlg.view.phase == "before"
    finally:
        w.close()


# ------------------------------------------------------------------------------------------------ prestige text
def test_different_raw_prestige_never_looks_the_same_and_an_exact_tie_stays_one_text():
    core = _core(SCENARIOS["2035"], weeks=1)
    st = core.state
    st.country_prestige[[0, 1, 3, 5]] = 310.0  # separate test fixture: this in-memory copy only
    st.country_prestige[EUR] = 310.001
    v = build_player_view(core.create_snapshot(), EUR)
    eu = next(r for r in v.rows if r.tag == "EUR")
    tied = [r for r in v.rows if r.tag in ("USA", "CHI", "INI", "IDN")]
    assert eu.prestige_label == "310.001" and eu.equal_prestige_with == ()
    assert {r.prestige_label for r in tied} == {"310"} and all(len(r.equal_prestige_with) == 3 for r in tied)
    assert len(v.equal_prestige) == 1 and v.equal_prestige[0].startswith("동일 위신 310: ")
    assert next(r for r in v.rows if r.tag == "EUR").name not in v.equal_prestige[0]
    text = "\n".join(player_lines(v))
    assert "위신 310.001," in text and text.count("위신 310 (동일 위신:") == 4
    assert all(r.rank is None and r.score is None for r in v.rows) and v.winner is None


def test_prestige_labels_part_every_different_value_and_join_every_equal_one():
    import math
    import random

    from endgame.preview import prestige_labels

    rng = random.Random(7)
    cases = [[310.0, 310.0, 310.0, 310.0, 310.001], [125.4567, 125.4571, 125.46], [0.1 + 0.2, 0.3],
             [1234567.0, math.nextafter(1234567.0, 2e6)], [140.0, 140.0000001, 95.0, 95.0]]
    for _ in range(200):
        base = rng.choice([0.0, 50.0, 310.0, 1999.5])
        cases.append([base + rng.choice([0.0, 0.004, 0.0004, 1e-9, -0.001, 0.5]) for _ in range(6)])
    for values in cases:
        labels = prestige_labels(values)
        assert set(labels) == {float(x) for x in values}
        assert len(set(labels.values())) == len(labels), (values, labels)  # different values never look the same
        for x in values:
            assert labels[float(x)] == labels[float(x)]
    # values that already differ at two decimals keep the old text
    assert prestige_labels([140.0, 130.0, 125.0, 95.25]) == {140.0: "140", 130.0: "130", 125.0: "125", 95.25: "95.25"}
    assert prestige_labels([1234.5, 310.0, 310.001]) == {310.0: "310", 310.001: "310.001", 1234.5: "1,234.5"}


# ------------------------------------------------------------------------------------------------ screen scale
def _whole(app, ctl) -> None:
    from PySide6.QtCore import QRect, Qt

    for d in (ctl.dialog, ctl.notice):
        g = d.screen().availableGeometry()
        assert d.width() <= g.width() and d.height() <= g.height(), (d.size(), g)
        for btn in d.findChildren(type(ctl.dialog.close_btn)):
            hint = btn.sizeHint()
            assert btn.width() >= hint.width() and btn.height() >= hint.height(), (btn.text(), btn.size(), hint)
            assert d.rect().contains(btn.geometry()), btn.text()
    body = ctl.dialog.body
    assert body.horizontalScrollBar().maximum() == 0
    assert body.document().size().width() <= body.viewport().width() + 1
    flags = int(Qt.TextFlag.TextWordWrap) | int(Qt.AlignmentFlag.AlignLeft)
    for label in (ctl.notice.text, ctl.notice.now):
        assert label.text()
        need = label.fontMetrics().boundingRect(QRect(0, 0, label.width(), 10_000), flags, label.text())
        assert need.width() <= label.width() and need.height() <= label.height(), (need, label.size())


def test_nothing_is_cut_in_the_window(game_font):  # noqa: F811
    app, w, ctl = _win(SCENARIOS["2035"], EUR)
    try:
        w.worker._core.state.current_week = W01["2035"] + 52  # separate test fixture: 2101 W01
        _week(w, app, EUR)
        ctl.notice.open_btn.click()
        ctl.on_week_number(int(w.worker._core.state.current_week))
        ctl.notice.show()
        _settle(app)
        _whole(app, ctl)
        expected = float(os.environ.get("ETS_EXPECT_SCALE", "0"))
        ratio = app.primaryScreen().devicePixelRatio()
        assert ratio == expected if expected else ratio > 0
    finally:
        w.close()


@pytest.mark.parametrize("scale", ["1", "1.25", "1.5"])
def test_nothing_is_cut_at_a_screen_scale(scale, game_font):  # noqa: F811
    """Qt reads the scale once per process, so the window test runs again in its own process."""
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_SCALE_FACTOR=scale, ETS_EXPECT_SCALE=scale)
    out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(Path(__file__)), "-k",
                          "nothing_is_cut_in_the_window or 2099w52_to_2101w2 or notice_follows"], env=env,
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900, cwd=ROOT)
    assert out.returncode == 0 and "7 passed" in out.stdout, out.stdout[-3000:]


from test_m5b_arcadia_ui import game_font  # noqa: E402,F401  (tests/ is on sys.path under pytest)
