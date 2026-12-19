"""ETS-M5A-CIVIL-JOURNAL-R3: a repeated MessagePack map key in a journal save is refused, never silently coalesced.

MessagePack allows a map to carry the same key twice; turning it into a Python dict keeps one value and drops the
other. In a journal save that could replace a recorded acknowledgement (``acked_week``) with an earlier, unconfirmed
copy of the same record. A journal envelope is now decoded with a repeated-key check on every map before it becomes a
dict, and refused as a whole (the running game and the file stay as they are). Other saves are decoded as before.
"""

from __future__ import annotations

import copy

import msgpack
import pytest
import zstandard as zstd

import game.core  # noqa: F401  (import order: game.core before game.space)
from game.core.commands import AckJournalCommand, SelectTechCommand
from game.core.engine import SimulationCore
from game.core.experiment_save import NO_CONTEXT, context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.history import civil_journal as J

S1957 = "data/scenario_1957.json"
USA = 0
ACKED = 124  # R1/R2: USA finishes the research in the step with current_week 123 and confirms one week later


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for k in (J.ENV_FLAG, "ETS_POL21_EXPERIMENT", "ETS_M43C_FARM_PILOT", "ETS_M44A_TREATY_PILOT",
              "ETS_M45_RELIEF_PILOT"):
        monkeypatch.delenv(k, raising=False)


class Pairs(list):
    """A map written pair by pair, so the same key can appear more than once (as a damaged file can hold)."""


def _enc(o) -> bytes:
    if isinstance(o, (dict, Pairs)):
        items = list(o.items()) if isinstance(o, dict) else list(o)
        head = msgpack.Packer(use_bin_type=True).pack_map_header(len(items))
        return head + b"".join(_enc(k) + _enc(v) for k, v in items)
    if isinstance(o, list):
        return msgpack.Packer(use_bin_type=True).pack_array_header(len(o)) + b"".join(_enc(x) for x in o)
    return msgpack.packb(o, use_bin_type=True)


def _raw(p) -> bytes:
    return zstd.ZstdDecompressor().decompress(p.read_bytes())


def _write_raw(p, raw: bytes) -> None:
    p.write_bytes(zstd.ZstdCompressor(level=3).compress(raw))


@pytest.fixture(scope="module")
def saves(tmp_path_factory):
    d = tmp_path_factory.mktemp("j3")
    core = SimulationCore.load_scenario(S1957, civil_journal=True)
    core.set_player_country(USA)
    core.enqueue_commands([SelectTechCommand(country_id=USA, tech_id=J.TECH_ID)])
    while core.state.current_week < ACKED:
        core.step_week()
    occurred = d / "occurred.sav"
    save_simulation(core, occurred)
    core.enqueue_commands([AckJournalCommand(country_id=USA, entry_id=J.ENTRY_ID, timeline=0)])
    core.step_week()
    acked = d / "acked.sav"
    save_simulation(core, acked)
    off = SimulationCore.load_scenario(S1957)
    off.set_player_country(USA)
    for _ in range(3):
        off.step_week()
    off_p = d / "off.sav"
    save_simulation(off, off_p)
    out = {"occurred": occurred, "acked": acked, "off": off_p, "ctx": context_of(core)}
    for name in ("data/scenario_2035.json", "data/scenario_1836.json"):
        c = SimulationCore.load_scenario(name)
        c.set_player_country(0)
        c.step_week()
        out[name] = d / (name.split("_")[-1].split(".")[0] + ".sav")
        save_simulation(c, out[name])
    return out


def _env(saves) -> dict:
    raw = _raw(saves["acked"])
    env = msgpack.unpackb(raw, raw=False)
    assert _enc(env) == raw  # the test writer reproduces the real save bytes exactly
    assert env["state"]["m5a_journal"]["entries"]["2"]["acked_week"] == ACKED
    return env


def _dup(d: dict, key, first, second, *, at_end: bool = True) -> Pairs:
    """d with ``key`` written twice: ``first`` in its own place and ``second`` again at the end (or right after)."""
    pairs = []
    for k, v in d.items():
        pairs.append((k, first if k == key else v))
        if k == key and not at_end:
            pairs.append((k, second))
    if at_end:
        pairs.append((key, second))
    return Pairs(pairs)


