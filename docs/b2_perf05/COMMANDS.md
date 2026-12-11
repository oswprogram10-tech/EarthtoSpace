# 실행 명령 (Windows 11, `<venv>` = 저장소 .venv, Python 3.12.9)

작업 폴더:
- `<v_main>` = `9255a54`, `<v_perf03>` = `7b9e7f2`, `<v_perf04>` = `dc05a08`(PERF-04 도구), `<v_merged>` = `1893b6e`
- `<v_c1>` = `3ce491a`, `<v_c2>` = `fe97244`, `<v_c3>` = `5104c30`, `<v_perf05>` = `b70cf8a`

실행마다 `NUMBA_CACHE_DIR`을 따로 지정했다. `code/`는 이 패키지에 들어 있는 측정 스크립트다.

```
# 분석 (변형마다 번갈아)
python -I code/profile_m2.py <root> prof/<v>_r<i>.json [--cprofile]
python -I code/layer_times.py <root> lt2/<v>_<i>.json
python -I code/candidates_micro.py <out.json>
python -I code/merge02_tick_split.py <root> inc2/<v>_<i>.json
# 시험
<venv>/python -m pytest -q -p no:cacheprovider -m "not slow"          (커밋 전)
<venv>/python -m pytest -q -p no:cacheprovider -rs --junitxml=...      (전체, 2회)
<venv>/python -m pytest -v tests/test_b2_perf02_ai_cache.py tests/test_b2_perf03_cache_safety.py tests/test_b2_perf04_cache_contract.py tests/test_b2_perf05_small_scenario.py
<venv>/python -B tools/reference_hashes.py --check [--official]
# 동등성·반례·재개
python -I <v_perf04>/tools/b2_perf03/inv_run.py <inv>/runs "base=<v_main>,perf05=<v_perf05>,perf05off=<v_perf05>|--cache off,perf05untrusted=<v_perf05>|--snapshot untrusted,perf04merged=<v_merged>,perf03=<v_perf03>" 5
python -I <v_perf04>/tools/b2_perf02/invariance.py <inv>/runs <inv>/tables
python -I <v_perf04>/tools/b2_perf04/repro_a07.py --root <v_perf05> --out-dir repro/a07
python -I <v_perf04>/tools/b2_perf03/repro_alias.py --root <v_perf05> --out repro/alias.csv
python -I <v_perf04>/tools/b2_perf03/resume_check.py --root <v_perf05> --cache on|off --out repro/resume_<c>.json
# 1,000주 A0 (4개 병렬)
python -I code/merge02_check.py --root <v_perf05> --contract LEGACY_A0 --cache on --restore yes --extras yes --out perf05_a0_on_restore.jsonl.gz
python -I code/merge02_check.py --root <v_perf05> --contract LEGACY_A0 --cache off --restore yes --out perf05_a0_off_restore.jsonl.gz
python -I code/merge02_check.py --root <v_perf05> --contract LEGACY_A0 --cache on --restore no --out perf05_a0_on_straight.jsonl.gz
python -I code/merge02_check.py --root <v_main> --contract LEGACY_A0 --cache na --restore no --out base_main_a0_straight.jsonl.gz
python -I code/perf05_compare.py <a0_1000>
# 저장 형식 6
python -I code/merge02_saves.py --tree main_9255a54=<v_main> --out <saves>    (그리고 perf05=<v_perf05>, --load-from 교차, --compare)
# M02-01: 20회 x 3변형, 회차마다 순서 회전 (pytest, 그다음 tick_dist)
<venv>/python -m pytest -q -s -p no:cacheprovider tests/test_ai_m2.py::test_ai_tick_overhead
python -I code/tick_dist.py <root> dist_<v>_<i>.json
# 대규모 벤치
python -I <v_perf04>/tools/b2_perf02/paired.py --out <bench> --variants "base=<v_main>,perf04merged=<v_merged>,perf05=<v_perf05>,perf05off=<v_perf05>|--cache off" --reps 6 --cases 1836,2035,codex-500-1,m4-600-40,codex-1000-1 --skip-cprofile
python -I code/perf05_perf_table.py <bench> PERFORMANCE_COMPARISON.csv
python -I <v_perf04>/tools/b2_perf04/eligibility_cost.py --root <root> --cases <bench>/cases --out ...   (3회 번갈아)
```
