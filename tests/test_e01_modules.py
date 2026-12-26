"""ETS-20-E01: content modules can be added, removed, saved, upgraded and refused, and none is active in the game as it ships.

The modules are samples in ``tests/e01_modules`` for the five areas that follow (A people, B economy, C politics and history, D solar
system, E texts and mods). They are not registered anywhere in ``game``."""

from __future__ import annotations

import copy
import dataclasses
from pathlib import Path

import msgpack
import numpy as np
import pytest
import zstandard as zstd

from game.content.host import CLOSED, facts, module_set
from game.content.ledger import NO_MONEY
from game.content.modules import OFF, PLAYER_ONLY
from game.core.commands import ModuleCommand
from game.core.engine import SimulationCore
from game.core.experiment_save import context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.economy.accounting import verify_invariants
from game.kernel.catalog import Definition
from game.kernel.errors import RecordError, RegistrationError, WriteDenied
from game.kernel.modules import EventSpec, ModuleSpec, OrderSpec, StepSpec, owned_by
from game.kernel.packs import read_pack
from tests.e01_modules import chronicle, cooperative, households, outposts, texts
from tests.e01_modules.example import SAVINGS

ROOT = Path(__file__).resolve().parents[1]
S = {y: str(ROOT / f"data/scenario_{y}.json") for y in (1836, 1957, 2035)}
PACK = read_pack(ROOT / "tests/e01_modules/pack_example.json")
SAMPLES = (households.spec(), cooperative.SPEC, chronicle.SPEC, outposts.SPEC, texts.SPEC, PACK, SAVINGS)
COOP, POST = cooperative.ID, outposts.ID


def game(year=2035, specs=SAMPLES, **kw) -> SimulationCore:
    return SimulationCore.load_scenario(S[year], seed=42, modules=None if specs is None else module_set(*specs), **kw)


def without_records(core) -> str:
    st = copy.copy(core.state)
    st.module_blocks = {}
    return st.compute_state_hash()


def give(core, *cmds) -> list[str]:
    core.enqueue_commands(cmds)
    core.step_week()
    return [why for _c, why in core.last_command_rejections]


def raw(path) -> bytes:
    return zstd.ZstdDecompressor().decompress(Path(path).read_bytes())


def write(path, payload: dict | bytes) -> Path:
    data = payload if isinstance(payload, bytes) else msgpack.packb(payload, use_bin_type=True)
    Path(path).write_bytes(zstd.ZstdCompressor().compress(data))
    return Path(path)


# --- nothing is active ----------------------------------------------------------------------------------------------------------------

def test_the_shipped_game_has_no_module_and_a_set_alone_changes_nothing(tmp_path):
    plain, offered = game(specs=None), SimulationCore(game(specs=None).state, module_set(*SAMPLES))
    assert plain.modules is None and plain.state.module_blocks == {}
    for _ in range(4):
        plain.step_week()
        offered.step_week()
    assert plain.get_state_hash() == offered.get_state_hash() and offered.modules.active == ()
    a, b = (save_simulation(c, tmp_path / n).read_bytes() for c, n in ((plain, "a.sgs"), (offered, "b.sgs")))
    assert a == b and b"module_blocks" not in raw(tmp_path / "a.sgs") and plain.create_snapshot().modules is None
    assert give(plain, ModuleCommand.of(0, COOP, "buy", shares=1)) == [OFF]  # the game as it ships refuses it with a reason


def test_no_file_of_the_game_makes_a_module():
    """2.0-E-01 opens the place for modules and fills it with none: the first one is a change of its own, with its own approval."""
    made = {p.relative_to(ROOT).as_posix() for d in ("game", "build", "endgame") for p in (ROOT / d).rglob("*.py")
            if "game.kernel.modules import" in (text := p.read_text(encoding="utf-8")) and "ModuleSpec(" in text}
    assert made == {"game/kernel/packs.py"}  # turns a data file into one, when somebody gives it a file


# --- on: the game goes on as before, money and goods add up, the same twice --------------------------------------------------------------

@pytest.mark.parametrize("year,atol", [(1836, 1e-3), (1957, 1e-3), (2035, 1e-2)])
def test_with_every_sample_on_the_game_itself_is_the_same(year, atol):
    on, off = game(year), game(year, None)
    other = SimulationCore.load_scenario(S[year], seed=42, modules=module_set(*SAMPLES[::-1]))  # registered in another order
    for _ in range(12):
        for c in (on, off, other):
            c.step_week()
        assert without_records(on) == off.get_state_hash()
        assert on.get_state_hash() == other.get_state_hash() != off.get_state_hash()
    assert [e for e in on.last_week_events if "module" not in e] == off.last_week_events


