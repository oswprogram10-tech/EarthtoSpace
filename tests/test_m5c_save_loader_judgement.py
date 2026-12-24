"""ETS-M5C-POST76 R3: a file the game's own loader refuses is never written over as "a save of the same kind". The judgement IS the
loader (same bytes, nothing changed), so both always agree. Every file here is made by the test in its own folder."""

from __future__ import annotations

import copy
import os
import time
from pathlib import Path

import msgpack
import pytest
import zstandard as zstd

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

import game.core.engine  # noqa: F401
from game.core import save_kind as K
from game.core.experiment_save import context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.economy import delivery_settlement as D
from test_m5c_delivery_settlement import O2, _env, _rows, _signed, _write
from test_m5c_save_name_safety import later, no_temp
from test_m5c_save_reentry import FORMATS, SETS, Win, app, formats, saves, sha, window  # noqa: F401

# the changed records of test_m5c_delivery_settlement.py: eight of a contract, one of a tank
CONTRACT = [("settled_week", -1), ("paid", 0.0), ("budget", 1.0), ("start", 99), ("good", 60), ("unit_price", 0.0), ("reserved", 5.0),
            ("id", 7)]
NINE = [f for f, _ in CONTRACT] + ["tank"]


@pytest.fixture(scope="module")
def nine(tmp_path_factory):
    out, core = tmp_path_factory.mktemp("nine"), _signed()
    good = _env(save_simulation(core, out / "sound.sgs"))
    files = {"sound": out / "sound.sgs"}
    for name in NINE:
        env = copy.deepcopy(good)
        block = env["state"]["m5c_delivery"]
        if name == "tank":
            block["tanks"][str(int(core.state.region_uid[_rows(core)[0]]))][str(O2)][-1][2] += 500.0
        else:
            block["contracts"][0][name] = dict(CONTRACT)[name]
        files[name] = _write(out / f"{name}.sgs", env)
    return files, context_of(core), K.kind_of(core)


def refused_by_loader(path, ctx) -> bool:
    try:
        load_simulation(path, experiment=ctx)
        return False
    except SaveLoadError:
        return True


@pytest.mark.parametrize("name", NINE)
def test_a_save_with_a_changed_record_is_kept(name, nine, app, monkeypatch, tmp_path):  # noqa: F811
    files, ctx, game = nine
    p = tmp_path / "x.sgs"
    p.write_bytes(files[name].read_bytes())
    digest, stamp = sha(p), p.stat().st_mtime_ns
    found = K.look(p)
    assert refused_by_loader(p, ctx) and found.state == K.DAMAGED and K.refusal_of(found, game)
    assert not refused_by_loader(files["sound"], ctx) and ("실제 재고와" if name == "tank" else D.NAME) in found.why  # only the record
    assert K.look_marks(p) == K.Found(K.SAVE, game)  # the marks alone cannot tell
    w = window(monkeypatch, "2035", True, False)
    refused = []
    w.save_refused.connect(lambda *a: refused.append(a))
    w._write_save(str(p), 0)  # the player agreed to replace a D04 save with a D04 save
    assert (sha(p), p.stat().st_mtime_ns) == (digest, stamp) and no_temp(tmp_path)
    assert len(refused) == 1 and "읽을 수 없습니다" in refused[0][1] and w.said[-1].startswith("저장 실패")
    new = K.free_name(p, w.game_save_kind())
    w._write_save(str(new), 0)
    assert formats(new) == (5301, 6) and K.look(new).state == K.SAVE and sha(p) == digest


def test_a_sound_save_of_the_same_kind_is_replaced_as_always(nine, app, monkeypatch, tmp_path):  # noqa: F811
    files, ctx, game = nine
    p = tmp_path / "x.sgs"
    p.write_bytes(files["sound"].read_bytes())
    digest = sha(p)
    assert not refused_by_loader(p, ctx) and K.look(p) == K.Found(K.SAVE, game) and K.refusal_of(K.look(p), game) == ""
    w = window(monkeypatch, "2035", True, False)
    for _ in range(3):  # and again and again over its own file
        w._write_save(str(p), 0)
        assert w.said[-1].startswith("저장 완료") and sha(p) != digest
        digest = sha(p)
        w._core.step_week()


def pack(o) -> bytes:
    return zstd.compress(msgpack.packb(o, use_bin_type=True))


