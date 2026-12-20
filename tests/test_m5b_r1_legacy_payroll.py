"""ETS-M5B-R1-LEGACY-PAYROLL: an R1 (e06a61d) settlement save made right after a Shackleton withdrawal no longer pays the
leavers' jobs once it is opened.

R1 did not release the jobs of people leaving the site (R2's _board does). The departure runs at the end of the tick,
so an R1 save made right after it lists 0 residents and 1 job, and the next week paid 1.6150420059889559 (Windows
review). On load, only those jobs are released: the jobs of people who left Shackleton in the tick just before the
save, by the amount R2 would have released at that departure. The file is never written; saves written by this
candidate carry the leaver-jobs rule in their envelope and are never corrected.

The R1 saves in tests/fixtures/m5b_r1_legacy/ were made by tools/m5b_r1_legacy_saves.py on the R1 code (synthetic test
saves through the real code path; sha256 in r1_saves.json).
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from pathlib import Path

import msgpack
import numpy as np
import pytest
import zstandard as zstd

import game.core.engine  # noqa: F401  (engine before game.space)
from game.core.constants import PROF_MACHINIST
from game.core.engine import SimulationCore
from game.core.experiment_save import context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.core.state import SimState
from game.space import settlement as S
from test_m5b_first_settlement import _copy, _run_until, _send, _settled, _step, built  # noqa: F401

FIX = Path(__file__).resolve().parent / "fixtures" / "m5b_r1_legacy"
R1_PAID = 1.6150420059889559  # what R1 itself paid the week after r1_evac1_after_departure.sav (r1_saves.json)


@pytest.fixture(scope="module")
def ctx():
    core = SimulationCore.load_scenario("data/scenario_2035.json", seed=1000, m5b_settlement=True)
    core.set_player_country(0)
    return context_of(core)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _load(p, ctx, monkeypatch=None, correct=True):
    if not correct:
        monkeypatch.setattr(S, "release_r1_leaver_jobs", lambda state: [])
    try:
        return load_simulation(p, experiment=ctx)
    finally:
        if not correct:
            monkeypatch.undo()


def _site_b(st):
    return np.flatnonzero(st.bldg_region_id == S.site_region(st))


def _equal(a, b) -> bool:
    if isinstance(a, np.ndarray) or isinstance(b, np.ndarray):
        return isinstance(a, np.ndarray) and isinstance(b, np.ndarray) and a.shape == b.shape \
            and a.dtype == b.dtype and np.array_equal(a, b, equal_nan=a.dtype.kind == "f")
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_equal(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_equal(x, y) for x, y in zip(a, b))
    if dataclasses.is_dataclass(a) and dataclasses.is_dataclass(b):
        return _equal(dataclasses.asdict(a), dataclasses.asdict(b))
    try:
        return bool(a == b)
    except Exception:  # noqa: BLE001 (objects without a plain ==: the movement ledger)
        return _equal(vars(a), vars(b))


def _differing_fields(a: SimState, b: SimState) -> list[str]:
    return [f.name for f in dataclasses.fields(SimState) if not _equal(getattr(a, f.name), getattr(b, f.name))]


def _envelope(p: Path) -> dict:
    return msgpack.unpackb(zstd.ZstdDecompressor().decompress(p.read_bytes()), raw=False, strict_map_key=False)


def _write_envelope(env: dict, p: Path) -> Path:
    p.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(env, use_bin_type=True)))
    return p


def test_fixtures_are_the_r1_files():
    info = json.loads((FIX / "r1_saves.json").read_text())
    assert info["_made_by"]["code"] == "e06a61df3fb7209601c6d608d42a3c98e01d1a05"
    for name, row in info.items():
        if not name.startswith("_"):
            assert _sha(FIX / f"{name}.sav") == row["sha256"]
            assert S.LEAVER_JOBS_KEY not in _envelope(FIX / f"{name}.sav")  # (R1 never wrote the rule)
    assert info["r1_evac1_after_departure"]["r1_next_week_wages_paid"] == R1_PAID


def test_r1_evacuation_save_reproduces_then_releases_only_the_leavers_job(ctx, monkeypatch):
    p = FIX / "r1_evac1_after_departure.sav"
    sha0 = _sha(p)
    # the defect on this code path: 0 residents, 1 job, R1's wage paid again the next week
    raw = _load(p, ctx, monkeypatch, correct=False)
    st = raw.state
    b = _site_b(st)
    assert S.residents(st, S.site_region(st)) == 0 and int(st.bldg_employed_by_prof[b].sum()) == 1
    ret = [v for v in st.m5b_settlement["voyages"] if v["kind"] == S.RETURN]
    assert len(ret) == 1 and int(ret[0]["boarded_week"]) == int(st.current_week) - 1
    # the fix
    fixed = _load(p, ctx)
    fs = fixed.state
    assert int(fs.bldg_employed_by_prof[b].sum()) == 0 and float(fs.bldg_employment_ratio[b].max()) == 0.0
    assert len(fixed.load_warnings) == 1 and "일자리 1개를 비웠습니다" in fixed.load_warnings[0]
    # only the site's employment differs: no paid wage, ledger, money, stock, people, voyage or Earth row is touched
    assert sorted(_differing_fields(st, fs)) == ["bldg_employed_by_prof", "bldg_employment_ratio"]
    rows = np.flatnonzero((st.bldg_employed_by_prof != fs.bldg_employed_by_prof).any(axis=1)
                          | (st.bldg_employment_ratio != fs.bldg_employment_ratio))
    assert set(rows.tolist()) <= set(b.tolist()) and len(rows) == 1
    assert float(fs.total_system_money()) == float(st.total_system_money())
    # the next week
    raw.step_week()
    fixed.step_week()
    assert float(raw.state.bldg_wages_paid[b].sum()) == pytest.approx(R1_PAID, rel=1e-12, abs=0.0)
    assert float(fixed.state.bldg_wages_paid[b].sum()) == 0.0
    assert _sha(p) == sha0  # the original file is never written


def test_r1_partial_departure_releases_exactly_the_leavers_jobs(ctx, monkeypatch):
    p = FIX / "r1_partial_after_departure.sav"
    raw = _load(p, ctx, monkeypatch, correct=False)
    fixed = _load(p, ctx)
    b = _site_b(fixed.state)
    r = S.site_region(fixed.state)
    prof = int(next(v for v in fixed.state.m5b_settlement["voyages"] if v["kind"] == S.RETURN)["profession"])
    assert int(raw.state.bldg_employed_by_prof[b, prof].sum()) == 10
    assert int(fixed.state.bldg_employed_by_prof[b, prof].sum()) == 6 == S.residents(fixed.state, r)
    assert sorted(_differing_fields(raw.state, fixed.state)) == ["bldg_employed_by_prof", "bldg_employment_ratio"]
    rows = np.flatnonzero((raw.state.bldg_employed_by_prof != fixed.state.bldg_employed_by_prof).any(axis=1))
    assert set(rows.tolist()) <= set(b.tolist())  # Shackleton only (Earth and the other bodies unchanged)
    fixed.step_week()
    rate = float(fixed.state.bldg_wage_rate[b].max())
    assert 0.0 < float(fixed.state.bldg_wages_paid[b].sum()) <= 6 * rate + 1e-9


@pytest.mark.parametrize("name", ["r1_crewed", "r1_in_transit"])
def test_r1_crewed_and_in_transit_saves_are_unchanged(ctx, monkeypatch, name):
    p = FIX / f"{name}.sav"
    raw = _load(p, ctx, monkeypatch, correct=False)
    fixed = _load(p, ctx)
    assert _differing_fields(raw.state, fixed.state) == [] and fixed.load_warnings == []
    assert S.r1_leaver_jobs(fixed.state) == []


def test_corrected_r1_save_resaved_and_reopened_is_idempotent(ctx, tmp_path):
    p = FIX / "r1_evac1_after_departure.sav"
    first = _load(p, ctx)
    again = _load(p, ctx)  # the original opened twice: the same corrected state
    assert first.state.compute_state_hash() == again.state.compute_state_hash()
    q = save_simulation(first, tmp_path / "resaved.sav")
    assert _envelope(q)[S.LEAVER_JOBS_KEY] == S.LEAVER_JOBS_RULE
    reopened = _load(q, ctx)
    assert reopened.load_warnings == []  # never corrected again
    assert reopened.state.compute_state_hash() == first.state.compute_state_hash()
    q2 = save_simulation(reopened, tmp_path / "resaved2.sav")
    assert _load(q2, ctx).state.compute_state_hash() == first.state.compute_state_hash()
    for _ in range(4):
        first.step_week()
        reopened.step_week()
        assert first.state.compute_state_hash() == reopened.state.compute_state_hash()


def _evacuated_now(built):  # noqa: F811
    """The R1 review case on this code: 1 machinist landed and withdrawn; the core right after the departure tick."""
    core = _copy(built)
    _settled(core, 1, PROF_MACHINIST)
    _send(core, n=1, prof=PROF_MACHINIST, rid="w1", action="withdraw")
    _run_until(core, lambda c: c.state.m5b_settlement["voyages"][-1]["boarded_week"] >= 0)
    return core


def test_new_saves_carry_the_rule_and_reopen_as_the_continuous_run(built, ctx, tmp_path):  # noqa: F811
    for case in ("evacuated", "one_person"):
        if case == "evacuated":
            core = _evacuated_now(built)
            assert S.residents(core.state, S.site_region(core.state)) == 0
        else:
            core = _copy(built)
            _settled(core, 1, PROF_MACHINIST)
            assert S.residents(core.state, S.site_region(core.state)) == 1
        q = save_simulation(core, tmp_path / f"{case}.sav")
        assert _envelope(q)[S.LEAVER_JOBS_KEY] == S.LEAVER_JOBS_RULE
        back = _load(q, ctx)
        assert back.load_warnings == [] and back.state.compute_state_hash() == core.state.compute_state_hash()
        b = _site_b(core.state)
        for _ in range(3):
            _step(core)
            back.step_week()
            assert back.state.compute_state_hash() == core.state.compute_state_hash()
        expect = 0.0 if case == "evacuated" else float(core.state.bldg_wages_paid[b].sum())
        assert float(back.state.bldg_wages_paid[b].sum()) == expect
        if case == "one_person":
            assert expect > 0.0


def test_an_unmarked_new_style_save_after_a_departure_is_unchanged(built, ctx, tmp_path):  # noqa: F811
    """R2..R6 files carry no rule either: right after a departure the R2 rule already released the jobs, so nothing is
    left to release (the same state as continuing the game)."""
    core = _evacuated_now(built)
    q = save_simulation(core, tmp_path / "new.sav")
    env = _envelope(q)
    del env[S.LEAVER_JOBS_KEY]
    old_style = _write_envelope(env, tmp_path / "unmarked.sav")
    back = _load(old_style, ctx)
    assert back.load_warnings == [] and back.state.compute_state_hash() == core.state.compute_state_hash()


@pytest.mark.parametrize("bad", [3, "2", True, 2.0, None])
def test_an_unknown_rule_value_is_refused_as_damage(built, ctx, tmp_path, bad):  # noqa: F811
    core = _copy(built)
    env = _envelope(save_simulation(core, tmp_path / "good.sav"))
    env[S.LEAVER_JOBS_KEY] = bad
    with pytest.raises(SaveLoadError, match="일자리 규칙"):
        _load(_write_envelope(env, tmp_path / "bad.sav"), ctx)


def test_damaged_r1_files_are_refused_and_never_written(ctx, tmp_path):
    p = FIX / "r1_evac1_after_departure.sav"
    sha0 = _sha(p)
    cut = tmp_path / "truncated.sav"
    cut.write_bytes(p.read_bytes()[: len(p.read_bytes()) // 2])
    with pytest.raises(SaveLoadError):
        _load(cut, ctx)
    env = _envelope(p)
    env["state"]["m5b_settlement"]["voyages"][-1]["boarded_week"] = "16"  # a wrong type in the departure record
    with pytest.raises(SaveLoadError):
        _load(_write_envelope(env, tmp_path / "bad_voyage.sav"), ctx)
    assert _sha(p) == sha0


@pytest.mark.parametrize("scen", ["data/scenario_2035.json", "data/scenario_1957.json", "data/scenario_1836.json"])
def test_default_off_saves_have_no_settlement_key_and_load_unchanged(tmp_path, scen):
    core = SimulationCore.load_scenario(scen, seed=7)
    core.set_player_country(0)
    q = save_simulation(core, tmp_path / "off.sav")
    payload = _envelope(q)
    assert "m5b_settlement" not in payload and S.LEAVER_JOBS_KEY not in payload  # (OFF saves as before the merge)
    back = load_simulation(q)
    assert back.state.compute_state_hash() == core.state.compute_state_hash()


def _with_one_more_job(src: Path, dst: Path, ctx, monkeypatch) -> tuple[Path, int]:
    """The same R1 save with one more job of the site's settlers' profession than before (an excess the general weekly
    rules can leave, e.g. after a death: not a leaver's job)."""
    st = _load(src, ctx, monkeypatch, correct=False).state
    prof = int(st.m5b_settlement["voyages"][0]["profession"])
    b = next(int(x) for x in _site_b(st) if int(st.bldg_job_slots[x, prof]) > int(st.bldg_employed_by_prof[x, prof]))
    env = _envelope(src)
    a = env["state"]["bldg_employed_by_prof"]
    emp = np.frombuffer(a["data"], dtype=np.dtype(a["dtype"])).reshape(a["shape"]).copy()
    emp[b, prof] += 1
    a["data"] = emp.tobytes()
    return _write_envelope(env, dst), prof


def test_a_general_excess_without_a_leaver_is_not_touched(ctx, monkeypatch, tmp_path):
    p, prof = _with_one_more_job(FIX / "r1_crewed.sav", tmp_path / "crewed_plus1.sav", ctx, monkeypatch)
    raw = _load(p, ctx, monkeypatch, correct=False)
    fixed = _load(p, ctx)
    b = _site_b(fixed.state)
    assert int(fixed.state.bldg_employed_by_prof[b, prof].sum()) == 11  # 10 residents, 11 jobs: left as it is
    assert _differing_fields(raw.state, fixed.state) == [] and fixed.load_warnings == []


def test_with_a_general_excess_too_only_the_leavers_jobs_go(ctx, monkeypatch, tmp_path):
    p, prof = _with_one_more_job(FIX / "r1_partial_after_departure.sav", tmp_path / "partial_plus1.sav", ctx,
                                 monkeypatch)
    fixed = _load(p, ctx)
    b = _site_b(fixed.state)
    assert int(fixed.state.bldg_employed_by_prof[b, prof].sum()) == 7  # 11 jobs - the 4 leavers' = 6 residents + 1
    assert "일자리 4개를 비웠습니다" in fixed.load_warnings[0]


def test_an_older_departure_is_not_corrected(ctx, monkeypatch, tmp_path):
    """Two weeks after the departure R1 had paid those weeks and its stage 8 had already pruned the site (6 jobs, 6
    residents); an excess left then is not a leaver's that can be told apart, so it is never touched."""
    p = FIX / "r1_partial_two_weeks_later.sav"
    fixed = _load(p, ctx)
    b = _site_b(fixed.state)
    assert int(fixed.state.bldg_employed_by_prof[b].sum()) == 6 and fixed.load_warnings == []
    q, prof = _with_one_more_job(p, tmp_path / "later_plus1.sav", ctx, monkeypatch)
    raw = _load(q, ctx, monkeypatch, correct=False)
    fixed = _load(q, ctx)
    assert int(fixed.state.bldg_employed_by_prof[b, prof].sum()) == 7
    assert _differing_fields(raw.state, fixed.state) == [] and fixed.load_warnings == []
