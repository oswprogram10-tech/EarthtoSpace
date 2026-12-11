# VERDICT — B2-MERGE-02 (PERF-04 승인 병합)

## 판정: **BLOCKED_BEFORE_MERGE**

제품 main은 `9255a5451b233e8f633078e772fcbb16e6fd13db` 그대로이며, 이번 작업에서 바뀌지 않았다.
PERF-04 병합 커밋 `1893b6e`는 만들어 검증했지만 main에 올리지 않았다. 이 커밋은 보류 브랜치 `b2-merge-02-perf04-held`에만 있다.

## 보류 이유 (측정한 사실)
- 병합본의 전체 시험에서 기존 시험 `tests/test_ai_m2.py::test_ai_tick_overhead`가 실패했다.
  - 결과: 1 failed, 810 passed, 3 skipped.
  - 실패 내용: 5국 AI의 주당 평균이 2.210ms로, 한도 2.0ms를 넘었다.
- 이 시험만 따로 10회씩 번갈아 돌린 결과:

| 대상 | 주당 평균 | 평균값 범위 | 통과 |
|---|---|---|---|
| 병합 전 main | 1.376ms | 1.288~1.568ms | 10/10 |
| 병합본 | 1.853ms | 1.772~2.077ms | 9/10 |

  병합본의 실패 1회는 평균 2.077ms, 최대 10.629ms였다.
- 측정 구간을 나눠 5회씩 재 보니, 병합본은 두 부분이 모두 늘었다.

| 구간 | 병합 전 main | 병합본 |
|---|---|---|
| 스냅숏 생성 | 0.292ms | 0.473ms |
| AI 판단 | 0.873ms | 1.098ms |

  어느 코드가 이 차이를 만드는지는 측정으로 특정하지 않았다(OPEN_ISSUES.md M02-01).
- 시험 한도는 바꾸지 않았다. AGENTS.md는 시험이 실패하면 푸시하지 말고 먼저 보고하라고 한다. 사용자는 이 상황을 보고받고 "병합 보류"를 선택했다.

## 그 밖의 병합 후 검증 (병합본 `1893b6e`에서 실행)

| 항목 | 결과 |
|---|---|
| 전체 시험 | **FAIL**: 1 failed(위 시험), 810 passed, 3 skipped |
| 빠른 시험 (커밋 전) | PASS: 802 passed, 2 skipped |
| 캐시 시험 78개 (PERF-02 13 + PERF-03 23 + PERF-04 42) | PASS: 77 passed, 1 skipped(Windows에 os.fork 없음) |
| B2-A07-P01~P03 반례 | PASS: 34개 사례 모두 PERF-04 브랜치와 같은 결과, 예전 값(STALE) 0 |
| 별칭 반례 | PASS: 6/6 |
| 45개 비교 (11,775주, AI 명령 19,770개) | PASS: 45/45, 명령과 상태 해시 동일 |
| 2035 seed42, 모든 국가 AI, A0, 1,000주 | PASS: 병합 전 main과 1,000주 모두 같음(상태 해시, 명령, 원장·화물 해시, 통화량) |
| 캐시 켬/끔 | PASS |
| 500주 저장 후 재개 | PASS: 끊지 않은 실행과 같음 |
| 저장 형식 6 호환 | PASS: 4개 시나리오 × 2시점, 저장 8개가 바이트까지 같음. 서로 상대 쪽 저장을 읽어 해시와 다음 주 결과가 같음 |
| 잘못된 저장 거부와 게임 상태 보존 | PASS: SoL NaN, 주차 2^63, 주차 2^64−1 모두 SaveLoadError. UI 작업자는 기존 게임을 유지 |
| 기준 해시 `--check` / `--check --official` | 병합 전과 같음: rc 0 / rc 1. rc 1의 원인은 기존 후보 해시 6개(공식 해시와 다름)로, 원래부터 그랬다 |
| 정상 멀티프로세싱 | LIMITED: Windows spawn 자식, ProcessPool, pickle 시험은 통과. 실제 fork는 NOT_AVAILABLE(08A에서 Linux로 확인됨) |
| B2-U20 보존 | PASS (AI_CAPABILITY_INVARIANCE.md) |
| Linux에서 병합본 재실행 | NOT_RUN |

## 상태판 (변경 없음)
| 항목 | 상태 |
|---|---|
| B204-01 | CLOSED |
| B203-HASH01 | OPEN |
| PERF-B2 | OPEN |
| B2-AUDIT-08C | NOT_RUN |
| B2 | CONDITIONAL GO |
| B2-ID-01 / N03 | HOLD |
| A-N01 axis_basis 360 | 미완료 |
| M4-2.1A | CONDITIONAL GO |
| M4-2.1B/C, M4-3 | LOCKED |

DET-04 병합이나 B_cos 기본값 전환은 하지 않았다(B2-U23).
