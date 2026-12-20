# ETS-M5B-R1-LEGACY-PAYROLL-R2 — 출처가 확인된 R1 저장만 명시적으로 변환

- 사용자 승인: 2026-12-21 05:28 KST.
- 새 분리 브랜치 `m5b/shackleton-r1-legacy-payroll-explicit-r2`. 이전 후보 `17e933801e50a04cd1389bd9bbf92aa335146fc1`(`m5b/shackleton-r1-legacy-payroll`)에서 갈라졌고, 그 원격 브랜치는 바꾸지 않았습니다.
- 하지 않은 것: main 수정, 첫 정착 전체의 PR·병합·활성화·배포. main `7996801`에는 5201 정착 시험 로더(`game/space/settlement.py`)가 없습니다(근거: 이전 보고서 `docs/m5b_r1_legacy_payroll_report.md` 1절).
- 바꾸지 않은 것: 일반 불러오기의 임금 규칙·경고·저장 형식, 새 규칙, 일반 임금, R3 주거, 귀환, UI 입력, 다른 명령.

## 1. 검수 반례와 재현

**Windows 검수 반례**(실제 Qt, 2035 미국, seed 42, AI 켬):
- 자연 사망 뒤 엔지니어가 20명인데 일자리는 21개입니다. 이건 일반 고용 규칙이 남긴 초과로, R1과 상관이 없습니다.
- 1명이 귀환하면 R2·R6·보정 전 코드에서는 19명/20자리가 정상입니다.
- 이전 후보의 자동 보정은 이것을 19명/19자리로 잘못 줄였습니다. 그래서 W126 지급이 $2401.109079 → $2394.179101로 바뀌고, 국고와 해시도 달라졌습니다.

검수자의 Windows 파일 자체는 여기서 열 수 없어서 **같은 경우를 다시 만들었습니다**.
- 도구: `tools/m5b_r1_counterexample_save.py`
- 파일: `tests/fixtures/m5b_r1_legacy/r6_us42_death_then_return.sav`와 `.json`
- 만든 과정:
  1. 2035 섀클턴 첫 정착 시험 시작, 조작국 미국, seed 42, 미국 외 모든 나라는 매주 AI가 진행합니다(창의 worker와 같은 방식).
  2. 거주 모듈을 짓고(W8 완공) 엔지니어 20명과 기계 기술자 200명을 보냅니다.
  3. W60 출생으로 엔지니어가 21명이 됩니다.
  4. **W122 자연 사망으로 엔지니어 20명/21자리**가 됩니다.
  5. 엔지니어 1명 철수를 명령하면 W124에 출발합니다. **W125(출발 직후)에 저장**하면 엔지니어 19명/20자리입니다.
- 같은 도구를 R6 `5d7ff95`와 이 브랜치에서 각각 돌렸더니 **파일 바이트가 같았습니다**(sha256 `42745876…`). 시험 파일은 R6 코드로 만든 것입니다.

| 그 파일을 열고 한 주 진행(W126, AI 켬) | 엔지니어 명/자리 | 섀클턴 지급 | 미국 국고 | 상태 해시 |
|---|---|---|---|---|
| 끊김 없이 이어 돌림(R6, 저장 전 게임) | 19 / 20 | **2401.1090785957244** | 11730094.533160 | `51c43c4a…` |
| 이 브랜치의 일반 불러오기 | 19 / 20 | **2401.109079** | 11730094.533160 | `51c43c4a…`(같음) |
| 이전 후보 `17e9338`의 자동 보정(그 코드로 직접 열어 봄) | 19 / **19** | **2394.179101** | 11730112.079007 | `6fe5b81b…`(다름) |

지급액 두 값이 Windows 검수 수치와 소수점 끝자리까지 같습니다.
- 검수자의 파일과 바이트가 같은지는 비교하지 못했습니다(**미검증**).
- 처음 보낸 인원(엔지니어 20명, 기계 기술자 200명)은 검수자의 설정을 모르는 채 고른 값입니다. 이것이 알려지지 않은 차이입니다.

## 2. 무엇이 바뀌었나

### 2.1 일반 불러오기: 보정 없음
- 이전 후보가 넣은 불러오기 보정 훅과 경고, 저장 봉투의 `leaver_jobs_rule` 표시를 모두 없앴습니다.
- `game/core/persistence.py`와 `game/space/settlement.py`는 병합 커밋 `6704bdd`(R6 + main)와 **바이트가 같습니다**(`git diff 6704bdd`가 비어 있음).
- 그래서 R1·R2~R6·출처 불명·표시 없는 저장 모두 상태·임금·원장이 저장된 그대로 열립니다.
- R1 저장의 결함(다음 주 1.615042 지급)도 일반 불러오기에서는 그대로 보입니다. 조용히 고치지 않습니다.

