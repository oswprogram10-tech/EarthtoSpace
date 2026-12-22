# ETS-M5C-CORP-VISIBILITY-ID-LABEL-R1 보고서

PR #34 Windows 검수에서 나온 P2 두 건의 후속 수정이다. 기본 OFF 미리보기의 표시만 바뀐다.

- 기준: `origin/main` `29adaf4803ef5244317d39fbc503c9eebe136892`
- 브랜치: `m5c/corp-visibility-id-label-r1` (PR·main 병합·기본 ON·배포 없음)
- 게임 코드 변경 파일: `game/politics/polity_foundation.py` 하나. 저장·해시·경제·권리 코드는 건드리지 않았다.
- 상태: 자체 자동 테스트까지. **Windows 실기는 미검증**

## 1. 무엇이 바뀌었나

**미탐사 외국 거점의 관할국.** 정착지 쪽은 다른 나라의 미탐사 거점을 숨기는데, 기업 쪽의 "그 시설이 있는 곳을 다스리는 나라"는 그 거점까지 세어 나라 이름을 보여 주었다. 정착지 쪽의 기존 규칙(탐사했거나 우리나라가 다스리는 우주 거점만 공개)을 함수 하나로 빼서 두 쪽이 같이 쓴다. 숨긴 곳은 나라 이름 없이 "공개되지 않은 곳 N곳"으로 적는다. 탐사된 곳, 우리나라 거점, 지구는 전과 같다.

**겹치거나 음수인 기업 번호.** 두 기업이 모두 55번이면 제목이 둘 다 `기업 55번 [corp:55]`로 나와 올바른 참조처럼 보였다. 이제 제목은 "번호가 잘못된 기업 (목록 1번째)"이고 참조 표시가 없다. 영구 번호 칸은 "잘못된 참조 — 저장된 값 55: 다른 기업과 겹쳐 기업을 정할 수 없음"으로 적는다. 이런 번호를 거부하는 동작과 정상 기업의 표시는 그대로다.

"소유 시설 N곳"은 기업의 전체 시설 수이고 이번에 바꾸지 않았다. 따라서 숨긴 곳이 있으면 그 개수는 알 수 있지만 어느 나라, 어느 거점인지는 나오지 않는다.

## 2. 어떻게 확인했나

| 확인 | 결과 |
|---|---|
| 새 테스트 `tests/test_m5c_corp_visibility_label.py` | 6개 통과. 수정 전 main에서는 5개 실패(남은 1개는 배포 시나리오 표시가 그대로인지 보는 것) |
| 빠른 테스트 전체 2,552개 | 통과 2,452, 건너뜀 93, **실패 7** |
| main과 매주 공식 해시·의미 해시, 저장 바이트 비교 | 8개 실행 모두 같음(1836·1957·2035·M1, 60주, 시드 42, AI 켬/끔) |
| 미리보기 끔/켬 비교 `tools/m5c_polity_check.py` | 12개 통과(3개 시나리오 60주, 2035 400주 시드 42·777·1000, AI 켬/끔). 거점별 인구 유지 포함 |

실패 7개는 이 변경과 무관하다.

- 6개는 실제 화면 장치가 필요한 테스트로, PR #34 때 main에서도 똑같이 실패한 것과 같은 목록이다: `test_device_pixels` 2, `test_engine1_app` 1, `test_engine1_dated_app` 1, `test_m5d_giants_runtime` 1, `test_windows_closeout` 1.
- 1개는 시간 측정 테스트 `test_ai_m2.py::test_ai_tick_overhead`(평균 2.0ms 미만)이다. 이 컨테이너에서 번갈아 4번씩 재면 이 브랜치 2번, main 2번 실패한다(2.06~2.30ms). AI 코드는 바꾸지 않았다. Windows에서 확인이 필요하다.

배포 시나리오에는 기업이 소유한 시설이 없어, 관할국 확인은 시험용으로 소유자를 넣은 결과다.

## 3. Windows 검수 절차 (PowerShell, 저장소 루트)

```powershell
git fetch origin m5c/corp-visibility-id-label-r1
```

```powershell
git switch --detach origin/m5c/corp-visibility-id-label-r1
```

```powershell
.venv\Scripts\python -m pytest tests/test_m5c_corp_visibility_label.py tests/test_m5c_corp_owner_identity.py tests/test_m5c_polity_foundation.py tests/test_m5c_polity_ui.py
```

```powershell
.venv\Scripts\python tools/m5c_polity_check.py --weeks 60
```

화면: `$env:ETS_M5C_POLITY_FOUNDATION="1"`로 `build/m2_app.py`의 2035를 열면 기업 0번·1번이 `[corp:0]`·`[corp:1]`, 소유 시설 0곳으로 전과 같아야 한다. 스위치를 지우면 탭이 없어야 한다.
