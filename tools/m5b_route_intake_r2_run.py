"""ETS-M5B-ROUTE-INTAKE-R2: play one game in any checkout and write down every week, so that two checkouts, two rules or two
computers can be compared week by week and part by part (reads the game, changes nothing).

    python tools/m5b_route_intake_r2_run.py --root . --scenario 2035 --arm B --seed 777 --ai on --weeks 3432 --out b.npz
    python tools/m5b_route_intake_r2_run.py --diff a.npz b.npz        also against the small Linux files of docs/raw/m5b_route_intake_r2/linux

``--root``  the checkout that is played: this one, R1 (7d65ac4: the original B) or main #83 (7f7f2ba: OFF only).
Arms: OFF, B, and in this checkout only P (money set aside at the latest settled price) and BP (both); A and AB: R1's diagnosis only.
``--stop-hash`` ends at the first week whose state hash is not the one in another file: the quickest way to a first difference.

Written: ``hash`` [T] the game's own state hash of every week; ``part`` [T, F] eight bytes of sha256 of every array of the state
(names in ``meta.parts``), ``orders`` [T] the same of the commands the AI gave; ``ms`` [T] time of the engine step; ``save`` sha256 of the
save file at the end; ``work`` [T/13, 2, building kind, WORK] Earth and space by kind of facility, ``labour`` [T/13, 2, LABOUR] and
``demand`` [T/13, 2, good, DEMAND], flows summed over the 13 weeks. With ``--trace`` also everything of
tools/m5b_route_intake_compare.py (``reg``, ``sup``, ``cty``, ``cargo``)."""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import importlib.util
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

SCENARIOS = {"1836": "scenario_1836", "1957": "scenario_1957", "2035": "scenario_2035", "m1": "m1_scenario"}
WORK = ["levels", "jobs", "employed", "cash", "bankrupt", "wages", "taxes", "dividends", "sales", "inputs", "building_now"]
LABOUR = ["people", "without_work", "jobs", "employed", "vacancies", "hh_cash", "sol", "died", "born"]
DEMAND = ["wanted", "offered", "price"]
EVERY = 13


def crc(b: bytes) -> int:
    return int.from_bytes(hashlib.sha256(b).digest()[:8], "little")


def parts_of(state) -> tuple[list[str], np.ndarray]:
    names, out = [], []
    for f in dataclasses.fields(state):
        v = getattr(state, f.name)
        if isinstance(v, np.ndarray) and v.dtype != object:
            names.append(f.name)
            out.append(crc(np.ascontiguousarray(v).tobytes()))
        elif isinstance(v, (int, float, np.integer, np.floating)):
            names.append(f.name)
            out.append(crc(repr(v.item() if hasattr(v, "item") else v).encode()))
    return names, np.array(out, dtype=np.uint64)


