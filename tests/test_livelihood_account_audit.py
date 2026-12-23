"""ETS-M4 1836 livelihood account audit R1 (developer diagnostic, read-only).

The audit must not change the game at all:
- the state hash is the same every week with and without it;
- the save bytes are the same;
- the income ledger's cache stays untouched.

What it shows must come from the game's own data and ledger:
- the week-0 capacity is counted independently from the scenario file, with all-profession wages kept apart from
  farmer wages;
- every week reconciles with the ledger and with bldg_wages_paid;
- country, profession and farm/other partitions add up;
- per-country rows do not depend on the order of the scenario's country list.

It never decides who is inactive or unemployed, and never adds a worker/dependent split, a participation rate or own
consumption. The game itself never imports it.
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import livelihood_account_audit as la  # noqa: E402

from game.core.engine import SimulationCore  # noqa: E402
from game.population import income_ledger as il  # noqa: E402

SCEN = str(ROOT / "data" / "scenario_1836.json")
WEEKS = 2


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    td = tmp_path_factory.mktemp("la")
    off = la.run(SCEN, WEEKS, 42, True, audit=False, save_to=str(td / "off.sgs"))
    on = la.run(SCEN, WEEKS, 42, True, audit=True, save_to=str(td / "on.sgs"))
    return {"off": off, "on": on, "off_bytes": (td / "off.sgs").read_bytes(), "on_bytes": (td / "on.sgs").read_bytes()}


def test_audit_changes_neither_hash_nor_save(runs):
    assert len(runs["on"]["hash"]) == WEEKS + 1
    assert runs["on"]["hash"] == runs["off"]["hash"]
    assert runs["on_bytes"] == runs["off_bytes"]


def test_measure_leaves_the_ledger_object_untouched():
    core = SimulationCore.load_scenario(SCEN, seed=42)
    core.step_week()
    led = il.current(core.state)
    before = (dict(led._cache), copy.deepcopy(led.frame_start), [a.copy() for a in led.amount])
    h = core.state.compute_state_hash()
    rep = la.measure(core.state)
    assert rep["checks"] == []
    assert dict(led._cache).keys() == before[0].keys()
    assert all(np.array_equal(a, b) for a, b in zip(led.amount, before[2]))
    assert core.state.compute_state_hash() == h


def test_week0_capacity_is_counted_from_the_scenario_file(runs):
    raw = json.loads(Path(SCEN).read_text(encoding="utf-8"))
    farmer_slots = wage_all = wage_farmer = farm_levels = 0.0
    farmer_people = 0
    for r in raw["regions"]:
        for b in r.get("buildings", []):
            lvl = int(b.get("level", 0))
            jobs = b.get("jobs", {})
            rate = float(b.get("wage_rate", 0.0))
            farmer_slots += int(jobs.get("FARMER", 0)) * lvl
            wage_all += sum(int(v) for v in jobs.values()) * lvl * rate
            wage_farmer += int(jobs.get("FARMER", 0)) * lvl * rate
            if int(jobs.get("FARMER", 0)) > 0:
                farm_levels += lvl
        farmer_people += sum(int(p["size"]) for p in r.get("pops", []) if p.get("profession") == "FARMER")
    w0 = runs["on"]["reports"]["0"]
    cap = w0["capacity"]
    assert cap["job_slots_farmer"] == farmer_slots
    assert cap["farm_levels_with_farmer_jobs"] == farm_levels
    assert cap["wage_capacity_all_per_week"] == pytest.approx(wage_all, abs=1e-6)
    assert cap["wage_capacity_farmer_per_week"] == pytest.approx(wage_farmer, abs=1e-6)
    assert cap["wage_capacity_all_per_week"] > cap["wage_capacity_farmer_per_week"]  # total wage != farmer wage
    assert w0["farm_vs_other"]["FARMER"]["people"] == farmer_people
    assert w0["ledger_present"] is False and w0["need_computed"] is False
    assert w0["global"]["need_before_cash_cap"] is None
    assert w0["concentration"]["global"]["people_share_cash_below_need_before_cap"] is None


def test_every_audited_week_reconciles(runs):
    for wk, rep in runs["on"]["reports"].items():
        assert rep["checks"] == [], (wk, rep["checks"])
    w1 = runs["on"]["reports"]["1"]
    fo = w1["farm_vs_other"]
    wages_to_pops = fo["FARMER"]["ledger_income"]["wage"] + fo["OTHER"]["ledger_income"]["wage"]
    assert wages_to_pops == pytest.approx(w1["global"]["ledger_income"]["wage"], rel=1e-12)
    assert w1["ledger_present"] is True and w1["ledger_week"] == 0 and w1["week"] == 1


def test_people_outside_jobs_are_never_split_or_called_unemployed(runs):
    rep = runs["on"]["reports"][str(WEEKS)]
    farmer = rep["by_profession"]["FARMER"]
    assert farmer["outside_status"] == la.STATUS_OUTSIDE_JOBS
    assert farmer["people_outside_filled_jobs"] == farmer["people"] - farmer["jobs_filled"]
    for name in ("ARISTOCRAT", "CAPITALIST", "BUREAUCRAT"):
        assert rep["by_profession"][name]["job_slots"] == 0
        assert rep["by_profession"][name]["outside_status"] == la.STATUS_NO_JOB_SLOTS
    keys: set[str] = set()

    def walk(o, names_are_game_codes=False):
        if isinstance(o, dict):
            for k, v in o.items():
                if not names_are_game_codes:  # by_profession keys are the game's own profession codes
                    keys.add(str(k).lower())
                walk(v, k == "by_profession")

    walk(rep)
    for banned in ("unemployed", "inactive", "worker", "dependent", "participation", "subsist", "own_consumption",
                   "age"):
        assert not any(banned == k or k.startswith(banned + "_") or k.endswith("_" + banned) for k in keys), banned


def test_same_seed_gives_the_same_report_bytes(runs):
    again = la.run(SCEN, WEEKS, 42, True, audit=True)
    assert json.dumps(again["reports"], sort_keys=True) == json.dumps(runs["on"]["reports"], sort_keys=True)


def test_country_rows_do_not_depend_on_country_list_order(runs):
    rev = la.run(SCEN, WEEKS, 42, True, audit=True, reverse_countries=True)
    a, b = runs["on"]["reports"][str(WEEKS)]["by_country"], rev["reports"][str(WEEKS)]["by_country"]
    assert sorted(a) == sorted(b)
    for code in a:
        for grp in ("all", "FARMER", "OTHER"):
            for key in ("people", "jobs_filled", "cash", "need_before_cash_cap", "basket_spent", "ledger_received_total"):
                assert a[code][grp][key] == pytest.approx(b[code][grp][key], rel=1e-9, abs=1e-6), (code, grp, key)


def test_weeks_are_capped_at_52():
    with pytest.raises(ValueError):
        la.run(SCEN, la.MAX_WEEKS + 1, 42, False, audit=True)


def test_the_game_never_imports_the_audit():
    hits = [str(p.relative_to(ROOT)) for d in ("game", "build") for p in (ROOT / d).rglob("*.py")
            if "livelihood_account_audit" in p.read_text(encoding="utf-8", errors="ignore")]
    assert hits == []


# ---------------------------------------------------------------------------------------------------------------
# R2: optional bounded long run, per-tick stage-3/4 capture, livelihood block, mass balance, file parity
# ---------------------------------------------------------------------------------------------------------------
def test_long_runs_need_the_explicit_flag_and_stop_at_2600():
    with pytest.raises(ValueError):
        la.run(SCEN, la.MAX_WEEKS + 1, 42, False, audit=False)
    with pytest.raises(ValueError):
        la.run(SCEN, la.LONG_MAX_WEEKS + 1, 42, False, audit=False, allow_long=True)
    assert la.MAX_WEEKS == 52 and la.LONG_MAX_WEEKS == 2600


def test_capture_restores_the_engine_functions():
    import game.core.engine as eng

    before = (eng.stage3_compute_pop_orders, eng.stage4_clear_markets_and_trade)
    la.run(SCEN, 1, 42, False, audit=True)
    assert (eng.stage3_compute_pop_orders, eng.stage4_clear_markets_and_trade) == before


def test_livelihood_block_is_consistent_with_the_game_and_the_ledger(runs):
    from game.population.baskets import sol_tier_multiplier

    on = runs["on"]
    blk = on["livelihood"][str(WEEKS)]
    assert blk["problems"] == []  # includes: game order / cash scale == the staple target formula (1e-6)
    g = blk["global"]
    sp = g["staple_per1000"]
    assert sp["premarket_cash_order_shortfall"] >= -1e-9
    assert sp["postorder_undelivered_cause_unsplit"] >= -1e-9
    assert sp["delivered_physical"] <= sp["ordered_after_cash_cap"] + 1e-9 <= sp["target_now"] + 2e-9
    assert sp["initial_fixed_benchmark"] == pytest.approx(10.0 * sol_tier_multiplier(10.0))  # every 1836 cohort starts at SoL 10
    # stage 7 per 1000 x people == the ledger income of the same tick (R1 account; all pops have a row here)
    rep = on["reports"][str(WEEKS)]
    for k in ("wage", "dividend", "public_pay", "public_transfer"):
        assert g["stage7_per1000"][k] * g["people"] / 1000.0 == pytest.approx(rep["global"]["ledger_income"][k], rel=1e-9, abs=1e-6)
    # matched initial UIDs: the people of every cohort that existed at week 0
    assert blk["matched_initial_uids"]["people"] <= g["people"]
    tr = blk["tracked_uids"]["3678"]
    assert tr is None or tr["cohorts"] == 1
    assert len(on["weekly"]) == WEEKS and on["weekly"][-1][-1] == 0


def test_engine_mass_and_money_identities_hold_every_audited_week(runs):
    worst = runs["on"]["mass_balance_worst"]
    assert worst["goods_max_rel_err"][0] < 1e-9
    assert worst["money_rel_err"][0] < 1e-12


def test_separate_process_parity_files(tmp_path):
    off, on, par = tmp_path / "off.json", tmp_path / "on.json", tmp_path / "par.json"
    assert la.main(["--weeks", "2", "--seed", "42", "--no-ai", "--no-audit", "--out", str(off)]) == 0
    assert la.main(["--weeks", "2", "--seed", "42", "--no-ai", "--out", str(on)]) == 0
    assert la.main(["--parity", str(off), str(on), "--out", str(par)]) == 0
    res = json.loads(par.read_text(encoding="utf-8"))
    assert res["pass"] and res["problems"] == [] and res["weeks_compared"] == 3
    other = tmp_path / "other.json"
    assert la.main(["--weeks", "2", "--seed", "777", "--no-ai", "--no-audit", "--out", str(other)]) == 0
    assert la.main(["--parity", str(other), str(on)]) == 1  # a different game is never reported as a match


def _parity_of(tmp_path, off: dict, on: dict) -> tuple[int, list[str]]:
    a, b, out = tmp_path / "a.json", tmp_path / "b.json", tmp_path / "res.json"
    a.write_text(json.dumps(off), encoding="utf-8")
    b.write_text(json.dumps(on), encoding="utf-8")
    rc = la.main(["--parity", str(a), str(b), "--out", str(out)])
    return rc, json.loads(out.read_text(encoding="utf-8"))["problems"]


@pytest.fixture(scope="module")
def parity_pair(tmp_path_factory):
    d = tmp_path_factory.mktemp("par")
    off, on = d / "off.json", d / "on.json"
    assert la.main(["--weeks", "2", "--seed", "42", "--no-ai", "--no-audit", "--out", str(off)]) == 0
    assert la.main(["--weeks", "2", "--seed", "42", "--no-ai", "--out", str(on)]) == 0
    return json.loads(off.read_text(encoding="utf-8")), json.loads(on.read_text(encoding="utf-8"))


def _cut(rep: dict, **changes) -> dict:
    rep = json.loads(json.dumps(rep))
    for k, v in changes.items():
        if v is _DROP:
            rep.pop(k, None)
        else:
            rep[k] = v
    return rep


_DROP = object()


@pytest.mark.parametrize("case", ["two_on", "two_off", "swapped", "no_final_save_both", "short_hashes_both",
                                  "empty_hashes_both", "empty_hash_text", "no_seed_both", "no_audit_flag_both",
                                  "extra_checkpoint_save_both", "different_weeks"])
def test_parity_never_passes_a_report_it_cannot_verify(tmp_path, parity_pair, case):
    """Windows R2 review P2: ``--parity`` passed two audit-ON files and two files without a final save SHA-256."""
    off, on = parity_pair
    pairs = {
        "two_on": (on, on),
        "two_off": (off, off),
        "swapped": (on, off),
        "no_final_save_both": (_cut(off, final_save_sha256=_DROP), _cut(on, final_save_sha256=_DROP)),
        "short_hashes_both": (_cut(off, hash=off["hash"][:2]), _cut(on, hash=on["hash"][:2])),
        "empty_hashes_both": (_cut(off, hash=[]), _cut(on, hash=[])),
        "empty_hash_text": (_cut(off, hash=off["hash"][:2] + [""]), _cut(on, hash=on["hash"][:2] + [""])),
        "no_seed_both": (_cut(off, seed=_DROP), _cut(on, seed=_DROP)),
        "no_audit_flag_both": (_cut(off, audit=_DROP), _cut(on, audit=_DROP)),
        "extra_checkpoint_save_both": (_cut(off, checkpoint_save_sha256={"2": "0" * 64}),
                                       _cut(on, checkpoint_save_sha256={"2": "0" * 64})),
        "different_weeks": (_cut(off, weeks=3), on),
    }
    rc, probs = _parity_of(tmp_path, *pairs[case])
    assert rc == 1 and probs


def _long_pair(d, checkpoints: str):
    off, on = d / f"off_{checkpoints}.json", d / f"on_{checkpoints}.json"
    common = ["--long", "--weeks", "53", "--seed", "42", "--no-ai", "--checkpoints", checkpoints]
    assert la.main(common + ["--no-audit", "--out", str(off)]) == 0
    assert la.main(common + ["--out", str(on)]) == 0
    return tuple(json.loads(p.read_text(encoding="utf-8")) for p in (off, on))


@pytest.fixture(scope="module")
def long_pair(tmp_path_factory):
    """A real 53-week audit-OFF / audit-ON pair with checkpoints 0, 52 and the final week 53."""
    return _long_pair(tmp_path_factory.mktemp("long"), "0,52")


def test_parity_of_a_long_run_needs_every_checkpoint_save(tmp_path, long_pair):
    o, n = long_pair
    assert o["checkpoints"] == [0, 52, 53] and sorted(o["checkpoint_save_sha256"], key=int) == ["0", "52", "53"]
    assert la.run_problems(o, "OFF") == [] and la.run_problems(n, "ON") == []
    rc, probs = _parity_of(tmp_path, o, n)
    assert rc == 0 and probs == []  # the normal pair still passes
    less = {k: v for k, v in o["checkpoint_save_sha256"].items() if k != "52"}
    rc, probs = _parity_of(tmp_path, _cut(o, checkpoint_save_sha256=less), _cut(n, checkpoint_save_sha256=less))
    assert rc == 1 and probs
    rc, probs = _parity_of(tmp_path, _cut(o, checkpoint_save_sha256={}), _cut(n, checkpoint_save_sha256={}))
    assert rc == 1 and probs
    bad = dict(n["checkpoint_save_sha256"], **{"52": "f" * 64})
    rc, probs = _parity_of(tmp_path, o, _cut(n, checkpoint_save_sha256=bad))
    assert rc == 1 and any("52" in p for p in probs)


def test_parity_keeps_a_user_checkpoint_list_without_week_0(tmp_path_factory, tmp_path):
    """Checkpoints are whatever the run declared (here 10 and 52, no week 0) plus the final week the tool adds."""
    o, n = _long_pair(tmp_path_factory.mktemp("custom"), "10,52")
    assert o["checkpoints"] == [10, 52, 53] and sorted(n["checkpoint_save_sha256"], key=int) == ["10", "52", "53"]
    assert sorted(n["reports"], key=int) == ["0", "10", "52", "53"]
    rc, probs = _parity_of(tmp_path, o, n)
    assert rc == 0 and probs == []


def _both(off: dict, on: dict, change) -> tuple[dict, dict]:
    a, b = json.loads(json.dumps(off)), json.loads(json.dumps(on))
    change(a)
    change(b)
    return a, b


def _empty_checkpoints(r):
    r["checkpoints"], r["checkpoint_save_sha256"] = [], {}


def _omit_final_week(r):
    r["checkpoints"] = [c for c in r["checkpoints"] if c != r["weeks"]]
    r["checkpoint_save_sha256"].pop(str(r["weeks"]))


def _final_save_of_an_earlier_week(r):
    r["checkpoint_save_sha256"][str(r["weeks"])] = r["checkpoint_save_sha256"]["52"]


def _rekey(old: str, new: str):
    def f(r):
        m = r["checkpoint_save_sha256"]
        m[new] = m.pop(old)
    return f


def _set(**kv):
    def f(r):
        r.update(kv)
    return f


def _hash_at(i: int, value):
    def f(r):
        r["hash"][i] = value if not callable(value) else value(r)
    return f


_SAME_INVALID_ON_BOTH = {
    # the five cases of the Windows R3 review (each applied to both files alike)
    "both_checkpoints_empty": _empty_checkpoints,
    "both_omit_the_final_week": _omit_final_week,
    "both_final_checkpoint_save_from_week_52": _final_save_of_an_earlier_week,
    "both_seed_null": _set(seed=None),
    "both_state_hash_blank": _hash_at(30, " "),
    # malformed keys and types
    "key_zero_padded": _rekey("52", "052"),
    "key_with_space": _rekey("52", " 52"),
    "key_as_float_text": _rekey("52", "52.0"),
    "checkpoints_as_text": lambda r: r.update(checkpoints=[str(c) for c in r["checkpoints"]]),
    "checkpoints_as_float": lambda r: r.update(checkpoints=[float(c) for c in r["checkpoints"]]),
    "checkpoints_repeated": lambda r: r.update(checkpoints=[0, 52, 52, 53]),
    "checkpoints_unsorted": lambda r: r.update(checkpoints=[52, 0, 53]),
    "checkpoint_beyond_final_week": lambda r: r.update(checkpoints=[0, 52, 53, 54]),
    "seed_as_text": _set(seed="42"),
    "seed_as_bool": _set(seed=True),
    "weeks_as_text": _set(weeks="53"),
    "all_ai_as_int": _set(all_ai=0),
    "reverse_countries_missing": lambda r: r.pop("reverse_countries"),
    "scenario_blank": _set(scenario=""),
    "scenario_with_a_path": _set(scenario="data/scenario_1836.json"),
    "state_hash_upper_case": _hash_at(5, lambda r: r["hash"][5].upper()),
    "state_hash_short": _hash_at(5, "abc"),
    "state_hash_copied_from_the_week_before": _hash_at(6, lambda r: r["hash"][5]),
    "final_save_blank": _set(final_save_sha256=" " * 64),
    "checkpoint_saves_not_a_map": _set(checkpoint_save_sha256=[]),
    "reports_missing": lambda r: r.pop("reports"),
}


@pytest.mark.parametrize("case", sorted(_SAME_INVALID_ON_BOTH))
def test_parity_rejects_the_same_invalid_data_on_both_files(tmp_path, long_pair, case):
    """Windows R3 review P2: identical invalid data on both files matched itself and passed."""
    a, b = _both(*long_pair, _SAME_INVALID_ON_BOTH[case])
    rc, probs = _parity_of(tmp_path, a, b)
    assert rc == 1 and probs
    assert any(p.startswith("OFF:") for p in probs) and any(p.startswith("ON:") for p in probs)


def test_parity_audit_reports_belong_to_the_on_file_only(tmp_path, long_pair):
    o, n = long_pair
    rc, probs = _parity_of(tmp_path, _cut(o, reports=n["reports"]), n)  # an OFF file carrying audit data
    assert rc == 1 and any(p.startswith("OFF:") for p in probs)
    fewer = {k: v for k, v in n["reports"].items() if k != "52"}
    rc, probs = _parity_of(tmp_path, o, _cut(n, reports=fewer))  # an ON file missing an audited week
    assert rc == 1 and any(p.startswith("ON:") for p in probs)


def test_parity_of_a_short_run_rejects_blank_hashes_and_empty_checkpoints(tmp_path, parity_pair):
    off, on = parity_pair
    assert off["checkpoints"][-1] == off["weeks"] == 2 and off["checkpoint_save_sha256"] == {}
    for change in (_hash_at(1, " "), _set(seed=None), lambda r: r.update(checkpoints=[]),
                   lambda r: r.update(checkpoints=[0]), lambda r: r.update(checkpoint_save_sha256={"2": "0" * 64})):
        rc, probs = _parity_of(tmp_path, *_both(off, on, change))
        assert rc == 1 and probs


def test_parity_of_an_unreadable_file_is_a_problem_not_a_crash(tmp_path, parity_pair):
    good, bad, out = tmp_path / "good.json", tmp_path / "bad.json", tmp_path / "res.json"
    good.write_text(json.dumps(parity_pair[1]), encoding="utf-8")
    bad.write_text("{not json", encoding="utf-8")
    assert la.main(["--parity", str(bad), str(good), "--out", str(out)]) == 1
    res = json.loads(out.read_text(encoding="utf-8"))
    assert not res["pass"] and res["problems"][0].startswith("OFF: cannot read")
    rc, probs = _parity_of(tmp_path, [], parity_pair[1])
    assert rc == 1 and probs[0].startswith("OFF: not a run report")


# ---- R5 (Windows R4 review P2): the evidence inside each file ----------------------------------------------------
@pytest.fixture(scope="module")
def real52(tmp_path_factory):
    """Real 52-week audit-OFF / audit-ON pairs, with and without AI, written by the tool's own CLI."""
    d = tmp_path_factory.mktemp("w52")
    out = {}
    for ai in ("ai", "noai"):
        flag = [] if ai == "ai" else ["--no-ai"]
        off, on = d / f"{ai}_off.json", d / f"{ai}_on.json"
        assert la.main(["--weeks", "52", "--seed", "42", "--no-audit", "--out", str(off)] + flag) == 0
        assert la.main(["--weeks", "52", "--seed", "42", "--out", str(on)] + flag) == 0
        out[ai] = tuple(json.loads(p.read_text(encoding="utf-8")) for p in (off, on))
    return out


