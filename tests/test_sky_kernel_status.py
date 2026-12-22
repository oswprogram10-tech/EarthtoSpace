"""ETS-M5D-SKY-KERNEL-STATUS-R1: which of the four files is missing, damaged or too short, whether the date or the
files are the reason for the schematic, and what is not implemented. All files here are SYNTHETIC
(tests/sky_kernel_fixture.py) except in the last test, which needs EARTHTOSPACE_SKY_KERNEL_DIR."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

import sky_kernel_fixture as F
from game.engine1.adapters import dated_sky as D
from game.engine1.adapters import earthtospace as A
from game.engine1.session import ExploreSession
from game.sky import provider as P
from game.sky import status as S
from game.sky.timescale import et_from_tdb_calendar

ROOT = Path(__file__).resolve().parents[1]
KDIR = os.environ.get(P.ENV_KERNEL_DIR)
BSP, PCK, BPC, FK = P.REQUIRED_FILES
MANIFEST = P.MANIFEST_PATH


def states(st) -> dict:
    return {f.name: f.state for f in st.files}


def session(kdir, week=0, start_year=2035) -> ExploreSession:
    return ExploreSession(week=week, source=D.load_source(kdir), start_year=start_year)


@pytest.fixture(autouse=True)
def offline(monkeypatch, request):
    """No test here may use the network, and none sees the developer's own folder unless it asks for it."""
    def no_network(*a, **k):
        raise AssertionError("network use attempted")

    if "page" not in request.fixturenames:
        monkeypatch.setattr(socket, "create_connection", no_network)
        monkeypatch.setattr(socket, "getaddrinfo", no_network)
    monkeypatch.delenv(P.ENV_KERNEL_DIR, raising=False)


@pytest.fixture()
def kdir(tmp_path, monkeypatch):
    return F.write(tmp_path, monkeypatch)


# ---------------------------------------------------------------------- files
def test_all_in_order(kdir):
    pv, st = S.open_sky(kdir)
    assert pv is not None and st.ready and set(states(st).values()) == {"OK"} and S.reason(st) == ""
    assert st.coverage == ("1800-01-01", "2200-01-01")
    text = "\n".join(S.file_lines(st))
    assert "정상 4개" in text and "1800-01-01 ~ 2200-01-01" in text


def test_synthetic_files_are_refused_by_the_real_manifest(kdir, monkeypatch):
    monkeypatch.setattr(P, "MANIFEST_PATH", MANIFEST)
    pv, st = S.open_sky(kdir)
    assert pv is None and st.code == "SIZE" and set(states(st).values()) == {"SIZE"}


def test_folder_not_set_and_folder_not_found_are_told_apart(tmp_path, monkeypatch):
    pv, st = S.open_sky()
    assert pv is None and st.code == "DIR_NOT_SET" and "지정되지 않음" in S.reason(st)
    assert set(states(st).values()) == {"UNCHECKED"}  # nothing was looked at, so nothing is called missing
    pv, st = S.open_sky(tmp_path / "nowhere")
    assert pv is None and st.code == "DIR_MISSING" and "찾을 수 없어" in S.reason(st)
    assert set(states(st).values()) == {"MISSING"}
    monkeypatch.setenv(P.ENV_KERNEL_DIR, str(tmp_path / "nowhere"))
    assert S.open_sky()[1] == st


@pytest.mark.parametrize("name", P.REQUIRED_FILES)
def test_one_file_missing_cut_or_altered(kdir, name):
    path = kdir / name
    good = path.read_bytes()
    path.unlink()
    st = S.open_sky(kdir)[1]
    assert st.code == "FILE_MISSING" and states(st) == {n: "MISSING" if n == name else "OK" for n in P.REQUIRED_FILES}
    assert "파일이 없음 1개: " + name in S.reason(st)
    path.write_bytes(good[:-10])
    st = S.open_sky(kdir)[1]
    f = next(f for f in st.files if f.name == name)
    assert st.code == "SIZE" and f.state == "SIZE" and (f.bytes_expected, f.bytes_found) == (len(good), len(good) - 10)
    path.write_bytes(good[:-1] + bytes([good[-1] ^ 1]))
    st = S.open_sky(kdir)[1]
    assert st.code == "HASH" and states(st) == {n: "HASH" if n == name else "OK" for n in P.REQUIRED_FILES}
    assert "검증 실패" in S.reason(st) and name in S.reason(st)