def play(a) -> dict:
    root = a.root.resolve()
    sys.path.insert(0, str(root))
    os.environ.pop("ETS_M5B_ROUTE_INTAKE", None)
    import game.core.engine as E
    import game.economy.accounting as A
    from game.ai import evaluate_all_ai_countries
    from game.core.persistence import save_simulation

    if not Path(E.__file__).resolve().is_relative_to(root):
        raise SystemExit(f"the game was imported from {E.__file__}, not from {root}")
    rule = {} if a.arm == "OFF" else {"m5b_route_intake": a.arm}
    core = E.SimulationCore.load_scenario(root / "data" / f"{SCENARIOS[a.scenario]}.json", seed=a.seed, **rule)
    core.set_player_country(0) if a.player else None
    s, ai = core.state, a.ai == "on"
    tr = restore = None
    if a.trace:
        spec = importlib.util.spec_from_file_location("ri_trace", Path(__file__).with_name("m5b_route_intake_compare.py"))
        if "game.economy.route_intake" not in sys.modules:
            raise SystemExit("--trace needs a checkout with the experiment")
        T = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(T)
        tr = T.Tracer(core, a.window)
        start = np.bincount(s.pop_region_id, weights=s.pop_size, minlength=len(s.region_id))
        restore = tr.wrap()
    kinds = sorted({str(k) for k in s.bldg_idx_to_key})
    div = {"v": None}
    pnl = A._stage7_compute_pnl_parallel

    def kernel(*x):
        pnl(*x)
        div["v"] = x[14].copy()

    if a.work:
        A._stage7_compute_pnl_parallel = kernel
    known = None
    if a.stop_hash:
        known = [str(h) for h in np.load(a.stop_hash)["hash"]]
    hashes, parts, orders, ms, work, labour, demand = [], [], [], [], [], [], []
    names, flow_w, flow_l, flow_d, stopped = [], 0.0, 0.0, 0.0, 0
    m0 = s.total_system_money()
    for _ in range(a.weeks):
        cmds = evaluate_all_ai_countries(core.create_snapshot(), list(range(len(s.country_id)))) if ai else []
        if ai:
            core.enqueue_commands(cmds)
        t = time.perf_counter()
        if tr is not None:
            tr.step()
        else:
            core.step_week()
        ms.append(1000 * (time.perf_counter() - t))
        if not a.no_hash:
            hashes.append(core.get_state_hash())
            orders.append(crc("|".join(repr(c) for c in cmds).encode()))
        if a.parts:
            names, row = parts_of(s)
            parts.append(row)
        if a.work:
            w, lb, d = measures(s, kinds, div["v"])
            flow_w, flow_l, flow_d = flow_w + w, flow_l + lb, flow_d + d
            if int(s.current_week) % EVERY == 0:
                level = [WORK.index(n) for n in ("levels", "jobs", "employed", "cash", "bankrupt", "building_now")]
                flow_w[..., level] = w[..., level]
                flow_l[..., :7] = lb[..., :7]
                flow_d[..., 2] /= EVERY
                work.append(flow_w.astype(np.float32)), labour.append(flow_l), demand.append(flow_d.astype(np.float32))
                flow_w = flow_l = flow_d = 0.0
        if known is not None and hashes[-1] != known[len(hashes) - 1]:
            stopped = len(hashes)
            break
    A._stage7_compute_pnl_parallel = pnl
    if restore is not None:
        restore()
    core.set_player_country(0)
    with tempfile.TemporaryDirectory() as d:  # never among the player's saves
        save = hashlib.sha256(Path(save_simulation(core, Path(d) / "x.sgs")).read_bytes()).hexdigest()
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True).stdout.strip()
    dirty = bool(subprocess.run(["git", "status", "--porcelain", "--", "game", "data"], cwd=root, capture_output=True, text=True).stdout.strip())
    import numba

    meta = {"scenario": a.scenario, "arm": a.arm, "seed": a.seed, "ai": ai, "weeks": a.weeks, "window": a.window, "commit": commit,
            "changed_since_commit": dirty, "save": save, "parts": names, "kinds": kinds, "WORK": WORK, "LABOUR": LABOUR, "DEMAND": DEMAND,
            "every": EVERY, "first_difference": stopped, "python": platform.python_version(), "numpy": np.__version__,
            "numba": numba.__version__, "platform": platform.platform(), "variant": a.variant,
            "regions": [str(c) for c in s.region_idx_to_code], "countries": [str(c) for c in s.country_idx_to_code],
            "money_start": m0, "money_end": s.total_system_money(), "final_hash": core.get_state_hash()}
    data = {"hash": np.array(hashes, dtype="S64"), "orders": np.array(orders, dtype=np.uint64), "ms": np.array(ms, np.float32)}
    if a.parts:
        width = max(len(p) for p in parts)
        data["part"] = np.array([np.pad(p, (0, width - len(p))) for p in parts])
    if a.work:
        data.update(work=np.array(work), labour=np.array(labour), demand=np.array(demand))
    if tr is not None:
        meta.update(errors=tr.err, most_cargo=tr.fullest, cargo_rows=int(tr.log.shape[0]), hash={str(a.weeks): meta["final_hash"]},
                    space=[int(x) for x in tr.space], stock_max=s.region_stockpile_max.tolist(), pop_start=start.tolist(),
                    seconds=round(sum(ms) / 1000, 1), REG=T.REG, SUP=T.SUP, CTY=T.CTY, CARGO=T.CARGO, WISH=T.WISH, REASONS=list(T.prestock.REASONS))
        data.update(tr.data())
    np.savez_compressed(a.out, meta=json.dumps(meta, ensure_ascii=False), **data)
    return meta


