# M5-D Engine 1.0 "자전 표시" 켠 채 탐색 다시 열기 예외 수정 보고서

- 브랜치: `m5d/engine1-spin-reopen-init-fix` (main `ea4b917` 위, P1 Pluto/Charon 작업과 무관한 별도 기술 브랜치)
- 범위: `game/engine1/widget.py`의 버튼 초기화 순서만. main 병합·PR·배포 없음. 기본 꺼짐·권리·자전 수치·저장 무변경.

## 1. 무엇이 문제였나

독립 Windows 검수(P1 native)에서 발견, #76부터 있던 결함이다.

1. 탐색을 열고 천체 화면에서 "자전 표시"를 켠다(`session.show_spin = True`).
2. 탐색을 닫는다. 세션(카메라·자산·`show_spin`)은 다음 열기를 위해 남는다.
3. 탐색을 다시 연다. 새 `Engine1Page`의 `_make_bar()`가 자전 버튼의 `toggled` 신호를 `_set_spin`에 **먼저 연결하고**,
   그다음 `setChecked(session.show_spin)`로 켬 상태를 되살렸다. 그 순간 `_set_spin`이 실행되어 `self.gl.update()`를
   불렀는데 `self.gl`(GL 화면)은 `_make_bar()` 뒤에야 만들어진다:
   `widget.py:372 AttributeError: 'Engine1Page' object has no attribute 'gl'`.
   Qt 슬롯 안의 예외라 생성자가 아니라 `sys.excepthook`으로 간다(콘솔 traceback, 패키지판에서는 앱 예외 처리기).

## 2. 무엇을 바꿨나

- `_make_bar()`의 버튼 도우미가 `checked=` 초기값을 받아 **신호를 연결하기 전에** `setChecked`를 한다.
  자전 버튼은 `checked=bool(self.session.show_spin)`으로 만든다. 이후 사용자가 누르면 전과 똑같이 `_set_spin`이 돈다.
- 그 밖의 버튼(날짜 정보 등)은 기본값 `checked=False`라 동작이 같다. 자전 계산·그리기(`frame.py`), 세션, 컨트롤러,
  저장, 시뮬레이션은 건드리지 않았다. 바뀐 게임 코드: `widget.py` 6줄 추가·3줄 삭제.
- CI: 새 시험 `tests/test_engine1_spin_reopen.py`를 `ci.yml`의 Linux UI 목록과 Windows 단계에 추가.

## 3. 어떻게 확인했나

| 확인 | main `ea4b917` | 수정 후 |
|---|---|---|
| 새 시험 5개(슬롯 예외를 모두 기록해 하나라도 있으면 실패) | 4 실패(모두 위 AttributeError) / 1 통과(기본 꺼짐) | 5 통과 |
| 실제 GL(xvfb + Mesa, 실제 QOpenGLWidget 그림): 열기→지구→자전 켬→닫기 ×3 | 슬롯 예외 2건(2·3번째 열기) | 0건 |
| 같은 실행: 켬 상태 유지, 자전 안내선 수 | 켬 유지, 안내선 11 | 켬 유지, 안내선 11(같음) |

- 새 시험이 보는 것: 다시 열기 뒤 페이지가 열리고 `gl`이 있음, 버튼이 켬 그대로, 이후 끄고 켜면 세션이 따라감,
  닫고 열기 1·3회 반복(켬·끔 번갈아), 컨트롤러 없이 페이지만 만들 때도 같음, 새 세션은 여전히 꺼짐.
- 관련 기존 시험(`test_engine1_app`, `test_engine1_dated`, `test_engine1_satellites`, `test_sky_date_panel_sync` + 새 파일):
  64 통과, 1 건너뜀. 워크플로를 고정하는 시험 3개 파일 통과.
- 빠른 전체 시험: 결과는 아래 4절.

## 4. 빠른 전체 시험

파일별로 따로 실행(291개, `-m "not slow"`, offscreen): **6,887 통과, 0 실패, 142 건너뜀, 18 제외**, 0이 아닌 종료 코드 0개.
기존 시험은 하나도 고치지 않았다(기대값 변경 0).

## 5. 남은 문제

- Windows 실제 WGL·설치본 EXE에서의 다시 열기 확인은 **미검증**(여기서는 Linux xvfb + Mesa 실제 GL과 offscreen).
- P1 Pluto/Charon R2 브랜치와 섞지 않았다. 두 브랜치 모두 `widget.py`를 건드리므로 나중에 둘 다 받아들일 때는 합치기
  확인이 필요하다(겹치는 줄은 없다: 이 수정은 `_make_bar`, P1 R2는 `_show_time`/패널 쪽).