def test_every_problem_is_listed_at_once(kdir):
    (kdir / BSP).unlink()
    (kdir / FK).write_bytes(b"x")
    (kdir / PCK).write_bytes((kdir / PCK).read_bytes().replace(b"1000.", b"2000."))
    st = S.open_sky(kdir)[1]
    assert states(st) == {BSP: "MISSING", PCK: "HASH", BPC: "OK", FK: "SIZE"}
    assert BSP in S.reason(st) and "2개" in S.reason(st) and PCK in S.reason(st) and FK in S.reason(st)


@pytest.mark.parametrize("key, name", [("spk", BSP), ("moon", BPC)])
def test_verified_file_that_is_too_short_in_time(tmp_path, monkeypatch, key, name):
    make = F.spk if key == "spk" else F.moon_pck
    d = F.write(tmp_path, monkeypatch, **{key: make(et_from_tdb_calendar(1849, 12, 26.0), F.HI)})
    pv, st = S.open_sky(d)
    assert pv is None and st.code == "RANGE" and states(st)[name] == "RANGE" and list(states(st).values()).count("OK") == 3
    assert "기간 부족" in S.reason(st) and name in S.reason(st) and st.coverage is None


@pytest.mark.parametrize("bad", [dict(fk=b"KPL/FK\n\\begindata\nX = 1\n\\begintext\n"), dict(spk=F.moon_pck()),
                                 dict(pck=b"not a kernel")])
def test_verified_file_with_unusable_content(tmp_path, monkeypatch, bad):
    pv, st = S.open_sky(F.write(tmp_path, monkeypatch, **bad))
    assert pv is None and st.code == "FORMAT" and "내용을 읽을 수 없음" in S.reason(st)
    # the file is named when the provider knows it; otherwise none of the four is called fine
    assert (states(st)[FK] == "FORMAT" and FK in S.reason(st)) if "fk" in bad else set(states(st).values()) == {"SAME"}


def test_broken_list_and_unexpected_error_never_raise(kdir, monkeypatch):
    P.MANIFEST_PATH.write_text("{", encoding="utf-8")
    pv, st = S.open_sky(kdir)
    assert pv is None and st.code == "MANIFEST" and "목록을 읽을 수 없음" in S.reason(st) and S.file_lines(st)
    monkeypatch.setattr(P, "SkyProvider", lambda *_: 1 / 0)
    pv, st = S.open_sky(kdir)
    assert pv is None and st.code == "UNEXPECTED" and S.reason(st)


# ---------------------------------------------------------------------- files, date and start year are separate
def test_state_tells_files_from_date(kdir, tmp_path):
    ok = session(kdir)
    assert ok.dated and ok.sky_state == D.DATED and "사용 중" in ok.sky_report()
    last = D.last_week_on_or_before(2035, 2100, 12, 31.0)
    for week, want in ((last, D.DATED), (last + 1, D.OUT_OF_RANGE)):
        ses = session(kdir, week)
        assert ses.sky_state == want and ses.dated == (want == D.DATED)
    text = ses.sky_report()
    assert "자료는 정상이나 날짜가 지원 기간 밖" in text and "정상 4개" in text and "자료 문제" not in text
    assert P.ENV_KERNEL_DIR not in text  # the files are fine: no advice to set the folder
    bad = session(tmp_path / "none", last + 1)  # both wrong: the files come first
    assert bad.sky_state == D.NO_DATA and "자료 문제" in bad.sky_report() and P.ENV_KERNEL_DIR in bad.sky_report()
    assert session(kdir, start_year=0).sky_state == D.NO_START_YEAR


@pytest.mark.parametrize("start", [1836, 1957, 2035])
def test_supported_weeks_of_each_start_are_exact(kdir, start):
    last = D.last_week_on_or_before(start, 2100, 12, 31.0)
    assert f"0주 ~ {last}주" in session(kdir, start_year=start).sky_report()
    assert session(kdir, 0, start).dated and session(kdir, last, start).dated
    assert not session(kdir, last + 1, start).dated


def test_ten_bodies_have_dates_and_32_do_not(kdir):
    ses = session(kdir)
    text = ses.sky_report()
    assert "실제 위치 지원 10개: 태양, 수성, 금성, 지구, 달, 화성, 목성, 토성, 천왕성, 해왕성" in text
    assert "실제 위치 미구현 32개" in text and len(ses.unsupported()) == 32
    assert set(D.BODIES) == set(ses.scene.bodies) == set(ses.scene.sky(ses.t_s).snap.bodies)


def test_schematic_is_the_same_whatever_is_wrong(kdir, tmp_path):
    plain = A.build_scene()
    (kdir / BSP).write_bytes(b"damaged")
    for d in (None, tmp_path / "none", kdir):
        ses = session(d, 9)
        for b in plain.bodies:
            assert np.array_equal(ses.scene.position(b, ses.t_s), plain.position(b, ses.t_s))


