"""ETS-M45-R9-FORECAST-PAIR / ETS-M45-R10-WORKER-RECOVERY: the relief forecast pair (default OFF).

The Windows review's case: 1836, Prussia the player, every other country by the AI, relief order 3,000 / 1,000 for
Posen at W8, the W11 re-judgment (one base projection and five purchases under test, all failing: PROTECT_WAIT).

What is proved here, on real calls:
1. The first purchase under test depends on the base projection (its quantity and its real-surplus limits are
   computed from the base run): those two are never run side by side.
2. The first two purchases under test are fixed once the base run is done and neither reads the other: their inputs
   are known before the first runs, and they are the inputs the serial check uses.
3. The second process's answer is the serial result byte for byte, and a whole week ON is the same as OFF (state,
   relief record, save bytes); failures (not ready, a dead worker, a late answer, a stale answer) run the trial in
   the game process, as OFF.
4. Default OFF: nothing starts; a packaged build without freeze_support and a too large thread pool stay serial.
5. (R10) The worker's lifecycle: a worker not ready costs the game nothing (no wait, nothing sent, serial at once);
   a failed or closed worker leaves no thread, handle, process or answer behind, again and again; an earlier
   generation's answer is never used; after MAX_FAILURES failures in a row the pair stays serial.
6. (R11) Before ready: a shutdown or a worker death leaves nothing behind either (Windows kept two pipe handles per
   such worker), the warm-up period runs serially and is no error, a lost answer counts once whoever notices it, and
   an unmeasurable handle count fails the check instead of passing it.
7. (R12) The pair alone owns its worker process: every wait, poll, kill and close goes through the generation's
   proc_lock (Windows R11 crashed once with 0xc0000008 when a wait in one thread met a close in another); the worker
   is not on multiprocessing's list of children; and "nothing left behind" is checked per kind of handle (the pair's
   own pipes / process handles exactly, every other kind for growth), not only as one total.
8. (R13) Ended objects are reclaimed, not tolerated: no handle opened during a check stays open, judged by the
   identity of every handle (a baseline handle the host closed is listed, never a new one; no growth allowance), the
   pair's generations, sender threads, Process objects and pipe ends gone (``live_objects`` all 0), a sender thread
   that ended its own generation joined at the next use; ended generations a caller still holds keep only their own
   Python locks (never a pipe, process or thread handle) and go when let go (0 -> 1 -> 2 -> 1 -> 0); and a normal
   call on a warm worker leaves nothing behind either.
"""
from __future__ import annotations

import copy
import gc
import hashlib
import os
import sys
import tempfile
import threading
import time

import numpy as np
import pytest

from game.ai import evaluate_all_ai_countries
from game.core.commands import PlaceReliefOrderCommand
from game.core.engine import SimulationCore
from game.core.persistence import save_simulation
from game.economy import forecast_pair as FP
from game.economy import relief_pilot as R
from game.economy import thread_origin as TO  # R14: loaded before any baseline (its lock is a Windows Semaphore)


def _ai(core, others):
    cmds = evaluate_all_ai_countries(core.create_snapshot(), others)
    if cmds:
        core.enqueue_commands(cmds)


def _game_to(week: int, order_week: int = 8, qty: float = 3000.0, rate: float = 1000.0):
    core = SimulationCore.load_scenario("data/scenario_1836.json", relief_pilot=True)
    st = core.state
    pru = list(st.country_idx_to_code).index("PRU")
    core.set_player_country(pru)
    posen = list(st.region_idx_to_code).index(R.DISASTER_REGION_CODE)
    others = [c for c in range(st.country_id.shape[0]) if c != pru]
    for w in range(week):
        if w == order_week:
            core.enqueue_commands([PlaceReliefOrderCommand(pru, posen, qty, rate)])
        _ai(core, others)
        core.step_week()
    _ai(core, others)
    return core


@pytest.fixture(scope="module")
def w11():
    FP.set_enabled(False)
    core = _game_to(11)
    yield core
    FP.set_enabled(None)


@pytest.fixture
def pair_on():
    FP.set_enabled(True, check_pool=False)  # exactness tests: the core budget only matters for speed
    yield
    FP.set_enabled(False)
    FP.set_enabled(None)


def _record(monkeypatch):
    """Every _project call of the week: its inputs and a hash of its result arrays."""
    calls = []
    orig = R._project

    def spy(start, week, qty, limits=None, abort=None):
        out = orig(start, week, qty, limits, abort)
        calls.append({"start": id(start), "week": int(week), "qty": float(qty),
                      "limits": None if limits is None else dict(limits), "abort": abort, "out": out})
        return out

    monkeypatch.setattr(R, "_project", spy)
    return calls


def _h(out) -> str:
    h = hashlib.sha256()
    for x in out[:4] + (out[5],):
        h.update(np.ascontiguousarray(x).tobytes())
    h.update(repr((out[4], out[6])).encode())
    return h.hexdigest()


def _step_copy(core):
    c = copy.deepcopy(core)
    c.step_week()
    return c


def _warm(timeout: float = 180.0):
    """Start the worker on this process's session and wait until it reported ready (tests only; the game never
    waits). It warms itself: nothing is sent to it before."""
    s = FP.session()
    assert s is not None
    assert s.wait_ready(timeout), s.stats
    return s


# ------------------------------------------------------------------------------------------ 1. the dependence
def _grab_start(monkeypatch, store):
    orig = R._protect_allowance

    def grab(state, o, c, dst, week, remaining, possible, start, pair, token):
        store.update(start=start, week=int(week), dst=int(dst), ref=o["last_dispatch"].get("reorder_ref"))
        return orig(state, o, c, dst, week, remaining, possible, start, pair, token)

    monkeypatch.setattr(R, "_protect_allowance", grab)


def test_first_trial_depends_on_the_base_projection(w11, monkeypatch):
    """Real W11 calls: six projections (base + five trials, all failing). The first trial's limits are the base run's
    real surplus, recomputed here from the base result; and a different base result gives a different first trial.
    So the base run and the first trial are never run side by side."""
    FP.set_enabled(False)
    got = {}
    _grab_start(monkeypatch, got)
    calls = _record(monkeypatch)
    c = _step_copy(w11)
    o = c.state.m45_relief["orders"][0]
    assert o["last_dispatch"]["why"] == "PROTECT_WAIT" and o["last_dispatch"]["checks"]["projections"] == 6
    assert [x["qty"] for x in calls] == [0.0, 208.0, 104.0, 52.0, 26.0, 13.0]
    base, first = calls[0], calls[1]
    assert base["limits"] is None and base["abort"] is None
    assert len({x["start"] for x in calls}) == 1 and calls[0]["start"] == id(got["start"])
    t_base, _r = R._next_reorder(got["start"], got["week"], base["out"])
    ref = R._inf_of(got["ref"]) if got["ref"] is not None else t_base
    assert first["limits"] == R._real_surplus(got["start"], got["week"], base["out"], min(t_base, ref), got["dst"])
    # the same week with the base run's need in Posen tripled (more relief need): another first purchase under test
    orig = R._project

    def bigger_need(start, week, qty, limits=None, abort=None):
        out = orig(start, week, qty, limits, abort)
        if float(qty) == 0.0 and limits is None:
            need = out[0].copy()
            need[:, got["dst"]] *= 3.0
            out = (need,) + tuple(out[1:])
        return out

    seen = []

    def spy2(start, week, qty, limits=None, abort=None):
        seen.append((float(qty), None if limits is None else dict(limits)))
        return bigger_need(start, week, qty, limits, abort)

    monkeypatch.setattr(R, "_project", spy2)
    _step_copy(w11)
    trials = [x for x in seen if x[0] > 0.0]
    assert trials and trials[0] != (first["qty"], first["limits"]), "a changed base run must change the first trial"


# ------------------------------------------------------------------------------------------ 2. the independence
def test_first_two_trials_are_fixed_by_the_base_run_and_independent(w11, monkeypatch):
    """The two trials sent side by side have inputs known before the first runs: trial 2's quantity is
    floor(surplus * PROTECT_STEPS[1]) (floor(floor(s) / 2) = floor(s / 2)) and its start, week, limits and early stop
    are trial 1's — all from the base run. The serial check, when it runs trial 2, uses exactly those inputs."""
    FP.set_enabled(False)
    calls = _record(monkeypatch)
    _step_copy(w11)
    t1, t2 = calls[1], calls[2]
    assert t2["qty"] == np.floor(t1["qty"] * R.PROTECT_STEPS[1] / R.PROTECT_STEPS[0])
    assert t1["limits"] == t2["limits"] and t1["start"] == t2["start"] and t1["week"] == t2["week"]
    a1, a2 = t1["abort"], t2["abort"]  # the same early-stop rule with the same base-run inputs
    assert a1.func is R._failed_so_far and a2.func is R._failed_so_far
    assert len(a1.args) == len(a2.args) == 3
    assert all(np.array_equal(x, y) if isinstance(x, np.ndarray) else x == y for x, y in zip(a1.args, a2.args))


def test_trial2_result_is_the_same_alone_and_after_trial1(w11, monkeypatch):
    """Run trial 2 on its own (no trial 1 before it) from the captured start and inputs: byte-identical arrays."""
    FP.set_enabled(False)
    got = {}
    _grab_start(monkeypatch, got)
    calls = _record(monkeypatch)
    _step_copy(w11)
    t2 = calls[2]
    monkeypatch.undo()
    alone = R._project(got["start"], got["week"], t2["qty"], t2["limits"], abort=t2["abort"])
    assert _h(alone) == _h(t2["out"])


# ------------------------------------------------------------------------------------------ 3. exactness
def test_on_equals_off_and_the_second_process_answer_is_used(w11, pair_on, monkeypatch):
    s = _warm()
    used0 = s.stats["used"]
    on = _step_copy(w11)
    assert s.stats["used"] == used0 + 1, s.stats
    FP.set_enabled(False)
    off = _step_copy(w11)
    assert on.state.compute_state_hash() == off.state.compute_state_hash()
    assert on.state.m45_relief == off.state.m45_relief
    d = tempfile.mkdtemp()
    a = save_simulation(on, os.path.join(d, "on.sav"))
    b = save_simulation(off, os.path.join(d, "off.sav"))
    assert open(a, "rb").read() == open(b, "rb").read()


def test_worker_answer_is_byte_identical_to_the_serial_trial(w11, pair_on, monkeypatch):
    s = _warm()
    got = {}
    orig_take = s.take

    def take(token, q, base_seconds):
        out = orig_take(token, q, base_seconds)
        got["out"], got["q"] = out, q
        return out

    monkeypatch.setattr(s, "take", take)
    calls = _record(monkeypatch)
    _step_copy(w11)
    assert got.get("out") is not None and got["q"] == 104.0
    # the main process ran base + trials 1, 3, 4, 5 itself; trial 2 came from the worker
    assert [x["qty"] for x in calls] == [0.0, 208.0, 52.0, 26.0, 13.0]
    serial = R._project(_start_of(w11), int(w11.state.current_week), 104.0, calls[1]["limits"],
                        abort=calls[1]["abort"])
    assert _h(got["out"]) == _h(serial)


def _start_of(core):
    """The week-start copy the projections of the next step use (taken after the queued commands are applied)."""
    seen = {}
    orig = R._protect_allowance

    def grab(state, o, c, dst, week, remaining, possible, start, pair, token):
        seen["start"] = copy.deepcopy(start)
        return orig(state, o, c, dst, week, remaining, possible, start, None, -1)

    R._protect_allowance = grab
    try:
        _step_copy(core)
    finally:
        R._protect_allowance = orig
    return seen["start"]


def _assert_reaped(gen):
    """A generation ended for good: process ended and closed, sender thread ended, both pipe ends closed. (The thread
    that noticed the end does the closing; when that is the sender thread it may still be at it: bounded wait.)"""
    t0 = time.time()
    while not (gen.reaped and (gen.thread is None or not gen.thread.is_alive())) and time.time() - t0 < 10:
        time.sleep(0.01)
    assert gen.dead and gen.reaped
    assert gen.thread is not None and not gen.thread.is_alive()
    assert gen.req_w is None and gen.rep_r is None
    if gen.proc is not None:
        assert gen.proc_state() == "closed"
        with pytest.raises(ValueError):  # a closed Process object (raises before touching any handle)
            gen.proc.is_alive()
        assert gen.pid not in FP.live_workers()


