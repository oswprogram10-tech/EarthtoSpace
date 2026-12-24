"""M5-D Pluto/Charon P1 R2: the independent Windows HOLD of feca5d7 (switch ON only; OFF is unchanged).

P1  Pluto switch ON with plu060 missing or incomplete: the other 10 / 29 bodies were computed, then the map closed
    with WGL "the buffer cannot be empty". Pluto stays in the scene (its plu060 check is a named state), has no place,
    and the overview still sent ``guide_orbit("pluto")`` = a (0, 3) array to ``ctx.buffer``. The same crash came with
    a valid place now but a missing orbit sample (a path is never bridged). Fixed in frame.py (no line without a place
    or with fewer than 2 points), render.py (an empty line never reaches the GPU) and nav.py (a body without a place is
    neither marked nor opened from the overview). The other bodies and the current view are kept.
P2a The open "날짜 정보" panel kept Charon's distance of the first instant after a date change (2035-01-01 + 72 h still
    showed the 01-01 number; closing and reopening showed the right one): with the Pluto switch ON the report is
    rebuilt when its text changes (kernel files are not hashed again).
P2b 1836 / 1957 (before plu060's fitted span 1978..2024-04-03) said "예측(궤도 해 작성 이후)": they are a backward
    integration; the wording now tells backward from forecast. Display only: no position, file or switch changes.

SYNTHETIC plu060 files over the real ExtendedSky (as tests/test_engine1_pluto_system.py); a real GL context (EGL) for
the GPU path, skipped without one.
"""

from __future__ import annotations

import socket

import numpy as np
import pytest
import test_engine1_pluto_system as PS
from sky_ext_synth import line_segment

from game.engine1.adapters import dated_sky as D
from game.engine1.frame import RenderFrame
from game.engine1.nav import BODY, SYSTEM, View


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def no_network(*a, **k):
        raise AssertionError("network use attempted")

    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(socket, "getaddrinfo", no_network)
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="module")
def gl():
    moderngl = pytest.importorskip("moderngl")
    try:
        ctx = moderngl.create_standalone_context(require=330, backend="egl")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"no EGL context: {exc}: the GPU path is NOT checked here")
    yield ctx
    ctx.release()


def _render(ctx, ses, fr):
    """The frame through the real renderer (EngineRenderer, every pass): raises what the GPU path raises."""
    from game.engine1.render import EngineRenderer

    r = EngineRenderer(ctx, ses.assets)
    fbo = ctx.simple_framebuffer((fr.width, fr.height), components=4)
    try:
        r.render(fbo, (0, 0, fr.width, fr.height), fr)
        return np.frombuffer(fbo.read(components=3), np.uint8)
    finally:
        fbo.release()
        r.release()


def _system_frame(ses):
    ses.reset_path()
    assert ses.nav.current.level == SYSTEM
    return ses.frame(0.0, 320, 200)


# --------------------------------------------------------------------------------- the four plu060 states, ON
def _missing(tmp_path):
    cat = PS.plu_files(tmp_path, PS.date_segments())
    (tmp_path / "plu060.bsp").unlink()
    return PS.source_with(tmp_path, cat)


def _damaged(tmp_path):
    cat = PS.plu_files(tmp_path, PS.date_segments())
    raw = bytearray((tmp_path / "plu060.bsp").read_bytes())
    raw[-100] ^= 0xFF  # same size, other bytes: the catalogue hash refuses it
    (tmp_path / "plu060.bsp").write_bytes(bytes(raw))
    return PS.source_with(tmp_path, cat)


def _outside(tmp_path):  # the file covers 1836 and 1957 only: no place on 2035 (instant 2)
    return PS.source_with(tmp_path, PS.plu_files(tmp_path, PS.date_segments(dates=(0, 1))))


def _one_body(tmp_path):  # a file without Charon: rejected whole
    return PS.source_with(tmp_path, PS.plu_files(tmp_path, PS.date_segments(which=(999,))))


NO_PLACE = {"missing": _missing, "damaged": _damaged, "outside_date": _outside, "one_body": _one_body}


