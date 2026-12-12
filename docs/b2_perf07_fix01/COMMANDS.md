# FIX01 실제 실행 명령 (Windows 11, Python 3.12.9)

`<venv>` = 저장소 `.venv`. 경로는 모두 `D:/...` 형식으로 넘겼다(P07-OI-06의 MSYS 경로 문제를 피하기 위해).

## 작업 폴더

| 이름 | 커밋 |
|---|---|
| `<v_main>` | `9255a5451b233e8f633078e772fcbb16e6fd13db` |
| `<v_merged>` (p04) | `1893b6e2a4f5aa73cabf95f61b1e60be2966d5c1` |
| `<v_perf05>` | `b70cf8a2cda5322f63f4e7648d5741e12f87ea5b` |
| `<v_perf06>` | `22bdf030fc3e6bfa5b5b2adbbded9d532230393b` |
| `<v_perf07>` | `eaf62a64d0f3a0c3a669a21e8af9a63f6429a3d1` |
| `<v_f01>` | `c4836c4b15eda82e645db55cf06fe34790128a66` |
| `<wt_check>` | `e805713`에 성능 파일을 커밋 순서대로 하나씩 더한 검사용 폴더 |

- 실행마다 `NUMBA_CACHE_DIR`을 따로 지정했다.

## 커밋 전 검사 (커밋마다)
```
<venv>/python -m pytest -m "not slow" -q -p no:cacheprovider          (<wt_check>, 상태 s1~s4, s4b)
<venv>/python -m pytest -q -s -p no:cacheprovider tests/test_ai_m2.py::test_ai_tick_overhead   (s4 단독 5회)
```

## 개발 측정 (판정 외, 패키지 `code/`)
```
wloop.sh RUNID ROUNDS name=root ...          (work_cost.py를 번갈아 실행, REPS 3 또는 8)
python -I floor.py w/RUNID                   (주별 최솟값 바닥 비교)
python -I abpair.py x 6 18 main=<v_main> f5=<dev f5> p06=<v_perf06>   (CPU 6 고정, 번갈아 18회)
python -I regbench.py | snapparts.py | misscost.py | prof.py <tree>   (마이크로·분해 측정)
```

## 정식 측정 (계획 `7f6ff3b` 이후)
```
python -I tools/b2_perf07_fix01/m02_runner.py <m02> trial-fix01-a <config> S1,W,S2a,S3L1 --trial-rounds 1   (도구 시험, 판정 외)
python -I tools/b2_perf07_fix01/m02_runner.py <m02> formal-fix01-1 <config> S1,W,S2a,S3L1
python -I tools/b2_perf07_fix01/m02_analyze.py <m02>/formal-fix01-1 <m02>/formal-fix01-1_analysis
```
- `<config>`의 변형: main, p04, p06, p07, f01

## 회귀 (`code/chain_fix01.sh reg-fix01-1`)
- 단계: full, cache_contract, refhash, inv(45), repro(a07 x3, alias, resume on/off), c02(p07/p06/f01), ext, A0 1,000주(4개), saves, race(3), r1codepath(p06/p07/f01 x 2사례), bench(paired 6회)
- 정식 측정이 끝난 뒤에 실행했다. 동시에 돌리지 않았다.

## 추가 기록
```
python -I tools/b2_perf07/r1_codepath.py --root <v_main> --case codex-500-1|codex-1000-1 ... (main 추가)
python -I code/a0cmp.py <base jsonl.gz> <f01 jsonl.gz ...>                          (A0 주별 비교)
python -I code/c01_table.py docs/b2_perf07/PRODUCT_THRESHOLD_FAILING_LINES.csv <cache_contract.xml> C01_TESTS.csv
python -I tools/b2_perf07/perf07_bench_table.py <bench>/B1 PERFORMANCE_COMPARISON.csv
git diff --exit-code 22bdf030 c4836c4 -- tests/test_b2_perf03_cache_safety.py
```
