"""ETS-M46-FINAL (closeout R1): the M4-6 1836 initial-data connection candidate (review only, default OFF).

Pins: the candidate files rebuild byte for byte from main's stock files and the hand-registered evidence; population
changes only the three verified states' existing 37 cohort sizes (= the reviewed population candidate R1); resources
add only two known-undeveloped rows of unknown amount at verified map locations and leave the yearly hidden check,
its saves and the split rules as they are; industry creates nothing and keeps the 169 over-cap pairs; every one of
the 1,295 states has a recorded disposition; the real loader reads every variant and the fields that differ are
exactly the intended ones; nothing the game, the packaging, 1957 / 2035 or the Belgium pilot reads changes; the
committed same-seed comparison (baseline / population / resources / industry / combined) is what a fresh run gives.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
BASE = "ff7dbf9464f88dfce098ac5887a46d51f6eefcc0"


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(name, mod)
    spec.loader.exec_module(mod)
    return mod


co = _load("m46_1836_closeout", "tools/m46_1836_closeout.py")
ab = _load("m46_1836_closeout_ab", "tools/m46_1836_closeout_ab.py")


def _j(rel):
    return json.loads((ROOT / rel).read_bytes().decode("utf-8"))


@pytest.fixture(scope="module")
def manifest():
    return _j(co.MANIFEST_OUT)


@pytest.fixture(scope="module")
def disp():
    return _j(co.DISPOSITIONS_OUT)


@pytest.fixture(scope="module")
def committed_ab():
    return _j(ab.OUT_JSON)


# ------------------------------------------------------------------------------------------------ files
def test_candidate_files_rebuild_from_mains_stock_and_the_evidence():
    assert co.check(ROOT) == []


def test_check_accepts_windows_line_endings_and_refuses_edits(monkeypatch):
    real = Path.read_bytes
    ours = {(ROOT / p).resolve() for p in (co.SCENARIO_OUT, co.RESOURCE_OUT, co.DISPOSITIONS_OUT, co.MANIFEST_OUT,
                                           co.AUDIT_EXTRACT, *co.EVIDENCE.values())}

    def crlf(self):
        data = real(self)
        return data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n") if self.resolve() in ours else data

    monkeypatch.setattr(Path, "read_bytes", crlf)
    assert co.check(ROOT) == []
    target = (ROOT / co.RESOURCE_OUT).resolve()

    def edited(self):
        data = real(self)
        return data.replace(b'"amount": null', b'"amount": 0', 1) if self.resolve() == target else data

    monkeypatch.setattr(Path, "read_bytes", edited)
    assert any("바이트가 다릅니다" in p for p in co.check(ROOT))


def test_evidence_is_marked_not_reread_and_holds_are_recorded():
    pop, res, ind = (_j(co.EVIDENCE[d]) for d in ("population", "resources", "industry"))
    for ev in (pop, res, ind):
        assert ev["reread_here"] is False and "NOT re-read" in ev["note"]
    assert [(a["state_code"], a["people"], a["engine_people_expected"]) for a in pop["apply"]] == [
        ("hist1836.FRA_BOURBON", 108538, 108540), ("hist1836.GBR_UPPER_CANADA", 374099, 374100),
        ("hist1836.GBR_NEWFOUNDLAND", 73705, 73700)]
    (guam,) = pop["hold"]
    assert (guam["state_uid"], guam["figure"]) == (1518607254, 7241) and "HOLD" in guam["reason"]
    (cher,) = pop["no_add"]
    assert cher["figure"] == 18335 and sorted(cher["overlapping_states"]) == sorted(
        ["hist1836.USA_GEORGIA", "hist1836.USA_NORTH_CAROLINA", "hist1836.USA_TENNESSEE", "hist1836.USA_ALABAMA"])
    assert [h["state_code"] for h in res["hold"]] == ["hist1836.GBR_ASSAM"]
    assert [h["state_code"] for h in res["record_only"]] == ["hist1836.USA_MISSOURI"]
    assert {d["state_code"]: d["decision"] for d in ind["decisions"]} == {
        "hist1836.GBR_VAN_DIEMENS_LAND": "no_facility", "hist1836.GBR_MALACCA": "candidate_record_only",
        "hist1836.GBR_MAURITIUS": "hold"}


# ------------------------------------------------------------------------------------------------ population
def test_population_is_the_reviewed_candidate_three_states_37_cohorts():
    stock = _j(co.STOCK_REL)
    cand = _j(co.SCENARIO_OUT)
    assert co._sha((ROOT / co.SCENARIO_OUT).read_bytes().replace(b"\r\n", b"\n")) == co.POP_CANDIDATE_RAW_SHA256
    paths = co.changed_paths(stock, cand)
    assert len(paths) == 37 and all(p.endswith("/size") and "/pops[" in p for p in paths)
    by_s, by_c = ({r["code"]: r for r in x["regions"]} for x in (stock, cand))
    for code, people in (("hist1836.FRA_BOURBON", 108540), ("hist1836.GBR_UPPER_CANADA", 374100),
                         ("hist1836.GBR_NEWFOUNDLAND", 73700)):
        assert sum(p["size"] for p in by_c[code]["pops"]) * 10 == people
        assert [p["id"] for p in by_c[code]["pops"]] == [p["id"] for p in by_s[code]["pops"]]
        for k in ("buildings", "stockpiles", "owner_country", "market"):
            assert by_c[code][k] == by_s[code][k]
    for k in ("countries", "markets", "edges", "scenario_id"):
        assert cand[k] == stock[k]


def test_redistribute_and_rounding_rules():
    assert co.redistribute([(5, 1), (3, 1), (9, 1)], 101, 100) == [34, 34, 33]
    assert co.unit_rules(73705, 10) == {"floor": 7370, "half_up": 7371, "generator": 7370, "exact_half": True}
    with pytest.raises(co.CloseoutError):
        co.redistribute([(1, 50), (2, 50)], 99, 100)


# ------------------------------------------------------------------------------------------------ resources
def test_resources_add_two_known_undeveloped_rows_only(manifest):
    from game.history import resource_discovery as rd

    official, cand = _j(co.RESOURCE_REL), _j(co.RESOURCE_OUT)
    assert cand["deposits"][:len(official["deposits"])] == official["deposits"]
    new = cand["deposits"][len(official["deposits"]):]
    assert [(r["deposit_id"], r["parts"][0]["state_uid"], r["parts"][0]["state_code"]) for r in new] == [
        ("ets36_south_cape", 421416898, "hist1836.GBR_VAN_DIEMENS_LAND"),
        ("ets36_goodna_ipswich", 37335339, "hist1836.GBR_MORETON_BAY")]
    for r in new:
        assert r["status"] == rd.KNOWN and r["amount"] is None and r["amount_unit"] is None
        assert "production_basis" not in r and "discovery" not in r and r["parts"][0]["share"] == 1.0
        assert r["evidence"]["status"] == "sourced" and all(u.startswith("https://") for u in r["evidence"]["ref"])
    states = rd.binding_states()
    assert rd.contract_errors(cand, {u: s["code"] for u, s in states.items()}) == []
    for chk in manifest["resources"]["location_checks"]:
        assert chk["points"] and all(p["ok"] for p in chk["points"])
    assert "ets36_plunkett" in {r["deposit_id"] for r in official["deposits"]}  # separate rows, same state


def test_location_check_rejects_a_point_outside_the_state():
    (pt,) = co.location_check([{"name": "Hobart", "lat": -42.88, "lon": 147.33}], "hist1836.GBR_MORETON_BAY")
    assert pt["ok"] is False and pt["state"] == "hist1836.GBR_VAN_DIEMENS_LAND"


def test_split_and_merge_keep_totals_and_unknown_stays_unknown():
    """Province rights / state split and re-merge: an integer amount splits exactly and sums back; null stays null."""
    from game.history import resource_discovery as rd

    parts = [{"state_uid": 1, "state_code": "a", "share": 0.37}, {"state_uid": 2, "state_code": "b", "share": 0.63}]
    for amount in (0, 1, 999, 10 ** 15 + 7):
        split = rd.split_amount(amount, parts)
        assert sum(split) == amount
        assert rd.split_amount(sum(split), [{"state_uid": 1, "state_code": "a", "share": 1.0}]) == [amount]
    assert rd.split_amount(None, parts) == [None, None]


def test_yearly_hidden_check_and_its_records_do_not_change():
    """The two new known rows do not move the hidden deposit's yearly draw: same records after three years."""
    out = {}
    for v in ("baseline", "resource_only"):
        core = co.load_core(v, 1000)
        for _ in range(157):
            core.step_week()
        out[v] = core.state.m46_resources["records"]
    assert out["baseline"] == out["resource_only"] and set(out["baseline"]) == {"ets36_oignies"}


