"""ETS-M5B-R1-LEGACY-PAYROLL-R2: the normal load never corrects a settlement save; only the explicit R1 tool converts,
and only a file whose exact bytes are a controlled R1 reproduction.

R1 (e06a61d) did not release the jobs of people leaving Shackleton; an R1 save made right after a withdrawal departure
lists 0 residents and 1 job, and the next week pays 1.6150420059889559. Under R2..R6 the same job-versus-resident shape
also comes up with no R1 involved (Windows review counterexample, made again here: seed 42, USA, AI on, a natural death
leaves 20 engineers holding 21 jobs, 1 withdraws -> 19 / 20, next week $2401.109079). The first candidate's automatic
load step cut that to 19 / 19 ($2394.179101); it is gone.

Fixtures (tests/fixtures/m5b_r1_legacy/): r1_*.sav made by tools/m5b_r1_legacy_saves.py on the R1 code (sha256 in
r1_saves.json); r6_us42_death_then_return.sav made by tools/m5b_r1_counterexample_save.py on R6 5d7ff95.
"""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import importlib.util
import inspect
import json
from pathlib import Path

import msgpack
import numpy as np
import pytest
import zstandard as zstd

import game.core.engine  # noqa: F401  (engine before game.space)
from game.ai import evaluate_all_ai_countries
from game.core import persistence
from game.core.constants import LOCAL_ELECTRICITY, LOCAL_GOOD_OFFSET, PROF_ENGINEER, PROF_MACHINIST
from game.core.engine import SimulationCore
from game.core.experiment_save import context_of
from game.core.persistence import load_simulation, save_simulation
from game.core.state import SimState
from game.space import settlement as S
from game.space import settlement_r1_convert as C
from test_m5b_first_settlement import _copy, _run_until, _send, _settled, _step, built  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
FIX = Path(__file__).resolve().parent / "fixtures" / "m5b_r1_legacy"
R1_PAID = 1.6150420059889559  # what R1 itself paid the week after r1_evac1_after_departure.sav (r1_saves.json)
CE = json.loads((FIX / "r6_us42_death_then_return.json").read_text())
CE_PAID = 2401.1090785957244  # the Windows review's W126 pay, R2/R6/before the first candidate (continuous run)
CE_OLD_AUTO_PAID = 2394.179101  # ... what the first candidate's automatic load step made of it (Windows review)
R1_NAMES = ["r1_evac1_after_departure", "r1_partial_after_departure", "r1_crewed", "r1_in_transit",
            "r1_partial_two_weeks_later"]


@pytest.fixture(scope="module")
def ctx():
    core = SimulationCore.load_scenario("data/scenario_2035.json", seed=1000, m5b_settlement=True)
    core.set_player_country(0)
    return context_of(core)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _site_b(st):
    return np.flatnonzero(st.bldg_region_id == S.site_region(st))


def _have(st, prof):
    r = S.site_region(st)
    return int(st.pop_size[(st.pop_region_id == r) & (st.pop_profession == prof)].sum())


def _held(st, prof):
    return int(st.bldg_employed_by_prof[_site_b(st), prof].sum())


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


def _ai_step(core):
    """One week as the window's worker runs it: every country but the player's played by the AI, then the tick."""
    ids = [c for c in range(int(core.state.country_id.shape[0])) if c != int(core.player_country_id)]
    cmds = evaluate_all_ai_countries(core.create_snapshot(), ids)
    if cmds:
        core.enqueue_commands(cmds)
    core.step_week()


def _refused(src, dst, ctx, match, apply=True):
    before = _sha(src) if Path(src).is_file() else None
    existed = Path(dst).exists()
    with pytest.raises(C.ConvertRefused, match=match):
        C.convert(src, dst, ctx, apply=apply)
    assert Path(dst).exists() == existed  # nothing written
    if before is not None:
        assert _sha(src) == before  # the input is never written


# ------------------------------------------------------------------------------------------------ the normal load


