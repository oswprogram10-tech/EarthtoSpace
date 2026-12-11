"""B2-DET-02: per-week evidence for one PRODUCT run (no patch; the numeric contract is chosen through
SimulationCore.load_scenario(numeric_contract=...)). Derived from experiments/b2_det01/evidence_collect.py
(B2-DET-01-EVIDENCE-01): same records, same file formats, so the comparison tools work on both.

  --root DIR   run the code of another checkout (e.g. the main worktree for the A0 regression); the script itself
               only reads that tree. Without --numeric-contract nothing is passed (works on code without it).
  --light      weekly.csv / ledger / pop / AI commands only (no per-array SHA-256 and no NPZ): long matrix runs.

Records per week (initial = right after load, then after every step_week):
  full 64-hex compute_state_hash() (with the contract tag when the contract is not LEGACY_A0) and the untagged
  hash; SHA-256 of every hash component, re-hashed and compared with compute_state_hash() (contract_ok);
  SHA-256 of every ndarray attribute; AI commands (canonical JSON + SHA-256); money parts, 66 goods, population
  by country and region; NPZ at --npz-weeks.

    python -I tools/b2_det02/evidence_collect.py run --numeric-contract DETERMINISTIC_B_COS \
        --scenario data/scenario_2035.json --weeks 400 --seed 42 --all-ai --npz-weeks 0,400 --out OUTDIR
"""
from __future__ import annotations

import argparse
import csv
import dataclasses
import gzip
import hashlib
import io
import json
import os
import platform
import sys
import tempfile
import time
from pathlib import Path

if __name__ == "__main__":
    os.environ["NUMBA_CACHE_DIR"] = tempfile.mkdtemp(prefix="b2det02-ev-cache-")
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if "--root" in sys.argv:
    ROOT = Path(sys.argv[sys.argv.index("--root") + 1]).resolve()
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from game.core.constants import ESCROW_IN_TRANSIT, LAW_VALUE_UNSET, LEGACY_IG_COUNT, LEGACY_LAW_SLOT_COUNT  # noqa: E402

# compute_state_hash() main array list, in order (game/core/state.py). (name, attribute, slice description)
MAIN_ARRAYS = [
    "country_treasury", "country_investment_pool", "country_loss_account", "country_laws[:, :LEGACY_LAW_SLOT_COUNT]",
    "country_bureaucracy", "country_tax_level", "country_construction_paused", "country_emergency_supply_flag",
    "country_active_tech_id", "country_tech_owned", "country_tech_progress", "country_enacting_law_id",
    "country_missions_launched", "country_prestige", "country_ig_clout[:, :LEGACY_IG_COUNT]",
    "country_ig_approval[:, :LEGACY_IG_COUNT]", "country_law_progress", "country_enacting_law_option",
    "country_subject_of", "country_subject_type", "country_launch_experience", "country_mission_exp",
    "country_budget_cut_weeks", "country_fiscal_balance_avg", "region_explored", "region_owner_country_id",
    "region_market_id", "region_independence_will", "region_independence_cap", "region_independence_quadrant",
    "region_crisis_weeks", "region_crisis_stage", "region_identity_c", "region_self_sufficiency_ema", "corp_capital",
    "market_current_price", "market_prev_price", "region_turmoil", "region_market_access",
    "region_emergency_power_reserve", "region_prev_residual_power", "region_local_goods", "region_stockpile",
    "region_weekly_deaths", "bldg_level", "bldg_active_pms", "bldg_cash_reserve", "bldg_reserved_cash",
    "bldg_wage_rate", "bldg_employment_ratio", "bldg_efficiency", "bldg_min_input_ratio", "bldg_is_bankrupt",
    "bldg_prev_tick_actual_output", "bldg_employed_by_prof", "bldg_pm_last_changed_week", "bldg_deficit_streak",
    "bldg_insolvent_streak", "bldg_throttle", "pop_region_id", "pop_profession", "pop_generation",
    "pop_residency_years", "pop_size", "pop_wealth", "pop_cash", "pop_sol", "pop_radical_ratio",
    "pop_loyalist_ratio", "pop_weekly_deaths", "edge_capacity_used", "route_active", "route_volume",
    "route_deficit_streak", "route_hop_edges", "route_hop_count", "escrow_cargo_id", "escrow_amount_money",
    "escrow_good_id", "escrow_qty", "escrow_eta_week", "escrow_status", "escrow_path_edges", "escrow_path_len",
    "escrow_current_hop", "escrow_waiting_window", "market_inbound_general_supply",
]
POLITICS = ["country_laws[:, LEGACY_LAW_SLOT_COUNT:]", "country_ig_clout[:, LEGACY_IG_COUNT:]",
            "country_ig_approval[:, LEGACY_IG_COUNT:]", "country_institution_levels", "lawovr_region_uid", "lawovr_slot",
            "lawovr_value", "lawovr_authority", "lawovr_basis", "lawovr_since_week", "lawovr_until_week"]
