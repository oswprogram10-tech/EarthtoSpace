"""ETS-M46-1836-POP-CANDIDATE-R1: review-only 1836 population candidate (three states, cohort sizes only).

Pins: the candidates rebuild byte for byte from main's stock file; only the 37 existing cohort sizes of Bourbon,
Upper Canada and Newfoundland change (largest remainder, ids kept, exact totals); the real loader builds a SimState
that differs from stock in pop_size only; nothing the game or the packaging reads changes; the committed same-seed
comparison (food, rationing, wages, employment, cash, stockpiles, money, population, ledgers, save / resume,
original-save isolation, annual resource discovery) is what a fresh run gives.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from game.core.engine import SimulationCore

ROOT = Path(__file__).resolve().parents[1]
BASE = "ff7dbf9464f88dfce098ac5887a46d51f6eefcc0"


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


pc = _load("m46_1836_pop_candidate", "tools/m46_1836_pop_candidate.py")
ab = _load("m46_1836_pop_candidate_ab", "tools/m46_1836_pop_candidate_ab.py")
STOCK = ROOT / pc.STOCK_REL
GEN, HALF = pc.candidate_path("generator_tie"), pc.candidate_path("half_up_tie")


@pytest.fixture(scope="module")
def manifest():
    return json.loads((ROOT / pc.MANIFEST_PATH).read_bytes().decode("utf-8"))


@pytest.fixture(scope="module")
def committed_ab():
    return json.loads((ROOT / ab.OUT_JSON).read_bytes().decode("utf-8"))


def _records(manifest, variant):
    return {r["state_code"]: r for r in manifest["variants"][variant]["targets"]}


# ------------------------------------------------------------------------------------------------ candidate files
def test_candidates_and_manifest_rebuild_from_mains_stock():
    assert pc.check(ROOT) == []


def test_check_accepts_windows_line_endings_and_refuses_edits(monkeypatch):
    real = Path.read_bytes
    files = {GEN, HALF, ROOT / pc.MANIFEST_PATH}

    def crlf(self):
        data = real(self)
        return data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n") if self in files else data

    monkeypatch.setattr(Path, "read_bytes", crlf)
    assert pc.check(ROOT) == []

    def edited(self):
        data = real(self)
        return data.replace(b'"size": ', b'"size": 1', 1) if self == GEN else data

    monkeypatch.setattr(Path, "read_bytes", edited)
    assert any("바이트가 다릅니다" in p for p in pc.check(ROOT))


def test_only_the_named_cohort_sizes_change(manifest):
    stock = json.loads(STOCK.read_text(encoding="utf-8"))
    for variant, path in (("generator_tie", GEN), ("half_up_tie", HALF)):
        cand = json.loads(path.read_text(encoding="utf-8"))
        paths = pc.changed_paths(stock, cand)
        recs = list(_records(manifest, variant).values())
        assert set(paths) == pc.expected_paths(stock, recs) and len(paths) == 37
        assert all(p.endswith("/size") and "/pops[" in p for p in paths)
        assert cand["scenario_id"] == stock["scenario_id"] == "scenario_1836"
        by = {r["code"]: r for r in cand["regions"]}
        for r in recs:
            ids = [p["id"] for p in by[r["state_code"]]["pops"]]
            assert ids == [c["pop_id"] for c in r["cohorts"]]
            assert sum(p["size"] for p in by[r["state_code"]]["pops"]) == r["engine_units"]
        assert manifest["variants"][variant]["changed_cohorts"] == 37 == manifest["variants"][variant]["cohorts_listed"]


def test_targets_units_and_rounding_are_recorded_apart(manifest):
    g, h = _records(manifest, "generator_tie"), _records(manifest, "half_up_tie")
    bo, uc, nf = (g["hist1836." + c] for c in ("FRA_BOURBON", "GBR_UPPER_CANADA", "GBR_NEWFOUNDLAND"))
    assert (bo["raw_people"], bo["engine_units"], bo["engine_people"], bo["engine_minus_raw_people"]) == (108538, 10854, 108540, 2)
    assert (uc["raw_people"], uc["engine_units"], uc["engine_people"], uc["engine_minus_raw_people"]) == (374099, 37410, 374100, 1)
    assert (nf["raw_people"], nf["engine_units"], nf["engine_people"], nf["engine_minus_raw_people"]) == (73705, 7370, 73700, -5)
    assert nf["unit_rules"] == {"floor": 7370, "half_up": 7371, "generator": 7370, "exact_half": True}
    assert h["hist1836.GBR_NEWFOUNDLAND"]["engine_units"] == 7371 and h["hist1836.GBR_NEWFOUNDLAND"]["engine_people"] == 73710
    for c in ("hist1836.FRA_BOURBON", "hist1836.GBR_UPPER_CANADA"):
        assert g[c]["engine_units"] == h[c]["engine_units"] and g[c]["cohorts"] == h[c]["cohorts"]
    assert bo["date"] == "1836-12-31" and "proxy" in bo["date_use"] and bo["raw_formula"] == "36803+69296+1346+1093"
    for r in (bo, uc, nf):
        assert r["sources"] and all(s.startswith("https://") for s in r["sources"]) and r["jurisdiction"]
        assert (r["stock_people"], r["engine_minus_stock_people"]) == (
            {"hist1836.FRA_BOURBON": 100000, "hist1836.GBR_UPPER_CANADA": 370000,
             "hist1836.GBR_NEWFOUNDLAND": 70000}[r["state_code"]], r["engine_people"] - r["stock_people"])


def test_the_one_more_newfoundland_unit_moves_three_cohorts(manifest):
    """Largest remainder is not monotone: one more unit in total moves three cohorts, one of them down (disclosed)."""
    g = _records(manifest, "generator_tie")["hist1836.GBR_NEWFOUNDLAND"]["cohorts"]
    h = _records(manifest, "half_up_tie")["hist1836.GBR_NEWFOUNDLAND"]["cohorts"]
    moved = {(a["pop_id"], a["profession"], a["after"], b["after"]) for a, b in zip(g, h) if a["after"] != b["after"]}
    assert moved == {(646, "MACHINIST", 507, 508), (3678, "FARMER", 4464, 4465), (3700, "CLERGYMAN", 30, 29)}


def test_redistribute_rules():
    assert pc.redistribute([(5, 1), (3, 1), (9, 1)], 101, 100) == [34, 34, 33]  # ties to the smaller ids
    a = pc.redistribute([(1, 7), (2, 13), (3, 80)], 1007, 100)
    b = pc.redistribute([(3, 80), (1, 7), (2, 13)], 1007, 100)
    assert dict(zip((1, 2, 3), a)) == dict(zip((3, 1, 2), b))
    for args in (([(1, 1), (2, 999)], 150), ([(1, 50), (2, 50)], 99), ([(1, 5), (1, 5)], 200), ([], 200)):
        with pytest.raises(pc.CandidateError):
            pc.redistribute(args[0], args[1], 100)
    assert pc.unit_rules(374099, 10) == {"floor": 37409, "half_up": 37410, "generator": 37410, "exact_half": False}


# ------------------------------------------------------------------------------------------------ the real loader
def _fields_differing(sa, sb) -> list[str]:
    def eq(a, b):
        if isinstance(a, np.ndarray) or isinstance(b, np.ndarray):
            return (isinstance(a, np.ndarray) and isinstance(b, np.ndarray) and a.dtype == b.dtype
                    and a.shape == b.shape and bool(np.array_equal(a, b, equal_nan=a.dtype.kind in "fc")))
        if isinstance(a, dict) and isinstance(b, dict):
            return a.keys() == b.keys() and all(eq(a[k], b[k]) for k in a)
        if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
            return len(a) == len(b) and all(eq(x, y) for x, y in zip(a, b))
        return type(a) is type(b) and a == b
    va, vb = vars(sa), vars(sb)
    return sorted(k for k in set(va) | set(vb) if k not in va or k not in vb or not eq(va[k], vb[k]))


@pytest.mark.parametrize("path", [GEN, HALF], ids=["generator_tie", "half_up_tie"])
def test_real_loader_reads_candidate_and_only_pop_size_differs(path):
    a = SimulationCore.load_scenario(str(STOCK), seed=1000).state
    b = SimulationCore.load_scenario(str(path), seed=1000).state
    assert _fields_differing(a, b) == ["pop_size"]
    changed = sorted(int(a.pop_id[i]) for i in np.nonzero(a.pop_size != b.pop_size)[0])
    assert len(changed) == 37
    assert a.total_system_money() == b.total_system_money()
    # resource discovery opt-in loads the same on the candidate (scenario id kept)
    rb = SimulationCore.load_scenario(str(path), seed=1000, resource_discovery=True).state
    assert rb.m46_resources


def test_nothing_the_game_or_packaging_reads_changes():
    for base in ("game", "build"):
        for p in (ROOT / base).rglob("*.py"):
            t = p.read_text(encoding="utf-8")
            assert "m46_1836_pop_candidate" not in t and "review/m46" not in t, p
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    ps1 = (ROOT / "build/build_windows.ps1").read_text(encoding="utf-8")
    for text in (ci, ps1):
        assert "review" not in "".join(line for line in text.splitlines() if "add-data" in line)
    assert not list((ROOT / "data").rglob("*pop_candidate*"))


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


def test_runtime_defaults_saves_belgium_and_bindings_are_mains():
    # The only runtime delta from PR 29 is the separately integrated R2-23 closeout.
    # Pin every allowed blob, so even a population edit within one of these files fails.
    closeout = {
        "game/history/resource_discovery.py": "4efb48c5890f44fb9195542cc98616d159f14f88",
        "game/ui/panels/region_inspector.py": "975656189d32be0b8c9604f2e5f0f12a14bcf85a",
        "game/ui/wrap_fit.py": "ad69e0d31fc3c493fbe5968c321d0ac5f09fb7c1",
    }
    assert set(_git_diff(INTEGRATION_MAIN, ["game"]).splitlines()) == set(closeout)
    for path, blob in closeout.items():
        assert subprocess.check_output(["git", "hash-object", "--path=" + path, path], cwd=ROOT, text=True).strip() == blob
    assert _git_diff(INTEGRATION_MAIN, ["build", "data", "assets", ".github", ".gitattributes", "pyproject.toml",
                            "tools/build_scenario_1836.py", "tools/run_headless.py"]) == ""


def test_start_dialog_and_window_on_the_candidate(monkeypatch):
    """UI smoke (offscreen): the stock dialog does not offer the candidate; the window opens on it (not the launcher)."""
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    from game.ui.country_select import CountrySelectDialog
    from game.ui.main_window import MainWindow

    stock_dlg = CountrySelectDialog(scenario_path=STOCK)
    offered = [stock_dlg._scen_combo.itemData(i) for i in range(stock_dlg._scen_combo.count())]
    assert all("review" not in str(p) for p in offered)
    dlg = CountrySelectDialog(scenario_path=GEN)
    assert [dlg._scen_combo.itemData(i) for i in range(dlg._scen_combo.count())] == [str(GEN)]
    win = MainWindow(str(GEN), player_country_id=0, start_worker=False)
    st = win.worker._core.state
    r = st.region_code_to_idx["hist1836.GBR_NEWFOUNDLAND"]
    assert int(st.pop_size[st.pop_region_id == r].sum()) == 7370
    for w in (win, dlg, stock_dlg):
        w.close()


# ------------------------------------------------------------------------------------------------ A / B comparison
def test_committed_comparison_shows_the_differences(committed_ab):
    res = committed_ab
    assert res["base_main_sha"] == BASE and res["checkpoints"] == [0, 4, 13, 52]
    assert sorted(res["runs"]) == sorted(f"seed{s}_{m}" for s in (42, 777, 1000) for m in ("ai_off", "ai_on"))
    for key, entry in res["runs"].items():
        for name, w0 in (("B_generator_tie", 16340), ("B_half_up_tie", 16350)):
            d = entry[name]["diff_vs_A"]
            assert d["0"]["world_people"] == w0
            for w in ("0", "4", "13", "52"):
                assert d[w]["total_money"] == 0  # money: the same closed amount
                for c in res["targets"]:
                    s = d[w]["states"][c]
                    assert s["employed_units"] == 0 and s["buildings"] == 0 and s["building_levels"] == 0
                    assert s["cohorts_short"] == 0
                    assert s["food_fill"] in (None, 0) or abs(s["food_fill"]) < 1e-9
            assert all(entry[name]["other_states"][w]["people_differ"] == 0 for w in ("4", "13", "52"))
            assert entry[name]["other_states"]["52"]["cash_differ"] > 0  # market spill-over is shown, not hidden
        for lg in entry["ledger"].values():
            assert lg["money_residual_max"] < 1e-3 and lg["goods_residual_max"] < 1e-3
    for mode, sr in res["save_resume"].items():
        for name in ("B_generator_tie", "B_half_up_tie"):
            assert all(sr[name][k] for k in ("w4_equal_after_load", "w13_equal", "w52_equal", "differs_from_stock_w4"))
        assert sr["original_save"]["bytes_unchanged"] and sr["original_save"]["opens_as_stock_w4"]
        assert sr["original_save"]["repo_saves_unchanged"]
    rd = res["resource_discovery"]
    assert rd["A_errors"] == [] and rd["judged_through_year"] == 1839
    for name in ("B_generator_tie", "B_half_up_tie"):
        assert rd[name]["same_records_as_A"] and rd[name]["same_judged_year"] and rd[name]["errors"] == []


def test_committed_table_is_rendered_from_the_committed_json(committed_ab):
    assert (ROOT / ab.OUT_TABLE).read_bytes().decode("utf-8").replace("\r\n", "\n") == ab.table(committed_ab)


def test_fresh_main_seed_run_matches_committed(committed_ab):
    """Seed 1000, AI off and on: a fresh real-engine run gives the committed values (floats to 1e-9 relative)."""
    paths = ab.scenarios(ROOT)
    for mode in ("ai_off", "ai_on"):
        fresh = {n: ab.run(p, 1000, mode == "ai_on", pc.TARGET_CODES) for n, p in paths.items()}
        pts = json.loads(json.dumps({n: r["points"] for n, r in fresh.items()}))
        for n in pts:
            for w in pts[n].values():
                w.pop("state_hash")
        want = json.loads(json.dumps(committed_ab["runs"][f"seed1000_{mode}"]["points"]))
        for n in want:
            for w in want[n].values():
                w.pop("state_hash")
        assert ab._approx_equal(want, pts) == []


@pytest.mark.slow
def test_full_comparison_rebuild_matches_committed():
    assert ab.check(ROOT) == []