def test_fixtures_and_allowlist_are_the_controlled_r1_files():
    info = json.loads((FIX / "r1_saves.json").read_text())
    assert info["_made_by"]["code"] == C.R1_COMMIT == "e06a61df3fb7209601c6d608d42a3c98e01d1a05"
    assert sorted(C.R1_ALLOWLIST) == sorted(info[n]["sha256"] for n in R1_NAMES)
    for n in R1_NAMES:
        assert _sha(FIX / f"{n}.sav") == info[n]["sha256"]
        e = C.R1_ALLOWLIST[info[n]["sha256"]]
        assert e["name"] == f"{n}.sav" and e["commit"] == C.R1_COMMIT and e["week"] == info[n]["week"]
    assert info["r1_evac1_after_departure"]["r1_next_week_wages_paid"] == R1_PAID
    assert _sha(FIX / "r6_us42_death_then_return.sav") == CE["sha256"]
    assert CE["_made_by"]["code"] == "5d7ff9565ce5d1ba7f260fa64631020e6540ef46"
    assert CE["_made_by"]["seed"] == 42 and CE["_made_by"]["player"] == "USA" and CE["_made_by"]["ai"] is True
    assert CE["next_week_site_wages_paid"] == CE_PAID
    assert CE["sha256"] not in C.R1_ALLOWLIST


def test_the_normal_load_has_no_correction_hook():
    src = inspect.getsource(persistence)
    assert "settlement_r1_convert" not in src and "r1_leaver" not in src and "leaver_jobs" not in src
    assert "leaver_jobs" not in inspect.getsource(S)  # no envelope marker: the save format is as before


def _hash_with_the_old_power_row(st, facilities) -> str:
    """The state hash as the code that pinned it wrote the electricity row: residents' demand only (POWER-SHOWN)."""
    st, gid = copy.deepcopy(st), LOCAL_GOOD_OFFSET + LOCAL_ELECTRICITY
    for r in range(st.region_id.shape[0]):
        home = 0.0
        for q in st.pop_order_good_qty[(st.pop_region_id == r) & (st.pop_size > 0), gid]:  # summed in the game's order
            home += float(q)
        if home > 0.0:
            row = st.region_local_goods[r, LOCAL_ELECTRICITY]
            assert row[1] == facilities[r] + home
            assert row[3] == (max(0.0, (row[1] - row[0]) / row[1]) if row[0] > 0.0 else 1.0)
            row[1], row[3] = home, max(0.0, (home - row[0]) / home) if row[0] > 0.0 else 1.0
    return st.compute_state_hash()


def test_windows_counterexample_loads_unchanged_and_pays_the_continuous_week(ctx, tmp_path, monkeypatch):
    p = FIX / "r6_us42_death_then_return.sav"
    sha0 = _sha(p)
    core = load_simulation(p, experiment=ctx)
    st = core.state
    assert int(st.current_week) == CE["week"] == 125 and core.load_warnings == []
    assert (_have(st, PROF_ENGINEER), _held(st, PROF_ENGINEER)) == (19, 20)  # the R2/R6 state, kept
    assert core.get_state_hash() == CE["state_hash"]
    ret = [v for v in st.m5b_settlement["voyages"] if v["kind"] == S.RETURN]
    assert len(ret) == 1 and int(ret[0]["boarded_week"]) == 124 and int(ret[0]["n"]) == 1
    # why no automatic rule can be used: the R1 arithmetic would cut the general surplus here (19 / 19)
    assert C.r1_leaver_jobs(st) == [{"profession": PROF_ENGINEER, "left": 1, "excess": 1, "cut": 1}]
    old = SimulationCore(copy.deepcopy(st))
    old.set_player_country(int(core.player_country_id))
    S._release_jobs(old.state, S.site_region(old.state), PROF_ENGINEER, 1)  # (the first candidate's load step)
    # the next week, as the window plays it
    stage2 = game.core.engine.stage2_tiered_infrastructure
    demands = []

    def capture(st, *args, **kwargs):
        result = stage2(st, *args, **kwargs)
        demands.append(st.region_local_goods[:, LOCAL_ELECTRICITY, 1].copy())
        return result

    with monkeypatch.context() as patch:
        patch.setattr(game.core.engine, "stage2_tiered_infrastructure", capture)
        _ai_step(core)
        _ai_step(old)
    assert len(demands) == 2
    b = _site_b(st)
    assert int(core.state.current_week) == 126
    assert float(core.state.bldg_wages_paid[b].sum()) == CE_PAID
    assert float(core.state.country_treasury[0]) == CE["next_week_treasury_usa"]
    # the pinned hash still holds for everything but the two power cells that now include the facilities' demand
    assert _hash_with_the_old_power_row(core.state, demands[0]) == CE["next_week_state_hash"]
    assert float(old.state.bldg_wages_paid[b].sum()) == pytest.approx(CE_OLD_AUTO_PAID, abs=5e-7)
    assert _hash_with_the_old_power_row(old.state, demands[1]) != CE["next_week_state_hash"]
    # and the explicit tool refuses it: no R1 provenance (preview and apply)
    _refused(p, tmp_path / "out.sav", ctx, "R1 출처를 확인할 수 없는", apply=False)
    _refused(p, tmp_path / "out.sav", ctx, "R1 출처를 확인할 수 없는")
    assert _sha(p) == sha0