@pytest.mark.parametrize("case", sorted(NO_PLACE))
def test_no_place_for_pluto_the_overview_has_no_empty_line_marker_or_target(tmp_path, case):
    src = NO_PLACE[case](tmp_path)
    try:
        ses, t = PS.at(src, 2)
        ses.hour = t / 3600.0
        assert not {"pluto", "charon"} & PS.drawn(ses, ses.t_s) and "pluto" in ses.scene.bodies
        assert ses.scene.guide_orbit("pluto", ses.t_s).shape == (0, 3)  # what used to reach ctx.buffer
        fr = _system_frame(ses)
        assert fr.orbit_lines and all(len(p) >= 2 for p in fr.orbit_lines)
        planets = [b for b in ses.scene.children(ses.scene.star) if b != "pluto"]
        assert len(fr.orbit_lines) == len(planets) == 8  # every other body keeps its line
        assert View(BODY, "pluto") not in ses.nav.targets(t_s=ses.t_s)
        assert {m.view.focus for m in fr.markers} == set(planets)
        assert not ses.nav.open(View(BODY, "pluto"), 0.0, ses.t_s)  # cannot be selected
        assert ses.nav.current == View(SYSTEM, ses.scene.star)  # the view is kept
        assert ses.facts() and "명왕성: 그리지 않음" in ses.sky_report()
    finally:
        D.release_source(src)


def test_place_now_but_a_missing_orbit_sample_keeps_pluto_selectable_without_a_line(PS_dates_source):
    """plu060 covers the instant but not the 248-year path (the reported second case): Pluto is drawn and can be
    opened; only its line is left out, never bridged and never an empty GPU buffer."""
    ses, t = PS.at(PS_dates_source, 2)
    ses.hour = t / 3600.0
    assert {"pluto", "charon"} <= PS.drawn(ses, ses.t_s)
    assert ses.scene.guide_orbit("pluto", ses.t_s).shape == (0, 3)
    fr = _system_frame(ses)
    assert len(fr.orbit_lines) == 8 and all(len(p) >= 2 for p in fr.orbit_lines)
    assert View(BODY, "pluto") in ses.nav.targets(t_s=ses.t_s)
    assert "pluto" in {m.view.focus for m in fr.markers}
    assert ses.nav.open(View(BODY, "pluto"), 0.0, ses.t_s)
    ses.nav.finish(ses.t_s)
    fr = ses.frame(0.0, 320, 200)
    assert ses.nav.current == View(BODY, "pluto") and {"pluto", "charon"} <= {b.id for b in fr.bodies}
    assert any("계 질량중심(9)에서" in x for x in ses.facts())


@pytest.fixture
def PS_dates_source(tmp_path):  # noqa: N802 - the P1 module's fixture under a local name
    src = PS.source_with(tmp_path, PS.plu_files(tmp_path, PS.date_segments()))
    yield src
    D.release_source(src)


@pytest.mark.parametrize("case", sorted(NO_PLACE) + ["sample_missing"])
def test_the_gpu_path_draws_the_overview_without_the_empty_buffer_error(gl, tmp_path, case):
    """The reported crash itself, through the real renderer: before R2 this raised
    "the buffer cannot be empty" (moderngl) for each case."""
    src = PS.source_with(tmp_path, PS.plu_files(tmp_path, PS.date_segments())) if case == "sample_missing" \
        else NO_PLACE[case](tmp_path)
    try:
        ses, t = PS.at(src, 2)
        ses.hour = t / 3600.0
        img = _render(gl, ses, _system_frame(ses))
        assert img.size == 320 * 200 * 3 and img.max() > 0  # something (the Sun, the planets) is drawn
    finally:
        D.release_source(src)


def test_the_renderer_skips_a_line_with_fewer_than_two_points(gl):
    """Defence in depth: even a frame that carries an empty or one-point line draws (nothing for that line)."""
    from game.engine1.render import EngineRenderer

    ses, _ = PS.at(D.SkySource(None), 2)
    fr = _system_frame(ses)
    base = _render(gl, ses, fr)
    bad = RenderFrame(**{**fr.__dict__, "orbit_lines": [*fr.orbit_lines, np.zeros((0, 3), np.float32),
                                                       np.zeros((1, 3), np.float32)]})
    assert np.array_equal(_render(gl, ses, bad), base)
    assert EngineRenderer  # imported: the module under test


def test_selected_pluto_losing_its_place_steps_back_and_keeps_the_others(tmp_path):
    """Pluto open on 1957 (covered), then a date the file does not cover: back to the overview, the others drawn."""
    src = _outside(tmp_path)
    try:
        ses, t = PS.at(src, 1)
        ses.hour = t / 3600.0
        ses.reset_path([View(BODY, "pluto")])
        assert ses.nav.current == View(BODY, "pluto")
        ses.refresh(week=52 * 80)  # about 80 years later: outside the two dates of the file
        assert ses.nav.current == View(SYSTEM, ses.scene.star)
        assert not {"pluto", "charon"} & PS.drawn(ses, ses.t_s)
        fr = ses.frame(0.0, 320, 200)
        assert len(fr.orbit_lines) == 8 and {b.id for b in fr.bodies} >= {"sun", "earth", "neptune"}
    finally:
        D.release_source(src)