# ------------------------------------------------------------------------------------------------ industry / dispositions
def test_industry_creates_nothing_and_keeps_the_over_cap_pairs(manifest):
    stock, cand = _j(co.STOCK_REL), _j(co.SCENARIO_OUT)
    assert [r["buildings"] for r in cand["regions"]] == [r["buildings"] for r in stock["regions"]]
    assert co.legacy_over_cap(stock) == (169, 5056)
    assert manifest["industry"]["new_levels"] == 0 and manifest["industry"]["legacy_over_cap_pairs"] == 169


def test_every_one_of_the_1295_states_has_a_disposition(disp):
    from game.history import resource_discovery as rd

    states = rd.binding_states()
    rows = {r["state_uid"]: r for r in disp["rows"]}
    assert (disp["states"], disp["play_states"], disp["readonly_states"]) == (1295, 178, 1117)
    assert set(rows) == set(states)
    for uid, r in rows.items():
        assert r["state_code"] == states[uid]["code"] and r["link"] == states[uid]["link"]
        for dom in ("population", "resources", "industry"):
            assert r[dom]["action"] and r[dom]["reason"].strip()
        if r["link"] == "readonly":  # unknown is null, never 0
            assert r["population"]["stock_people"] is None and r["industry"]["facility_levels"] is None
        assert r["industry"]["new_levels"] == 0
    assert disp["counts"]["population"] == {"game:applied": 3, "game:isolated_review": 175, "readonly:hold": 1,
                                            "readonly:readonly_unchanged": 1116}
    assert rows[1518607254]["population"]["action"] == "hold"
    assert disp["counts"]["resources"]["game:added_known_undeveloped"] == 2
    assert sum(v for k, v in disp["counts"]["industry"].items()) == 1295
    assert disp["legacy_over_cap_pairs"] == 169
    grid = [r for r in disp["rows"] if r["population"]["audit_status"] == "grid_estimate" and r["link"] == "game"]
    assert grid and all(r["population"]["action"] == "isolated_review" and "자동 적용 금지" in r["population"]["reason"]
                        for r in grid)