### 2.2 별도 도구에서만 하는 명시 변환
새 파일 두 개:
- `game/space/settlement_r1_convert.py`: 변환 모듈. 일반 불러오기는 이 모듈을 부르지 않습니다.
- `tools/m5b_r1_convert.py`: 명령줄 도구. 기본은 미리 보기이고, `--apply`를 붙여야 새 파일을 씁니다.

**출처 증빙: 정확한 바이트의 허용 목록만 인정합니다.**
- 허용 목록(`R1_ALLOWLIST`)에는 R1 기준 커밋 `e06a61df3fb7209601c6d608d42a3c98e01d1a05`에서 `tools/m5b_r1_legacy_saves.py`로 만든 통제된 재현본 5개의 SHA-256만 들어 있습니다.
- 각 항목에는 R1 커밋, 주 번호, 비울 일자리 수가 함께 기록되어 있습니다.

| 파일 | 주 | 변환으로 비울 일자리 |
|---|---|---|
| `r1_evac1_after_departure.sav` | 17 | 기계 기술자 1 |
| `r1_partial_after_departure.sav` | 21 | 엔지니어 4 |
| `r1_crewed.sav`(정상 유인) | 18 | 0: 미리 보기에서 0건, 파일 안 씀 |
| `r1_in_transit.sav`(운송 중) | 9 | 0 |
| `r1_partial_two_weeks_later.sav` | 23 | 0 |

증빙으로 인정하지 않는 것:
- 헤더(봉투에 "R1 코드" 기록을 넣어도 거부), 파일 이름(R6 파일에 R1 이름을 붙여도 거부), 고용 초과 추정
- SHA를 직접 넣는 방법: 함수와 도구에 그런 입력이 없습니다.
- 사용자가 "R1"이라고 표시한 것

새 항목을 넣으려면, 그 파일과 그것을 쓴 R1 코드를 증거로 붙인 검수된 커밋이 필요합니다.

**안전하게 거부하는 것**(거부 때는 아무 파일도 쓰지 않음):
- 허용 목록에 없는 파일: R2 이후 저장, 기본 OFF 저장, 손상(잘림·1바이트 추가), 출처 불명
- 이미 변환된 파일(`CONVERTED` 목록), 변환본을 게임에서 다시 저장한 파일
- 허용 목록 기록과 주 번호나 비울 수가 다른 경우
- 이미 있는 출력 파일(덮어쓰지 않음), 출력 경로 = 원본, 없는 출력 폴더, 없는 원본
- 변경이 0건인 경우

**변환 순서:**
1. 확인한 바로 그 바이트를 임시 파일로 옮겨 엽니다.
2. 직전 틱에 섀클턴을 떠난 귀환대의 직업별 인원만큼, R2가 출발 때 비웠을 양 `max(0, x) − max(0, x − 떠난 수)`를 R2 순서로 비웁니다.
3. 결과를 저장하고 **다시 열어** 해시와 "더 비울 것 없음"을 확인합니다.
4. 새 경로에 배타적 생성(`xb`)으로 씁니다.
5. 원본 sha256이 그대로인지 다시 확인합니다.

**바뀌는 것과 그대로인 것:**
- 바뀌는 값: 섀클턴 건물의 `bldg_employed_by_prof`, `bldg_employment_ratio`뿐입니다.
- 그대로인 값: 지급한 임금(`bldg_wages_paid`), 국고, 인구 현금, 재고, 인구, 이주 원장, 이동 기록, 총 돈

## 3. 어떻게 확인했나

### 3.1 회귀 시험 (`tests/test_m5b_r1_legacy_payroll.py`, 18개 모두 통과, 약 2~3초)

일반 불러오기:

