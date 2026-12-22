# M5-D WINDOWS-CLOSEOUT-R2 보고서 — Windows에서 나온 HOLD 4건 수정

- 브랜치: `m5d/windows-closeout-r2`, 시작점 `c5deb15225d75ccb1ee40ac91c05b04f92c0eb68`(D 원본). B/C나 다른 후보는 넣지 않았다.
- 상태: **후보, HOLD 유지 — 실제 Windows 재검수(Codex) 대기.** 기본값은 그대로 꺼짐. main 병합·PR·배포·천체력 파일 커밋 없음.
- 원 보고: Codex, 통합 `a9d17f3`(기준 `ff7dbf94`), Windows 11 · AMD Radeon OpenGL 3.3 · DPR 1.25.

## 0. 어디서 확인했나 (섞어 읽지 말 것)

| 이름 | 환경 | 무엇을 말해 주나 |
|---|---|---|
| Linux | 개발 컨테이너, xvfb, 소프트웨어 GL(llvmpipe) | 우리 코드의 순서와 논리 |
| Wine | 같은 컨테이너의 Wine 9 + **Windows용** Python 3.12.10·PySide6 6.12.1·NumPy 2.2.6, 소프트웨어 GL | Windows용 바이너리의 동작에 가까운 예비 확인. 없는 시스템 함수 몇 개를 임시 DLL로 메웠다. **실제 Windows가 아니다** |
| 실제 Windows | Windows 11 · AMD | **이번에 실행하지 않음 = 미검증.** 5절 절차로 재검수 |

## 1. 창을 닫을 때 `QOffscreenSurface already deleted`

**원인.** GL 자원 해제에 쓰는 보조 표면을 Python이 소유했다. 프로그램이 끝날 때 PySide는 Python이 소유한 Qt 객체를 정해지지 않은 순서로 지운다. 표면이 창보다 먼저 지워지면, 뒤이어 창이 해제를 시도하다 이미 없는 표면을 만난다. 순서가 매번 달라 간헐적이었고, Qt 콜백 안의 예외라 종료 코드는 0이었다. 이때 GL 해제도 실제로 이뤄지지 않았다.

**수정** (`game/engine1/glcontext.py`). 예외를 잡아 숨기는 코드는 넣지 않았다.
1. 정상 종료: 이벤트 루프가 끝나는 신호(`aboutToQuit`)에서, 창·컨텍스트·표면이 모두 살아 있을 때 해제한다.
2. 그 신호가 없는 종료: 표면을 컨텍스트의 자식으로 만들었다. Qt가 컨텍스트와 함께 지우므로 먼저 사라질 수 없다.

**같은 결함이 거대행성 관측 화면에도 있었다**(`game/giants_view/view.py`, main에도 있는 코드). Linux에서 똑같은 예외를 재현해 같은 방식으로 고쳤고, 별도 커밋으로 나눴다.

**반복 종료 회귀.** `tools/check_app_exit.py`가 실제 `build/m2_app.py`를 2035 EU로 띄워 화면을 열고, 그려진 뒤 주 창을 닫는 일을 반복한다. 아래 중 하나라도 어긋나면 실패다.
- 종료 코드 0, 오류 출력에 예외·Qt 경고 없음
- GL 자원이 GL 호출로 정확히 1회 해제됨(건너뛰면 실패)
- 해제 시점이 이벤트 루프가 끝날 때임
- 표면이 Python 소유가 아님(운 좋게 예외가 안 난 실행도 잡는다)

| 확인 | 수정 전 | 수정 후 |
|---|---|---|
| Linux, 주 창 닫기 + 루프 없는 종료, 두 화면 | 8번 중 8번 실패(예외 5번, 나머지는 소유권) | 8번 모두 통과, 자동 시험에서 12번 더 통과 |
| Wine, 루프 없는 종료 | 8번 중 8번 실패(모두 소유권, **예외 자체는 재현 안 됨**) | 6번 모두 통과 |
| Wine, 실제 앱 주 창 닫기 | 1번 실행, 예외 없음 | 6번 모두 통과 |
| 실제 Windows | 간헐 재현(Codex) | **미검증** |

## 2. `check_device_pixels.py`의 `0xC0000409`

