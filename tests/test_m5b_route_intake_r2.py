"""ETS-M5B-ROUTE-INTAKE-R2: rule B with less repeated work gives the answers of ``economy.inbound`` bit for bit; P, the money
set aside for orders at the latest settled price, does only that. OFF = main and R1's own rules: tests/test_m5b_route_intake.py."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import numpy as np
import pytest

from game.ai import evaluate_all_ai_countries
from game.core import save_kind as K
from game.core.constants import ESCROW_DELIVERED, ESCROW_EMPTY, ESCROW_IN_TRANSIT, STOCKPILE_COUNT
from game.core.engine import SimulationCore
from game.core.experiment_save import context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.economy import inbound as I
from game.economy import inbound_fast as F
from game.economy import route_intake as R
from game.economy.orders import stage3_aggregate_orders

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
    scenario, seed, weeks = case
    core, every = _core(scenario=scenario, seed=seed), hashlib.sha256()
    for st in _run(core, weeks):
        every.update(st.compute_state_hash().encode())
    save = hashlib.sha256(Path(save_simulation(core, tmp_path / "x.sgs")).read_bytes()).hexdigest()
    assert (every.hexdigest()[:16], st.compute_state_hash()[:16], save[:16]) == R1_B[case]


# ------------------------------------------------------------------------------------------------ P: money set aside for orders
FUEL = 52


def _reactor(st):
    r = int(st.region_code_to_idx["earth_geo_station"])
    b = next(int(i) for i in np.flatnonzero(st.bldg_region_id == r) if FUEL in st.bldg_in_good_ids[i] and st.bldg_level[i] > 0)
    return b, int(np.flatnonzero(st.bldg_in_good_ids[b] == FUEL)[0]), int(st.region_market_id[r])


def _orders(mode, before_last, last, cash=1e9):
    """One stage 3 with the given fuel prices (all other prices the same): (ordered, set aside, cash left)."""
    st = _core(mode).state
    b, k, m = _reactor(st)
    st.market_prev_price[:], st.market_current_price[:] = 0.0, 0.0
    st.market_prev_price[m, FUEL], st.market_current_price[m, FUEL] = before_last, last
    st.bldg_cash_reserve[b], st.bldg_reserved_cash[b] = cash, 0.0
    stage3_aggregate_orders(st)
    return float(st.bldg_submitted_in_qty[b, k]), float(st.bldg_reserved_cash[b]), float(st.bldg_cash_reserve[b])


@pytest.mark.parametrize("mode", ["", "B", "P", "BP"])
def test_p_takes_the_latest_settled_price_and_nothing_else(mode):
    qty, aside, left = _orders(mode, 200.0, 1000.0)
    assert qty > 0 and aside == qty * (1000.0 if "P" in mode else 200.0) * 1.5 and left == 1e9 - aside
    # the other way round P sets LESS aside: it is not a rule that always gives more
    assert _orders(mode, 1000.0, 200.0)[1] == qty * (200.0 if "P" in mode else 1000.0) * 1.5


def test_p_keeps_the_limit_by_cash():
    full, _aside, _left = _orders("P", 200.0, 1000.0)
    wages = 1e9 - sum(_orders("P", 200.0, 0.0)[1:])
    assert wages == 0.0
    st = _core("P").state
    b, _k, _m = _reactor(st)
    pay = float(st.bldg_employed_by_prof[b].sum()) * float(st.bldg_wage_rate[b])
    qty, aside, left = _orders("P", 200.0, 1000.0, cash=pay + 500.0 * full)  # enough for half of it at the latest price
    assert qty == pytest.approx(full / 2) and aside == pytest.approx(500.0 * full) and left == pytest.approx(pay)


def test_p_knows_the_price_of_last_week_and_not_the_one_of_this_week(monkeypatch):
    """199 of 199 weeks in the normal game use the price of two weeks ago; with P it is the one of last week, never this week's."""
    import game.core.engine as E

    real, seen = E.stage3_aggregate_orders, []
    for mode, back in (("", 2), ("P", 1)):
        core, settled = _core(mode), []
        monkeypatch.setattr(E, "stage3_aggregate_orders", lambda st, *a, **k: (seen.append(R.reserve_price(st).copy()), real(st, *a, **k))[1])
        for st in _run(core, 12):
            settled.append(st.market_current_price.copy())
            if len(settled) > back:
                assert np.array_equal(seen[-1], settled[-1 - back]) and not np.array_equal(settled[-1], settled[-1 - back])
        monkeypatch.setattr(E, "stage3_aggregate_orders", real)


