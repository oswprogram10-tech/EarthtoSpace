# B2-AUDIT-10 요청서 — B2-PERF-07 독립 검수와 Linux 측정

요청일: 2026-12-12. 요청자: 사용자 (B2-PERF-07 다음 단계 ① 선택).
검수 대상의 자체 판정은 **BLOCKED**다(Windows M02-01 관문에서 p07이 21/24).
이 검수의 목적은 두 가지다.
- 자체 보고를 믿지 않고 독립적으로 확인한다.
- Linux에서 같은 관문을 처음으로 측정한다.

## 0. 대상 (전체 SHA로 확인할 것)
저장소: `oswprogram10-tech/EarthtoSpace`, 브랜치: `b2-perf-07-targeted-ai-cache`

| 이름 | 전체 SHA | 내용 |
|---|---|---|
| main | `9255a5451b233e8f633078e772fcbb16e6fd13db` | 기준 |
| p04 | `1893b6e2a4f5aa73cabf95f61b1e60be2966d5c1` | 브랜치 `b2-merge-02-perf04-held` |
| p05 | `b70cf8a2cda5322f63f4e7648d5741e12f87ea5b` | 브랜치 `b2-perf-05-small-scenario` |
| p06 | `22bdf030fc3e6bfa5b5b2adbbded9d532230393b` | 브랜치 `b2-perf-06-contract-stability` |
| **p07 제품** | `eaf62a64d0f3a0c3a669a21e8af9a63f6429a3d1` | P07-01 (`game/ai/layers.py`만 바뀜) |
| p07 HEAD | `2cfc0b3641bdf32e32cfb29e56be782d42c952d6` | 도구·시험·보고서 포함 |

변형마다 그 SHA로 따로 꺼낸 깨끗한 작업 폴더를 쓴다(`git worktree add --detach`).

- **측정에 쓰는 p07 트리:** `eaf62a6`. Windows 측정과 같은 트리다.
- **도구와 문서:** HEAD(`2cfc0b3`)의 `tools/b2_perf07/`와 `docs/b2_perf07/`를 쓴다.
- **Windows 원시 자료:** 사용자 드라이브의 `b2_perf_07_targeted_ai_cache_review.zip`, `b2_perf_07_raw_part01~05.zip`, `b2_perf_07_EXTERNAL_MANIFEST_v2.txt`에 있다.
  - 받을 수 있으면 매니페스트 v2의 SHA-256으로 확인한다. 받을 수 없으면 "미확인"으로 적는다.
  - v1 매니페스트는 업로드되지 못한 분할을 가리킨다. 쓰지 않는다.

## 1. 지킬 것 (어기면 검수 무효)
- **바꾸지 말 것:**
  - 제품 코드, 시험 단언, 시간 한도(평균 < 2.0ms, 최대 < 8.0ms)
  - 회차 수(변형별 24회)와 순서 교차 규칙
  - 공식 해시(`--check --official`의 의미), 공식 기획서
- **하지 말 것:**
  - main 병합, main 푸시, 강제 푸시
  - 기존 커밋 삭제
- **실패 기록:**
  - 지우거나 다시 돌려 덮지 않는다.
  - 다시 돌릴 때는 새 실행 ID를 쓰고, 이유를 적는다.
- **Linux 도구 문제:** 도구의 Linux 경로는 한 번도 실행되지 않았다(NOT_RUN).
  - 도구가 Linux에서 실패하면 **도구만** 고친다. 무엇을 왜 고쳤는지 diff와 함께 적는다.
  - 측정 방법이나 판정 기준을 바꾸는 수정은 하지 않는다.
- **결과에 따른 판단 범위:**
  - 성능 관문이 실패해도 한도를 바꾸거나 회차를 빼지 않는다. 원인 분석만 한다.
  - B2 완료, M4 해제, 제품 GO, 병합 승인은 선언하지 않는다. 판정은 검수 의견이다. 병합에는 사용자 최종 승인이 따로 필요하다.
