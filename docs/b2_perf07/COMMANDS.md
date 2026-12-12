# 실제 실행 명령 (Windows 11, Python 3.12.9, `<venv>` = 저장소 .venv)

## 작업 폴더

| 이름 | 커밋 |
|---|---|
| `<v_main>` | `9255a5451b233e8f633078e772fcbb16e6fd13db` |
| `<v_merged>` (p04) | `1893b6e2a4f5aa73cabf95f61b1e60be2966d5c1` |
| `<v_perf05>` | `b70cf8a2cda5322f63f4e7648d5741e12f87ea5b` |
| `<v_perf06>` | `22bdf030fc3e6bfa5b5b2adbbded9d532230393b` |
| `<v_perf07>` | `eaf62a64d0f3a0c3a669a21e8af9a63f6429a3d1` (P07-01 제품 커밋) |
| `<v_perf04>` | `dc05a08` (PERF-04 도구) |

- 실행마다 `NUMBA_CACHE_DIR`을 따로 지정했다.
- 검수 도구는 `tools/b2_perf07/`에 있다. 개발 측정 스크립트는 패키지의 `code/`에 있다.

## 개발 측정 (측정 계획 이전, 판정 외)
```
python -I code/call_profile.py <tree> ...                 # 반복 호출 계측
python -I code/work_cost.py <tree> OUT.json --reps 6|8 [--light]   # 묶음 wc0~wc6, 변형 번갈아
python -I code/hit_micro.py|snap_micro.py|reg_parts.py <tree>      # 마이크로 (정식 측정 뒤 다시 실행해 출력 보존)
python -I tools/b2_perf07/crossover.py <tree> OUT.json             # 경계값 측정
python -I code/dev_summary.py OUT                                  # DEV_ABLATIONS.csv
```

## 도구 시험
```
python -I tools/b2_perf07/race_check.py <wt-perf07> <empty dir> 8        (3회 실행. 이전 bench.py와 비교했다)
python -I tools/b2_perf07/m02_runner.py <out> trial-20261212a m02_config.json S1,W,S2a,S3L1 --trial-rounds 1
```

## 정식 측정 (측정 계획 `54493e1` 이후)
```
python -I tools/b2_perf07/m02_runner.py <out> formal-20261212-1 m02_config.json S1,W,S2a,S3L1
    S1 = <venv>/python -m pytest -q -s -p no:cacheprovider tests/test_ai_m2.py::test_ai_tick_overhead (변형별 24회, Williams 순서)
python -I tools/b2_perf07/m02_analyze.py <out>/formal-20261212-1 <analysis>
```

## 회귀 (`code/chain07.sh reg-20261212-1`, `code/chain07b.sh reg-20261212-2`)
```
<venv>/python -m pytest -q -p no:cacheprovider -rs --junitxml=...                                   (<v_perf07>)
<venv>/python -m pytest -v tests/test_b2_perf0[2-6]*.py tests/test_b2_perf07_targeted_cache.py       (ORIGINAL)
<venv>/python -m pytest -v --snap-list-threshold=product tests/test_b2_perf0[2-6]*.py                (CONTRACT_ADJUSTED 증빙)
<venv>/python -m pytest -v tests/test_b2_perf0[2-6]*.py                                              (<v_perf06>, 참고)
<venv>/python -B tools/reference_hashes.py --check [--official]
python -I tools/b2_perf07/inv_run.py <out> I1 "base=<v_main>,perf07=<v_perf07>,perf07off=<v_perf07>|--cache off,perf07untrusted=<v_perf07>|--snapshot untrusted,perf06=<v_perf06>,perf05=<v_perf05>" 5
python -I tools/b2_perf07/invariance.py <out>/I1/runs <out>/I1/tables
python -I <v_perf04>/tools/b2_perf04/repro_a07.py --root <v_perf07> --out-dir repro/a07
python -I tools/b2_perf07/repro_a07.py --root <v_perf07> --out-dir a07_t0 --snap-list-threshold 0     (그리고 256)
python -I <v_perf04>/tools/b2_perf03/repro_alias.py --root <v_perf07> --out repro/alias.csv
python -I <v_perf04>/tools/b2_perf03/resume_check.py --root <v_perf07> --cache on|off --out repro/resume_<c>.json
python -I code/ext_probe.py <v_perf07> ext_perf07.json
python -I code/merge02_check.py --root <v_perf07> --contract LEGACY_A0 --cache on|off --restore yes|no [--extras yes] --out ...  (4회, main 포함)
python -I code/merge02_saves.py --tree main_9255a54=<v_main> | perf07=<v_perf07> [--load-from ...] ; --compare
python -I tools/b2_perf07/paired.py --out <out> --run-id B1 --reps 6 --variants "base=<v_main>,perf06=<v_perf06>,perf07=<v_perf07>,perf07off=<v_perf07>|--cache off"
python -I <v_perf04>/tools/b2_perf04/eligibility_cost.py --root <tree> --cases <bench cases> --out ...   (p06·p07 번갈아 3회)
python -I code/orig_vs_adj.py <reg> ORIGINAL_VS_ADJUSTED_TESTS.csv ; python -I code/fail_lines.py ...
python -I code/perf07_bench_table.py <bench run> PERFORMANCE_COMPARISON.csv
```

`reg-20261212-1`의 45개 비교와 규모 비교 단계는 경로 표기 때문에 실패했다(P07-OI-06). 그래서 이 두 단계만 `reg-20261212-2`에서 `D:/` 경로로 다시 실행했다.
