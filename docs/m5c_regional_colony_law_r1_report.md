# ETS-M5C-REGIONAL-COLONY-LAW-R1 보고서

독립 위기에서 준 자치·연방을 그 거점에만 적용하고(기본 OFF), 독립 계산이 지역별 법 예외를 읽게 한다.

- 기준: `origin/main` `ff7dbf9464f88dfce098ac5887a46d51f6eefcc0`
- 브랜치: `m5c/regional-colony-law-r1` (PR·main 병합·기본 ON·릴리스 없음). `m5c/polity-foundation-r1`과 독립이다.
- 근거: 마스터 기획서 v4.4 R2D-APP-11(자치 부여는 해당 지역에 한정, 다른 식민지와 국가 전체 D03를 자동 변경하지 않음), UD-08
- 상태: 자체 자동 테스트까지. **Windows 실기와 통합 검수는 미검증**

## 1. 무엇이 바뀌었나

| 항목 | 전 | 후 |
|---|---|---|
| 자치권 확대·행성 연방 협정 | 본국 전체의 식민지 통치법(D03)이 바뀜 → 그 나라의 모든 우주 거점 자치도가 함께 오름 | 켜면(`ETS_M5C_REGIONAL_AUTONOMY=1`) 고른 거점에만 지역 법 예외가 생김. **끄면 전과 같음** |
| 독립 계산(자치도 A, 착취도 T) | 본국의 D03·D04만 읽음 | 거점에 자기 법이 있으면 그 법, 없으면 본국 법. 스위치와 무관하게 항상 |
| AI의 위기 대응 | 본국 법으로 "이미 연방인가" 판단 | 위기가 난 거점의 법으로 판단 |
| 정치 화면 | - | 켰을 때만 위기 대응 상자 제목에 "(자치·연방은 선택한 거점에만)". 자치도 열은 거점별 값 |
| 거점을 해방할 때 | - | 옛 본국이 준 D03 예외는 끝남. 다른 법의 예외는 그대로 |

독립 계산 수정은 항상 켜져 있지만, 배포 시나리오의 지역 법 예외는 1836 노예제(C01)뿐이고 우주 거점에는 없다. 그래서 기본 게임 결과는 바뀌지 않는다(3절에서 확인).

설계:

- 적용 범위는 명령에 담는다(`ResolveIndependenceCommand.scope`, 기본 `NATIONAL`). 엔진은 스위치를 읽지 않으므로 같은 명령이면 언제나 같은 결과다. 스위치는 화면과 AI가 새 명령에 넣는 값만 정한다.
- 결과는 이미 저장·해시·검증되는 지역 법 예외 표(`lawovr_*`)에 넣는다. **저장 형식은 그대로다.** 켜고 만든 저장을 끄고 열어도 거점의 법은 유지된다.
- 같은 거점에 다시 답하면 앞의 예외는 그 주에 닫고 기록으로 남긴다. 기간이 겹치지 않는다.
- 자치도 값(10/35/70/90), 위기 조건(65/65, 26주), 다른 수치는 바꾸지 않았다. 새 밸런스 수치 없음.

변경 파일: `game/politics/independence.py`, `game/politics/registry.py`, `game/core/commands.py`, `game/core/snapshot.py`(읽기 전용 사본에 시작 주 1개), `game/ai/layers.py`, `game/ui/panels/politics_panel.py`, `tests/test_m5c_regional_colony_law.py`, `tools/m5c_regional_law_check.py`, 이 보고서와 `docs/m5c_regional_colony_law_r1/`, `docs/HANDOFF.md`.

## 2. 기획에 없어 정한 것 (1번 확정, 2~4번 확인 필요)

1. **(2026-12-22 사용자 확정: 유지)** 이미 더 높은 자치를 가진 거점에 낮은 답을 주면 낮추지 않고 그대로 둔다. (기존 본국 방식은 연방 90을 자치 70으로 낮출 수 있으며, 끈 상태에서는 그대로다.)
2. 예외의 법적 표시는 자치 = 지역 자치, 연방 = 연방 위임, 근거 = 헌장으로 적었다. 표시일 뿐 효과는 없다.
3. 기한은 무기한이다. 거둬들이는 방법은 아직 없고, 본국이 나중에 더 자치적인 법을 만들어도 이 거점은 자기 법을 따른다.
4. 이해집단은 전처럼 본국 법에만 반응한다. 한 거점의 자치에 대한 정치적 반응은 기획에 없어 만들지 않았다.