def test_facts_of_a_pluto_view_without_a_place_never_raise(tmp_path):
    """If the info line is asked for before the view steps back (one frame), it says why instead of failing."""
    src = _missing(tmp_path)
    try:
        ses, t = PS.at(src, 2)
        ses.hour = t / 3600.0
        ses.nav.stack.append(View(BODY, "pluto"))  # as if it had been open before the file went away
        assert ses.facts() == ["명왕성: 그리지 않음 · plu060 파일 없음"]
        assert ses.leave_hidden() and ses.nav.current.level == SYSTEM
    finally:
        D.release_source(src)


# ----------------------------------------------------------------------------- P2a: the open date panel, ON
class _Page:
    def __init__(self, src, start_year):
        from PySide6.QtWidgets import QApplication

        from game.engine1.session import ExploreSession
        from game.engine1.widget import Engine1Page

        self.app = QApplication.instance() or QApplication([])
        self.ses = ExploreSession(week=0, source=src, start_year=start_year)
        self.page = Engine1Page(self.ses, week_fn=lambda: 0, year_fn=lambda: start_year)
        self.page.show()

    def panel(self) -> str:
        return self.page.sky_panel.toPlainText()

    def close(self):
        self.page.release()
        self.page.deleteLater()
        self.app.processEvents()


@pytest.fixture
def circle_source(tmp_path):
    pytest.importorskip("PySide6")
    # 999 and 901 on straight lines through their Horizons states of 2035-01-01 00:00 TDB, +- 5 days (test geometry:
    # Charon's distance from Pluto changes with the date, as it does in plu060)
    et0 = PS.et_of(PS.INSTANTS[2][1])
    segs = [line_segment(n, 9, et0, *PS.hv(f"{n}@9", 2), half=5 * PS.DAY) for n in (999, 901)]
    src = PS.source_with(tmp_path, PS.plu_files(tmp_path, segs))
    yield src
    D.release_source(src)


def _charon_line(text: str) -> str:
    return next(x for x in text.splitlines() if x.lstrip().startswith("카론:"))


def test_charon_distance_in_the_open_panel_follows_the_date(circle_source):
    p = _Page(circle_source, 2035)
    try:
        p.page.btn_sky.setChecked(True)
        first = _charon_line(p.panel())
        assert "하늘 2035-01-01 00:00 TDB" in p.panel().split("\n", 1)[0]
        p.page.set_hour(72)  # the reported +72 h
        assert "하늘 2035-01-04 00:00 TDB" in p.panel().split("\n", 1)[0]
        now = _charon_line(p.panel())
        assert now == _charon_line(p.ses.sky_report())  # the same text as a fresh report (= reopening)
        assert now != first  # Charon moved around Pluto in 3 days: the number changed
        p.page.btn_sky.setChecked(False)
        p.page.btn_sky.setChecked(True)
        assert p.panel() == p.ses.sky_report()  # closing and reopening shows nothing different
    finally:
        p.close()