ANCHORS = ["bldg_anchor_uid", "bldg_anchor_kind", "pop_anchor_uid", "pop_anchor_kind"]
POPMODEL = ["pop_model_version.tag", "pop_model_version", "country_uid.astype(<i8)", "pop_uid.astype(<i8)",
            "bldg_uid.astype(<i8)", "next_uids[country,pop,bldg]"]
GEO = ["geo_static_hash", "region_uid", "province_uid", "province_region_id", "next_region_uid"]
HEADER = ["current_week", "era", "research_frontier_cost_mult", "rng_state", "escrow_next_cargo_id",
          "numeric_contract.tag", "numeric_contract"]
ALL_COMPONENTS = HEADER + MAIN_ARRAYS + POLITICS + ANCHORS + POPMODEL + GEO + ["meta_blob"]


def _attr(st, name: str):
    if name.endswith("[:, :LEGACY_LAW_SLOT_COUNT]"):
        return getattr(st, name.split("[")[0])[:, :LEGACY_LAW_SLOT_COUNT]
    if name.endswith("[:, LEGACY_LAW_SLOT_COUNT:]"):
        return getattr(st, name.split("[")[0])[:, LEGACY_LAW_SLOT_COUNT:]
    if name.endswith("[:, :LEGACY_IG_COUNT]"):
        return getattr(st, name.split("[")[0])[:, :LEGACY_IG_COUNT]
    if name.endswith("[:, LEGACY_IG_COUNT:]"):
        return getattr(st, name.split("[")[0])[:, LEGACY_IG_COUNT:]
    return getattr(st, name)


def meta_blob(st) -> bytes | None:
    if not (st.active_missions or st.global_milestones or st.country_milestones or st.country_completed_missions
            or st.lease_treaties or st.independence_crises or st.construction_queue):
        return None
    return json.dumps({"missions": st.active_missions, "milestones": st.global_milestones,
                       "country_milestones": st.country_milestones,
                       "country_completed_missions": st.country_completed_missions, "leases": st.lease_treaties,
                       "crises": st.independence_crises, "construction": st.construction_queue},
                      sort_keys=True, separators=(",", ":")).encode("utf-8")


