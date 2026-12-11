# B2-VALIDATION-01 보고서 — B204-01 SoL 입력 경계 제한 수정

- 기준: main `1fa78d3`(B2-FIX-04). 작업 브랜치 `b2-validation-01`. main에 병합하지 않음(사용자 승인 대기).
- 대상: Codex B2-AUDIT-04 `B204-01`(P2, OPEN_OBSERVATION). 다른 항목(B202-*, B203-*, PERF-B2, 결정론)은 건드리지 않았다.
- 결정론 실험(B2-DET-01)과 성능 측정(B2-PERF-01-PROFILE)은 별도 브랜치·별도 보고서다. 이 보고서의 PASS는 그 둘과 합치지 않는다.

## 1. 무엇이 바뀌었나

| 파일 | 바뀐 점 |
|---|---|
| `build/sol_drift.py` | `SolInputError`(ValueError의 하위 형) 추가. `capture_sol`은 UID 수와 SoL 수가 다르거나 UID가 겹치면, `sol_drift`는 시작·현재 SoL에 NaN·±Inf·0·음수가 있으면 이 오류를 낸다. 오류 메시지에 해당 UID와 값을 적는다. 드리프트 식 `|현재−시작|/시작`, 15% 기준, 새·사라진 UID 규칙은 그대로다. |
| `game/core/persistence.py` | `validate_loaded_state`가 `pop_sol`에 NaN·±Inf·0·음수가 하나라도 있으면 저장 불러오기를 거부한다(`SaveLoadError`). 길이 손상은 원래 있던 크기 검사가 이미 거부한다. 값은 고치지 않는다. 생명주기 범위 [1, 99] 밖이라도 양수·유한이면 거부하지 않는다(정상 저장과의 호환을 위해). |
| `tests/test_b2_validation01_sol_inputs.py` | 새 시험 37개(아래 4절). |
| `tools/b2_validation01/*.py` | 재현·조사 도구 4개(제품 경로 아님). |

바꾸지 않은 것: SoL 계산식, 15% 기준, 생명주기, 저장 형식(5), 원자적 불러오기 방식, 정상 저장의 해시, 공식·후보 기준 해시, 승인 데이터, 정치 런타임, 외부 POP ID 정책(B2-ID-01 보류 유지).

## 2. SoL 저장 계약 조사 (수정 전에 먼저 확인)

"0이 정상인 경우가 있는가"를 먼저 확인했다. 결론: **정상 게임 상태에서 SoL은 항상 양수·유한이며, 0이 합법인 경우는 찾지 못했다.**

- 생명주기는 첫 커밋부터 SoL을 [1, 99]로 묶는다. 시나리오 JSON의 SoL은 모두 10 이상이다(M1 10.5~13.0, 1836 10.0, 1957 10.0~13.0, 2035 10.6~13.5).
- 4개 시나리오 × AI 켬/끔 × 400주 전수 조사(`docs/b2_validation01/sol_range_survey.json`): 최솟값 1.0(M1), 3.65(1836), 9.53(1957), 8.63(2035), 최댓값 14.23. 숫자가 아닌 값 0개, 0 이하 0개, UID와 SoL 길이는 항상 같았다.
- 인구가 0명인 행(1836에 1개)도 SoL은 9.29로 양수였다. 인구 0이 SoL 0을 뜻하지 않는다.
- Codex 감사 자료(`sol-domain-contract.json`)의 결론과 같다.

## 3. 수정 전후 동작 (재현)

`tools/b2_validation01/repro_b204_01.py`로 같은 입력을 수정 전(`1fa78d3`) 트리와 수정 후 트리에 넣었다.

| 입력 | 수정 전 | 수정 후 |
|---|---|---|
| 정상 | 최대 10%, PASS | 같음(최대 10%, PASS) |
| 시작 SoL 0 | `ZeroDivisionError` | `SolInputError: initial SoL must be finite and > 0 (1 pops: UID 2: 0.0)` |
| 시작 SoL NaN | 0%로 **잘못된 PASS** | `SolInputError` (UID 2: nan) |
| 현재 SoL NaN | 5%로 **잘못된 PASS** | `SolInputError: pop SoL must be finite and > 0 (… UID 2: nan)` |
| 시작 SoL Inf | 0%로 **잘못된 PASS** | `SolInputError` |
| 현재 SoL ±Inf | inf, FAIL | `SolInputError` |
| UID 3개·SoL 2개 | 잘린 사전을 그대로 돌려줌 | `SolInputError: pop_uid has 3 entries but pop_sol has 2; …` |
| 같은 UID 두 번 | (FIX-04에서 이미 거부) | `SolInputError: pop_uid is not unique; …` |
| 저장의 SoL NaN/±Inf | 불러와짐, 1주 뒤 99.0으로 바뀜 | `SaveLoadError`, 거부 |
| 저장의 SoL 0 / −2 | 불러와짐, 1주 뒤 1.28 / 1.0 | `SaveLoadError`, 거부 |
| 저장의 SoL 길이 손상 | 거부(크기 검사) | 같음 |

사용자가 보는 불러오기 오류 문구(예):
`저장 데이터가 맞지 않습니다: 인구 생활수준(pop_sol)에 숫자가 아니거나 0 이하인 값이 1개 있습니다 (첫 행 1, UID 2, 값 nan)`

