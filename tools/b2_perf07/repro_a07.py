"""B2-PERF-07 copy of tools/b2_perf04/repro_a07.py (PERF-04 tools commit dc05a08) with one addition:
--snap-list-threshold N sets game.ai.layers.SNAP_LIST_CACHE_MIN_SIZE in this process and in every child process
(through the environment variable B2PERF07_SNAP_LIST_THRESHOLD, read only by this script); only for the P07-01
tree eaf62a6: on B2-PERF-07 FIX01 and later trees there is no threshold and the option stops with an error. With N = 0 every array
goes through the per-snapshot cache, as before P07-01; without the option the product value is used. Cases,
verdicts and output files are unchanged.

B2-PERF-04: B2-AUDIT-07 cache counterexamples (P01 metadata, P02 field identity and diagnostics, P03 processes).

    python -I tools/b2_perf04/repro_a07.py --root TREE --out-dir OUT

Runs against any tree that has game.ai.snapshot_cache (PERF-03 before the fix, PERF-04 after). For each case it
records the value the product cache path returns after the change (cache ON), the value of the uncached path on
the same inputs (cache OFF) and the verdict:

    STALE              cache ON differs from cache OFF (the defect)
    MATCH              cache ON equals cache OFF
    BLOCKED_BY_OBJECT  the change itself was refused (FrozenInstanceError, read-only mapping, ...)
    INHERITED / BYPASS a child process did / did not use the parent's cache eligibility
    NOT_AVAILABLE      the platform has no such mechanism (os.fork on Windows)

Writes CACHE_METADATA_MUTATION_RESULTS.csv, CACHE_FIELD_IDENTITY_RESULTS.csv, DIAGNOSTIC_ISOLATION_RESULTS.csv and
PROCESS_ISOLATION_RESULTS.csv into OUT (which must be new or empty). Uses disposable in-memory game data only.
"""
import argparse
import csv
import os
import sys
from pathlib import Path