@pytest.mark.parametrize("ai", ["ai", "noai"])
def test_parity_passes_real_52_week_runs(tmp_path, real52, ai):
    off, on = real52[ai]
    assert la.evidence_problems(off, "OFF") == [] and la.evidence_problems(on, "ON") == []
    assert len(on["reports"]) == 53 and sorted(on["livelihood"]) == ["52"] and len(on["weekly"]) == 52
    rc, probs = _parity_of(tmp_path, off, on)
    assert rc == 0 and probs == []


def _on_only(change):
    def f(off, on):
        on = json.loads(json.dumps(on))
        change(on)
        return off, on
    return f


def _off_as_on(with_keys: bool, with_reports: bool):
    def f(off, on):
        fake = json.loads(json.dumps(off))
        fake["audit"] = True
        fake["reports"] = json.loads(json.dumps(on["reports"])) if with_reports else {k: None for k in on["reports"]}
        if with_keys:
            fake["initial_uids"], fake["mass_balance_worst"] = on["initial_uids"], on["mass_balance_worst"]
        return off, fake
    return f


def _set_in(path: tuple, value):
    def f(r):
        obj = r
        for k in path[:-1]:
            obj = obj[k]
        obj[path[-1]] = value(obj[path[-1]]) if callable(value) else value
    return f


