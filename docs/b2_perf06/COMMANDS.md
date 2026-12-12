# 실제 실행 명령 (Windows 11, `<venv>` = 저장소 .venv, Python 3.12.9)

작업 폴더:

| 이름 | 커밋 |
|---|---|
| `<v_main>` | `9255a54` |
| `<v_merged>` | `1893b6e` |
| `<v_perf05>` | `b70cf8a` |
| `<v_perf06>` | `c7e0518` (제품 = `305723f`) |
| `<v_perf04>` | `dc05a08` (PERF-04 도구) |
| `<v_perf03>` | `7b9e7f2` |

실행마다 `NUMBA_CACHE_DIR`을 따로 지정했다. `code/`는 이 패키지에 들어 있다.

```
# 입력: AUDIT-09 주 보고서 (Drive 연결로 받음, SHA-256 확인, 새 빈 폴더에 풀기, python -I)
# FIX06-01
<venv>/python -m pytest -q -p no:cacheprovider tests/test_b2_perf06_snapshot_extension.py      (<v_perf06>; 수정을 뺀 상태; <v_merged>에 시험 파일만 복사해서도 실행)
<venv>/python -m pytest -q -p no:cacheprovider -m "not slow"                                     (커밋 전마다)
python -I code/ext_probe.py <tree> ext_<name>.json                                                  (PERF-04 / PERF-05 / PERF-06)
python -I code/reg_micro.py <tree> reg_micro/<name>_<i>.json                                        (4회 번갈아)
# FIX06-02 (계획 M02_01_PROTOCOL.md)
python -I code/m02_probe.py <tree> prime/<v>.json --label prime                                     (Numba 캐시 준비, 판정 외)
python -I code/m02_runner.py m02 S1,S2a,S2b,S3      # S1 = 아래 명령을 변형별 24회, Williams 순서
    <venv>/python -m pytest -q -s -p no:cacheprovider tests/test_ai_m2.py::test_ai_tick_overhead
python -I code/m02_runner.py m02 S3L1R              # S3 L1 주별 자료가 덮어쓰여서 L1만 다시 실행
python -I code/m02_analyze.py m02 m02_out
# 회귀 (code/chain06.sh)
<venv>/python -m pytest -q -p no:cacheprovider -rs --junitxml=...
<venv>/python -m pytest -v tests/test_b2_perf02_ai_cache.py tests/test_b2_perf03_cache_safety.py tests/test_b2_perf04_cache_contract.py tests/test_b2_perf05_small_scenario.py tests/test_b2_perf06_snapshot_extension.py
<venv>/python -B tools/reference_hashes.py --check [--official]
python -I <v_perf04>/tools/b2_perf03/inv_run.py inv/runs "base=<v_main>,perf06=<v_perf06>,perf06off=<v_perf06>|--cache off,perf06untrusted=<v_perf06>|--snapshot untrusted,perf05=<v_perf05>,perf04merged=<v_merged>" 5
python -I <v_perf04>/tools/b2_perf02/invariance.py inv/runs inv/tables
python -I <v_perf04>/tools/b2_perf04/repro_a07.py --root <v_perf06> --out-dir repro/a07
python -I <v_perf04>/tools/b2_perf03/repro_alias.py --root <v_perf06> --out repro/alias.csv
python -I <v_perf04>/tools/b2_perf03/resume_check.py --root <v_perf06> --cache on|off --out repro/resume_<c>.json
python -I code/merge02_check.py --root <v_perf06> --contract LEGACY_A0 --cache on --restore yes --extras yes --out perf06_a0_on_restore.jsonl.gz
python -I code/merge02_check.py --root <v_perf06> --contract LEGACY_A0 --cache off --restore yes --out perf06_a0_off_restore.jsonl.gz
python -I code/merge02_check.py --root <v_perf06> --contract LEGACY_A0 --cache on --restore no --out perf06_a0_on_straight.jsonl.gz
python -I code/merge02_check.py --root <v_main> --contract LEGACY_A0 --cache na --restore no --out base_main_a0_straight.jsonl.gz
python -I code/perf06_compare.py a0_1000
python -I code/merge02_saves.py --tree main_9255a54=<v_main> --out saves   (그리고 perf06=<v_perf06>, --load-from 교차, --compare)
python -I <v_perf04>/tools/b2_perf02/paired.py --out bench --variants "base=<v_main>,perf05=<v_perf05>,perf06=<v_perf06>,perf06off=<v_perf06>|--cache off" --reps 6 --cases 1836,2035,codex-500-1,m4-600-40,codex-1000-1 --skip-cprofile
python -I code/perf06_perf_table.py bench PERFORMANCE_COMPARISON.csv
python -I <v_perf04>/tools/b2_perf04/eligibility_cost.py --root <tree> --cases bench/cases --out ...      (3회 번갈아)
```

Linux에서 다시 실행하려면 `m02_runner.py`의 `V` 경로를 바꾼다. `m02_probe.py`는 Linux에서 스레드 CPU(`CLOCK_THREAD_CPUTIME_ID`), `getrusage(RUSAGE_THREAD)`, cgroup `cpu.stat`을 주별로 기록한다.