def test_the_normal_load_keeps_an_r1_save_as_saved(ctx):
    """The defect stays visible on a plain load (no silent correction): R1's wage is paid again the next week."""
    p = FIX / "r1_evac1_after_departure.sav"
    core = load_simulation(p, experiment=ctx)
    st = core.state
    assert S.residents(st, S.site_region(st)) == 0 and _held(st, PROF_MACHINIST) == 1 and core.load_warnings == []
    core.step_week()
    assert float(core.state.bldg_wages_paid[_site_b(st)].sum()) == pytest.approx(R1_PAID, rel=1e-12, abs=0.0)


def _evacuated_now(built):  # noqa: F811
    """1 machinist landed and withdrawn on this code; the core right after the departure tick."""
    core = _copy(built)
    _settled(core, 1, PROF_MACHINIST)
    _send(core, n=1, prof=PROF_MACHINIST, rid="w1", action="withdraw")
    _run_until(core, lambda c: c.state.m5b_settlement["voyages"][-1]["boarded_week"] >= 0)
    return core


def test_new_saves_zero_and_one_person_reopen_as_the_continuous_run_and_are_refused(built, ctx, tmp_path):  # noqa: F811
    for case in ("evacuated", "one_person"):
        if case == "evacuated":
            core = _evacuated_now(built)
            assert S.residents(core.state, S.site_region(core.state)) == 0
        else:
            core = _copy(built)
            _settled(core, 1, PROF_MACHINIST)
            assert S.residents(core.state, S.site_region(core.state)) == 1
        q = save_simulation(core, tmp_path / f"{case}.sav")
        back = load_simulation(q, experiment=ctx)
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
        _refused(q, tmp_path / f"{case}_out.sav", ctx, "R1 출처를 확인할 수 없는")


@pytest.mark.parametrize("scen", ["data/scenario_2035.json", "data/scenario_1957.json", "data/scenario_1836.json"])
def test_default_off_saves_load_unchanged_and_are_refused(ctx, tmp_path, scen):
    core = SimulationCore.load_scenario(scen, seed=7)
    core.set_player_country(0)
    q = save_simulation(core, tmp_path / "off.sav")
    assert "m5b_settlement" not in _envelope(q)
    back = load_simulation(q)
    assert back.state.compute_state_hash() == core.state.compute_state_hash() and back.load_warnings == []
    _refused(q, tmp_path / "off_out.sav", ctx, "R1 출처를 확인할 수 없는")


# --------------------------------------------------------------------------------------------- the explicit tool


