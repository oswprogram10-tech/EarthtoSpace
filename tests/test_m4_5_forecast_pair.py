"""ETS-M45-R9-FORECAST-PAIR: the relief forecast pair (default OFF).

The Windows review's case: 1836, Prussia the player, every other country by the AI, relief order 3,000 / 1,000 for
Posen at W8, the W11 re-judgment (one base projection and five purchases under test, all failing: PROTECT_WAIT).

What is proved here, on real calls:
1. The first purchase under test depends on the base projection (its quantity and its real-surplus limits are
   computed from the base run): those two are never run side by side.
2. The first two purchases under test are fixed once the base run is done and neither reads the other: their inputs
   are known before the first runs, and they are the inputs the serial check uses.
3. The second process's answer is the serial result byte for byte, and a whole week ON is the same as OFF (state,
   relief record, save bytes); failures (not warm, a dead worker, a late answer, a stale answer) run the trial in the
   game process, as OFF.
4. Default OFF: nothing starts; a packaged build without freeze_support and a too large thread pool stay serial.
"""
from __future__ import annotations

import copy
import hashlib
import os
import tempfile
import time

import numpy as np
import pytest

from game.ai import evaluate_all_ai_countries
from game.core.commands import PlaceReliefOrderCommand
from game.core.engine import SimulationCore
from game.core.persistence import save_simulation
from game.economy import forecast_pair as FP
from game.economy import relief_pilot as R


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


def _warm(timeout: float = 120.0):
    """Start the worker on this process's session and wait until it reported warm (tests only)."""
    s = FP.session()
    assert s is not None
    if not s._warm:
        core = _game_to(1, order_week=0, qty=300.0, rate=300.0)
        tok = s.prepare(copy.deepcopy(core.state), int(core.state.current_week))
        assert tok >= 0
        t0 = time.time()
        while not s._warm and time.time() - t0 < timeout:
            s._drain()
            time.sleep(0.05)
        s.finish(tok, False)
    assert s._warm, s.stats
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


@pytest.mark.parametrize("failure", ["not_warm", "dead_worker", "late_answer"])
def test_failures_run_the_trial_here_and_change_nothing(w11, pair_on, monkeypatch, failure):
    FP.set_enabled(False)
    ref = _step_copy(w11)
    FP.set_enabled(True, check_pool=False)
    s = FP.session()
    if failure == "not_warm":
        s._ensure()
        s._warm = False
        monkeypatch.setattr(s, "_drain", lambda: None)  # it never reports warm in time
    else:
        s = _warm()
        if failure == "dead_worker":
            orig_submit = s.submit

            def submit_then_kill(*a, **k):
                ok = orig_submit(*a, **k)
                s._proc.kill()
                s._proc.join(5)
                return ok

            monkeypatch.setattr(s, "submit", submit_then_kill)
        else:
            monkeypatch.setattr(FP, "MIN_WAIT_S", 0.0)
            monkeypatch.setattr(FP, "WAIT_FACTOR", 0.0)
    before = dict(s.stats)
    got = _step_copy(w11)
    assert got.state.compute_state_hash() == ref.state.compute_state_hash()
    assert got.state.m45_relief == ref.state.m45_relief
    key = {"not_warm": "not_warm", "dead_worker": "fallback_error", "late_answer": "fallback_wait"}[failure]
    assert s.stats[key] == before[key] + 1, s.stats
    assert s.stats["used"] == before["used"]
    if failure != "not_warm":
        assert s._proc is None  # the failed worker is gone; a later use starts a fresh one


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
    p = s._proc
    assert p is not None and p.is_alive()
    FP.shutdown()
    p.join(5)
    assert not p.is_alive() and FP._SESSION is None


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


def test_the_worker_starts_at_the_week_start_of_the_order_and_serves_w11(pair_on):
    """The first full check after the order is W11 itself: the worker is started and warmed at the start of the week
    the order is open (W8), not at the first check, so W11 can use it (the real app measured: started at W11 it was
    not warm in time)."""
    core = _game_to(8)  # W0..W7 played; the AI orders of W8 queued
    s = FP._SESSION
    assert s is None or s.stats["spawned"] == 0
    st = core.state
    core.enqueue_commands([PlaceReliefOrderCommand(int(core.player_country_id),
                                                   list(st.region_idx_to_code).index(R.DISASTER_REGION_CODE),
                                                   3000.0, 1000.0)])
    core.step_week()  # W8: the order command is applied, the week starts with an open order
    s = FP._SESSION
    assert s is not None and s.stats["spawned"] == 1 and s._proc is not None and s._proc.is_alive()
    t0 = time.time()
    while not s._warm and time.time() - t0 < 120:
        s._drain()
        time.sleep(0.05)
    assert s._warm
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
s.warm_up(copy.deepcopy(core.state), 0)
t = time.time()
while not s._warm and time.time() - t < 120:
    s._drain(); time.sleep(0.05)
print("WORKER", s.pid(), s._warm, flush=True)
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
s.warm_up(copy.deepcopy(core.state), 0)
t = time.time()
while not s._warm and time.time() - t < 120:
    s._drain(); time.sleep(0.05)
print("WARM", s._warm, s.stats["last_error"] or "-", flush=True)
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
