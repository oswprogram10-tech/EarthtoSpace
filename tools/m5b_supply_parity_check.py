"""ETS-M5B-SHACKLETON-SUPPLY-R1: the supply panel changes nothing — compare checkouts (main vs this branch) and the
switch (OFF vs ON) on the same weekly loop the window's worker runs (AI for every other country, step, StateDiff).
It also saves at half time, reopens the save and plays on (the final hash must equal the uninterrupted run's).

For 1836, 1957 and 2035 (seed 42 unless --seed): per week the state hash and, for the lunar base and the LEO hub, a
digest of stockpiles, local goods (power, O2, H2O...), settled cargo and the ledger rows that touch them; at the end the
save file's bytes (sha256). With --ui it also reads the region window offscreen (no worker thread) for Kennedy,
Tranquillitatis, Mars, the LEO hub and Shackleton: title, overview, tables, visible tabs.

    .venv\\Scripts\\python tools/m5b_supply_parity_check.py --json off.json
    $env:ETS_M5B_SUPPLY_PANEL="1"; .venv\\Scripts\\python tools/m5b_supply_parity_check.py --json on.json
    .venv\\Scripts\\python tools/m5b_supply_parity_check.py --root ..\\ets_main --json main.json   (a main checkout)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--json", required=True)
ap.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
ap.add_argument("--seed", type=int, default=42)
ap.add_argument("--weeks", type=int, default=60)
ap.add_argument("--ui", action="store_true")
args = ap.parse_args()
ROOT = Path(args.root).resolve()
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

import numpy as np  # noqa: E402

from game.ai.controller import evaluate_all_ai_countries  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.persistence import save_simulation  # noqa: E402
from game.core.state_diff import build_state_diff  # noqa: E402

SITES = ("luna_shackleton", "earth_leo_hub")
ESC = ("escrow_cargo_id", "escrow_status", "escrow_good_id", "escrow_qty", "escrow_eta_week", "escrow_origin_region",
       "escrow_dest_region", "escrow_current_hop", "escrow_waiting_window")


def _h(*arrs) -> str:
    m = hashlib.sha256()
    for a in arrs:
        m.update(np.ascontiguousarray(np.asarray(a)).tobytes())
    return m.hexdigest()[:16]


def site_digest(st) -> dict:
    out = {}
    for code in SITES:
        if code not in st.region_code_to_idx:
            continue
        r = int(st.region_code_to_idx[code])
        rows = np.flatnonzero((st.escrow_dest_region == r) | (st.escrow_origin_region == r))
        out[code] = {"stock": _h(st.region_stockpile[r]), "local": _h(st.region_local_goods[r]),
                     "settled": int(st.escrow_settled_count_by_region[r]),
                     "ledger": _h(*[getattr(st, f)[rows] for f in ESC]),
                     "o2": round(float(st.region_stockpile[r, 10]), 6), "power": round(float(st.region_local_goods[r, 2, 0]), 6)}
    return out


def _week(core) -> object:
    n_c = int(core.state.country_id.shape[0])
    snap = core.create_snapshot()
    cmds = evaluate_all_ai_countries(snap, [c for c in range(n_c) if c != 0])
    if cmds:
        core.enqueue_commands(cmds)
    core.step_week()
    return build_state_diff(core, player_country_id=0)


def resume(scenario: str) -> dict:
    """Save at half time, reopen, play on: the same final hash as the uninterrupted run."""
    from game.core.persistence import load_simulation

    half = args.weeks // 2
    core = SimulationCore.load_scenario(ROOT / "data" / scenario, seed=args.seed)
    for _ in range(half):
        _week(core)
    with tempfile.TemporaryDirectory() as tmp:
        p = save_simulation(core, Path(tmp) / "half.sgs")
        core2 = load_simulation(p)
    for _ in range(args.weeks - half):
        _week(core2)
    return {"saved_at": half, "final_hash_after_reopen": core2.state.compute_state_hash()[:16]}


def run(scenario: str) -> dict:
    core = SimulationCore.load_scenario(ROOT / "data" / scenario, seed=args.seed)
    weeks = []
    supply_built = 0
    for _ in range(args.weeks):
        d = _week(core)
        supply_built += int(getattr(d, "supply", None) is not None)
        weeks.append({"week": int(core.state.current_week), "hash": core.state.compute_state_hash()[:16],
                      "sites": site_digest(core.state)})
    with tempfile.TemporaryDirectory() as tmp:
        p = save_simulation(core, Path(tmp) / "s.sgs")
        save_sha = hashlib.sha256(Path(p).read_bytes()).hexdigest()[:16]
    return {"weeks": weeks, "final_hash": weeks[-1]["hash"], "save_sha": save_sha, "supply_built_weeks": supply_built,
            **resume(scenario)}


def ui_texts() -> dict:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    _app = QApplication.instance() or QApplication([])
    from game.ui.main_window import MainWindow

    w = MainWindow(str(ROOT / "data" / "scenario_2035.json"), player_country_id=0, start_worker=False)
    out = {}
    try:
        for _ in range(3):
            w._on_state_diff(w.worker._execute_one_week(True, 1, 0))
        insp = w.region_inspector
        tbl = lambda t: [[t.item(r, c).text() if t.item(r, c) else "" for c in range(t.columnCount())]
                         for r in range(t.rowCount())]
        st = w.worker._core.state
        for code in ("earth_usa_ksc", "luna_tranquillitatis", "mars_arcadia", "earth_leo_hub", "luna_shackleton"):
            if code not in st.region_code_to_idx:
                continue
            insp.set_selected_region(int(st.region_code_to_idx[code]))
            t = insp._tabs
            out[code] = {"title": insp.title_text(), "overview": insp._overview_lbl.text(), "bldg": tbl(insp._bldg_table),
                         "pop": tbl(insp._pop_table), "local": tbl(insp._local_table), "log": tbl(insp._log_table),
                         "strip": [lbl.text() for lbl, _b, _t, _u in insp._ls_bars],
                         "tabs": [t.tabText(i) for i in range(t.count()) if t.isTabVisible(i)]}
    finally:
        w.close()
    return out


res = {"root": str(ROOT), "flag": os.environ.get("ETS_M5B_SUPPLY_PANEL", ""), "seed": args.seed,
       "scenarios": {s: run(s) for s in ("scenario_1836.json", "scenario_1957.json", "scenario_2035.json")}}
if args.ui:
    res["ui"] = ui_texts()
Path(args.json).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
for s, v in res["scenarios"].items():
    print(f"{s}: final {v['final_hash']} save {v['save_sha']} supply-built weeks {v['supply_built_weeks']} | "
          f"saved W{v['saved_at']} + reopened -> {v['final_hash_after_reopen']}")