@pytest.mark.parametrize("failure", ["not_ready", "dead_worker", "late_answer"])
def test_failures_run_the_trial_here_and_change_nothing(w11, pair_on, monkeypatch, failure):
    FP.set_enabled(False)
    ref = _step_copy(w11)
    FP.set_enabled(True, check_pool=False)
    s = _warm()
    gen = s._gen
    if failure == "not_ready":
        monkeypatch.setattr(s, "ready", lambda: False)  # as just after a load or a start: not ready yet
    elif failure == "dead_worker":
        orig_submit = s.submit

        def submit_then_kill(*a, **k):
            ok = orig_submit(*a, **k)
            gen.proc_kill()  # R12: through the generation's process lock (a bare join here raced the close)
            assert gen.proc_wait(5)
            return ok

        monkeypatch.setattr(s, "submit", submit_then_kill)
    else:
        monkeypatch.setattr(FP, "MIN_WAIT_S", 0.0)
        monkeypatch.setattr(FP, "WAIT_FACTOR", 0.0)
    before = dict(s.stats)
    got = _step_copy(w11)
    assert got.state.compute_state_hash() == ref.state.compute_state_hash()
    assert got.state.m45_relief == ref.state.m45_relief
    key = {"not_ready": "not_ready", "dead_worker": "fallback_error", "late_answer": "fallback_wait"}[failure]
    assert s.stats[key] == before[key] + 1, s.stats
    assert s.stats["used"] == before["used"]
    if failure == "not_ready":
        # nothing was pickled or sent for this week and the ready worker was left alone
        assert s.stats["send_ms"] == before["send_ms"] and s.stats["submitted"] == before["submitted"]
        assert s._gen is gen and not gen.dead
    else:
        _assert_reaped(gen)  # the failed worker is gone with all it held; a later use starts a fresh one
        assert s._gen is not gen


def test_a_stale_answer_is_never_used(w11, pair_on):
    """An answer asked for in one call and not taken (or a token of an earlier call) is never returned later."""
    s = _warm()
    start = _start_of(w11)
    week = int(w11.state.current_week)
    tok = s.prepare(start, week)
    base = R._project(start, week, 0.0)
    bf = R._week_fills(base[0], base[1])
    assert s.submit(tok, 104.0, None, bf, R.PROTECT_TOLERANCE, float(base[4]))
    s.finish(tok, True)  # not taken
    assert s.take(tok, 104.0, 1.0) is None  # the old token is dead
    other = copy.deepcopy(_game_to(3, order_week=0, qty=300.0, rate=300.0).state)  # a different game (another save)
    tok2 = s.prepare(other, int(other.current_week))
    b2 = R._project(other, int(other.current_week), 0.0)
    bf2 = R._week_fills(b2[0], b2[1])
    assert s.submit(tok2, 50.0, None, bf2, R.PROTECT_TOLERANCE, float(b2[4]))
    got = s.take(tok2, 50.0, 1.0)
    serial = R._project(other, int(other.current_week), 50.0, None,
                        abort=lambda k, run: R._failed_so_far(bf2, R.PROTECT_TOLERANCE, float(b2[4]), k, run))
    assert got is not None and _h(got) == _h(serial)
    assert s.take(tok2, 50.0, 1.0) is None  # one use per call


def test_two_games_alternating_on_one_session_equal_serial(pair_on):
    """Two different games (as after loading another save) judged in turn on one pair session: each equals OFF."""
    a = _game_to(11)
    b = _game_to(11, order_week=9, qty=2000.0, rate=500.0)
    FP.set_enabled(False)
    ra, rb = _step_copy(a), _step_copy(b)
    FP.set_enabled(True, check_pool=False)
    _warm()
    for _ in range(2):
        ga, gb = _step_copy(a), _step_copy(b)
        assert ga.state.compute_state_hash() == ra.state.compute_state_hash()
        assert gb.state.compute_state_hash() == rb.state.compute_state_hash()


def test_shutdown_ends_the_worker(pair_on):
    s = _warm()
    gen = s._gen
    pid = s.pid()
    assert gen.proc_state() == "running" and gen.thread.is_alive() and FP.pid_alive(pid)
    assert FP.live_workers() == [pid]
    FP.shutdown()
    _assert_reaped(gen)
    assert not FP.pid_alive(pid) and FP._SESSION is None


# ------------------------------------------------------------------------------------------ 5. lifecycle (R10)
_BASELINES: list = []  # identity baselines of the running test (released and verified after it)


@pytest.fixture(autouse=True)
def _release_identity_baselines():
    """ETS-M45-R13-EXACT-HEAD-IDENTITY-EVIDENCE: every diagnostic reference a test's identity baselines hold is
    released after the test, each close verified, none left held."""
    yield
    from game.economy import handle_identity as HI

    reports = [b.close() for b in _BASELINES]
    _BASELINES.clear()
    assert all(r["ok"] for r in reports), reports
    assert HI.held_references() == 0, HI.held_references()


def _baseline():
    """(threads, census, identity baseline): one fixed baseline of this process's handles by KERNEL OBJECT (Windows
    NtCompareObjects / CompareObjectHandles, Linux kcmp; a slot number, type and access is not an identity), taken
    once, with the pair's ended threads joined and garbage collected first."""
    assert FP.open_handles() >= 0, "open handle count unavailable on this platform: 미검증 (cannot pass without it)"
    FP.reclaim(FP.JOIN_S)
    gc.collect()
    ident = FP.identity_baseline()
    _BASELINES.append(ident)
    assert not ident.problems, f"identity baseline unavailable: 미검증 {ident.problems}"
    c = ident.census()
    assert c is not None, "handle census unavailable on this platform: 미검증 (the check cannot pass without it)"
    return threading.active_count(), c, ident


def _resources(base):
    """(threads, census against ``base``'s fixed identity baseline, that baseline)."""
    c = base[2].census()
    assert c is not None, "handle census unavailable on this platform: 미검증 (the check cannot pass without it)"
    return threading.active_count(), c, base[2]


def _same(a, b) -> bool:
    """Back to ``b``: the same threads, and the census passes ``census_gate`` by kernel object against ``b``'s
    baseline (no new handle of the pair's kinds, the pair's own handles and Python locks' Semaphores exact, the same
    pipes, no kind above ``b``)."""
    return a[0] == b[0] and not FP.census_gate(b[2], [a[1]])


def _settle(base, timeout: float = 5.0):
    """Back to the baseline exactly, waited for (bounded; the pair's ended threads joined and garbage collected
    between tries): returns the last (threads, census). Nothing but the exact baseline is accepted by the callers."""
    t0 = time.time()
    FP.reclaim(0.0)
    gc.collect()
    x = _resources(base)
    while not _same(x, base) and time.time() - t0 < timeout:
        FP.reclaim(0.0)
        gc.collect()
        time.sleep(0.05)
        x = _resources(base)
    return x


def _no_objects_left() -> dict:
    """R13: the pair's objects still existing (all 0 expected once nothing holds an ended generation)."""
    gc.collect()
    return {k: v for k, v in FP.live_objects().items() if v}


class _Ledger:
    """Per-iteration resource checks against a baseline: no pair thread or worker left, the same thread count, every
    kind of handle back exactly after every iteration (R13: no growth allowance, ``forecast_pair.census_gate``), and
    no generation, sender thread, Process object, pipe end or un-joined thread of the pair left (R13; the test drops
    its own references to ended generations first)."""

    def __init__(self, base) -> None:
        self.base, self.series = base, []
        self.objects = FP.python_sync_objects()  # R13: live Thread / Event / Queue / Process / pipe-end objects
        self.threads0 = TO.threads()[0]  # R14 (report only): the threads at the start, for a failure's message
        TO.mark("ledger start")

    def check(self, i) -> None:
        TO.mark(f"ledger iteration {i}")
        x = _settle(self.base)
        self.series.append(x[1])
        assert not FP.live_workers(), (i, FP.live_workers())
        assert not [t for t in threading.enumerate() if t.name.startswith("ets-m45-forecast-pair")], i
        assert x[0] == self.base[0], (i, x[0], self.base[0])
        bad = FP.census_gate(self.base[2], self.series, final=False)
        assert not bad, (i, bad, x[1]["kinds"], self.base[1]["kinds"], self.base[2].describe_new(x[1]),
                         TO.origin_report(self.threads0))  # the message only: evaluated on a failure
        assert not _no_objects_left(), (i, _no_objects_left())
        assert FP.python_sync_objects() == self.objects, (i, FP.python_sync_objects(), self.objects)

    def finish(self) -> None:
        bad = FP.census_gate(self.base[2], self.series)
        assert not bad, (bad, [c["kinds"] for c in self.series], self.base[1]["kinds"])


def test_a_worker_that_is_not_ready_costs_the_game_nothing(w11, pair_on):
    """Just started (as at a new game or right after a load): the check does not wait for it, sends nothing and runs
    serially at once; it is used only once it reported ready."""
    start = _start_of(w11)
    FP.shutdown()
    FP.set_enabled(True, check_pool=False)
    s = FP.session()
    assert s.start_background()
    if not s.ready():
        t0 = time.perf_counter()
        assert s.prepare(start, int(w11.state.current_week)) == -1
        assert time.perf_counter() - t0 < 0.5
        assert s.stats["not_ready"] >= 1 and s.stats["send_ms"] == 0.0 and s.stats["submitted"] == 0
    s = _warm()
    assert s.stats["submitted"] == 0 and s.stats["send_ms"] == 0.0  # it warmed itself: nothing was sent to warm it
    assert s.stats["warm"]["warm_s"] > 0.0


def test_repeated_worker_failures_leave_nothing_behind(w11, pair_on, monkeypatch):
    """Codex's Windows finding on R9: after six worker errors six sender threads and their handles stayed in the game
    process (and memory grew). Six times: a ready worker is killed while a whole start state is being written to
    it; the trial runs here; the game process returns to the same threads and handles each time, no child stays."""
    import multiprocessing as mp

    monkeypatch.setattr(FP, "MAX_FAILURES", 100)  # count real failures past the give-up limit
    start = _start_of(w11)
    week = int(w11.state.current_week)
    _warm()
    FP.shutdown()  # the baseline after one generation (Linux keeps Python's one shared resource-tracker pipe)
    FP.set_enabled(True, check_pool=False)
    led_none = _Ledger(_baseline())  # no session: for the end, after this test's session is closed
    FP.session()  # R13: with the idle session this test keeps across its iterations (its own lock is no leak)
    base = _baseline()
    led = _Ledger(base)
    for i in range(6):
        s = _warm()
        gen = s._gen
        tok = s.prepare(start, week)
        assert tok >= 0
        gen.proc_kill()
        assert s.submit(tok, 104.0, None, None, 0.0, 0.0) in (True, False)
        assert s.take(tok, 104.0, 0.05) is None
        s.finish(tok, False)
        t0 = time.time()
        while not gen.reaped and time.time() - t0 < 10:
            s.ready()
            time.sleep(0.05)
        _assert_reaped(gen)
        assert s.stats["failed_generations"] == i + 1 and s.stats["threads_not_ended"] == 0
        assert s.stats["processes_not_ended"] == 0
        gen = None  # R13: this test's own reference to the ended generation
        led.check(i)
        assert not [p for p in mp.active_children() if p.name.startswith("ets-m45-forecast-pair")]
    led.finish()
    FP.shutdown()
    s = None
    # the end against the fixed no-session baseline (a fresh idle session here would be another lock object in
    # place of the baseline session's: on Windows another Semaphore, rightly told apart by kernel object)
    led_none.check("end")
    led_none.finish()


def test_after_max_failures_the_pair_stays_serial(w11, pair_on, monkeypatch):
    monkeypatch.setattr(FP, "MAX_FAILURES", 2)
    s = FP.session()
    for _ in range(2):
        s = _warm()
        gen = s._gen
        gen.proc_kill()
        assert gen.proc_wait(5)
        assert not s.ready()
        _assert_reaped(gen)
    assert s.stats["gave_up"] and not s.start_background() and s._gen is None
    spawned = s.stats["spawned"]
    FP.set_enabled(False)
    ref = _step_copy(w11)
    FP.set_enabled(True, check_pool=False)
    FP._SESSION = s  # the same session (set_enabled(False) dropped it)
    s._closed = False
    got = _step_copy(w11)
    assert got.state.compute_state_hash() == ref.state.compute_state_hash()
    assert s.stats["spawned"] == spawned and s._gen is None


