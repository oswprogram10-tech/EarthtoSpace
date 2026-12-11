# HASH_CONTRACT — B2-DET-01 evidence supplement

This file defines what every hash in this evidence means, so that a Linux run of the same script can be compared
with the Windows run field by field. The collector is `experiments/b2_det01/evidence_collect.py` on branch `b2-det-01`.
The official hash is `SimState.compute_state_hash()` in `game/core/state.py`. That file is unchanged from product base
`1fa78d35e708d793836d1e63c8ee505259f3b305`.

## 1. When a record is taken

| Record | Moment |
|---|---|
| week 0 (`label=initial`) | Right after `SimulationCore.load_scenario()` returns, before any AI call or `step_week()`. The collector also hashes again right before the first `step_week()` (`pre_step_1`); `run.json` reports that the two are equal. |
| week w (`label=step`) | Right after `step_week()` number w returns (`state.current_week == w`). |
| AI commands of week w | The list `evaluate_all_ai_countries(snapshot, all country ids)` returned on the snapshot taken before step w, in the returned order. `tools/run_headless.py` enqueues this list and step w applies it. AI-off runs have no AI records. |

The run driver is `tools/run_headless.run_headless(scenario, weeks, seed, all_ai)`, unchanged. The candidate kernel is
installed by `game_impact.install(variant)`, the same patch path as the earlier runs. Every process uses a fresh, empty
`NUMBA_CACHE_DIR`.

## 2. Official state hash (`weekly.csv: state_hash`, 64 hex)

The official hash is SHA-256 over the concatenation of the components below, in this order. `component_sha256.csv.gz`
gives the SHA-256 of each component's own bytes for every week. A blank cell means the component was not part of the
hash that week (a conditional block).

Each week the collector rebuilds the components independently, re-hashes their concatenation and compares the result
with `compute_state_hash()`. `weekly.csv: contract_ok` must be `True` in every row; `run.json: contract_failures` lists
any week where it is not.

| Order | Component | Bytes fed |
|---|---|---|
| 1 | `current_week` | `np.int32(v).tobytes()` |
| 2 | `era` | `np.int8(v).tobytes()` |
| 3 | `research_frontier_cost_mult` | `np.float64(v).tobytes()`, only when v != 1.0 |
| 4 | `rng_state` | `np.uint64(v).tobytes()` |
| 5 | `escrow_next_cargo_id` | `np.int64(v).tobytes()` |
| 6-92 | 87 main arrays (`MAIN_ARRAYS` in the collector, same order as `state.py`) | `np.ascontiguousarray(a).tobytes()`, byte-swapped to little-endian if the dtype is big-endian. `country_laws` and `country_ig_clout/approval` enter as the legacy slices `[:, :LEGACY_LAW_SLOT_COUNT]` and `[:, :LEGACY_IG_COUNT]`. |
| politics block | 11 arrays (`POLITICS`) | Raw contiguous bytes. Only when extra law slots are set, extra IG columns are non-zero, institutions are non-zero or law overrides exist. |
| anchors block | `bldg_anchor_uid/kind`, `pop_anchor_uid/kind` | Raw contiguous bytes, only when an anchor is >= 0. |
| pop-model block | the literal `b"pop_model_version"`, `np.int64(version)`, `country_uid/pop_uid/bldg_uid` as `<i8`, `[next_country_uid, next_pop_uid, next_bldg_uid]` as `<i8` | Only when `pop_model_version != 1`. |
| geography block | `geo_static_hash` (ASCII), `region_uid`, `province_uid`, `province_region_id` (little-endian), `np.int64(next_region_uid)` | Only when a map is bound (`province_uid` non-empty). |
| last | `meta_blob` | Only when any of missions, milestones, country milestones, completed missions, leases, crises or construction queue is non-empty: `json.dumps({...}, sort_keys=True, separators=(",", ":")).encode("utf-8")`, with the keys `missions, milestones, country_milestones, country_completed_missions, leases, crises, construction`. |

In the six runs here the politics, anchors, pop-model and geography blocks are never present. The hash has
92 components in 2035 (4 scalars, 87 arrays, `meta_blob`) and 93 in 1957 (plus `research_frontier_cost_mult`). In 1957 AI on,
`meta_blob` is absent at week 0 and present from week 1 on. In 1957 AI off it is never present (no mission and no
construction queue), so that run has 92 components.

**Authoritative state** means exactly this component list. It covers both arrays and non-array state (the scalars, the
UID counters and the JSON metadata). `array_schema.json: state_hash_components` lists, for each component:
- its dtype string, byte order and shape at its first and last recorded week;
- the first week it was included and the number of weeks it was included;
- its order.