def test_money_and_goods_stay_closed_while_modules_move_them():
    core, st = game(), None
    st = core.state
    r = int(np.flatnonzero((st.region_owner_country_id == 0) & (st.region_stockpile[:, outposts.WATER - 47] > 1.0))[0])
    orders = {1: [ModuleCommand.of(0, COOP, "buy", shares=30), ModuleCommand.of(1, COOP, "buy", shares=10),
                  ModuleCommand.of(0, POST, "found", place="sample.base")],
              2: [ModuleCommand.of(0, COOP, "set_rate", percent=7),
                  ModuleCommand.of(0, POST, "send", place="sample.base", region=st.region_idx_to_code[r], qty=1.0)],
              3: [ModuleCommand.of(2, SAVINGS.id, "save", amount=12.5)]}
    seen = []
    for week in range(1, 13):
        goods, money = st.snapshot_all_goods(), st.total_system_money()
        core.enqueue_commands(orders.get(week, []))
        core.step_week()
        assert core.last_command_rejections == []
        verify_invariants(st, goods, money, 1e-6, 1e-3)
        assert households.problems(st, st.module_blocks[households.ID]["data"]) == []
        seen += [e["type"] for e in core.last_week_events if "module" in e]
    rec = st.module_blocks[COOP]
    assert rec["data"]["shares"] == {"USA": 30, "CHI": 10} and 0.0 < rec["accounts"]["fund"] < 400.0
    assert st.module_blocks[SAVINGS.id]["accounts"]["fund"] == 12.5
    assert seen.count("SPACE_OUTPOSTS_LANDED") == 1 and "ECONOMY_COOPERATIVE_DIVIDEND" in seen
    post = st.module_blocks[POST]
    assert post["data"]["outposts"]["sample.base"]["store"] == post["stock"][str(outposts.WATER)] == 0.0  # 1.0 landed, 2 x 0.5 used
    assert post["data"]["outposts"]["sample.base"]["sovereign"] == ""  # founding a place claims nothing


# --- orders ------------------------------------------------------------------------------------------------------------------------------

def test_an_order_is_judged_alike_for_player_and_ai_and_a_refused_one_leaves_no_trace():
    core, twin = game(), game()
    core.set_player_country(0)
    twin.set_player_country(3)  # country 0 is played by a human in one game and by the AI in the other
    order = ModuleCommand.of(0, COOP, "buy", shares=5)
    assert give(core, order) == give(twin, order) == [] and core.get_state_hash() == twin.get_state_hash()
    bad = [ModuleCommand.of(0, COOP, "buy", shares=0), ModuleCommand.of(0, COOP, "buy", shares=10**12), ModuleCommand.of(0, COOP, "sell"),
           ModuleCommand.of(0, COOP, "buy", shares=1.5), ModuleCommand.of(0, COOP, "buy"), ModuleCommand.of(1, COOP, "set_rate", percent=3),
           ModuleCommand.of(0, COOP, "set_rate", percent=101), ModuleCommand.of(0, "economy.nothing", "buy"), ModuleCommand.of(99, COOP, "buy", shares=1),
           ModuleCommand.of(1, COOP, "rename", name="x"), ModuleCommand.of(0, POST, "found", place="mars"),
           ModuleCommand.of(0, chronicle.ID, "read", entry="chronicle.none")]
    assert sorted(give(core, *bad)) == sorted([
        "NO_SHARES", "TOO_EXPENSIVE", "MODULE_ORDER_UNKNOWN", "MODULE_ORDER_FIELDS", "MODULE_ORDER_FIELDS", "NO_MAJORITY", "BAD_RATE", OFF,
        "INVALID_COUNTRY_ID", PLAYER_ONLY, "NO_SUCH_PLACE", "NOT_WRITTEN"])
    twin.step_week()
    assert core.get_state_hash() == twin.get_state_hash()
    assert core.modules.reason_text(COOP, "NO_MAJORITY") == "지분이 과반이 아닙니다" and core.modules.reason_text(COOP, OFF).startswith("이 게임에는")


