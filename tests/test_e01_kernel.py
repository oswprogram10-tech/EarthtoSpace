"""ETS-20-E01: the engine core on its own. Nothing of EarthtoSpace is needed or used here."""

from __future__ import annotations

import subprocess
import sys
import threading
import types
from pathlib import Path

import msgpack
import numpy as np
import pytest

from game.kernel import KERNEL_API
from game.kernel.blocks import BlockSet, StateBlock
from game.kernel.canon import canonical_json, plain_data_error
from game.kernel.catalog import Catalog, Catalogs, Definition, Schema
from game.kernel.clock import StageClock, summary
from game.kernel.errors import RecordError, RegistrationError, UnsupportedValue, WriteDenied
from game.kernel.guard import WriteGuard
from game.kernel.ids import next_after, row_of, uids_from_ids
from game.kernel.jobs import Job, run_jobs, waves
from game.kernel.migrate import check_steps, migrate
from game.kernel.modules import EventSpec, HostFacts, ModuleSet, ModuleSpec, OrderSpec, StepSpec, field_error, owned_by
from game.kernel.orders import UNKNOWN_ORDER, OrderDesk, OrderSheet
from game.kernel.packs import spec_of
from game.kernel.records import freeze, new_record, record_errors
from game.kernel.rng import keyed_float64, keyed_uint64, splitmix64_next
from game.kernel.saves import RepeatedKey, SaveDesk, SaveKind, top_level_marks, unpack_strict
from game.kernel.triggers import Reader, condition_error, date_alone, holds
from game.kernel.week import WeekPlan, WeekStep

ROOT = Path(__file__).resolve().parents[1]


def test_the_core_runs_with_the_rest_of_the_game_blocked():
    """Not a look at the source: every other ``game`` package, the windows and the 3D library cannot be imported here."""
    code = """
import sys, pkgutil, importlib
class Wall:
    def find_spec(self, name, path=None, target=None):
        top = name.split(".")
        if top[0] in ("PySide6", "moderngl", "build", "endgame") or (top[0] == "game" and len(top) > 1 and top[1] != "kernel"):
            raise ImportError("blocked: " + name)
sys.meta_path.insert(0, Wall())
import game.kernel
for m in pkgutil.iter_modules(game.kernel.__path__):
    importlib.import_module("game.kernel." + m.name)
print(sorted(m for m in sys.modules if m.startswith("game") and not m.startswith("game.kernel")))
"""
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-2000:]
    assert r.stdout.strip() == "['game']"


# --- randomness, numbers, bytes -------------------------------------------------------------------

def test_splitmix64_gives_the_published_numbers():
    state, seen = np.uint64(1234567), []
    for _ in range(5):
        state, value = splitmix64_next(state)
        seen.append(int(value))
    assert seen == [6457827717110365317, 3203168211198807973, 9817491932198370423, 4593380528125082431, 16408922859458223821]


def test_keyed_draws_depend_on_the_key_alone():
    a = keyed_uint64(42, 7, "society.households", 3)
    for other in ((42, 7, "society.households", 4), (42, 8, "society.households", 3), (43, 7, "society.households", 3),
                  (42, 7, "society.households", "3")):
        assert keyed_uint64(*other) != a
    assert a == 957199198159684353  # pinned: a changed draw changes every game that used it
    draws = [keyed_float64(1, i) for i in range(2000)]
    assert 0.0 <= min(draws) and max(draws) < 1.0 and abs(sum(draws) / 2000 - 0.5) < 0.03


def test_permanent_numbers():
    assert uids_from_ids([7, 3, 9]).tolist() == [7, 3, 9]
    assert uids_from_ids([7, 7, 9]).tolist() == [1, 2, 3]
    assert next_after(np.array([4, 9])) == 10 and next_after(np.array([4, 9]), 50) == 50 and next_after(np.array([], dtype=int)) == 1
    uids = np.array([5, 8, 8, 2])
    assert (row_of(uids, 2), row_of(uids, 8), row_of(uids, 1)) == (3, -1, -1)


def test_one_byte_form_for_one_value():
    assert canonical_json({"b": 1, "a": [1.5, None, "한"]}) == '{"a":[1.5,null,"한"],"b":1}'.encode()
    with pytest.raises(ValueError):
        canonical_json({"a": float("nan")})


@pytest.mark.parametrize("value,where", [({"a": (1, 2)}, "data.a"), ({1: 2}, "data"), ({"a": [float("inf")]}, "data.a[0]"),
                                         ({"a": 2**63}, "data.a"), ({"a": np.int64(1)}, "data.a"), ({"a": {"b": {1}}}, "data.a.b")])
def test_only_what_a_save_returns_unchanged_may_be_kept(value, where):
    assert plain_data_error(value).startswith(where + ":")
    assert plain_data_error({"a": [1, 2.5, "x", None, True, {"b": []}]}) == ""


def test_time_summary_uses_measured_values():
    s = summary(range(1, 101), budget_ms=95)
    assert (s["n"], s["mean"], s["p50"], s["p95"], s["p99"], s["max"], s["over_budget"]) == (100, 50.5, 50, 95, 99, 100, 5)
    assert summary([]) == {"n": 0}


# --- the week -------------------------------------------------------------------------------------