def _cases():
    def entries(env):
        return env["state"]["m5a_journal"]["entries"]

    def record(env):
        return entries(env)["2"]

    def put_entries(env, m):
        env["state"]["m5a_journal"]["entries"] = m

    def put_block(env, m):
        env["state"]["m5a_journal"] = m

    def unacked(rec):
        return dict(rec, acked_week=-1)

    cases = {}
    # the reported case: the same country record twice, the confirmed one and an unconfirmed copy, both key orders
    cases["entry_acked_then_unacked"] = lambda e: put_entries(e, _dup(entries(e), "2", record(e), unacked(record(e))))
    cases["entry_unacked_then_acked"] = lambda e: put_entries(e, _dup(entries(e), "2", unacked(record(e)), record(e)))
    cases["entry_identical_twice"] = lambda e: put_entries(e, _dup(entries(e), "2", record(e), copy.deepcopy(record(e))))
    cases["entry_adjacent"] = lambda e: put_entries(e, _dup(entries(e), "2", record(e), unacked(record(e)),
                                                            at_end=False))

    def field(name, a, b):
        def f(e):
            entries(e)["2"] = _dup(record(e), name, a, b)
        return f

    cases["field_acked_then_unset"] = field("acked_week", ACKED, -1)
    cases["field_unset_then_acked"] = field("acked_week", -1, ACKED)
    cases["field_acked_identical"] = field("acked_week", ACKED, ACKED)
    cases["field_status_identical"] = field("status", J.OCCURRED, J.OCCURRED)
    cases["field_occurred_week"] = field("occurred_week", 123, 123)

    def block(name, b=None):
        def f(e):
            blk = e["state"]["m5a_journal"]
            put_block(e, _dup(blk, name, blk[name], copy.deepcopy(blk[name]) if b is None else b))
        return f

    cases["block_version_identical"] = block("version")
    cases["block_entry_id_identical"] = block("entry_id")
    cases["block_tech_id_other"] = block("tech_id", "tech.other")

    def entries_twice(confirmed_first):
        def f(e):
            blk = e["state"]["m5a_journal"]
            other = copy.deepcopy(blk["entries"])
            other["2"]["acked_week"] = -1
            a, b = (blk["entries"], other) if confirmed_first else (other, blk["entries"])
            put_block(e, _dup(blk, "entries", a, b))
        return f

    cases["block_entries_confirmed_first"] = entries_twice(True)
    cases["block_entries_confirmed_last"] = entries_twice(False)

    def state_key(name, change=None):
        def f(e):
            st = e["state"]
            b = copy.deepcopy(st[name])
            if change:
                change(b)
            e["state"] = _dup(st, name, st[name], b)
        return f

    cases["state_journal_block_twice"] = state_key("m5a_journal",
                                                   lambda b: b["entries"]["2"].__setitem__("acked_week", -1))
    cases["state_journal_block_identical"] = state_key("m5a_journal")
    cases["state_current_week_identical"] = state_key("current_week")
    cases["state_format_identical"] = state_key("__save_format__")

    def env_key(name, b=None):
        def f(e):
            e2 = _dup(e, name, e[name], copy.deepcopy(e[name]) if b is None else b)
            e.clear()
            e["__pairs__"] = e2
        return f

    cases["env_player_other_country"] = env_key("player", {"uid": 3, "code": "SOV"})
    cases["env_player_identical"] = env_key("player")
    cases["env_version_identical"] = env_key("__experiment_version__")
    cases["env_state_identical"] = env_key("state")
    cases["env_tag_identical"] = env_key("__experiment__")

    def player_uid(e):
        e["player"] = _dup(e["player"], "uid", 2, 2)

    cases["player_uid_identical"] = player_uid

    def hidden_markers(e):  # both journal markers repeated with later non-journal values: a dict would keep those
        pairs = list(e.items()) + [("__experiment__", "ets.other"), ("__save_format__", 6)]
        e.clear()
        e["__pairs__"] = Pairs(pairs)

    cases["env_markers_hidden_by_later_copies"] = hidden_markers

    def markers_journal_last(e):
        pairs = [("__experiment__", "ets.other"), ("__save_format__", 6)] + list(e.items())
        e.clear()
        e["__pairs__"] = Pairs(pairs)

    cases["env_markers_journal_values_last"] = markers_journal_last
    return cases