def test_the_law_is_asked_before_the_module(monkeypatch):
    from game.politics import permissions as perm

    core = game(1836)
    monkeypatch.setattr(perm, "decide", lambda st, c, p: perm.Decision(p, perm.RESTRICTED if c == 1 else "induce"))
    assert give(core, *(ModuleCommand.of(c, COOP, "buy", shares=1) for c in (0, 1))) == [perm.Decision("perm.private_investment_funds", perm.RESTRICTED).reason]
    assert [(n[0].country_id, n[2]) for n in core.last_command_permission_notes] == [(0, "induce")]


def test_the_ai_reads_the_snapshot_and_orders_through_the_same_command():
    def think(snap, c):
        shares = snap.modules[COOP]["data"]["shares"]
        return [ModuleCommand.of(c, COOP, "buy", shares=1)] if shares.get(snap.country_codes[c], 0) < 2 else []

    core = game()
    for _ in range(4):
        snap = core.create_snapshot()
        with pytest.raises(TypeError):
            snap.modules[COOP]["data"]["shares"]["USA"] = 99  # read-only all the way down
        core.enqueue_commands([cmd for c in range(len(snap.country_codes)) for cmd in think(snap, c)])
        core.step_week()
    assert set(core.state.module_blocks[COOP]["data"]["shares"].values()) == {2}


# --- all or nothing, and only what was declared --------------------------------------------------------------------------------------------

def _rogue(act, writes=(), order=False) -> ModuleSpec:
    run = dict(orders=(OrderSpec("go", {}, lambda ctx, c, a: None, lambda ctx, c, a: act(ctx)),)) if order else \
        dict(steps=(StepSpec("go", "stage8.pops", act),))
    return ModuleSpec("test.rogue", 1, "잘못된 모듈", writes=frozenset(writes), start=lambda ctx: {"n": 0}, **run)


def _set(name, value):
    return lambda ctx: setattr(ctx.state, name, value)


@pytest.mark.parametrize("act", [
    lambda ctx: ctx.state.country_treasury.__setitem__(0, 1e9), lambda ctx: ctx.state.pop_size.__setitem__(0, 1), _set("current_week", 5),
    lambda ctx: ctx.state.module_blocks.update(x={}), lambda ctx: ctx.state.construction_queue.append({"queue_id": 1}), _set("extra", 1),
    lambda ctx: ctx.state.module_blocks[SAVINGS.id]["accounts"].update(fund=1e9), lambda ctx: ctx.data.update(n=float("nan")),
    lambda ctx: ctx.data.update(n=np.float64(1)), lambda ctx: ctx.report("TEST_ROGUE_UNKNOWN"), lambda ctx: ctx.other(SAVINGS.id)])
def test_a_module_that_oversteps_is_stopped_and_nothing_remains(act):
    core = game(specs=(_rogue(act, order=True), SAVINGS))
    core.step_week()
    before, records = core.get_state_hash(), copy.deepcopy(core.state.module_blocks)
    core.enqueue_commands([ModuleCommand.of(0, "test.rogue", "go")])
    with pytest.raises((WriteDenied, RecordError)):
        core.apply_pending_commands()
    assert core.get_state_hash() == before and core.state.module_blocks == records and not hasattr(core.state, "extra")
    assert core.state.country_treasury.flags.writeable


def test_a_declared_field_may_be_written_and_is_put_back_when_the_order_fails_half_way():
    def go(ctx):
        ctx.state.country_prestige[0] += 1.0
        ctx.ledger.pay(("treasury", 0), ("own", "a"), 5.0)
        ctx.data["n"] += 1
        ctx.ledger.pay(("own", "a"), ("treasury", 1), 5.0 if ctx.data["n"] == 1 else 50.0)

    core = game(specs=(_rogue(go, ["country_prestige"], order=True),))
    assert give(core, ModuleCommand.of(0, "test.rogue", "go")) == [] and core.state.module_blocks["test.rogue"]["data"] == {"n": 1}
    twin = SimulationCore(copy.deepcopy(core.state), core.modules.specs)
    twin.step_week()
    assert give(core, ModuleCommand.of(0, "test.rogue", "go")) == [NO_MONEY]
    assert core.get_state_hash() == twin.get_state_hash()  # as if it had never been given


# --- add and remove ---------------------------------------------------------------------------------------------------------------------------