def _copy_report(src: str, dst: str, relabel: bool = False):
    def f(r):
        r["reports"][dst] = json.loads(json.dumps(r["reports"][src]))
        if relabel:
            r["reports"][dst]["week"] = int(dst)
    return f


def _null_all_reports_and_weekly(r):
    r["reports"] = {k: None for k in r["reports"]}
    r["weekly"] = []


def _both_staple_names(r):
    sp = r["livelihood"]["52"]["global"]["staple_per1000"]
    sp["postorder_supply_shortfall"] = sp["postorder_undelivered_cause_unsplit"]


_FORGED_EVIDENCE = {
    # the five cases of the Windows R4 review
    "W52_report_null": _on_only(_set_in(("reports", "52"), None)),
    "W53_report_copied_into_W52": _on_only(_copy_report("53", "52")),
    "all_reports_null_and_weekly_rows_removed": _on_only(_null_all_reports_and_weekly),
    "cash_NaN": _on_only(_set_in(("reports", "52", "global", "cash"), float("nan"))),
    "OFF_file_as_ON_with_empty_reports": _off_as_on(False, False),
    # stronger variants and other forgeries
    "OFF_file_as_ON_with_ON_reports_and_keys": _off_as_on(True, True),
    "copied_report_relabelled_to_W52": _on_only(_copy_report("53", "52", relabel=True)),
    "W0_report_copied_into_W52_relabelled": _on_only(_copy_report("0", "52", relabel=True)),
    "cash_infinite": _on_only(_set_in(("reports", "53", "farm_vs_other", "FARMER", "cash"), float("inf"))),
    "cash_as_text": _on_only(_set_in(("reports", "53", "global", "cash"), lambda v: str(v))),
    "people_as_float": _on_only(_set_in(("reports", "52", "global", "people"), lambda v: float(v))),
    "need_null_after_week_0": _on_only(_set_in(("reports", "52", "global", "need_before_cash_cap"), None)),
    "need_given_at_week_0": _on_only(_set_in(("reports", "0", "global", "need_before_cash_cap"), 1.0)),
    "ratio_given_without_need": _on_only(_set_in(("reports", "0", "global", "received_over_need"), 0.0)),
    "ledger_week_wrong": _on_only(_set_in(("reports", "52", "ledger_week"), 50)),
    "global_cash_edited_alone": _on_only(_set_in(("reports", "52", "global", "cash"), lambda v: v * 1.01)),
    "unexpected_key_in_report": _on_only(_set_in(("reports", "52", "note"), "x")),
    "profession_row_missing": _on_only(lambda r: r["reports"]["52"]["by_profession"].pop("FARMER")),
    "report_key_zero_padded": _on_only(lambda r: r["reports"].__setitem__("052", r["reports"].pop("52"))),
    "checks_summary_forged": _on_only(_set_in(("checks_failed_weeks",), {"52": ["forged"]})),
    "livelihood_W52_null": _on_only(_set_in(("livelihood", "52"), None)),
    "livelihood_W53_copied_into_W52": _on_only(
        lambda r: r["livelihood"].__setitem__("52", json.loads(json.dumps(r["livelihood"]["53"])))),
    "livelihood_number_edited": _on_only(
        _set_in(("livelihood", "52", "global", "staple_per1000", "delivered_physical"), lambda v: v + 0.5)),
    "both_staple_names": _on_only(_both_staple_names),
    "tracked_uids_removed": _on_only(_set_in(("livelihood", "52", "tracked_uids"), {})),
    "tracked_uid_key_padded": _on_only(
        lambda r: r["livelihood"]["52"]["tracked_uids"].__setitem__("03678",
                                                                    r["livelihood"]["52"]["tracked_uids"].pop("3678"))),
    "tracked_uids_differ_between_checkpoints": _on_only(
        lambda r: r["livelihood"]["53"]["tracked_uids"].__setitem__("1", None)),
    "weekly_row_duplicated": _on_only(lambda r: r["weekly"].__setitem__(10, list(r["weekly"][9]))),
    "weekly_row_missing": _on_only(lambda r: r["weekly"].pop(20)),
    "weekly_value_null": _on_only(_set_in(("weekly", 3, 2), None)),
    "weekly_value_NaN": _on_only(_set_in(("weekly", 3, 4), float("nan"))),
    "unexpected_top_level_key": _on_only(_set_in(("note",), "x")),
}