CASES = _cases()


def _damaged(saves, tmp_path, name):
    env = _env(saves)
    CASES[name](env)
    raw = _enc(env["__pairs__"] if "__pairs__" in env else env)
    p = tmp_path / f"{name}.sav"
    _write_raw(p, raw)
    return p


@pytest.mark.parametrize("name", sorted(CASES))
def test_repeated_key_in_a_journal_save_is_refused(saves, tmp_path, name):
    p = _damaged(saves, tmp_path, name)
    before = p.read_bytes()
    with pytest.raises(SaveLoadError, match="같은 키"):
        load_simulation(p, experiment=saves["ctx"])
    with pytest.raises(SaveLoadError):  # a session that did not opt in refuses it as well
        load_simulation(p, experiment=NO_CONTEXT)
    assert p.read_bytes() == before


def test_the_reported_case_no_longer_drops_the_confirmation(saves, tmp_path):
    """Without the check, a dict keeps the last copy: the confirmed record is replaced by the unconfirmed one."""
    p = _damaged(saves, tmp_path, "entry_acked_then_unacked")
    lossy = msgpack.unpackb(_raw(p), raw=False)
    assert lossy["state"]["m5a_journal"]["entries"]["2"]["acked_week"] == -1  # what a plain decode would have used
    with pytest.raises(SaveLoadError, match="같은 키\\('2'\\)"):
        J.strict_unpack(_raw(p))


def test_valid_saves_decode_exactly_as_before(saves):
    for key in ("occurred", "acked"):
        raw = _raw(saves[key])
        assert J.raw_marks_envelope(raw) is True
        assert J.strict_unpack(raw) == msgpack.unpackb(raw, raw=False)
        core = load_simulation(saves[key], experiment=saves["ctx"])
        assert core.state.m5a_journal["entries"]["2"]["acked_week"] == (ACKED if key == "acked" else -1)
    for key in ("off", "data/scenario_2035.json", "data/scenario_1836.json"):
        raw = _raw(saves[key])
        assert J.raw_marks_envelope(raw) is False and not J.is_payload(msgpack.unpackb(raw, raw=False))
    assert load_simulation(saves["off"], experiment=NO_CONTEXT).state.m5a_journal == {}
    assert J.raw_marks_envelope(b"") is False and J.raw_marks_envelope(b"\xc1garbage") is False


def test_resave_of_a_valid_journal_save_is_byte_identical(saves, tmp_path):
    core = load_simulation(saves["acked"], experiment=saves["ctx"])
    again = tmp_path / "again.sav"
    save_simulation(core, again)
    assert again.read_bytes() == saves["acked"].read_bytes()


def test_failed_load_in_the_window_keeps_the_game_and_the_file(saves, tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    monkeypatch.setenv(J.ENV_FLAG, "1")
    import game.ui.main_window as mw

    warned = []
    monkeypatch.setattr(mw.QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    w = mw.MainWindow(S1957, player_country_id=USA, start_worker=False)
    try:
        worker = w.worker
        core, h, week = worker._core, worker._core.state.compute_state_hash(), worker._core.state.current_week
        failed = []
        worker.load_failed.connect(failed.append)
        p = _damaged(saves, tmp_path, "entry_acked_then_unacked")
        before = p.read_bytes()
        assert worker._try_load(str(p), USA, 1) is None
        QApplication.instance().processEvents()
        assert worker._core is core and core.state.compute_state_hash() == h and core.state.current_week == week
        assert worker.timeline == 0 and p.read_bytes() == before
        assert failed and "같은 키" in failed[0] and warned and "현재 게임은 그대로" in warned[0]
    finally:
        w.close()
