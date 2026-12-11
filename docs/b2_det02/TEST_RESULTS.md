# 테스트 결과 (TEST_RESULTS) — B2-DET-02

환경: Windows 11, Python 3.12.9, NumPy 2.2.6, Numba 0.68.1, llvmlite 0.50.0, AMD64 (Zen 3, FMA 있음), Numba 4스레드.

| 시험 | 결과 | 로그 |
|---|---|---|
| 기준선 빠른 테스트 (변경 전 같은 트리) | 686 통과, 1 건너뜀 | `logs/pytest_fast_pre.log` |
| 빠른 테스트 `-m "not slow"` (변경 후, 세 브랜치 동시 실행) | 726 통과, **1 실패**, 1 건너뜀. 실패한 것은 `test_ai_m2.py::test_ai_tick_overhead`(AI 최고 주 8.79 ms, 한도 8 ms). 단독 재실행에서는 통과, main도 단독 통과 | `logs/pytest_fast_post.log` |
| 전체 테스트(느린 1000주 포함) | **737 통과, 2 건너뜀, 실패 0** | `logs/pytest_full.log` |
| 새 테스트 `test_b2_det02_numeric_contract.py` | 42/42 통과 (상수 16진, 골든 88,512, ±0, 정의역 밖, 경계, 규약 분기 비트, 정의역 경계, 모르는 규약 9종, 기본 A0 해시, 정의역 밖 주 원자성, A0 저장 형식, B_cos 저장·다음 틱, 손상 저장 12종, 변환, 변환 거부, fastmath 금지) | 전체 테스트 로그 |
| `reference_hashes.py --check` | 1 OK + 6 CANDIDATE, 종료 0 (main과 같음) | `logs/refhash_check.log` |
| `reference_hashes.py --check --official` | 같은 7줄, 종료 1 (main과 같은 뜻) | `logs/refhash_check_official.log` |
| IR / 기계어 검사 | verdict 9항목 모두 true | `evidence/ir/ir_check.json` |
| 검증 매트릭스 86건 | 모두 종료 0 | `evidence/matrix.log` |
| 비교 A~E | A 24/24, B 5/5, C 6/6, D 2/2, E: 24조건 원장·유한성·태그 모두 정상 | `REGRESSION_MATRIX.csv`, `evidence/compare_summary.json` |
| 저장 증거 | 모든 항목 true | `evidence/saves/save_evidence.json` |
| 후보 해시 | 기준 사례 7개의 A0가 공식 또는 기존 CANDIDATE와 같음(7/7). B_cos 값은 `CANDIDATE_HASHES.json`에만 기록 | `logs/candidate_hashes.log` |

## B_cos 후보 해시 (앞 12자리, 태그 포함)
| 명령 | A0 (기존과 같음) | B_cos |
|---|---|---|
| 2035 120주 s42 AI | a0cffb8e300e | 56592c0a54f7 |
| 2035 120주 s777 | 953a3286fa8b | e4c9d7fea16e |
| 1957 120주 s1000 AI | 69da1b5f41da | f084aa02f5a9 |
| m1 120주 s42 | 6d866c1541f8 | 6cd0b4c3a5f4 (배열은 A0와 같고 규약 태그만 다름) |
| 2035 400주 s42 AI | 2a175310145f | ca103e5f8bbf |
| 2035 400주 s777 | 50439d53a1f5 | 00d92a7e1737 |
| 1957 400주 s1000 AI | 5d3ea3d7a333 | 32c8bf08c765 |

미검증: Linux (Codex 요청), PySide6 화면, 패키징.
