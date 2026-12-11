# 저장 호환성 보고 (SAVE_COMPATIBILITY_REPORT) — DET-03

| 확인 | 결과 | 근거 |
|---|---|---|
| A0 저장(형식 6) 바이트 | main과 DET-03이 8/8 바이트 동일, 서로 읽기 가능 | `save_evidence.json` legacy_a0_bytes (DET-02 결과와 동일) |
| B_cos 저장(형식 7) 저장→불러오기→계속 | 2035·1957·M1 각각 50/50주 해시 동일 | `save_evidence.json` b_cos_continue |
| 이전 main이 형식 7을 읽을 때 | 자체 오류로 거부, 부분 로드 없음 | old_reader |
| 변환 결과 | 고정 UTC에서 8개 파일이 DET-02와 바이트 동일. 태그 없는 해시 유지 | `SAVE_CONVERSION_SAFETY.csv` |
| 변환 기록의 시각 | 실행 시각이 파일에 들어가므로 실행마다 SHA가 다름(DET-02와 같은 동작) | - |
| 손상 주차 | 형식 6/7 × 13값 모두 SaveLoadError | `WEEK_RANGE_VALIDATION.csv` |
| 정상 저장 판정 | 변경 없음: 정상 범위 주차에는 새 검사가 아무것도 바꾸지 않는다 | 전체 pytest, 기준 해시 |

`serialize_simulation`은 `save_simulation`이 쓰던 바이트를 그대로 돌려준다(`test_serialize_matches_save`). 저장 경로의 동작은 바뀌지 않았다.