@pytest.mark.parametrize("case", sorted(_FORGED_EVIDENCE))
def test_parity_rejects_forged_or_broken_evidence(tmp_path, long_pair, case):
    """Windows R4 review P2: a null or copied week report, removed weekly rows, NaN cash and an OFF file relabelled
    ON all passed. The hashes and saves of these files are the real ones; only the evidence is wrong."""
    rc, probs = _parity_of(tmp_path, *_FORGED_EVIDENCE[case](*long_pair))
    assert rc == 1 and probs


def test_parity_keeps_legitimate_nulls_and_zeros(tmp_path_factory, tmp_path):
    """A traced UID that has no row is null (an absence, not a 0); the need is null at week 0; the R2 name of the
    undelivered quantity is read as the same number."""
    d = tmp_path_factory.mktemp("sparse")
    off, on = d / "off.json", d / "on.json"
    common = ["--weeks", "3", "--seed", "42", "--no-ai", "--track-uid", "3678", "--track-uid", "999999999"]
    assert la.main(common + ["--no-audit", "--out", str(off)]) == 0
    assert la.main(common + ["--out", str(on)]) == 0
    o, n = (json.loads(p.read_text(encoding="utf-8")) for p in (off, on))
    tu = n["livelihood"]["3"]["tracked_uids"]
    assert tu["999999999"] is None and tu["3678"] is not None
    assert n["reports"]["0"]["global"]["need_before_cash_cap"] is None
    rc, probs = _parity_of(tmp_path, o, n)
    assert rc == 0 and probs == []
    legacy = json.loads(json.dumps(n))
    for b in legacy["livelihood"].values():  # how the R2 tool wrote the same block
        for grp in [b["global"], b["matched_initial_uids"], *b["farm_vs_other"].values(),
                    *b["farm_vs_other_matched"].values(), *b["by_country"].values(), *b["by_profession"].values(),
                    *b["by_country_profession_matched"].values(), *(v for v in b["tracked_uids"].values() if v)]:
            sp = grp.get("staple_per1000")
            if sp is not None:
                sp["postorder_supply_shortfall"] = sp.pop("postorder_undelivered_cause_unsplit")
    rc, probs = _parity_of(tmp_path, o, legacy)
    assert rc == 0 and probs == []


def test_evidence_rules_for_zero_and_empty_groups():
    ev = la._Ev("ON")
    la._agg_ev(ev, {"people": 0, "cohorts": 0}, "g")  # an empty group is complete as it is
    assert ev.probs == []
    la._agg_ev(ev, {"people": 0, "cohorts": 3}, "g")
    assert ev.probs
    row = {"people": 10, "cohorts": 1, "job_slots": 0, "jobs_filled": 0, "people_outside_filled_jobs": 10,
           "outside_status": la.STATUS_NO_JOB_SLOTS, "ledger_income": {k: 0.0 for k in la.INCOME_KINDS},
           "ledger_paid": {k: 0.0 for k in la.PAID_KINDS}, "ledger_received_total": 0.0, "ledger_net": 0.0,
           "need_before_cash_cap": 0.0, "basket_spent": 0.0, "cash": 0.0,
           "per_person_week": {"ledger_received": 0.0, "need_before_cash_cap": 0.0, "basket_spent": 0.0},
           "received_over_need": None, "spent_over_need": None}
    ev = la._Ev("ON")
    la._group_row_ev(ev, row, "r", need_ok=True, ledger=True)  # a need of 0 is a value; its ratios are null
    assert ev.probs == []
    la._group_row_ev(ev, dict(row, received_over_need=0.0), "r", need_ok=True, ledger=True)
    assert ev.probs
    ev = la._Ev("ON")
    la._group_row_ev(ev, dict(row, need_before_cash_cap=None), "r", need_ok=True, ledger=True)
    assert ev.probs
    ev = la._Ev("ON")  # R6: with no ledger, ledger money must be 0 (0 is the value, not a missing one)
    la._group_row_ev(ev, row, "r", need_ok=True, ledger=False)
    assert ev.probs == []
    paid = dict(row, ledger_income=dict(row["ledger_income"], wage=5.0), ledger_received_total=5.0, ledger_net=5.0,
                per_person_week=dict(row["per_person_week"], ledger_received=0.5))
    la._group_row_ev(ev, paid, "r", need_ok=True, ledger=True)
    assert ev.probs == []
    la._group_row_ev(ev, paid, "r", need_ok=True, ledger=False)
    assert ev.probs


# ---- R6 (Windows R5 review P2): cross-consistency of the evidence, strict reading ------------------------------
import livelihood_parity_mutations as lpm  # noqa: E402


@pytest.mark.parametrize("case", sorted(lpm.CATALOG))
@pytest.mark.parametrize("ai", ["ai", "noai"])
def test_parity_rejects_every_case_on_real_52_week_runs(tmp_path, real52, ai, case):
    """Windows R5 review: a W52 report without ledger but with its income, zeroed non-checkpoint weekly rows, empty
    country/profession breakdowns under a real population, a list as a traced UID's profession (a crash), a copied
    report with both week and ledger week moved, NaN in a worst-error entry and duplicate JSON keys all passed or
    crashed. Every case of the reproduction tool must be a structured rejection on real AI on and AI off runs."""
    off, on = real52[ai]
    m = _mutated(case, off, on)
    if m is None:
        return
    rc, probs = lpm.parity_of(*m, tmp_path)
    assert rc == 1 and probs and all(p.startswith(("OFF:", "ON:")) for p in probs)


