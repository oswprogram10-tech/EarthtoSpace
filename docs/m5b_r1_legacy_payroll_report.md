# ETS-M5B-R1-LEGACY-PAYROLL — 섀클턴 R1 옛 저장(5201)을 열면 떠난 사람 임금이 한 번 더 나가던 문제

> **R2에서 대체됨(ETS-M5B-R1-LEGACY-PAYROLL-R2):** 아래의 "불러올 때 자동 보정"과 봉투 표시 `leaver_jobs_rule`은 Windows 검수 반례(R2~R6 저장의 일반 초과를 잘못 줄임)로 없앴습니다. 일반 불러오기는 아무것도 고치지 않고, 출처가 확인된 R1 재현본만 별도 도구로 명시 변환합니다. `docs/m5b_r1_legacy_payroll_r2_report.md` 참고. 이 보고서와 브랜치 `m5b/shackleton-r1-legacy-payroll`(`17e9338`)은 기록으로 그대로 둡니다.

- 사용자 승인: 2026-12-21 03:45 KST. 선행 PR #22(일반 증설 저장 경계)가 main `7996801911eb55a83887336e638011b79b2d3e1d`에 병합된 것을 확인했습니다.
- 새 후보 브랜치: `m5b/shackleton-r1-legacy-payroll`. 이 브랜치만 게시했습니다.
- 하지 않은 것: 첫 정착 전체의 main 병합, main 수정, PR, 기본 활성화, 배포.
- 바꾸지 않은 것: 새 규칙, 일반 임금, R3 주거, 귀환, UI 입력, 다른 명령, 모델링·그래픽 작업.

## 1. 기준과 main 단독 병합이 안 되는 이유

**main `7996801`은 5201 시험 저장을 지원하지 않습니다.** 근거는 다음과 같습니다.
- `game/space/settlement.py`가 main에 없습니다(`git cat-file -e origin/main:game/space/settlement.py` 실패).
- `m5b_settlement`, `SettlementCommand`가 main의 `game/` 어디에도 없습니다(`git grep` 0건).

이번 수정은 첫 정착 코드에 직접 기대므로 main 단독으로는 넣을 수 없습니다.

| 이번 수정이 쓰는 것 | 있는 곳 |
|---|---|
| 정착 블록·이동 기록(`voyages`, `boarded_week`) | `game/space/settlement.py`(R1~R6) |
| 직업별 초과 계산 `_job_excess`, 일자리 비우기 `_release_jobs`(R2의 출발 규칙) | `game/space/settlement.py`(R2) |
| 5201 봉투 `wrap`/`unwrap`, 시험 세션 `context_of` | `settlement.py`, `game/core/persistence.py`, `game/core/experiment_save.py` |
| 상태 필드 `SimState.m5b_settlement`, 해시·저장 경로 | `game/core/state.py`, `persistence.py` |

main 대비 첫 정착 후보가 더하는 파일은(코드·시험·도구·데이터) 28개, +5,562줄입니다(`git diff --stat origin/main 6704bdd -- game tools tests data build`). 핵심은 다음과 같습니다.
- `game/space/settlement.py` 1,619줄(새 파일)
- `game/ui/panels/settlement_tab.py` 365줄
- `engine.py`, `persistence.py`, `state.py`, `loader.py`, `commands.py`, `worker.py`, `country_select.py` 등의 연결부

그래서 지시대로 **최신 main을 반영한 첫 정착 격리 후보** 위에 수정만 올렸습니다.

| 커밋 | 내용 |
|---|---|
| R6 `5d7ff9565ce5d1ba7f260fa64631020e6540ef46` | 기존 첫 정착 후보(그대로) |
| `6704bdd1a451b80d385b21d06183d92baab470db` | R6에 main `7996801` 병합(격리 검증 기준) |
| `152916191ce02f9369eb8a41c61bcbbf25dd8875` | 이번 수정(코드·시험·재현 저장·생성 도구) |
| (보고서 커밋) | 이 보고서·HANDOFF |

R6 재현은 따로 보존했습니다.
- 격리 worktree `/home/user/ets_m5b_r6keep`이 R6 `5d7ff95`에 detached 상태로 있습니다(로컬).
- 원격 R6 브랜치는 바뀌지 않았습니다(9절).