| 시험 | 확인 |
|---|---|
| `fixtures_and_allowlist_are_the_controlled_r1_files` | 허용 목록 = R1 재현본 5개 sha256 = `r1_saves.json`, 모두 R1 커밋. 반례 파일은 R6 `5d7ff95`·seed 42·미국·AI 켬이고 허용 목록에 없음 |
| `the_normal_load_has_no_correction_hook` | `persistence`에 변환 모듈·보정·표시 참조 없음 |
| `windows_counterexample_loads_unchanged_and_pays_the_continuous_week` | W125 19/20 그대로, 경고 없음, 해시 = 저장 전 게임. W126 지급 2401.1090785957244·국고·해시가 이어 돌림과 같음. 이전 자동 보정을 그대로 적용하면 19/19, 2394.179101, 해시 다름. 도구는 미리 보기·적용 모두 거부, 원본 그대로 |
| `the_normal_load_keeps_an_r1_save_as_saved` | 일반 불러오기는 R1 저장도 그대로 열고, 다음 주 1.6150420059889559를 지급(결함이 숨지 않음) |
| `new_saves_zero_and_one_person_reopen_...` | 이 코드의 0명(철수 직후) 저장과 정상 1명 저장: 다시 열면 이어 돌림과 해시 같음(3주). 0명은 0, 1명은 정상 지급. 도구는 거부 |
| `default_off_saves_load_unchanged_and_are_refused` (3) | 1836·1957·2035 기본 저장: 정착 키 없음, 다시 열면 해시 같음, 도구는 거부 |

명시 변환:

| 시험 | 확인 |
|---|---|
| `explicit_conversion_of_the_r1_evacuation_save` | 미리 보기는 변경 1건, 파일 없음. 적용하면 새 파일 생성, 원본 sha256 그대로. 다른 SimState 필드는 모두 같고 바뀐 행은 섀클턴 건물 1개뿐. 지급한 임금·국고·총 돈 같음. 다음 주 원본 **1.6150420059889559 → 변환본 0** |
| `explicit_conversion_of_the_r1_partial_withdrawal` | 엔지니어 10 → 6(= 주민), 섀클턴 행만 바뀜, 지난 지급·국고 같음, 다음 주 지급 ≤ 6명분 |
| `r1_files_with_nothing_to_release_...` (3) | 정상 유인·운송 중·2주 뒤 R1: 미리 보기 0건, 적용은 "0개"로 거부, 파일 없음 |
| `converted_file_reopens_idempotently_...` | 같은 원본을 두 번 변환하면 같은 바이트. 변환본을 두 번 열면 같은 해시. 재저장하고 다시 열어도 같음(3주 진행도 같음). 변환본 재변환은 "이미 변환됨"으로 거부, 재저장본도 거부 |
| `output_paths_are_only_new_files` | 기존 파일(내용 그대로 남음), 원본 자신, 없는 폴더, 없는 원본은 거부 |
| `unknown_damaged_relabelled_or_claimed_files_are_refused` | 잘린 파일, 1바이트 추가, R1 이름을 붙인 R6 파일, 봉투에 R1이라고 적은 파일은 거부. SHA 입력 인자 없음 |
| `allowlist_must_match_the_file_and_a_failed_step_writes_nothing` | 허용 목록 기록과 비울 수가 다르면 거부. 미리 보기 뒤 단계가 실패해도 파일이 남지 않음 |
| `command_line_tool_previews_applies_and_refuses` | 도구가 미리 보기(변경 4건, 파일 없음)와 `--apply`(새 파일)를 하고, 출력이 있거나 R6 파일이면 종료 코드 2로 거부 |

수정을 하나씩 일부러 되돌려 시험이 잡는지 확인했습니다.

| 되돌린 것 | 실패한 시험 |
|---|---|
| 일반 불러오기에 자동 보정을 다시 넣음 | 7개(반례·훅 없음·R1 그대로·변환·재열기·도구) |
| 허용 목록 없이 모든 정착 저장을 받음 | 7개(반례·새 저장·OFF 3개·출처 불명·도구) |
| 출력 덮어쓰기 허용 | 2개 |
| 허용 목록의 비울 수 확인 없음 | 1개 |
| "이미 변환됨" 확인 없음 | 1개 |
| 변경 0건이어도 파일을 씀 | 3개 |

### 3.2 기존 시험과 기본 OFF
- 빠른 시험(`pytest -m "not slow"`, 3부분 순차): **2,004개 통과, 실패 0** (655 + 620 + 729; 건너뜀 72, slow 제외 11). 이전 후보보다 2개 적은 것은 R1 시험 파일이 20개에서 18개로 바뀌었기 때문입니다.
- 기본 OFF 지문(`tools/m5b_settlement_parity.py --weeks 26`, 1836·1957·2035, 시드 1000): 상태 해시 27개씩과 마지막 저장 파일 sha256이 **main `7996801`과 바이트 단위로 같습니다**. 기록 `docs/m5b_r1_legacy_payroll/off_parity_26w.json`과도 같습니다.
- 일반 불러오기 경로 파일(`persistence.py`, `settlement.py`)은 `6704bdd`와 바이트가 같습니다. 새 모듈은 도구와 시험만 부릅니다.