def components(st) -> list[tuple[str, bytes, str, tuple]]:
    """(name, bytes fed to the hasher, dtype.str, shape) in compute_state_hash() order. Mirrors state.py exactly;
    the caller checks sha256(concat) == compute_state_hash() every week."""
    out: list[tuple[str, bytes, str, tuple]] = []

    def scal(name, v):
        out.append((name, v.tobytes(), v.dtype.str, ()))

    def arr(name, a, conv=None):
        c = np.ascontiguousarray(a)
        if conv == "main" and c.dtype.byteorder == ">":
            c = c.byteswap().newbyteorder("<")
        elif conv == "i8":
            c = np.ascontiguousarray(a).astype("<i8")
        elif conv == "le":
            c = np.ascontiguousarray(a).astype(a.dtype.newbyteorder("<"))
        out.append((name, c.tobytes(), c.dtype.str, tuple(c.shape)))

    scal("current_week", np.int32(st.current_week))
    scal("era", np.int8(st.era))
    if st.research_frontier_cost_mult != 1.0:
        scal("research_frontier_cost_mult", np.float64(st.research_frontier_cost_mult))
    scal("rng_state", np.uint64(st.rng_state))
    scal("escrow_next_cargo_id", np.int64(st.escrow_next_cargo_id))
    if int(getattr(st, "numeric_contract", 0)) != 0:  # B2-DET-02 tag (absent for LEGACY_A0)
        out.append(("numeric_contract.tag", b"numeric_contract", "bytes", ()))
        scal("numeric_contract", np.int32(st.numeric_contract))
    for n in MAIN_ARRAYS:
        arr(n, _attr(st, n), "main")
    extra_laws = st.country_laws[:, LEGACY_LAW_SLOT_COUNT:]
    extra_ig = (st.country_ig_clout[:, LEGACY_IG_COUNT:], st.country_ig_approval[:, LEGACY_IG_COUNT:])
    if ((extra_laws != LAW_VALUE_UNSET).any() or any(a.any() for a in extra_ig) or st.country_institution_levels.any()
            or st.lawovr_region_uid.shape[0] > 0):
        for n in POLITICS:
            arr(n, _attr(st, n))
    if (st.bldg_anchor_uid >= 0).any() or (st.pop_anchor_uid >= 0).any():
        for n in ANCHORS:
            arr(n, _attr(st, n))
    if int(st.pop_model_version) != 1:
        out.append(("pop_model_version.tag", b"pop_model_version", "bytes", ()))
        scal("pop_model_version", np.int64(st.pop_model_version))
        for n, a in (("country_uid.astype(<i8)", st.country_uid), ("pop_uid.astype(<i8)", st.pop_uid),
                     ("bldg_uid.astype(<i8)", st.bldg_uid)):
            arr(n, a, "i8")
        arr("next_uids[country,pop,bldg]", np.asarray([st.next_country_uid, st.next_pop_uid, st.next_bldg_uid], dtype="<i8"))
    if st.province_uid.shape[0] > 0:
        out.append(("geo_static_hash", st.geo_static_hash.encode("ascii"), "ascii", ()))
        for n in ("region_uid", "province_uid", "province_region_id"):
            arr(n, getattr(st, n), "le")
        scal("next_region_uid", np.int64(st.next_region_uid))
    mb = meta_blob(st)
    if mb is not None:
        out.append(("meta_blob", mb, "utf-8 json", (len(mb),)))
    return out


def le_bytes(a: np.ndarray) -> bytes:
    c = np.ascontiguousarray(a)
    if c.dtype.byteorder == ">":
        c = c.astype(c.dtype.newbyteorder("<"))
    return c.tobytes()


def array_attrs(st) -> dict[str, np.ndarray]:
    return {k: v for k, v in sorted(vars(st).items()) if isinstance(v, np.ndarray) and v.dtype != object}


def money_parts(st) -> dict[str, float]:
    it = st.escrow_status == ESCROW_IN_TRANSIT
    p = {"country_treasury": float(np.sum(st.country_treasury)),
         "country_investment_pool": float(np.sum(st.country_investment_pool)),
         "corp_capital": float(np.sum(st.corp_capital)), "bldg_cash_reserve": float(np.sum(st.bldg_cash_reserve)),
         "bldg_reserved_cash": float(np.sum(st.bldg_reserved_cash)), "pop_cash": float(np.sum(st.pop_cash)),
         "escrow_in_transit_money": float(np.sum(st.escrow_amount_money[it])) if np.any(it) else 0.0,
         "construction_escrow_cash": float(sum(float(i.get("escrow_cash", 0.0)) for i in st.construction_queue))}
    p["total_system_money"] = float(st.total_system_money())
    return p


