# ETS-M5B-LOAD-CONSTRUCTION-R6 — 불러오기 전에 누른 건설 버튼이 "누른 채 움직였다 되돌아오면" 주문되던 결함 수정

- 브랜치: `m5b/shackleton-construction-gesture-r6`. R5 후보 `7280e12a196d53108aad8d74ce2713d3e822cc6c` 기준입니다.
- 하지 않은 것: 최신 main 통합·병합·PR·기본 활성화·배포.
- 바꾸지 않은 것:
  - 다른 버튼: 건설 버튼 2개(정착 탭 "거주 모듈 건설 주문", 지역 정보 "증설 (+1 레벨)")만 고쳤습니다.
  - R1 호환 급여(#52), 다른 명령(#53), R3 주거 정책.
  - 엔진·상태 배열·저장 형식·해시.

## 1. 결함 (Windows 독립 검수, R5 `7280e12`, 실제 Qt 125%)

1. 저장 B 불러오기를 요청하고, 아직 A가 보일 때 건설 버튼을 누릅니다.
2. B가 화면에 나옵니다. R5는 이때 눌린 버튼을 풉니다. 그대로 떼면 주문이 없습니다(R5 통과).
3. 그런데 누른 채로 마우스를 2px 움직였다가 제자리로 돌아온 뒤 떼면, 정착·일반 증설 모두 **4/4 주문**이 들어갔습니다.

**원인**:
- Qt는 마우스를 누른 채 버튼 밖으로 나갔다가 다시 버튼 위로 오면 버튼을 다시 눌린 상태로 만들고 `pressed` 신호를 다시 보냅니다. 2px 이동도 Qt 안에서는 같은 처리를 거칩니다.
- R5는 `pressed`가 올 때마다 "지금 보이는 게임"을 누른 순간으로 기록했습니다.
- 그래서 다시 온 `pressed`가 B를 누른 순간으로 덮어썼고, 손을 뗄 때 B 주문으로 통과했습니다.

Linux에서도 R5 코드로 재현했습니다.
- 실제 앱 진입점: `docs/m5b_construction_gesture_r6/r5_code_repro/m5b_construction_load_app_on.json`. 일반 증설은 2px 4/4, 버튼 밖·안 왕복 4/4 주문. 정착은 한 번 주문되면 버튼이 잠겨 대기가 풀릴 때만 다시 새어 나옴.
- R6 회귀 시험: R5 코드에서 8개 중 5개 실패(3.1).

## 2. 무엇이 바뀌었나

| 파일 | 내용 |
|---|---|
| `game/ui/construction_press.py` (새, 99줄) | `ConstructionPressGuard`: 버튼 하나의 "실제 마우스 누름" 세대를 손을 뗄 때까지 지킴 |
| `game/ui/panels/settlement_tab.py` | "거주 모듈 건설 주문"에 가드 연결. R5의 누른 세대 변수를 가드로 옮김 |
| `game/ui/panels/region_inspector.py` | "증설 (+1 레벨)"에 같은 가드 연결 |
| `tests/test_m5b_construction_gesture_r6.py` (새) | 실제 창 경로 마우스·키보드 시험 8개 |
| `tools/m5b_construction_load_app_smoke.py` | 실제 앱 점검에 2px 이동·버튼 밖·안 왕복 동작(버튼마다 4회씩)과 국고·자재·시설 대조 추가. R5 동작도 창을 거치는 마우스 경로로 바꿈 |

가드가 하는 일:
1. **실제 마우스 누름의 세대를 기억**: 버튼이 마우스 누름 이벤트를 받기 직전에 그 순간의 게임 세대를 기록합니다. 손을 뗄 때까지 유지합니다.
2. **다시 온 `pressed`는 무시**: 같은 누름 도중 Qt가 다시 보내는 `pressed`(이동·밖·안 왕복)는 기록을 덮지 못합니다.
3. **취소된 누름은 끝까지 취소**: 불러오기로 풀린 누름은 손을 뗄 때까지 마우스 이동을 버튼에 전달하지 않습니다. 그래서 버튼이 다시 눌리지도 않습니다.
4. 클릭 처리에서 기록된 세대와 지금 세대가 다르면 주문하지 않습니다(R5와 같은 검사).

키보드·접근성은 그대로입니다.
- Space 키, `click()`, 접근성 "누르기"처럼 마우스 누름이 없는 입력은 R5처럼 그 순간의 세대를 씁니다.
- 새 Space 누름이나 새 마우스 누름은 새 동작으로 시작합니다.
- 같은 게임 안에서 버튼 밖으로 나갔다 돌아와 떼면 지금처럼 클릭됩니다(Qt 기본 동작 유지, 시험으로 확인).

## 3. 어떻게 확인했나

### 3.1 회귀 시험 (`tests/test_m5b_construction_gesture_r6.py`, 8개 모두 통과)

마우스는 버튼이 아니라 **창(QWindow)** 으로 보냅니다. 그래서 Qt가 실제 마우스처럼 누른 버튼에 이동과 해제를 넘겨 줍니다(마우스 잡기 포함).

| 시험 | 확인 내용 |
|---|---|
| `settlement_press_load_move_move_release_orders_nothing_4_of_4` | 정착: A에서 누름 → B 불러오기 → 2px 이동 → 원위치 → 해제를 4회. 매번 버튼 안 눌림·주문 0. W10에 B 무주문 대조와 해시·국고·자재(재고·운송 중)·시설 레벨·건설 수 같음. 이어서 B 새 클릭 → 주문 1건(세대 4) → 완공 1회 |
| `general_upgrade_press_load_move_move_release_orders_nothing_4_of_4` | 정상 2035(기본 OFF) 케네디 농장 증설로 같은 4회. 대조와 같음. B 새 클릭 → 건설 정확히 1건 |
| `out_of_the_button_and_back_after_a_load_orders_nothing_both_buttons` | 두 버튼 각각 4회: 누름 → B → 버튼 밖 → 다시 안 → 해제. 주문 0, W10 대조와 같음 |
| `out_and_back_without_a_load_still_orders_once` | 불러오기 없이 밖·안 왕복 후 해제 → 정상 클릭 1회. 밖에서 해제 → 클릭 없음 |
| `still_release_keyboard_and_accessibility_after_a_load` | 정지 해제(R5) 두 버튼 무주문. Space를 누른 채 불러오기 → 떼도 무주문. 그 뒤 새 Space와 `click()` → 각각 1건(B 세대) → 건설 |
| `failed_load_keeps_the_press_and_the_queued_order` | 대기 1건 → 누름 → 깨진 파일 불러오기 실패 → 버튼 계속 눌림 → 이동 후 해제 → 두 주문 모두 유지(세대 [0, 0]), 버림 안내 없음 |
| `construction_saved_in_a_project_is_kept_through_the_moving_gesture` | 건설 중 저장(예약 프로젝트) → 그 저장으로 이동 동작 → 해시·건설 그대로 → 완공 |
| `a_pressed_resent_during_the_same_press_keeps_the_press_generation` | 가드만 따로: 누름 → 세대 변경 → Qt가 다시 보내는 `pressed`를 직접 재현 → 해제해도 무주문(두 버튼) |

수정을 되돌려 시험이 결함을 잡는지 확인했습니다(R4·R5·R6 시험 22개 기준).

| 코드 | 실패 |
|---|---|
| R5 그대로 | **R6 시험 5개** (Windows 결함 재현) |
| "다시 온 `pressed` 무시"만 제거 | 1개(가드 단독 시험) |
| "취소된 누름의 이동 차단"만 제거 | 3개(버튼이 다시 눌린 상태로 보임) |
| 불러오기 때 누름 취소 제거 | 8개(R5 시험 5개 포함) |

R4 시험 7개, R5 시험 7개도 그대로 통과합니다(합쳐서 22개).

### 3.2 실제 앱 진입점 (`build/m2_app.py`, `tools/m5b_construction_load_app_smoke.py`, Linux xvfb)

| 실행 | 결과 |
|---|---|
| ON(시험 시작), 1600×1000 | **18/18 통과** |
| OFF(정상 2035), 1600×1000 | **9/9 통과** |
| ON, `QT_SCALE_FACTOR=1.25`, 2000×1250 | **18/18 통과** |
| OFF, `QT_SCALE_FACTOR=1.25`, 2000×1250 | **9/9 통과** |
| 같은 점검, R5 코드 | ON 실패(위 1절 재현) |

- **ON**: 정착 버튼과 일반 증설 버튼에 각각 정지·2px 이동·밖·안 왕복을 4회씩 했습니다(버튼마다 12회, 불러오기 24회). 모두 주문 0, 버튼 안 눌림.
  - 이어서 B W10을 대조했습니다. 거주 모듈 0, 국고 1,423,818.42, 농장 레벨 6, 자재(재고·운송 중)·시설·건설 수 모두 B 무주문 대조와 같습니다.
  - R4 흐름 전체도 통과했습니다. 같은 저장 재로드, B 새 주문 1건 → 15주차 완공 1회, 실패한 불러오기 뒤 A 주문 유지 → 8주차 완공.
- **OFF**: 정상 2035 농장 증설에 정지·2px·밖·안 왕복 4회씩. W10 레벨·해시·국고·자재·시설이 대조와 같습니다. R4 클릭 흐름도 통과했습니다.
- 정착 앱 점검(R2/R3 회귀): ON **19/19**.
- 자료:
  - `docs/m5b_construction_gesture_r6/m5b_construction_load_app_{on,off}.json`, PNG 2장
  - `docs/m5b_construction_gesture_r6/scale125/*.json`

### 3.3 기본 OFF 세 시나리오
- `tools/m5b_settlement_parity.py --weeks 26` 결과가 main `eccbb2c` 기록과 **바이트까지 같습니다**(`docs/m5b_construction_gesture_r6/off_parity_r6.json`).
  - 1836 `3f218e45398a0617`
  - 1957 `bf30b6b50e38bf42`
  - 2035 `3add959c71d4f6c1`
- 엔진·저장 코드는 바뀌지 않았습니다. 그래서 헤드리스 해시는 R4·R5와 같습니다(다시 돌리지 않음).

## 4. 커밋 전 빠른 시험

| 묶음 | 통과 | 건너뜀 | 실패 |
|---|---|---|---|
| 1 | 655 | 16 | 0 |
| 2 | 620 | 9 | 0 |
| 3 | 514 | 45 | 0 |
| **합계** | **1,789** | 70 | **0** |

- R5(1,781)보다 8개 많은 것은 새 R6 시험입니다.
- 묶음 1의 첫 실행에서 `tests/test_ai_m2.py::test_ai_tick_overhead`(AI 주간 최고 처리 시간 8.0ms 한도)가 8.99ms로 한 번 실패했습니다. 이번 변경은 AI·엔진 코드를 건드리지 않습니다. 그 시험만 3번 다시 돌려 모두 통과했고, 묶음 1 전체를 다시 돌려 655개 통과·실패 0을 확인했습니다. 위 표는 다시 돌린 결과입니다.

## 5. TODO(balance)
없습니다(수치 변경 없음).

## 6. 검수자 실행 경로 (Windows, 저장소 루트, PowerShell)

```powershell
git fetch origin m5b/shackleton-construction-gesture-r6
git checkout origin/m5b/shackleton-construction-gesture-r6   # 코드 커밋 SHA는 9절
```

1. 회귀 시험:
   ```powershell
   .venv\Scripts\python -m pytest tests/test_m5b_construction_gesture_r6.py tests/test_m5b_construction_gesture_r5.py tests/test_m5b_construction_load_r4.py
   ```
2. 실제 앱 자동 점검. `--mode on`은 도구가 `ETS_M5B_SETTLEMENT=1`을 직접 켭니다.
   ```powershell
   .venv\Scripts\python tools/m5b_construction_load_app_smoke.py --mode on --out OUT
   .venv\Scripts\python tools/m5b_construction_load_app_smoke.py --mode off --out OUT
   ```
3. 손으로 확인:
   ```powershell
   $env:ETS_M5B_SETTLEMENT="1"; .venv\Scripts\python build/m2_app.py
   ```
   - "2035년 섀클턴 첫 정착 시험"으로 시작해 저장 B를 만듭니다.
   - 불러오기로 B를 고른 직후, A가 보일 때 "거주 모듈 건설 주문"을 누른 채 기다립니다.
   - B가 보이면 누른 채 2px 움직였다 돌아와 뗍니다. 버튼 밖으로 나갔다 돌아와 떼는 것도 해 봅니다.
   - 지역 정보 → 케네디 → 건물 → "증설 (+1 레벨)"도 같은 순서로 해 봅니다.
   - 기대 결과: 주문이 들어가지 않고, 다음 주에 건설이 생기지 않습니다. 그 뒤 새로 누르면 정확히 1건 주문됩니다.

## 7. 미검증
- **Windows 11 실제 Qt 125%와 실제 마우스**: 미검증. 여기서는 Linux xvfb에서 Qt 창 이벤트 경로(`QTest`를 `QWindow`로)와 `QT_SCALE_FACTOR=1.25`로 확인했습니다.
  - Windows 운영체제가 보내는 진짜 마우스 이벤트, DPI 좌표 반올림, 마우스 캡처 해제(예: 불러오기 중 다른 창이 앞에 뜨는 경우)는 확인하지 못했습니다.
- **드문 경우**: 누른 채 마우스 해제 이벤트가 버튼에 끝내 오지 않으면(운영체제가 잡기를 끊는 경우), 다음 접근성 `click()` 한 번이 예전 세대로 판정돼 거부될 수 있습니다.
  - 새는 쪽이 아니라 막는 쪽입니다. 새 마우스 누름이나 Space 키를 누르면 바로 풀립니다.
- 패키징 실행 파일: 미검증.
- 최신 main `869e7f3`과의 병합: 미검증(하지 않음).

## 8. 남은 결함 (이번에 고치지 않음)
1. **#52 R1 오래된 저장의 과다 급여**: 사용자 지시로 별도로 남겼습니다.
2. **#53 다른 창 명령의 불러오기 경계**: 생산 방식·법·연구 등 다른 버튼에는 R4~R6 경계가 없습니다. 지시에 따라 손대지 않았습니다. 같은 가드(`ConstructionPressGuard`)를 다른 버튼에 쓸 수 있지만 별도 승인이 필요합니다.
3. **main과의 충돌**: M5B 브랜치(R1~R6)는 main `869e7f3`과 8개 파일에서 충돌합니다(주로 R1).

## 9. 분리 후보
- 브랜치 `m5b/shackleton-construction-gesture-r6`. 부모는 R5 `7280e12`입니다.
- 커밋 2개: 코드·시험·도구 `2052f58777a0cf239785ec2cdf7a8778242d9743`, 그 위에 보고서 커밋(브랜치 끝).
- 그대로 둔 후보: R5 `7280e12`, R4 `ca0b40d`, R3 `861f3da`, R2 `db38581`, main `869e7f3`.