## 3. 어떻게 확인했나

| 확인 | 결과 |
|---|---|
| 새 테스트 `tests/test_m5c_regional_colony_law.py` | 18개 통과 |
| 빠른 테스트 전체 2,222개 | 통과 2,148, 건너뜀 73, **실패 1**. 실패는 `test_m5d_giants_runtime.py::test_r3_gl_widget_releases_its_objects_once_in_its_own_context`이고 main에서도 똑같이 실패한다(이 컨테이너에 화면 장치가 없음) |
| 느린 테스트 7개 파일 | 통과 10, 건너뜀 1(패키지 파일 필요) |
| 끈 상태 = main (매주 해시와 저장 파일 바이트) | 16개 실행 모두 같음: 3개 시나리오 60주 AI 켬/끔, 1957·1836 260주 AI 켬/끔(이상 시드 42), 2035 400주 AI 켬/끔 시드 42·777·1000 |
| 켠 상태 2035 400주 AI 켬, 시드 42·777·1000 | 끈 상태와 같음. **이 기간에 AI 나라에서 위기가 열리지 않아** 자연스러운 위기로는 효과를 보지 못했다 |
| `run_headless --assert` 2035 400주(켬), 1957 260주, 시드 1000 | 통과 |

같은 조건에서 달 섀클턴에만 자치권 확대를 준 비교(2035, 시드 42, AI 켬, 미국의 두 거점에 시험용 위기를 넣음):

| 거점(미국) | 전 | 끔: 본국 전체 | 켬: 그 거점만 |
|---|---|---|---|
| 달 섀클턴 | A 35, W 44 | A 70, W 31 | A 70, W 31 |
| 지구 저궤도 허브 | A 35, W 44 | **A 70, W 31** | **A 35, W 44** |

다른 나라 거점은 두 방식 모두 자치도가 그대로이고, 60주 뒤 8개 거점 모두 인구가 시작보다 늘었다. 원자료: `docs/m5c_regional_colony_law_r1/`.

처음에 빠른 테스트를 3묶음으로 장기 실행과 함께 돌리다 메모리 부족으로 2묶음이 중단되어, 중단된 파일부터 작은 묶음으로 다시 돌린 합계다.

## 4. 미검증과 통합

- 실제 Windows 화면·EXE, 1,000주 장기, M4-6·M5-B 후보와 합친 상태.
- 자연스럽게 26주 위기까지 간 긴 플레이에서의 지역 한정 결과. 위 비교는 위기를 시험용으로 넣은 것이다.
- `m5c/polity-foundation-r1`과 함께 합칠 때: 코드는 충돌 없이 합쳐지고 `docs/HANDOFF.md` 맨 위만 충돌한다(양쪽 문단을 모두 남기면 된다). 임시로 합친 상태에서 두 후보의 새 테스트와 M3 독립 테스트 103개가 통과했고, 그 브랜치의 정착지 화면에 "식민지 자치제(A=70) (이 지역에만 적용되는 예외)"가 표시됐다. 순서는 상관없지만 읽기 전용인 `polity-foundation-r1`을 먼저 권한다.

## 5. Windows 검수 절차 (PowerShell, 저장소 루트)

```powershell
git fetch origin m5c/regional-colony-law-r1
```

```powershell
git switch --detach origin/m5c/regional-colony-law-r1
```

```powershell
.venv\Scripts\python -m pytest tests/test_m5c_regional_colony_law.py tests/test_m3_integration.py tests/test_m35_regressions.py
```

```powershell
.venv\Scripts\python tools/m5c_regional_law_check.py --crisis --weeks 60
```

main과 비교(main 체크아웃이 `..\ets_main`에 있을 때):

```powershell
.venv\Scripts\python tools/m5c_regional_law_check.py --json here.json
```

```powershell
.venv\Scripts\python tools/m5c_regional_law_check.py --root ..\ets_main --json main.json
```

```powershell
.venv\Scripts\python tools/m5c_regional_law_check.py --compare here.json main.json
```

화면: `$env:ETS_M5C_REGIONAL_AUTONOMY="1"`로 `build/m2_app.py`를 실행해 정치·법률 → 식민지 독립 2축 · 해방의 상자 제목을 본다. 위기가 열린 저장이 있으면 한 거점에 답하고, 그 거점의 A만 바뀌는지 본다. 스위치를 지우고 실행하면 제목과 결과가 전과 같아야 한다.
