# SAVE_COMPATIBILITY_REPORT — B2-PERF-05

| 항목 | 방법 | 결과 |
|---|---|---|
| 저장 형식 6 교차 읽기·바이트 비교 | `code/merge02_saves.py`: M1·1836·1957·2035, seed42, 모든 국가 AI, 0주·30주 저장. main과 PERF-05가 각각 저장한 뒤 서로 상대 쪽 저장을 읽음 | **PASS**: 8개 저장이 바이트까지 같음. 읽은 직후 해시와 다음 주 해시가 저장한 쪽과 같음 |
| 500주 저장 후 재개 | `code/merge02_check.py --restore yes`, 2035 A0 1,000주 | **PASS**: 끊지 않은 실행과 1,000주 모두 같음 |
| 잘못된 저장 거부와 상태 보존 | 같은 스크립트의 `--extras` | **PASS**: SoL NaN, 주차 2^63, 2^64−1 모두 SaveLoadError. UI 작업자가 손상 저장을 거부하고 기존 게임을 유지 |
| 진단 자료 읽기 전용 | 같은 스크립트 | **PASS**: `current_store`와 `issued_arrays`가 읽기 전용 |

저장 코드(`persistence.py`)는 바꾸지 않았다. 스냅숏은 저장되지 않는다.
