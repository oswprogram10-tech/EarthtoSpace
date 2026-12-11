# B2-VALIDATION-02 보고서 — SoL 입력 검증(B204-01) 병합 후보

- 브랜치: `b2-validation-02`
- 기준: main `1fa78d3`. 감사받은 VALIDATION-01 머리 `6260760`에서 그대로 시작했다.
- 최종 SHA: `docs/b2_validation02/TEST_RESULTS.md` 끝에 적는다.
- 상태: **병합 후보(조건부).** main 병합과 B204-01 CLOSED 최종 선언은 하지 않았다.

## 1. 무엇이 바뀌었나
- **제품 코드:** VALIDATION-01 그대로이고 추가 수정은 없다.
  - `persistence.validate_loaded_state`: SoL이 유한하고 0보다 커야 한다. 아니면 기존 `SaveLoadError`로 거부한다.
  - `build/sol_drift.py`: 입력 계약(`SolInputError`)을 추가했다.
  - 공식, 분모, 15 % 한도, 저장 형식(6)은 그대로다.
- **이번에 추가한 것:**
  - UI 불러오기 원자성 테스트 1개 파일(테스트 2개).
  - 두 코드 트리로 같은 저장을 비교하는 도구.
  - 검수 문서.
- **문서 정정:** VALIDATION-01 보고서의 "저장 형식(5)"는 6이 맞다(`CHANGE_SCOPE.md`).

## 2. 어떻게 확인했나 (수치)
| 확인 | 결과 |
|---|---|
| 감사·정상 저장 140개를 main과 브랜치로 각각 읽기 | 판정이 바뀐 것은 손상 SoL fixture 3개(0, NaN, Inf)뿐. 정상 저장 **103/103**에서 불러온 직후·다음 주·다시 저장 후 읽기 해시가 main과 같다 |
| 둘 다 거부한 34개 | 거부 메시지까지 같음. 브랜치에서 SaveLoadError가 아닌 예외 0건 |
| UI 불러오기 경로(m1, 1836 × 손상 7종) | 모두 거부. 실행 중인 게임 객체·해시·주·일시정지 상태 유지. main에서는 같은 테스트가 실패(0 SoL 저장을 받아들임) |
| 15 % 판정 | 식과 한도 변경 없음. 기존 테스트(>15 % 실패, 정상 ≤15 % 통과, 정상 입력 drift 그대로) 통과 |
| 공식 해시 `--check` | 1 OK + 6 CANDIDATE, main과 같음 |
| 빠른 테스트 | 725 통과, 1 건너뜀, 실패 0 |
| 전체 테스트 | `TEST_RESULTS.md` |

## 3. 남은 문제
- **Audit-05 원문 NOT_READ.** ZIP(약 155 MB)을 이 환경에서 읽지 못했다. CLOSED 권고 범위와의 대조는 미충족으로 남긴다(`AUDIT05_CONDITION_TRACE.csv` C10, C11).
- **Linux 재검.** Codex에 요청한다(`CODEX_REQUEST.md`).
- **화면.** PySide6 대화상자 표시는 미검증이다.
- **15 % 경계값.** drift가 정확히 0.15인 값의 단독 테스트는 없다. 판정 코드는 바뀌지 않았다.