def measures(s, kinds, dividends) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """This week: facilities by kind, labour, demand; [0] Earth, [1] space."""
    space = (s.region_has_atmosphere == 0).astype(int)
    pos = {k: i for i, k in enumerate(kinds)}
    for k in s.bldg_idx_to_key:
        if str(k) not in pos:
            pos[str(k)] = pos.setdefault("", 0)
    kind = np.array([pos[str(k)] for k in s.bldg_idx_to_key], dtype=int)
    where = space[s.bldg_region_id]
    up, jobs, emp = s.bldg_level > 0, s.bldg_job_slots.sum(axis=1), s.bldg_employed_by_prof.sum(axis=1)
    w = np.zeros((2, len(kinds), len(WORK)))
    div = dividends if dividends is not None and len(dividends) == len(up) else np.zeros(len(up))
    for c, v in enumerate((s.bldg_level, jobs * up, emp, s.bldg_cash_reserve, (s.bldg_is_bankrupt != 0) & up, s.bldg_wages_paid, s.bldg_taxes_paid, div,
                           s.bldg_revenue, s.bldg_input_cost)):
        np.add.at(w[..., c], (where, kind), np.asarray(v, dtype=np.float64))
    for q in s.construction_queue:
        k = pos.get(str(q.get("module_key", "")))
        if k is not None:
            w[space[int(q["region_id"])], k, len(WORK) - 1] += 1.0
    at = space[s.pop_region_id]
    lb = np.zeros((2, len(LABOUR)))
    idle = s.pop_size * (s.pop_profession == 0)
    by = lambda v: np.bincount(at, weights=np.asarray(v, dtype=np.float64), minlength=2)  # noqa: E731
    people = by(s.pop_size)
    for z in (0, 1):
        lb[z, 2], lb[z, 3] = (jobs * up)[where == z].sum(), emp[where == z].sum()
    lb[:, 0], lb[:, 1], lb[:, 4], lb[:, 5] = people, by(idle), lb[:, 2] - lb[:, 3], by(s.pop_cash)
    lb[:, 6], lb[:, 7], lb[:, 8] = by(s.pop_sol * s.pop_size) / np.maximum(1, people), by(s.pop_weekly_deaths), by(s.pop_weekly_births)
    mk = np.zeros(len(s.market_id), dtype=int)
    for r in range(len(s.region_id)):
        mk[s.region_market_id[r]] = max(mk[s.region_market_id[r]], 0 if space[r] == 0 else 1)
    d = np.zeros((2, s.market_buy_orders.shape[1], 3))
    for z in (0, 1):
        m = mk == z
        d[z, :, 0], d[z, :, 1] = s.market_buy_orders[m].sum(axis=0), s.market_sell_orders[m].sum(axis=0)
        d[z, :, 2] = s.market_current_price[m].mean(axis=0) if m.any() else 0.0
    return w, lb, d


def weekly(z) -> tuple[np.ndarray, dict, np.ndarray, np.ndarray | None]:
    """(state hash of every week as eight bytes, meta, weeks the arrays were written down, four bytes of every array), of a full or a small file."""
    h = z["hash"] if z["hash"].dtype == np.uint64 else np.array([int(x[:16], 16) for x in z["hash"]], dtype=np.uint64)
    weeks = z["part_weeks"] if "part_weeks" in z else np.arange(1, len(h) + 1)
    return h, json.loads(str(z["meta"])), weeks, (z["part"] & np.uint64(0xFFFFFFFF)).astype(np.uint32) if "part" in z else None