def test_an_earlier_generation_answer_is_never_used(w11, pair_on):
    """A request of one generation, then that generation ends (as after a failure) and a new one starts: the old
    token gives nothing in the new generation, and the new one serves its own call exactly."""
    s = _warm()
    start = _start_of(w11)
    week = int(w11.state.current_week)
    base = R._project(start, week, 0.0)
    bf = R._week_fills(base[0], base[1])
    tok = s.prepare(start, week)
    assert s.submit(tok, 104.0, None, bf, R.PROTECT_TOLERANCE, float(base[4]))
    old = s._gen
    s._end(old, "test: generation replaced", failed=False)
    _assert_reaped(old)
    s = _warm()
    assert s._gen is not old and s._gen.number == old.number + 1
    assert s.take(tok, 104.0, 1.0) is None and s.stats["used"] == 0
    tok2 = s.prepare(start, week)
    assert tok2 > tok and s.submit(tok2, 104.0, None, bf, R.PROTECT_TOLERANCE, float(base[4]))
    got = s.take(tok2, 104.0, 1.0)
    serial = R._project(start, week, 104.0, None,
                        abort=lambda k, run: R._failed_so_far(bf, R.PROTECT_TOLERANCE, float(base[4]), k, run))
    assert got is not None and _h(got) == _h(serial)


def test_shutdown_while_the_worker_is_starting_leaves_nothing(pair_on):
    import multiprocessing as mp

    base = _baseline_after_one_generation()
    led = _Ledger(base)
    for i in range(6):  # R12: six (was three) and every kind of handle, not only the threads
        s = FP.session()
        s.start_background()
        gen = s._gen
        FP.shutdown()  # at once: the sender thread may still be starting the process
        _assert_reaped(gen)
        assert not [p for p in mp.active_children() if p.name.startswith("ets-m45-forecast-pair")]
        assert gen.pid == -1 or not FP.pid_alive(gen.pid)
        s = gen = None  # R13: this test's own references
        led.check(i)
        FP.set_enabled(True, check_pool=False)
    led.finish()


@pytest.mark.skipif(sys.platform == "win32", reason="SIGSTOP: POSIX form of a worker that stops reading")
def test_a_frozen_worker_is_killed_within_the_wait_limit(w11, pair_on, monkeypatch):
    """A worker alive but not reading (here stopped while a whole start is being written): the trial runs here after
    the wait limit, the worker is killed (not asked politely and waited on), and nothing stays behind."""
    import signal

    monkeypatch.setattr(FP, "MAX_FAILURES", 100)
    start = _start_of(w11)
    s = _warm()
    gen = s._gen
    os.kill(s.pid(), signal.SIGSTOP)
    tok = s.prepare(start, int(w11.state.current_week))
    assert s.submit(tok, 104.0, None, None, 0.0, 0.0)
    t0 = time.perf_counter()
    assert s.take(tok, 104.0, 0.05) is None
    took = time.perf_counter() - t0
    assert FP.MIN_WAIT_S <= took < FP.MIN_WAIT_S + 1.0, took
    assert s.stats["fallback_wait"] == 1
    _assert_reaped(gen)


# ------------------------------------------------------------------------------------------ 4. default OFF
def test_default_off_starts_nothing(w11, monkeypatch):
    FP.set_enabled(None)
    monkeypatch.delenv(FP.ENV, raising=False)
    assert not FP.enabled() and FP.session() is None
    _step_copy(w11)
    assert FP._SESSION is None


def test_frozen_without_freeze_support_and_large_pool_stay_serial(monkeypatch):
    FP.set_enabled(None)
    monkeypatch.setenv(FP.ENV, "1")
    monkeypatch.setattr(FP, "pool_fits", lambda: True)
    monkeypatch.setattr(FP.sys, "frozen", True, raising=False)
    monkeypatch.setattr(FP, "FROZEN_READY", False)
    assert not FP.enabled()
    monkeypatch.setattr(FP, "FROZEN_READY", True)
    assert FP.enabled()
    monkeypatch.setattr(FP, "pool_fits", lambda: False)
    assert not FP.enabled()


def test_entry_point_thread_budget_matches_the_pair_rule():
    from build.numba_cache import apply_forecast_pair_thread_budget

    for n in (1, 2, 4, 8, 16):
        env = {"ETS_M45_FORECAST_PAIR": "1"}
        assert apply_forecast_pair_thread_budget(env, cpu_count=n) == FP.main_thread_budget(n)
        assert env["NUMBA_NUM_THREADS"] == str(FP.main_thread_budget(n))
    assert apply_forecast_pair_thread_budget({}, cpu_count=8) is None  # OFF: nothing changes
    env = {"ETS_M45_FORECAST_PAIR": "1", "NUMBA_NUM_THREADS": "6"}
    assert apply_forecast_pair_thread_budget(env, cpu_count=8) is None and env["NUMBA_NUM_THREADS"] == "6"


def test_the_worker_starts_with_the_relief_game_and_serves_w11(pair_on):
    """R10: the worker starts in the background as soon as a relief game exists (a new game here; a load the same
    way), warms itself, and serves the first full check (W11) without any start-up work on the simulation thread."""
    FP.shutdown()
    FP.set_enabled(True, check_pool=False)
    core = _game_to(8)  # W0..W7 played; the AI orders of W8 queued
    s = FP._SESSION
    assert s is not None and s.stats["spawned"] == 1 and s._gen is not None
    st = core.state
    core.enqueue_commands([PlaceReliefOrderCommand(int(core.player_country_id),
                                                   list(st.region_idx_to_code).index(R.DISASTER_REGION_CODE),
                                                   3000.0, 1000.0)])
    core.step_week()  # W8: the order command is applied, the week starts with an open order
    assert s.wait_ready(180)
    others = [c for c in range(core.state.country_id.shape[0]) if c != int(core.player_country_id)]
    for _ in range(3):  # W9, W10, W11
        _ai(core, others)
        core.step_week()
    assert s.stats["used"] >= 1 and s.stats["spawned"] == 1, s.stats


KILLED_PARENT = r"""
import sys, os, time, copy
sys.path.insert(0, sys.argv[1])
import game.core.engine
from game.economy import forecast_pair as FP
from game.core.engine import SimulationCore
FP.set_enabled(True, check_pool=False)
core = SimulationCore.load_scenario(sys.argv[1] + "/data/scenario_1836.json", relief_pilot=True)
s = FP.session()
ok = s.wait_ready(180)
print("WORKER", s.pid(), ok, flush=True)
os.kill(os.getpid(), 9)
"""


@pytest.mark.skipif(os.name == "nt", reason="SIGKILL of the parent: POSIX form of the check")
def test_a_killed_game_process_leaves_no_worker():
    import subprocess
    import sys

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r = subprocess.run([sys.executable, "-c", KILLED_PARENT, root], capture_output=True, text=True, timeout=300)
    line = [x for x in r.stdout.splitlines() if x.startswith("WORKER")]
    assert line, r.stderr[-2000:]
    pid, warm = int(line[0].split()[1]), line[0].split()[2] == "True"
    assert warm and pid > 0
    t = time.time()
    while FP.pid_alive(pid) and time.time() - t < 15:
        time.sleep(0.2)
    assert not FP.pid_alive(pid), "the worker outlived its killed game process"


UNGUARDED = r"""
import sys, os, copy, time
sys.path.insert(0, ROOT)
with open(MARK, "a", encoding="ascii") as f:   # runs once per execution of this script
    f.write("ran\n")
import game.core.engine
from game.economy import forecast_pair as FP
from game.core.engine import SimulationCore
FP.set_enabled(True, check_pool=False)
core = SimulationCore.load_scenario(ROOT + "/data/scenario_1836.json", relief_pilot=True)
s = FP.session()
ok = s.wait_ready(180)
print("WARM", ok, s.stats["last_error"] or "-", flush=True)
FP.shutdown()
"""


def test_a_script_without_main_guard_is_not_run_again_in_the_worker(tmp_path):
    """A spawned process imports the starting script as its __main__ unless it is hidden: a script without an
    ``if __name__ == "__main__":`` guard would run again inside the worker (measured: the worker re-ran a whole
    verification script and never served). The pair hides it; the script runs once and the worker warms."""
    import subprocess
    import sys

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    mark = tmp_path / "mark.txt"
    script = tmp_path / "unguarded.py"
    script.write_text(f"ROOT = {root!r}\nMARK = {str(mark)!r}\n" + UNGUARDED, encoding="utf-8")
    r = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=300, cwd=str(tmp_path))
    assert "WARM True -" in r.stdout, r.stdout + r.stderr[-2000:]
    assert mark.read_text(encoding="ascii").count("ran") == 1


# ------------------------------------------------------------------------------------------ 6. before ready (R11)
def _workers_left():
    """R12: the pair's own registry (its workers are not on multiprocessing.active_children any more)."""
    return FP.live_workers()


def _baseline_after_one_generation():
    """Threads and handles after one clean generation (Linux keeps Python's one shared resource-tracker pipe)."""
    _warm()
    FP.shutdown()
    FP.set_enabled(True, check_pool=False)
    return _baseline()


def test_shutdown_before_ready_six_times_leaves_nothing(w11, pair_on):
    """Windows R10: +2 handles per worker shut down before it was ready (+12 after six). Each time here: a worker
    started, a W11 week played while it warms (serial, the same as OFF, not an error), the pair shut down before it
    is ready; threads, handles and worker processes back to the baseline."""
    FP.set_enabled(False)
    ref = _step_copy(w11).state.compute_state_hash()
    FP.set_enabled(True, check_pool=False)
    base = _baseline_after_one_generation()
    led = _Ledger(base)
    for i in range(6):
        s = FP.session()
        s.start_background()
        gen = s._gen
        before = dict(s.stats)
        c = _step_copy(w11)
        assert c.state.compute_state_hash() == ref
        was_ready = gen.ready
        FP.shutdown()
        _assert_reaped(gen)
        assert s.stats["failed_generations"] == before["failed_generations"]  # the warm-up is no failure
        assert s.stats["fallback_error"] == before["fallback_error"]
        if not was_ready:
            assert s.stats["not_ready"] >= before["not_ready"] + 1 and s.stats["used"] == before["used"]
        pid = gen.pid
        s = gen = c = None  # R13: this test's own references
        led.check(i)
        assert not _workers_left() and (pid < 0 or not FP.pid_alive(pid))
        FP.set_enabled(True, check_pool=False)
    led.finish()


def test_worker_death_before_ready_six_times_is_counted_once_and_leaves_nothing(w11, pair_on, monkeypatch):
    """A worker killed while it starts or warms: one death per worker (failed_generations, ended_death), no answer was
    asked so no fallback_error; the W11 week runs serially and equals OFF; nothing stays behind."""
    import random

    monkeypatch.setattr(FP, "MAX_FAILURES", 100)
    FP.set_enabled(False)
    ref = _step_copy(w11).state.compute_state_hash()
    FP.set_enabled(True, check_pool=False)
    base = _baseline_after_one_generation()
    led = _Ledger(base)
    rnd = random.Random(11)
    for i in range(6):
        s = FP.session()
        s.start_background()
        gen = s._gen
        t0 = time.time()
        while gen.pid < 0 and time.time() - t0 < 30:
            time.sleep(0.005)
        time.sleep(rnd.uniform(0.0, 0.3))
        if gen.ready:
            continue  # it became ready first: not this case (the kill-after-ready cases are above)
        before = dict(s.stats)
        os.kill(gen.pid, 9) if sys.platform != "win32" else gen.proc_kill()
        c = _step_copy(w11)  # the death is noticed on the way; the week runs here
        assert c.state.compute_state_hash() == ref
        t0 = time.time()
        while not gen.reaped and time.time() - t0 < 10:
            s.ready()
            time.sleep(0.02)
        _assert_reaped(gen)
        assert s.stats["failed_generations"] == before["failed_generations"] + 1, s.stats
        assert s.stats["ended_death"] == before["ended_death"] + 1, s.stats
        assert s.stats["fallback_error"] == before["fallback_error"] and s.stats["used"] == before["used"]
        FP.shutdown()  # also the replacement the week started meanwhile
        s = gen = c = None  # R13: this test's own references
        led.check(i)
        assert not _workers_left()
        FP.set_enabled(True, check_pool=False)
    led.finish()