def _steps(log, *names, **conditions):
    return [WeekStep(n, lambda host, tick, n=n: log.append(n), conditions.get(n.replace(".", "_"))) for n in names]


def test_the_week_runs_in_the_written_order_whatever_the_registration_order():
    log: list = []
    stages = (("one", ("a.x", "b.x")), ("two", ("c.x",)))
    steps = _steps(log, "c.x", "a.x", "b.x")
    extra = [("a.x", s) for s in _steps(log, "z.mod", "k.mod")] + [("c.x", s) for s in _steps(log, "m.mod")]
    # steps of modules at the same place keep the order they come in: the ModuleSet puts what a module needs before it
    plan = WeekPlan.build(stages, steps, extra)
    assert plan.ids == ("a.x", "z.mod", "k.mod", "b.x", "c.x", "m.mod")
    clock = StageClock()
    plan.run(None, None, clock)
    assert log == list(plan.ids) and list(clock.stage_ms) == ["one", "two"]


def test_a_stage_without_a_step_that_ran_leaves_no_time():
    log: list = []
    plan = WeekPlan.build((("one", ("a.x",)), ("two", ("b.x",)), ("three", ("c.x",))),
                          _steps(log, "a.x", "b.x", "c.x", b_x=lambda host, tick: False))
    clock, seen = StageClock(), []
    plan.run(None, None, clock, spy=lambda sid, done: seen.append((sid, done)))
    assert log == ["a.x", "c.x"] and list(clock.stage_ms) == ["one", "three"]
    assert seen == [("a.x", False), ("a.x", True), ("c.x", False), ("c.x", True)]


@pytest.mark.parametrize("stages,names,extra,why", [
    ((("one", ("a.x", "a.x")),), ("a.x",), (), "placed twice"), ((("one", ("a.x", "b.x")),), ("a.x",), (), "no function"),
    ((("one", ("a.x",)),), ("a.x", "b.x"), (), "no place"), ((("one", ("a.x",)),), ("a.x", "a.x"), (), "registered twice"),
    ((("one", ("a.x",)),), ("a.x",), (("q.x", "m.x"),), "no step 'q.x'"),
    ((("one", ("a.x",)),), ("a.x",), (("a.x", "a.x"),), "registered twice")])
def test_a_step_can_neither_be_lost_nor_doubled(stages, names, extra, why):
    with pytest.raises(RegistrationError, match=why):
        WeekPlan.build(stages, _steps([], *names), [(after, _steps([], n)[0]) for after, n in extra])


# --- orders ---------------------------------------------------------------------------------------

def test_one_desk_for_every_order():
    class Move:
        pass

    class Jump(Move):
        pass

    class Alien:
        pass

    desk = OrderDesk([(Move, lambda sheet, o: sheet.done(o))])
    sheet, orders = OrderSheet(), [Move(), Alien(), Jump(), Move()]
    desk.run(orders, sheet, admit=lambda o: "CLOSED" if o is orders[3] else None)
    assert sheet.applied == [orders[0], orders[2]]
    assert sheet.rejections == [(orders[1], UNKNOWN_ORDER), (orders[3], "CLOSED")]
    with pytest.raises(RegistrationError):
        OrderDesk([(Move, print), (Move, print)])


# --- state blocks ---------------------------------------------------------------------------------

def _block(name, order=None):
    rules = types.SimpleNamespace(
        encode=lambda st: dict(getattr(st, name)), decode=lambda raw, st: {"n": raw["n"] + 0},
        errors=lambda st: ["bad"] if getattr(st, name).get("n") == 13 else [],
        hash_update=lambda h, st: h.append((name, getattr(st, name)["n"])))
    return StateBlock(f"test.{name}", name, lambda: rules, f"블록 {name}", money=lambda st: float(getattr(st, name)["n"]),
                      goods=lambda st: [(2, 1.0)], views={f"view_{name}": lambda st: getattr(st, name)["n"]})


def test_a_block_that_is_off_leaves_no_trace_and_the_order_is_fixed():
    blocks = BlockSet((_block("b"), _block("a")))
    off, on = types.SimpleNamespace(a={}, b={}), types.SimpleNamespace(a={"n": 1}, b={"n": 2})
    h: list = []
    blocks.hash_update(h, off)
    assert h == [] and not blocks.any_on(off) and blocks.encode("a", off) is None and blocks.views(off) == {}
    assert blocks.add_money(5.0, off) == 5.0 and blocks.errors(off) == []
    blocks.hash_update(h, on)
    totals = [0.0] * 3
    blocks.add_goods(totals, on)
    assert h == [("b", 2), ("a", 1)] and blocks.add_money(5.0, on) == 8.0 and totals == [0.0, 0.0, 2.0]
    assert blocks.views(on) == {"view_b": 2, "view_a": 1} and [b.id for b in blocks.active(on)] == ["test.b", "test.a"]
    back = types.SimpleNamespace(a={}, b={})
    blocks.decode_into(back, {"a": blocks.encode("a", on), "b": blocks.encode("b", on)}, ValueError)
    assert (back.a, back.b) == (on.a, on.b)
    with pytest.raises(ValueError, match="블록 a 저장 블록이 손상되었습니다"):
        blocks.decode_into(back, {"a": {"x": 1}}, ValueError)
    with pytest.raises(RegistrationError):
        BlockSet((_block("a"), _block("a")))