@pytest.mark.parametrize("mode", ["P", "BP"])
def test_p_keeps_goods_and_money_and_is_the_same_twice(mode):
    core = _core(mode, seed=777)
    st = core.state
    for _ in range(60):
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(len(st.country_id)))))
        start, money = st.snapshot_all_goods(), st.total_system_money()
        core.step_week()
        gap = np.abs(st.snapshot_all_goods() - start - st.tick_goods_produced + st.tick_goods_consumed + st.tick_goods_lost)
        assert (gap <= 1e-9 * np.maximum(1.0, np.abs(start))).all()
        assert st.total_system_money() == pytest.approx(money + st.tick_money_minted - st.tick_money_burned, rel=1e-12)
        assert st.region_stockpile.min() >= -1e-9 and st.bldg_cash_reserve.min() >= -1e-9 and st.country_treasury.min() >= -1e-9
    again = _core(mode, seed=777)
    for _ in _run(again, 60):
        pass
    assert again.get_state_hash() == core.get_state_hash()


# ------------------------------------------------------------------------------------------------ the switch and the saves of P
def test_p_is_never_on_by_itself_and_never_with_a(monkeypatch):
    monkeypatch.delenv(R.ENV_FLAG, raising=False)
    assert _core(None).state.m5b_route_intake == {}
    for word in ("AP", "ABP", "PB", "p"):
        with pytest.raises(R.RouteIntakeError):
            _core(word)
    for word in ("P", "BP"):
        monkeypatch.setenv(R.ENV_FLAG, word)
        assert R.mode_of(_core(None).state) == word
    assert "latest_price" not in _core("B").state.m5b_route_intake  # B's saves and hashes stay those of R1


@pytest.mark.parametrize("scenario,mode", [("scenario_2035", "P"), ("scenario_2035", "BP"), ("scenario_1957", "P"), ("scenario_1836", "BP")])
def test_a_saved_p_game_goes_on_as_if_never_saved(scenario, mode, tmp_path):
    core = _core(mode, scenario)
    for _ in _run(core, 12):
        pass
    p = save_simulation(core, tmp_path / "s.sgs")
    back = load_simulation(p, experiment=context_of(core))
    assert back.state.m5b_route_intake == core.state.m5b_route_intake and back.get_state_hash() == core.get_state_hash()
    for c in (core, back):
        for _ in _run(c, 12):
            pass
    assert back.get_state_hash() == core.get_state_hash()


def test_no_other_session_opens_or_overwrites_a_p_save(tmp_path):
    games = {m: _core(m) for m in ("", "A", "B", "AB", "P", "BP")}
    kinds = {m: K.kind_of(c) for m, c in games.items()}
    paths = {m: save_simulation(c, tmp_path / f"{m or 'normal'}.sgs") for m, c in games.items()}
    before = {m: p.read_bytes() for m, p in paths.items()}
    assert len({k.file_suffix for k in kinds.values()}) == 6
    for a in games:
        assert K.look(paths[a]).kind == kinds[a]
        for b in games:
            assert (K.overwrite_refusal(paths[b], kinds[a]) == "") == (a == b), (a, b)
            if a != b and b:
                with pytest.raises(SaveLoadError):
                    load_simulation(paths[b], experiment=context_of(games[a]))
    assert before == {m: p.read_bytes() for m, p in paths.items()}


@pytest.mark.parametrize("change", [{"latest_price": False}, {"latest_price": 1}, {"prestock": True}, {"more": True}])
def test_a_damaged_p_block_is_refused(change):
    st = _core("P").state
    raw = dict(st.m5b_route_intake) | change
    with pytest.raises(R.RouteIntakeError):
        R.decode(raw, st)