### 1.1 병합에서 한 일 (`6704bdd`)
- 두 시험 기능(첫 정착 2035, main의 자원 발견 1836)이 엔진·로더·상태·저장·화면에서 서로 독립이라 **둘 다 유지**했습니다.
- `game/ui/construction_press.py`는 main(#22) 판을 썼습니다. 코드가 R6와 같습니다.
- 지역 정보·창 연결은 후보(R4~R6)의 연결을 유지했습니다. R5·R6 시험이 그 슬롯을 씁니다.
- worker는 다음과 같이 합쳤습니다.
  - R4 건설 주문 정리를 유지했습니다. R4 시험이 직접 부릅니다.
  - main의 `_drop_stale_upgrades`도 그 뒤에 남겼습니다. 이미 정리된 뒤라 아무것도 버리지 않습니다.
- **병합 중 고친 실수**: 정착 블록 부호화 뒤 `continue`가 빠져, 기본 OFF 저장에 빈 정착 키가 들어가는 문제가 생겼습니다.
  - 그 결과 OFF 저장을 다시 열 수 없었고, R5·R6 시험이 멈췄습니다.
  - 고친 뒤 병합 관련 시험 **259개가 통과**했습니다(R4·R5·R6·main #22·첫 정착·화면·보급·자원 발견 R1~R3).
- HANDOFF 표:
  - main의 #48~#51은 그대로 두었습니다.
  - 후보 쪽 #49~#53은 #52~#56으로 다시 매겼습니다. 옛 #52(이 문제)는 이제 #55입니다.

## 2. 재현 (R1 `e06a61df3fb7209601c6d608d42a3c98e01d1a05`)

R1 코드 worktree에서 `tools/m5b_r1_legacy_saves.py`로 실제 코드 경로의 합성·시험용 저장을 만들었습니다. 시험 시작(시드 1000), 실제 화물, 실제 경로를 거칩니다.
- 위치: `tests/fixtures/m5b_r1_legacy/`, 각 파일의 sha256은 `r1_saves.json`
- 두 번 만들어도 바이트가 같습니다.

| 저장 | 주 | 섀클턴 주민 | 섀클턴 일자리 | 내용 |
|---|---|---|---|---|
| `r1_evac1_after_departure.sav` | 17 | 0 | 기계 기술자 1 | 1명 도착 직후 철수, 출발 틱 바로 뒤 저장 |
| `r1_partial_after_departure.sav` | 21 | 6 | 엔지니어 10 | 10명 중 4명 철수, 출발 틱 바로 뒤 저장 |
| `r1_partial_two_weeks_later.sav` | 23 | 6 | 엔지니어 6 | 같은 게임 2주 뒤(R1 8단계가 이미 정리) |
| `r1_crewed.sav` | 18 | 10 | 엔지니어 10 | 정상 유인, 떠나는 사람 없음 |
| `r1_in_transit.sav` | 9 | 0 | 0 | 5명이 오는 중(운송 중) |

**재현 수치** (`r1_evac1_after_departure.sav`):
- 남은 일자리: 섀클턴 `building.space_reactor`(건물 54)의 기계 기술자 1명. `bldg_employment_ratio` 0.00333.
- 그 건물의 주급 `bldg_wage_rate` = **1.6150420059889559**.
- R1 자신이 다음 주에 지급한 임금: **1.6150420059889559**.
- 이 후보에서 보정을 끄고 열면: 주민 0, 일자리 1, 다음 주 지급 **1.6150420059889559**(정확히 같음).
- 앱처럼 AI를 켠 경로(`--ai`)로 만들어도 같습니다.
- 철수 시점을 바꾸면 이 값이 그 주의 주급으로 바뀝니다(21주 1.520065, 25주 1.402059 …). 검수 값 1.615042는 "도착 직후 철수" 시점의 주급입니다.

## 3. 원인과 대상 필드

**원인**:
- R1은 사람이 기지를 떠날 때 그 사람이 맡던 일자리를 비우지 않았습니다. R2부터는 `_board`가 비웁니다.
- 출발은 주간 틱 끝(8단계 채용 뒤)에 일어납니다. 그래서 출발 직후 저장에는 떠난 사람의 일자리가 남습니다.
- 그 저장을 열면 다음 주 7단계가 그 일자리에 임금을 줍니다.

| 구분 | 필드 | 이번 처리 |
|---|---|---|
| **대상(현재 상태)** | `bldg_employed_by_prof`(섀클턴 건물의 직업별 고용) | 떠난 사람 몫만 비움 |
| 대상에서 따라오는 값 | `bldg_employment_ratio`(같은 건물) | 고용 ÷ 일자리 칸으로 다시 계산(R2와 같은 `_set_ratio`) |
| 역사 기록(소급 안 함) | `bldg_wages_paid`(지난 주 실제 지급), 소득 원장, `country_treasury`, 인구 현금, `region_stockpile`, `pop_size`, 인구 이동 원장, 이동 기록(`voyages`·`totals`), 총 돈 | 그대로 |

## 4. 무엇이 바뀌었나

### 4.1 "확정된 R1 상태"의 판정
R1 저장과 R2~R6 저장은 파일만으로 구별할 수 없습니다. 봉투 판(5201, 판 1)과 블록 구조가 같습니다. 그래서 두 가지를 함께 썼습니다.

1. **이 후보부터 쓰는 저장에는 봉투에 `leaver_jobs_rule: 2`를 적습니다.**
   - 이 표시가 있으면 보정하지 않습니다. 그래서 재저장·재열기가 멱등입니다.
   - 표시는 봉투에만 있고 상태 해시에는 들어가지 않습니다.
   - R6 이하 코드도 이 저장을 열 수 있습니다. 모르는 봉투 키는 무시합니다.
   - 값이 2가 아니면(3, "2", True, 2.0, None) 손상으로 거부합니다.
2. **표시가 없는 저장에서는 R1이 남긴 것 중 확정할 수 있는 것만 비웁니다.**
   - 대상: 저장 바로 전 틱에 섀클턴을 떠난 귀환대(`kind == RETURN`, 출발지 = 섀클턴, `boarded_week == current_week - 1`)
   - 이 경우 아직 아무 임금도 나가지 않았고, 8단계도 돌지 않았습니다.
   - 직업별 양: **R2가 그 출발 때 비웠을 양 그대로** `max(0, 초과) − max(0, 초과 − 떠난 수)`. 초과 = 섀클턴의 그 직업 일자리 − 그 직업 주민.
   - 순서도 R2와 같습니다: 산업 → 다른 2단계 → 전력·냉각 → 산소·물 설비(마지막).
   - 메모리에서만 바꿉니다. 원본 파일은 쓰지 않습니다. 같은 원본을 몇 번 열어도 같은 결과입니다.
   - 화면 경고(`load_warnings`) 한 줄: "섀클턴 정착 시험(R1 저장): 직전 주에 기지를 떠난 사람의 일자리 N개를 비웠습니다 …(이미 지급한 임금·원장은 그대로, 파일은 바꾸지 않음)". main의 농업 시험판 옛 저장 복원(`farm_restored`)과 같은 방식입니다.

**"초과가 있으면 모두 비우기"로 하지 않은 이유**:
- 현재 규칙(R6)에서도 사망 등으로 직업별 초과가 생깁니다.
- R6 코드, 220명, 철수 없이 400주를 돌렸더니 19주 동안 엔지니어 일자리 21개에 엔지니어 20명이었습니다. 일반 임금 규칙의 일이라 범위 밖입니다.
- 그래서 떠난 사람 수를 상한으로 두었습니다.

### 4.2 바뀐 파일 (수정 커밋)

| 파일 | 내용 |
|---|---|
| `game/space/settlement.py` | `LEAVER_JOBS_KEY/RULE`, `leaver_jobs_rule`(봉투 표시 확인), `r1_leaver_jobs`(계획, 변경 없음), `release_r1_leaver_jobs`(적용). `wrap`이 표시를 적음 (+61줄) |
| `game/core/persistence.py` | 5201 봉투에서 표시를 읽고, 표시가 없으면 검증 뒤 보정과 경고 한 줄 (+10줄) |
| `tests/test_m5b_r1_legacy_payroll.py` (새) | 회귀 시험 20개 |
| `tests/fixtures/m5b_r1_legacy/` (새) | R1 재현 저장 5개(각 36~45 KB)와 `r1_saves.json` |
| `tools/m5b_r1_legacy_saves.py` (새) | R1 코드에서만 돌리는 재현 저장 생성 도구 |

## 5. 어떻게 확인했나

### 5.1 회귀 시험 (`tests/test_m5b_r1_legacy_payroll.py`, 20개 모두 통과)

| 시험 | 확인 |
|---|---|
| `fixtures_are_the_r1_files` | 재현 저장 sha256 일치, R1 코드 SHA 기록, 봉투에 표시 없음 |
| `r1_evacuation_save_reproduces_then_releases_only_the_leavers_job` | 보정 없이 열면 주민 0·일자리 1·다음 주 1.6150420059889559(R1과 같음). 보정하면 일자리 0·다음 주 0. 다른 SimState 필드는 모두 같고 바뀐 행은 섀클턴 건물 1개뿐. 총 돈 같음. 원본 sha256 그대로 |
| `r1_partial_departure_releases_exactly_the_leavers_jobs` | 엔지니어 10 → 6(= 주민). 바뀐 행은 섀클턴 건물만(지구·다른 천체 무변경). 다음 주 임금 ≤ 6명분 |
| `r1_crewed_and_in_transit_saves_are_unchanged` (2) | R1 정상 유인·운송 중: 모든 필드 같음, 경고 없음 |
| `corrected_r1_save_resaved_and_reopened_is_idempotent` | 원본 두 번 열기 같은 해시. 재저장에 표시. 다시 열면 보정 없음·같은 해시. 두 번째 재저장도 같음. 4주 진행 매주 같은 해시 |
| `new_saves_carry_the_rule_and_reopen_as_the_continuous_run` | 이 코드로 만든 0명(철수 직후) 저장과 정상 1명 저장: 표시 있음, 다시 열면 이어서 진행과 해시 같음(3주). 0명은 임금 0, 1명은 정상 지급 |
| `an_unmarked_new_style_save_after_a_departure_is_unchanged` | 표시를 지운 새 저장(R2~R6형): 출발 때 이미 비워 보정할 것이 없음, 해시 같음 |
| `an_unknown_rule_value_is_refused_as_damage` (5) | 표시 값 3, "2", True, 2.0, None은 손상으로 거부 |
| `damaged_r1_files_are_refused_and_never_written` | 잘린 파일, 이동 기록 형식 손상은 거부. 원본 그대로 |
| `default_off_saves_have_no_settlement_key_and_load_unchanged` (3) | 1836·1957·2035 기본 저장에 정착 키·표시 없음, 다시 열면 같은 해시 |
| `a_general_excess_without_a_leaver_is_not_touched` | 떠난 사람 없이 일자리가 1개 많은 저장(일반 초과): 그대로 |
| `with_a_general_excess_too_only_the_leavers_jobs_go` | 일반 초과 1 + 떠난 4: 11 → 7(떠난 4개만) |
| `an_older_departure_is_not_corrected` | 2주 뒤 저장(이미 6=6). 일반 초과 1을 더해도 그대로 |

수정을 하나씩 되돌려 시험이 실제로 잡는지 확인했습니다.

| 되돌린 것 | 실패한 시험 |
|---|---|
| 불러올 때 보정 안 함 | 2개(1명 철수·부분 철수) |
| 봉투 표시 안 적음 | 3개(멱등·새 저장·표시 없는 새 저장) |
| 떠난 수 상한 없이 초과를 모두 비움 | 1개(일반 초과 + 떠난 사람) |
| "직전 틱" 조건 없이 예전 출발도 보정 | 1개(예전 출발) |

### 5.2 기존 시험과 기본 OFF
- 빠른 시험(`pytest -m "not slow"`, 3부분 순차, 수정 포함 후보): **2,006개 통과, 실패 0** (655 + 620 + 731; 건너뜀 72, slow 제외 11). 병합 직후 관련 시험 259개도 통과(1.1절).
- 기본 OFF 지문(`tools/m5b_settlement_parity.py --weeks 26`, 1836·1957·2035, 시드 1000): 불러온 직후와 매주 상태 해시 27개씩, 마지막 저장 파일 sha256까지 **main `7996801`과 바이트 단위로 같음**. 후보 결과는 `docs/m5b_r1_legacy_payroll/off_parity_26w.json`(sha256 `e572cce6…`)에 있습니다. main 쪽은 별도 worktree를 `7996801`로 잠시 바꿔 같은 도구로 돌렸습니다.

## 6. 실행 명령 (검수자용, Windows PowerShell, 저장소 루트)

후보 받기:
```powershell
git fetch origin m5b/shackleton-r1-legacy-payroll
git checkout origin/m5b/shackleton-r1-legacy-payroll
```

회귀 시험(재현 저장 포함):
```powershell
.venv\Scripts\python -m pytest tests/test_m5b_r1_legacy_payroll.py tests/test_m5b_first_settlement.py tests/test_construction_load_boundary.py
```

재현 저장 다시 만들기(R1 코드에서만):
```powershell
git worktree add --detach ..\ets_r1 e06a61df3fb7209601c6d608d42a3c98e01d1a05
cd ..\ets_r1; $env:PYTHONPATH="."; ..\EarthtoSpace\.venv\Scripts\python <후보 저장소>\tools\m5b_r1_legacy_saves.py OUT
```
결과의 sha256이 `tests/fixtures/m5b_r1_legacy/r1_saves.json`과 같아야 합니다(Linux에서 두 번 같음, Windows 미검증).

앱에서 손으로 확인:
1. `$env:ETS_M5B_SETTLEMENT="1"; .venv\Scripts\python build/m2_app.py`
2. "2035년 섀클턴 첫 정착 시험"으로 시작해 `r1_evac1_after_departure.sav`를 불러옵니다.
3. 상태줄의 "불러오기 완료: … — 섀클턴 정착 시험(R1 저장): …" 알림을 확인하고, 한 주 진행 후 섀클턴 임금이 0인지 봅니다.

## 7. TODO(balance)
없습니다(수치 변경 없음).

## 8. 미검증·남은 문제
1. **R2~R6 저장의 드문 경우**: R2~R6 저장도 표시가 없습니다(R1과 구별 불가). 다음 조건이 모두 맞을 때만 그 일반 초과를 떠난 수 이하만큼 비웁니다.
   - 귀환대 출발 직후 틱에 저장했다.
   - 그때 같은 직업에 이미 일반 규칙의 초과가 있었다.
   - 이 경우 그 후보에서 계속 진행했을 때와 해시가 달라집니다. 이 후보로 만든 저장은 표시가 있어 해당하지 않습니다.
2. **예전 출발은 보정하지 않음**: 출발 뒤 1주 이상 지난 R1 저장은 이미 임금이 나갔고 8단계가 돌았습니다. 남은 차이를 떠난 사람 몫으로 확정할 수 없습니다.
   - 한 직업 기지에서는 R1 8단계가 1주 안에 스스로 정리합니다(2주 뒤 저장 6 = 6).
   - 여러 직업 기지에서 직업별로 남는 차이는 일반 고용 규칙 문제와 같습니다.
3. **지구 쪽은 범위 밖**: R1에서 정착민이 지구 출발 지역을 떠날 때 남긴 일자리는 지시대로 건드리지 않았습니다.
4. **병합 자체의 검수 필요**: main `7996801`과 첫 정착 후보의 충돌 12개 파일을 손으로 합쳤습니다(1.1절). 병합 관련 시험과 빠른 시험은 통과했지만, Windows 앱·패키징은 미검증입니다.
5. Windows 11에서 재현 저장 생성·앱 불러오기: 미검증(Linux만).
6. HANDOFF 번호 다시 매김(옛 #49~#53 → #52~#56)은 기록 편의를 위한 것입니다. 옛 보고서의 번호는 그대로입니다.

## 9. 브랜치·SHA
- 기준 main: `7996801911eb55a83887336e638011b79b2d3e1d`(바뀌지 않음)
- 첫 정착 후보 R6: `5d7ff9565ce5d1ba7f260fa64631020e6540ef46`(바뀌지 않음)
- 이번 후보 `m5b/shackleton-r1-legacy-payroll`: 병합 `6704bdd`, 수정 `1529161`, 보고서 커밋(브랜치 끝)