**원인.** GPU 해제가 아니라 창의 수명 문제였다. 도구에는 이벤트 루프가 없어서 `deleteLater()`가 실행되지 않았고, 창 5개가 `QApplication`보다 오래 살아남았다. 앱이 사라진 뒤 Qt가 그 창들을 정리하다 `QPixmap: Must construct a QGuiApplication before a QPixmap`을 남기고 스스로 중단했다. Wine에서 측정 5개가 모두 OK인 뒤 같은 코드 `c0000409`로 죽는 것을 재현했고, 창을 앱보다 먼저 지우면 사라졌다. 화면별로는 뷰포트나 지구본만 열어도 죽고, 상세 지도·거대행성·엔진 화면만 열면 죽지 않았다.

**수정.** 화면마다 측정 → GPU 자원 해제 → 창과 컨텍스트 삭제를 끝내고, 창이 하나도 없는 상태에서 앱을 닫는다. 단계 이름을 먼저 출력하므로 또 죽으면 마지막 `step:` 줄이 위치를 알려 준다. 픽셀 결과와 종료 결과는 따로 `OK/FAIL`로 나온다. **픽셀 판정 식, 크기 8가지, 렌더러 5종은 그대로다.** 자동 시험은 이제 종료 코드 0도 요구한다(전에는 보지 않았다).

뷰포트와 지구본에는 자체 해제 함수가 없어 `with the context`(컨텍스트와 함께 해제)로 표시한다.

| 확인 | 수정 전 | 수정 후 |
|---|---|---|
| Linux 125% | 픽셀 0/8, 종료 0(창 5개가 남는 것은 안 보였음) | 픽셀 0/8, 종료 0, 남은 창 없음 |
| Wine 125% | 픽셀 0/8, **종료 `c0000409`** | 픽셀 0/8, 종료 0 |
| 실제 Windows | `0xC0000409`(Codex) | **미검증** |

상세 지도는 저장소에 실제 장면이 없어 **시험용으로 만든 작은 합성 장면**이다. 이 검사는 실제 지형을 검수한 것이 아니다.

## 3. 좁은 창의 천왕성·해왕성 이름, 시작 창 크기

- 이름을 항상 표시의 오른쪽에 써서 가장자리에서 잘렸다(폭 560에서 천왕성 끝 570, 해왕성 끝 595. 해왕성은 폭 860에서도 넘침). 이제 넘칠 때만 왼쪽·위·아래 가운데 다른 이름과 표시를 가장 덜 가리는 곳으로 옮긴다. 들어가는 이름의 위치는 그대로다. Linux에서 실제 날짜 화면을 폭 560·860으로 그려 눈으로 확인했다.
- **별도 커밋:** 시작 창 1460×900이 125%의 작업 영역 1536×816을 넘는 문제(main과 공통). `build/m2_app.py`에서 창을 띄우기 전에 `game/ui/window_fit.py`가 크기를 맞춘다. 1460×900이 들어가는 화면에서는 아무것도 바꾸지 않는다. 1536×816에서 Linux·Wine 모두 내용 1460×784로 시작했고, Wine에서는 제목 표시줄을 포함한 높이가 808이었다. 제목 표시줄 높이는 32로 어림했으므로 실제 Windows에서 확인이 필요하다. 창 내용의 최소 높이가 777이라 작업 영역이 이보다 낮으면 여전히 넘친다.

## 4. 천체력 손상 파일 검사 2건 (`Errno 22`)

게임 코드가 아니라 시험 코드의 문제였다. Windows는 메모리에 매핑된 파일을 다시 쓰지 못하는데, 앞 단계의 커널이 아직 열려 있는 같은 이름의 파일을 덮어썼다. 단계마다 독립된 파일을 쓰게 했다. 손상 위치·난수·400회 반복·기대 결과는 그대로이고, 매번 그 회차의 손상 내용이 실제로 읽히는지 확인하는 줄을 더했다. 바꾸기 전후 400회의 판정이 하나도 다르지 않다(정상 읽기 157, `DafError` 243).

| 확인 | 수정 전 | 수정 후 |
|---|---|---|
| Wine `tests/test_sky_failclosed.py` | 같은 2건 실패(`OSError: [Errno 22]`), 60 통과 | 62 통과, 1 건너뜀(실제 커널 없음) |
| 실제 Windows | 2건 실패(Codex) | **미검증** |

## 5. Windows 재검수 절차 (Codex)

화면 배율 125%, 이 브랜치, 저장소 루트의 PowerShell에서.

