# CACHE_CONTRACT_REGRESSION — B2-PERF-05

| 항목 | Windows 결과 | Linux |
|---|---|---|
| 캐시 시험 78개 (PERF-02 13 + PERF-03 23 + PERF-04 42) | 77 passed, 1 skipped(os.fork 없음) | NOT_RUN |
| 새 시험 27개 (`test_b2_perf05_small_scenario.py`) | 27 passed | NOT_RUN |
| B2-A07-P01~P03 반례 (`repro_a07.py`) | 34개 사례(필드 13, 메타데이터 6, 진단 8, 프로세스 7) 모두 PERF-04와 결과가 같음. STALE 0 | NOT_RUN |
| 별칭 반례 6개 (`repro_alias.py`) | 6/6 PASS | NOT_RUN |
| spawn, ProcessPool, pickle, 흉내 낸 pid 경계 | 캐시 시험 안에서 통과. 부모 스냅숏은 우회되고, 자식이 만든 스냅숏은 정상적으로 캐시됨 | NOT_RUN |
| **실제 fork** | **NOT_RUN**: Windows에는 os.fork가 없음. PERF-04에서는 08A가 Linux에서 확인했다 | NOT_RUN |
| 캐시 켬/끔/비신뢰 스냅숏 | 45개 비교에 포함, 모두 main과 같음 | NOT_RUN |
| 자동 선택 경로 | NOT_APPLICABLE (P05-04 미구현) | — |

## 계약별 확인
| 계약 | 확인 |
|---|---|
| 필드별 정체성 | 한 필드 빠른 경로도 `a is rec.array`를 확인한다. 다른 필드의 배열이나 이전 스냅숏의 배열은 `cached()`에서 foreign_array로 거부된다(새 시험 `_sc_foreign`) |
| 메타데이터 | 빠른 경로도 dtype·shape·strides·base를 매번 비교한다. 바뀌면 `cached()`에서 metadata_changed로 처리되고, 되돌리면 다시 적중한다(기존 시험 통과, 새 시험 `_sc_metadata`) |
| 읽기 전용·진단 분리 | 복사본은 여전히 불변 bytes 메모리다(새 시험 11개 모양). `current_store`와 `issued_arrays`는 읽기 전용(기존 시험, 1,000주 점검) |
| 프로세스 격리 | 빠른 경로도 매번 `os.getpid()`를 확인한다. 첫 구현의 실수(가져올 때 바인딩)는 기존 시험이 잡았고, 커밋 전에 고쳤다 |
| 거부 시 정확 계산 | 거부되면 모두 `cached()`가 현재 배열로 계산한다. 교역로 쌍의 우회도 현재 배열로 계산한다(새 시험) |
| 카운터 | 빠른 경로의 값과 카운터가 `cached()`와 같다. 적중·미적중과 우회 사유 6가지를 확인했다(새 시험) |

참고: 45개 비교 실행 중 병렬 작업 5개가 같은 로그 파일에 줄을 덧붙이다가, Windows에서 한 줄(`m1 / perf05`)이 빠졌다. 그 실행의 결과 파일은 있고, 비교표에 동일로 들어 있다. 이것은 제품 코드가 아니라 도구의 문제다(OPEN_ISSUES P05-OI-03).