def _has_zero_row(on) -> bool:
    return any(v is not None and v.get("people") == 0 for b in on["livelihood"].values()
               for v in b["tracked_uids"].values())


def _people_checkpoints(on) -> int:
    u = lpm.tracked_row(on, lpm.first_cp(on))
    return sum(1 for b in on["livelihood"].values() if (b["tracked_uids"].get(u) or {}).get("people"))


def _mutated(case, off, on):
    """The case applied, or None when it needs evidence this pair does not have (checked, never assumed)."""
    try:
        return lpm.CATALOG[case][2](copy.deepcopy(off), copy.deepcopy(on))
    except lpm.NotApplicable:
        if case.startswith("R8W6"):  # needs a second checkpoint after week 0
            assert sum(1 for c in on["checkpoints"] if c > 0) < 2
        elif case.startswith("R10G_intersection"):  # needs the report of the week before the first checkpoint
            assert str(int(lpm.first_cp(on)) - 1) not in on["reports"]
        elif case.endswith("_last_checkpoint"):  # needs a traced row with people at a checkpoint after the first
            assert _people_checkpoints(on) < 2
        else:  # R9 0-person cases need a real traced row with 0 people at stage 3
            assert case.startswith("R9X") and not _has_zero_row(on)
        return None


@pytest.mark.parametrize("case", sorted(lpm.CATALOG))
def test_parity_rejects_every_case_on_a_real_long_run(tmp_path, long_pair, case):
    m = _mutated(case, *long_pair)
    if m is None:
        return
    rc, probs = lpm.parity_of(*m, tmp_path)
    assert rc == 1 and probs


def test_mutation_tool_reports_every_case(tmp_path, long_pair):
    res = lpm.run_cases({"w53": long_pair})
    assert len(res) == 1 + len(lpm.CATALOG) + len(lpm.VALID) and all(r["ok"] for r in res)
    assert res[0]["case"] == "unchanged" and res[0]["result"] == "pass"
    assert all(r["result"] == "pass" or (r["result"] == "n/a" and r["case"] == "V10_moved_every_trace")
               for r in res if r["case"] in lpm.VALID)


def test_a_malformed_value_is_a_structured_rejection_not_a_crash(long_pair):
    """UID 3678's profession written as a list made the R5 check raise TypeError."""
    off, on = copy.deepcopy(long_pair[0]), copy.deepcopy(long_pair[1])
    on["livelihood"]["52"]["tracked_uids"]["3678"]["profession"] = []
    probs = la.parity_problems(off, on)
    assert probs and probs[0].startswith("ON: livelihood[52].tracked_uids.3678.profession")
    on["livelihood"]["52"]["global"]["people"] = {"x": 1}  # any other type error: still a reported problem
    assert la.parity_problems(off, on)


def test_strict_reading_rejects_duplicate_keys_and_non_finite_numbers(tmp_path, long_pair):
    with pytest.raises(ValueError, match="duplicate key"):
        la.load_run_json('{"seed": 1, "seed": 2}')
    for bad in ('{"x": NaN}', '{"x": Infinity}', '{"x": [1, -Infinity]}'):
        with pytest.raises(ValueError, match="non-finite"):
            la.load_run_json(bad)
    assert la.load_run_json('{"x": 0, "y": null, "z": 0.0}') == {"x": 0, "y": None, "z": 0.0}
    off, on = long_pair
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps(off), encoding="utf-8")
    b.write_text('{"seed": -1, ' + json.dumps(on)[1:], encoding="utf-8")  # last-wins would keep the real seed
    assert la.main(["--parity", str(a), str(b), "--out", str(tmp_path / "r.json")]) == 1
    assert "duplicate key 'seed'" in json.loads((tmp_path / "r.json").read_text())["problems"][0]


def test_evidence_identities_hold_on_real_runs(real52, long_pair):
    """The identities the check relies on, measured on real files (not assumed)."""
    for off, on in (*real52.values(), long_pair):
        R, L, W = on["reports"], on["livelihood"], on["weekly"]
        for wk in range(1, on["weeks"] + 1):
            if str(wk - 1) in R:  # the weekly row of week w is the rows the tick started from
                assert W[wk - 1][1] == R[str(wk - 1)]["global"]["people"]
        for w, b in L.items():  # the same ledger of the same tick, seen at stage 3 and at the end of the tick
            for k in la._LEDGER_KINDS:
                mine = b["global"]["stage7_per1000"][k] * b["global"]["people"] / 1000 \
                    + b["stage7_to_cohorts_empty_at_stage3"][k]
                assert mine == pytest.approx(la._ledger_total(R[w], k), rel=1e-12, abs=1e-9)
        assert la.evidence_problems(on, "ON") == [] and la.evidence_problems(off, "OFF") == []


def test_parity_keeps_a_ledger_free_week_0_and_an_absent_traced_uid(tmp_path_factory, tmp_path):
    """Legitimate sparse data still passes: week 0 has no ledger (all its ledger money is 0, not missing), the need is
    null at week 0, a traced UID with no row is null, and a long run with a user checkpoint list passes."""
    d = tmp_path_factory.mktemp("sparse6")
    off, on = _long_pair(d, "10,52")
    assert on["reports"]["0"]["ledger_present"] is False
    assert on["reports"]["0"]["global"]["ledger_received_total"] == 0.0
    rc, probs = _parity_of(tmp_path, off, on)
    assert rc == 0 and probs == []
    common = ["--weeks", "2", "--seed", "42", "--no-ai", "--track-uid", "999999999"]
    a, b = d / "a.json", d / "b.json"
    assert la.main(common + ["--no-audit", "--out", str(a)]) == 0
    assert la.main(common + ["--out", str(b)]) == 0
    o, n = (json.loads(p.read_text(encoding="utf-8")) for p in (a, b))
    assert n["livelihood"]["2"]["tracked_uids"] == {"999999999": None}
    rc, probs = _parity_of(tmp_path, o, n)
    assert rc == 0 and probs == []


# ---- R7 (Windows R6 review P2): joint tables, traced UIDs, initial UIDs; NOT_VERIFIED ---------------------------
def test_r7_identities_hold_on_real_runs(real52, long_pair):
    """Measured on real files: the initial UIDs are the week-0 pop rows; the farmer column of the country x
    profession table is the matched farmer group; a traced row's region belongs to its country in the same week's
    region table; every country's report rows are the rows of the regions it owns."""
    for off, on in (*real52.values(), long_pair):
        r0 = on["reports"]["0"]
        assert on["initial_uids"] == r0["global"]["cohorts"] + r0["empty_cohort_rows"]
        for w, b in on["livelihood"].items():
            cpm = b["by_country_profession_matched"]
            assert sum(v["people"] for k, v in cpm.items() if k.endswith(":FARMER")) == \
                b["farm_vs_other_matched"]["FARMER"]["people"]
            regions = on["reports"][w].get("by_region")
            for v in b["tracked_uids"].values():
                if v is not None and regions:
                    assert regions[v["region"]]["country"] == v["country"]
            assert b["matched_initial_uids"]["cohorts"] <= on["initial_uids"]


@pytest.mark.parametrize("case", [c for c in sorted(lpm.CATALOG) if c.startswith("R7")])
def test_r7_cases_are_rejected_with_the_contradiction_named(tmp_path, real52, case):
    """Windows R6 review: farmer rows of GBR and BRZ swapped in the country x profession table (totals unchanged),
    UID 3678 given to USA in Newfoundland, an unknown region, a traced wage above the whole wage, 1 initial UID
    against 2238 matched cohorts, GBR farmer / BRZ academic swapped. Plus whole-country swaps in either table."""
    off, on = real52["ai"]
    a, b = lpm.CATALOG[case][2](copy.deepcopy(off), copy.deepcopy(on))
    rc, probs = lpm.parity_of(a, b, tmp_path)
    want = {"R7W1": "row total of", "R7W2": "gives region", "R7W3": "is not a region of report week",
            "R7W4": "one traced cohort against", "R7W5": "pop rows", "R7W6": "farmer column",
            "R7X1": "row total of", "R7X2": "regions owned by", "R7X3": "farmer column"}[case[:4]]
    assert rc == 1 and any(want in p for p in probs), probs[:3]


