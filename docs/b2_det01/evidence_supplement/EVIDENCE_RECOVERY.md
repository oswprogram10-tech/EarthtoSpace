# EVIDENCE_RECOVERY — what existed from the earlier runs and what was produced again

## 1. What was searched

| Place | Found |
|---|---|
| Scratch folder of the earlier runs (`<scratch>/det01/g/m/`) | **All 26 original run JSONs and their logs** (6 conditions × A0, B_cos, B_cossin, D_table where run, plus 3 resume runs), dated 2026-12-11 15:13-15:30. The 6 B_cos originals are 3.3-8.4 MB each and contain the per-week `digests` field. |
| Same folder, parent (`<scratch>/det01/g/`) | `jobs.txt` and `one.sh` (exact commands), `matrix.log`, the comparisons `cmp_*.json` and `ALL_COMPARISONS.json`, and two NPZ files: `final_1957_1000_on_A0.npz` and `final_1957_1000_on_B_cos.npz` (final state of 1957 s1000 AI on only, from separate `--dump-final` runs). |
| Fresh Numba cache folders (`<temp>/b2det01-cache-*`, 35 left) | Compiled machine code only, no simulation state. Not evidence. |
| Branch `b2-det-01`, `docs/b2_det01/evidence/runs/` and the review ZIP `b2_det_01_experimental_review.zip` | The same 23 run JSONs **without the `digests` field**. |

## 2. Why the review ZIP had no array digests

When the first review package was built, each run JSON was copied with the per-week `digests` field removed. The 23
originals total 92.1 MB, and the digests were only an internal aid for finding the first different array (they fed
`arrays_differing_at_first_divergence` in `cmp_*.json`). That removal was not stated in the package. This is a
documentation gap, not a data change.

Check made now: every one of the 23 slim JSONs is **equal** to its original after `digests` is removed from each week
(23/23 equal; script in `scripts/check_slim_copies.py`, result `comparison/slim_copy_check.json`).

## 3. What the originals contain and what they lack

| Item asked for | Original runs |
|---|---|
| Per-week state hash | **First 16 hex only.** The final hash is full (64 hex) in `result.state_hash`. |
| Per-array hash | `sha1(...)[:12]` over all 218 `ndarray` attributes, native byte order. Not a full SHA-256; no dtype, shape or order. |
| Week 0 (initial) record | None (the first record is week 1). |
| Non-array authoritative state | Only through the state hash. |
| AI commands | Fingerprint `sha1(repr(commands))[:12]:count` only, no raw commands. |
| Ledger | `total_system_money` per week only. No components, goods or population per week (the run end has the colony and population summary). |
| Raw arrays | Only the final state of 1957 s1000 AI on (A0 and B_cos). |

So the originals were recovered and kept unchanged, but they cannot provide the new items. **The six B_cos conditions
were run again** with `experiments/b2_det01/evidence_collect.py`, under exactly the earlier conditions. The five A0
conditions that diverge from B_cos were also run again, to give raw arrays on both sides of each divergence interval.
Six more B_cos runs were made without any per-week hook (`plain` mode), as an uninstrumented control.

## 4. How the two kinds of evidence are kept apart

| Folder in the ZIP | Kind |
|---|---|
| `existing_runs/` | **Earlier runs (15:13-15:30), unmodified originals**, gzip-compressed: the 6 B_cos and 6 A0 run JSONs with `digests`, their logs, `jobs.txt`, `cmp_*.json`, `ALL_COMPARISONS.json`, the two final NPZ files. Each original's SHA-256 before compression is listed in `existing_runs/ORIGINAL_SHA256.txt` (34 files). `one.sh` is included with the local paths replaced by `<branch checkout>`, `<venv>`, `<scratch>`; it is the only edited copy and is not in that list. |
| `rerun/run_<condition>_<variant>/` | **New runs (2026-12-11, from 16:22)** with the full evidence of HASH_CONTRACT.md. |
| `rerun/plain_<condition>_B_cos/` | New runs without per-week hooks: final hash only. |
| `comparison/` | Earlier vs new for each condition, new B_cos vs new A0, plain vs instrumented. |

No earlier file was overwritten.
