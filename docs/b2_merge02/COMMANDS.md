# 실행 명령 (Windows 11, `<venv>` = 저장소 .venv, Python 3.12.9)

- `<v_main>`: 병합 전 main `9255a54`을 고정한 작업 폴더
- `<v_merged>`: 병합본 `1893b6e`을 고정한 작업 폴더
- `<v_perf04>`: PERF-04 도구를 쓰기 위한 `dc05a08` 작업 폴더
- `<v_perf03>`: PERF-03 `7b9e7f2`
- 실행마다 `NUMBA_CACHE_DIR`을 따로 지정했다.

```
# 병합 전 기록 (<v_main>)
<venv>/python -B tools/reference_hashes.py --check --official
<venv>/python -B tools/reference_hashes.py --check
<venv>/python -m pytest -q -p no:cacheprovider
# 병합 커밋 (임시 작업 폴더, origin/main에서)
git worktree add -b b2-merge-02 <wt> origin/main
git checkout d5c85f4 -- game/ai/determinism.py game/ai/layers.py game/ai/snapshot_cache.py game/core/snapshot.py \
    tests/test_b2_perf02_ai_cache.py tests/test_b2_perf03_cache_safety.py tests/test_b2_perf04_cache_contract.py
git diff --cached --stat d5c85f4 -- game tests data build        # 출력 없음 = 같음
<venv>/python -m pytest -q -p no:cacheprovider -m "not slow"     # 802 passed
git commit ...                                                   # 1893b6e
# 병합 후 검증 (<v_merged>)
<venv>/python -B tools/reference_hashes.py --check [--official]
<venv>/python -m pytest -v tests/test_b2_perf02_ai_cache.py tests/test_b2_perf03_cache_safety.py tests/test_b2_perf04_cache_contract.py
<venv>/python -m pytest -q -rs -p no:cacheprovider
python -I <v_perf04>/tools/b2_perf03/inv_run.py <inv>/runs "base=<v_main>,merged=<v_merged>,mergedoff=<v_merged>|--cache off,mergeduntrusted=<v_merged>|--snapshot untrusted,perf04branch=<v_perf04>,perf03=<v_perf03>" 5
python -I <v_perf04>/tools/b2_perf02/invariance.py <inv>/runs <inv>/tables
python -I <v_perf04>/tools/b2_perf04/repro_a07.py --root <v_merged> --out-dir repro/a07_merged
python -I <v_perf04>/tools/b2_perf03/repro_alias.py --root <v_merged> --out repro/alias_merged.csv
python -I <v_perf04>/tools/b2_perf03/resume_check.py --root <v_merged> --cache on|off --out ...   (그리고 --root <v_main>)
python -I code/merge02_check.py --root <v_merged> --contract LEGACY_A0 --cache on --restore yes --extras yes --out merged_a0_on_restore.jsonl.gz
python -I code/merge02_check.py --root <v_merged> --contract LEGACY_A0 --cache off --restore yes --out merged_a0_off_restore.jsonl.gz
python -I code/merge02_check.py --root <v_merged> --contract LEGACY_A0 --cache on --restore no --out merged_a0_on_straight.jsonl.gz
python -I code/merge02_check.py --root <v_main> --contract LEGACY_A0 --cache na --restore no --out base_main_a0_straight.jsonl.gz
python -I code/merge02_compare.py <a0_1000>
python -I code/merge02_saves.py --tree main_9255a54=<v_main> --out <saves>      (그리고 merged_1893b6e=<v_merged>, --load-from 교차, --compare)
# 시간 한도 시험 (번갈아 10회) 과 구간 분리 (5회)
<venv>/python -m pytest -q -s -p no:cacheprovider tests/test_ai_m2.py::test_ai_tick_overhead     (<v_main>, <v_merged> 번갈아)
python -I code/merge02_tick_split.py <root> split_<v>_<i>.json
# 성능
python -I <v_perf04>/tools/b2_perf02/paired.py --out <bench> --variants "base=<v_main>,merged=<v_merged>,mergedoff=<v_merged>|--cache off" --reps 6 --cases 1836,2035,codex-500-1,m4-600-40,codex-1000-1 --skip-cprofile
python -I <v_perf04>/tools/b2_perf04/eligibility_cost.py --root <v_merged> --cases <bench>/cases --out eligibility_merged.json
python -I code/merge02_perf_table.py <bench> PERFORMANCE_COMPARISON.csv
```

`logs/a0_1000_failed_first_attempt/`: 병합 전 main 1,000주 실행의 첫 시도 기록이다. 점검 스크립트가 `--extras` 옵션으로 main에 없는 PERF 함수를 불러와 실패했다. 그래서 `--extras` 없이 다시 실행했다. 제품 문제가 아니다.
