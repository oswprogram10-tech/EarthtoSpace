# M5-D S32 위성 화면 연결 R2 보고서 — 종료 시 파일 해제, 메모리 측정 수정

## 0. 요약
- 브랜치: `m5d/s32-satellites-runtime-r2`. R1(`d81e697`)에서 분기했다.
  - 최신 main(#51, #52 설치 프로그램)은 범위 밖이라 합치지 않았다.
  - 대신 시험 병합으로 충돌이 없는지 확인했다(4절).
- Windows R1 검수에서 HOLD 2건을 받았다. 둘 다 최소 수정으로 고쳤다.
  1. 실제 Qt 이벤트 루프가 끝날 때 위성 커널 5개가 열린 채(매핑) 남았다.
     - 이제 `exec()`가 돌아오기 전에 0개가 된다.
     - GL 자원 해제는 화면마다 정확히 1번이다.
  2. 캡처 도구의 Windows 메모리 측정이 64비트 핸들 형식 문제로 실패하고(WinError 6) 0 MiB로 기록됐다.
     - 이제 실제 값을 재거나, 실패하면 오류로 기록한다. 0으로 기록하지 않는다.
- 바뀌지 않은 것:
  - 계산, 경제, 저장, 명령
  - 기본값 꺼짐
  - 작은 천체 5개(명왕성·카론·베누·류구·아포피스) 제외
  - `build/m2_app.py`, `game/ui/main_window.py`(PR #52와 겹치는 파일)

## 1. 무엇이 바뀌었나

| 커밋 | 내용 |
|---|---|
| `705e55e` | 엔진 1.0 컨트롤러가 이벤트 루프가 끝나기 전에 스스로 정리 |
| `9773870` | 메모리 측정 도우미 `tools/proc_memory.py`, 캡처 도구 수정 |
| `daf6bbb` | 실제 게임 프로그램 종료 점검 도구 `tools/engine1_exit_check.py` |
| `0a306a3` | 리눅스 메모리에 익명 메모리와 파일 매핑 메모리 구분 추가 |

### 1.1 종료 시 정리 (HOLD 1)
- **원인**: `Engine1Controller.dispose()`(위성 파일을 닫는 코드)는 시험에서만 불렸다. 실제 프로그램에서는 아무도 부르지 않았다.
- **수정**: `game/engine1/controller.py` 안에서만 연결했다. 창과 시작 파일은 바꾸지 않았다.
  - 프로그램 종료 신호(`aboutToQuit`)에 연결했다. 이 신호는 `exec()` 안에서, 돌아오기 직전에 온다.
    - 창 닫기, 메뉴 종료, 오류 뒤 `QApplication.exit(코드)` 모두 해당한다.
  - 창이 실제로 닫힐 때도 정리한다.
    - "닫기 요청"에 이어 창이 숨겨진 경우만이다.
    - 창이 닫기를 거절하면 아무것도 정리하지 않는다.
- **동작 규칙**:
  - 몇 번을 불러도, 정리 도중에 다시 불려도 한 번만 정리한다.
  - 정리 단계 하나가 실패해도 다음 단계(위성 파일 닫기)는 실행한다. 실패는 `dispose_errors`에 남긴다.
  - 정리한 뒤에는 화면을 다시 열지 않는다.
- GL 자원은 지금처럼 화면이 해제하고, 정확히 1번이다(`GpuObjects.releases`).

### 1.2 메모리 측정 (HOLD 2)
- **원인**: ctypes에서 `GetCurrentProcess`의 반환형을 정하지 않았다.
  - 그래서 64비트 핸들이 32비트 정수로 잘렸다.
  - 그 결과 `GetProcessMemoryInfo`가 WinError 6으로 실패했는데, 결과를 확인하지 않아 0 MiB가 기록됐다.
- **수정**(`tools/proc_memory.py`):
  - Windows: 핸들은 `HANDLE`(64비트), 결과는 `BOOL`로 선언하고 실패를 확인한다. 실패하면 GetLastError 번호를 오류로 남긴다.
    - `K32GetProcessMemoryInfo`를 쓰고, 없으면 psapi를 쓴다.
    - 구조체는 Microsoft 문서 배치대로 72바이트다.
  - 리눅스: `/proc/self/status`의 VmRSS(현재)와 VmHWM(최대)를 쓴다.
    - 추가로 RssAnon(프로그램 자신의 메모리)과 RssFile(매핑된 파일 페이지)도 기록한다.
- 캡처 도구는 `memory_start`/`memory_end`를 기록한다. 측정 오류가 있으면 `memory_measured` 검사가 실패한다.

## 2. 어떻게 확인했나

### 2.1 실제 이벤트 루프 시험 (`tests/test_engine1_exit.py`, 10개)
- 시나리오마다 별도 프로세스에서 진짜 `QApplication.exec()`를 돌린다.
  - 컨트롤러를 게임과 같은 방법으로 설치하고, 메뉴 항목으로 화면을 연다.
  - 합성 SPK 파일 5개를 게임의 `SpkFile`로 실제 매핑한다. 진짜 커널이 아니라 시험용 가짜 파일이다.
- 시나리오: 창 닫기, 종료, 오류 후 코드 3, 닫기 거절 후 종료, 재진입, 화면 해제 실패, 두 번 열기, 열지 않음, 위성 꺼짐, 엔진 꺼짐.
- 결과:

| 실행 | 결과 |
|---|---|
| 수정 후, offscreen | 10/10 통과 |
| 수정 후, Xvfb 실제 GL(`ETS_TEST_REQUIRE_GL=1`) | 10/10 통과 |
| R1 컨트롤러로 되돌린 상태 | 9/10 실패(`exec()` 반환 뒤에도 매핑 5개). 통과 1개는 엔진 꺼짐 시나리오 |

- 수정 후 확인된 값:
  - 종료 신호 시점과 `exec()` 반환 뒤 모두 매핑 0, 파일 이름 변경 가능.
  - GL 해제는 화면마다 1번이다. 두 번 열면 [1, 1]. 화면 해제 실패 시나리오에서도 GL 자체 안전장치로 1번이다.
  - 위성 파일 닫기는 1번이다. 재진입 시나리오에서 `dispose`를 여러 번 불러도 1번이다.
  - 닫기를 거절하면 매핑 5개가 그대로 남고 창도 보인다. 이후 실제 종료 때 0이 된다.

### 2.2 실제 게임 프로그램 (`tools/engine1_exit_check.py`, 리눅스 Xvfb, 실제 공식 커널)
- 공식 커널 5개(합계 4,234,472,448 B)는 클라우드 임시 폴더에만 두었고, 끝난 뒤 삭제했다.

| 종료 방식 | 화면 열린 동안 | 종료 신호 시점 | `exec()` 반환 뒤 | 이름 변경 | GL 해제 | 종료 코드 |
|---|---|---|---|---|---|---|
| 창 닫기 | 5 | 0 | 0 | 5개 모두 성공 | 1 | 0 |
| 종료(quit) | 5 | 0 | 0 | 5개 모두 성공 | 1 | 0 |
| 오류 후 exit(3) | 5 | 0 | 0 | 5개 모두 성공 | 1 | 3 |
| 위성 꺼짐, 창 닫기 | 없음 | 없음 | 없음 | — | 1 | 0 |

- 화면 열기 시간(위성 켜짐): 6.2~6.4초(리눅스).

### 2.3 이전 증거 다시 확인 (같은 실제 파일)
- **실제 커널 시험** `test_engine1_satellites_kernels.py` + `test_sky_ext_cspice.py`: 18 통과.
  - 위치·자전 계산은 바뀌지 않았다.
- **캡처 도구**: 켜짐·꺼짐 모두 검사 통과, `memory_measured` 통과.
  - 리눅스 최대 RSS는 켜짐 844 MiB, 꺼짐 619 MiB(R1 기록은 634/620).
  - 차이는 매핑된 파일 페이지다. 프로그램 자신의 메모리(RssAnon)는 켜짐 259 MiB, 꺼짐 286 MiB로 늘지 않았다.
  - 파일 페이지(RssFile)는 522 / 308 MiB이고, 디스크 캐시 상태에 따라 달라진다.
  - 기준값은 사용자가 Windows에서 독립 측정한 OFF 560.99 / ON 573.13 MiB로 본다.
- **실제 게임 흐름** `engine1_dated_capture.py`(저장·불러오기·주 진행·상태 해시 포함):
  - 켜짐 18/18(천체 29개), 꺼짐 18/18(천체 10개).
- **기존 엔진 1.0·거대행성 화면 시험**: 188 통과, 3 건너뜀. 메모리 도우미 시험 7 통과.

## 3. 남은 문제 (이번에 고치지 않음)
1. **기본 DE440 파일 매핑 4개**(de440.bsp, moon_pa_de440_200625.bpc)는 프로세스가 끝날 때까지 남는다.
   - 위성 이전, 날짜 하늘 R1부터 있던 동작이다. 공용 기본 천체력이라 이번 범위에서 바꾸지 않았다.
   - 프로세스가 끝난 뒤에는 이름 변경이 된다(Windows 검수 PASS).
2. **`QApplication.exit(코드)`로 끝나면 창이 열린 채라 Python이 종료 중 중단(코드 134)된다**.
   - 원인은 게임 시뮬레이션 스레드다("QThread: Destroyed while thread is still running").
   - 엔진 1.0을 끈 상태에서도 똑같이 재현했다. 메인 창(`main_window.py`)의 기존 동작이다.
   - 정상 종료(창 닫기, 메뉴 종료)에서는 생기지 않는다. 점검 도구는 이 경우 창을 닫아 측정을 마친다.
   - 별도 항목으로 다룰지 결정이 필요하다.
3. **성능 주의**(재설계는 하지 않음): 위성 켜짐 첫 열기가 Windows에서 9.5초였다.
   - 다른 작업과 동시에 실행하면 8.7~97초였다(사용자 측정).
   - 리눅스에서는 6.2~6.8초였다. RC에서 켜기 전에 배경 검사 등을 결정해야 한다.
4. **Windows 재검수 필요**: 이번 수정은 리눅스에서만 실행했다(Windows 미검증).

## 4. 최신 main과의 관계
- 기준 R1 `d81e697`. 최신 main은 `40de571`(PR #52 병합)이다.
- R2 머리를 시험 병합으로 확인했고, 브랜치에는 넣지 않았다.

| 병합 대상 | 충돌 | 집중 시험 | 실제 프로그램 종료 점검 |
|---|---|---|---|
| origin/main `40de571` | 없음 | 99 통과 | 창 닫기·종료 모두 통과 |
| PR #52 머리 `6c244f7` | 없음 | 99 통과 | — |

## 5. Windows 재검수 (PowerShell, 저장소 루트, 로컬 파일은 D:만)

```powershell
.venv\Scripts\python -m pytest tests/test_engine1_exit.py tests/test_proc_memory_tool.py
.venv\Scripts\python tools\engine1_exit_check.py --kernels D:\ets_kernels\base --satellites D:\ets_kernels\sat --end close --out D:\ets_tmp\exit_close
.venv\Scripts\python tools\engine1_exit_check.py --kernels D:\ets_kernels\base --satellites D:\ets_kernels\sat --end quit --out D:\ets_tmp\exit_quit
.venv\Scripts\python tools\engine1_exit_check.py --kernels D:\ets_kernels\base --satellites D:\ets_kernels\sat --end error --out D:\ets_tmp\exit_error
.venv\Scripts\python tools\engine1_satellites_capture.py --kernels D:\ets_kernels\base --satellites D:\ets_kernels\sat --out D:\ets_tmp\sat_on
.venv\Scripts\python tools\engine1_satellites_capture.py --kernels D:\ets_kernels\base --off --out D:\ets_tmp\sat_off
```

- Windows에는 `/proc/self/maps`가 없다. 그래서 종료 점검은 `exec()` 반환 직후 위성 파일 5개의 이름을 바꿔 봐서 확인한다(`rename_after_return`이 모두 "ok"여야 함).
- 캡처 결과의 `memory_start`/`memory_end`에는 숫자가 있어야 하고, `error`가 있으면 실패다.

## 6. R3 — 시험 코드 1건 수정 (브랜치 `m5d/s32-satellites-runtime-r3`, R2 `7c60cf8`에서 분기)
- **Windows 독립 검수 결과(R2)**: 제품은 GO, 시험 1건만 HOLD였다.
  - 창 닫기·앱 종료 모두 매핑 5→0이었다.
  - GL 해제 1회, 파일 이름 변경 15/15, 메모리 553.45/573.67 MiB였다.
- **원인**: `test_dispose_is_idempotent_and_reentrant`가 명시적 정리 직후 상태를 `{"spk_open": 0, "proc_maps": 0}`과 비교했다.
  - `proc_maps`는 리눅스 `/proc/self/maps`에서만 셀 수 있고, Windows에서는 -1(지원 안 함)로 나온다.
  - 그래서 실제로는 매핑이 없는데도 Windows에서 실패했다(34 통과, 1 실패).
- **수정**(`tests/test_engine1_exit.py`만): 같은 파일의 다른 검사가 이미 쓰던 OS 구분 규칙을 `released()` 하나로 묶어 이 시험에도 적용했다.
  - 규칙: 열린 SpkFile 0개이고, `proc_maps`가 리눅스에서는 0, 그 밖에서는 -1이어야 한다.
  - 나머지 단언은 그대로 유지했다: 위성 자료 닫기 1회, 정리 오류 없음, 화면 닫힘 1회, 정리 뒤 다시 열기 거부, 화면마다 GPU 해제 1회.
  - 두 플랫폼 응답 모두에 대해 규칙을 확인하는 시험 2개를 추가했다.
- **확인**:
  - 리눅스 offscreen 12/12, Xvfb 실제 GL(`ETS_TEST_REQUIRE_GL=1`) 12/12.
  - Windows 형태 자료(`proc_maps` -1)를 넣으면 R2 규칙은 실패하고 새 규칙은 통과한다.
  - 제품 트리는 R2와 같다: `game`, `build`, `tools`, `data`, `assets`의 git 트리 해시 일치.
  - 최신 main `8ad8860`(PR #53)과 시험 병합: 충돌 없음, 해당 시험 19 통과.
- **바꾸지 않은 것**: 제품 코드, 기본 꺼짐, 새 자료·권리, 첫 진입 시간(Windows 8.35~10.45초, 혼잡 시 48초 — 별도 성능 과제).
- **Windows 재확인**: `.venv\Scripts\python -m pytest tests/test_engine1_exit.py`만 다시 돌리면 된다.