- **증빙:** 로컬 사용자 이름, 홈 경로, 이메일을 넣지 않는다.

## 2. 측정 환경 기록 (Linux)
아래 항목을 모든 결과와 함께 적는다.
- 하드웨어: CPU 모델, 논리 코어 수, 주파수 고정 여부
- 운영체제: 커널, 배포판
- 격리: 컨테이너 여부, cgroup의 `cpu.max`와 `cpu.stat`(throttling)
- 소프트웨어: Python, NumPy, Numba, llvmlite 버전, `NUMBA_NUM_THREADS`
- 다른 작업: 측정 중 다른 작업이 있었는지

측정은 다른 무거운 작업이 없는 상태에서 하나씩 실행한다. 부하를 일부러 주는 실행은 S3L1뿐이다.

## 3. 할 일

### A. 코드 검수 (P07-01과 시험 변경)
1. `git diff 22bdf03 eaf62a6 -- game/` 결과가 `layers.py`의 `_snap_list`와 상수뿐인지 확인한다. 아래 질문을 직접 따져 본다.
   - 작은 배열 경로가 오래된 값이나 공유된 값을 돌려줄 수 있는가?
   - 메타데이터(dtype, shape, strides) 변경으로 크기가 경계(256)를 넘을 때 안전한가?
   - 프로세스 격리, 신뢰하지 않는 스냅숏, 별칭 반례가 지켜지는가?
   - 호출하는 쪽 코드 중에 리스트와 튜플의 차이에 의존하는 곳이 있는가? (`_snap_list`가 돌려준 값을 바꾸거나, 해시하거나, `is`로 비교하는 곳)
2. `tests/conftest.py`의 ORIGINAL 고정(임계값 0)이 원래 시험의 의미를 지키는지 본다. `--snap-list-threshold=product` 옵션도 함께 본다.
3. `docs/b2_perf07/ORIGINAL_VS_ADJUSTED_TESTS.csv`의 35개를 확인한다.
   - "값 차이 0건"이라는 주장이 맞는지 본다.
   - 실패 지점 뒤에서 실행되지 않은 값 단언이 정말 정의상 같은지 본다.
   - 큰 배열 쪽 대응 시험이 같은 성질을 검사하는지 본다.
4. B2-U20 위반이 없는지 확인한다. 후보, 주기, 평가 범위, 판단 품질, 명령, 시뮬레이션 결과 중 줄어든 것이 있으면 안 된다.

### B. 정확성 (Linux)
```
pytest -q -p no:cacheprovider -rs                                              # p07 HEAD, 전체
pytest -v tests/test_b2_perf0[2-6]*.py tests/test_b2_perf07_targeted_cache.py  # ORIGINAL (fork 시험이 실행되어야 함)
pytest -v --snap-list-threshold=product tests/test_b2_perf0[2-6]*.py           # 35개 차이가 Windows와 같은지
python -B tools/reference_hashes.py --check ; python -B tools/reference_hashes.py --check --official
python -I tools/b2_perf07/inv_run.py OUT linux-I1 "base=<main>,perf07=<p07>,perf07off=<p07>|--cache off,perf07untrusted=<p07>|--snapshot untrusted,perf06=<p06>,perf05=<p05>" 4
python -I tools/b2_perf07/invariance.py OUT/linux-I1/runs OUT/linux-I1/tables  # 45/45 기대
python -I tools/b2_perf07/repro_a07.py --root <p07> --out-dir a07_t0 --snap-list-threshold 0   # PERF-06과 같아야 함 (fork 행 포함)
python -I tools/b2_perf07/repro_a07.py --root <p07> --out-dir a07_t256
python -I tools/b2_perf07/race_check.py <p07> <새 빈 폴더> 8                     # 3회
```
- Windows와 Linux 사이의 해시 차이는 B_cos 등 이미 알려진 차이와 구분해서 적는다.
- 위 명령으로 확인할 수 있는 것은 "Linux 안에서 p07과 base가 같은가"다. 그 범위를 적는다.