def changed(path, *steps) -> bytes:
    """The save with values replaced; a step is (path of keys inside the innermost envelope level it names, value)."""
    o = msgpack.unpackb(zstd.ZstdDecompressor().decompress(Path(path).read_bytes()), raw=False)
    for keys, value in steps:
        at = o
        for k in keys[:-1]:
            at = at[k]
        if value is KeyError:
            del at[keys[-1]]
        else:
            at[keys[-1]] = value
    return pack(o)


def test_the_judgement_and_the_loader_agree_for_every_kind(app, saves, tmp_path):  # noqa: F811
    """Versions, fingerprints, needed entries, blocks in the wrong place: refused by the loader = kept, opened = as before."""
    p, seen = tmp_path / "x.sgs", 0
    v6, d04, end, both = (saves["2035", d, e] for d, e in ((False, False), (True, False), (False, True), (True, True)))
    block = msgpack.unpackb(zstd.ZstdDecompressor().decompress(d04.read_bytes()), raw=False)["state"]["m5c_delivery"]
    for (d, e), src, step in (
            ((False, False), v6, (("country_treasury",), KeyError)), ((False, False), v6, (("m5c_delivery",), block)),
            ((False, False), v6, (("pol21",), {"x": 1})), ((False, False), v6, (("__save_format__",), 6.0)),
            ((True, False), d04, (("__experiment_version__",), 99)), ((True, False), d04, (("__experiment_version__",), True)),
            ((True, False), d04, (("base_format",), 5)), ((True, False), d04, (("state", "m5c_delivery", "version"), 99)),
            ((True, False), d04, (("geo_map_id",), "another_map")), ((True, False), d04, (("geo_map_id",), 5)),
            ((True, False), d04, (("scenario_id",), "scenario_1957")), ((True, False), d04, (("scenario_id",), "unknown")),
            ((True, False), d04, (("player", "code"), "???")), ((True, False), d04, (("player",), None)),
            ((False, True), end, (("__experiment_version__",), 1)), ((False, True), end, (("__experiment_version__",), 3)),
            ((False, True), end, (("record_sha256",), "0" * 64)), ((False, True), end, (("pair_sha256",), "0" * 64)),
            ((True, True), both, (("inner_sha256",), "0" * 64)), ((True, True), both, (("extra",), 1))):
        p.write_bytes(changed(src, step))
        game = K.SaveKind(d, e, 2035)
        good = load_simulation(src, experiment=context_for(src))  # the running game a matching window would have
        assert refused_by_loader(p, context_of(good)), step
        found = K.look(p)
        assert found.state == K.DAMAGED and K.refusal_of(found, game), step
        seen += 1
    assert seen == 20
    for key, src in saves.items():
        found = K.look(src)
        assert found.state == K.SAVE and (found.kind.delivery, found.kind.endgame, found.kind.start_year) == (*key[1:], int(key[0]))


def context_for(path):
    from game.core.experiment_save import ExperimentContext

    o = msgpack.unpackb(zstd.ZstdDecompressor().decompress(Path(path).read_bytes()), raw=False)
    end = o["__save_format__"] == 5302
    o = msgpack.unpackb(o["inner"], raw=False) if end else o
    d = o["__save_format__"] == 5301
    return ExperimentContext(d, "scenario_2035" if d else "", o["geo_map_id"] if d else "", D.CONTEXT_KIND if d else "pol21", endgame=end)


def test_what_this_window_could_not_open_is_not_replaced(app, saves, monkeypatch, tmp_path):  # noqa: F811
    """A sound contract save belongs to its start; a normal one opens in every window and is replaced across starts as always."""
    for e in (False, True):
        w = window(monkeypatch, "2035", True, e)
        p = tmp_path / f"{e}.sgs"
        p.write_bytes(saves["1957", True, e].read_bytes())
        digest = sha(p)
        assert w._try_load(str(p), 0, 1) is None
        w._write_save(str(p), 0)
        assert sha(p) == digest and "파일 1957년 시작, 지금 게임 2035년 시작" in w.said[-1]
    for e in (False, True):
        w = window(monkeypatch, "2035", False, e)
        p = tmp_path / f"n{e}.sgs"
        p.write_bytes(saves["1957", False, e].read_bytes())
        w._write_save(str(p), 0)
        assert w.said[-1].startswith("저장 완료") and formats(p) == FORMATS[False, e]
    found = K.look(saves["1836", True, False])
    assert found.kind.geo_map_id and K.refusal_of(found, K.SaveKind(True, False, 1836)) == ""  # the same start, map not told
    assert K.refusal_of(found, K.SaveKind(True, False, 1836, "another_map"))