def test_audit_extract_matches_the_audit_commit_when_present():
    fresh = co.audit_extract_from_git(ROOT)
    if fresh is None:
        pytest.skip("감사 R4 커밋이 이 체크아웃에 없음")
    assert _j(co.AUDIT_EXTRACT) == fresh and len(fresh["rows"]) == 1295


# ------------------------------------------------------------------------------------------------ real loader
def _fields(st) -> dict:
    return ab._field_digest(st)


@pytest.mark.parametrize("variant,want", [("pop_only", ["pop_size"]), ("resource_only", ["m46_resources"]),
                                          ("industry_only", []), ("combined", ["m46_resources", "pop_size"])])
def test_real_loader_only_the_intended_fields_differ(variant, want):
    base = _fields(co.load_core("baseline", 1000).state)
    got = _fields(co.load_core(variant, 1000).state)
    assert sorted(k for k in base if base[k] != got[k]) == want


def test_off_by_default_resources_and_flags():
    from game.core.engine import SimulationCore

    off_stock = SimulationCore.load_scenario(str(ROOT / co.STOCK_REL), seed=1000)
    off_cand = co.load_core("combined", 1000, resources=False)
    assert off_stock.state.m46_resources == {} and off_cand.state.m46_resources == {}
    a, b = _fields(off_stock.state), _fields(off_cand.state)
    assert sorted(k for k in a if a[k] != b[k]) == ["pop_size"]
    on = co.load_core("combined", 1000).state.m46_resources
    assert {"ets36_south_cape", "ets36_goodna_ipswich"} <= set(on["defs"])