def test_a_lost_answer_counts_once_whoever_notices_first(w11, pair_on):
    """Windows R10: the dead_worker case run alone failed: the sender thread noticed the death (broken pipe) before
    the simulation thread came to take the answer, and the fallback was not counted. Both orders count it once."""
    start = _start_of(w11)
    week = int(w11.state.current_week)
    for sender_first in (True, False):
        s = _warm()
        gen = s._gen
        before = dict(s.stats)
        tok = s.prepare(start, week)
        assert s.submit(tok, 104.0, None, None, 0.0, 0.0)
        gen.proc_kill()
        assert gen.proc_wait(5)
        if sender_first:
            t0 = time.time()
            while not gen.dead and time.time() - t0 < 10:  # the sender thread's broken pipe ends it
                time.sleep(0.01)
            assert gen.dead
        assert s.take(tok, 104.0, 0.05) is None
        s.finish(tok, False)
        assert s.stats["fallback_error"] == before["fallback_error"] + 1, (sender_first, s.stats)
        assert s.stats["failed_generations"] == before["failed_generations"] + 1, (sender_first, s.stats)
        _assert_reaped(gen)


def test_worker_pipe_ends_are_duplicated_into_the_worker_itself():
    """The worker's pipe ends are handed over by the starting process's duplicate_for_child (the worker's own copy,
    nothing kept here), not by the standard pickling that on Windows keeps a copy here until the worker takes it."""
    import multiprocessing as mp
    import pickle
    from multiprocessing import context

    r, w = mp.get_context("spawn").Pipe(duplex=False)
    seen = []

    class FakePopen:
        def duplicate_for_child(self, h):
            seen.append(h)
            return os.dup(h) if sys.platform != "win32" else h

    with pytest.raises(RuntimeError):
        pickle.dumps(FP._ChildEnd(r))  # only while a worker is being started
    context.set_spawning_popen(FakePopen())
    try:
        blob = pickle.dumps(FP._ChildEnd(r))
    finally:
        context.set_spawning_popen(None)
    assert seen == [r.fileno()]
    if sys.platform != "win32":
        r2 = pickle.loads(blob)
        w.send_bytes(b"ping")
        assert r2.readable and not r2.writable and r2.recv_bytes() == b"ping"
        r2.close()
    r.close()
    w.close()


def test_open_handle_count_is_measured_here():
    """A leak check needs a real count: -1 (not measurable) must fail it, never pass it."""
    n = FP.open_handles()
    assert n > 0, "open handle count unavailable: 미검증"


# ------------------------------------------------------------------------------------------ 7. ownership (R12)
def test_the_worker_process_is_owned_by_the_pair_alone(pair_on):
    """The worker is not on multiprocessing's list of children (any Process.start() or active_children() elsewhere
    would poll its handle from another thread, outside the pair's lock); the pair's own registry lists it until it is
    ended and closed. An unrelated process started meanwhile does not touch it."""
    import multiprocessing as mp

    s = _warm()
    gen = s._gen
    pid = s.pid()
    assert FP.live_workers() == [pid] and FP.pid_alive(pid)
    assert gen.proc not in mp.active_children()
    other = mp.get_context("spawn").Process(target=time.sleep, args=(0.1,))
    other.start()  # its start polls multiprocessing's children: not the worker
    other.join(30)
    other.close()
    assert gen.proc_state() == "running" and s.ready()
    FP.shutdown()
    _assert_reaped(gen)
    assert FP.live_workers() == [] and not FP.pid_alive(pid)


def test_waits_and_polls_never_meet_a_close(w11, pair_on, monkeypatch):
    """Windows R11: a wait on the worker in one thread while another closed its handle crashed once (0xc0000008).
    Six times: a ready worker, with three threads waiting on and polling it through the pair and one thread starting
    other processes and listing children (multiprocessing's own polling path), is killed while an answer is asked and
    ended by the pair: no thread sees any error, the generation is closed once, and nothing is left behind."""
    import multiprocessing as mp

    monkeypatch.setattr(FP, "MAX_FAILURES", 100)
    start = _start_of(w11)
    week = int(w11.state.current_week)
    base = _baseline_after_one_generation()
    led = _Ledger(base)
    errors: list = []
    for i in range(6):
        s = _warm()
        gen = s._gen
        stop = threading.Event()

        def poller(g=gen, st=stop):
            try:
                while not st.is_set():
                    g.proc_state()
                    g.proc_wait(0.01)
            except BaseException as exc:  # noqa: BLE001
                errors.append(repr(exc))

        def starter(st=stop):
            try:
                ctx = mp.get_context("spawn")
                while not st.is_set():
                    p = ctx.Process(target=time.sleep, args=(0.0,))
                    p.start()
                    mp.active_children()
                    p.join(30)
                    p.close()
            except BaseException as exc:  # noqa: BLE001
                errors.append(repr(exc))

        threads = [threading.Thread(target=poller) for _ in range(3)] + [threading.Thread(target=starter)]
        for t in threads:
            t.start()
        before = dict(s.stats)
        tok = s.prepare(start, week)
        assert s.submit(tok, 104.0, None, None, 0.0, 0.0)
        gen.proc_kill()
        assert s.take(tok, 104.0, 0.05) is None
        s.finish(tok, False)
        _assert_reaped(gen)
        stop.set()
        for t in threads:
            t.join(60)
            assert not t.is_alive()
        assert errors == [], errors
        assert s.stats["fallback_error"] == before["fallback_error"] + 1
        assert s.stats["failed_generations"] == before["failed_generations"] + 1
        assert s.stats["processes_not_ended"] == 0 and s.stats["threads_not_ended"] == 0
        FP.shutdown()
        s = gen = poller = starter = threads = stop = t = None  # R13: this test's own references
        led.check(i)
        FP.set_enabled(True, check_pool=False)
    led.finish()


def test_a_worker_started_after_its_generation_closed_is_closed_by_the_sender(pair_on, monkeypatch):
    """A shutdown that gives up waiting while the sender thread is still starting the process (here: the start held
    back past the joins): the sender thread, finding its generation closed, ends and closes the process it started
    itself. Exactly one of the two closes it; nothing stays."""
    monkeypatch.setattr(FP, "JOIN_S", 0.05)
    base = _baseline_after_one_generation()
    led = _Ledger(base)
    orig = FP._Pair._spawn
    held = threading.Event()

    def late_spawn(self, proc):
        held.wait(10)
        return orig(self, proc)

    monkeypatch.setattr(FP._Pair, "_spawn", late_spawn)
    s = FP.session()
    s.start_background()
    gen = s._gen
    FP.shutdown()  # gives up waiting for the sender thread: the process is not started yet
    assert gen.reaped and gen.proc is None
    held.set()
    gen.thread.join(60)
    assert not gen.thread.is_alive()
    assert gen.pid > 0 and gen.proc_state() == "closed" and not FP.pid_alive(gen.pid)
    assert s.stats["processes_not_ended"] == 0 and FP.live_workers() == []
    monkeypatch.setattr(FP._Pair, "_spawn", orig)
    s = gen = held = None  # R13: this test's own references (its Event is one Semaphore on Windows)
    led.check(0)


# ------------------------------------------------------------------------------------------ 8. reclamation (R13)
def test_a_sender_that_ended_its_own_generation_is_joined_at_the_next_use(pair_on, monkeypatch):
    """Windows R12 runs: +1 Semaphore while errors went on. A sender thread that ends its own generation (here its
    process fails to start) cannot join itself, and Python keeps an ended thread's lock until some other thread sees
    it end (or the next thread starts). The pair keeps such a thread on its list and joins it at the next use: then
    the lock is gone, nothing of the generation is left, and every kind of handle is exactly back."""
    base = _baseline_after_one_generation()
    led = _Ledger(base)
    for i in range(6):
        def no_start(self, proc):
            raise RuntimeError("test: the worker cannot start")

        monkeypatch.setattr(FP._Pair, "_spawn", no_start)
        s = FP.session()
        before = dict(s.stats)
        assert s.start_background()
        gen = s._gen
        t = gen.thread
        t0 = time.time()
        while not (gen.reaped and not t._tstate_lock.locked()) and time.time() - t0 < 10:  # ended (not observed)
            time.sleep(0.01)
        assert gen.dead and gen.reaped and s.stats["ended_death"] == before["ended_death"] + 1
        assert s.stats["failed_generations"] == before["failed_generations"] + 1
        assert "sender: RuntimeError" in s.stats["last_error"]
        assert t in FP._UNJOINED and FP.live_objects()["unjoined"] == 1  # nobody has joined it yet
        lock = t._tstate_lock
        if hasattr(threading, "_shutdown_locks"):  # CPython 3.12: the lock stays there until the thread is joined
            assert lock in threading._shutdown_locks
        monkeypatch.undo()
        FP.set_enabled(True, check_pool=False)
        assert not s.ready()  # the next use joins it
        assert t not in FP._UNJOINED and not t.is_alive() and t._tstate_lock is None
        if hasattr(threading, "_shutdown_locks"):
            assert lock not in threading._shutdown_locks
        assert s.stats["threads_not_ended"] == 0 and s.stats["processes_not_ended"] == 0
        FP.shutdown()
        s = gen = t = lock = None
        led.check(i)
        FP.set_enabled(True, check_pool=False)
    led.finish()


def _end_one_generation():
    s = FP.session()
    s.start_background()
    g = s._gen
    FP.shutdown()
    FP.set_enabled(True, check_pool=False)
    return g


def test_ended_generations_held_by_a_caller_keep_no_handle_and_go_when_let_go(pair_on):
    """Codex's Windows review of R12: 0 -> 1 -> 2 -> 1 -> 0 ended generations held by a tool gave Semaphore 53 -> 58
    -> 63 -> 58 -> 53. Three times here: while k are held, exactly k generation objects exist and the pair's own kinds
    of handle (pipes / File / Process) do not change at all; any other kind is exactly k times one generation's share
    (on Linux nothing: Python locks are no descriptors); with none held, every kind is exactly back and no pair
    object is left."""
    _end_one_generation()
    base = _baseline()
    share = None
    owned = set(FP.OWNED_KINDS)
    for cycle in range(3):
        held: list = []
        for step in ("+", "+", "-", "-"):
            if step == "+":
                held.append(_end_one_generation())
            else:
                held.pop()
            k = len(held)
            FP.reclaim(FP.JOIN_S)
            gc.collect()
            if share is None:
                x = _resources(base)
                t0 = time.time()
                while time.time() - t0 < 3:  # one generation's share: the same over two readings
                    time.sleep(0.1)
                    gc.collect()
                    y = _resources(base)
                    if y[1]["kinds"] == x[1]["kinds"]:
                        break
                    x = y
                share = {kk: x[1]["kinds"].get(kk, 0) - base[1]["kinds"].get(kk, 0) for kk in FP.EXACT_KINDS}
                share = {kk: v for kk, v in share.items() if v}
            want = {kk: base[1]["kinds"].get(kk, 0) + k * share.get(kk, 0) for kk in FP.EXACT_KINDS}

            def exact(c):
                return {kk: c["kinds"].get(kk, 0) for kk in FP.EXACT_KINDS}

            t0 = time.time()
            x = _resources(base)
            while exact(x[1]) != want and time.time() - t0 < 3:
                time.sleep(0.05)
                gc.collect()
                x = _resources(base)
            objs = FP.live_objects()
            assert not set(share) & owned, share  # a held ended generation keeps no pipe / File / Process
            assert exact(x[1]) == want, (cycle, k, x[1]["kinds"], want)
            # no other kind above the baseline (beyond the held generations' own share, which is in EXACT_KINDS)
            assert not [kk for kk, v in x[1]["kinds"].items() if kk not in FP.EXACT_KINDS and
                        v > base[1]["kinds"].get(kk, 0)], (cycle, k, x[1]["kinds"], base[1]["kinds"])
            assert x[1]["pipes"] == base[1]["pipes"] and x[0] == base[0], (cycle, k)
            assert objs["generations"] == k and objs["unjoined"] == 0 and objs["workers"] == 0, (cycle, k, objs)
            assert objs["threads"] == k  # the thread objects of the held generations only (all joined)
        assert not _no_objects_left(), _no_objects_left()
        x = _settle(base)  # none held: no handle opened meanwhile is still open (by identity), the same threads
        assert _same(x, base), (cycle, FP.census_gate(base[2], [x[1]]))
    if sys.platform != "win32":
        assert share == {}, share