def _plain(v):
    """numpy scalars -> Python values (np.bool_ -> bool, np.int64 -> int, np.float64 -> float); tuples -> lists."""
    if isinstance(v, np.generic):
        return v.item()
    if isinstance(v, (tuple, list)):
        return [_plain(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _plain(x) for k, x in v.items()}
    return v


def canon_commands(cmds) -> list[dict]:
    out = []
    for c in cmds:
        d = {"type": type(c).__name__}
        for f in dataclasses.fields(c):
            v = getattr(c, f.name)
            d[f.name] = _plain(v)
        out.append(d)
    return out


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class Recorder:
    def __init__(self, out: Path, npz_weeks: set[int], light: bool = False):
        self.light = light
        self.out = out
        self.npz_weeks = npz_weeks
        self.weekly: list[dict] = []
        self.comp_rows: list[dict] = []
        self.arr_rows: list[dict] = []
        self.legacy_rows: list[dict] = []
        self.ledger_rows: list[dict] = []
        self.pop_region_rows: list[list] = []
        self.ai_lines: list[str] = []
        self.schema: dict[str, dict] = {}
        self.arr_schema: dict[str, dict] = {}
        self.pending_ai: tuple | None = None
        self.contract_fail: list[int] = []

    def ai(self, cmds) -> None:
        canon = canon_commands(cmds)
        blob = json.dumps(canon, sort_keys=True, separators=(",", ":")).encode("utf-8")
        legacy = hashlib.sha1(repr(cmds).encode()).hexdigest()[:12] + f":{len(cmds)}"
        self.pending_ai = (canon, _sha(blob), legacy, len(cmds))

    def record(self, st, label: str) -> None:
        w = int(st.current_week)
        official = st.compute_state_hash()
        comps = components(st)
        h = hashlib.sha256()
        crow = {"week": w}
        for name, b, dt, shp in comps:
            h.update(b)
            crow[name] = _sha(b)
            s = self.schema.setdefault(name, {"dtype": dt, "byte_order": "little" if dt not in ("bytes", "ascii", "utf-8 json") else "n/a",
                                              "shape_first": list(shp), "first_week_included": w, "weeks_included": 0})
            s["shape_last"] = list(shp)
            s["weeks_included"] += 1
        ok = h.hexdigest() == official
        if not ok:
            self.contract_fail.append(w)
        self.comp_rows.append(crow)
        arow, lrow = {"week": w}, {"week": w}
        for k, v in ([] if self.light else array_attrs(st).items()):
            arow[k] = _sha(le_bytes(v))
            lrow[k] = hashlib.sha1(np.ascontiguousarray(v).tobytes()).hexdigest()[:12]
            s = self.arr_schema.setdefault(k, {"dtype": np.dtype(v.dtype).newbyteorder("<").str if v.dtype.byteorder == ">" else v.dtype.str,
                                               "shape_first": list(v.shape)})
            s["shape_last"] = list(v.shape)
        self.arr_rows.append(arow)
        self.legacy_rows.append(lrow)
        mb = meta_blob(st)
        ai = self.pending_ai if label == "step" else None
        self.pending_ai = None if label == "step" else self.pending_ai
        mp = money_parts(st)
        goods = st.snapshot_all_goods()
        owner = st.region_owner_country_id
        n_c, n_r = int(st.country_id.shape[0]), int(st.region_id.shape[0])
        pop_r = np.bincount(st.pop_region_id[st.pop_size > 0].astype(np.int64), weights=st.pop_size[st.pop_size > 0].astype(np.float64),
                            minlength=n_r)[:n_r] if st.pop_size.shape[0] else np.zeros(n_r)
        pop_c = [float(np.sum(pop_r[owner == c])) for c in range(n_c)]
        untagged = st.compute_state_hash(include_numeric_contract=False) if hasattr(st, "numeric_contract") else official
        self.weekly.append({"week": w, "label": label, "state_hash": official, "state_hash_untagged": untagged,
                            "numeric_contract": int(getattr(st, "numeric_contract", 0)), "contract_ok": ok,
                            "rng_state": int(st.rng_state), "escrow_next_cargo_id": int(st.escrow_next_cargo_id),
                            "era": int(st.era), "meta_blob_sha256": _sha(mb) if mb is not None else "",
                            "ai_n": ai[3] if ai else "", "ai_sha256": ai[1] if ai else "", "ai_legacy_fp": ai[2] if ai else "",
                            "goods_sha256": _sha(np.ascontiguousarray(goods, dtype="<f8").tobytes()),
                            "money_total": repr(mp["total_system_money"]), "pop_total": repr(float(np.sum(pop_r)))})
        self.ledger_rows.append({"week": w, **{f"money.{k}": repr(v) for k, v in mp.items()},
                                 **{f"goods.{i}": repr(float(g)) for i, g in enumerate(goods)},
                                 **{f"pop.country.{c}": repr(p) for c, p in enumerate(pop_c)}})
        self.pop_region_rows.append([w] + [repr(float(x)) for x in pop_r])
        if ai:
            self.ai_lines.append(json.dumps({"week": w, "n": ai[3], "sha256": ai[1], "legacy_fp": ai[2], "commands": ai[0]},
                                            sort_keys=True, separators=(",", ":")))
        if w in self.npz_weeks and label in ("initial", "step") and not self.light:
            d = self.out / "npz"
            d.mkdir(exist_ok=True)
            arrays = {k: np.ascontiguousarray(v).astype(v.dtype.newbyteorder("<")) for k, v in array_attrs(st).items()}
            arrays["__meta_blob_utf8__"] = np.frombuffer(mb or b"", dtype=np.uint8)
            arrays["__scalars_json__"] = np.frombuffer(json.dumps(
                {"current_week": w, "era": int(st.era), "rng_state": int(st.rng_state),
                 "escrow_next_cargo_id": int(st.escrow_next_cargo_id),
                 "research_frontier_cost_mult": float(st.research_frontier_cost_mult),
                 "pop_model_version": int(st.pop_model_version), "next_country_uid": int(st.next_country_uid),
                 "next_pop_uid": int(st.next_pop_uid), "next_bldg_uid": int(st.next_bldg_uid),
                 "next_region_uid": int(st.next_region_uid), "geo_static_hash": st.geo_static_hash,
                 "numeric_contract": int(getattr(st, "numeric_contract", 0)),
                 "state_hash": official}, sort_keys=True).encode(), dtype=np.uint8)
            np.savez_compressed(d / f"week_{w:04d}.npz", **arrays)

    def write(self) -> None:
        def gz_csv(name, rows, cols):
            with gzip.open(self.out / name, "wt", encoding="utf-8", newline="") as f:
                wr = csv.DictWriter(f, fieldnames=cols, restval="")
                wr.writeheader()
                wr.writerows(rows)
        with open(self.out / "weekly.csv", "w", encoding="utf-8", newline="") as f:
            wr = csv.DictWriter(f, fieldnames=list(self.weekly[0]))
            wr.writeheader()
            wr.writerows(self.weekly)
        gz_csv("component_sha256.csv.gz", self.comp_rows, ["week"] + [c for c in ALL_COMPONENTS if c in self.schema])
        acols = sorted({k for r in self.arr_rows for k in r if k != "week"})
        if not self.light:
            gz_csv("array_sha256.csv.gz", self.arr_rows, ["week"] + acols)
            gz_csv("legacy_digest_sha1_12.csv.gz", self.legacy_rows, ["week"] + acols)
        gz_csv("ledger.csv.gz", self.ledger_rows, list(self.ledger_rows[0]))
        with gzip.open(self.out / "pop_by_region.csv.gz", "wt", encoding="utf-8", newline="") as f:
            wr = csv.writer(f)
            wr.writerow(["week"] + [f"region.{i}" for i in range(len(self.pop_region_rows[0]) - 1)])
            wr.writerows(self.pop_region_rows)
        with gzip.open(self.out / "ai_commands.jsonl.gz", "wt", encoding="utf-8") as f:
            f.write("\n".join(self.ai_lines) + ("\n" if self.ai_lines else ""))
        auth = {n: {**self.schema[n], "authoritative": True, "order": ALL_COMPONENTS.index(n)} for n in ALL_COMPONENTS if n in self.schema}
        allarr = {k: {**v, "in_state_hash": k in {c.split("[")[0] for c in self.schema}} for k, v in self.arr_schema.items()}
        (self.out / "array_schema.json").write_text(json.dumps({"state_hash_components": auth, "all_ndarray_attributes": allarr},
                                                               indent=1), encoding="utf-8")


def _env() -> dict:
    import numba
    import llvmlite
    return {"python": platform.python_version(), "numpy": np.__version__, "numba": numba.__version__,
            "llvmlite": llvmlite.__version__, "platform": platform.platform(), "machine": platform.machine(),
            "byteorder": sys.byteorder, "numba_threads": int(numba.get_num_threads()),
            "numba_threading_layer_env": os.environ.get("NUMBA_THREADING_LAYER", ""),
            "numba_cache_dir": "<temp, fresh per run>"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["run", "plain"])
    ap.add_argument("--numeric-contract", default=None, choices=["LEGACY_A0", "DETERMINISTIC_B_COS"])
    ap.add_argument("--root", default=None, help="checkout whose code is run (default: this one)")
    ap.add_argument("--light", action="store_true")
    ap.add_argument("--scenario", required=True)
    ap.add_argument("--weeks", type=int, required=True)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--all-ai", action="store_true")
    ap.add_argument("--npz-weeks", default="")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    from game.core.engine import SimulationCore
    import tools.run_headless as RH
    t = time.perf_counter()
    rec = None
    if a.mode == "run":
        rec = Recorder(a.out, {int(x) for x in a.npz_weeks.split(",") if x != ""}, light=a.light)
        orig_step, orig_ai = SimulationCore.step_week, RH.evaluate_all_ai_countries
        orig_load = SimulationCore.load_scenario.__func__
        first = {"done": False}

        def load(cls, *args, **kw):
            core = orig_load(cls, *args, **kw)
            rec.record(core.state, "initial")
            return core

        def ai(snap, cids):
            cmds = orig_ai(snap, cids)
            rec.ai(cmds)
            return cmds

        def step(self, *args, **kw):
            if not first["done"]:
                first["done"] = True
                rec.weekly.append({"week": int(self.state.current_week), "label": "pre_step_1",
                                   "state_hash": self.state.compute_state_hash()})
            r = orig_step(self, *args, **kw)
            rec.record(self.state, "step")
            return r
        SimulationCore.load_scenario = classmethod(load)
        SimulationCore.step_week = step
        RH.evaluate_all_ai_countries = ai
    kw = {} if a.numeric_contract is None else {"numeric_contract": a.numeric_contract}
    res = RH.run_headless(str(ROOT / a.scenario), weeks=a.weeks, seed=a.seed, all_ai=a.all_ai, **kw)
    wall = time.perf_counter() - t
    res["all_ai"] = a.all_ai
    fails = RH._check_smoke_assertions(res)
    import subprocess
    try:
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
        dirty = bool(subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT, capture_output=True,
                                    text=True, check=True).stdout.strip())
    except (OSError, subprocess.CalledProcessError):
        head, dirty = "unknown", True
    summary = {"mode": a.mode, "numeric_contract": a.numeric_contract or "default(LEGACY_A0)", "light": a.light,
               "code_commit": head, "code_dirty": dirty, "root": "<this checkout>" if a.root is None else "<--root checkout>",
               "scenario": a.scenario, "weeks": a.weeks,
               "seed": a.seed, "all_ai": a.all_ai, "final_state_hash": res["state_hash"], "smoke_failures": fails,
               "wall_s": round(wall, 1), "env": _env()}
    if rec is not None:
        pre = [r for r in rec.weekly if r.get("label") == "pre_step_1"]
        rec.weekly = [r for r in rec.weekly if r.get("label") != "pre_step_1"]
        summary.update({"initial_state_hash": rec.weekly[0]["state_hash"],
                        "pre_step_1_hash_equals_initial": bool(pre and pre[0]["state_hash"] == rec.weekly[0]["state_hash"]),
                        "weeks_recorded": len(rec.weekly), "contract_failures": rec.contract_fail,
                        "npz_weeks": sorted(rec.npz_weeks)})
        rec.write()
    (a.out / ("run.json" if a.mode == "run" else "plain.json")).write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "env"})[:500])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