def test_a_module_joins_a_running_game_and_leaves_it_again():
    core, never = game(specs=None), game(specs=None)
    core = SimulationCore(core.state, module_set(*SAMPLES))
    for c in (core, never):
        c.step_week()
    with pytest.raises(RegistrationError, match="needs"):
        core.modules.switch_on([COOP], [])
    core.modules.switch_on([households.ID, COOP], [])
    assert give(core, ModuleCommand.of(0, COOP, "buy", shares=9)) == []
    with pytest.raises(RegistrationError, match="needed by"):
        core.modules.switch_off(households.ID, [])
    events, money, treasury = [], core.get_total_system_money(), float(core.state.country_treasury[0])
    core.modules.switch_off(COOP, events)
    core.modules.switch_off(households.ID, events)
    assert [e["paid"] for e in events] == [90.0] and core.state.module_blocks == {}  # its fund went back to the shareholder
    assert float(core.state.country_treasury[0]) == treasury + 90.0 and core.get_total_system_money() == pytest.approx(money, abs=1e-6)
    # a module nobody gave an order to leaves no trace at all
    never = SimulationCore(never.state, core.modules.specs)
    before = never.get_state_hash()
    never.modules.switch_on([households.ID, COOP], [])
    assert never.get_state_hash() != before
    never.modules.switch_off(COOP, [])
    never.modules.switch_off(households.ID, [])
    assert never.get_state_hash() == before


def test_a_module_that_keeps_money_cannot_leave():
    keeper = dataclasses.replace(SAVINGS, stop=None)
    core = game(specs=(keeper,))
    give(core, ModuleCommand.of(0, keeper.id, "save", amount=4.0))
    before = core.get_state_hash()
    with pytest.raises(RecordError, match="돈이나 물자"):
        core.modules.switch_off(keeper.id, [])
    assert core.get_state_hash() == before


def test_a_start_that_fails_leaves_the_game_without_any_of_them():
    def take(ctx):
        ctx.ledger.pay(("treasury", 0), ("own", "x"), 3.0)
        return {}

    first = ModuleSpec("test.first", 1, "먼저", start=take)
    second = ModuleSpec("test.second", 1, "나중", requires=("test.first",), start=lambda ctx: {"bad": {1}})
    core = SimulationCore(game(specs=None).state, module_set(second, first))
    before = core.get_state_hash()
    with pytest.raises(RecordError):
        core.modules.switch_on(["test.first", "test.second"], [])
    assert core.get_state_hash() == before and core.state.module_blocks == {}


def test_a_module_is_not_combined_with_a_test_setting():
    with pytest.raises(RegistrationError, match="시험 설정"):
        game(2035, (SAVINGS,), m5b_power=True)


def test_what_a_module_opened_is_closed_with_the_game(tmp_path):
    log: list = []
    spec = dataclasses.replace(SAVINGS, open=lambda catalogs: log.append("open") or log, close=lambda handle: handle.append("close"))
    core = game(specs=(spec,))
    save_simulation(core, tmp_path / "a.sgs")
    loaded = load_simulation(tmp_path / "a.sgs", experiment=context_of(core))
    assert log == ["open", "open", "open", "close"]  # the game, the loaded one and its trial week, which is over
    for c in (core, loaded, loaded):
        c.close()
    assert log.count("open") == log.count("close") == 3


class Files:
    """Three modules that need each other in a row (a, b, c), each with a real file open for its game. Failures are set by hand."""

    def __init__(self, folder: Path) -> None:
        self.path = folder / "resource.bin"
        self.path.write_bytes(b"x")
        self.opened: list = []  # every file ever opened, kept here so that only ``close`` closes it
        self.log: list[str] = []
        self.no_open: dict[str, int] = {}  # module -> which opening from now on fails (1 = the next one)
        self.no_close: set[str] = set()
        self.week: BaseException | None = None  # what the weekly step of c raises
        self.specs = module_set(*(ModuleSpec(f"test.{n}", 1, n, requires=(f"test.{needs}",) if needs else (), start=lambda ctx: {},
                                             open=lambda _c, n=n: self._open(n), close=lambda f, n=n: self._close(n, f),
                                             steps=(StepSpec("work", "stage8.pops", self._week),) if n == "c" else ())
                                  for n, needs in (("a", ""), ("b", "a"), ("c", "b"))))

    def _open(self, n: str):
        if n in self.no_open:
            self.no_open[n] -= 1
            if not self.no_open[n]:
                del self.no_open[n]
                raise OSError(f"{n} cannot open")
        self.log.append(f"+{n}")
        self.opened.append(self.path.open("rb"))
        return self.opened[-1]

    def _close(self, n: str, f) -> None:
        assert not f.closed, "closed twice"
        f.close()
        self.log.append(f"-{n}")
        if n in self.no_close:
            raise OSError(f"{n} cannot close")

    def _week(self, ctx) -> None:
        assert ctx.handle.read(0) == b"", "the file of a running game is open"
        if self.week is not None:
            raise self.week

    def left(self) -> int:
        return sum(not f.closed for f in self.opened)

    def new(self, **kw) -> SimulationCore:
        return SimulationCore.load_scenario(S[2035], seed=42, modules=self.specs, **kw)


