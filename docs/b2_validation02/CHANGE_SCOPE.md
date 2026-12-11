# B2-VALIDATION-02 변경 범위 (CHANGE_SCOPE)

## 기준
- 제품 기준(main): `1fa78d3`
- 감사받은 VALIDATION-01 머리: `6260760` (부모 = `1fa78d3`). VALIDATION-02 브랜치는 이 커밋에서 그대로 시작했다(재작성·체리픽 없음). 그래서 감사받은 코드와 바이트 단위로 같은 코드를 다시 검증한다.

## 제품 코드 변경 (VALIDATION-01에서 온 것, VALIDATION-02에서 추가 변경 없음)
| 파일 | 함수 | 내용 |
|---|---|---|
| `game/core/persistence.py` | `validate_loaded_state` | `pop_sol`이 유한하고 0보다 큰지 검사. 아니면 오류 목록에 추가 → 기존 `SaveLoadError` 경로로 거부. 값 보정·클램핑 없음, 새 예외 처리 없음. 10줄 추가 |
| `build/sol_drift.py` | `capture_sol`, `sol_drift`, 새 `SolInputError(ValueError)`, `_bad_sol`, `_check_sol` | M1 검증 도구 입력 계약: 길이 불일치·UID 중복·NaN/±Inf/0/음수 SoL이면 오류. 공식(분모·15 % 한도)은 그대로 |

공식 `|끝 - 시작| / 시작`, 분모, M1 도구의 15 % 한도(`build/m1_app.py:73`), 저장 형식 번호(6), 시뮬레이션 계산은 바뀌지 않았다.

## VALIDATION-02에서 추가한 것 (테스트·도구·문서만)
- `tests/test_b2_validation02_load_atomicity.py`: UI 불러오기 경로(`SimWorker._try_load`)에서 손상 SoL 저장(0, -0, 음수, NaN, +Inf, -Inf, 길이 부족)을 m1·1836 두 시나리오로 시험. 거부 뒤 같은 core 객체·같은 해시·같은 주·일시정지 상태 유지, `load_failed` 사유에 `pop_sol` 포함, 그 뒤 정상 저장·불러오기 가능.
- `tools/b2_validation02/save_invariance.py`: 두 코드 트리로 같은 저장 파일을 읽어 비교하는 도구.
- `docs/b2_validation02/*`, `docs/b2_validation_02_report.md`.

## 문서 정정
- VALIDATION-01 보고서(`docs/b2_validation_01_report.md`)의 "저장 형식(5)"는 잘못이다. 실제 현재 저장 형식은 6이다(`SAVE_FORMAT_VERSION = 6`). 이 브랜치는 감사받은 커밋을 그대로 두기 위해 그 보고서를 고치지 않고 여기서 정정만 기록한다.

## 범위 밖 (건드리지 않음)
- SoL 계산·생활수준 모델, 15 % 판정식, 저장 형식, 공식 해시, B2-ID-01(HOLD), N03(HOLD), R2D CX-01~05.