def test_no_text_holds_the_folder_path(kdir, tmp_path):
    (kdir / PCK).unlink()
    for d in (kdir, tmp_path / "none"):
        ses = session(d)
        for text in (ses.date_line(), ses.sky_report(), repr(ses.scene.source.status)):
            assert str(tmp_path) not in text and tmp_path.name not in text


# ---------------------------------------------------------------------- nothing else changes
@pytest.mark.parametrize("scenario, start", [("1836", 1836), ("1957", 1957), ("2035", 2035)])
def test_reading_the_files_changes_no_file_and_no_game_state(kdir, tmp_path, scenario, start):
    """Same state hash (RNG state and money included) and byte-identical save, with the date screen used each week."""
    from game.core.engine import SimulationCore
    from game.core.persistence import save_simulation

    def run(look: bool):
        core = SimulationCore.load_scenario(str(ROOT / "data" / f"scenario_{scenario}.json"), seed=42)
        out = []
        for _ in range(6):
            core.step_week()
            if look:
                ses = session(kdir, core.state.current_week, start)
                ses.set_hour(30)
                assert ses.dated and ses.sky_report()
                ses.frame(0.0, 320, 240)
            out.append((core.state.compute_state_hash(), int(core.state.rng_state), core.state.total_system_money()))
        return out, save_simulation(core, tmp_path / "save.bin").read_bytes()

    before = {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in kdir.iterdir()}
    assert run(True) == run(False)
    assert before == {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in kdir.iterdir()}


def test_redistribution_is_still_not_approved_and_no_kernel_is_in_the_repo():
    doc = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert doc["redistribution"] == "NOT_APPROVED" and "NOT in the installer" in doc["purpose"]
    need = [e for e in doc["files"] if e["file"] in P.REQUIRED_FILES]
    assert len(need) == 4 and sum(e["bytes"] for e in need) == 132_814_000  # 126.66 MiB
    names = {e["file"] for e in doc["files"]} - {"README.txt"}
    assert not [p for d in ("assets", "data", "game", "tests") for p in (ROOT / d).rglob("*") if p.name in names]


# ---------------------------------------------------------------------- the page and the tool
def test_open_panel_follows_a_change_of_state(kdir, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from game.engine1.widget import Engine1Page

    app = QApplication.instance() or QApplication([])
    last = D.last_week_on_or_before(2035, 2100, 12, 31.0)
    now = [last]
    page = Engine1Page(session(kdir, last), week_fn=lambda: now[0], year_fn=lambda: 2035)
    try:
        page.show()
        page.btn_sky.setChecked(True)
        assert "실제 날짜 하늘: 사용 중" in page.sky_panel.toPlainText()
        now[0] = last + 1  # the game runs past 2100
        page._tick()
        assert "지원 기간 밖" in page.sky_panel.toPlainText() and "도식" in page.lbl_date.full_text()
        now[0] = last
        page._tick()
        assert "실제 날짜 하늘: 사용 중" in page.sky_panel.toPlainText()
    finally:
        page.release()
        page.deleteLater()
        app.processEvents()


def _tool(*args, env=None):
    e = {k: v for k, v in os.environ.items() if k != P.ENV_KERNEL_DIR}
    return subprocess.run([sys.executable, "tools/sky_kernel_status.py", *args], cwd=ROOT, capture_output=True,
                          encoding="utf-8", env={**e, **(env or {})})


def test_tool_reports_and_answers_by_exit_code(tmp_path):
    r = _tool("--json", str(tmp_path / "o.json"))
    assert r.returncode == 1 and "폴더가 지정되지 않음" in r.stdout, r.stderr
    doc = json.loads((tmp_path / "o.json").read_text(encoding="utf-8"))
    assert doc["state"] == "NO_DATA" and doc["data"]["code"] == "DIR_NOT_SET"
    assert len(doc["dated_bodies"]) == 10 and len(doc["undated_bodies_ko"]) == 32


@pytest.mark.skipif(not KDIR, reason="no kernels: the REAL files are not checked here")
def test_real_files():
    pv, st = S.open_sky(KDIR)
    assert pv is not None and st.ready and st.coverage == ("1549-12-31", "2650-01-25")
    assert sum(f.bytes_found for f in st.files) == 132_814_000
    for start in (1836, 1957, 2035):
        last = D.last_week_on_or_before(start, 2100, 12, 31.0)
        assert session(KDIR, 0, start).dated and session(KDIR, last, start).dated
    assert _tool("--kernels", KDIR).returncode == 0
    assert _tool("--kernels", KDIR, "--week", "3444").returncode == 1