@pytest.fixture
def files(tmp_path):
    f = Files(tmp_path)
    yield f
    assert f.left() == 0
    f.path.unlink()  # Windows refuses this while any handle is open


FAILURES = {  # what goes wrong -> how it is set, for a restore; the game itself is opened first (1), then its copy for the trial week (2)
    "the game, second module": lambda f: f.no_open.update(b=1), "the game, last module": lambda f: f.no_open.update(c=1),
    "the copy, second module": lambda f: f.no_open.update(b=2), "the copy, last module": lambda f: f.no_open.update(c=2),
    "the copy does not close": lambda f: f.no_close.add("b"), "the trial week": lambda f: setattr(f, "week", ValueError("bad week")),
    "the trial week, and it does not close": lambda f: (setattr(f, "week", ValueError("bad week")), f.no_close.update("abc"))}


@pytest.mark.parametrize("what", FAILURES)
def test_a_restore_that_fails_leaves_nothing_open_however_often(tmp_path, files, what):
    core = files.new()
    save = save_simulation(core, tmp_path / "a.sgs")
    data, state, session = save.read_bytes(), core.get_state_hash(), context_of(core)
    for _ in range(3):
        FAILURES[what](files)
        with pytest.raises(SaveLoadError, match="bad week" if "week" in what else "cannot close" if "close" in what else "cannot open"):
            load_simulation(save, experiment=session)
        files.week = None
        files.no_close.clear()
        assert files.left() == 3, "only the running game has its files open"
    assert save.read_bytes() == data and core.get_state_hash() == state
    core.step_week()  # and it goes on with them
    loaded = load_simulation(save, experiment=session)
    assert files.left() == 6 and loaded.get_state_hash() == state
    loaded.close()
    core.close()


def test_a_new_game_that_fails_leaves_nothing_open(files, monkeypatch):
    import endgame.settlement
    from game.core import engine

    def broken(*_a, **_k):
        raise OSError("later failure")

    for _ in range(3):
        for n in "abc":
            files.no_open[n] = 1
            with pytest.raises(OSError, match=f"{n} cannot open"):
                files.new()
            assert files.left() == 0
        with monkeypatch.context() as m, pytest.raises(OSError, match="later failure"):
            m.setattr(endgame.settlement, "attach", broken)
            files.new(endgame_settlement=True)
        assert files.left() == 0
    core = files.new()
    with monkeypatch.context() as m, pytest.raises(OSError, match="later failure"):
        m.setattr(engine, "week_plan", broken)
        SimulationCore(copy.deepcopy(core.state), files.specs)
    assert files.left() == 3
    core.close()


def test_files_are_closed_once_last_first_and_one_failure_keeps_no_other_open(files):
    core = files.new()
    core.close()
    core.close()
    assert files.log == ["+a", "+b", "+c", "-c", "-b", "-a"]
    files.log.clear()
    core = files.new()
    files.no_close.update("cb")
    with pytest.raises(OSError, match="c cannot close") as first:
        core.close()
    assert files.log[3:] == ["-c", "-b", "-a"] and "b cannot close" in "".join(first.value.__notes__)
    core.close()  # nothing is left to do
    assert len(files.log) == 6


@pytest.mark.parametrize("why", [KeyError("own reason"), KeyboardInterrupt("stop")])
def test_a_failed_start_keeps_its_own_reason_when_closing_fails_too(files, why):
    core = files.new()
    state = core.state
    core.close()
    files.log.clear()
    files.no_close.update("ab")

    def refuse(_catalogs):
        raise why

    specs = module_set(*(dataclasses.replace(s, open=refuse) if s.id == "test.c" else s for s in files.specs))
    with pytest.raises(type(why)) as got:
        SimulationCore(state, specs)
    assert got.value is why and files.log == ["+a", "+b", "-b", "-a"]
    assert [w in "".join(why.__notes__) for w in ("a cannot close", "b cannot close")] == [True, True]
    plain = SimulationCore(game(specs=None).state, specs)  # the same when they are switched on in a running game
    before = plain.get_state_hash()
    with pytest.raises(type(why)) as got:
        plain.modules.switch_on(["test.a", "test.b", "test.c"], [])
    assert got.value is why and plain.modules.handles == {} and plain.state.module_blocks == {} and plain.get_state_hash() == before