def test_explicit_conversion_of_the_r1_evacuation_save(ctx, tmp_path):
    p = FIX / "r1_evac1_after_departure.sav"
    sha0 = _sha(p)
    out = tmp_path / "evac1_converted.sav"
    plan = C.convert(p, out, ctx)  # preview (the default): shows the change, writes nothing
    assert not out.exists() and plan.changes == 1 and plan.written is None
    assert plan.rows == [{"profession": PROF_MACHINIST, "left": 1, "excess": 1, "cut": 1}]
    rep = C.convert(p, out, ctx, apply=True)
    assert rep.changes == 1 and rep.rows[0]["released"] == 1 and rep.written == str(out)
    assert _sha(out) == rep.written_sha256 and C.CONVERTED[rep.written_sha256] == sha0 and _sha(p) == sha0
    orig = load_simulation(p, experiment=ctx)
    conv = load_simulation(out, experiment=ctx)
    a, c = orig.state, conv.state
    b = _site_b(a)
    assert _held(c, PROF_MACHINIST) == 0 and float(c.bldg_employment_ratio[b].max()) == 0.0
    # only the site's employment differs: paid wages, ledgers, treasury, cash, stock, people, voyages kept
    assert sorted(_differing_fields(a, c)) == ["bldg_employed_by_prof", "bldg_employment_ratio"]
    rows = np.flatnonzero((a.bldg_employed_by_prof != c.bldg_employed_by_prof).any(axis=1)
                          | (a.bldg_employment_ratio != c.bldg_employment_ratio))
    assert set(rows.tolist()) <= set(b.tolist()) and len(rows) == 1
    assert np.array_equal(a.bldg_wages_paid, c.bldg_wages_paid) and np.array_equal(a.country_treasury, c.country_treasury)
    assert float(c.total_system_money()) == float(a.total_system_money())
    orig.step_week()
    conv.step_week()
    assert float(orig.state.bldg_wages_paid[b].sum()) == pytest.approx(R1_PAID, rel=1e-12, abs=0.0)
    assert float(conv.state.bldg_wages_paid[b].sum()) == 0.0  # $1.615042 -> $0, only for the converted R1 file


def test_explicit_conversion_of_the_r1_partial_withdrawal(ctx, tmp_path):
    p = FIX / "r1_partial_after_departure.sav"
    rep = C.convert(p, tmp_path / "partial_converted.sav", ctx, apply=True)
    assert rep.changes == 4 and rep.rows[0]["profession"] == PROF_ENGINEER and rep.rows[0]["left"] == 4
    a = load_simulation(p, experiment=ctx).state
    conv = load_simulation(tmp_path / "partial_converted.sav", experiment=ctx)
    c = conv.state
    assert _held(a, PROF_ENGINEER) == 10 and _held(c, PROF_ENGINEER) == 6 == _have(c, PROF_ENGINEER)
    assert sorted(_differing_fields(a, c)) == ["bldg_employed_by_prof", "bldg_employment_ratio"]
    rows = np.flatnonzero((a.bldg_employed_by_prof != c.bldg_employed_by_prof).any(axis=1))
    assert set(rows.tolist()) <= set(_site_b(a).tolist())  # Shackleton only (Earth and the other bodies unchanged)
    assert np.array_equal(a.bldg_wages_paid, c.bldg_wages_paid) and np.array_equal(a.country_treasury, c.country_treasury)
    conv.step_week()
    b = _site_b(c)
    rate = float(conv.state.bldg_wage_rate[b].max())
    assert 0.0 < float(conv.state.bldg_wages_paid[b].sum()) <= 6 * rate + 1e-9


@pytest.mark.parametrize("name", ["r1_crewed", "r1_in_transit", "r1_partial_two_weeks_later"])
def test_r1_files_with_nothing_to_release_report_zero_and_write_nothing(ctx, tmp_path, name):
    p = FIX / f"{name}.sav"
    plan = C.convert(p, tmp_path / "out.sav", ctx)
    assert plan.changes == 0 and plan.rows == []
    _refused(p, tmp_path / "out.sav", ctx, "0개")


def test_converted_file_reopens_idempotently_and_is_never_converted_again(ctx, tmp_path):
    p = FIX / "r1_evac1_after_departure.sav"
    out = tmp_path / "converted.sav"
    rep = C.convert(p, out, ctx, apply=True)
    again = C.convert(p, tmp_path / "converted_again.sav", ctx, apply=True)  # the same input: the same bytes
    assert again.written_sha256 == rep.written_sha256
    one = load_simulation(out, experiment=ctx)
    two = load_simulation(out, experiment=ctx)
    assert one.get_state_hash() == two.get_state_hash() == rep.hash_after and one.load_warnings == []
    resaved = save_simulation(one, tmp_path / "resaved.sav")
    back = load_simulation(resaved, experiment=ctx)
    assert back.get_state_hash() == rep.hash_after and C.r1_leaver_jobs(back.state) == []
    _refused(out, tmp_path / "re.sav", ctx, "이미 변환된")
    _refused(resaved, tmp_path / "re2.sav", ctx, "R1 출처를 확인할 수 없는|이미 변환된")
    for _ in range(3):
        one.step_week()
        back.step_week()
        assert one.get_state_hash() == back.get_state_hash()