## 4. 실행 명령 (검수자용, Windows PowerShell, 저장소 루트)

후보 받기:
```powershell
git fetch origin m5b/shackleton-r1-legacy-payroll-explicit-r2
git checkout origin/m5b/shackleton-r1-legacy-payroll-explicit-r2
```

회귀 시험:
```powershell
.venv\Scripts\python -m pytest tests/test_m5b_r1_legacy_payroll.py
```

반례를 다시 만들어 Windows 파일과 비교:
```powershell
$env:PYTHONPATH="."; .venv\Scripts\python tools/m5b_r1_counterexample_save.py OUT
```
기대 결과: `OUT\r6_us42_death_then_return.json`의 `next_week_site_wages_paid` = 2401.1090785957244, sha256 `427458769979028a90f2785c531115f442c6461ebdbe8ee845b47e7093b61b93`.

R1 재현본 변환(미리 보기 → 적용):
```powershell
.venv\Scripts\python tools/m5b_r1_convert.py tests\fixtures\m5b_r1_legacy\r1_evac1_after_departure.sav OUT\evac1_converted.sav
.venv\Scripts\python tools/m5b_r1_convert.py tests\fixtures\m5b_r1_legacy\r1_evac1_after_departure.sav OUT\evac1_converted.sav --apply
```
- Linux 결과: 변경 1건, 새 파일 sha256 `2a7e5960…`.
- Windows 반례 파일을 넣으면 "거부: R1 출처를 확인할 수 없는 파일…", 종료 코드 2가 나와야 합니다.

앱에서 확인:
1. `$env:ETS_M5B_SETTLEMENT="1"; .venv\Scripts\python build/m2_app.py`
2. "2035년 섀클턴 첫 정착 시험 (M5-B, 무인 시작)"으로 시작합니다.
3. 반례 파일을 불러와 W126 지급이 $2401.109079인지 봅니다.
4. 변환본 `evac1_converted.sav`를 불러와 다음 주 섀클턴 지급이 0인지 봅니다.

## 5. TODO(balance)
없습니다(수치 변경 없음).

## 6. 미검증·남은 문제
1. **Windows 미검증 범위:**
   - 실제 Qt 앱에서 반례 파일과 변환본 불러오기
   - Windows에서 도구 실행: 경로 대소문자, 드라이브 문자, `xb` 배타적 생성, 백슬래시 경로
   - 검수자 파일과 바이트 비교
   - Windows에서 재현 저장 생성 바이트(Linux에서는 R6와 이 브랜치가 같음)
2. **실제 사용자 R1 저장은 변환할 수 없습니다.** 허용 목록에는 통제된 재현본 5개만 있습니다. 사용자의 실제 R1 저장을 고치려면, 그 파일과 그것을 쓴 R1 코드를 증거로 검수된 커밋에서 목록에 추가해야 합니다. 이것은 사용자 지시("임의 SHA 입력·표시만 한 것은 증빙 불가")를 따른 결과입니다.
3. **변환본 해시 목록(`CONVERTED`)은 현재 저장 부호화에 묶여 있습니다.** 앞으로 저장 형식이 바뀌어 변환본 바이트가 달라지면, 재변환은 "이미 변환됨" 대신 "R1 출처 확인 불가"로 거부됩니다(여전히 안전). 시험(`converted_file_reopens…`, `explicit_conversion…`)이 이 어긋남을 바로 잡습니다.
4. 1주 이상 지난 R1 출발은 변환하지 않습니다(허용 목록의 2주 뒤 파일은 0건). 지구 쪽은 건드리지 않습니다.
5. 첫 정착 전체 병합과 4~5번 항목은 이 작업에 포함하지 않았습니다.

## 7. 브랜치·SHA
- 기준 main: `7996801911eb55a83887336e638011b79b2d3e1d`(바뀌지 않음)
- 첫 정착 후보 R6: `5d7ff9565ce5d1ba7f260fa64631020e6540ef46`(바뀌지 않음)
- 이전 후보 `m5b/shackleton-r1-legacy-payroll`: `17e933801e50a04cd1389bd9bbf92aa335146fc1`(바뀌지 않음)
- 이번 후보 `m5b/shackleton-r1-legacy-payroll-explicit-r2`: 수정 커밋 `5a5be0bf13ec0b506be75f6b8b718a7cefe29cc5`, 보고서 커밋(브랜치 끝)