def test_an_interrupted_restore_closes_and_stays_an_interruption(tmp_path, files):
    core = files.new()
    save = save_simulation(core, tmp_path / "a.sgs")
    files.week = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        load_simulation(save, experiment=context_of(core))
    assert files.left() == 3
    core.close()


# --- saves --------------------------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("year", [1836, 1957, 2035])
def test_a_saved_game_goes_on_exactly_as_an_unsaved_one(tmp_path, year):
    core = game(year, endgame_settlement=year == 2035)
    core.set_player_country(1)
    give(core, ModuleCommand.of(1, COOP, "buy", shares=3), ModuleCommand.of(0, POST, "found", place="sample.relay"))
    loaded = load_simulation(save_simulation(core, tmp_path / "a.sgs"), experiment=context_of(core))
    assert loaded.get_state_hash() == core.get_state_hash() and loaded.player_country_id == 1
    assert save_simulation(loaded, tmp_path / "b.sgs").read_bytes() == (tmp_path / "a.sgs").read_bytes()
    for _ in range(5):
        assert give(core, ModuleCommand.of(1, COOP, "set_rate", percent=11)) == give(loaded, ModuleCommand.of(1, COOP, "set_rate", percent=11))
    assert loaded.get_state_hash() == core.get_state_hash() and loaded.last_week_events == core.last_week_events


def test_a_window_with_modules_still_opens_a_normal_save(tmp_path):
    plain = game(specs=None)
    plain.step_week()
    window = context_of(game())
    loaded = load_simulation(save_simulation(plain, tmp_path / "a.sgs"), experiment=window)
    assert loaded.get_state_hash() == plain.get_state_hash() and loaded.modules.active == ()
    assert save_simulation(loaded, tmp_path / "b.sgs").read_bytes() == (tmp_path / "a.sgs").read_bytes()
    assert context_of(loaded).modules is window.modules  # and its own saves afterwards


def test_a_save_opens_only_where_its_modules_are(tmp_path):
    core = game(specs=(households.spec(), cooperative.SPEC))
    path = save_simulation(core, tmp_path / "a.sgs")
    before = path.read_bytes()
    for ctx, why in ((None, "economy.cooperative, people.households"), (context_of(game(specs=None)), "economy.cooperative"),
                     (context_of(game(specs=(households.spec(),))), "economy.cooperative"), (context_of(game(m5b_power=True, specs=None)), "economy")):
        with pytest.raises(SaveLoadError, match=why):
            load_simulation(path, experiment=ctx)
    more = context_of(SimulationCore(game(specs=None).state, module_set(*SAMPLES)))  # a window with more modules: they stay off
    assert {s.id for s in load_simulation(path, experiment=more).modules.active} == {households.ID, COOP}
    assert path.read_bytes() == before


def test_an_older_record_is_brought_up_to_date_and_a_newer_one_refused(tmp_path):
    v1, v2 = households.spec(1), households.spec(2)
    old = game(1836, (v1,))
    for _ in range(3):
        old.step_week()
    path = save_simulation(old, tmp_path / "v1.sgs")
    before, new_window = path.read_bytes(), context_of(game(1836, (v2,)))
    core = load_simulation(path, experiment=new_window)
    rec = core.state.module_blocks[households.ID]
    assert rec["version"] == 2 and households.problems(core.state, rec["data"]) == [] and set(rec["data"]) == {"regions"}
    core.step_week()
    assert households.problems(core.state, core.state.module_blocks[households.ID]["data"]) == [] and path.read_bytes() == before
    newer = save_simulation(core, tmp_path / "v2.sgs")
    with pytest.raises(SaveLoadError, match="새로운 판"):
        load_simulation(newer, experiment=context_of(old))
    broken = dataclasses.replace(v2, migrations={1: lambda old: {"regions": old["no such key"]}})
    for spec, why in ((dataclasses.replace(v2, migrations={}), "방법이 없습니다"), (broken, "옮기지 못했습니다")):
        with pytest.raises(SaveLoadError, match=why):
            load_simulation(path, experiment=context_of(game(1836, (spec,))))
    with pytest.raises(RegistrationError, match="without a gap"):
        module_set(dataclasses.replace(v2, version=4))