`weekly.csv` also gives, in readable form, `rng_state`, `escrow_next_cargo_id`, `era` and `meta_blob_sha256`.

## 3. All-array hashes (`array_sha256.csv.gz`)

For every `numpy.ndarray` attribute of `SimState`, sorted by name: SHA-256 of `np.ascontiguousarray(a)` in C order,
converted to little-endian, then `.tobytes()`. The whole array is hashed, not a slice. There are 218 attributes and none
has dtype `object`.

These hashes include non-authoritative arrays: static scenario tables, per-tick caches and derived values that are
recomputed every week, such as `route_transport_cost`. Those arrays are not in the official hash. Their difference
alone does not make two states different under the contract. They are recorded so that a cross-platform difference can
be located before it reaches the authoritative state. `array_schema.json: all_ndarray_attributes` gives dtype and shape,
and `in_state_hash` marks whether the attribute (or a slice of it) is part of the official hash.

## 4. Legacy digests (`legacy_digest_sha1_12.csv.gz`)

These are the same digests the earlier `game_impact.py` runs recorded: `sha1(np.ascontiguousarray(a).tobytes()).hexdigest()[:12]`
in native byte order. They exist only to compare the new runs with the earlier runs, and must not be used across machines
with a different byte order. All machines involved here are little-endian x86-64.

## 5. AI commands (`ai_commands.jsonl.gz`)

There is one JSON line per week:
`{"week", "n", "sha256", "legacy_fp", "commands": [...]}`.

- `commands`: each command becomes `{"type": <class name>, <dataclass field>: <value>, ...}`.
  - NumPy scalars are converted to Python values (`np.bool_` to `bool`, `np.int64` to `int`, `np.float64` to `float`).
  - Tuples become lists.
- `sha256`: SHA-256 of `json.dumps(commands, sort_keys=True, separators=(",", ":"))` encoded as UTF-8.
  - The list order is the order returned by the AI.
  - Floats are written by Python's shortest round-trip `repr`.
- `legacy_fp`: `sha1(repr(list_of_command_objects))[:12] + ":" + count`. This is the earlier runs' fingerprint. `repr`
  depends on the Python version, so use `sha256` across machines.

`weekly.csv` repeats `ai_n`, `ai_sha256` and `ai_legacy_fp` per week.

## 6. Ledgers (`ledger.csv.gz`, `pop_by_region.csv.gz`, `weekly.csv`)

Every float is written as Python `repr(float)`, which is the shortest string that round-trips exactly to the same
binary64 value.

- **Money**: the eight components that `SimState.total_system_money()` adds:
  - treasury, investment pool, corporations;
  - building cash reserve, building reserved cash;
  - pop cash;
  - escrow money in transit, construction-queue escrow cash.

  The ninth column, `money.total_system_money`, is the value the function itself returns (it sums in its own order).
- **Goods**: the 66 totals of `SimState.snapshot_all_goods()` (stockpiles, goods in transit, output carry-over,
  inbound general imports). `weekly.csv: goods_sha256` is the SHA-256 of that vector as `<f8`.
- **Population**: `pop_size` summed by `pop_region_id` (`pop_by_region.csv.gz`, one column per region), by owner
  country (`pop.country.N`), and in total (`weekly.csv: pop_total`).

## 7. Raw arrays (`npz/week_NNNN.npz`)

Each NPZ holds every non-object `ndarray` attribute of `SimState` under its own name, converted to little-endian. Two
extra entries are added:
- `__meta_blob_utf8__`: the `meta_blob` bytes of section 2, or empty.
- `__scalars_json__`: UTF-8 JSON of `current_week, era, rng_state, escrow_next_cargo_id, research_frontier_cost_mult,
  pop_model_version, next_*_uid, geo_static_hash, state_hash`.

The official hash can be recomputed from an NPZ alone. Apply section 2 to the arrays and scalars, with
`country_laws`/`country_ig_*` sliced as stated there. Recomputing the hash this way is how to check an NPZ.

The NPZ weeks are:
- week 0;
- the final week;
- the weeks around every interval where B_cos differed from A0 in the earlier runs (last equal week, first different
  week, last different week, first re-converged week).

## 8. Comparing a Linux run

Run the collector on Linux with the same arguments (`run_all.sh` in `scripts/`). Then compare the two run folders:

    python -I experiments/b2_det01/compare_evidence.py pair --a <windows run folder> --b <linux run folder> --out cmp.json

The report gives:
- the first week with a different official hash;
- the components and arrays that differ in that week;
- the weeks where any component, array, AI command list or ledger column differs.

Expected for B_cos: no difference in any week. Expected for A0: differences that begin with the platform cos difference
already reported in B2-AUDIT-04.