# --- saves ----------------------------------------------------------------------------------------

def _kind(name, **more):
    return SaveKind(id=name, is_payload=lambda p: isinstance(p, dict) and p.get("tag") == name, unwrap=lambda env, ctx: (env["in"], {}),
                    find_player=lambda st, rec: 0, wanted=lambda core: name in core, wrap=lambda core, p: {"tag": name, "in": p},
                    owns=frozenset({f"block_{name}"}), **more)


def test_the_first_envelope_a_game_wants_is_written_and_only_its_own_opens_it():
    a, b = _kind("a"), _kind("b")
    desk = SaveDesk(write_order=(b, a), strict_order=(), read_order=(a, b), plain=())
    assert desk.wrap({"a", "b"}, {"x": 1}) == {"tag": "b", "in": {"x": 1}} and desk.wrap(set(), {"x": 1}) == {"x": 1}
    assert desk.kind_of({"tag": "a"}) is a and desk.kind_of({"x": 1}) is None and desk.kind_of([1]) is None
    with pytest.raises(RegistrationError, match="nothing opens"):
        SaveDesk(write_order=(a,), strict_order=(), read_order=(), plain=())


def test_a_key_twice_in_a_file_is_never_dropped_in_silence():
    raw = b"\x82" + msgpack.packb("tag") + msgpack.packb(1) + msgpack.packb("tag") + msgpack.packb(2)
    assert msgpack.unpackb(raw) == {"tag": 2}  # what an ordinary decoding makes of it
    assert top_level_marks(raw, ("tag",)) == [("tag", 1), ("tag", 2)]
    with pytest.raises(RepeatedKey):
        unpack_strict(raw)
    good = msgpack.packb({"a": {"b": [1, {"c": 2}]}})
    assert unpack_strict(good) == msgpack.unpackb(good) and top_level_marks(b"\xc1", ("a",)) == []


# --- versions and records -------------------------------------------------------------------------