def test_the_panel_keeps_its_place_and_rebuilds_only_on_a_new_text(circle_source, monkeypatch):
    p = _Page(circle_source, 2035)
    try:
        p.page.btn_sky.setChecked(True)
        calls = {"set": 0}
        real = p.page.sky_panel.setPlainText

        def counted(text):
            calls["set"] += 1
            real(text)

        monkeypatch.setattr(p.page.sky_panel, "setPlainText", counted)
        bar = p.page.sky_panel.verticalScrollBar()
        bar.setValue(bar.maximum() // 2)
        keep = bar.value()
        before = p.panel().split("\n")
        p.page.set_hour(0)  # same instant: same text, nothing rewritten
        assert calls["set"] == 0 and p.panel().split("\n") == before
        p.page.set_hour(5)
        after = p.panel().split("\n")
        assert calls["set"] == 0 and bar.value() == keep  # rewritten line by line in place: the place is kept
        assert len(after) == len(before) and after == p.ses.sky_report().split("\n")
        changed = [i for i, (a, b) in enumerate(zip(before, after)) if a != b]
        assert changed[0] == 0 and any("카론:" in after[i] for i in changed)  # the date line and Charon's line
    finally:
        p.close()


def test_the_panel_follows_when_the_two_stop_being_drawn(circle_source):
    """+6 days is past the synthetic file: the open panel says so at once, as a reopened one would."""
    p = _Page(circle_source, 2035)
    try:
        p.page.btn_sky.setChecked(True)
        assert "카론: 위치 출처" in p.panel()
        p.page.set_hour(6 * 24)
        assert p.panel() == p.ses.sky_report() and "카론: 그리지 않음" in p.panel()
        p.page.set_hour(0)
        assert p.panel() == p.ses.sky_report() and "카론: 위치 출처" in p.panel()
    finally:
        p.close()


def test_the_switched_on_refresh_never_checks_or_opens_a_file_again(circle_source, monkeypatch):
    """The ON refresh rebuilds the text from the stored file status: no hash, no open, no new ExtendedSky."""
    import hashlib

    from game.sky import ext_provider as EP
    from game.sky import provider as P
    from game.sky import status as S

    p = _Page(circle_source, 2035)
    try:
        p.page.btn_sky.setChecked(True)
        calls = {"hash": 0, "open": 0}

        def count(name, fn):
            def wrapped(*a, **k):
                calls[name] += 1
                return fn(*a, **k)
            return wrapped

        monkeypatch.setattr(P, "_sha256", count("hash", P._sha256))
        monkeypatch.setattr(hashlib, "md5", count("hash", hashlib.md5))
        monkeypatch.setattr(hashlib, "sha256", count("hash", hashlib.sha256))
        monkeypatch.setattr(S, "open_sky", count("open", S.open_sky))
        monkeypatch.setattr(D, "load_source", count("open", D.load_source))
        monkeypatch.setattr(EP, "ExtendedSky", count("open", EP.ExtendedSky))
        for h in range(0, 100, 7):
            p.page.set_hour(h)
            assert p.panel() == p.ses.sky_report()
        assert calls == {"hash": 0, "open": 0}
    finally:
        p.close()


# ---------------------------------------------------------------------- P2b: backward vs forecast, display only
@pytest.mark.parametrize("i, expect", [(0, "backward"), (1, "backward"), (2, "forecast"), (3, "forecast")])
def test_backward_dates_are_not_called_after_the_orbit_solution(PS_dates_source, i, expect):
    ses, t = PS.at(PS_dates_source, i)
    ses.hour = t / 3600.0
    s = ses.scene.sky(ses.t_s)
    for k in D.PLUTO_SYSTEM:
        assert s.ext[k].position_evidence == "predicted"  # the catalogue word is unchanged
        first = D.pluto_lines(s, k, PS_dates_source.pluto.sky)[0]
        if expect == "backward":
            assert "과거 방향 역산" in first and "1978-01-01 이전" in first and "궤도 해 작성 이후" not in first
        else:
            assert first.endswith(D.EVIDENCE_KO["predicted"]) and "역산" not in first
    report = ses.sky_report()
    assert ("과거 방향 역산" in report) == (expect == "backward")


def test_the_evidence_wording_rule_alone():
    spans = PS.CAT["bodies"][[b["body_id"] for b in PS.CAT["bodies"]].index("pluto")]["orbit"]["spans"]
    ko = D.position_evidence_ko
    assert ko("predicted", spans, "1836-01-01").startswith("과거 방향 역산")
    assert ko("predicted", spans, "1977-12-31").startswith("과거 방향 역산")
    assert ko("fitted_unsplit", spans, "1978-01-01") == D.EVIDENCE_KO["fitted_unsplit"]
    assert ko("predicted", spans, "2024-04-03") == D.EVIDENCE_KO["predicted"]
    assert ko("predicted", None, "1836-01-01") == D.EVIDENCE_KO["predicted"]  # no spans: the word as before
    pallas = [{"from": "1836-01-01", "to": "2026-01-01", "evidence": "observed"},
              {"from": "2026-01-01", "to": "2101-01-01", "evidence": "predicted"}]
    assert ko("predicted", pallas, "2030-01-01") == D.EVIDENCE_KO["predicted"]


def test_the_positions_are_the_same_numbers_as_before(PS_dates_source):
    """R2 changes wording and guards only: Pluto's and Charon's numbers at the four dates are Horizons' (as in P1)."""
    for i in range(len(PS.INSTANTS)):
        ses, t = PS.at(PS_dates_source, i)
        s = ses.scene.sky(t)
        assert np.max(np.abs(s.ext["charon"].offset_from_parent_km - PS.hv("901@999", i)[0])) < PS.TOL_KM


# -------------------------------------------------------------------------------------------------- OFF, unchanged
def test_off_the_overview_and_the_panel_take_the_old_path(monkeypatch):
    monkeypatch.delenv(D.ENV_PLUTO, raising=False)
    src = D.SkySource(PS.StubProvider())
    try:
        ses, t = PS.at(src, 2)
        assert not ses.pluto_switch_on() and "pluto" not in ses.scene.bodies and len(ses.scene.bodies) == 10
        fr = _system_frame(ses)
        assert len(fr.orbit_lines) == 8 and len(ses.nav.targets(t_s=ses.t_s)) == 8
    finally:
        D.release_source(src)

