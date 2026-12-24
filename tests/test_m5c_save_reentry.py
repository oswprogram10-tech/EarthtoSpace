"""ETS-M5C-POST76-SAVE-REENTRY: a window started with the D04 / 2100 settings gets back to its own saves after a normal one, says what
each save needs, and never writes over a save of another kind. Real saves of real games; nothing is mocked but file dialogs."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import msgpack
import pytest
import zstandard as zstd

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

import game.core.engine  # noqa: F401  (engine before game.space)
from game.core import experiment_save as XS
from game.core import save_kind as K
from game.core.commands import DeliveryContractCommand
from game.core.engine import SimulationCore
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.economy import delivery_settlement as D
from game.economy import power_rules as P
from game.ui.worker import SimWorker

ROOT = Path(__file__).resolve().parents[1]
ERAS = ("1836", "1957", "2035")
SETS = [(False, False), (False, True), (True, False), (True, True)]  # (D04, 2100)
FORMATS = {(False, False): (6,), (False, True): (5302, 6), (True, False): (5301, 6), (True, True): (5302, 5301, 6)}


def scen(era: str) -> str:
    return str(ROOT / f"data/scenario_{era}.json")


def sha(p) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def flags(monkeypatch, d: bool, e: bool) -> None:
    for name, on in ((D.ENV_FLAG, d), (K.ENDGAME_FLAG, e)):
        monkeypatch.setenv(name, "1") if on else monkeypatch.delenv(name, raising=False)


def formats(path) -> tuple[int, ...]:
    raw, out = zstd.ZstdDecompressor().decompress(Path(path).read_bytes()), []
    p = msgpack.unpackb(raw, raw=False)
    while True:
        out.append(p["__save_format__"])
        if out[-1] == 5302:
            p = msgpack.unpackb(p["inner"], raw=False)
        elif out[-1] == 5301:
            p = p["state"]
        else:
            return tuple(out)


def sign(core, r_code: str = "mars_arcadia") -> int:
    """Two real contracts on Arcadia (test values, not approved numbers); returns the player row."""
    st = core.state
    r = st.region_code_to_idx[r_code]
    c = int(st.region_owner_country_id[r])
    plant = next(b for b in range(st.bldg_id.shape[0]) if int(st.bldg_region_id[b]) == r and D._makes(st, b, D.GOODS[0]))
    core.set_player_country(c)
    core.enqueue_commands([DeliveryContractCommand(c, "sign", int(st.region_uid[r]), int(st.bldg_uid[plant]), g, 11.0, 1e6, 6e4, 50)
                           for g in D.GOODS])
    return c


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def saves(tmp_path_factory):
    """One save of every kind and start; 2035 D04 games hold two paid contracts."""
    out, files = tmp_path_factory.mktemp("kinds"), {}
    for era in ERAS:
        for d, e in SETS:
            core = SimulationCore.load_scenario(scen(era), m5c_delivery=d, endgame_settlement=e)
            core.set_player_country(0)
            if d and era == "2035":
                sign(core)
            for _ in range(14 if era == "2035" else 1):
                core.step_week()
            files[era, d, e] = save_simulation(core, out / f"{era}_{int(d)}{int(e)}.sgs")
    assert sum(c["paid"] for c in core.state.m5c_delivery["contracts"]) > 0
    return files


def window(monkeypatch, era, d, e) -> SimWorker:
    flags(monkeypatch, d, e)
    w = SimWorker(scen(era))
    w.failed, w.told, w.said = [], [], []
    w.load_failed.connect(w.failed.append)
    w.load_explained.connect(w.told.append)
    w.status_message.connect(w.said.append)
    return w


# --------------------------------------------------------------------------------------- opening: fresh and after a normal save
@pytest.mark.parametrize("d,e", SETS)
@pytest.mark.parametrize("era", ERAS)
def test_every_window_opens_the_same_saves_before_and_after_a_normal_one(era, d, e, app, saves, monkeypatch):
    w = window(monkeypatch, era, d, e)
    before = {k: sha(p) for k, p in saves.items()}
    normal = saves[era, False, False]
    for after_normal in (False, True):
        for fd, fe in SETS:
            if after_normal:
                assert w._try_load(str(normal), 0, 1) is not None
                assert not w._core.state.m5c_delivery  # D04 is not switched on in a normal save
            running, week_hash = w._core, w._core.get_state_hash()
            w.failed.clear()
            ok = w._try_load(str(saves[era, fd, fe]), 0, 1) is not None
            assert ok == (fd <= d and fe <= e), (after_normal, fd, fe, w.failed)
            if ok:
                assert bool(w._core.state.m5c_delivery) == fd and (w._core.endgame is not None) == e
            else:
                assert w._core is running and running.get_state_hash() == week_hash
                text = w.failed[-1]
                assert "여는 방법" in text and all(f"{f}=1" in text for f, on in ((D.ENV_FLAG, fd), (K.ENDGAME_FLAG, fe)) if on)
    assert before == {k: sha(p) for k, p in saves.items()}  # opening and refusing write nothing


def test_the_kinds_are_told_apart(saves, tmp_path):
    for (era, d, e), p in saves.items():
        assert formats(p) == FORMATS[d, e]
        assert K.read_kind(p) == K.SaveKind(d, e, int(era))
    (tmp_path / "x.sgs").write_bytes(b"no save")
    assert K.read_kind(tmp_path / "x.sgs") is None and K.read_kind(tmp_path / "none.sgs") is None
    for odd in ({"__save_format__": True}, {"__save_format__": 5301}, {"__save_format__": 5302, "inner": b""}, {"__save_format__": 7},
                {"__save_format__": 2101, "__experiment__": "ets.experiment.pol21.m4_2_1bc"}, {"__save_format__": 6, "__experiment__": "x"}):
        (tmp_path / "o.sgs").write_bytes(zstd.compress(msgpack.packb(odd)))
        assert K.read_kind(tmp_path / "o.sgs") is None, odd


def test_the_contracts_come_back_exactly_and_go_on(app, saves, monkeypatch):
    path = saves["2035", True, True]
    w = window(monkeypatch, "2035", True, True)
    assert w._try_load(str(path), 0, 1) is not None
    whole = w._core
    want, book, record = whole.get_state_hash(), D.encode(whole.state), whole.endgame
    payer = whole.player_country_id
    for _ in range(4):
        whole.step_week()
    assert w._try_load(str(saves["2035", False, False]), 0, 1) is not None
    normal = w._core
    off = load_simulation(saves["2035", False, False])
    for _ in range(4):  # the normal game in between: exactly the game an OFF window plays
        normal.step_week()
        off.step_week()
    assert normal.get_state_hash() == off.get_state_hash() and not normal.state.m5c_delivery
    assert w._try_load(str(path), 0, 1) == payer  # the payer is the country of the save, not of the game in between
    again = w._core
    assert (again.get_state_hash(), D.encode(again.state), again.endgame) == (want, book, record)
    for _ in range(4):
        again.step_week()
    assert again.get_state_hash() == whole.get_state_hash() and D.encode(again.state) == D.encode(whole.state)


# --------------------------------------------------------------------------------------- the way back is not a way around a rule
def test_only_the_start_the_window_was_opened_with_comes_back(app, saves, monkeypatch):
    w = window(monkeypatch, "2035", True, False)
    assert w._try_load(str(saves["1957", False, False]), 0, 1) is not None  # normal saves of another start open as before
    assert w._try_load(str(saves["1957", True, False]), 0, 1) is None
    assert "1957년 시나리오로 시작한 창" in w.failed[-1]
    assert w._try_load(str(saves["2035", True, False]), 0, 1) is not None
    assert w._try_load(str(saves["1957", True, False]), 0, 1) is None


def test_the_context_is_only_the_windows_own_d04_setting(monkeypatch):
    assert D.CONTEXT_KIND == "m5c_delivery"
    plain = SimulationCore.load_scenario(scen("1957"), m5c_delivery=False, endgame_settlement=False)
    own = SimulationCore.load_scenario(scen("1957"), m5c_delivery=True, endgame_settlement=False)
    ctx = XS.context_of(own)
    assert XS.session_context(ctx, plain) == ctx == XS.session_context(ctx, own)
    assert XS.session_context(XS.NO_CONTEXT, plain) == XS.NO_CONTEXT
    other = XS.ExperimentContext(True, "scenario_1957", ctx.geo_map_id, "m5a_journal")
    assert XS.session_context(other, plain) == XS.NO_CONTEXT  # other experiments: unchanged
    journal = SimulationCore.load_scenario(scen("1957"), civil_journal=True, m5c_delivery=False, endgame_settlement=False)
    assert XS.session_context(ctx, journal) == XS.context_of(journal) and K.kind_of(journal) is None


def _repack(src, out, change):
    p = msgpack.unpackb(zstd.ZstdDecompressor().decompress(Path(src).read_bytes()), raw=False)
    change(p)
    out.write_bytes(zstd.compress(msgpack.packb(p, use_bin_type=True)))
    return out


def test_unsupported_and_damaged_files_stay_refused_after_a_normal_save(app, saves, monkeypatch, tmp_path):
    w = window(monkeypatch, "2035", True, True)
    assert w._try_load(str(saves["2035", False, False]), 0, 1) is not None
    core, x = w._core, tmp_path / "x.sgs"
    d04, both = saves["2035", True, False], saves["2035", True, True]
    block = msgpack.unpackb(zstd.ZstdDecompressor().decompress(d04.read_bytes()), raw=False)["state"]["m5c_delivery"]
    for src, change, why in (
            (d04, lambda p: p.update(__experiment_version__=2), D.MSG_OTHER_VERSION),
            (d04, lambda p: p.update(geo_map_id="another"), "다른 시나리오나 지도"),
            (d04, lambda p: p["state"]["m5c_delivery"].update(next_id=9), "계약 번호가 이어지지 않습니다"),
            (d04, lambda p: p.update(__save_format__=6), D.MSG_BAD_MARK),
            (saves["2035", False, False], lambda p: p.update(m5c_delivery=block), D.MSG_PLAIN_BLOCK),
            (both, lambda p: p.update(__experiment_version__=1), "R1 검수 후보"),
            (both, lambda p: p.update(record_sha256="0" * 64), "손상"),
            (both, lambda p: p.update(inner=p["inner"][:-1]), "손상")):
        assert w._try_load(str(_repack(src, x, change)), 0, 1) is None and w._core is core
        assert why in w.failed[-1] and "여는 방법" not in w.failed[-1], w.failed[-1]  # the settings are not the reason


def test_no_past_is_made_up_for_a_normal_save(app, saves, monkeypatch):
    w = window(monkeypatch, "2035", True, True)
    assert w._try_load(str(saves["2035", False, False]), 0, 1) is not None
    led = w._core.endgame
    assert led.attached_week == w._core.current_week and led.weeks == () and led.settlement is None
    assert w.told and "실인도 정산: 이 저장에는 계약 기록이 없어" in w.told[-1] and "지나간 주는 채우지 않습니다" in w.told[-1]
    w.told.clear()
    assert w._try_load(str(saves["2035", True, True]), 0, 1) is not None and not w.told  # its own save: nothing to explain
    assert w._try_load(str(saves["2035", True, False]), 0, 1) is not None
    assert "2100 결산" in w.told[-1] and "실인도 정산: 이 저장에는" not in w.told[-1]


# --------------------------------------------------------------------------------------- saving: another kind is never written over
@pytest.mark.parametrize("d,e", SETS)
def test_a_save_of_another_kind_is_never_replaced(d, e, app, saves, monkeypatch, tmp_path):
    w = window(monkeypatch, "2035", d, e)
    own = K.SaveKind(d, e, 2035)
    assert w.game_save_kind() == own
    for fd, fe in SETS:
        p = tmp_path / f"{int(fd)}{int(fe)}.sgs"
        p.write_bytes(saves["2035", fd, fe].read_bytes())
        old = sha(p)
        w.said.clear()
        w._write_save(str(p), 0)
        if (fd, fe) == (d, e):
            assert sha(p) != old and formats(p) == FORMATS[d, e] and w.said == [f"저장 완료: {p.name}" + K.saved_text(own)]
            assert (own.flags == ()) == (w.said == [f"저장 완료: {p.name}"])
        else:
            assert sha(p) == old and w.said[-1].startswith("저장 실패: 그 이름의 파일은")
            new = K.free_name(p, own)
            assert not new.exists() and new.parent == p.parent
            w._write_save(str(new), 0)
            assert formats(new) == FORMATS[d, e] and sha(p) == old and K.free_name(p, own) != new
    assert not [x for x in tmp_path.iterdir() if x.suffix == ".tmp"]


def test_a_normal_save_kept_in_an_on_window_is_the_same_game_inside(app, saves, monkeypatch, tmp_path):
    src = saves["2035", False, False]
    w = window(monkeypatch, "2035", True, True)
    assert w._try_load(str(src), 0, 1) is not None
    w._write_save(str(tmp_path / "new.sgs"), 0)
    env = msgpack.unpackb(zstd.ZstdDecompressor().decompress((tmp_path / "new.sgs").read_bytes()), raw=False)
    assert env["inner"] == zstd.ZstdDecompressor().decompress(src.read_bytes())  # 5302(6), and the 6 inside is untouched
    off = window(monkeypatch, "2035", False, False)
    assert off._try_load(str(tmp_path / "new.sgs"), 0, 1) is None and K.ENDGAME_FLAG in off.failed[-1]
    assert off._try_load(str(src), 0, 1) is not None and not off.told  # the original still opens without the setting


def test_a_write_that_fails_leaves_no_new_and_no_changed_file(app, saves, monkeypatch, tmp_path):
    import game.atomic_io as A

    w = window(monkeypatch, "2035", True, True)
    p = tmp_path / "own.sgs"
    p.write_bytes(saves["2035", True, True].read_bytes())
    old = sha(p)

    def broken(*_a):
        raise OSError("disk")

    for step in ("replace", "link", "rename"):  # R2: an existing file is replaced, a new one is linked (Windows: renamed)
        monkeypatch.setattr(A.os, step, broken)
    for q in (p, tmp_path / "new.sgs"):
        w._write_save(str(q), 0)
        assert w.said[-1] == "저장 실패: disk"
    assert [x.name for x in tmp_path.iterdir()] == ["own.sgs"] and sha(p) == old


# --------------------------------------------------------------------------------------- the window
class Win:
    def __init__(self, era, monkeypatch, d, e):
        from game.ui.main_window import MainWindow

        flags(monkeypatch, d, e)
        self.warned, self.asked, self.title, self.start = [], [], "", ""
        monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: self.warned.append(a[2]))
        self.w = MainWindow(scen(era), player_country_id=0, start_worker=False)
        self.w.show()

    def load(self, p):
        self.w.worker._try_load(str(p), 0, 1)
        QApplication.processEvents()

    def save(self, monkeypatch, path, new: bool):
        def pick(_parent, title, start, _filter):
            self.title, self.start = title, start
            return str(path), ""

        def answer(box):
            self.asked.append(box.text())
            next(b for b in box.buttons() if b.text() == ("새 파일로 저장" if new else "취소")).click()

        monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(pick))
        monkeypatch.setattr(QMessageBox, "exec", answer)
        w = self.w.worker
        self.w._on_save_clicked()
        todo, w._pending_save_paths = w._pending_save_paths, []
        for p in todo:
            w._write_save(p, 0)
        return [Path(p) for p in todo]


@pytest.mark.parametrize("era", ERAS)
def test_the_window_explains_and_offers_a_new_file(era, app, saves, monkeypatch, tmp_path):
    g = Win(era, monkeypatch, True, True)
    try:
        old = tmp_path / "old.sgs"
        old.write_bytes(saves[era, False, False].read_bytes())
        before = sha(old)
        g.load(old)
        note = g.w._load_note
        assert note.isVisible() and not note.isModal() and "old.sgs (일반)" in note.text()
        assert g.save(monkeypatch, old, new=False) == [] and "2100 결산 형식" in g.title and Path(g.start).stem.endswith("_2100결산")
        (new,) = g.save(monkeypatch, old, new=True)
        assert len(g.asked) == 2 and new.name in g.asked[-1] and formats(new) == (5302, 6) and sha(old) == before
        assert g.save(monkeypatch, new, new=False) == [new] and len(g.asked) == 2  # its own kind: no question
        g.load(saves[era, True, True])  # back to the D04 save in the same window
        assert not g.warned and g.w._load_note is None and g.w.worker._core.state.m5c_delivery
        g.load(new)
        assert g.w._load_note is not None
    finally:
        g.w.close()


def test_the_off_window_is_as_before_and_names_the_settings(app, saves, monkeypatch, tmp_path):
    g = Win("2035", monkeypatch, False, False)
    try:
        p = tmp_path / "a.sgs"
        p.write_bytes(saves["2035", False, False].read_bytes())
        g.load(p)
        assert getattr(g.w, "_load_note", None) is None
        assert g.save(monkeypatch, p, new=False) == [p] and not g.asked
        assert g.title == "세이브 파일 저장" and Path(g.start).name == "solaris_2035.sgs"
        core = g.w.worker._core
        g.load(saves["2035", True, True])
        text = g.warned[-1]
        assert g.w.worker._core is core and "이 저장: 2100 결산 + 실인도 정산, 2035년 시작" in text and "지금 창: 일반" in text
        assert f"{K.ENDGAME_FLAG}=1 과 {D.ENV_FLAG}=1" in text
    finally:
        g.w.close()


def test_the_loader_itself_still_asks_for_a_context(saves):
    for key in ((True, False), (True, True), (False, True)):
        with pytest.raises(SaveLoadError):
            load_simulation(saves[("2035", *key)])


# ------------------------------------------------------------ ETS-M5B-POWER-SAVE-REOPEN-R1: the power rules test (2035) is a kind too
@pytest.fixture(scope="module")
def power(saves, tmp_path_factory):
    """(2100 record) -> a real power rules save, and the running game it came from."""
    out, made = tmp_path_factory.mktemp("power"), {}
    for e in (False, True):
        core = SimulationCore.load_scenario(scen("2035"), m5b_power=True, endgame_settlement=e)
        core.set_player_country(2)
        for _ in range(6):
            core.step_week()
        made[e] = (save_simulation(core, out / f"power_{int(e)}.sgs"), core)
    return made


def power_window(monkeypatch, e: bool = False, d: bool = False, on: bool = True) -> SimWorker:
    monkeypatch.setenv(P.ENV_FLAG, "1") if on else monkeypatch.delenv(P.ENV_FLAG, raising=False)
    return window(monkeypatch, "2035", d, e)


@pytest.mark.parametrize("e", (False, True))
def test_a_power_rules_window_gets_back_to_its_own_save(e, app, saves, power, monkeypatch):
    w = power_window(monkeypatch, e)
    files = [power[False][0], power[True][0], *saves.values()]
    before = [sha(p) for p in files]
    path, _core = power[e]
    for _ in range(2):
        assert w._try_load(str(path), 0, 1) == 2 and w._core.state.m5b_power  # the player of the save, by its permanent number
        w.told.clear()
        assert w._try_load(str(saves["2035", False, False]), 0, 1) is not None
        assert w._core.state.m5b_power == {} and "전력 규칙 시험" in w.told[-1] and "다시 열 수 있습니다" in w.told[-1]
    assert w._try_load(str(path), 0, 1) == 2
    twin = load_simulation(path, experiment=XS.context_of(power[e][1]))
    assert w._core.get_state_hash() == twin.get_state_hash()
    for _ in range(4):
        w._core.step_week()
        twin.step_week()
    assert w._core.get_state_hash() == twin.get_state_hash()
    assert before == [sha(p) for p in files] and not w.failed


def test_a_window_without_the_rules_never_opens_a_power_save_and_says_how(app, saves, power, monkeypatch):
    for d, e in SETS:
        w = power_window(monkeypatch, e, d, on=False)
        for after_normal in (False, True):
            if after_normal:
                assert w._try_load(str(saves["2035", False, False]), 0, 1) is not None
            running, digest = w._core, w._core.get_state_hash()
            assert w._try_load(str(power[False][0]), 0, 1) is None
            assert w._core is running and running.get_state_hash() == digest and not running.state.m5b_power
            text = w.failed[-1]
            assert f"{P.ENV_FLAG}=1" in text and "이 저장: 전력 규칙 시험" in text and "2035년 시나리오" in text
            assert (f"{D.ENV_FLAG} 은 끄고" in text) == d
    w = power_window(monkeypatch)
    assert w._try_load(str(saves["2035", True, False]), 0, 1) is None
    assert f"{P.ENV_FLAG} 은 끄고" in w.failed[-1] and f"{D.ENV_FLAG}=1" in w.failed[-1]
    assert w._try_load(str(power[True][0]), 0, 1) is None and f"{K.ENDGAME_FLAG}=1" in w.failed[-1]


def test_only_a_window_started_with_the_rules_has_the_context(power):
    assert XS._WINDOW_KINDS == (D.CONTEXT_KIND, P.CONTEXT_KIND)
    off, on = SimulationCore.load_scenario(scen("2035")), power[False][1]
    started = XS.context_of(on)
    assert XS.session_context(started, off) == started and XS.session_context(XS.NO_CONTEXT, off) == XS.NO_CONTEXT
    pair = SimulationCore.load_scenario(scen("2035"), m5b_power=True, m5b_settlement="m5b_settlement_uncrewed", m5b_combined=True)
    assert XS.session_context(started, pair) == XS.context_of(pair)  # a running experiment is asked itself
    assert XS.session_context(XS.context_of(pair), off) == XS.NO_CONTEXT and K.kind_of(pair) is None  # the others are as before


def test_damaged_and_foreign_power_saves_stay_refused_after_a_normal_save(app, saves, power, monkeypatch, tmp_path):
    w = power_window(monkeypatch)
    assert w._try_load(str(saves["2035", False, False]), 0, 1) is not None
    changes = (lambda p: p.update(__experiment_version__=2), lambda p: p.update(geo_map_id="elsewhere"), lambda p: p.update(__save_format__=5203),
               lambda p: p["state"].pop("m5b_power"), lambda p: p["player"].update(uid=999), lambda p: p.update(scenario_id="scenario_1957"))
    for i, change in enumerate(changes):
        bad = _repack(power[False][0], tmp_path / f"bad{i}.sgs", change)
        digest, running = sha(bad), w._core
        assert w._try_load(str(bad), 0, 1) is None and w._core is running, i
        w._write_save(str(bad), 0)  # nor is it written over
        assert sha(bad) == digest, i


def test_normal_and_power_saves_are_never_written_over_each_other(app, saves, power, monkeypatch, tmp_path):
    w = power_window(monkeypatch)
    names = {"normal": saves["2035", False, False], "d04": saves["2035", True, False], "record": saves["2035", False, True], "power": power[False][0]}
    for name, src in names.items():
        (tmp_path / f"{name}.sgs").write_bytes(src.read_bytes())
    before = {n: sha(tmp_path / f"{n}.sgs") for n in names}
    assert w._try_load(str(tmp_path / "power.sgs"), 0, 1) == 2
    assert w.game_save_kind() == K.SaveKind(False, False, 2035, power=True) and w.game_save_kind().file_suffix == "_전력규칙시험"
    for n in ("normal", "d04", "record"):
        w._write_save(str(tmp_path / f"{n}.sgs"), 2)
        assert sha(tmp_path / f"{n}.sgs") == before[n] and "덮어" in w.said[-1]
    w._write_save(str(tmp_path / "new.sgs"), 2)
    assert formats(tmp_path / "new.sgs")[0] == P.EXPERIMENT_SAVE_FORMAT and f"{P.ENV_FLAG}=1" in w.said[-1]
    w._core.step_week()
    old = sha(tmp_path / "new.sgs")
    w._write_save(str(tmp_path / "new.sgs"), 2)  # its own kind: written as always
    assert sha(tmp_path / "new.sgs") != old
    assert w._try_load(str(tmp_path / "normal.sgs"), 0, 1) is not None
    w._write_save(str(tmp_path / "power.sgs"), 0)
    assert sha(tmp_path / "power.sgs") == before["power"]
    w._write_save(str(tmp_path / "plain.sgs"), 0)
    off = power_window(monkeypatch, on=False)
    assert off._try_load(str(tmp_path / "normal.sgs"), 0, 1) is not None
    off._write_save(str(tmp_path / "plain_off.sgs"), 0)
    assert (tmp_path / "plain.sgs").read_bytes() == (tmp_path / "plain_off.sgs").read_bytes()  # the window adds nothing to a normal game
    assert not list(tmp_path.glob("*.tmp*"))
