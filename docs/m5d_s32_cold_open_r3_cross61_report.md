# M5-D S32 첫 열기 R3 + 공용 종료 수정 통합 후보 (ETS-S32-COLD-R3-CROSS61)

2026-12-23 · 브랜치 `m5d/s32-cold-open-r3-cross61` · PR·main 병합·RC·기본 ON 없음

## 1. 무엇을 합쳤나

세 단계를 커밋으로 나눴다. 이전 후보 `m5d/s32-cold-open-r3-cross60`(`6cf33356b024fb76459a09a1cee0fd05aa0d4253`)은 그대로 남아 있다.

1. `6cf33356` + main #61 `7276e87b7f4510571c8c63cdce614471c1845aeb` 일반 병합
2. 공용 종료 수정 `m5/close-lifecycle-r1` 일반 병합 (내용은 `docs/m5_close_lifecycle_r1_report.md`)
3. 엔진 1.0 켬 + 파일 검사 도중 종료를 실제 게임 창으로 보는 시험 추가

겹친 파일은 `.github/workflows/ci.yml`과 `docs/HANDOFF.md`뿐이고 양쪽 내용을 모두 살렸다. **엔진 1.0 제품 코드는 `6cf33356`과 바이트까지 같다.** 새 규칙·자료·내려받기·기본값 변경은 없다.

## 2. 두 종료 처리가 함께 도는 순서

프로그램 종료 신호가 오면 게임 창이 시뮬레이션 스레드를 끝내고, 이어서 엔진 1.0이 파일 검사를 취소하고 연 파일을 닫는다. 엔진 1.0의 공동 마감 10초와 기록 방식은 R3 그대로다. X로 닫으면 닫기 처리에서 먼저 정리되고 종료 신호 때는 할 일이 없다.

## 3. 확인 (Linux)

- **새 시험 9개** (`tests/test_engine1_cold_open.py`, 합계 90개, 기존 81개는 고치지 않음): 실제 게임 창에서 {X 닫기, 숨은 종료, 코드 3} × {검사 중, 마지막 읽기가 0.8초 더 걸림, 이미 취소함}. 모두 정한 종료 코드로 끝나고, 연 것과 닫은 것이 1대 1이고, 남은 스레드가 없다. 파일 검사는 **합성 대역**이라 천체력 파일을 읽지 않는다. 게임 창 코드를 고치기 전으로 되돌리면 이 중 6개(숨은 종료·코드 3)가 실패한다.
- **실제 게임 종료 점검** (`tools/engine1_exit_check.py`, 실제 GL 창, 공식 크기의 **합성** 위성 파일): 연 뒤 닫기·숨은 종료·오류 종료 3가지, 검사 도중 닫기·종료·숨은 종료·오류 종료 4가지, 모두 통과. 종료 뒤 위성 파일 매핑 0, GPU 정리 정확히 한 번.
- **실제 GL 창 시험:** 기존 종료 시험·첫 열기 시험·공용 종료 시험 123개 통과(기존 시험은 고치지 않음).
- **전체 빠른 시험:** 4,967 통과, 109 건너뜀, 4 실패. 4건은 시험을 함께 돌린 부하에 민감한 시험이고 단독 실행에서 모두 통과했다: 예측 도우미 응답, M1 벤치마크, 2035 156주, M1 앱. 그 뒤로는 시험 보고 줄의 글자 형식과 문서만 바뀌었다.
- **CI 8/8** (커밋 `ca7a1844`): 공용 종료 시험 21개와 첫 열기 시험 90개가 Linux·Windows 양쪽에서 실제로 돌아 통과했다. 기준 상태 해시는 양쪽 모두 main과 같다. Windows CI는 화면 없는 방식이다.

## 4. 남은 것

1. **독립 Windows 원본 검수 미검증**(공식 위성 파일·실제 GPU). `6cf33356`의 Windows 결과(249 + WGL 12 + 실제 19/19)는 이 새 커밋의 결과가 아니다.
2. **실제 앞쪽 창(foreground) 확인은 NOT_RUN이다.** 제품 전체 GO가 아니다.
3. 하던 일이나 디스크 읽기가 끝나지 않으면 프로세스가 남아 기다린다(강제 종료 없음).

## 5. Windows에서 확인하는 방법 (D: 드라이브만 사용)

```powershell
git worktree add D:\ets_tmp\cross61 origin/m5d/s32-cold-open-r3-cross61
```

아래는 그 폴더에서 기존 `.venv`의 파이썬으로 실행한다.

```powershell
python -m pytest tests/test_app_shutdown.py tests/test_engine1_cold_open.py tests/test_engine1_exit.py -v -p no:cacheprovider --basetemp D:\ets_tmp\c61_t
```

공식 위성 파일로 숨은 종료를 연 뒤, 그리고 검사 도중에 각각 본다. 둘 다 종료 코드가 0이어야 한다.

```powershell
python tools\engine1_exit_check.py --kernels D:\ets_kernels\base --satellites D:\ets_kernels\sat --end quit_hidden --out D:\ets_tmp\c61_q; "exit $LASTEXITCODE"
```

```powershell
python tools\engine1_exit_check.py --kernels D:\ets_kernels\base --satellites D:\ets_kernels\sat --during-check --end quit_hidden --out D:\ets_tmp\c61_dq; "exit $LASTEXITCODE"
```

`--end`에 `close`, `quit`, `error`도 같은 방법으로 넣는다(`error`는 프로그램 종료 코드 3을 도구가 확인하고 도구 자체는 0으로 끝난다). 앞쪽 창 확인은 사람이 F9로 화면을 연 뒤, 그리고 검사 중에 X로 닫아 본다.