def test_nothing_the_game_or_packaging_reads_changes():
    for base in ("game", "build"):
        for p in (ROOT / base).rglob("*.py"):
            t = p.read_text(encoding="utf-8")
            assert "m46_1836_closeout" not in t and "review/m46" not in t, p
    for f in (".github/workflows/ci.yml", "build/build_windows.ps1"):
        t = (ROOT / f).read_text(encoding="utf-8")
        assert "review" not in "".join(line for line in t.splitlines() if "add-data" in line)


# BASE still pins the historical experiment. The integration guards use main after PR 29.
INTEGRATION_MAIN = "d16833a640f0805ba192788cd2a063088c80b523"


def _git_diff(base, paths):
    if shutil.which("git") is None:
        pytest.skip("git 없음")
    if subprocess.run(["git", "cat-file", "-e", f"{base}^{{commit}}"], cwd=ROOT, capture_output=True).returncode:
        pytest.skip(f"{base[:7]} 커밋이 이 체크아웃에 없음")
    res = subprocess.run(["git", "diff", "--name-only", base, "--", *paths], cwd=ROOT, capture_output=True, text=True)
    assert res.returncode == 0
    return res.stdout.strip()


# ETS-M46-R2-23: the only game files allowed to differ from main are the three of fixes #1-#3 (resource tab sizing,
# the save guidance text and the tab without evidence lines); everything else stays main's byte for byte.
R2_23_GAME_FILES = {"game/history/resource_discovery.py", "game/ui/panels/region_inspector.py", "game/ui/wrap_fit.py"}


def test_defaults_1957_2035_belgium_and_engine_are_mains():
    assert _git_diff(INTEGRATION_MAIN, ["build", "data", "assets", ".github", ".gitattributes", "pyproject.toml",
                            "tools/build_scenario_1836.py", "tools/run_headless.py"]) == ""
    changed = set(_git_diff(INTEGRATION_MAIN, ["game"]).split())
    untracked = subprocess.run(["git", "ls-files", "--others", "--exclude-standard", "--", "game"], cwd=ROOT,
                               capture_output=True, text=True).stdout.split()
    assert changed | set(untracked) <= R2_23_GAME_FILES


def test_start_dialog_and_window_on_the_combined_candidate(monkeypatch):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    from game.ui.country_select import CountrySelectDialog
    from game.ui.main_window import MainWindow

    stock_dlg = CountrySelectDialog(scenario_path=ROOT / co.STOCK_REL)
    assert all("review" not in str(stock_dlg._scen_combo.itemData(i)) for i in range(stock_dlg._scen_combo.count()))
    for k, v in co._resource_env("combined").items():
        monkeypatch.setenv(k, v)
    scen, _ = co.variant_files("combined")
    win = MainWindow(str(scen), player_country_id=0, start_worker=False)
    st = win.worker._core.state
    assert {"ets36_south_cape", "ets36_goodna_ipswich"} <= set(st.m46_resources["defs"])
    r = st.region_code_to_idx["hist1836.GBR_NEWFOUNDLAND"]
    assert int(st.pop_size[st.pop_region_id == r].sum()) == 7370
    for w in (win, stock_dlg):
        w.close()


