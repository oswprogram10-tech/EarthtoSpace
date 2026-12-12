# B2-AUDIT-11 요청서 — B2-PERF-07 FIX01 독립 재검수 (Windows 증빙 확인 + Linux 측정)

요청일: 2026-12-12. 승인 기록: DEC-0259.
기준: B2-AUDIT-10 (종합 NO-GO, 최종 병합 NO-GO).

**자체 판정은 BLOCKED다.**
- Windows에서 T1이 1.1375로 목표 1.10을 넘었다.
- 기능, 계약, G1 24/24는 통과했다.

이 재검수의 목적:
- 자체 보고를 믿지 않고 결함별로 다시 재현·확인한다.
- Linux에서 FIX01을 처음 측정한다.

## 0. 대상 (전체 SHA로 확인할 것)
- 저장소: `oswprogram10-tech/EarthtoSpace`
- 브랜치: `b2-perf-07-fix01` (main 아님)

| 이름 | 전체 SHA | 내용 |
|---|---|---|
| main | `9255a5451b233e8f633078e772fcbb16e6fd13db` | 기준 |
| p04 | `1893b6e2a4f5aa73cabf95f61b1e60be2966d5c1` | 측정 비교용 |
| p06 | `22bdf030fc3e6bfa5b5b2adbbded9d532230393b` | 캐시 계약이 같은 이전 후보 |
| p07 | `eaf62a64d0f3a0c3a669a21e8af9a63f6429a3d1` | B2-AUDIT-10 대상 (재현용) |
| **f01 제품** | `c4836c4b15eda82e645db55cf06fe34790128a66` | FIX01 제품 트리 |
| f01 도구 | `6ce625d` | R1 계수기, C02 재현기, f01용 측정 실행기 |
| f01 측정 계획 | `7f6ff3b54749ee0f069834b0a60746354d0e234d` | 정식 측정 전에 고정·푸시 |
| f01 HEAD | 이 요청서가 들어간 커밋 | 보고서와 증빙 표 |

- 변형마다 그 SHA로 따로 꺼낸 깨끗한 작업 폴더를 쓴다(`git worktree add --detach`).
- 도구와 문서는 f01 HEAD의 것을 쓴다.

**결함별 수정 커밋:**

| ID | 커밋 |
|---|---|
| C01, C02 | `1d0647e` |
| TOOL01 | `e805713` |
| T1 | `592702c`, `412d660`, `87c0379`, `c4836c4` |
| R1 | 제품 변경 없음. 코드 경로 증명 도구 `6ce625d` |
| M02-01 | 제품 변경 없음. 측정 계획 `7f6ff3b` |

**Windows 원시 증빙:** 사용자 드라이브 검수 폴더의 `b2_perf_07_fix01_*` 파일.
- `b2_perf_07_fix01_EXTERNAL_MANIFEST.txt`의 SHA-256으로 확인한다.
- 받을 수 없으면 "미확인"으로 적는다.

## 1. 지킬 것 (어기면 검수 무효)
- **바꾸지 않는다:**
  - 제품 코드, 시험 단언, 시간 한도(평균 < 2.0ms, 최대 < 8.0ms)
  - 회차 수, Williams 순서, T1 목표 1.10
  - 공식 해시와 `--check --official`의 의미, 공식 기획서
- **하지 않는다:**
  - main 병합·푸시, 강제 푸시, 기존 커밋 삭제
  - 캐시 계약 완화
  - Linux 결과로 Windows 결과를 대신하거나, 그 반대로 하는 것
- **실패 기록:** 지우거나 덮지 않는다. 다시 돌릴 때는 새 실행 ID를 쓰고 이유를 적는다.
- **도구가 Linux에서 실패하면:** 도구만 고치고 diff와 이유를 적는다.
- **선언하지 않는다:**
  - B2 완료, M4 해제, 제품 GO, 병합 승인, DET-04 병합, B_cos 기본값 변경
- **H01:** 공식 해시 rc1은 별도의 미해결 선행 조건이다. 이번 판정과 섞지 않는다.
- **증빙:** 로컬 사용자 이름, 홈 경로, 이메일을 넣지 않는다.

## 2. 환경 기록 (Linux)
- 하드웨어: CPU 모델, 논리 코어 수, 주파수 고정 여부
- 운영체제: 커널, 배포판
- 격리: 컨테이너 여부, cgroup `cpu.max`, `cpu.stat`
- 소프트웨어: Python, NumPy, Numba, llvmlite 버전
- 측정 중 다른 작업이 있었는지

B2-AUDIT-10과 같은 환경이면 같다고 적고, 다른 점만 기록한다.

## 3. 할 일

### A. 코드 검수
1. `git diff 22bdf030 c4836c4 -- game/`을 읽는다. 아래를 확인한다.
   - 모든 조회에서 계약 검사가 다음 순서로 전부 실행되는가: pid, 슬롯, 미등록 필드, 배열 동일성, 불변 메모리, dtype/shape/strides/base
   - 실패하면 `cached()`로 넘어가 같은 우회 사유가 기록되는가
   - 성능 변경이 AI 판단 결과를 바꿀 수 있는 곳이 있는가. 특히:
     - `layers.py`의 정수 읽기를 공유 리스트로 바꾼 곳
       - float32 비교는 NumPy에 남겼다고 주장한다. 그 주장이 맞는지 확인한다.
     - 시장 밴드 계산을 시장마다 한 번으로 옮긴 곳 (순서와 건너뛰기 조건)
     - `_ro_copy`의 `np.ndarray(shape, dtype, bytes)` (0차원, 크기 0, Fortran 순서, strided, bool, 3차원 배열)
     - `_register_issued`의 bytes base 지름길
     - `_stagger_key`, `country_key` 메모 (str이 아닌 입력)