# ------------------------------------------------------- 7. identity of handles (ETS-M45-R13-EXACT-HEAD-IDENTITY)
def test_a_handle_census_by_slot_number_alone_is_never_accepted():
    """A slot number, type and access (or descriptor number and target) is not an identity: the gate refuses such a
    census as 미검증 instead of judging it."""
    raw = FP.handle_census()
    assert raw is not None
    bad = FP.census_gate(raw, [FP.handle_census()])
    assert bad and "미검증" in bad[0], bad


def test_a_stable_fixed_baseline_passes_and_its_references_are_released():
    base = _baseline()
    for _ in range(3):
        time.sleep(0.2)
        gc.collect()
        x = _resources(base)
        assert _same(x, base), FP.census_gate(base[2], [x[1]])
    from game.economy import handle_identity as HI

    held = HI.held_references()
    assert held == len(base[2].refs) > 0, (held, len(base[2].refs))
    rel = base[2].close()
    assert rel["ok"] and rel["held"] == rel["released"] == held and not rel["left"], rel
    assert HI.held_references() == 0


def _same_slot_kinds():
    """(kind, open object A, open another object B of the same type with the same access, close) for this
    platform: Windows Semaphore and Event (the full five kinds are in ``m45_r12_isolated_stress.py --probe``), POSIX
    the same file opened again."""
    tmp = tempfile.mkdtemp(prefix="ets_m45_id_test_")
    path = os.path.join(tmp, "same.txt")
    with open(path, "w") as f:
        f.write("x")
    if sys.platform != "win32":
        return [("file", lambda: os.open(path, os.O_RDONLY), lambda: os.open(path, os.O_RDONLY), os.close)]
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateSemaphoreW.restype = wintypes.HANDLE
    k32.CreateSemaphoreW.argtypes = [ctypes.c_void_p, ctypes.c_long, ctypes.c_long, ctypes.c_wchar_p]
    k32.CreateEventW.restype = wintypes.HANDLE
    k32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, ctypes.c_wchar_p]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]

    def close(h):
        k32.CloseHandle(wintypes.HANDLE(h))

    sem = lambda: int(k32.CreateSemaphoreW(None, 0, 1, None))  # noqa: E731
    ev = lambda: int(k32.CreateEventW(None, True, False, None))  # noqa: E731
    return [("Semaphore", sem, sem, close), ("Event", ev, ev, close)]


def test_another_object_in_the_same_slot_fails_the_gate():
    """The independent Windows review's 5/5 miss: object A's handle is in the baseline, closed, and another object of
    the same type and access is opened into the very same slot (slot number, type and access unchanged). The gate
    must fail on it by kernel object, naming the slot."""
    for kind, make_a, make_b, close in _same_slot_kinds():
        for _attempt in range(10):
            ha = make_a()
            row = [r for r in FP.handle_census()["handles"] if r[0] == (f"0x{ha:x}" if sys.platform == "win32"
                                                                        else str(ha))]
            base = _baseline()
            close(ha)
            hb = make_b()
            if hb == ha:
                break
            close(hb)  # another thread took the freed slot first: not this case, again
        else:
            pytest.fail(f"{kind}: the same slot was not reproduced in 10 attempts")
        slot = f"0x{hb:x}" if sys.platform == "win32" else str(hb)
        after = [r for r in FP.handle_census()["handles"] if r[0] == slot]
        assert row == after, (row, after)  # what the old check took as identity: unchanged
        bad = FP.census_gate(base[2], [base[2].census()])
        assert any(f"new {kind} {slot} " in b and "same slot" in b for b in bad), (kind, bad)
        close(hb)


def test_a_baseline_problem_never_stops_the_run_being_judged_and_slot_only_kinds_are_exact():
    """A baseline problem (a handle that could not be referenced) is reported and the run is still judged (the
    first Windows run of this gate returned early on it and so judged nothing). A kind the system refuses to
    reference (Windows EtwRegistration) is held to its baseline by slot: one of its handles going fails."""
    tmp = tempfile.mkdtemp(prefix="ets_m45_id_test_")
    path = os.path.join(tmp, "same.txt")
    with open(path, "w") as f:
        f.write("x")
    fa = os.open(path, os.O_RDONLY) if sys.platform != "win32" else None
    if fa is None:
        pytest.skip("POSIX descriptors stand in for the Windows kinds here; Windows runs the real ones in --probe")
    base = _baseline()
    b = base[2]
    b.problems.append("simulated: no reference to one baseline handle: 미검증")
    os.close(fa)
    fb = os.open(path, os.O_RDONLY)
    assert fb == fa
    bad = FP.census_gate(b, [b.census()])
    assert any("simulated" in x for x in bad) and any(f"new file {fb} " in x for x in bad), bad
    os.close(fb)
    b.problems.clear()
    # a kind held by slot only: move one baseline handle from a reference to the slot-only set, then close it
    fc = os.open(path, os.O_RDONLY)
    base2 = _baseline()
    b2 = base2[2]
    k, d, ref = b2.refs.pop(fc)
    from game.economy import handle_identity as HI

    os.close(ref)
    with HI._REG_LOCK:
        HI._HELD.discard(ref)
    b2.slot_only[fc] = (k, d)
    assert not FP.census_gate(b2, [b2.census()])  # unchanged: passes
    os.close(fc)
    bad = FP.census_gate(b2, [b2.census()])
    assert any("held by slot" in x for x in bad), bad


class _FakeWindowsTable:
    """A Windows handle table in miniature for the identity checks (ETS-M45-ETW50-NARROW): slot -> [kind, access,
    kernel object]; ``refuse`` = {kind: DuplicateHandle error} for kinds whose reference the "system" refuses. It
    stands in for ``handle_identity._Win`` so the refusal paths are fixed on every platform; the real Windows calls
    run in the Windows workflow (identity step, ``--probe``)."""

    def __init__(self, rows: dict, refuse: dict) -> None:
        self.rows = {v: list(r) for v, r in rows.items()}
        self.refuse = dict(refuse)
        self.refs: dict = {}
        self.next_ref = 0x7F000000
        self.paths: dict = {}  # slot -> disk path, for the File rows that have one

    def table(self):
        return [(v, k, a) for v, (k, a, _o) in sorted(self.rows.items())]

    def reference(self, v):
        k, _a, o = self.rows[v]
        if k in self.refuse:
            return 0, self.refuse[k]
        self.next_ref += 4
        self.refs[self.next_ref] = o
        return self.next_ref, 0

    def same(self, ref, v):
        # as NtCompareObjects: any two handles, here a reference or a slot of the table
        def obj(h):
            return self.refs[h] if h in self.refs else (self.rows[h][2] if h in self.rows else None)

        a, b = obj(ref), obj(v)
        if a is None or b is None:
            return "closed"
        return "same" if a == b else "other"

    def release(self, ref):
        return 0 if self.refs.pop(ref, None) is not None else 6

    def describe(self, v, k):
        return "fake"

    def disk_path(self, v):
        return self.paths.get(v) if v in self.rows and self.rows[v][0] == "File" else None


_ETW = 0x804  # an EtwRegistration access value as listed on the Windows runner


@pytest.fixture
def fake_windows(monkeypatch):
    """handle_identity as on Windows, over a ``_FakeWindowsTable`` the test fills in (the real gate code runs)."""
    from game.economy import handle_identity as HI

    monkeypatch.setattr(HI, "WIN", True)
    monkeypatch.setattr(HI, "PAIR_KINDS", ("Semaphore", "Event", "File", "Process", "Thread"))
    monkeypatch.setattr(HI, "EXACT_KINDS", ("File", "Process", "Semaphore"))
    # the host's one-time resource is not what these tests are about: stubbed here, tested on its own below
    # (test_the_host_resource_is_prepared_once_before_any_baseline_and_verified)
    monkeypatch.setattr(HI, "prepare_host_once", lambda p=None: {"ok": True, "detail": "stubbed (fake table)"})

    def make(rows, refuse):
        t = _FakeWindowsTable(rows, refuse)
        monkeypatch.setattr(HI, "_platform", lambda: t)
        return t, HI.Baseline()

    return make


def test_only_the_measured_etw_refusal_is_held_by_slot():
    """ETS-M45-ETW50-NARROW: the one pair measured on Windows (EtwRegistration, DuplicateHandle error 50) is held by
    slot; the same error for a worker kind (Mutant, Semaphore, Event, File, Process, Thread), a host kind or an
    unknown kind, another error for EtwRegistration, or error 50 off Windows stays 미검증 (28823c4 sent every kind
    with error 50 to the slot-only set)."""
    from game.economy import handle_identity as HI

    assert HI.UNMEASURABLE_HOST_REFUSALS == (("EtwRegistration", 50),)
    assert HI.refusal_verdict("EtwRegistration", 50, True) == "slot_only"
    for kind in ("Mutant", "Semaphore", "Event", "File", "Process", "Thread", "Timer", "ALPC Port", "NewKind"):
        assert HI.refusal_verdict(kind, 50, True) == "unverified", kind
    for err in (5, 6, 87, -1):
        assert HI.refusal_verdict("EtwRegistration", err, True) == "unverified", err
    assert HI.refusal_verdict("EtwRegistration", 50, False) == "unverified"


def test_an_etw_refusal_is_recorded_apart_and_real_leaks_still_fail(fake_windows):
    """The ETW path (the system refuses a reference to EtwRegistration with error 50, as on Windows): the baseline is
    verified, the ETW handles are recorded apart by slot (never "same", never replaced or closed by the host) and
    any change of them fails; real leaks of the worker's kinds still fail beside them (a new Semaphore, another
    object in a Semaphore's slot), and a host kind's replacement is listed, not failed."""
    rows = {0x10: ("Semaphore", 0x1F0003, 1), 0x14: ("Event", 0x1F0003, 2), 0x18: ("EtwRegistration", _ETW, 3),
            0x1C: ("EtwRegistration", _ETW, 4), 0x20: ("Timer", 0x1F0003, 5)}
    t, b = fake_windows(rows, {"EtwRegistration": 50})
    from game.economy import handle_identity as HI

    with b:
        assert not b.problems, b.problems
        assert b.slot_only_kinds() == {"EtwRegistration": 2} and len(b.refs) == 3
        c = b.census()
        assert {r[0]: r[3] for r in c["handles"]} == {"0x10": "same", "0x14": "same", "0x18": "slot",
                                                      "0x1c": "slot", "0x20": "same"}
        assert c["slot_only"] == {"EtwRegistration": 2}
        assert not b.gate([c])  # stable fixed baseline: passes
        assert b.slot_only_changes(c) == {"kept": 2, "gone_or_changed": [], "new": []}
        # a real leak beside the ETW handles: a new Semaphore -> fails
        t.rows[0x24] = ["Semaphore", 0x1F0003, 9]
        bad = b.gate([b.census()])
        assert any("new Semaphore 0x24" in x for x in bad), bad
        del t.rows[0x24]
        # another object in a Semaphore's slot, same slot / type / access -> fails
        t.rows[0x10][2] = 99
        bad = b.gate([b.census()])
        assert any("new Semaphore 0x10" in x and "another object" in x for x in bad), bad
        t.rows[0x10][2] = 1
        assert not b.gate([b.census()])
        # an ETW registration gone -> fails, and is never called closed by the host
        del t.rows[0x18]
        c = b.census()
        bad = b.gate([c])
        assert any("held by slot" in x and "EtwRegistration 0x18" in x for x in bad), bad
        assert "EtwRegistration" not in b.host_closed(c)
        assert b.slot_only_changes(c)["gone_or_changed"] == ["EtwRegistration 0x18"]
        t.rows[0x18] = ["EtwRegistration", _ETW, 3]
        # a new ETW registration -> fails (no new handle of a kind held by slot), never listed as a host replacement
        t.rows[0x28] = ["EtwRegistration", _ETW, 7]
        c = b.census()
        bad = b.gate([c])
        assert any("held by slot" in x and "EtwRegistration 0x28" in x for x in bad), bad
        assert "EtwRegistration" not in b.host_replaced(c)
        del t.rows[0x28]
        # a host kind replaced in its slot by another object: listed (with *), not failed
        t.rows[0x20][2] = 55
        c = b.census()
        assert not b.gate([c]) and b.host_replaced(c) == {"Timer": ["0x20*"]}
    assert b.release_report["ok"] and b.release_report["held"] == 3 and not t.refs
    assert HI.held_references() == 0