def test_parity_lists_what_it_could_not_verify(tmp_path_factory, tmp_path):
    """A pass lists NOT_VERIFIED statements instead of inventing evidence: a checkpoint without a region table (the
    traced row's region/country), a traced UID with no row, the initial UID set (only its count is checked)."""
    d = tmp_path_factory.mktemp("nv")
    common = ["--weeks", "3", "--seed", "42", "--no-ai", "--checkpoints", "2", "--track-uid", "3678",
              "--track-uid", "999999999"]
    a, b, r = d / "a.json", d / "b.json", d / "r.json"
    assert la.main(common + ["--no-audit", "--out", str(a)]) == 0
    assert la.main(common + ["--out", str(b)]) == 0
    on = json.loads(b.read_text(encoding="utf-8"))
    assert "by_region" not in on["reports"]["2"] and "by_region" in on["reports"]["3"]
    assert la.main(["--parity", str(a), str(b), "--out", str(r)]) == 0
    nv = json.loads(r.read_text(encoding="utf-8"))["not_verified"]
    assert any(x.startswith("livelihood[2].tracked_uids: region/country") for x in nv)
    assert not any(x.startswith("livelihood[3].tracked_uids: region/country") for x in nv)
    assert any("999999999" in x and "null" in x for x in nv)
    assert any(x.startswith("initial UID set") for x in nv)
    bad = copy.deepcopy(on)
    bad["initial_uids"] = 1
    assert la.evidence_not_verified(bad) == [] and la.evidence_problems(bad, "ON")


# ---- R8 (Windows R7 review P2): joint bounds of traced cohorts, benchmarks, domains ------------------------------
@pytest.mark.parametrize("case", [c for c in sorted(lpm.CATALOG) if c.startswith("R8")])
def test_r8_cases_are_rejected_with_the_contradiction_named(tmp_path, real52, long_pair, case):
    """Windows R7 review, on real files: UID 3678's wage 2,000,000 above its matched GBR:FARMER row (1,551,659.12);
    UIDs 3678 + 2758 at 900,000 each above the same row; at 1,400,000 each above all farmers (2,458,500.44); the
    benchmark people of one cohort set to 1; matched quantities and ratios doubled; a fixed benchmark moved at one
    checkpoint (long run: the 52-week run has one checkpoint); need and spending of -1."""
    off, on = long_pair if case.startswith("R8W6") else real52["ai"]
    a, b = lpm.CATALOG[case][2](copy.deepcopy(off), copy.deepcopy(on))
    rc, probs = lpm.parity_of(a, b, tmp_path)
    want = {"R8W1": "its matched country x profession row", "R8W2": "2 traced cohorts together against "
            "by_country_profession_matched", "R8W3": "2 traced cohorts together", "R8W4": "one cohort has a benchmark for all its people",
            "R8W5": "cannot receive more staple", "R8W6": "fixed week-1 benchmark differs",
            "R8W7": "never negative", "R8X1": "2 traced cohorts together against by_profession.FARMER",
            "R8X2": "cannot receive more staple", "R8X3": "largest staple target"}[case[:4]]
    assert rc == 1 and probs and any(want in p for p in probs), probs[:3]


def test_r8_proven_identities_hold_on_real_runs(real52, long_pair):
    """The identities R8 relies on, measured: a group's benchmark totals are those of its matched country x
    profession rows; one benchmarked cohort's matched delivery is its delivery; a traced benchmark is fixed."""
    for off, on in (*real52.values(), long_pair):
        seen = {}
        for w, b in on["livelihood"].items():
            cpm = b["by_country_profession_matched"]
            for c, v in b["by_country"].items():
                if v["people"]:
                    tot = sum(la._agg_values(x)["bench.delivered"] for k, x in cpm.items()
                              if k.split(":")[0] == c and x["people"])
                    assert tot == pytest.approx(la._agg_values(v)["bench.delivered"], rel=1e-12, abs=1e-9)
            v = b["tracked_uids"]["3678"]
            sp = v["staple_per1000"]
            assert sp["people_with_initial_benchmark"] == v["people"]
            assert sp["delivered_matched_initial"] == pytest.approx(sp["delivered_physical"], rel=1e-12)
            seen[w] = sp["initial_fixed_benchmark"]
        assert len(set(seen.values())) == 1 and 0 < next(iter(seen.values())) <= la._staple_per1000_max() == 20.0


def test_r8_real_two_uid_trace_passes_and_a_repeated_uid_is_one_cohort(tmp_path_factory, tmp_path):
    d = tmp_path_factory.mktemp("two")
    a, b = d / "off.json", d / "on.json"
    base = ["--weeks", "3", "--seed", "42", "--no-ai", "--track-uid", "3678", "--track-uid", "2758"]
    assert la.main(base + ["--no-audit", "--out", str(a)]) == 0
    assert la.main(base + ["--track-uid", "3678", "--out", str(b)]) == 0  # 3678 asked twice: traced once
    on = json.loads(b.read_text(encoding="utf-8"))
    assert sorted(on["livelihood"]["3"]["tracked_uids"]) == ["2758", "3678"]
    rc, probs = _parity_of(tmp_path, json.loads(a.read_text(encoding="utf-8")), on)
    assert rc == 0 and probs == []


def test_r8_unprovable_changes_are_listed_not_claimed(real52):
    """What the file cannot prove stays NOT_VERIFIED: a traced benchmark seen at one checkpoint only (doubling it
    there is not detectable), whether a cohort without a benchmark is initial, and a group benchmark's level within
    the game's range (all groups doubled together from 10 to 20 is not detectable; above 20 is rejected)."""
    off, on = real52["ai"]
    nv = la.evidence_not_verified(on)
    assert any("3678" in x and "one checkpoint only" in x for x in nv)
    assert any("group's initial benchmark" in x for x in nv)
    assert any("not identifiable" in x for x in nv)
    up = copy.deepcopy(on)
    sp = up["livelihood"]["52"]["tracked_uids"]["3678"]["staple_per1000"]
    sp["people_with_initial_benchmark"], sp["initial_fixed_benchmark"] = 0, None
    sp["delivered_matched_initial"] = sp["delivered_over_initial_benchmark"] = None
    # R9 (Windows R8 review): removed from the traced row alone, this was a false pass. Every group of this real file
    # has a benchmark for all its people, so a row without one has nowhere to be; 0 benchmark people is legitimate
    # only when the groups agree (see test_r9_valid_partial_basis_world_passes_and_says_what_it_cannot_prove).
    assert any("without an initial benchmark hold 4294 people" in p for p in la.evidence_problems(up, "ON"))


def test_r8_an_empty_traced_row_and_the_domains():
    ev = la._Ev("ON")  # a traced UID whose row has 0 people at stage 3 is written as an empty group with its codes
    la._agg_ev(ev, {"people": 0, "cohorts": 0, "region": "R", "country": "C", "profession": "FARMER",
                    "sol_end": None}, "t", la._TRACK_EXTRA)
    assert ev.probs == []
    la._agg_ev(ev, {"people": 0, "cohorts": 0, "region": "R"}, "t", la._TRACK_EXTRA)
    assert ev.probs


# ---- R9 (Windows R8 review P2): 0-person traced rows, traced rows without an initial benchmark -------------------
@pytest.fixture(scope="module")
def real260(tmp_path_factory):
    """Real 260-week AI-off pair (seed 42) tracing UID 3678 and UID 2682; at week 260 UID 2682 (FRA, Saint-Pierre,
    bureaucrat) has 0 people at stage 3. About 20 s per file."""
    d = tmp_path_factory.mktemp("w260")
    base = ["--weeks", "260", "--long", "--seed", "42", "--no-ai", "--track-uid", "3678", "--track-uid", "2682"]
    off, on = d / "off.json", d / "on.json"
    assert la.main(base + ["--no-audit", "--out", str(off)]) == 0
    assert la.main(base + ["--out", str(on)]) == 0
    return tuple(json.loads(p.read_text(encoding="utf-8")) for p in (off, on))