@pytest.mark.parametrize("damage,why", [
    (lambda e: e.update(extra=1), "손상"), (lambda e: e.update(base_format=6.0), "손상"), (lambda e: e.update(__experiment_version__=2), "지원하지"),
    (lambda e: e["modules"].pop(SAVINGS.id), "목록과 기록"), (lambda e: e["state"].pop("module_blocks"), "목록과 기록"),
    (lambda e: e["state"]["module_blocks"][SAVINGS.id]["accounts"].update(fund=-1.0), "음수"),
    (lambda e: e["state"]["module_blocks"][SAVINGS.id].update(extra=1), "항목"), (lambda e: e.update(player={"uid": 999, "code": "USA"}), "조작국"),
    (lambda e: e["state"]["module_blocks"][households.ID]["data"]["regions"].popitem()[1].update(child=1) or
        next(iter(e["state"]["module_blocks"][households.ID]["data"]["regions"].values())).update(child=1), "코호트 합"),
    (lambda e: e["state"].update(pol21={"x": 1}), "시험|정치|실험"),
    (lambda e: (e.pop("__experiment__"), e.pop("__save_format__")), "필수 항목|지원|비어|손상")])
def test_a_damaged_save_is_refused_with_a_reason(tmp_path, damage, why):
    core = game(specs=(households.spec(), SAVINGS))
    env = msgpack.unpackb(raw(save_simulation(core, tmp_path / "a.sgs")), raw=False)
    damage(env)
    with pytest.raises(SaveLoadError, match=why):
        load_simulation(write(tmp_path / "b.sgs", env), experiment=context_of(core))


def test_records_never_lie_open_in_a_normal_save_and_no_key_comes_twice(tmp_path):
    core = game(specs=(SAVINGS,))
    data = raw(save_simulation(core, tmp_path / "a.sgs"))
    inner = msgpack.unpackb(data, raw=False)["state"]
    with pytest.raises(SaveLoadError, match="일반 저장 안에"):
        load_simulation(write(tmp_path / "b.sgs", inner), experiment=context_of(core))
    n = msgpack.unpackb(data, raw=False)
    twice = bytes([0x80 | (len(n) + 1)]) + data[1:] + msgpack.packb("modules") + msgpack.packb({"example.savings": 1})
    with pytest.raises(SaveLoadError, match="두 번"):
        load_simulation(write(tmp_path / "c.sgs", twice), experiment=context_of(core))


# --- registration ---------------------------------------------------------------------------------------------------------------------------------

def _spec(**kw) -> ModuleSpec:
    return ModuleSpec(**{"id": "test.one", "version": 1, "title": "시험", **kw})


@pytest.mark.parametrize("kw,why", [
    ({"id": "One"}, "looks like"), ({"kernel_api": 2}, "kernel API"), ({"version": 0}, "starts at 1"), ({"requires": ("test.no",)}, "requires"),
    ({"writes": frozenset({"country_treasury"})}, "ledger directly"), ({"writes": frozenset({"pop_size"})}, "ledger directly"),
    ({"writes": frozenset({"module_blocks"})}, "ledger directly"), ({"writes": frozenset({"no_such_field"})}, "unknown state"),
    ({"needs": ("good:goods.unobtainium",)}, "do not exist"), ({"steps": (StepSpec("a", "stage9.magic", print),)}, "unknown week step"),
    ({"steps": (StepSpec("a", "stage1.arrivals", print),) * 2}, "step name twice"),
    ({"orders": (OrderSpec("a", {}, print, print, permission="perm.everything"),)}, "unknown permission"),
    ({"orders": (OrderSpec("a", {"x": list}, print, print),)}, "not int"), ({"events": (EventSpec("OTHER_EVENT", {}),)}, "does not start"),
    ({"provides": owned_by("test.one", Definition("good", "goods.gold"))}, "fixed tables"),
    ({"provides": (Definition("scenario", "x.y", {"file": "a", "label": "b", "order": 1}),)}, "another owner"),
    ({"provides": owned_by("test.one", Definition("flavour", "x.y"))}, "no such kind"),
    ({"provides": owned_by("test.one", Definition("scenario", "scenario_2035", {"file": "a", "label": "b", "order": 1}))}, "defined by"),
    ({"close": print}, "never opened")])