def test_output_paths_are_only_new_files(ctx, tmp_path):
    p = FIX / "r1_evac1_after_departure.sav"
    taken = tmp_path / "taken.sav"
    taken.write_bytes(b"keep me")
    _refused(p, taken, ctx, "이미 파일이 있습니다")
    assert taken.read_bytes() == b"keep me"
    work = tmp_path / "work.sav"
    work.write_bytes(p.read_bytes())
    _refused(work, work, ctx, "이미 파일이 있습니다")  # the input itself
    _refused(p, tmp_path / "no_such_folder" / "out.sav", ctx, "출력 폴더가 없습니다")
    _refused(tmp_path / "missing.sav", tmp_path / "out.sav", ctx, "원본 파일이 없습니다")


def test_unknown_damaged_relabelled_or_claimed_files_are_refused(ctx, tmp_path):
    raw = (FIX / "r1_evac1_after_departure.sav").read_bytes()
    cut = tmp_path / "truncated.sav"
    cut.write_bytes(raw[: len(raw) // 2])
    _refused(cut, tmp_path / "o1.sav", ctx, "R1 출처를 확인할 수 없는")
    extra = tmp_path / "extra.sav"
    extra.write_bytes(raw + b"\0")
    _refused(extra, tmp_path / "o2.sav", ctx, "R1 출처를 확인할 수 없는")
    named = tmp_path / "r1_evac1_after_departure.sav"  # an R6 file under an R1 file's name
    named.write_bytes((FIX / "r6_us42_death_then_return.sav").read_bytes())
    _refused(named, tmp_path / "o3.sav", ctx, "R1 출처를 확인할 수 없는")
    env = _envelope(FIX / "r1_evac1_after_departure.sav")  # the R1 contents with a header claiming R1
    env["made_by"] = {"code": C.R1_COMMIT, "sha256": _sha(FIX / "r1_evac1_after_departure.sav")}
    claimed = _write_envelope(env, tmp_path / "claimed.sav")
    _refused(claimed, tmp_path / "o4.sav", ctx, "R1 출처를 확인할 수 없는")
    assert "sha" not in " ".join(inspect.signature(C.convert).parameters)  # no way to pass a SHA-256 in


def test_allowlist_must_match_the_file_and_a_failed_step_writes_nothing(ctx, tmp_path, monkeypatch):
    p = FIX / "r1_evac1_after_departure.sav"
    sha = _sha(p)
    monkeypatch.setitem(C.R1_ALLOWLIST, sha, dict(C.R1_ALLOWLIST[sha], release={PROF_MACHINIST: 2}))
    _refused(p, tmp_path / "o1.sav", ctx, "비울 일자리 수가 다릅니다")
    monkeypatch.undo()
    monkeypatch.setattr(S, "_release_jobs", lambda *a: 0)  # a step failing after the preview
    _refused(p, tmp_path / "o2.sav", ctx, "계획만큼")
    monkeypatch.undo()
    assert not list(tmp_path.iterdir())


def test_command_line_tool_previews_applies_and_refuses(tmp_path, capsys):
    spec = importlib.util.spec_from_file_location("m5b_r1_convert", ROOT / "tools" / "m5b_r1_convert.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    src, out = FIX / "r1_partial_after_departure.sav", tmp_path / "out.sav"
    assert tool.main([str(src), str(out)]) == 0 and not out.exists()
    assert "변경 4건" in capsys.readouterr().out
    assert tool.main([str(src), str(out), "--apply"]) == 0 and out.exists()
    assert "새 파일" in capsys.readouterr().out
    assert tool.main([str(src), str(out), "--apply"]) == 2  # the output exists now
    assert tool.main([str(FIX / "r6_us42_death_then_return.sav"), str(tmp_path / "x.sav"), "--apply"]) == 2
    assert "거부" in capsys.readouterr().out and not (tmp_path / "x.sav").exists()