@pytest.mark.parametrize("tag,fmt", [("ets.experiment.unknown", 9999), ("ets.experiment.pol21.m4_2_1bc", 2101)])
@pytest.mark.parametrize("d,e", SETS)
def test_another_or_an_unknown_test_s_save_is_kept(d, e, tag, fmt, app, monkeypatch, tmp_path):  # noqa: F811
    p = tmp_path / "x.sgs"
    p.write_bytes(pack({"__save_format__": fmt, "__experiment__": tag, "state": {}}))
    digest, w = sha(p), window(monkeypatch, "2035", d, e)
    assert w._try_load(str(p), 0, 1) is None
    w._write_save(str(p), 0)
    assert sha(p) == digest and "다른 시험" in w.said[-1] and no_temp(tmp_path)


def test_judging_changes_neither_the_file_nor_the_running_game(nine, app, monkeypatch):  # noqa: F811
    files, _, _ = nine
    before = {k: (sha(p), p.stat().st_mtime_ns) for k, p in files.items()}
    w = window(monkeypatch, "2035", True, True)
    core, digest, week = w._core, w._core.get_state_hash(), w._core.current_week
    for p in files.values():
        K.look(p)
    assert w._core is core and core.get_state_hash() == digest and core.current_week == week
    assert before == {k: (sha(p), p.stat().st_mtime_ns) for k, p in files.items()}


def test_too_little_memory_to_judge_is_not_called_damage(nine, monkeypatch):
    files, _, game = nine
    monkeypatch.setattr("game.core.persistence._decode_state", lambda *_a: (_ for _ in ()).throw(MemoryError()))
    found = K.look(files["sound"])
    assert found.state == K.UNREADABLE and "잠시 뒤 다시" in K.refusal_of(found, game)


@pytest.mark.parametrize("answer", ("새 파일로 저장", "다른 이름 고르기", "취소"))
def test_the_window_asks_for_a_new_name(answer, nine, app, monkeypatch, tmp_path):  # noqa: F811
    """The real window and Worker: a file with the right marks and a broken contract is chosen and agreed to in the file dialog."""
    g = Win("2035", monkeypatch, True, False)
    p, mine, boxes = tmp_path / "x.sgs", tmp_path / "mine.sgs", []
    p.write_bytes(nine[0]["paid"].read_bytes())
    digest, picks = sha(p), [p, mine]
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *_a: (str(picks.pop(0)), "")))

    def click(box):
        boxes.append(box.text())
        {b.text(): b for b in box.buttons()}[answer].click()

    monkeypatch.setattr(QMessageBox, "exec", click)
    try:
        g.w._on_save_clicked()
        for _ in range(3):
            todo, g.w.worker._pending_save_paths = g.w.worker._pending_save_paths, []
            for x in todo:
                g.w.worker._write_save(x, 0)
            QApplication.processEvents()
        new = {"취소": None, "다른 이름 고르기": mine}.get(answer, tmp_path / "x_실인도정산.sgs")
        assert sha(p) == digest and len(boxes) == 1 and "새 파일: x_실인도정산.sgs" in boxes[0] and "그대로" in boxes[0]
        assert sorted(tmp_path.iterdir()) == sorted(x for x in (p, new) if x)
    finally:
        g.w.close()


def test_closing_after_such_a_refusal_saves_to_a_new_file(nine, app, monkeypatch, tmp_path):  # noqa: F811
    g = Win("2035", monkeypatch, True, False)
    win, p, asked = g.w, tmp_path / "x.sgs", []
    p.write_bytes(nine[0]["tank"].read_bytes())
    digest = sha(p)
    win.show()
    monkeypatch.setattr(win, "_ask_close_after_failed_save", lambda text: (asked.append(text), "retry")[1])
    monkeypatch.setattr(win, "_ask_new_save_name", lambda *a: pytest.fail("a closing window asks its own question"))
    with win.worker._core_lock:
        win.worker.start()
        assert win.worker.request_save(p, new_only=False)
        win.close()
    end = time.time() + 60
    while win.isVisible() and time.time() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    assert not win.isVisible() and sha(p) == digest and len(asked) == 1 and "x_실인도정산.sgs" in asked[0]
    assert formats(tmp_path / "x_실인도정산.sgs") == (5301, 6) and no_temp(tmp_path)