@pytest.mark.parametrize("kind,err", [("Mutant", 50), ("Semaphore", 50), ("Process", 50), ("UnknownKind", 50),
                                      ("EtwRegistration", 5)])
def test_any_other_refusal_stays_unverified_and_fails(fake_windows, kind, err):
    """ETS-M45-ETW50-NARROW: the same error 50 for a worker kind (Mutant, Semaphore, Process) or an unknown kind, or
    another error for EtwRegistration: the baseline is unverified, the gate fails with 미검증 on an unchanged
    census, and nothing of it is held by slot; the run is still judged (a leak beside it is reported too)."""
    rows = {0x10: ("Semaphore", 0x1F0003, 1), 0x18: ("EtwRegistration", _ETW, 3), 0x30: (kind, 0x1F0001, 8)}
    refuse = {"EtwRegistration": 50} if kind != "EtwRegistration" else {}
    refuse[kind] = err
    t, b = fake_windows(rows, refuse)
    with b:
        assert any(f"{kind} 0x" in p and f"error {err}" in p and "미검증" in p for p in b.problems), b.problems
        if err == 50:
            assert any("not known to be refused" in p for p in b.problems), b.problems
        assert kind not in b.slot_only_kinds()
        bad = b.gate([b.census()])
        assert bad and all("미검증" in x for x in bad), bad
        t.rows[0x24] = ["Event", 0x1F0003, 9]
        bad = b.gate([b.census()])
        assert any("new Event 0x24" in x for x in bad) and any("미검증" in x for x in bad), bad


def test_a_wait_renewal_is_identified_by_kernel_object_never_by_slot(fake_windows):
    """ETS-M45-WAIT-IDENTITY, over a fake Windows table (the real gate, hold and pin code run): the review's case (a
    wait lock's slot the same before and after, an UNRELATED lock in it at the census moment) fails; so does an
    object swapped into the wait lock's slot inside the hold; an unrelated lock beside a live wait fails; a real
    renewal (another wait lock object in the slot, identified by object) passes; between two waits (the old one
    ended, none yet) passes with the Semaphore count exactly one lower; an unreadable wait lock is 미검증. Every pin
    and reference is released."""
    import queue
    import _thread

    from game.economy import handle_identity as HI

    rows = {0x10: ("Semaphore", 0x1F0003, 1), 0x18: ("Event", 0x1F0003, 2), 0x40: ("Semaphore", 0x1F0003, 100)}
    t, plain = fake_windows(rows, {})
    plain.close()
    q = queue.Queue()
    w1, w2 = _thread.allocate_lock(), _thread.allocate_lock()
    slots = {id(w1): "0x40", id(w2): "0x40"}

    def read(lock):
        return slots.get(id(lock))

    def waiting(*locks):
        q.not_empty._waiters.clear()
        q.not_empty._waiters.extend(locks)

    try:
        waiting(w1)
        with HI.baseline_with_waits([q], read) as b:
            assert not b.problems and b.wait_slots == {"0x40"}, (b.problems, b.wait_slots)
            # the review's case: W1 ended, an unrelated lock U in its slot at the census moment, no wait meanwhile
            waiting()
            t.rows[0x40] = ["Semaphore", 0x1F0003, 555]
            c, w = HI.measure_with_waits(b, [q], read)
            assert w == ({"0x40"}, set()), w
            bad = b.gate([c], waits=[w])
            assert any("new Semaphore 0x40" in x for x in bad), bad
            # (the slot readings alone, "0x40" before and after, would have passed it: why the entry is by object)
            assert not b.gate([c], waits=[({"0x40"}, {"0x40"})])
            # ... and with a live wait lock elsewhere: U still fails
            t.rows[0x44] = ["Semaphore", 0x1F0003, 200]
            slots[id(w2)] = "0x44"
            waiting(w2)
            c, w = HI.measure_with_waits(b, [q], read)
            assert w == ({"0x40"}, {"0x44"}), w
            bad = b.gate([c], waits=[w])
            assert any("new Semaphore 0x40" in x for x in bad) and not any("0x44" in x for x in bad), bad
            del t.rows[0x44]
            # the wait lock's slot taken by another object INSIDE the hold (the slot reading would say "same slot")
            slots[id(w2)] = "0x40"
            t.rows[0x40] = ["Semaphore", 0x1F0003, 200]  # W2, the live wait lock, in W1's old slot
            with HI.held_waits([q], read) as h:
                assert h.verified and len(h.pins) == 1
                t.rows[0x40] = ["Semaphore", 0x1F0003, 556]  # another object in the very same slot
                c = b.census(pin_kinds=("Semaphore",))
                pinned = c.pop("pinned")
                new_ok = {sl for sl, ref in pinned.items() if h.is_wait_lock(ref)}
                assert not b.release_pins(pinned)
            assert not h.release_errors and new_ok == set()
            bad = b.gate([c], waits=[({"0x40"}, new_ok)])
            assert any("new Semaphore 0x40" in x for x in bad), bad
            # a real renewal: W2 in the slot, identified by object -> passes
            t.rows[0x40] = ["Semaphore", 0x1F0003, 200]
            c, w = HI.measure_with_waits(b, [q], read)
            assert w == ({"0x40"}, {"0x40"}) and not b.gate([c], waits=[w]), (w, b.gate([c], waits=[w]))
            assert any("current wait lock" in r for r in b.renewed) and any("ended" in r for r in b.renewed)
            # an unrelated lock beside the live wait -> fails
            t.rows[0x48] = ["Semaphore", 0x1F0003, 300]
            c, w = HI.measure_with_waits(b, [q], read)
            bad = b.gate([c], waits=[w])
            assert any("new Semaphore 0x48" in x for x in bad), bad
            del t.rows[0x48]
            # between two waits: W1 ended, no wait lock yet -> exactly one Semaphore fewer, passes
            del t.rows[0x40]
            waiting()
            c, w = HI.measure_with_waits(b, [q], read)
            assert w == ({"0x40"}, set()) and not b.gate([c], waits=[w]), b.gate([c], waits=[w])
            # ... but a baseline Semaphore that was NOT a wait lock gone -> fails
            del t.rows[0x10]
            c, w = HI.measure_with_waits(b, [q], read)
            assert any("baseline Semaphore 0x10" in x for x in b.gate([c], waits=[w]))
            t.rows[0x10] = ["Semaphore", 0x1F0003, 1]
            # a wait lock that cannot be read -> not identified -> 미검증
            t.rows[0x40] = ["Semaphore", 0x1F0003, 201]
            slots.pop(id(w2))
            waiting(w2)
            c, w = HI.measure_with_waits(b, [q], read)
            assert w is None and any("미검증" in x for x in b.gate([c], waits=[w]))
        assert b.release_report["ok"]
    finally:
        q.not_empty._waiters.clear()
    assert not t.refs and HI.held_references() == 0


class _Injected(Exception):
    """The one error a test injects; the cleanup must let this very object propagate."""


def _mutex_free(q) -> bool:
    if q.mutex.acquire(blocking=False):
        q.mutex.release()
        return True
    return False


def test_a_failure_while_entering_held_waits_releases_every_mutex_and_pin(fake_windows, monkeypatch):
    """ETS-M45-NATIVE-EXCEPTION-CLEANUP, path 1 (Codex 3/3 on eb39c51: a failure while entering ``held_waits`` on
    the second queue left both queue mutexes locked and the first duplicated handle live). ``with`` never calls
    ``__exit__`` when ``__enter__`` raises, so the entry cleans up itself. Injected at each step on the second
    queue -- its mutex, the read of its wait lock, the reference to it -- and once more with the cleanup's own
    release also failing: every mutex free afterwards, no duplicate live, and the ORIGINAL error propagates (the
    very object; a cleanup failure is attached as a note, never in its place)."""
    import queue
    import _thread

    from game.economy import handle_identity as HI

    rows = {0x40: ("Semaphore", 0x1F0003, 100), 0x44: ("Semaphore", 0x1F0003, 200)}
    t, plain = fake_windows(rows, {})
    assert plain.close()["ok"]
    held0 = HI.held_references()
    q1, q2 = queue.Queue(), queue.Queue()
    w1, w2 = _thread.allocate_lock(), _thread.allocate_lock()
    q1.not_empty._waiters.append(w1)
    q2.not_empty._waiters.append(w2)
    slots = {id(w1): "0x40", id(w2): "0x44"}

    def clean(where):
        assert _mutex_free(q1) and _mutex_free(q2), f"{where}: a queue mutex left locked"
        assert t.refs == {}, f"{where}: duplicate(s) left live {t.refs}"
        assert HI.held_references() == held0, where

    try:
        # a. the read of the SECOND wait lock fails after the first one is pinned
        err = _Injected("read of the second wait lock")

        def read_a(lock):
            if lock is w2:
                raise err
            return slots[id(lock)]

        with pytest.raises(_Injected) as ei:
            with HI.held_waits([q1, q2], read_a):
                pytest.fail("entered")
        assert ei.value is err and not getattr(ei.value, "__notes__", None)
        clean("read")
        # b. the reference (DuplicateHandle) to the second wait lock fails
        err = _Injected("reference to the second wait lock")
        real_ref = t.reference

        def ref_b(v):
            if v == 0x44:
                raise err
            return real_ref(v)

        monkeypatch.setattr(t, "reference", ref_b)
        with pytest.raises(_Injected) as ei:
            with HI.held_waits([q1, q2], lambda lock: slots[id(lock)]):
                pytest.fail("entered")
        assert ei.value is err
        monkeypatch.setattr(t, "reference", real_ref)
        clean("reference")
        # c. taking the second queue's mutex fails (the first one is held by then)
        err = _Injected("second queue's mutex")
        real_mutex = q2.mutex

        class _Breaking:
            def acquire(self, *a, **k):
                assert not _mutex_free(q1)  # the first queue's mutex IS held at this moment
                raise err

            def release(self):
                raise AssertionError("released a mutex never taken")

        q2.mutex = _Breaking()
        with pytest.raises(_Injected) as ei:
            with HI.held_waits([q1, q2], lambda lock: slots[id(lock)]):
                pytest.fail("entered")
        assert ei.value is err
        q2.mutex = real_mutex
        clean("mutex")
        # d. as a, and the cleanup's own release of the first pin raises too: the original error still propagates,
        #    the cleanup failure rides on it as a note, the mutexes are still released
        err = _Injected("read of the second wait lock, cleanup failing")
        boom = RuntimeError("release refused")
        real_rel = t.release
        monkeypatch.setattr(t, "release", lambda ref: (_ for _ in ()).throw(boom))
        with pytest.raises(_Injected) as ei:
            with HI.held_waits([q1, q2], read_a):
                pytest.fail("entered")
        assert ei.value is err
        assert any("release refused" in n for n in ei.value.__notes__), ei.value.__notes__
        assert _mutex_free(q1) and _mutex_free(q2)
        monkeypatch.setattr(t, "release", real_rel)
        # the reference whose release raised is still counted as held (state unknown), never silently dropped
        assert HI.held_references() == held0 + 1
        stuck = sorted(t.refs)
        with HI._REG_LOCK:
            HI._HELD.difference_update(stuck)
        for r in stuck:
            assert t.release(r) == 0
        clean("cleanup failing")
        # an error inside the body: the original propagates and everything is released by ``__exit__``
        err = _Injected("in the body")
        with pytest.raises(_Injected) as ei:
            with HI.held_waits([q1, q2], lambda lock: slots[id(lock)]) as h:
                assert h.verified and len(h.pins) == 2
                raise err
        assert ei.value is err
        clean("body")
    finally:
        for m in (q1.mutex, q2.mutex):
            if hasattr(m, "locked") and m.locked():
                m.release()
    assert HI.held_references() == held0


