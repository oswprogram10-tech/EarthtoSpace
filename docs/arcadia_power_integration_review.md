# 아르카디아 보급 탭 + 전력 수정 통합 검수 브랜치

- 브랜치: `review/arcadia-power-integration-r1` (검수용. main 병합·PR·기본 활성화·릴리스 없음)
- 합친 것: `fb5132c`(보급 탭, 기본 OFF) + `fe45f03`(연료 구매 수정 + 전력 부족 표시 수정). 두 원본 브랜치는 그대로다.
- 기준 `origin/main`: `ff7dbf9464f88dfce098ac5887a46d51f6eefcc0`

## 1. 무엇이 바뀌었나

- 병합 충돌은 `docs/HANDOFF.md` 맨 위 문단뿐이었고 양쪽을 모두 남겼다. 게임 코드는 충돌이 없었고 병합하면서 새로 고친 것도 없다.
- 테스트는 `tests/test_m5b_arcadia_flow.py::test_a_starved_facility_is_named_and_the_power_gap_follows` 하나만 바꿨다.

| | 전 | 후 |
|---|---|---|
| 부족의 원인 | 연료값 급등(창고에는 연료가 가득) | **창고에 그 주 필요량의 35%만 있음** |
| 원자로가 받은 재료 | 37% | 35%, 탭에 "35%만 받음" 표시 |
| 다음 주 전력 부족 | 29.2% | 23.6%(발전 126 / 필요 165) |

바꾼 테스트는 다음도 확인한다: 부족 전에는 경고가 없음, 창고가 비었음, 가격 변화 1% 이내, 원자로 현금이 연료값의 100배 넘음(돈 문제가 아님),
게임 자체의 전력 값(지역 화면·AI·독립 판정이 읽는 칸)에도 부족이 나타남. 연료를 줄이는 것은 시험에서 창고 값을 직접 낮춘 것이다.

## 2. 어떻게 확인했나

| 점검 | 결과 |
|---|---|
| 빠른 전체 테스트 | 147개 파일, 2,185 통과 / 73 건너뜀 / 0 실패 |
| 느린 테스트 | 10 통과 / 1 건너뜀 |
| `m5b_arcadia_flow.py contrast` | 제때 출발·창 닫힘·용량 부족 대조 통과 |
| `m5b_arcadia_flow.py long` 280주, 시드 42·777·1000, 4가지 AI 방식 | 12개 모두 통과. 탭 끔/켬 해시가 매주 같음, 전력 부족 0주 |
| 같은 도구 400주, 시드 1000 | 4개 모두 통과. 전력 부족 0주 |
| `run_headless.py --assert` | 2035 400주 AI 켬·끔, 1957 260주 전체 AI, 시드 42·777·1000의 9회 통과 |
| 화면 점검(Linux 가상 화면) | 아르카디아 켬·끔 통과, 섀클턴 보급 18/18 |
| 기준 해시 7개 | `fe45f03`과 모두 같음(사례 1·4·6은 기존처럼 기록과 불일치) |

## 3. 남은 문제

- `docs/m5b_arcadia_resupply_r1_report.md` 4절 1번(연료값 급등 정전)과 그 문서의 해시, `tools/m5b_arcadia_flow.py`의 `power_short` 주석은
  옛 규칙 기준의 설명이다. 이번에는 요청대로 테스트만 바꾸고 고치지 않았다. 동작에는 영향이 없다.
- **미검증:** 실제 Windows 실행·화면, 패키징.

## 4. Windows 검수 절차

```powershell
git fetch origin review/arcadia-power-integration-r1
git checkout review/arcadia-power-integration-r1
```
```powershell
.venv\Scripts\python -m pytest tests/test_m5b_arcadia_flow.py tests/test_m5b_arcadia_ui.py tests/test_space_power_input_cash.py tests/test_power_shortage_shown.py
```
```powershell
.venv\Scripts\python -m pytest -m "not slow"
```
```powershell
.venv\Scripts\python tools/m5b_arcadia_flow.py long --weeks 280 --seeds 42 777 1000
```
```powershell
.venv\Scripts\python tools/m5b_arcadia_ui_smoke.py --out dist\m5b_arcadia_on
```
```powershell
.venv\Scripts\python tools/m5b_arcadia_ui_smoke.py --out dist\m5b_arcadia_off --off
```

직접 볼 때는 같은 PowerShell 창에서 `$env:ETS_M5B_ARCADIA_FLOW = "1"`을 먼저 넣고 `build/m2_app.py`로 2035를 EUR로 시작한다.
아르카디아를 골라 위쪽 전력 막대의 수요(시설 + 주민, 160대)와 보급 탭의 전력 "필요"(시설만, 165 안팎)가 비슷한지 본다. 조금 다른 것은 정상이다.