Codex가 독립으로 만든 손상 저장 4개(`fixtures/boundary-*.sav`)도 넣었다(`codex_fixtures_before/after.json`). 수정 전에는 NaN·Inf·0 세 개를 받아들이고 길이 손상 하나만 거부했다. 수정 후에는 넷 모두 위 문구로 거부한다.

## 4. 시험

`tests/test_b2_validation01_sol_inputs.py` (37개, 모두 통과)

| 요구 | 시험 |
|---|---|
| 1 정상 입력 | `test_normal_input_gives_the_same_drift_as_before`, `test_real_m1_state_passes_the_contract` (실제 M1) |
| 2 시작 0 | `test_bad_start_sol_is_refused[zero / neg_zero / negative]` |
| 3 시작·끝 NaN | `test_bad_start_sol_is_refused[nan]`, `test_bad_end_sol_is_refused_not_skipped[nan]` |
| 4 ±Inf | 같은 두 시험의 `[pos_inf]`, `[neg_inf]` (끝 값 0·음수도 포함) |
| 5 길이 불일치 | `test_uid_and_sol_lengths_must_match` (UID가 많을 때, SoL이 많을 때) |
| 6 중복 UID | `test_duplicate_uids_are_refused` |
| 7 신규·은퇴 UID | `test_new_and_retired_uids_are_still_reported`, `test_bad_sol_of_a_new_pop_is_refused_too` |
| 8 정상 저장 불러오기 | `test_normal_save_loads_with_the_same_hash[m1 / 1836]` (불러온 해시와 다음 주 해시 같음), `test_old_format_save_with_normal_sol_still_loads[m1 / 1836]` |
| 9 손상 저장 거부 | `test_damaged_sol_save_is_refused_atomically[m1·1836 × zero·neg_zero·negative·nan·pos_inf·neg_inf]`, `test_sol_length_mismatch_in_a_save_is_refused[m1 / 1836]` |
| 10 실패 후 상태 보존 | 위 거부 시험마다 실행 중인 게임의 해시와 주차가 그대로인지 확인 |

전체 결과(이 브랜치, Windows 11, Python 3.12.9, NumPy 2.2.6, Numba 0.68.1):

- 빠른 테스트 `pytest -m "not slow"`: **723개 통과, 1개 건너뜀**(GPU 지구본 표시 시험, 화면 없는 환경). `pytest_fast.log`
- 전체 테스트: **733개 통과, 1개 건너뜀**(같은 이유), 259.7초. `pytest_full.log`
- FIX-04 반례·M1 시험: `test_b2_fix04_m1_sol` 7개, `test_m1_suite` 10개, `test_build_m1_app` 2개 통과.
- `tools/reference_hashes.py --check`: M1 OK, 나머지 6개는 기존과 같은 CANDIDATE 값, 반환 0. `reference_hashes_check.log`

## 5. 저장 호환과 원자적 불러오기

- 이전 트리들이 쓴 합법 저장 25개(Codex B2-AUDIT-03 `before-*.sav` 24개: 4개 시나리오 × 시드 3개 × AI 켬/끔, B2-AUDIT-04 `m1-sol-roundtrip.sav` 1개)를 수정 전·후 불러오기로 열었다(`legal_saves_before/after.json`). 25개 모두 받아들여졌고, 불러온 직후 해시와 1주 진행 후 해시가 수정 전과 **25/25 같았다.** 이 저장들의 SoL 범위는 1.25~14.23이다.
- 거부는 `validate_loaded_state` 안에서 일어난다. 이 함수는 새 코어를 만들기 전에 끝나므로, 실패하면 실행 중인 게임은 바뀌지 않는다. 시험 10이 해시와 주차로 이를 확인한다.
- 저장 형식 번호는 바꾸지 않았다. 새 검사가 거부하는 것은 정상 게임이 만들 수 없는 값뿐이다.

## 6. 남은 문제와 미검증

- 이 수정은 "손상값을 받아들이지 않는다"까지다. 손상 저장을 고쳐 주는 기능은 만들지 않았다(요구대로 자동 보정 금지).
- SoL 말고 다른 수치 배열(가격, 돈, 재고)의 NaN·Inf 검사는 이번 범위가 아니다. 넓은 저장 검증 재작성은 하지 않았다. 필요하면 별도 과제로 정할 일이다.
- Linux, 설치판, UI에서 오류 문구가 실제로 보이는 모습: **미검증**(UI 시험은 화면 없는 환경에서 돌렸다).
- `docs/HANDOFF.md`의 B204-01 상태는 이 브랜치에서 "수정 제출, 검수 대기"로 적었다. CLOSED 판정은 Codex 검수와 사용자 승인 뒤에 한다.

## 7. 재현 명령 (PowerShell, 이 브랜치 폴더에서)

```
.venv\Scripts\python -m pytest tests/test_b2_validation01_sol_inputs.py -q
.venv\Scripts\python -I tools/b2_validation01/repro_b204_01.py --repo . --out repro_after.json
.venv\Scripts\python -I tools/b2_validation01/sol_range_survey.py --weeks 400 --out sol_range_survey.json
.venv\Scripts\python -I tools/b2_validation01/load_codex_fixtures.py . <감사04>/fixtures codex_fixtures_after.json
.venv\Scripts\python -I tools/b2_validation01/load_legal_saves.py . legal_saves_after.json <저장 파일들>
.venv\Scripts\python -m pytest -m "not slow"
.venv\Scripts\python tools/reference_hashes.py --check
```