def slim(src: str, dst: str) -> int:
    """A small copy to keep: the hash and the AI orders of every week; the arrays in weeks 1-330, every 13th, and around the angles whose
    cosine is the hardest to round (tools/m5b_route_intake_r2_cos.py)."""
    z = np.load(src)
    h, meta, weeks, part = weekly(z)
    hard = (155, 223, 381, 1156, 1311, 1480, 1611, 1655, 2269, 2308, 2655, 2789, 2893, 3022, 3045, 3498)
    keep = np.array([w <= 330 or w % 13 == 0 or any(abs(int(w) - 1 - x) <= 2 for x in hard) for w in weeks])
    np.savez_compressed(dst, hash=h, orders=z["orders"], meta=json.dumps(meta), **({"part": part[keep].astype(np.uint64), "part_weeks": weeks[keep]} if part is not None else {}))
    return 0


def diff(one: str, two: str) -> int:
    za, zb = np.load(one), np.load(two)
    (ha, ma, wa, a), (hb, mb, wb, b) = weekly(za), weekly(zb)
    n = min(len(ha), len(hb))
    bad = np.flatnonzero(ha[:n] != hb[:n])
    act = np.flatnonzero(za["orders"][:n] != zb["orders"][:n])
    out = {"weeks": n, "state_hash_first_difference": int(bad[0]) + 1 if bad.size else None, "ai_orders_first_difference": int(act[0]) + 1 if act.size else None,
           "same_save": ma["save"] == mb["save"] if ma["weeks"] == mb["weeks"] else "not the same length"}
    if a is not None and b is not None:
        common = [x for x in ma["parts"] if x in mb["parts"]]
        both, ra, rb = np.intersect1d(wa, wb, return_indices=True)
        d = a[ra][:, [ma["parts"].index(x) for x in common]] != b[rb][:, [mb["parts"].index(x) for x in common]]
        first = [(int(both[np.flatnonzero(d[:, k])[0]]), common[k]) for k in range(len(common)) if d[:, k].any()]
        out["parts_compared"], out["weeks_of_parts"], out["parts_first_difference"] = len(common), len(both), sorted(first)[:12]
    print(ma["scenario"], ma["arm"], "|", mb["arm"], ma["seed"], "ai" if ma["ai"] else "no-ai", json.dumps(out, ensure_ascii=False), flush=True)
    return 0 if not bad.size and not act.size and out["same_save"] is not False and not out.get("parts_first_difference") else 1


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    p.add_argument("--scenario", choices=SCENARIOS, default="2035")
    p.add_argument("--arm", choices=("OFF", "A", "B", "AB", "P", "BP", "BS", "BR"), default="OFF")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--ai", choices=("on", "off"), default="on")
    p.add_argument("--weeks", type=int, default=3432)
    p.add_argument("--window", type=int, default=1)
    p.add_argument("--player", action="store_true", help="give country 0 to a player (its own AI runs all the same)")
    p.add_argument("--trace", action="store_true")
    p.add_argument("--parts", action="store_true")
    p.add_argument("--work", action="store_true")
    p.add_argument("--no-hash", action="store_true", help="time only")
    p.add_argument("--stop-hash", default="")
    p.add_argument("--variant", default="", help="a note for the file, e.g. which processor features were switched off")
    p.add_argument("--diff", nargs=2, metavar="FILE")
    p.add_argument("--slim", nargs=2, metavar=("FILE", "SMALL"))
    p.add_argument("--out")
    a = p.parse_args()
    if a.slim:
        return slim(*a.slim)
    if a.diff:
        return diff(*a.diff)
    if not a.out:
        p.error("--out")
    m = play(a)
    print(a.scenario, a.arm, a.seed, a.ai, a.weeks, m["final_hash"][:16], m["save"][:16], "changed" if m["changed_since_commit"] else m["commit"][:7],
          json.dumps(m.get("errors", {})), f"first difference W{m['first_difference']}" if m["first_difference"] else "", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
