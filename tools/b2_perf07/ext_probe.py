"""B2-PERF-06 FIX06-01 probe, run per tree (PERF-04 / PERF-05 / PERF-06): issue records of the standard snapshot and of
dataclass subtypes that add array fields, compared with the B2-PERF-04 construction; cached values ON/OFF on the added
fields; the standard snapshot's 93 array fields over 2035 weeks 0..100.
    python -I ext_probe.py ROOT OUT.json"""
import dataclasses, json, sys
from dataclasses import dataclass, field
from pathlib import Path

root = Path(sys.argv[1]); sys.path.insert(0, str(root))
import numpy as np
import game.core
assert Path(game.core.__file__).resolve().parents[2] == root.resolve()
from game.ai import evaluate_all_ai_countries, snapshot_cache as SC
from game.ai.layers import _snap_list
from game.core.engine import SimulationCore
from game.core.snapshot import IssuedField, StateSnapshot, _ro_copy, has_immutable_memory, issued_fields


@dataclass(frozen=True, slots=True)
class Ext(StateSnapshot):
    extra_ro: np.ndarray = field(default_factory=lambda: _ro_copy(np.arange(16, dtype=np.int64)))


@dataclass(frozen=True, slots=True)
class Ext2(Ext):
    extra_mat: np.ndarray = field(default_factory=lambda: _ro_copy(np.arange(12.0).reshape(3, 4)))
    extra_rw: np.ndarray = field(default_factory=lambda: np.zeros(5, dtype=np.int32))


def ref(snap):
    out = {}
    for f in dataclasses.fields(snap):
        v = getattr(snap, f.name)
        if isinstance(v, np.ndarray):
            out[f.name] = IssuedField(f.name, v, v.dtype, v.shape, v.strides, v.base, has_immutable_memory(v))
    return out


def same(got, want):
    if got is None or list(got) != list(want):
        return False
    return all(got[n].array is r.array and got[n].base is r.base and (got[n].dtype, got[n].shape, got[n].strides, got[n].immutable)
               == (r.dtype, r.shape, r.strides, r.immutable) for n, r in want.items())


core = SimulationCore.load_scenario(str(root / "data" / "scenario_2035.json"), seed=42)
res = {"root": root.name, "types": {}}
for cls in (StateSnapshot, Ext, Ext2):
    s = cls.from_state(core.state)
    rec = issued_fields(s); want = ref(s)
    added = [n for n in want if n not in {f.name for f in dataclasses.fields(StateSnapshot)}]
    row = {"array_fields": len(want), "recorded": len(rec or {}), "records_equal_perf04": same(rec, want),
           "added_fields": added, "added_recorded": {n: n in (rec or {}) for n in added},
           "added_immutable_in_record": {n: rec[n].immutable for n in added if rec and n in rec}}
    vals = {}
    for n in added:
        SC.set_enabled(True); SC.reset_stats()
        on1 = _snap_list(s, n); on2 = _snap_list(s, n)
        st = {k: list(v) for k, v in SC.STATS.items()}; br = dict(SC.BYPASS_REASONS)
        SC.set_enabled(False); off = _snap_list(s, n); SC.set_enabled(True)
        vals[n] = {"on_equals_off": on1 == off == on2, "stats": st, "bypass_reasons": br}
    row["cache_on_added_fields"] = vals
    res["types"][cls.__name__] = row
# standard snapshots over 101 weeks
c = SimulationCore.load_scenario(str(root / "data" / "scenario_2035.json"), seed=42)
eq = 0
for wk in range(101):
    s = c.create_snapshot()
    eq += same(issued_fields(s), ref(s))
    c.enqueue_commands(evaluate_all_ai_countries(s, list(range(len(s.country_codes))))); c.step_week()
res["standard_weeks_records_equal"] = f"{eq}/101"
Path(sys.argv[2]).write_text(json.dumps(res, indent=1), encoding="utf-8")
print(json.dumps({k: (v if k != "types" else {t: {kk: r[kk] for kk in ("array_fields", "recorded", "records_equal_perf04", "added_recorded")} for t, r in v.items()}) for k, v in res.items()}))