### C. M02-01 Linux 측정 (`docs/b2_perf07/M02_01_PROTOCOL.md`의 기준 그대로)
```
# config.json: {"variants": {"main": "<main>", "p04": "<p04>", "p05": "<p05>", "p06": "<p06>", "p07": "<p07 = eaf62a6>"}}
python -I tools/b2_perf07/m02_runner.py OUT linux-M1 config.json S1,W,S2a,S3L1
python -I tools/b2_perf07/m02_analyze.py OUT/linux-M1 OUT/linux-M1/analysis
```
- **G1 (관문):** p07이 S1에서 24/24를 통과해야 한다.
- **T1 (목표):** W의 p07 ÷ main 중앙값이 1.10 이하인지 본다. 부트스트랩 95% 구간도 적는다.
- S2a와 S3L1은 진단용이다. 느린 주를 분류한다.
- 실행 전에 `--trial-rounds 1`로 도구 시험을 해도 된다. 단, 실행 ID를 따로 쓰고 판정에는 쓰지 않는다.
- 비교를 위해 Windows 결과(`M02_01_RESULTS.md`)를 나란히 적는다.

### D. 규모 비교 (Linux)
```
python -I tools/b2_perf07/paired.py --out OUT --run-id linux-B1 --reps 6 \
  --variants "base=<main>,perf06=<p06>,perf07=<p07>,perf07off=<p07>|--cache off"
```
- **L1:** 600/40에서 p07 ÷ p06이 AI와 주 전체 모두 1.03 이하인지 본다.
- **R1:** 다른 사례에서 p07 ÷ p06(주 전체)이 1.05를 넘는지 본다.
- 144회 모두 해시가 base와 같아야 한다.
- 표 작성에는 `tools/b2_perf07/perf07_bench_table.py`를 써도 된다.

### E. 1,000주와 저장 (가능하면)
- 2035 A0 1,000주를 캐시를 켜고·끄고, 500주에서 복원하는 경우까지 돌린다. 최종 해시가 main과 같은지 본다.
- 저장 형식 6이 main ↔ p07 사이에서 바이트까지 같고 서로 읽히는지 본다.
- 도구는 `tools/b2_perf07/merge02_check.py`, `tools/b2_perf07/merge02_saves.py`다. 명령은 README에 있다.
- 실행하지 못하면 NOT_RUN으로 적는다.

## 4. 결과물
ZIP `b2_audit_10_perf07_review.zip`. 원시 자료는 별도 분할 ZIP으로 만들고, 각 3.5 MB 이하로 한다(드라이브 업로드 한계). 외부 매니페스트에 크기와 SHA-256을 적는다.

| 파일 | 내용 |
|---|---|
| `AUDIT_VERDICT.md` | GO / CONDITIONAL_GO / NO-GO 검수 의견과 근거. 조건이 있으면 번호를 붙인다 |
| `FINDINGS.csv` | id, 심각도, 파일:줄, 주장, 재현 방법, 상태 |
| `LINUX_ENVIRONMENT.md` | 2절 항목 |
| `LINUX_M02_01_RESULTS.md` + 원시 CSV/로그 | S1, W, S2a, S3L1과 Windows 비교 |
| `LINUX_REGRESSION.md` + 로그 | B, D, E의 결과. 해시 비교 범위 포함 |
| `CLAIM_CHECK.csv` | 자체 보고(`VERDICT.md`, `EXECUTIVE_SUMMARY.md`, `CACHE_CONTRACT_REGRESSION.md`)의 주장마다 확인함 / 반박됨 / 미확인 |
| `TOOL_CHANGES.md` | Linux에서 도구를 고쳤다면 diff와 이유 |
| `EVIDENCE_LIMITATIONS.md`, `SHA256SUMS.txt` | |
