# tools/b2_perf07 — B2-PERF-07 review tools (Windows and Linux)

Review tools only; nothing here is imported by the game. Every runner writes into its own run directory
`OUT/<RUN_ID>/` and refuses an existing one, so earlier evidence is never reused or overwritten.

| Tool | Purpose |
|---|---|
| `m02_runner.py` | M02-01 protocol series S1 (the unchanged pytest timing test, 24 x 5 variants), W (work cost), S2a (per-week probe), S3L1 (probe under a stated busy-loop load) |
| `m02_probe.py` | per-week wall / thread CPU / GC / allocations / context switches of the test's measured span (from B2-PERF-06) |
| `work_cost.py` | target metric: per-week minimum over 8 in-process repetitions of the test's span |
| `m02_analyze.py` | applies docs/b2_perf07/M02_01_PROTOCOL.md section 4 |
| `paired.py`, `bench.py` | scenario / scale benchmark (1836, 1957, 2035, 500/1, 600/40, 1000/1) with weekly AI command and state hashes |
| `inv_run.py`, `invariance.py` | the 45 AI-command / state-hash comparisons |
| `crossover.py` | break-even array size of the tolist cache (P07-01's threshold) |
| `race_check.py` | N processes create the same case file at once; all must succeed with identical content |

## Linux (Codex audit environment), same commands

Each variant must be a clean checkout of the SHA in the protocol. Write `config.json` as shown below.

```json
{"variants": {"main": "/w/main", "p04": "/w/p04", "p05": "/w/p05", "p06": "/w/p06", "p07": "/w/p07"}}
```

Then run the following.

```sh
python -I tools/b2_perf07/m02_runner.py /w/out linux-RUN1 config.json S1,W,S2a,S3L1
python -I tools/b2_perf07/m02_analyze.py /w/out/linux-RUN1 /w/out/linux-RUN1/analysis
python -I tools/b2_perf07/paired.py --out /w/bench --run-id linux-B1 --reps 6 \
  --variants "base=/w/main,perf06=/w/p06,perf07=/w/p07,perf07off=/w/p07|--cache off"
python -I tools/b2_perf07/inv_run.py /w/inv linux-I1 "base=/w/main,perf07=/w/p07,perf07off=/w/p07|--cache off" 4
python -I tools/b2_perf07/invariance.py /w/inv/linux-I1/runs /w/inv/linux-I1/tables
python -I tools/b2_perf07/race_check.py /w/p07 /w/race-empty-dir 8
```

On Linux, `m02_probe.py` reads `thread_time_ns`, `getrusage(RUSAGE_THREAD)` and the cgroup `cpu.stat` every week.

For the cache-contract suites, run the following in the p07 checkout:
- the ORIGINAL run: `pytest tests/test_b2_perf0[2-7]*.py`
- the product-threshold run: `pytest --snap-list-threshold=product tests/test_b2_perf0[2-6]*.py`. The expected differences are listed in `docs/b2_perf07/ORIGINAL_VS_ADJUSTED_TESTS.csv`.
- on Linux the fork test is no longer skipped: `tests/test_b2_perf04_cache_contract.py::test_real_fork_child`.

## Windows note (Git Bash)

In a "name=path" argument (`--variants`, the `inv_run.py` variant list), write Windows paths as `D:/...`.
Git Bash converts a bare `/d/...` argument, but it does not convert one inside `name=/d/...,name2=/d/...`.
If that happens, every variant except the first stops with rc 1 ("game imported from ..., expected --root ...").
This is what happened in B2-PERF-07 run `reg-20261212-1`, recorded as P07-OI-06.

## Helpers copied in for the B2-AUDIT-10 request (unchanged, review only)

| File | Origin | Use |
|---|---|---|
| `merge02_check.py` | B2-MERGE-02 check (scratch, used by PERF-06/07) | 2035 A0 1,000 weeks, cache on/off, restore at week 500 |
| `merge02_saves.py` | B2-MERGE-02 saves (scratch) | save format 6 byte comparison and cross-load |
| `ext_probe.py` | B2-PERF-06 (scratch) | issued record of StateSnapshot subtypes |
| `perf07_bench_table.py` | B2-PERF-07 (scratch) | PERFORMANCE_COMPARISON.csv and the protocol's L1 / R1 checks from a paired.py run |

```sh
python -I tools/b2_perf07/merge02_check.py --root <p07> --contract LEGACY_A0 --cache on --restore yes --extras yes --out a0_on_restore.jsonl.gz
python -I tools/b2_perf07/merge02_saves.py --tree main_9255a54=<main> --out saves ; ... --tree perf07=<p07> --out saves
python -I tools/b2_perf07/merge02_saves.py --tree perf07=<p07> --out saves --load-from saves/main_9255a54 ; --compare saves
```