1. 반복 종료. 80번 모두 `OK`, 끝줄 `80 of 80 runs ended cleanly`, 종료 코드 0. 간헐 결함이므로 횟수를 줄이지 않는다.

```powershell
.venv\Scripts\python tools\check_app_exit.py --runs 20 --json exit_r2.json; $LASTEXITCODE
```

2. 픽셀과 종료. 화면 다섯 줄이 `OK … dpr=1.25 … short 0/8`, `end:` 다섯 줄과 `application end`가 `OK`, 종료 코드 0. 세 번 되풀이한다. 죽으면 마지막 `step:` 줄을 적는다.

```powershell
.venv\Scripts\python tools\check_device_pixels.py; $LASTEXITCODE
```

3. 손상 파일과 새 시험. 실패 0. `test_repeated_endings…`와 `test_device_pixels.py`는 X 화면이 없어 Windows에서 건너뛰며, 1번과 2번이 그 자리를 대신한다.

```powershell
.venv\Scripts\python -m pytest tests/test_sky_failclosed.py tests/test_windows_closeout.py tests/test_window_fit.py -rs
```

4. 손으로: 게임을 켜 2035 유럽연합을 고른다. 시작 창의 아래쪽 끝과 제목 표시줄이 모두 작업 표시줄 위에 보여야 한다. F9를 누르고 창을 가장 좁게 줄여 천왕성·해왕성 이름이 온전한지 본다. 그 상태로 창의 X를 누르고 콘솔에 예외가 없는지 본다.

```powershell
$env:EARTHTOSPACE_ENGINE1="1"; $env:EARTHTOSPACE_SKY_KERNEL_DIR="C:\ets_kernels"; .venv\Scripts\python build\m2_app.py
```

5. 기존 통과 항목(SPICE·날짜 18, 도식 14, 커널 12, 픽셀 비교 30조합)은 `docs/m5d_dated_renderer_r1_report.md` 4절의 명령으로 다시 확인한다.

## 6. 회귀 결과 (모두 Linux)

- 전체 빠른 시험 156개 파일을 파일마다 새 프로세스로, 동시에 3개씩: 152개 통과, 4개 파일에서 1건씩 실패. 틱 10ms 제한 3건(`test_m1_suite`, `test_smoke_scenarios`, `test_build_m1_app`)과 예측 작업자 1건(`test_m4_5_forecast_pair`)으로 부하에 민감한 시험이며, 부하 없이 파일 단위로 다시 돌리면 10·3·2·51개 모두 통과했다.
- `tools/engine1_dated_capture.py`: 실제 날짜 18/18, 도식 14/14(배율 1.25). `check_device_pixels.py`: 100·125·150·175% 모두 픽셀 0/8, 정상 종료. `m5d_giants_gl_lifecycle.py` 통과.
- 일부러 되돌리기 3가지(표면을 다시 Python 소유로, 거대행성의 종료 시 해제 제거, 픽셀 도구의 창 삭제 제거)를 새 시험이 모두 잡았다.

## 7. 바뀐 파일

| 파일 | 내용 |
|---|---|
| `game/engine1/glcontext.py`, `game/giants_view/view.py` | 표면 수명, 종료 때 해제 순서 (각각 별도 커밋) |
| `game/engine1/widget.py` | 행성 이름 위치 |
| `game/ui/window_fit.py`(신규), `build/m2_app.py`(2줄) | 시작 창 크기 (별도 커밋) |
| `tools/check_app_exit.py`(신규), `tools/check_device_pixels.py` | 반복 종료 검사, 픽셀 도구의 정리 순서 |
| `tests/test_windows_closeout.py`, `tests/test_window_fit.py`(신규), `tests/test_device_pixels.py`, `tests/test_sky_failclosed.py` | 회귀 시험 |

## 8. 미검증과 남은 문제

- **실제 Windows 11 · AMD에서는 아무것도 다시 실행하지 않았다.** 네 항목 모두 5절 재검수가 필요하다.
- Wine은 소프트웨어 GL이라 AMD 드라이버 고유의 종료 문제는 알 수 없다. 2번이 또 죽으면 마지막 `step:` 줄이 단서다.
- 1번의 예외 자체는 Wine에서 나오지 않았다. 재현과 수정 확인은 Linux에서 했다.
- 상세 지도의 실제 지형, 설치본 패키징은 이번에도 검수하지 않았다.