def _child_report(snap_or_none, scenario, field, q, fake_pid):
    """Child body: report whether the parent's snapshot is trusted and whether the cache is used."""
    from game.ai import snapshot_cache as SC
    from game.ai.layers import _snap_list
    from game.core.snapshot import issued_arrays
    import game.ai.layers as _L07
    if os.environ.get("B2PERF07_SNAP_LIST_THRESHOLD"):
        _L07.SNAP_LIST_CACHE_MIN_SIZE = int(os.environ["B2PERF07_SNAP_LIST_THRESHOLD"])
    if fake_pid:
        real = os.getpid
        os.getpid = lambda: real() + 1_000_000  # noqa: E731  (simulated pid boundary, see PROCESS rows)
    SC.set_enabled(True)
    SC.reset_stats()
    out = {}
    if snap_or_none is not None:
        s = snap_or_none
        out["parent_snapshot_issued"] = issued_arrays(s) is not None
        _snap_list(s, field)
        _snap_list(s, field)
        out["parent_snapshot_stats"] = list(SC.STATS.get("tolist", [0, 0, 0]))
    from game.core.engine import SimulationCore
    SC.reset_stats()
    core = SimulationCore.load_scenario(scenario, seed=42)
    s2 = core.create_snapshot()
    _snap_list(s2, field)
    _snap_list(s2, field)
    out["child_snapshot_issued"] = issued_arrays(s2) is not None
    out["child_snapshot_stats"] = list(SC.STATS.get("tolist", [0, 0, 0]))
    if fake_pid:  # B2-AUDIT-10 TOOL01: give multiprocessing its real pid back before the Queue (Linux timed out)
        os.getpid = real
    q.put(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--snap-list-threshold", type=int, default=None)
    a = ap.parse_args(argv)
    if a.snap_list_threshold is not None:  # children inherit the environment (spawn)
        os.environ["B2PERF07_SNAP_LIST_THRESHOLD"] = str(a.snap_list_threshold)
    if a.out_dir.exists() and any(a.out_dir.iterdir()):
        raise SystemExit(f"{a.out_dir} must be new or empty")
    a.out_dir.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(a.root))
    import game.core
    got = Path(game.core.__file__).resolve().parents[2]
    if got != a.root.resolve():
        raise SystemExit(f"game imported from {got}, expected {a.root}")
    import dataclasses
    import multiprocessing as mp
    import numpy as np
    from game.ai import snapshot_cache as SC
    from game.ai.layers import _reachable_markets, _snap_list
    import game.ai.layers as _L07
    if os.environ.get("B2PERF07_SNAP_LIST_THRESHOLD"):
        if not hasattr(_L07, "SNAP_LIST_CACHE_MIN_SIZE"):  # FIX01 and later: no threshold, the option is an error
            raise SystemExit("--snap-list-threshold: this tree has no SNAP_LIST_CACHE_MIN_SIZE (B2-PERF-07 FIX01)")
        _L07.SNAP_LIST_CACHE_MIN_SIZE = int(os.environ["B2PERF07_SNAP_LIST_THRESHOLD"])
    print("snap_list_threshold", getattr(_L07, "SNAP_LIST_CACHE_MIN_SIZE", "none (every size cached)"), flush=True)
    from game.core.engine import SimulationCore
    from game.core.snapshot import issued_arrays

    scenario = str(a.root / "data" / "scenario_2035.json")
    core = SimulationCore.load_scenario(scenario, seed=42)
    F = "region_owner_country_id"
    tables = {"meta": [], "ident": [], "diag": [], "proc": []}

    def compare(table, case, operation, evaluate, mutate):
        SC.set_enabled(True)
        before = evaluate()
        try:
            mutate()
        except (AttributeError, ValueError, TypeError) as exc:
            tables[table].append((case, operation, repr(before), type(exc).__name__, "", "BLOCKED_BY_OBJECT"))
            return
        on = evaluate()
        SC.set_enabled(False)
        try:
            off = evaluate()
        finally:
            SC.set_enabled(True)
        tables[table].append((case, operation, repr(before), repr(on), repr(off), "STALE" if on != off else "MATCH"))

    # ---- P01: metadata of an issued array -------------------------------------------------------------------
    meta_cases = [
        ("dtype uint8", F, lambda arr: setattr(arr, "dtype", np.uint8)),
        ("dtype int64->float64 (same itemsize)", F, lambda arr: setattr(arr, "dtype", np.float64)),
        ("shape (1,n)", F, lambda arr: setattr(arr, "shape", (1, arr.size))),
        ("strides (0, s1) on 2-D", "region_stockpile", lambda arr: setattr(arr, "strides", (0, arr.strides[1]))),
        ("shape+strides 2-D transpose-like", "region_stockpile",
         lambda arr: (setattr(arr, "shape", arr.shape[::-1]), setattr(arr, "strides", arr.strides[::-1]))),
        ("dtype changed then restored", F, lambda arr: (setattr(arr, "dtype", np.uint8), setattr(arr, "dtype", np.int64))),
    ]
    for name, field, mut in meta_cases:
        s = core.create_snapshot()
        arr = getattr(s, field)
        compare("meta", f"issued snapshot / {field}", name, lambda s=s, field=field: _snap_list(s, field),
                lambda arr=arr, mut=mut: mut(arr))

    # ---- P02: field identity ----------------------------------------------------------------------------------
    alt = "region_has_atmosphere"
    s = core.create_snapshot()
    compare("ident", "frozen assignment", f"{F} := {alt}", lambda: _snap_list(s, F), lambda: setattr(s, F, getattr(s, alt)))
    s = core.create_snapshot()
    compare("ident", "forced swap to another issued array (same snapshot)", f"{F} := {alt}", lambda: _snap_list(s, F),
            lambda: object.__setattr__(s, F, getattr(s, alt)))
    s = core.create_snapshot()
    compare("ident", "forced swap, same dtype and shape (int32, n_regions)", "region_market_id := region_ids",
            lambda: _snap_list(s, "region_market_id"), lambda: object.__setattr__(s, "region_market_id", s.region_ids))
    s_old = core.create_snapshot()
    core.state.region_owner_country_id[0] = (int(core.state.region_owner_country_id[0]) + 1) % max(1, len(core.state.country_id))
    s = core.create_snapshot()
    compare("ident", "same field from an older issued snapshot", f"{F} := older snapshot's {F}", lambda: _snap_list(s, F),
            lambda: object.__setattr__(s, F, s_old.region_owner_country_id))
    core = SimulationCore.load_scenario(scenario, seed=42)
    s = core.create_snapshot()
    compare("ident", "market graph: issued array swap", "edge_from_region := edge_to_region",
            lambda: _reachable_markets(s, 0), lambda: object.__setattr__(s, "edge_from_region", s.edge_to_region))
    s = core.create_snapshot()
    compare("ident", "market graph: from/to order exchanged", "edge_from_region <-> edge_to_region",
            lambda: _reachable_markets(s, 0),
            lambda: (lambda f, t: (object.__setattr__(s, "edge_from_region", t), object.__setattr__(s, "edge_to_region", f)))(
                s.edge_from_region, s.edge_to_region))
    s = core.create_snapshot()
    compare("ident", "market graph: capacity swapped for another float array", "edge_capacity_max := foreign zeros (bytes)",
            lambda: _reachable_markets(s, 0),
            lambda: object.__setattr__(s, "edge_capacity_max", np.frombuffer(np.zeros_like(s.edge_capacity_max).tobytes(),
                                                                             dtype=s.edge_capacity_max.dtype)))
    s = core.create_snapshot()
    compare("ident", "market graph: region_market_id swapped (same dtype and shape)", "region_market_id := region_ids",
            lambda: _reachable_markets(s, 0), lambda: object.__setattr__(s, "region_market_id", s.region_ids))
    s = core.create_snapshot()
    raw = np.frombuffer(np.array([9, 8], dtype=np.int64).tobytes(), dtype=np.int64)
    compare("ident", "foreign immutable (bytes) array inserted", f"{F} := frombuffer(bytes)", lambda: _snap_list(s, F),
            lambda: object.__setattr__(s, F, raw))
    s = core.create_snapshot()
    base = np.array(core.state.region_owner_country_id, copy=True)
    view = base.view()
    view.setflags(write=False)
    compare("ident", "read-only view of a mutable base", f"{F} := ro view; base changed",
            lambda: _snap_list(s, F), lambda: (object.__setattr__(s, F, view), base.__setitem__(0, 77)))
    s = core.create_snapshot()
    base2 = np.array(core.state.region_owner_country_id, copy=True)
    nested = base2[:].view()[:]
    nested.setflags(write=False)
    compare("ident", "nested view of a mutable base", f"{F} := nested ro view; base changed",
            lambda: _snap_list(s, F), lambda: (object.__setattr__(s, F, nested), base2.__setitem__(1, 66)))
    s = core.create_snapshot()
    ba = bytearray(np.array(core.state.region_owner_country_id, dtype=np.int64).tobytes())
    fb = np.frombuffer(ba, dtype=np.int64)
    compare("ident", "bytearray-backed array", f"{F} := frombuffer(bytearray); bytearray changed",
            lambda: _snap_list(s, F), lambda: (object.__setattr__(s, F, fb), ba.__setitem__(0, 55)))
    s = core.create_snapshot()
    rep = dataclasses.replace(s, region_owner_country_id=view)
    compare("ident", "dataclasses.replace() copy of an issued snapshot", "replace + base changed",
            lambda: _snap_list(rep, F), lambda: base.__setitem__(2, 44))

    # ---- diagnostics --------------------------------------------------------------------------------------------
    s = core.create_snapshot()
    compare("diag", "current_store()", "store[('tolist', F)] = (987654,)", lambda: _snap_list(s, F),
            lambda: SC.current_store().__setitem__(("tolist", F), (987654,)))
    s = core.create_snapshot()

    def _store_all_keys():
        st = SC.current_store()
        for k in list(st.keys()):
            st[k] = (123,)
    compare("diag", "current_store()", "every entry overwritten", lambda: _snap_list(s, F), _store_all_keys)
    s = core.create_snapshot()
    compare("diag", "current_store()", "clear()", lambda: _snap_list(s, F), lambda: SC.current_store().clear())
    s = core.create_snapshot()

    def _nested_value():
        st = SC.current_store()
        for v in st.values():
            v.append(1)  # tuples refuse; a list value would be changed in place
    compare("diag", "current_store() nested value", "value.append", lambda: _snap_list(s, F), _nested_value)
    s = core.create_snapshot()

    def _registry_swap():
        reg = issued_arrays(s)
        reg[id(raw)] = raw
        reg[F] = raw
        object.__setattr__(s, F, raw)
    compare("diag", "issued_arrays()", "register a foreign array, then assign it", lambda: _snap_list(s, F), _registry_swap)
    s = core.create_snapshot()

    def _registry_clear_then_swap():
        issued_arrays(s).clear()
    compare("diag", "issued_arrays()", "clear()", lambda: _snap_list(s, F), _registry_clear_then_swap)
    try:
        from game.core.snapshot import issued_fields
    except ImportError:
        issued_fields = None
    if issued_fields is not None:
        s = core.create_snapshot()
        compare("diag", "issued_fields() record", "record.dtype = uint8", lambda: _snap_list(s, F),
                lambda: setattr(issued_fields(s)[F], "dtype", np.uint8))
        s = core.create_snapshot()
        compare("diag", "issued_fields() record + array dtype", "record._replace is a copy; array dtype changed",
                lambda: _snap_list(s, F), lambda: (issued_fields(s)[F]._replace(dtype=np.dtype(np.uint8)),
                                                   setattr(getattr(s, F), "dtype", np.uint8)))
    else:
        tables["diag"].append(("issued_fields() record", "not in this tree", "", "", "", "NOT_AVAILABLE"))

    # ---- P03: processes ---------------------------------------------------------------------------------------
    s = core.create_snapshot()
    SC.set_enabled(True)
    _snap_list(s, F)
    for method, fake in (("spawn", False), ("spawn", True), ("fork", False)):
        label = f"{method} child" + (" + simulated pid boundary" if fake else "")
        if method not in mp.get_all_start_methods():
            tables["proc"].append((label, "parent snapshot", "", "", "", "NOT_AVAILABLE"))
            continue
        ctx = mp.get_context(method)
        q = ctx.Queue()
        p = ctx.Process(target=_child_report, args=(s, scenario, F, q, fake))
        p.start()
        out = q.get(timeout=120)
        p.join(120)
        par = out.get("parent_snapshot_stats", [0, 0, 0])
        tables["proc"].append((label, "parent snapshot passed to child", f"issued={out.get('parent_snapshot_issued')}",
                               f"stats hits/misses/bypass={par}", "",
                               "INHERITED" if out.get("parent_snapshot_issued") or par[0] or par[1] else "BYPASS"))
        ch = out["child_snapshot_stats"]
        tables["proc"].append((label, "new snapshot made in child", f"issued={out['child_snapshot_issued']}",
                               f"stats hits/misses/bypass={ch}", "",
                               "CACHE_USED" if out["child_snapshot_issued"] and ch[0] >= 1 else "NO_CACHE"))
    # In-process simulated pid boundary: the os.fork path on a platform without fork (documented as simulated).
    real_getpid = os.getpid
    try:
        s = core.create_snapshot()
        SC.reset_stats()
        _snap_list(s, F)
        os.getpid = lambda: real_getpid() + 2_000_000  # noqa: E731
        trusted = issued_arrays(s) is not None
        SC.reset_stats()
        _snap_list(s, F)
        st = list(SC.STATS.get("tolist", [0, 0, 0]))
        tables["proc"].append(("in-process simulated pid change", "snapshot issued before the change",
                               f"issued={trusted}", f"stats hits/misses/bypass={st}", "",
                               "INHERITED" if trusted or st[0] else "BYPASS"))
        s2 = core.create_snapshot()
        SC.reset_stats()
        _snap_list(s2, F)
        _snap_list(s2, F)
        st = list(SC.STATS.get("tolist", [0, 0, 0]))
        tables["proc"].append(("in-process simulated pid change", "snapshot issued after the change",
                               f"issued={issued_arrays(s2) is not None}", f"stats hits/misses/bypass={st}", "",
                               "CACHE_USED" if st[0] >= 1 else "NO_CACHE"))
    finally:
        os.getpid = real_getpid

    head = ["case", "operation", "before", "cache_on", "cache_off", "result"]
    for key, fname in (("meta", "CACHE_METADATA_MUTATION_RESULTS.csv"), ("ident", "CACHE_FIELD_IDENTITY_RESULTS.csv"),
                       ("diag", "DIAGNOSTIC_ISOLATION_RESULTS.csv"), ("proc", "PROCESS_ISOLATION_RESULTS.csv")):
        with (a.out_dir / fname).open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(head)
            w.writerows(tables[key])
    summary = {k: [r[-1] for r in v] for k, v in tables.items()}
    for k, v in summary.items():
        print(k, {x: v.count(x) for x in sorted(set(v))})
    return 0


if __name__ == "__main__":
    sys.exit(main())