def test_r9_real_zero_person_traced_row_passes_through_the_cli(tmp_path, real260):
    """R8 rejected this unmodified real file: it demanded the six per-1000 figures of a row with 0 people."""
    off, on = real260
    z = on["livelihood"]["260"]["tracked_uids"]["2682"]
    assert z == {"people": 0, "cohorts": 0, "region": "hist1836.FRA_SAINT_PIERRE", "country": "FRA",
                 "profession": "BUREAUCRAT", "sol_end": z["sol_end"]} and z["sol_end"] is not None
    assert on["livelihood"]["260"]["cohorts_empty_at_stage3"] >= 1
    assert on["livelihood"]["52"]["tracked_uids"]["2682"]["people"] == 1  # alive at week 52, gone by week 260
    assert off["hash"] == on["hash"] and len(on["hash"]) == 261
    out = tmp_path / "p.json"
    (tmp_path / "off.json").write_text(json.dumps(off), encoding="utf-8")
    (tmp_path / "on.json").write_text(json.dumps(on), encoding="utf-8")
    assert la.main(["--parity", str(tmp_path / "off.json"), str(tmp_path / "on.json"), "--out", str(out)]) == 0
    res = json.loads(out.read_text(encoding="utf-8"))
    assert res["pass"] is True and res["problems"] == []
    assert any("tracked_uids.2682: 0 people at stage 3" in x for x in res["not_verified"])


@pytest.mark.parametrize("case", sorted(lpm.CATALOG))
def test_r9_every_case_is_rejected_on_the_real_260_week_pair(tmp_path, real260, case):
    m = _mutated(case, *real260)
    # two checkpoints after week 0 and a real 0-person traced row: every case applies but the R10 intersection cases
    # (a long run has no report for week 51; see test_r10_unknown_split_is_labelled_not_concluded)
    assert m is not None or case.startswith("R10G_intersection")
    if m is None:
        return
    rc, probs = lpm.parity_of(*m, tmp_path)
    assert rc == 1 and probs


@pytest.mark.parametrize("case", [c for c in sorted(lpm.CATALOG) if c.startswith("R9")])
def test_r9_cases_are_rejected_with_the_contradiction_named(tmp_path, real52, real260, case):
    """Windows R8 review: UID 3678's benchmark removed (4,294 -> 0, fields null) passed on the real AI-on week 52, also
    with a wage of 2,000,000, and for two UIDs at 900,000 each; there every group's people all have a benchmark."""
    zero = case[:4] in ("R9X3", "R9X4", "R9X5", "R9X6")
    off, on = real260 if zero else real52["ai"]
    rc, probs = lpm.parity_of(*lpm.CATALOG[case][2](copy.deepcopy(off), copy.deepcopy(on)), tmp_path)
    want = {"R9W1": "without an initial benchmark hold 4294 people", "R9W2": "without an initial benchmark hold",
            "R9W3": "2 traced cohort(s) without an initial benchmark hold 8588 people", "R9W4": "keys missing",
            "R9X1": "plus the unmatched part of", "R9X2": "traced rows have 0 people at stage 3",
            "R9X3": "exactly 0 people and 0 cohorts", "R9X4": "unexpected", "R9X5": "gives region",
            "R9X6": "traced rows have 0 people at stage 3"}[case[:4]]
    assert rc == 1 and any(want in p for p in probs), probs[:3]


def test_r9_valid_partial_basis_world_passes_and_says_what_it_cannot_prove(tmp_path, real52, long_pair, real260):
    """A traced initial cohort without a week-1 benchmark, coherently out of every group: allowed, and listed."""
    for off, on in (real52["ai"], real52["noai"], long_pair, real260):
        a, b = lpm.coherent_partial_basis_pair(off, on)
        rc, probs = lpm.parity_of(a, b, tmp_path)
        assert rc == 0 and probs == [], probs[:3]
        # R11: its country has no unmatched people, so c:q is its matched row (proven, no longer "may be matched or
        # not"); why the cohort has no benchmark is still not in the file and stays listed
        assert any("why they have none (e.g. size 0 at week 1) is not in the file" in x
                   for x in la.evidence_not_verified(b))


@pytest.fixture(scope="module")
def real_two52(tmp_path_factory):
    """The real AI-on 52-week pair tracing UID 3678 (4,294 people) and UID 2758 (15,350), both GBR farmers."""
    d = tmp_path_factory.mktemp("two52")
    base = ["--weeks", "52", "--seed", "42", "--track-uid", "3678", "--track-uid", "2758"]
    assert la.main(base + ["--no-audit", "--out", str(d / "off.json")]) == 0
    assert la.main(base + ["--out", str(d / "on.json")]) == 0
    return tuple(json.loads((d / f).read_text(encoding="utf-8")) for f in ("off.json", "on.json"))


def test_r9_real_two_uid_run_without_benchmarks_is_rejected(tmp_path, real_two52):
    """The real AI-on 52-week run tracing UID 3678 and 2758 (both GBR farmers): passes; both benchmarks removed and
    900,000 wage each (sum 1,800,000 > GBR:FARMER 1,551,659.12) is rejected, as is the removal alone."""
    off, on = real_two52
    assert _parity_of(tmp_path, off, on) == (0, [])
    b = on["livelihood"]["52"]
    assert b["global"]["people"] == b["global"]["staple_per1000"]["people_with_initial_benchmark"] == 21781274
    for wage in (None, 900_000.0):
        x = copy.deepcopy(on)
        for u in ("3678", "2758"):
            v = x["livelihood"]["52"]["tracked_uids"][u]
            lpm._drop_basis(v["staple_per1000"])
            if wage:
                lpm._set_total(v, "wage", wage)
        rc, probs = _parity_of(tmp_path, off, x)
        assert rc == 1 and any("without an initial benchmark hold 19644 people" in p for p in probs), probs[:2]


# ---- R10 (Windows R9 review P2): the country x farmer/other groups, and a grid over where unmatched people are ----
_LEVEL_TEXT = {"world": "but global has only", "country": "but by_country.", "profession": "but farm_vs_other.",
               "intersection": "(stage 3, from report week"}


def _grid_pairs(real52, long_pair, real260):
    return {"52w_ai": real52["ai"], "52w_noai": real52["noai"], "53w_long": long_pair, "260w_noai": real260}


@pytest.mark.parametrize("pair", ["52w_ai", "52w_noai", "53w_long", "260w_noai"])
@pytest.mark.parametrize("case", sorted(lpm.JOINT_GRID))
def test_r10_grid_is_rejected_at_the_short_level(tmp_path, real52, long_pair, real260, pair, case):
    """Unmatched people placed so that exactly one level is short for traced rows without a benchmark (one row or
    two; capacity zero or positive). Each case must be rejected by the people count of that level; a case that needs
    the stage-3 country x farmer/other split is n/a only where the pair has no report for the week before."""
    off, on = _grid_pairs(real52, long_pair, real260)[pair]
    try:
        a, b = lpm.CATALOG[f"R10G_{case}"][2](copy.deepcopy(off), copy.deepcopy(on))
    except lpm.NotApplicable as e:
        assert lpm.JOINT_GRID[case][2] and str(int(lpm.first_cp(on)) - 1) not in on["reports"], str(e)
        return
    rc, probs = lpm.parity_of(a, b, tmp_path)
    level = case.split("_")[0]
    assert rc == 1 and _LEVEL_TEXT[level] in probs[0] and "without an initial benchmark hold" in probs[0], probs[:2]


@pytest.mark.parametrize("pair", ["52w_ai", "52w_noai", "53w_long", "260w_noai"])
@pytest.mark.parametrize("case", [k for k in lpm.VALID if k.startswith("V10")])
def test_r10_coherent_unmatched_rows_pass(tmp_path, real52, long_pair, real260, pair, case):
    """A traced row that really is unmatched (taken out of the matched rows and of every benchmark, at every
    checkpoint), alone or with unmatched people elsewhere, is valid data."""
    off, on = _grid_pairs(real52, long_pair, real260)[pair]
    try:
        a, b = lpm.VALID[case][2](copy.deepcopy(off), copy.deepcopy(on))
    except lpm.NotApplicable:
        assert case == "V10_moved_every_trace" and pair != "260w_noai"
        return
    assert lpm.parity_of(a, b, tmp_path) == (0, [])