def test_a_failure_comparing_in_measure_with_waits_releases_every_census_duplicate(fake_windows, monkeypatch):
    """ETS-M45-NATIVE-EXCEPTION-CLEANUP, path 2 (Codex 3/3 on eb39c51: a failure comparing a wait object with a
    measured object in ``measure_with_waits`` released the mutexes but left one census duplicate live). Injected in
    the comparison of ``measure_with_waits``, in the census's own comparison of a pinned object, and while a
    Baseline is being built: every census duplicate and pin is released, the mutex is free, the baseline's own
    references are untouched (or released, for the failed construction), and the original error propagates."""
    import queue
    import _thread

    from game.economy import handle_identity as HI

    rows = {0x10: ("Semaphore", 0x1F0003, 1), 0x40: ("Semaphore", 0x1F0003, 100)}
    t, plain = fake_windows(rows, {})
    assert plain.close()["ok"]
    held0 = HI.held_references()
    q = queue.Queue()
    w1 = _thread.allocate_lock()
    q.not_empty._waiters.append(w1)

    def read(lock):
        return {id(w1): "0x40"}.get(id(lock))

    with HI.baseline_with_waits([q], read) as b:
        assert not b.problems and b.wait_slots == {"0x40"}
        base_refs = dict(t.refs)
        assert len(base_refs) == 2 and HI.held_references() == held0 + 2
        # a renewal and an unrelated new Semaphore: two census duplicates to own
        t.rows[0x40] = ["Semaphore", 0x1F0003, 200]
        t.rows[0x48] = ["Semaphore", 0x1F0003, 300]
        # a. the comparison of a wait object with a measured object fails
        err = _Injected("comparing wait object and measured object")
        real_is = HI.held_waits.is_wait_lock
        calls = []

        def is_a(self, ref):
            calls.append(ref)
            if len(calls) == 2:  # the first comparison done, the second fails
                raise err
            return real_is(self, ref)

        monkeypatch.setattr(HI.held_waits, "is_wait_lock", is_a)
        with pytest.raises(_Injected) as ei:
            HI.measure_with_waits(b, [q], read)
        assert ei.value is err and not getattr(ei.value, "__notes__", None)
        monkeypatch.setattr(HI.held_waits, "is_wait_lock", real_is)
        assert len(calls) == 2
        assert _mutex_free(q)
        assert t.refs == base_refs, f"census duplicate(s) left live: {set(t.refs) - set(base_refs)}"
        assert HI.held_references() == held0 + 2
        # b. the census's own comparison of an object it just pinned fails (the slot-replaced branch)
        err = _Injected("comparing a pinned object in the census")
        real_same = t.same

        def same_b(ref, v):
            if v in t.refs and v not in base_refs:  # the second look: a census pin against the baseline's object
                raise err
            return real_same(ref, v)

        monkeypatch.setattr(t, "same", same_b)
        with pytest.raises(_Injected) as ei:
            HI.measure_with_waits(b, [q], read)
        assert ei.value is err
        monkeypatch.setattr(t, "same", real_same)
        assert _mutex_free(q) and t.refs == base_refs and HI.held_references() == held0 + 2
        # c. the release of a census duplicate itself fails after a comparison failure: the original error
        #    propagates with the release failure as a note, every other duplicate is still released
        err = _Injected("comparing, then a release failing")
        boom = RuntimeError("release refused")
        real_rel = t.release
        failed_once = []

        def rel_c(ref):
            if ref not in base_refs and not failed_once:
                failed_once.append(ref)
                raise boom
            return real_rel(ref)

        monkeypatch.setattr(HI.held_waits, "is_wait_lock", lambda self, ref: (_ for _ in ()).throw(err))
        monkeypatch.setattr(t, "release", rel_c)
        with pytest.raises(_Injected) as ei:
            HI.measure_with_waits(b, [q], read)
        assert ei.value is err and any("release refused" in n for n in ei.value.__notes__), ei.value
        monkeypatch.setattr(HI.held_waits, "is_wait_lock", real_is)
        monkeypatch.setattr(t, "release", real_rel)
        assert _mutex_free(q)
        assert set(t.refs) - set(base_refs) == set(failed_once)  # only the one whose release raised
        assert HI.held_references() == held0 + 3  # ... and it is still counted, never silently dropped
        with HI._REG_LOCK:
            HI._HELD.difference_update(failed_once)
        assert t.release(failed_once[0]) == 0
        # the measurement itself still works and still judges strictly after all this
        c, w = HI.measure_with_waits(b, [q], read)
        assert w == ({"0x40"}, {"0x40"}), w
        bad = b.gate([c], waits=[w])
        assert any("new Semaphore 0x48" in x for x in bad), bad
        assert t.refs == base_refs
    assert t.refs == {} and HI.held_references() == held0
    # d. a Baseline whose construction fails part-way releases every reference it took
    err = _Injected("comparison while the baseline is taken")
    monkeypatch.setattr(t, "same", lambda ref, v: (_ for _ in ()).throw(err))
    with pytest.raises(_Injected) as ei:
        HI.Baseline()
    assert ei.value is err
    assert t.refs == {} and HI.held_references() == held0


_MUI = "\\\\?\\C:\\Windows\\System32\\en-US\\kernel32.dll.mui"


def test_the_host_resource_is_prepared_once_before_any_baseline_and_verified(monkeypatch):
    """ETS-M45 (user-approved, report 22.12): before any baseline the checks call ``sys.getwindowsversion()`` once
    (its first call makes Windows open kernel32.dll.mui for the process's lifetime; multiprocessing's wait() calls it
    at a rare moment) and then VERIFY that file is open. Over a fake Windows table: prepared -> the baseline holds it
    and stays clean; called once per process only; any new handle afterwards, a second kernel32.dll.mui included,
    still fails (no allowance); not opened, a look-alike name, an error or no table -> 미검증, which fails every
    census, and is tried again by the next baseline; off Windows nothing is called."""
    from game.economy import handle_identity as HI

    monkeypatch.setattr(HI, "WIN", True)
    monkeypatch.setattr(HI, "PAIR_KINDS", ("Semaphore", "Event", "File", "Process", "Thread"))
    monkeypatch.setattr(HI, "EXACT_KINDS", ("File", "Process", "Semaphore"))
    monkeypatch.setattr(HI, "_HOST_ONCE", {})
    t = _FakeWindowsTable({0x10: ("Semaphore", 0x1F0003, 1), 0x20: ("File", 0x120089, 2)}, {})
    t.paths[0x20] = "\\\\?\\C:\\game\\data.json"
    monkeypatch.setattr(HI, "_platform", lambda: t)
    calls = []
    opens = {"row": (0x30, "File", 0x100001, 9, _MUI)}

    def getwindowsversion():
        calls.append(1)
        if len(calls) == 1 and opens["row"]:
            v, k, a, o, path = opens["row"]
            t.rows[v] = [k, a, o]
            t.paths[v] = path
        return (10, 0, 26100, 2, "")

    monkeypatch.setattr(sys, "getwindowsversion", getwindowsversion, raising=False)
    held0 = HI.held_references()
    # 1. not opened by the call -> 미검증 (a baseline problem: every census fails), nothing kept, tried again later
    opens["row"] = None
    with HI.Baseline() as b:
        assert not b.host_prepared["ok"] and "no kernel32.dll.mui open" in b.host_prepared["detail"], b.host_prepared
        assert any("not prepared" in x for x in b.problems), b.problems
        assert b.gate([b.census()]), "a baseline without the prepared host resource must fail"
    assert HI._HOST_ONCE == {} and len(calls) == 1
    # 2. a look-alike name does not count
    calls.clear()
    opens["row"] = (0x34, "File", 0x100001, 8, "\\\\?\\C:\\x\\notkernel32.dll.mui")
    with HI.Baseline() as b:
        assert not b.host_prepared["ok"] and any("not prepared" in x for x in b.problems)
    del t.rows[0x34]
    # 3. an error in the call, and no handle table -> 미검증
    monkeypatch.setattr(sys, "getwindowsversion", lambda: (_ for _ in ()).throw(OSError("refused")), raising=False)
    with HI.Baseline() as b:
        assert "OSError: refused" in b.host_prepared["detail"] and any("not prepared" in x for x in b.problems)
    monkeypatch.setattr(sys, "getwindowsversion", getwindowsversion, raising=False)
    calls.clear()
    real_table = t.table
    monkeypatch.setattr(t, "table", lambda: None)
    assert not HI.prepare_host_once(t)["ok"] and "table unavailable" in HI.prepare_host_once(t)["detail"]
    monkeypatch.setattr(t, "table", real_table)
    # 4. prepared: opened by the call, verified, held by the baseline like any handle; the census stays clean
    calls.clear()
    opens["row"] = (0x30, "File", 0x100001, 9, _MUI)
    with HI.Baseline() as b:
        assert b.host_prepared["ok"] and "0x30" in b.host_prepared["detail"], b.host_prepared
        assert not b.problems and 0x30 in b.refs, (b.problems, sorted(b.refs))
        assert not b.gate([b.census()])
        # 5. once per process: a second baseline does not call it again
        with HI.Baseline() as b2:
            assert b2.host_prepared["ok"] and not b2.problems and len(calls) == 1
        # 6. no allowance: a second kernel32.dll.mui handle (or any new File) after the baseline still fails
        t.rows[0x38] = ["File", 0x100001, 10]
        t.paths[0x38] = _MUI
        bad = b.gate([b.census()])
        assert any("new File 0x38" in x for x in bad), bad
        del t.rows[0x38]
        assert not b.gate([b.census()])
    assert HI.held_references() == held0 and t.refs == {}
    # 7. off Windows: nothing to prepare, nothing called
    monkeypatch.setattr(HI, "WIN", False)
    calls.clear()
    assert HI.prepare_host_once() == {"ok": True, "detail": "not Windows: nothing to prepare"} and not calls


def _process_record(pid: int, tids: list, nxt: int, name_at: int = 0, name_len: int = 0, thread_pid=None) -> bytes:
    """One SystemExtendedProcessInformation record in the 64-bit layout ``thread_origin`` reads (test data)."""
    import struct

    from game.economy import thread_origin as TO

    rec = bytearray(TO._P_SIZE + len(tids) * TO._T_SIZE)
    struct.pack_into("<II", rec, TO._P_NEXT, nxt, len(tids))
    struct.pack_into("<HH", rec, TO._P_NAME_LEN, name_len, name_len)
    struct.pack_into("<Q", rec, TO._P_NAME_BUF, name_at)
    struct.pack_into("<Q", rec, TO._P_PID, pid)
    struct.pack_into("<I", rec, TO._P_HANDLES, 200 + pid)
    for i, tid in enumerate(tids):
        t = TO._P_SIZE + i * TO._T_SIZE
        struct.pack_into("<Q", rec, t + TO._T_CREATE, 1000 + tid)
        struct.pack_into("<Q", rec, t + TO._T_START, 0x7FF0_0000 + tid)
        struct.pack_into("<QQ", rec, t + TO._T_PID, pid if thread_pid is None else thread_pid, tid)
        struct.pack_into("<II", rec, t + TO._T_STATE, 5, 15)
        struct.pack_into("<Q", rec, t + TO._T_WIN32_START, 0x7FF1_0000 + tid)
    return bytes(rec)


def test_the_thread_census_layout_is_checked_before_it_is_trusted():
    """R14 (report only): the thread census is read field by field from the 64-bit layout, and a record that does not
    hold together (a thread naming another process, a record running past the buffer or into the next) is refused
    with a reason, never read on."""
    from game.economy import thread_origin as TO

    base = 0x10_0000
    a = _process_record(4, [8, 12], nxt=0)  # length fixed below
    name = "python.exe".encode("utf-16-le")
    first_len = len(a)
    b = _process_record(36, [40], nxt=0)
    name_at = base + first_len + len(b)
    a = _process_record(4, [8, 12], nxt=first_len, name_at=name_at, name_len=len(name))
    buf = a + b + name
    procs, why = TO.parse_processes(buf, base)
    assert why == "" and sorted(procs) == [4, 36]
    assert procs[4]["name"] == "python.exe" and procs[4]["handles"] == 204 and procs[36]["name"] == ""
    assert [t["tid"] for t in procs[4]["threads"]] == [8, 12]
    t = procs[4]["threads"][1]
    assert (t["create"], t["start"], t["win32_start"], t["state"], t["wait"]) == (1012, 0x7FF0_000C, 0x7FF1_000C, 5, 15)
    assert "WrQueue 15" in TO.thread_text(t) and "waiting" in TO.thread_text(t)
    # a census start of 0 is not an address (Windows 11 build 26300 gave 0 for a thread whose handle gives its start)
    assert "start 미검증 (the census gives 0)" in TO.thread_text(dict(t, win32_start=0))
    assert TO.census_start_text(0) == "미검증 (the census gives 0)" and TO.census_start_text(None).startswith("미검증")
    # a thread record naming another process: the layout is not what was assumed
    bad = _process_record(4, [8], nxt=0, thread_pid=99)
    assert TO.parse_processes(bad, base) == (None, "process 4: thread record 0 names process 99 (layout not as "
                                                   "expected)")
    # thread records running past the buffer, or past the next record
    assert TO.parse_processes(a[:-8], base)[0] is None
    short = _process_record(4, [8, 12], nxt=TO._P_SIZE + TO._T_SIZE)  # next record starts inside the second thread
    assert "run past the record" in TO.parse_processes(short + b, base)[1]
    inside = _process_record(4, [], nxt=8)  # a next record inside this one (also no endless walk)
    assert "run past the record" in TO.parse_processes(inside + b, base)[1]
    assert "runs past the buffer" in TO.parse_processes(b"\0" * 16, base)[1]
    # new threads are (id, creation time): a reused id with another creation time is a new thread
    before = [{"tid": 8, "create": 1}, {"tid": 9, "create": 2}]
    after = [{"tid": 8, "create": 1}, {"tid": 9, "create": 5}, {"tid": 10, "create": 6}]
    assert TO.new_threads(before, after) == after[1:] and TO.new_threads(after, before) == [before[1]]
    assert TO.new_threads(None, after) == []