def test_old_data_is_brought_up_to_date_step_by_step_and_never_half():
    steps = {1: lambda d: {"b": d["a"]}, 2: lambda d: {**d, "c": 1 // d["b"]}}
    old = {"a": 1}
    assert migrate(old, 1, 3, steps, "m") == {"b": 1, "c": 1} and old == {"a": 1}
    for have, data, why in ((4, {}, "새로운 판"), (0, {}, "방법이 없습니다"), (1, {"a": 0}, "옮기지 못했습니다")):
        with pytest.raises(RecordError, match=why):
            migrate(data, have, 3, steps, "m")
    with pytest.raises(RegistrationError, match="gap"):
        check_steps({1: dict}, 3, "m")


def test_the_shape_of_a_record_is_checked_before_a_module_sees_it():
    good = {"a.b": {**new_record(1, {"x": [1]}), "accounts": {"fund": 1.0}, "stock": {"47": 2.0}}}
    assert record_errors(good) == [] == record_errors({})
    for part in ({"version": 0}, {"accounts": {"fund": -1.0}}, {"accounts": {"fund": 1}}, {"stock": {"047": 1.0}},
                 {"stock": {"x": 1.0}}, {"data": []}, {"data": {"a": (1,)}}, {"more": 1}):
        assert record_errors({"a.b": {**good["a.b"], **part}}), part
    assert record_errors([1])
    view = freeze({"a": [1, {"b": 2}]})
    with pytest.raises(TypeError):
        view["a"][1]["b"] = 3


# --- who may write what ---------------------------------------------------------------------------

def _state():
    return types.SimpleNamespace(a=np.zeros(3), b=np.zeros(3), n=1, names=["x"], notes={"k": [1]})


def test_a_module_step_changes_only_what_was_declared():
    st = _state()
    with WriteGuard(st, frozenset({"a"}), "m"):
        st.a[0] = 5.0
    assert st.a[0] == 5.0 and st.b.flags.writeable
    for bad in (lambda: st.b.__setitem__(0, 1.0), lambda: setattr(st, "n", 2), lambda: st.names.append("y"),
                lambda: st.notes["k"].append(2), lambda: setattr(st, "b", np.ones(3)), lambda: setattr(st, "new", 1),
                lambda: setattr(st, "a", np.zeros(4)), lambda: st.b.setflags(write=True)):
        with pytest.raises(WriteDenied, match="m: "):
            with WriteGuard(st, frozenset({"a"}), "m"):
                bad()
        assert st.b.tolist() == [0.0] * 3 and st.n == 1 and st.a.shape == (3,) and not hasattr(st, "new") and st.b.flags.writeable
    guard = WriteGuard(st, frozenset(), "m")
    with guard:
        with guard.unlocked("b"):
            st.b[1] = 7.0
        assert not st.b.flags.writeable
    assert st.b[1] == 7.0


# --- definitions and modules ----------------------------------------------------------------------

GOODS = Catalog(Schema("good", {"price": float}, {"local": bool}), [Definition("good", "grain", {"price": 1.0}, number=1)],
                aliases={"wheat": "grain"})
HOST = HostFacts(steps=frozenset({"market.clear"}), fields=frozenset({"a", "cash"}), ledgers=frozenset({"cash"}),
                 permissions=frozenset({"perm.build"}), catalogs=Catalogs.of(GOODS))


def test_definitions_keep_their_ids():
    more = GOODS.plus([Definition("good", "bread", {"price": 2.0}, "my.mod", number=2)])
    assert [d.id for d in more] == ["bread", "grain"] and more["wheat"] is more["grain"] and len(GOODS) == 1
    assert [d.id for d in more.without("my.mod")] == ["grain"]
    for bad in (Definition("good", "grain", {"price": 1.0}), Definition("good", "rye", {"price": 1.0}, number=1),
                Definition("good", "rye", {}), Definition("good", "rye", {"price": True}), Definition("good", "a b", {"price": 1.0}),
                Definition("good", "rye", {"price": 1.0, "colour": 1}), Definition("good", "wheat", {"price": 1.0}),
                Definition("law", "rye", {"price": 1.0}), Definition("good", "rye", {"price": 1.0}, schema=2)):
        with pytest.raises(RegistrationError):
            GOODS.plus([bad])


def test_a_definition_of_an_older_schema_is_brought_up_to_date():
    schema = Schema("good", {"price": float, "unit": str}, version=2, steps={1: lambda d: {**d, "unit": "t"}})
    c = Catalog(schema, [Definition("good", "grain", {"price": 1.0}, schema=1)])
    assert dict(c["grain"].data) == {"price": 1.0, "unit": "t"} and c["grain"].schema == 2


def _mod(mid, **more):
    return ModuleSpec(id=mid, version=more.pop("version", 1), title=mid, **more)


def test_modules_are_ordered_by_need_and_never_by_registration():
    a, b, c = _mod("x.a", requires=("x.c",)), _mod("x.b"), _mod("x.c")
    for order in ((a, b, c), (c, b, a), (b, a, c)):
        assert [s.id for s in ModuleSet(order, HOST)] == ["x.b", "x.c", "x.a"]
    full = ModuleSet((a, b, c), HOST)
    assert [s.id for s in full.without("x.b")] == ["x.c", "x.a"] and "x.b" in full
    with pytest.raises(RegistrationError, match="requires"):
        full.without("x.c")


def test_a_module_brings_and_needs_definitions():
    bread = owned_by("x.a", Definition("good", "bread", {"price": 2.0}))
    both = ModuleSet((_mod("x.a", provides=bread), _mod("x.b", needs=("good:bread", "good:wheat"))), HOST)
    assert "good:bread" in both.catalogs and "good:bread" not in HOST.catalogs
    with pytest.raises(RegistrationError, match="do not exist"):
        both.without("x.a")


_ORDER = OrderSpec("go", {"n": int}, lambda *a: None, lambda *a: None)


@pytest.mark.parametrize("specs,why", [
    ((_mod("x.a"), _mod("x.a")), "twice"), ((_mod("A"),), "area.name"), ((_mod("x.a", kernel_api=KERNEL_API + 1),), "kernel API"),
    ((_mod("x.a", requires=("x.b",)), _mod("x.b", requires=("x.a",))), "circle"), ((_mod("x.a", requires=("x.q",)),), "requires"),
    ((_mod("x.a", conflicts=("x.b",)), _mod("x.b")), "together"), ((_mod("x.a", writes=frozenset({"zzz"})),), "unknown state"),
    ((_mod("x.a", writes=frozenset({"cash"})),), "ledger"), ((_mod("x.a", steps=(StepSpec("s", "nowhere", print),)),), "unknown week step"),
    ((_mod("x.a", orders=(_ORDER, _ORDER)),), "an order twice"),
    ((_mod("x.a", orders=(OrderSpec("go", {}, print, print, "perm.x"),)),), "unknown permission"),
    ((_mod("x.a", orders=(OrderSpec("go", {"n": list}, print, print),)),), "are not int"),
    ((_mod("x.a", events=(EventSpec("OTHER_THING", {}),)),), "X_A_"), ((_mod("x.a", events=(EventSpec("X_A_GO", {"week": int}),)),), "filled in"),
    ((_mod("x.a", version=3, migrations={1: dict}),), "gap"), ((_mod("x.a", provides=(Definition("good", "b", {"price": 1.0}),)),), "owner")])
def test_a_module_that_does_not_fit_is_refused_before_a_game_starts(specs, why):
    with pytest.raises(RegistrationError, match=why):
        ModuleSet(specs, HOST)


def test_order_fields_are_taken_as_they_are():
    fields = {"n": int, "x": float, "s": str, "b": bool}
    assert field_error(fields, {"n": 1, "x": 2, "s": "a", "b": True}) == ""
    for bad in ({"n": True, "x": 2.0, "s": "a", "b": True}, {"n": 1, "x": float("nan"), "s": "a", "b": True},
                {"n": 1, "x": 2.0, "s": "a"}, {"n": 1, "x": 2.0, "s": "a", "b": True, "z": 1}, {"n": 1.0, "x": 2.0, "s": "a", "b": True}):
        assert field_error(fields, bad)


def test_a_data_pack_can_only_bring_definitions():
    raw = {"pack": "ets.pack", "pack_version": 1, "id": "mod.bread", "version": 1, "title": "빵", "kernel_api": KERNEL_API,
           "definitions": [{"kind": "good", "id": "bread", "data": {"price": 2.0}}]}
    spec = spec_of(raw)
    assert "good:bread" in ModuleSet((spec,), HOST).catalogs and not (spec.steps or spec.orders or spec.writes or spec.start)
    for bad in ({**raw, "steps": ["os.system"]}, {**raw, "pack_version": 2}, {**raw, "requires": [1]}, {**raw, "title": 5}, [],
                {k: v for k, v in raw.items() if k != "id"}, {**raw, "definitions": [{"kind": "good", "id": "x", "data": {}, "run": "x"}]}):
        with pytest.raises(RegistrationError):
            spec_of(bad)


# --- independent work -----------------------------------------------------------------------------

def test_jobs_give_one_result_for_any_number_of_threads():
    gate = threading.Barrier(2, timeout=30)

    def slow(name, factor):
        def work(inputs):
            gate.wait()  # both jobs of the wave are really under way at once
            return {name: inputs["x"] * factor}
        return work

    def jobs(first, second):
        return [Job("b", frozenset({"x"}), frozenset({"b"}), second), Job("a", frozenset({"x"}), frozenset({"a"}), first),
                Job("c", frozenset({"a", "b"}), frozenset({"c"}), lambda i: {"c": i["a"] - i["b"]})]

    plain = {"x": np.arange(5.0)}
    run_jobs(jobs(lambda i: {"a": i["x"] * 2}, lambda i: {"b": i["x"] * 3}), plain)
    threaded = {"x": np.arange(5.0)}
    run_jobs(jobs(slow("a", 2), slow("b", 3)), threaded, workers=2)
    assert list(plain) == list(threaded) == ["x", "a", "b", "c"]
    assert all(np.array_equal(plain[k], threaded[k]) for k in plain) and plain["c"].tolist() == [0.0, -1.0, -2.0, -3.0, -4.0]


def test_jobs_cannot_touch_what_they_did_not_name():
    def job(work, reads=("x",), writes=("y",), jid="j"):
        return Job(jid, frozenset(reads), frozenset(writes), work)

    store = {"x": np.zeros(2)}
    with pytest.raises(ValueError, match="read-only"):
        run_jobs([job(lambda i: i["x"].__setitem__(0, 1.0) or {"y": 1})], store)
    with pytest.raises(WriteDenied):
        run_jobs([job(lambda i: {"y": 1, "z": 2})], store)
    with pytest.raises(KeyError):
        run_jobs([job(lambda i: {"y": i["hidden"]})], store)
    assert list(store) == ["x"] and store["x"].tolist() == [0.0, 0.0]
    with pytest.raises(RegistrationError, match="both write"):
        waves([job(dict, jid="a"), job(dict, jid="b")])
    with pytest.raises(RegistrationError, match="wait for each other"):
        waves([job(dict, ("b",), ("a",), "a"), job(dict, ("a",), ("b",), "b")])


def job(work, reads=("x",), writes=("y",), jid="j"):
    return Job(jid, frozenset(reads), frozenset(writes), work)


def shown(value):
    """Type and content all the way down, arrays as bytes: equal only if nothing at all differs."""
    if isinstance(value, np.ndarray):
        return "array", value.dtype.str, value.shape, value.tobytes()
    if isinstance(value, (dict, types.MappingProxyType)):
        return type(value).__name__, [(shown(k), shown(v)) for k, v in value.items()]
    if isinstance(value, (list, tuple, set, frozenset)):
        return type(value).__name__, [shown(v) for v in value]
    return type(value).__name__, repr(value)


def change_everything(value, seen=None):
    """Writes wherever Python lets it, all the way down."""
    seen = {} if seen is None else seen
    if id(value) in seen:
        return
    seen[id(value)] = value
    if isinstance(value, np.ndarray):
        for lift in (False, True):
            try:
                if lift:
                    value.flags.writeable = True
                value[...] = np.zeros((), value.dtype)
            except ValueError:
                pass
    elif isinstance(value, (dict, types.MappingProxyType)):
        for v in list(value.values()):
            change_everything(v, seen)
        if isinstance(value, dict):
            value.clear()
            value["new"] = 1
    elif isinstance(value, (list, tuple)):
        for v in value:
            change_everything(v, seen)
        if isinstance(value, list):
            value[:] = [None]
    elif isinstance(value, set):
        value.add("new")


VALUES = {
    "list": lambda: [1], "dict": lambda: {"a": 1}, "set": lambda: {1, 2}, "array": lambda: np.arange(1.0, 5.0),
    "nested": lambda: {"a": [1, {"b": [2, 3]}], ("k", 1): ({"c": [4]}, frozenset({5}))},
    "arrays inside": lambda: {"a": [np.arange(1, 4)], "b": (np.ones((2, 3)),)},
    "read-only mapping": lambda: types.MappingProxyType({"a": [1]}),
    "strided": lambda: np.arange(1.0, 13.0).reshape(3, 4)[::-1, ::2], "fortran": lambda: np.asfortranarray(np.arange(1, 7).reshape(2, 3)),
    "dates": lambda: np.array(["2035-01-01"], "M8[D]"), "records": lambda: np.array([(1, 2.0)], [("a", "i4"), ("b", "f8")]),
    "text": lambda: np.array(["ab"]), "empty": lambda: np.zeros((0, 3)), "one number": lambda: np.array(3.0)}


@pytest.mark.parametrize("workers", [1, 2])
@pytest.mark.parametrize("fails", [True, False])
@pytest.mark.parametrize("kind", VALUES)
def test_a_job_cannot_change_the_store_whatever_the_value_and_however_it_ends(kind, fails, workers):
    value = VALUES[kind]()
    store = {"x": value, "again": value}  # one object under two names
    before, met = shown(value), []

    def work(inputs):
        met.append((shown(inputs["x"]), inputs["x"] is inputs["again"]))
        change_everything(inputs["x"])
        if fails:
            raise ValueError("after the change")
        return {"y": 1}

    def look(inputs):  # beside it in the same wave
        return {"z": shown(inputs["x"])[0]}

    jobs = [job(work, ("x", "again"), jid="a"), job(look, writes=("z",), jid="b")]
    if fails:
        with pytest.raises(ValueError, match="after the change"):
            run_jobs(jobs, store, workers)
    else:
        run_jobs(jobs, store, workers)
        assert (store.pop("y"), store.pop("z")) == (1, before[0])
    assert store["x"] is value and store["again"] is value and list(store) == ["x", "again"] and shown(value) == before
    assert met == [(before, True)]  # it got the same types and content, and one object is still one
    if isinstance(value, np.ndarray):
        assert value.flags.writeable  # the owner may still write


def test_a_list_that_holds_itself_and_one_shared_by_two_places():
    loop: list = [1]
    loop.append(loop)
    shared = [0]
    got = {}

    def work(inputs):
        got.update(inputs)
        inputs["pair"][0].append(9)
        return {"y": inputs["pair"]}

    store = {"loop": loop, "pair": [shared, shared]}
    run_jobs([job(work, ("loop", "pair"))], store)
    assert got["loop"] is not loop and got["loop"][1] is got["loop"] and shared == [0]
    assert store["y"] == [[0, 9], [0, 9]] and store["y"][0] is store["y"][1] and store["y"] is not got["pair"]


class Own:
    pass


@pytest.mark.parametrize("bad", [Own(), [Own()], {"a": {"b": bytearray(b"x")}}, np.array([[1], None], dtype=object), np.ma.array([1.0]),
                                 np.zeros(1, [("a", "i4")])[0], types.SimpleNamespace(a=[1]), (i for i in "ab"), type("L", (list,), {})([1])],
                         ids=lambda v: type(v).__name__)
def test_a_value_that_cannot_be_kept_apart_is_refused(bad):
    ran: list = []
    store = {"ok": [1], "x": bad}
    with pytest.raises(UnsupportedValue, match="job b reads x"):
        run_jobs([job(lambda i: ran.append(1) or {"y": 1}, ("ok",), jid="a"), job(lambda i: {"z": 1}, writes=("z",), jid="b")], store)
    assert not ran and list(store) == ["ok", "x"]  # before any job of the wave
    with pytest.raises(UnsupportedValue, match="job b writes z"):
        run_jobs([job(lambda i: {"y": 1}, ("ok",), jid="a"), job(lambda i: {"z": bad}, ("ok",), ("z",), "b")], store)
    assert list(store) == ["ok", "x"]


def test_what_is_committed_shares_nothing_with_an_input_or_another_output():
    x, base = np.arange(6.0), np.arange(8)
    items = [1]
    store = {"x": x, "items": items}
    run_jobs([job(lambda i: {"a": i["x"], "b": i["x"][1:3], "c": [i["x"][::-1]], "own": i["x"] * 2}, writes=("a", "b", "c", "own"), jid="1"),
              job(lambda i: {"d": base, "e": base[2:4], "f": i["items"], "g": {"k": i["items"]}}, ("items",), ("d", "e", "f", "g"), "2")], store)
    arrays = [x, store["a"], store["b"], store["c"][0], store["own"], store["d"], store["e"]]
    assert not any(np.shares_memory(p, q) for n, p in enumerate(arrays) for q in arrays[:n]) and all(a.flags.writeable for a in arrays)
    assert store["b"].tolist() == [1.0, 2.0] and store["c"][0].tolist() == x[::-1].tolist() and store["e"].tolist() == [2, 3]
    assert store["d"] is base  # fresh memory is handed over, not copied
    store["f"].append(2)
    assert items == [1] and store["g"] == {"k": [1]}
    x_and_y = {"x": np.arange(3.0)}  # a job may write what it read
    run_jobs([job(lambda i: {"x": i["x"]}, writes=("x",))], x_and_y)
    x_and_y["x"][0] = 5.0
    assert x_and_y["x"].tolist() == [5.0, 1.0, 2.0]


def test_arrays_are_lent_not_copied():
    # Full, immutable storage needs no snapshot, even through a reshaped array.
    big = np.frombuffer(bytes(8_000_000), dtype="f8").reshape(1000, 1000)
    seen = []
    run_jobs([job(lambda i: seen.append(i["x"][0]) or {"y": 1})], {"x": [big]})
    assert seen[0] is not big and np.shares_memory(big, seen[0]) and seen[0].base is big.base.base


def test_mutable_array_is_copied_once_per_wave_even_when_marked_read_only():
    big, seen = np.zeros(1_000_000), []
    for writable in (True, False):
        big.flags.writeable = writable
        seen.clear()
        run_jobs([job(lambda i, k=k: seen.append(i["x"][0]) or {k: 1}, writes=(k,), jid=k) for k in "abcd"], {"x": [big]})
        assert len({id(q) for q in seen}) == 4
        assert type(seen[0].base) is bytes and all(q.base is seen[0].base for q in seen)
        assert not np.shares_memory(big, seen[0]) and big.flags.writeable == writable


@pytest.mark.parametrize("workers", [1, 2, 4])
@pytest.mark.parametrize("observe_first", [False, True])
@pytest.mark.parametrize("field", ["shape", "dtype"])
def test_job_array_headers_are_private_in_both_orders(workers, observe_first, field):
    x = np.arange(6, dtype="i4")
    store = {"x": x, "nested": [types.MappingProxyType({"again": (x,)})]}
    gate, seen = threading.Event(), {}

    def make(observer):
        key = "observed" if observer else "changed"
        first = observer == observe_first

        def work(inputs):
            q = seen[key] = inputs["x"]
            assert q is inputs["nested"][0]["again"][0] and not q.flags.writeable
            if not first:
                assert gate.wait(5)
            if not observer:
                if field == "shape":
                    q.shape = (2, 3)
                else:
                    q.dtype = "i2"
            length = len(q)
            gate.set()
            return {key: length}

        return job(work, ("x", "nested"), (key,), "a" if first else "b")

    run_jobs([make(True), make(False)], store, workers)
    assert store["observed"] == 6 and store["changed"] == (2 if field == "shape" else 12)
    assert seen["observed"] is not seen["changed"] and np.shares_memory(*seen.values())
    assert x.shape == (6,) and x.dtype == "i4" and x.tolist() == list(range(6))


@pytest.mark.parametrize("workers", [1, 2, 4])
@pytest.mark.parametrize("fail", [True, False])
def test_job_buffer_owner_cannot_change_original_on_success_or_failure(workers, fail):
    base = np.arange(18, dtype="i4")
    store = {"x": base[1:13]}
    blocked = []

    def work(inputs):
        q = inputs["x"]
        owner = q.base.obj if isinstance(q.base, memoryview) else q.base
        try:
            memoryview(owner).cast("B")[0] = 255
        except (TypeError, ValueError):
            blocked.append(True)
        if fail:
            raise ValueError("after owner access")
        return {"y": q[::-1]}

    jobs = [job(lambda i: {"ok": 1}, writes=("ok",), jid="a"), job(work, jid="b")]
    if fail:
        with pytest.raises(ValueError, match="after owner access"):
            run_jobs(jobs, store, workers)
        assert list(store) == ["x"]
    else:
        run_jobs(jobs, store, workers)
        assert list(store) == ["x", "ok", "y"] and store["y"].tolist() == list(range(12, 0, -1))
        assert store["y"].flags.writeable and not np.shares_memory(store["y"], base)
    assert base.tolist() == list(range(18)) and blocked == [True]


@pytest.mark.parametrize("x", [
    np.arange(24, dtype=">i4").reshape(4, 6)[::-1, ::2],
    np.asfortranarray(np.arange(6).reshape(2, 3)),
    np.broadcast_to(np.arange(3), (1000, 3)),
    np.array(["2035-01-01"], dtype="M8[D]"), np.empty((0, 3)), np.array(3.0),
])
def test_job_snapshot_preserves_values_and_is_locked(x):
    def work(inputs):
        q = inputs["x"]
        assert q.dtype == x.dtype and q.shape == x.shape and q.tobytes() == x.tobytes()
        assert not q.flags.writeable
        with pytest.raises(ValueError):
            q.setflags(write=True)
        if x.size and 0 in x.strides:
            assert q.strides == x.strides
        return {"y": q}

    store = {"x": x}
    run_jobs([job(work)], store)
    assert store["y"].flags.writeable and np.array_equal(x, store["y"])


def test_job_tuple_reached_again_through_a_list_keeps_its_aliases():
    loop = []
    x = (loop, np.arange(3))
    loop.append(x)

    def work(inputs):
        q = inputs["x"]
        assert q[0][0] is q and q[1] is q[0][0][1]
        return {"y": q}

    store = {"x": x}
    run_jobs([job(work)], store)
    assert store["y"][0][0] is store["y"] and store["y"] is not x


def test_job_record_field_names_are_private_too():
    x = np.zeros(2, dtype=[("outer", [("inner", ">i4")])])
    store = {"x": x}

    def rename(inputs):
        dt = inputs["x"].dtype
        dt["outer"].names = ("other",)
        dt.names = ("new",)
        return {"y": 1}

    run_jobs([job(rename, jid="a"), job(lambda i: {"z": i["x"]["outer"]["inner"].tolist()}, writes=("z",), jid="b")], store)
    assert store["z"] == [0, 0] and x.dtype.names == ("outer",) and x.dtype["outer"].names == ("inner",)


def test_job_rejects_python_state_in_nested_dtypes_before_work_or_commit():
    inner = np.dtype("i4", metadata={"hidden": []})
    value = np.zeros(1, dtype=[("field", inner, (2,))])
    ran, store = [], {"x": value}
    with pytest.raises(UnsupportedValue, match="job b reads x"):
        run_jobs([job(lambda i: ran.append(1) or {"a": 1}, (), ("a",), "a"), job(lambda i: {"y": 0}, jid="b")], store)
    assert not ran
    with pytest.raises(UnsupportedValue, match="job j writes y"):
        run_jobs([job(lambda i: {"y": value}, ())], store)
    assert list(store) == ["x"]


@pytest.mark.parametrize("workers", [1, 2, 4])
def test_jobs_that_change_their_inputs_give_one_result_and_one_failure(workers):
    def eat(jid, fail=False):
        def work(inputs):
            total = 0
            while inputs["items"]:  # takes its own copy apart: with a shared list the jobs would steal from each other
                total += inputs["items"].pop()
            if fail:
                raise ValueError(jid)
            return {jid: total, f"{jid}.log": [jid, total]}
        return job(work, ("items",), (jid, f"{jid}.log"), jid)

    def last(inputs):
        inputs["a.log"].append("seen")
        return {"end": inputs["a.log"] + inputs["b.log"]}

    items = list(range(2000))
    store = {"items": items}
    run_jobs([job(last, ("a.log", "b.log"), ("end",), "z")] + [eat(n) for n in "hgfedcba"], store, workers)
    assert list(store) == ["items"] + [k for n in "abcdefgh" for k in (n, f"{n}.log")] + ["end"]
    assert all(store[n] == 1999000 for n in "abcdefgh") and store["end"] == ["a", 1999000, "seen", "b", 1999000] and store["a.log"] == ["a", 1999000]
    store = {"items": items}
    with pytest.raises(ValueError, match="^b$"):  # the first failure in the order of the ids, whichever came first
        run_jobs([eat("a"), eat("d", True), eat("b", True), eat("c")], store, workers)
    assert list(store) == ["items"] and items == list(range(2000))
    with pytest.raises(ValueError, match="late"):  # a finished wave stays, the failed one leaves nothing
        run_jobs([eat("a"), job(lambda i: {"z": 1}, ("a",), ("z",), "y"), job(lambda i: (_ for _ in ()).throw(ValueError("late")), ("a",), ("q",), "z")],
                 store, workers)
    assert list(store) == ["items", "a", "a.log"]


# --- conditions as data ----------------------------------------------------------------------------------

READ = {"day": Reader(lambda s, c, of: s["day"], int, is_date=True), "gold": Reader(lambda s, c, of: s["gold"][c], float),
        "knows": Reader(lambda s, c, of: of["id"] in s["known"], bool, {"id": str})}


def _is(name, op, value, **of):
    return {"read": name, "is": op, "value": value, **({"of": of} if of else {})}


def test_a_condition_reads_the_state_and_gives_one_answer():
    state = {"day": 5, "gold": [10.0, 1.0], "known": {"fire"}}
    c = {"all": [_is("gold", ">=", 5), {"any": [_is("knows", "==", True, id="wheel"), {"not": _is("knows", "==", False, id="fire")}]}]}
    assert condition_error(c, READ) == "" and [holds(c, READ, state, i) for i in (0, 1)] == [True, False]


@pytest.mark.parametrize("c", [
    None, [], {}, {"all": []}, {"all": {}, "any": []}, {"xor": []}, _is("silver", "==", 1), _is("gold", "~", 1), _is("gold", ">", "1"),
    _is("gold", ">", float("nan")), _is("knows", ">", True, id="x"), _is("knows", "==", True), _is("knows", "==", True, id=3),
    _is("gold", ">", 1, id="x"), {**_is("gold", ">", 1), "run": "x"}, {"not": [_is("gold", ">", 1)]}, _is(["gold"], ">", 1)])
def test_a_condition_that_cannot_be_asked_is_named(c):
    assert condition_error(c, READ)


@pytest.mark.parametrize("c,forced", [
    (_is("day", ">", 9), True), (_is("gold", ">", 9), False), ({"not": _is("day", ">", 9)}, True), ({"not": _is("gold", ">", 9)}, False),
    ({"all": [_is("day", ">", 9), _is("gold", ">", 9)]}, False), ({"any": [_is("day", ">", 9), _is("gold", ">", 9)]}, True),
    ({"not": {"all": [_is("day", ">", 9), _is("gold", ">", 9)]}}, True),  # before day 9 it is true whatever the gold is
    ({"all": [_is("day", ">", 9), _is("day", "<", 20)]}, True)])
def test_what_a_date_alone_would_force_is_found(c, forced):
    assert date_alone(c, READ) is forced


def test_a_list_changed_without_leave_is_put_back():
    class State:
        def __init__(self):
            self.queue, self.notes = [{"a": 1}], {"x": [1]}

    s = State()
    queue = s.queue
    with pytest.raises(WriteDenied, match="notes, queue"):
        with WriteGuard(s, frozenset(), "test"):
            s.queue[0]["a"] = 2
            s.notes["x"].append(2)
    assert s.queue is queue and s.queue == [{"a": 1}] and s.notes == {"x": [1]}
