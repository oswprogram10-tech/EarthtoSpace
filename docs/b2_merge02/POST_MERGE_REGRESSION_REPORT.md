# POST_MERGE_REGRESSION_REPORT — B2-MERGE-02

모든 항목은 병합 커밋 `1893b6e`(병합본)에서 실행했다. 비교 기준은 병합 전 main `9255a54`다.
환경: Windows 11 Home 10.0.26300, AMD Family 25 Model 80, Python 3.12.9, NumPy 2.2.6, Numba 0.68.1.
허용 오차와 합격 기준은 바꾸지 않았다.

## 1. 시험
| 시험 | 병합 전 main | 병합본 |
|---|---|---|
| 전체 | 734 passed, 2 skipped | **1 failed**, 810 passed, 3 skipped |
| 빠른 시험 (`-m "not slow"`) | — | 802 passed, 2 skipped, 10 deselected |
| 캐시 시험 78개 | (main에는 없음) | 77 passed, 1 skipped(fork) |

- 실패한 시험: `test_ai_m2.py::test_ai_tick_overhead`, mean 2.210ms, 한도 2.0ms. 자세한 내용은 3절.
- 병합본에서 건너뛴 시험 3개:
  - `test_b2_fix02_pkg.py`: 승인 A/B ZIP 입력이 없다.
  - `test_b2_perf04_cache_contract.py`: Windows에 os.fork가 없다.
  - `test_m4_2_ui_1836.py`: 오프스크린 환경이라 GL이 없다.
- 병합본이 main보다 시험이 77개 많은 이유: 캐시 시험 78개가 새로 들어왔고, 그중 1개를 건너뛰었다.

## 2. 동등성과 저장

| 항목 | 조건 | 결과 |
|---|---|---|
| B2-A07-P01~P03 | `tools/b2_perf04/repro_a07.py` | 사례 34개: 필드 13, 메타데이터 6, 진단 8, 프로세스 7. PERF-04 브랜치와 결과가 같음. STALE 0 |
| 별칭 반례 | `tools/b2_perf03/repro_alias.py` | 6/6 PASS |
| 45개 비교 | 9개 입력 × 5개 변형. 변형: 병합본, 병합본 캐시 끔, 비신뢰 스냅숏, PERF-04 브랜치, PERF-03 | 45/45 동일, 11,775주, 명령 19,770개 |
| 1,000주 A0 | 2035 seed42, 모든 국가 AI | 4개 비교 모두 PASS(아래 목록), 명령 828개 |
| 짧은 재개 | 2035·1836, 6주 저장 후 6주 | 병합본(켬·끔) = 병합 전 main |
| 저장 형식 6 | M1·1836·1957·2035, 0주·30주 저장 | 8개 저장이 바이트까지 같음. 상대 쪽 저장을 서로 읽어 해시와 다음 주 결과가 같음 |
| 잘못된 저장 | SoL NaN, 주차 2^63, 2^64−1 | 모두 SaveLoadError. UI 작업자가 손상 저장을 거부하고 기존 게임을 유지. 읽기 전용 진단 자료 확인 |
| 기준 해시 | `--check`, `--check --official` | 병합 전과 출력이 같음(커밋 줄 제외) |
| 멀티프로세싱 | 캐시 시험 안의 spawn·ProcessPool·pickle 시험 | 통과. 실제 fork는 NOT_AVAILABLE(LIMITED) |

1,000주 A0에서 한 4개 비교:
- 캐시 켬 vs 끔(둘 다 500주 재개)
- 500주 재개 vs 끊지 않은 실행
- 병합본 vs 병합 전 main
- 병합본 캐시 끔 vs 병합 전 main

1,000주 A0의 세부:
- 매주 상태 해시, 명령 SHA, 원장·화물 해시, `total_system_money`를 비교했다.
- 최종 해시는 `bcaaec4e52a3ba53…`이다. B2-U13~20 통합 사전 점검의 A0 값과 같다.
- 캐시를 끈 실행은 우회 사유 `disabled`가 91,919회였다.

## 3. 실패한 시간 한도 시험

| 측정 | 병합 전 main | 병합본 |
|---|---|---|
| 단독 10회, 주당 평균의 평균 | 1.376ms | 1.853ms |
| 단독 10회, 평균값 범위 | 1.288~1.568ms | 1.772~2.077ms |
| 통과 | 10/10 | 9/10 |
| 구간 분리 5회, 스냅숏 생성 | 0.292ms | 0.473ms |
| 구간 분리 5회, AI 판단 | 0.873ms | 1.098ms |

- 원자료는 TICK_OVERHEAD_REGRESSION.csv와 `raw/tick_overhead/`에 있다.
- 시험은 스냅숏 생성과 AI 판단을 합친 시간을 잰다. 두 부분이 모두 늘었다.
- 어느 함수가 원인인지는 이번에 측정하지 않았다. 추정으로 적지 않는다.
- PERF-04 브랜치 자체 검증에서는 전체 시험을 1회 돌려 통과했다(811 passed). 08A의 Linux 검수에서도 이 한도는 통과로 기록되어 있다.
- 이번 측정으로 이 PC의 Windows에서는 여유가 거의 없다는 것이 확인되었다.

## 4. 판정
회귀 검증의 기능 항목은 모두 PASS였다. 기존 시간 한도 시험 1개만 FAIL이다. 그래서 병합을 보류했다(BLOCKED_BEFORE_MERGE).