2. `TEST_CHANGES.csv`의 시험 변경이 단언을 느슨하게 했는지 본다.
   - `tests/test_b2_perf03_cache_safety.py`가 PERF-06 원문과 같은지 확인한다(`git diff 22bdf030 c4836c4 -- tests/test_b2_perf03_cache_safety.py`).

### B. 결함별 재현과 확인 (Linux, 그리고 가능하면 Windows 원시 자료 대조)
| ID | 할 일 | 기대 |
|---|---|---|
| C01 | f01에서 `pytest -v -rs tests/test_b2_perf0[2-7]*.py` (제품 구성 = 기본 구성) | 152개 모두 통과 (Linux에서는 `test_real_fork_child`도 실행) |
| C01 | 감사 C01의 `probe.py`를 f01에서 다시 실행 | 작은 필드: 불변 튜플, 같은 객체, 통계 증가 |
| C02 | `pytest -v tests/test_b2_perf04_cache_contract.py::test_real_fork_child` (p07, f01) | p07 KeyError, f01 통과 |
| C02 | `python -I tools/b2_perf07_fix01/c02_repro.py <tree>` (p07, p06, f01) | p07 `RESULT EXCEPTION`, 나머지 PASS |
| TOOL01 | `python -I tools/b2_perf07/repro_a07.py --root <f01> --out-dir <새 폴더>` | 시간 초과 없음. 결과가 PERF-06 기록과 같음(meta MATCH 5, ident MATCH 12, diag MATCH 1 / BLOCKED 7, proc CACHE_USED 3 / BYPASS 3 / NA 1) |
| 회귀 | 전체 pytest, 45개 동등성(`inv_run.py`), A0 1,000주, 저장 형식 6, `reference_hashes.py --check` 및 `--official` | 매트릭스(`REGRESSION_MATRIX.csv`)와 같은 결론. `--official`은 rc 1 (H01) |

### C. Linux M02 (G1, T1)
- 계획 `docs/b2_perf07_fix01/M02_FIX01_PROTOCOL.md`를 그대로 따른다.
- 도구: `tools/b2_perf07_fix01/m02_runner.py`, `m02_analyze.py`
- 설정 파일: `{"variants": {"main", "p04", "p06", "p07", "f01"}}`

```
python -I tools/b2_perf07_fix01/m02_runner.py <out> linux-fix01-1 <config.json> S1,W,S2a,S3L1
python -I tools/b2_perf07_fix01/m02_analyze.py <out>/linux-fix01-1 <analysis>
```

- 판정:
  - G1: f01 S1 24/24
  - T1: W의 f01÷main 중앙값 ≤ 1.10
- Windows 결과(G1 24/24, T1 1.1375 미달)와 **따로** 적는다.

### D. R1 (Linux 500지역·1국가 1.0815배)
1. 코드 경로 증명을 Linux에서 다시 실행한다.
   ```
   python -I tools/b2_perf07/r1_codepath.py --root <tree> --case codex-500-1 --cases-dir <dir> --weeks 10 --out <json>
   ```
   - 대상 트리: main, p06, p07, f01
   - 사례: codex-500-1, codex-1000-1
   - 기대: 바뀐 파일 호출 0회, 전체 호출 수와 마지막 해시가 같음
2. **A/A 대조 재측정:**
   ```
   python -I tools/b2_perf07/paired.py --out <out> --run-id R1AA --reps 12 --cases codex-500-1,codex-1000-1 --variants "p06=<p06>,p06b=<p06 두 번째 작업 폴더>,p07=<p07>,f01=<f01>"
   ```
   - p06과 p06b는 같은 SHA를 서로 다른 작업 폴더로 꺼낸 것이다.
   - 같은 반복 회차 안의 p06b÷p06 분포(A/A)와 p07÷p06, f01÷p06 분포를 비교한다.
   - **R1을 "해소"로 판정하는 조건:** f01÷p06과 p07÷p06이 A/A 분포 안에 있다.
   - 분포 밖이면 원인을 분석한다. 기대값은 바꾸지 않는다.

## 4. 결과물
- **판정표:** 결함별로 CONFIRMED_FIXED / OPEN / NOT_REPRODUCED 중 하나. Windows와 Linux 열을 나눈다.
- **Linux M02:** S1, W 원시 CSV, 분석 JSON, 환경 기록
- **R1:** 코드 경로 JSON, A/A 표
- **도구 수정:** 고친 것이 있으면 목록과 diff
- **종합 검수 의견:**
  - GO / NO-GO 의견은 낼 수 있다.
  - 병합에는 사용자 최종 승인이 따로 필요하다.
  - H01은 별도 선행 조건으로 표시한다.
