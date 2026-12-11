# 레거시 해시 불변 (LEGACY_HASH_INVARIANCE) — B2-U04

| 확인 | 결과 | 근거 |
|---|---|---|
| `reference_hashes.py --check` (DET-02) | 1 OK (m1 120주) + 6 CANDIDATE. main과 같다. 종료 코드 0 | `logs/refhash_check.log` |
| `reference_hashes.py --check --official` (DET-02) | 같은 7줄, 종료 코드 1. main과 같은 뜻(공식 6개는 아직 CANDIDATE) | `logs/refhash_check_official.log` |
| 공식 7개, 후보 6개, `--official` 의미 | 바꾸지 않음. `tools/reference_hashes.py`의 diff 없음 | `git diff 1fa78d3 -- tools/reference_hashes.py` (빈 결과) |
| A0 24조건 × 1000주, 매주 | DET-02 A0와 main이 **24/24 같다**(해시, AI 명령, 재화, 돈, 인구, RNG, 원장, 지역별 인구) | `REGRESSION_MATRIX.csv` A |
| A0 FULL 5조건 | EVIDENCE-01 A0와 같다(해시, 구성요소 92~93개, 배열 218개, 원장, AI) | 같은 표 B |
| B_cos FULL 6조건 | DET-01 실험 B_cos(EVIDENCE-01)와 배열만 본 해시, 구성요소, 배열, 원장, AI가 매주 같다 | 같은 표 C |
| B_cos 반복 | 2/2 같다 | 같은 표 D |
| A0 저장 바이트 | main과 8/8 같다 | `SAVE_COMPATIBILITY.md` |

## 구분
- **A0 회귀:** DET-02의 A0가 main A0와 같다. 이 변경이 기존 게임을 바꾸지 않는다는 뜻이다.
- **B_cos 재현:** 제품 경로의 B_cos가 실험 브랜치의 B_cos와 같다. 같은 Windows 환경에서의 결과다. Linux는 Codex에 요청한다(미검증).
- **규약 변경으로 생긴 차이(A0 → B_cos):**
  - 2035는 278주 또는 335주부터 해시가 갈라진다. 1957 AI ON은 335주부터 갈라진다.
  - 1836, m1, 1957 AI OFF는 1000주 동안 갈라지지 않는다. 1836에는 주기 2 이상인 연결이 없고, m1과 1957 OFF는 cos의 마지막 비트 차이가 결과까지 이어지지 않았다.
  - 1000주째 지역별 인구는 24조건 모두 A0와 같다.
- **해시 태그:** 규약이 0이 아닐 때만 덧붙인다. 그래서 A0 해시 경로는 바이트 하나도 바뀌지 않는다. B_cos 후보 해시는 `CANDIDATE_HASHES.json`에만 있다.