def test_a_creation_time_is_placed_between_the_marks_around_it():
    """R14 (report only): a creation time is placed after the last mark at or before it and before the first mark
    after it; outside the timeline it says so (no mark), never a nearest guess."""
    from game.economy import thread_origin as TO

    tl = [(100, "a", "MainThread"), (300, "c", "ets-m45-forecast-pair-1"), (200, "b", "MainThread")]
    p = TO.place(250, tl)
    assert (p["after_mark"], p["after_mark_thread"], p["before_mark"]) == ("b", "MainThread", "c")
    assert (p["ms_after_it"], p["ms_before_it"]) == (0.005, 0.005)
    assert (TO.place(200, tl)["after_mark"], TO.place(200, tl)["before_mark"]) == ("b", "c")  # at a mark: after it
    assert (TO.place(50, tl)["after_mark"], TO.place(50, tl)["before_mark"]) == (None, "a")
    assert (TO.place(400, tl)["after_mark"], TO.place(400, tl)["before_mark"]) == ("c", None)
    assert TO.place(None, tl) == {"placed": False, "why": "no creation time"}
    assert TO.place(5, []) == {"placed": False, "after_mark": None, "before_mark": None}
    t0 = TO.mark("test mark one")
    t1 = TO.mark("test mark two")
    assert t0 <= t1 and TO.place(t1)["after_mark"] == "test mark two"
    assert TO.ft_text(116444736000000000 + 15) == "1970-01-01T00:00:00.0000015Z"
    assert TO.ft_text(1012) == "1601-01-01T00:00:00.0001012Z"  # before 1970 too (Windows gmtime refused it)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows thread handles and start addresses")
def test_a_new_thread_handle_is_described_by_its_start_and_creation_time():
    """R14 positive control (Windows, report only): a thread started here at a known address (``kernel32`` Sleep)
    with its handle kept is, against an identity baseline, a new Thread handle described with its own thread id,
    this process, exactly that start address, a creation time between the marks around the start (within the
    measured system timer resolution, the clock a creation time is kept in), and its place on the timeline; it is
    in the thread census as a new thread. The handle is then closed and the thread waited for."""
    import ctypes
    from ctypes import wintypes as wt

    from game.economy import handle_identity as HI
    from game.economy import thread_origin as TO

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.GetModuleHandleW.argtypes = [wt.LPCWSTR]
    k.GetModuleHandleW.restype = wt.HMODULE
    k.GetProcAddress.argtypes = [wt.HMODULE, ctypes.c_char_p]
    k.GetProcAddress.restype = ctypes.c_void_p
    k.CreateThread.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p, wt.DWORD,
                               ctypes.POINTER(wt.DWORD)]
    k.CreateThread.restype = wt.HANDLE
    k.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    k.WaitForSingleObject.restype = wt.DWORD
    k.CloseHandle.argtypes = [wt.HANDLE]
    k.CloseHandle.restype = wt.BOOL
    sleep = k.GetProcAddress(k.GetModuleHandleW("kernel32"), b"Sleep")
    assert sleep
    threads0, why = TO.threads()
    assert threads0 is not None, why
    b = HI.Baseline()
    h = None
    try:
        assert not b.problems, b.problems
        tid = wt.DWORD()
        before = TO.mark("control: before CreateThread")
        h = k.CreateThread(None, 0, sleep, ctypes.c_void_p(3000), 0, ctypes.byref(tid))
        after = TO.mark("control: after CreateThread")
        assert h, ctypes.get_last_error()
        c = b.census()
        d = TO.thread_of_handle(int(h))
        res = TO.timer_resolution()
        assert res and res["current"] > 0, res
        assert (d["tid"], d["pid"], d["exit"]) == (tid.value, os.getpid(), "running"), d
        assert d["win32_start"] == sleep, (d["win32_start"], hex(sleep), d["start_from"])
        assert d["start_from"] == "the held handle", d  # R14: read from the handle held, not from the census
        assert TO.module_of(d["win32_start"]) == TO.module_of(sleep) and "+0x" in TO.module_of(sleep)
        assert before - res["current"] <= d["create"] <= after, (d["create"], before, after, res)
        new = [r for r in b.describe_new(c) if r[1] == "Thread"]
        assert len(new) == 1 and f"thread tid {tid.value} of this process" in new[0][3], new
        assert f"start {TO.module_of(sleep)} (from the held handle)" in new[0][3], new
        # the census start is reported beside it, never taken for it: the address or, when the census gives 0
        # (Windows 11 build 26300), 미검증 (report only, not asserted either way)
        assert "census start " in new[0][3], new
        now, why = TO.threads()
        assert [t["tid"] for t in TO.new_threads(threads0, now) if t["tid"] == tid.value] == [tid.value], why
        assert any(f"tid {tid.value} " in line for line in TO.origin_report(threads0)), TO.origin_report(threads0)
    finally:
        if h:
            k.WaitForSingleObject(h, 10000)
            k.CloseHandle(h)
        b.close()
    assert HI.held_references() == 0


def test_the_wait_identity_controls_on_a_real_waiting_thread():
    """The same controls on a real thread waiting on a queue of the check's own (``wait_identity_controls``): on
    Windows the unrelated lock in the old wait lock's slot and an extra lock fail, the real renewal passes (by
    object); elsewhere a lock owns no handle and only the machinery runs (no Semaphore, nothing to identify). The
    thread ends and every reference is released."""
    from game.economy import handle_identity as HI

    r = HI.wait_identity_controls()
    assert r["ok"], r
    assert r["thread_ended"] and r["release"]["ok"] and r["held_after"] == 0, r
    if sys.platform == "win32":
        assert r["build"][0] and r["verified"], r
        assert r["exact_case"], r  # the unrelated lock and the next wait lock both in the old wait lock's slot
        assert any("new Semaphore" in x for x in r["unrelated"]), r
        assert not r["renewal"] and r["renewed"], r
        assert any("new Semaphore" in x for x in r["extra"]), r


def test_a_kept_outbox_mutex_of_a_real_generation_fails_the_gate(pair_on):
    """The independent Windows review's 3/3 miss: a real generation's ``_Gen.outbox.mutex`` deliberately kept. On
    Windows (a Python lock is one Semaphore) the gate must fail while it is kept, and pass against the same fixed
    baseline once it is let go. On POSIX a lock holds no descriptor: the kept case cannot show there (the gate passes,
    and the let-go case is checked the same)."""
    _end_one_generation()
    for cycle in range(3):
        base = _baseline()
        g = _end_one_generation()
        m = g.outbox.mutex
        g = None
        kept = FP.census_gate(base[2], [FP.settled_census(base[2], 3.0)])
        if sys.platform == "win32":
            assert any("new Semaphore" in b for b in kept), (cycle, kept)
        else:
            assert not kept, (cycle, kept)
        m = None  # noqa: F841
        freed = FP.census_gate(base[2], [FP.settled_census(base[2], 5.0)])
        assert not freed, (cycle, freed)


def test_a_normal_call_on_a_warm_worker_leaves_nothing_behind(w11, pair_on):
    """Normal reuse: six calls in a row on one warm worker, every answer used; after each call the threads and every
    kind of handle are exactly as before the first call (with the worker still running), one generation and its one
    running sender thread exist; after shutdown nothing of the pair is left."""
    start = _start_of(w11)
    week = int(w11.state.current_week)
    b = R._project(start, week, 0.0)
    bf = R._week_fills(b[0], b[1])
    base = _baseline_after_one_generation()
    led = _Ledger(base)
    s = _warm()
    from game.economy import handle_identity as HI

    # with the worker running, before the first call; fixed. The sender renews its queue wait lock at every wait
    # (once a second): ETS-M45-WAIT-IDENTITY identifies it by kernel object while the queue's waits are held (never
    # by slot number, never counted away); not identified -> 미검증
    FP.reclaim(FP.JOIN_S)
    gc.collect()
    ident = HI.baseline_with_waits()
    _BASELINES.append(ident)
    assert not ident.problems, f"the sender's wait lock could not be identified: 미검증 {ident.problems}"
    warm = (threading.active_count(), ident.census0, ident)

    def warm_gate():
        c, w = HI.measure_with_waits(warm[2])
        return threading.active_count(), FP.census_gate(warm[2], [c], waits=[w])

    used0 = s.stats["used"]
    for i in range(6):
        q = float(40 + 13 * i)
        tok = s.prepare(start, week)
        assert tok >= 0 and s.submit(tok, q, None, bf, R.PROTECT_TOLERANCE, float(b[4]))
        got = s.take(tok, q, 1.0)
        s.finish(tok, False)
        assert got is not None and s.stats["used"] == used0 + i + 1
        got = None
        t0 = time.time()
        while True:
            FP.reclaim(0.0)
            gc.collect()
            threads, bad = warm_gate()
            if (threads == warm[0] and not bad) or time.time() - t0 > 5:
                break
            time.sleep(0.05)
        assert threads == warm[0] and not bad, (i, threads, warm[0], bad)
        objs = FP.live_objects()
        assert objs["generations"] == 1 and objs["unjoined"] == 1 and objs["processes"] == 1, (i, objs)
        assert objs["workers"] == 1 and objs["pipe_ends"] <= 4, (i, objs)
    assert s.stats["failed_generations"] == 0 and s.stats["spawned"] == 1
    FP.shutdown()
    s = None
    led.check("end")
    led.finish()


def test_a_late_answer_six_times_leaves_nothing_behind(w11, pair_on, monkeypatch):
    """The timeout path: a ready worker asked for a trial and given no time to answer (wait limit 0): the trial runs
    here (fallback_wait, one timeout), the generation is ended, and nothing of it is left, six times."""
    monkeypatch.setattr(FP, "MAX_FAILURES", 100)
    start = _start_of(w11)
    week = int(w11.state.current_week)
    b = R._project(start, week, 0.0)
    bf = R._week_fills(b[0], b[1])
    base = _baseline_after_one_generation()
    led = _Ledger(base)
    for i in range(6):
        s = _warm()
        gen = s._gen
        before = dict(s.stats)
        tok = s.prepare(start, week)
        assert s.submit(tok, 104.0, None, bf, R.PROTECT_TOLERANCE, float(b[4]))
        monkeypatch.setattr(FP, "MIN_WAIT_S", 0.0)
        monkeypatch.setattr(FP, "WAIT_FACTOR", 0.0)
        assert s.take(tok, 104.0, 0.0) is None
        monkeypatch.setattr(FP, "MIN_WAIT_S", 2.0)
        monkeypatch.setattr(FP, "WAIT_FACTOR", 3.0)
        s.finish(tok, False)
        _assert_reaped(gen)
        assert s.stats["fallback_wait"] == before["fallback_wait"] + 1
        assert s.stats["ended_timeout"] == before["ended_timeout"] + 1 and s.stats["used"] == before["used"]
        assert s.stats["threads_not_ended"] == 0 and s.stats["processes_not_ended"] == 0
        FP.shutdown()
        s = gen = None
        led.check(i)
        FP.set_enabled(True, check_pool=False)
    led.finish()
