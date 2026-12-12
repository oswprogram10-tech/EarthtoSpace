"""B2-MERGE-02 post-merge check (derived from the B2-U13~20 integration pre-check script).
On a tree without the DET conversion code (main) the conversion step is reported NOT_APPLICABLE.

    python -I integ04_check.py --root TREE --contract LEGACY_A0|DETERMINISTIC_B_COS --cache on|off|na
                               --restore yes|no --out OUT.jsonl.gz [--extras yes] [--weeks 1000]

2035 scenario, seed 42, every country runs the AI every week (evaluate_all_ai_countries on a fresh snapshot, as
Audit-07's integration replay). Each week records: state hash, untagged hash, AI command objects (type + fields) and
their SHA-256, and SHA-256 of ledger / cargo arrays (treasury, pop cash, pop size, every escrow_* array, route cost,
tick goods produced / consumed / lost) plus total system money. --restore yes: at week 500 save, load the file and
continue on the loaded game (save/restore). --extras (integration tree, cache on): issued snapshot check every week,
then normal A0 save -> B_cos conversion (DET-04 path) -> load -> step, damaged saves refused (SoL NaN, week 2**63)
with the UI worker keeping its current game object, read-only diagnostics. Summary JSON goes to OUT.summary.json.
"""
import argparse
import dataclasses
import gzip
import hashlib
import json
import sys
import tempfile
from pathlib import Path

import numpy as np

ap = argparse.ArgumentParser()
ap.add_argument("--root", type=Path, required=True)
ap.add_argument("--contract", required=True)
ap.add_argument("--cache", default="na")
ap.add_argument("--restore", default="no")
ap.add_argument("--extras", default="no")
ap.add_argument("--weeks", type=int, default=1000)
ap.add_argument("--out", type=Path, required=True)
a = ap.parse_args()
sys.path.insert(0, str(a.root))
import game.core  # noqa: E402

assert Path(game.core.__file__).resolve().parents[2] == a.root.resolve()
from game.ai import evaluate_all_ai_countries  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.persistence import SaveLoadError, load_simulation, save_simulation  # noqa: E402

SC = None
if a.cache != "na":
    from game.ai import snapshot_cache as SC  # noqa: E402
    SC.set_enabled(a.cache == "on")
LEDGER = ["country_treasury", "pop_cash", "pop_size", "route_transport_cost", "tick_goods_produced", "tick_goods_consumed", "tick_goods_lost"]


def _sha(b):
    return hashlib.sha256(b).hexdigest()


def record(f, c, cmds):
    s = c.state
    cl = [{"type": type(x).__name__, **dataclasses.asdict(x)} for x in cmds]
    cj = json.dumps(cl, default=lambda v: v.item() if hasattr(v, "item") else str(v), sort_keys=True)
    names = LEDGER + sorted(k for k in vars(s) if k.startswith("escrow_") and isinstance(getattr(s, k), np.ndarray))
    led = {k: _sha(np.ascontiguousarray(getattr(s, k)).tobytes()) for k in names if hasattr(s, k)}
    row = {"week": int(s.current_week), "hash": s.compute_state_hash(),
           "hash_untagged": s.compute_state_hash(include_numeric_contract=False) if hasattr(s, "numeric_contract") else "",
           "n_commands": len(cl), "commands_sha256": _sha(cj.encode()), "commands": cl, "ledger_cargo_sha256": led,
           "total_system_money": repr(float(c.get_total_system_money()))}
    f.write(json.dumps(row, sort_keys=True, default=str) + "\n")
    return row


