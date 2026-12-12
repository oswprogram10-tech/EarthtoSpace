# CACHE_CONTRACT_REGRESSION — B2-PERF-06

| 항목 | Windows | Linux |
|---|---|---|
| 기존 캐시 시험 78개 | 77 passed, 1 skipped(os.fork 없음) | NOT_RUN |
| PERF-05 시험 27개 | 27 passed | NOT_RUN |
| 새 확장 유형 시험 15개 | 15 passed. 수정 전 PERF-05 코드에서는 9개 실패, PERF-04 트리에서는 계약 항목 13개 통과 | NOT_RUN |
| 합계 (`cache_tests.log`) | 119 passed, 1 skipped | NOT_RUN |
| A07 반례 (필드 13, 메타데이터 6, 진단 8, 프로세스 7) | 34개 모두 PERF-05와 같음. STALE 0 | NOT_RUN |
| 별칭 6개 | 6/6 PASS | NOT_RUN |
| spawn, ProcessPool, pickle, 흉내 낸 pid 경계 | 캐시 시험 안에서 통과 | NOT_RUN |
| **실제 fork** | **NOT_RUN** (Windows에는 os.fork가 없음) | NOT_RUN. AUDIT-09가 PERF-05 기준으로 Linux에서 확인했다. PERF-06에서 다시 확인해야 한다 |
| 확장 유형 세 트리 비교 (`ext_probe.py`) | PERF-06 = PERF-04. PERF-05만 다름(추가 필드 누락) | NOT_RUN |
| 표준 스냅숏 2035 0~100주 | 101/101이 PERF-04 구성과 같음 | NOT_RUN |

도구 기록 (제품과 무관):
- 45개 비교 도구가 준비 단계에서 여러 트리를 동시에 돌린다. 이때 같은 시나리오 파일을 함께 생성하고 읽다가, `perf06 / codex-500-1` 첫 시도가 JSON 읽기 오류(rc 1)로 실패했다.
- 도구의 본 단계가 결과 파일이 없는 이 작업을 다시 실행했고, 성공했다. 비교표에는 성공한 실행이 들어 있다.
- 실패 기록은 `inv.log`에 그대로 있다(OPEN_ISSUES P06-OI-02).
