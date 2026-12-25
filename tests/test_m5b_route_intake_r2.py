"""ETS-M5B-ROUTE-INTAKE-R2: rule B with less repeated work gives the answers of ``economy.inbound`` bit for bit."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import numpy as np
import pytest

from game.ai import evaluate_all_ai_countries
from game.core.constants import ESCROW_DELIVERED, ESCROW_EMPTY, ESCROW_IN_TRANSIT, STOCKPILE_COUNT
from game.core.engine import SimulationCore
from game.economy import inbound as I
from game.economy import inbound_fast as F

ROOT = Path(__file__).resolve().parents[1]


def _core(mode="B", scenario="scenario_2035", seed=1000):
    core = SimulationCore.load_scenario(ROOT / "data" / f"{scenario}.json", seed=seed, m5b_route_intake=mode)
    core.set_player_country(0)
    return core


def _run(core, weeks):
    for _ in range(weeks):
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(len(core.state.country_id)))))
        core.step_week()
        yield core.state


def _same(a, b):
    assert a.dtype == b.dtype and a.shape == b.shape and a.tobytes() == b.tobytes()


def _table(rng, n=60, legs=9, stores=4):
    """A made-up cargo table: finished, waiting, last-leg, overdue, repeated ids, blocked legs, loads larger than a leg."""
    transit = rng.integers(0, 12, legs).astype(np.int16)
    synodic = rng.choice([0, 1, 1, 4, 26, 60], legs).astype(np.int16)
    offset = rng.integers(0, 60, legs).astype(np.int16)
    cap = rng.choice([0.0, 40.0, 200.0, 1000.0], legs, p=[0.08, 0.3, 0.3, 0.32]).astype(np.float32)
    plen = rng.integers(1, 5, n).astype(np.int8)
    path = np.full((n, 6), -1, dtype=np.int32)
    for i in range(n):
        path[i, : plen[i]] = rng.integers(0, legs, plen[i])
    hop = np.array([rng.integers(0, p) for p in plen], dtype=np.int8)
    waiting = (rng.random(n) < 0.3).astype(np.int8)
    waiting[hop == 0] = 0
    ids = np.arange(1, n + 1, dtype=np.int64)
    ids[rng.integers(0, n)] = ids[0]
    return dict(status=rng.choice([ESCROW_IN_TRANSIT] * 6 + [ESCROW_DELIVERED, ESCROW_EMPTY], n).astype(np.int8), cargo_id=ids,
                good=rng.integers(40, 60, n).astype(np.int16), eta=(100 + rng.integers(-2, 25, n)).astype(np.int32),
                edge=path[np.arange(n), hop], qty=rng.choice([5.0, 30.0, 120.0, 900.0], n) * rng.random(n), path=path, plen=plen, hop=hop,
                waiting=waiting, transit=transit, synodic=synodic, offset=offset, cap_max=cap), rng.integers(0, stores, n).astype(np.int32)


def test_foresee_and_line_up_are_the_old_ones_for_made_up_tables():
    rng, last_leg = np.random.default_rng(7), 0
    for _ in range(400):
        t, dest = _table(rng)
        (land, booked), (land_f, booked_f) = I.foresee(100, *t.values()), F.foresee(100, *t.values())
        _same(land, land_f)
        _same(booked, booked_f)
        last_leg += int(((t["hop"] + 1 >= t["plen"]) & (land >= 0)).sum())
        lists = [(np.empty((4, STOCKPILE_COUNT), np.int64), np.empty(land.size, np.int64)) for _ in range(2)]
        I.line_up(land, dest, t["good"], *lists[0])
        F.line_up(land, dest, t["good"], *lists[1])
        # rows that are in no list may hold anything the old code left there: both write -1
        _same(lists[0][0], lists[1][0])
        _same(lists[0][1], lists[1][1])
    assert last_leg > 1000  # the short way was taken often


def test_what_fits_is_the_old_one_for_made_up_tables():
    rng, cut, crowded = np.random.default_rng(11), 0, 0
    for _ in range(400):
        t, dest = _table(rng)
        land, booked = I.foresee(100, *t.values())
        first, after = np.empty((4, STOCKPILE_COUNT), np.int64), np.empty(land.size, np.int64)
        I.line_up(land, dest, t["good"], first, after)
        plen = int(rng.integers(1, 4))
        hops = np.full(6, -1, np.int32)
        hops[:plen] = rng.choice(np.flatnonzero(t["cap_max"] > 0), plen)
        load, gid, r, cap = float(rng.uniform(1, 300)), int(rng.choice([47, 49, 51, 52])), int(rng.integers(0, 4)), 500.0
        a = (load, r, gid, 100, hops, plen, t["status"], t["cargo_id"], t["good"], t["eta"], t["edge"], t["qty"], t["path"], t["plen"],
             t["hop"], t["waiting"], dest, t["transit"], t["synodic"], t["offset"], t["cap_max"], booked, first, after, land,
             float(rng.uniform(0, cap)), cap, float(rng.uniform(0, 20)), float(rng.uniform(0, 10)), float(rng.uniform(0, 5)), 1.0, 20.0)
        x, y = I.what_fits(*a), F.what_fits(*a)
        assert x == y
        cut += int(0 < x < load)
        crowded += I._board(load, gid, 100, hops, plen, t["transit"], t["synodic"], t["offset"], t["cap_max"], booked, 0)[1]
    assert cut > 30 and crowded > 30


@pytest.mark.parametrize("scenario,weeks", [("scenario_2035", 160), ("scenario_1957", 80), ("scenario_1836", 40)])
def test_the_tables_of_every_week_are_the_old_ones(scenario, weeks):
    works = cargo = 0
    for k, st in enumerate(_run(_core(scenario=scenario), weeks)):
        if k % 4:
            continue
        old, new = I.look_ahead(st), F.look_ahead(st)
        assert old.on == new.on
        for name in ("land", "first", "after", "util", "other", "made", "site", "left", "lead", "booked"):
            _same(getattr(old, name), getattr(new, name))
        works, cargo = works + int((old.left > 0).any()), cargo + int((old.land >= 0).sum())
    assert cargo > 50 and (works > 0) == (scenario == "scenario_2035")  # only space building sites take goods out of a store


# scenario, seed, weeks -> sha256 over every weekly state hash, last hash, sha256 of the save: rule B in an untouched checkout of R1
# 7d65ac4 (Linux; tools/m5b_route_intake_r2_run.py does the same comparison between any two checkouts on any system)
R1_B = {
    ("scenario_1836", 42, 100): ("8501ea6e523f0670", "6c0ff3a30be1064b", "b91b72b41d08c8e6"),
    ("scenario_1957", 1000, 300): ("f823cc097c3bd176", "c6ecd136123743ad", "d96b7ac11fcea7a9"),
    ("scenario_2035", 777, 400): ("573a8dd3397a3191", "1cad3f897d0e744b", "116372be3ffe797e"),
}


@pytest.mark.skipif(sys.platform != "linux", reason="measured on Linux")
@pytest.mark.parametrize("case", sorted(R1_B), ids=lambda c: c[0])
def test_rule_b_is_the_game_of_r1_week_by_week(case, tmp_path):
    from game.core.persistence import save_simulation

    scenario, seed, weeks = case
    core, every = _core(scenario=scenario, seed=seed), hashlib.sha256()
    for st in _run(core, weeks):
        every.update(st.compute_state_hash().encode())
    save = hashlib.sha256(Path(save_simulation(core, tmp_path / "x.sgs")).read_bytes()).hexdigest()
    assert (every.hexdigest()[:16], st.compute_state_hash()[:16], save[:16]) == R1_B[case]