summary = {"root_commit": "", "contract": a.contract, "cache": a.cache, "restore": a.restore, "weeks": a.weeks}
try:
    import subprocess
    summary["root_commit"] = subprocess.run(["git", "-C", str(a.root), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
except Exception:  # noqa: BLE001
    pass
import inspect  # noqa: E402

if "numeric_contract" in inspect.signature(SimulationCore.load_scenario).parameters:
    c = SimulationCore.load_scenario(str(a.root / "data/scenario_2035.json"), seed=42, numeric_contract=a.contract)
else:  # main 9255a54 has no numeric contracts: A0 is its only arithmetic
    assert a.contract == "LEGACY_A0", "this tree has no numeric contract option"
    c = SimulationCore.load_scenario(str(a.root / "data/scenario_2035.json"), seed=42)
    summary["note"] = "tree without numeric contract option (A0 only)"
summary["numeric_contract"] = int(getattr(c.state, "numeric_contract", 0))
issued_ok = 0
a.out.parent.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory() as work, gzip.open(a.out, "wt", encoding="utf-8") as f:
    work = Path(work)
    record(f, c, [])
    for w in range(a.weeks):
        snap = c.create_snapshot()
        if a.extras == "yes":
            from game.core.snapshot import issued_fields
            rec = issued_fields(snap)
            assert rec is not None and all(r.immutable for r in rec.values())
            issued_ok += 1
        cmds = evaluate_all_ai_countries(snap, list(range(len(c.state.country_id))))
        c.enqueue_commands(cmds)
        c.step_week()
        last = record(f, c, cmds)
        if w == 499 and a.restore == "yes":
            h = c.state.compute_state_hash()
            mid = save_simulation(c, work / "middle.sav")
            c = load_simulation(mid)
            assert c.state.compute_state_hash() == h
            from game.core.state_diff import build_state_diff
            build_state_diff(c, player_country_id=0, paused=True, speed=1)
            summary["restored_at_week"] = int(c.state.current_week)
    summary["final_hash"] = last["hash"]
    summary["issued_snapshot_checks"] = issued_ok
    if SC is not None:
        summary["cache_stats"] = {k: list(v) if isinstance(v, (list, tuple)) else v for k, v in dict(getattr(SC, "STATS", {})).items()} if isinstance(getattr(SC, "STATS", None), dict) else str(getattr(SC, "STATS", ""))
        summary["bypass_reasons"] = dict(getattr(SC, "BYPASS_REASONS", {}))
    if a.extras == "yes":
        ex = {}
        try:
            from game.core.numeric_contract_migration import convert_save_numeric_contract
        except ImportError:
            convert_save_numeric_contract = None
            ex["conversion"] = "NOT_APPLICABLE (this tree has no numeric contract conversion; DET is not merged)"
        if a.contract == "LEGACY_A0" and convert_save_numeric_contract is not None:
            s = save_simulation(c, work / "normal-a0.sav")
            src_sha = _sha(s.read_bytes())
            m = convert_save_numeric_contract(s, work / "converted.sav", "DETERMINISTIC_B_COS", utc="2026-12-12T00:00:00+00:00")
            z = load_simulation(work / "converted.sav")
            ex["conversion_status"] = m["status"]
            ex["conversion_published"] = m["published"]
            ex["conversion_untagged_hash_kept"] = m["state_hash_untagged_before"] == m["state_hash_untagged_after"] == z.state.compute_state_hash(include_numeric_contract=False)
            ex["converted_contract"] = int(z.state.numeric_contract)
            ex["source_sha_unchanged"] = src_sha == _sha(s.read_bytes())
            z.step_week()
            ex["converted_steps"] = True
            try:
                convert_save_numeric_contract(s, work / "converted.sav", "DETERMINISTIC_B_COS", utc="2026-12-12T00:00:00+00:00")
                ex["second_conversion_same_target"] = "PUBLISHED (unexpected)"
            except Exception as exc:  # noqa: BLE001
                ex["second_conversion_same_target"] = f"{type(exc).__name__}: refused; published={getattr(exc, 'published', '?')}"
        import msgpack
        import zstandard as zstd
        good = save_simulation(c, work / "good.sav")
        pl = msgpack.unpackb(zstd.ZstdDecompressor().decompress(good.read_bytes()), raw=False)

        def damaged(name, week=None, nan=False):
            p2 = dict(pl)
            if week is not None:
                p2["current_week"] = week
            if nan:
                arr = np.frombuffer(pl["pop_sol"]["data"], dtype=np.dtype(pl["pop_sol"]["dtype"])).copy()
                arr[0] = np.nan
                p2["pop_sol"] = {**pl["pop_sol"], "data": arr.tobytes()}
            p = work / f"{name}.sav"
            p.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(p2, use_bin_type=True)))
            return p

        for name, kw in (("sol_nan", {"nan": True}), ("week_2p63", {"week": 2**63}), ("week_2p64m1", {"week": 2**64 - 1})):
            p = damaged(name, **kw)
            try:
                load_simulation(p)
                ex[f"damaged_{name}"] = "ACCEPTED (unexpected)"
            except SaveLoadError as e:
                ex[f"damaged_{name}"] = "SaveLoadError: " + str(e)[:160]
            except Exception as e:  # noqa: BLE001 - recorded as observed (not a SaveLoadError)
                ex[f"damaged_{name}"] = f"OTHER {type(e).__name__}: " + str(e)[:160]
        try:
            from PySide6.QtCore import QCoreApplication
            from game.ui.worker import SimWorker
            app = QCoreApplication.instance() or QCoreApplication([])
            worker = SimWorker(a.root / "data/scenario_2035.json")
            clean = load_simulation(good)
            worker._core = clean
            before = (clean.state.compute_state_hash(), clean.state.current_week, worker._paused)
            res = worker._try_load(str(work / "sol_nan.sav"), 0, 1)
            ex["ui_worker_refuses_damaged_and_keeps_game"] = res is None and worker._core is clean and before == (clean.state.compute_state_hash(), clean.state.current_week, worker._paused)
        except Exception as exc:  # noqa: BLE001
            ex["ui_worker_refuses_damaged_and_keeps_game"] = f"NOT RUN: {type(exc).__name__}: {exc}"[:200]
        if SC is not None:
            from game.core.snapshot import issued_arrays
            snap = c.create_snapshot()
            store = SC.current_store()
            ia = issued_arrays(snap)
            try:
                store[("x",)] = 1
                ex["current_store_read_only"] = False
            except TypeError:
                ex["current_store_read_only"] = True
            try:
                ia["region_owner_country_id"] = None
                ex["issued_arrays_read_only"] = False
            except TypeError:
                ex["issued_arrays_read_only"] = True
        summary["extras"] = ex
Path(str(a.out) + ".summary.json").write_text(json.dumps(summary, indent=1, default=str), encoding="utf-8")
print(json.dumps({k: v for k, v in summary.items() if k != "extras"}, default=str)[:400])