def test_save_resume_command_in_a_temporary_folder(tmp_path):
    r = co.save_resume("combined", 1000, False, workdir=tmp_path)
    assert r["w4_equal"] and r["w52_equal"] and r["resources_on"] and r["refused_by_official_data_session"] is True
    assert Path(r["save"]).parent == tmp_path / "saves"


# ------------------------------------------------------------------------------------------------ A / B comparison
def test_committed_comparison_claims(committed_ab):
    res = committed_ab
    assert res["base_main_sha"] == BASE and res["variants"] == list(co.VARIANTS)
    assert sorted(res["runs"]) == sorted(f"seed{s}_{m}" for s in (42, 777, 1000) for m in ("ai_off", "ai_on"))
    for key, e in res["runs"].items():
        vs = e["vs_baseline"]
        assert vs["industry_only"]["init_fields_differ"] == []
        assert vs["resource_only"]["init_fields_differ"] == ["m46_resources"]
        assert vs["pop_only"]["init_fields_differ"] == ["pop_size"]
        assert vs["combined"]["init_fields_differ"] == ["m46_resources", "pop_size"]
        for v, cmp_ in vs.items():
            for w, d in cmp_["weeks"].items():
                assert d["total_money"] == 0 and d["same_rng_state"]
                assert d["jobs"]["rows_differ"] == 0  # no job is created or lost in 52 weeks
                if v == "industry_only":
                    assert d["same_state_hash"] and d["world_people"] == 0
                if v == "resource_only":  # shown only: no economic effect
                    for k in ("markets_price", "stockpiles", "pop_cash", "people", "treasury", "investment_pool"):
                        assert d[k]["differ"] == 0, (key, w, k)
                if v in ("pop_only", "combined"):
                    assert d["people"]["rows_differ"] == (3 if w == "0" else d["people"]["rows_differ"])
            assert cmp_["weeks"]["0"]["markets_price"]["differ"] == 0
        for lg in e["ledger"].values():
            assert lg["money_residual_max"] < 1e-3 and lg["goods_residual_max"] < 1e-3
            assert lg["minted"] == 0 and lg["burned"] == 0
        assert vs["pop_only"]["weeks"]["0"]["world_people"] == 16340
    for mode in ("ai_off", "ai_on"):
        for v, r in res["save"][mode].items():
            assert r["w4_equal"] and r["w52_equal"] and r["resources_on"]
            assert r["refused_by_official_data_session"] is (True if v in ("resource_only", "combined") else None)
        lg = res["long"][mode]
        assert all(d["total_money"] == 0 for d in lg["vs_baseline"]["weeks"].values())
        assert all(x["minted"] == 0 and x["burned"] == 0 for x in lg["ledger"].values())
    o = res["save"]["original_save"]
    assert o["bytes_unchanged"] and o["opens_as_stock_w4"] and o["is_normal_format6"] and o["repo_saves_unchanged"]


def test_committed_table_is_rendered_from_the_committed_json(committed_ab):
    assert (ROOT / ab.OUT_TABLE).read_bytes().decode("utf-8").replace("\r\n", "\n") == ab.table(committed_ab)


def test_fresh_main_seed_run_matches_committed(committed_ab):
    """Seed 1000, AI off: a fresh real-engine run of three variants gives the committed values (floats 1e-9)."""
    want = json.loads(json.dumps(committed_ab["runs"]["seed1000_ai_off"]["points"]))
    for v in ("baseline", "pop_only", "resource_only"):
        got = json.loads(json.dumps(ab.strip(ab.run(co, v, 1000, False))["points"]))
        assert ab._approx_equal(want[v], got) == [], v


@pytest.mark.slow
def test_full_comparison_rebuild_matches_committed():
    assert ab.check(ROOT) == []