@pytest.mark.parametrize("pair", ["53w_long", "260w_noai"])
@pytest.mark.parametrize("case", ["intersection_zero_single", "intersection_short_joint", "country_zero_single"])
def test_r10_unknown_split_is_labelled_not_concluded(tmp_path, real52, long_pair, real260, pair, case):
    """Without a report for the week before, the country x farmer/other split at stage 3 is not identified: an
    intersection-only shortage applied at every checkpoint cannot be concluded and is listed, unless a later
    checkpoint has that report (53-week run: week 53, report 52). A country shortage is still rejected."""
    off, on = _grid_pairs(real52, long_pair, real260)[pair]
    pl, joint, _ = lpm.JOINT_GRID[case]
    b = copy.deepcopy(on)
    lpm.joint_case(pl, joint, False, every=True)(b)
    probs = la.parity_problems(off, b)
    if case.startswith("country"):
        assert probs and _LEVEL_TEXT["country"] in probs[0]
    elif pair == "53w_long":  # week 53 has report 52: identified there
        assert probs and "livelihood[53]" in probs[0] and _LEVEL_TEXT["intersection"] in probs[0], probs[:2]
    else:
        assert probs == []
        assert any("livelihood[52]: country x farmer/other groups at stage 3 not identified" in x
                   for x in la.evidence_not_verified(b))


def test_r10_windows_joint_case_on_the_real_two_uid_run(tmp_path, real_two52):
    """Windows R9 review: UID 2758 unmatched (so GBR x FARMER has 15,350 people without a benchmark), unmatched people
    like UID 3678 placed in another country's farmers and in GBR's other professions (GBR and all farmers then have
    19,644), and UID 3678's benchmark removed in its row: 19,644 > 15,350 must be rejected; each row alone fits."""
    off, on = real_two52
    b = copy.deepcopy(on)
    lpm.move_unmatched(b, "2758")
    v = b["livelihood"]["52"]["tracked_uids"]["3678"]
    for where in ("profession_outside", "country_outside"):
        lpm.slice_unmatched(b, "52", lpm._capacity_row(b, "52", v, where, 4294), 4294, like=v)
    assert lpm.parity_of(off, b, tmp_path) == (0, [])  # coherent so far: 2758 is simply unmatched
    lpm._drop_basis(v["staple_per1000"])
    rc, probs = lpm.parity_of(off, b, tmp_path)
    assert rc == 1 and "hold 19644 people, but GBR x FARMER (stage 3, from report week 51) has only 15350" in probs[0]
    c = copy.deepcopy(on)  # both rows really unmatched: valid
    lpm.move_unmatched(c, "2758")
    lpm.move_unmatched(c, "3678")
    assert lpm.parity_of(off, c, tmp_path) == (0, [])


def test_r10_stage3_split_needs_the_same_countries_and_people(real52):
    off, on = real52["ai"]
    b, prev = on["livelihood"]["52"], on["reports"]["51"]
    split, why = la._stage3_split(b, prev)
    assert why == "" and split["GBR"]["FARMER"][0] == 8477377
    assert la._stage3_split(b, None)[0] is None
    moved = copy.deepcopy(prev)  # a region changing hands in the tick shows as other people per country
    moved["by_country"]["GBR"]["all"]["people"] -= 1
    assert la._stage3_split(b, moved) == (None, "country GBR has other people or cohorts than in the report of the "
                                                "week before")
    gone = copy.deepcopy(prev)
    gone["by_country"]["GBR"]["all"]["people"] = 0
    assert la._stage3_split(b, gone)[0] is None


def test_ledger_money_to_a_cohort_with_zero_people_is_shown_not_dropped():
    """Found in the 2600-week AI-off run: a facility-owning cohort can reach 0 people and still be paid a dividend.
    The account keeps that money in its own bucket so the reconciliation stays exact. Here a test-local copy of the
    game sets one paid cohort to 0 people after the tick; the game itself is not involved."""
    core = SimulationCore.load_scenario(SCEN, seed=42)
    core.step_week()
    st = core.state
    rows = la._ledger_rows(st)
    m = (rows["payee_type"] == il.ENT_POP) & (rows["kind"] == il.DIVIDEND) & (rows["payee_now"] >= 0)
    p = int(rows["payee_now"][m][0])
    st.pop_size[p] = 0
    rep = la.measure(st)
    assert rep["checks"] == []
    assert rep["empty_cohort_rows"] >= 1
    assert rep["ledger_income_to_empty_cohorts"]["dividend"] > 0.0


# R11 (Windows R10 review): country x profession c:q is exactly its matched row when its country, or its profession,
# has no unmatched people. That needs no report for the week before, so it also holds at long-run checkpoints.
_EXACT_TEXT = "(= its matched row: "


def _applied(f, on):
    r = copy.deepcopy(on)
    f(r)
    return r


@pytest.mark.parametrize("pair", ["52w_ai", "52w_noai", "53w_long", "260w_noai"])
@pytest.mark.parametrize("side", lpm.EXACT_SIDES)
@pytest.mark.parametrize("joint", [False, True])
def test_r11_exact_row_is_a_bound_on_every_pair(tmp_path, real52, long_pair, real260, pair, side, joint):
    """One person short in c:q (c and q fully matched, or only one of them: the other has unmatched people elsewhere)
    is rejected by the c:q bound, on every pair with or without a report for the week before; at the boundary
    (exactly enough people without a benchmark) the same file passes."""
    off, on = _grid_pairs(real52, long_pair, real260)[pair]
    short = _applied(lpm.exact_case(-1, side, joint), on)
    probs = la.parity_problems(off, short)
    assert probs and _EXACT_TEXT in probs[0], probs[:2]
    proof = "by_country.GBR has no unmatched people" if side != "profession_zero_only" else \
        "by_profession.FARMER has no unmatched people"
    assert proof in probs[0]
    edge = _applied(lpm.exact_case(0, side, joint), on)
    assert la.parity_problems(off, edge) == []
    assert lpm.parity_of(off, edge, tmp_path) == (0, [])


@pytest.mark.parametrize("pair", ["53w_long", "260w_noai"])
def test_r11_last_checkpoint_without_the_week_before(tmp_path, long_pair, real260, pair):
    """The Windows R10 case (week 2600 of the long AI ON run: 7,830 people > 7,829): only the last checkpoint is
    changed, and the long run has no report for the week before it; the exact c:q bound still applies there."""
    off, on = {"53w_long": long_pair, "260w_noai": real260}[pair]
    last = max((w for w in on["livelihood"] if (on["livelihood"][w]["tracked_uids"].get("3678") or {}).get("people")),
               key=int)
    assert str(int(last) - 1) not in on["reports"] or pair == "53w_long"
    m = _applied(lpm.exact_case(-1, "both_zero", last_only=True), on)
    probs = la.parity_problems(off, m)
    assert probs and f"livelihood[{last}]" in probs[0] and _EXACT_TEXT in probs[0], probs[:2]
    rc, cli = lpm.parity_of(off, m, tmp_path)
    assert rc == 1 and cli


@pytest.mark.parametrize("pair", ["53w_long", "260w_noai"])
def test_r11_both_sides_unmatched_stays_not_verified(tmp_path, long_pair, real260, pair):
    """Neither c nor q is fully matched, and no report for the week before (260w): c:q is not identified, so one person
    short is not concluded but listed (no initial membership of a UID is guessed). Week 53 of the 53-week run has
    report 52, so there the R10 intersection bound rejects it."""
    off, on = {"53w_long": long_pair, "260w_noai": real260}[pair]
    m = _applied(lpm.exact_case(-1, "neither"), on)
    probs = la.parity_problems(off, m)
    if pair == "53w_long":
        assert probs and "livelihood[53]" in probs[0] and _LEVEL_TEXT["intersection"] in probs[0], probs[:2]
    else:
        assert probs == []
        nv = la.evidence_not_verified(m)
        assert any("not identified" in x and "has unmatched people in both its country and its profession" in x
                   for x in nv)
        assert not any(_EXACT_TEXT in x for x in nv)


def test_r11_real_files_settle_every_traced_row(real52, real260):
    """In the real files every person has an initial benchmark, so every traced c:q is exact (its country has no
    unmatched people) and the unmodified files carry no 'not identified' note for traced rows."""
    for off, on in (real52["ai"], real52["noai"], real260):
        assert la.parity_problems(off, on) == []
        assert not any("has unmatched people in both" in x for x in la.evidence_not_verified(on))
