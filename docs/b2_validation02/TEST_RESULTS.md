# 테스트 결과 (TEST_RESULTS) — B2-VALIDATION-02

환경: Windows 11, Python 3.12.9, NumPy 2.2.6, Numba 0.68.1, AMD64.

| 시험 | 결과 | 로그 |
|---|---|---|
| 빠른 테스트 `-m "not slow"` | **725 통과, 1 건너뜀, 실패 0** | `logs/pytest_fast.log` |
| 전체 테스트 (느린 것 포함, 세 브랜치 동시 실행) | 733 통과, **1 실패**, 2 건너뜀. 실패: `test_ai_m2.py::test_ai_tick_overhead`(AI 주 평균 시간 한도 2 ms, 동시 실행 부하). 단독 재실행 3/3 통과 | `logs/pytest_full.log`, `logs/timing_test_reruns.log` |
| VALIDATION-01 테스트 37개 | 통과 (빠른·전체 모두) | 같은 로그 |
| 새 테스트 `test_b2_validation02_load_atomicity.py` 2개 | 브랜치 통과. main 코드로는 실패(0 SoL 저장을 받아들임) | `logs/main_probe.log` |
| 저장 140개 비교 (main 1fa78d3 vs 브랜치) | 판정이 바뀐 것은 손상 fixture 3개뿐. 정상 103개는 해시 3종이 모두 같음 | `NORMAL_SAVE_INVARIANCE.csv`, `INVALID_INPUT_VALIDATION.csv`, `evidence/load_*.json` |
| `reference_hashes.py --check` | 1 OK + 6 CANDIDATE (main과 같음) | `logs/refhash_check.log` |

미검증: Linux (Codex), PySide6 화면 표시, Audit-05 원문 대조(NOT_READ).