def test_a_module_that_does_not_fit_is_refused_before_any_game(kw, why):
    with pytest.raises(RegistrationError, match=why):
        module_set(_spec(**kw))


def test_the_facts_offered_to_modules_are_those_of_the_game():
    f = facts()
    assert f.ledgers <= f.fields and CLOSED <= set(f.catalogs.kinds)
    assert {k: len(f.catalogs.kinds[k]) for k in ("good", "tech")} == {"good": 66, "tech": 20}
    assert f.catalogs.kinds["building"]["steel_mill"].id == "building.earth_steel_mill"
    assert f.catalogs.kinds["good"]["goods.grain"].number == 47


# --- C and E: conditions, packs -------------------------------------------------------------------------------------------------------------------------

def test_history_follows_from_the_state_and_a_pack_can_add_to_it():
    core = game(1957)
    core.state.country_tech_owned[:, 0] = 0
    core.step_week()
    written = core.state.module_blocks[chronicle.ID]["data"]["written"]
    assert written["chronicle.rocket"] == {} and set(written["mod.example.crowded"]) == set(core.state.country_idx_to_code)
    core.state.country_tech_owned[2, 0] = 1  # as if country 2 had just finished its research
    core.step_week()
    code = str(core.state.country_idx_to_code[2])
    assert core.state.module_blocks[chronicle.ID]["data"]["written"]["chronicle.rocket"] == {code: {"week": 2, "read": False}}
    assert {"type": "HISTORY_CHRONICLE_ENTRY", "week": 2, "module": chronicle.ID, "entry": "chronicle.rocket", "country": code} in core.last_week_events
    read = ModuleCommand.of(2, chronicle.ID, "read", entry="chronicle.rocket")
    assert (give(core, read), give(core, read)) == ([], ["ALREADY_READ"])


@pytest.mark.parametrize("when,why", [
    ({"read": "date.year", "is": ">=", "value": 1914}, "날짜만으로"),
    ({"any": [{"read": "country.prestige", "is": ">", "value": 90.0}, {"read": "date.weeks_played", "is": ">", "value": 9}]}, "날짜만으로"),
    ({"read": "country.secret", "is": "==", "value": 1}, "읽을 수 없는"), ({"read": "country.code", "is": ">", "value": "A"}, "비교")])
def test_an_entry_forced_by_a_date_or_unreadable_is_refused(when, why):
    extra = ModuleSpec("test.entry", 1, "항목", requires=(chronicle.ID,), provides=owned_by(
        "test.entry", Definition("journal_entry", "test.entry.x", {"title": "x", "scope": "world", "when": when})))
    with pytest.raises(RegistrationError, match=why):
        game(1836, (chronicle.SPEC, extra))


def test_a_pack_brings_texts_colours_and_a_start_without_code():
    s = module_set(*SAMPLES)
    assert s.catalogs.kinds["text"]["mod.example.hello"].data == {"ko": "안녕하세요"}
    assert s.catalogs.kinds["theme"]["mod.example.dusk"].data == {"ink": "#222222", "paper": "#ffffff"}  # an old shape, brought up to date
    assert "mod.example.start" in s.catalogs.kinds["scenario"] and "mod.example.start" not in s.without(PACK.id).catalogs.kinds["scenario"]
    assert not (PACK.steps or PACK.orders or PACK.writes or PACK.start)
    with pytest.raises(RegistrationError, match="requires"):
        s.without(texts.ID)  # the pack fills its kinds


# --- D and 3.0: many places ------------------------------------------------------------------------------------------------------------------------------

def test_thousands_of_places_are_only_definitions_and_cost_the_week_nothing():
    """Made-up numbers in a test, no star data: ids, references and the save must hold the scale of a later version."""
    n = 5000
    many = ModuleSpec("test.many", 1, "많은 곳", requires=(POST,), provides=owned_by(
        "test.many", *(Definition("world", f"many.w{i:04d}", {"parent": f"many.w{i // 3:04d}" if i % 3 else "", "radius_km": 1.0 + i,
                                                              "gravity": 0.1, "day_hours": 24.0}) for i in range(n))))
    core = game(specs=(outposts.SPEC, many))
    assert len(core.modules.specs.catalogs.kinds["world"]) == n + 2 and len(core.modules.handles[POST]) == n + 2
    core.step_week()
    assert len(msgpack.packb(core.state.module_blocks)) < 300  # the save holds what happened, not the catalogue

