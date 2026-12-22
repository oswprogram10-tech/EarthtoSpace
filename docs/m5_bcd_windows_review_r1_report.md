# ETS-M5-BCD-WINDOWS-REVIEW-R1 — M5-B·C·D Windows 실기 검수용 통합 후보

작성일: 2026-12-22. 브랜치 `integration/m5-bcd-windows-review-r1`.
상태: **HOLD — Codex의 Windows 실기 검수 대기.** main 병합, PR, 기본 켜기, 배포는 하지 않았다.
이 문서의 "통과"는 모두 **Linux 클라우드(가상 화면 xvfb, 소프트웨어 GL llvmpipe)** 결과다. Windows에서 통과한 항목은 아직 하나도 없다.

## 1. 무엇을 묶었나

| 구분 | SHA |
|---|---|
| 기준 main | `ff7dbf9464f88dfce098ac5887a46d51f6eefcc0` |
| B 아르카디아 보급 탭 | `fb5132c8c5b75fcb92a186dac0778cb872673f07` |
| C 기업·연방·노동권 탭 | `7169e950554b92424edf13e8bb95e3894ec30ba2` |
| D 날짜 태양계 렌더러 + DPI 보정 | `c5deb15225d75ccb1ee40ac91c05b04f92c0eb68` |
| 세 병합이 끝난 코드 | `7d2d05570c3f35d42270a80910c3b5e5e438d77f` |

최종 후보 SHA는 이 문서와 검수 도구를 더한 브랜치 끝 커밋이다. `git log -1 --format=%H`로 확인한다. 위 코드 커밋과 끝 커밋 사이에 `game/`, `build/`, `data/`, `assets/` 변경은 없다.

- 충돌 두 곳만 손으로 풀었고 모두 "양쪽 다 남김"이다: `docs/HANDOFF.md` 머리글, `game/core/state_diff.py`의 import 한 줄. D는 충돌이 없었다.
- 세 입력이 바꾼 파일은 `HANDOFF.md`와 `state_diff.py`만 빼고 입력 커밋과 바이트까지 같다. 입력 밖 파일의 변경은 0개다.
- `state_diff.py`에 `arcadia`(B)와 `polity`(C)의 칸과 생성 줄이 모두 있다. 2035 실제 창에서 한 자료에 둘 다 들어오는 것도 확인했다.
- 넣지 않은 것(조상 커밋이 아님을 확인): 전력 규칙 수정 `claude/laughing-gauss-9e1bhj`, 지역 자치 `m5c/regional-colony-law-r1`, C의 후속 `0fb0d55`(v4.4 사본), M4-6 후보 전부.
- `m5d/engine-foundation-r1`과 `m5d/dated-sky-r1`은 D 안에 이미 있어 따로 합치지 않았다.
- 이 통합에서 더한 것은 검수 도구 두 개(`tools/m5_bcd_review_smoke.py`, `tools/m5_bcd_review_parity.py`)와 문서뿐이다. 게임은 이 도구를 읽지 않는다.

켜는 스위치는 셋이고 모두 **기본 꺼짐**이다.

| 기능 | 환경 변수 |
|---|---|
| B | `ETS_M5B_ARCADIA_FLOW=1` |
| C | `ETS_M5C_POLITY_FOUNDATION=1` |
| D | `EARTHTOSPACE_ENGINE1=1`, 실제 날짜는 `EARTHTOSPACE_SKY_KERNEL_DIR`(천체력 폴더)도 필요 |

D의 DPI 보정(전략 뷰포트·상세 지도·거대행성 화면의 그리는 크기)만은 스위치와 무관하게 적용된다. 화면 크기 계산이며 게임 결과와 저장에는 닿지 않는다.

## 2. 어떻게 확인했나 (모두 Linux)

### 2.1 main과의 대조

각 경우를 main, 후보(세 스위치 OFF), 후보(세 스위치 ON)에서 따로 돌렸다. 비교한 것: 매주 입력 명령 기록, 매주 상태 해시, 저장 파일 바이트(0주·중간·끝), 중간 저장을 다시 열어 끝까지 간 해시.

| 시나리오 | 주 | 시드 | 입력 | main = OFF = ON |
|---|---|---|---|---|
| 1836 | 260 | 42·777·1000 | AI 켬 / 끔 / 플레이어 | 9/9 |
| 1957 | 260 | 42·777·1000 | AI 켬 / 끔 / 플레이어 | 9/9 |
| 2035 | 400 | 42·777·1000 | AI 켬 / 끔 / 플레이어 | 9/9 |
| 2035 | 1,000 | 42·777·1000 | AI 켬 / 끔 | 6/6 |

- "플레이어"는 다른 나라는 AI, 0번 국가는 정해진 명령(4주마다 건설 등, 13주마다 세율)을 넣은 경우다.
- OFF에서는 B·C 자료가 한 번도 만들어지지 않았고, ON에서는 매주 만들어졌으며 오류가 0건이었다(B는 2035에서만).
- 거점별 인구: 2035에서 시작 때 주민이 있던 우주 거점은 400주에 모두 시작의 1.63배 이상, 1,000주에 2.51배 이상이다. 줄어든 거점은 없다.

### 2.2 실제 창 (xvfb, `QT_SCALE_FACTOR=1.25`)

| 확인 | 결과 |
|---|---|
| 2035 세 기능 함께 ON: 화면 전환 5회, 3주 진행, 저장, 8주 진행, 불러오기, 다시 8주 | 통과. 끊김 없는 진행과 같고, 같은 저장을 창·스위치 없이 진행한 결과와도 같음 |
| 1957·1836 세 기능 함께 ON | 통과 |
| 천체력 없이(도식) 세 시나리오 | 통과 |
| 세 시나리오 OFF: 탭·메뉴·자료 없음 | 통과 |
| 기존 도구: B `m5b_arcadia_ui_smoke`, C `m5c_polity_check`, D `engine1_dated_capture`(천체력 있음/없음), `check_device_pixels` | 모두 통과 |

### 2.3 테스트

빠른 시험 전체(`-m "not slow"`, 158파일 2,479개)를 파일마다 새 프로세스로, 동시에 3개까지 돌렸다. 한 번에 깨끗하게 끝난 실행은 아니다.

| 항목 | 결과 |
|---|---|
| 첫 실행 | 2,398 통과, 77 건너뜀, 4 실패 |
| 실패 4건을 다시 돌린 결과 | 4건 모두 통과. **미해결 실패 0** |
| 관련 시험(B·C·D의 새 시험 파일) | 위에 포함, 모두 통과 |
| 느린 시험(`-m slow`) 11개 | 10 통과, 1 건너뜀(승인 ZIP 필요). 1,000주 3건은 동시 실행 중 시간 제한으로 실패한 뒤 단독 재실행에서 통과 |
| 화면이 없어 건너뛴 GL 시험 6파일을 xvfb에서 추가 실행 | 47 통과, 2 건너뜀, **1 실패(main에서도 똑같이 실패)** |

- 처음 실패한 4건: 주당 계산 시간 10ms 제한 2건(`test_build_m1_app`, `test_smoke_scenarios`)과 예측 작업자 시험 `test_a_stale_answer_is_never_used`는 다른 실행의 부하 때문으로 보이며 단독으로는 통과한다. `test_build_m1_app`은 부하 중 main에서도 실패했다. `test_lsk_constants_match_kernel`은 시험 전용 파일 `naif0012.tls`가 없어서였고, 넣은 뒤 통과했다.
- `test_m4_5_relief_pilot.py`(101개)는 25분 제한에 걸려 멈췄다. 앞의 49개는 그 실행에서 통과했고, 나머지 52개는 네 묶음으로 나눠 다시 돌려 모두 통과했다.
- 건너뛴 77개는 대부분 승인 ZIP, 로컬 지형 자료, 실제 화면이 없어서다. 이 가운데 천체력 독립 비교 4개는 `spiceypy`를 임시로 넣어 따로 통과시켰다.
- GL 실패 1건은 `test_earth_mesh.py::test_depth_pass_preserves_display_water_and_reuses_visible_ids`다. 소프트웨어 GL에서 main과 후보가 똑같이 실패하므로 이 통합이 만든 것이 아니다. 실제 GPU에서의 결과를 Windows에서 확인해야 한다.
- 조합별 최종 해시: `docs/m5_bcd_windows_review_r1/parity_linux.json`.

## 3. Windows 재현 절차 (Codex 차례)

PowerShell 기준. 먼저 **화면 배율을 125%로** 둔다. Windows에서 나온 해시는 이 문서의 Linux 해시와 다를 수 있다(운영체제 차이는 기존 미해결 항목 A0). 반드시 **Windows의 main과 Windows의 후보**를 비교한다.

### 3.0 준비

검수 폴더에는 전용 `.venv`를 만든다. 기존 폴더의 `.venv`를 쓰면 `build\m2_app.py`가 **기존 폴더의 코드**를 읽을 수 있다.

```powershell
git fetch origin integration/m5-bcd-windows-review-r1
```
```powershell
git worktree add --detach ..\ets-bcd origin/integration/m5-bcd-windows-review-r1
```
```powershell
git worktree add --detach ..\ets-main ff7dbf9464f88dfce098ac5887a46d51f6eefcc0
```
```powershell
cd ..\ets-bcd; python -m venv .venv; .venv\Scripts\python -m pip install -e ".[dev]"
```
```powershell
.venv\Scripts\python -c "import game; print(game.__file__)"
```

마지막 줄이 `ets-bcd` 아래 경로여야 한다. 아래 명령은 모두 `ets-bcd` 폴더에서 돌린다.

천체력 파일 4개(`de440.bsp`, `pck00011.tpc`, `moon_pa_de440_200625.bpc`, `moon_de440_250416.tf`)는 저장소 **밖** `C:\ets_kernels`에 둔다. 주소·크기·SHA-256은 `assets/sky/kernel_manifest.json`에 있다. 게임에는 이 4개면 된다. 빠른 시험까지 돌리려면 같은 폴더에 `naif0012.tls`도 넣는다(없으면 `test_lsk_constants_match_kernel` 1건이 실패한다). `assets\` 아래에 두면 Git에서는 빠지지만 설치본에는 `assets` 폴더째 들어가므로 두지 않는다.

### 3.1 자동 점검

모두 종료 코드 0이어야 한다. `--out`은 저장소 밖 폴더로 준다.

```powershell
.venv\Scripts\python tools\m5_bcd_review_parity.py --main ..\ets-main
```
```powershell
.venv\Scripts\python tools\m5_bcd_review_parity.py --main ..\ets-main --scenario 2035 --weeks 400 --seeds 42 777 1000
```
```powershell
foreach ($y in "2035","1957","1836") { .venv\Scripts\python tools\m5_bcd_review_smoke.py --out C:\ets_bcd\$y-dated --kernels C:\ets_kernels --scenario $y; "exit $LASTEXITCODE" }
```
```powershell
foreach ($y in "2035","1957","1836") { .venv\Scripts\python tools\m5_bcd_review_smoke.py --out C:\ets_bcd\$y-schematic --no-kernels --scenario $y; "exit $LASTEXITCODE" }
```
```powershell
foreach ($y in "2035","1957","1836") { .venv\Scripts\python tools\m5_bcd_review_smoke.py --out C:\ets_bcd\$y-off --off --scenario $y; "exit $LASTEXITCODE" }
```
```powershell
.venv\Scripts\python tools\engine1_dated_capture.py --out C:\ets_bcd\d-with --kernels C:\ets_kernels
```
```powershell
.venv\Scripts\python tools\engine1_dated_capture.py --out C:\ets_bcd\d-without --no-kernels
```
```powershell
.venv\Scripts\python tools\check_device_pixels.py
```
```powershell
.venv\Scripts\python tools\m5b_arcadia_ui_smoke.py --out C:\ets_bcd\b-on
```
```powershell
$env:EARTHTOSPACE_SKY_KERNEL_DIR="C:\ets_kernels"; .venv\Scripts\python -m pytest -m "not slow" -rs; Remove-Item Env:EARTHTOSPACE_SKY_KERNEL_DIR
```

125% 확인: 실제 배율이 125%이면 `--scale`을 붙이지 않는다. 결과의 `dpr`이 **1.25**여야 한다. 1.0이면 125% 검수를 한 것이 아니다. 테스트에서 건너뛴 항목은 통과로 세지 않고 이유와 함께 적는다.

### 3.2 손으로 확인

A. 끈 상태(기본). 세 시나리오를 열어 "화성 보급(시험)" 탭, "기업·연방·노동권" 탭, "엔진 1.0 탐색(시험)" 메뉴가 **없고** F9에 반응이 없는지 본다.

```powershell
Remove-Item Env:ETS_M5B_ARCADIA_FLOW,Env:ETS_M5C_POLITY_FOUNDATION,Env:EARTHTOSPACE_ENGINE1,Env:EARTHTOSPACE_SKY_KERNEL_DIR -ErrorAction SilentlyContinue; .venv\Scripts\python build\m2_app.py
```

B. 세 기능을 함께 켠 상태, **천체력 있음 = 실제 날짜 화면**.

```powershell
$env:ETS_M5B_ARCADIA_FLOW="1"; $env:ETS_M5C_POLITY_FOUNDATION="1"; $env:EARTHTOSPACE_ENGINE1="1"; $env:EARTHTOSPACE_SKY_KERNEL_DIR="C:\ets_kernels"; .venv\Scripts\python build\m2_app.py
```

| 시나리오 | F9 직후 날짜 줄 | 3주 뒤 | 52주 뒤(HUD가 새해 W01) |
|---|---|---|---|
| 2035 | `하늘 2035-01-01 00:00 TDB · 게임 2035년 W01` | 2035-01-22 | 2035-12-31, HUD가 1일 앞섬 |
| 1957 | `하늘 1957-01-01 00:00 TDB · 게임 1957년 W01` | 1957-01-22 | 1957-12-31, HUD가 1일 앞섬 |
| 1836 | `하늘 1836-01-01 00:00 TDB · 게임 1836년 W01` | 1836-01-22 | 1836-12-30, HUD가 2일 앞섬 |

1836은 태양계 화면이 잠겨 있어 F9를 누르면 지구에서 시작한다. HUD가 앞서는 것은 52주를 1년으로 세는 현재 시험 기준 때문이며 결함이 아니다(규칙은 사용자 결정 대기).

2035 유럽연합으로 이어서 확인한다.
1. "거점 상세" → "화성 아카디아 전초기지" → "화성 보급(시험)", "정치·법률" → "기업·연방·노동권"의 다섯 쪽, F9 탐색 화면을 번갈아 연다. 탐색 화면이 켜진 채 왼쪽 탭이 바뀌어도 멈춤·깜빡임이 없어야 한다.
2. 탐색에서 태양계 → 지구 → 달 → 섀클턴, Esc로 되돌아온다. "지구본 3D"를 누르면 탐색이 닫히고 F9로 다시 열린다.
3. 125%에서 글자가 잘리거나 겹치지 않는지, 오른쪽·아래 가장자리에 색이 다른 선이 없는지, 창이 1920×1080 화면 밖으로 나가지 않는지 본다. 100%↔125%로 바꾸고 다시 본다.
4. 3주 진행 → 저장 → 8주 진행 → 불러오기. 날짜, 비축, 국고가 저장 때로 돌아와야 한다. 보급 탭의 누계가 0부터 다시 세는 것은 정상이다.
5. 그 저장을 끈 상태(A)에서도 열어 본다.

C. 세 기능을 켜고 **천체력 없음 = 도식 대체**. 폴더 지정만 지우고 다시 실행한다.

```powershell
Remove-Item Env:EARTHTOSPACE_SKY_KERNEL_DIR; .venv\Scripts\python build\m2_app.py
```

세 시나리오 모두 날짜 줄이 주황색 `도식: 원 궤도 배치이며 실제 날짜의 하늘이 아님 · 천체력 자료(JPL 커널) 폴더가 지정되지 않음 · 게임 … W01`이어야 한다. 이 화면은 "대체 표시가 맞게 나옴"으로만 적고 **날짜 화면 통과로 세지 않는다.** 폴더는 있지만 파일이 빠지거나 손상된 경우도 도식과 이유가 나와야 한다.

### 3.3 기록할 것

GPU·드라이버, Windows 버전, 배율과 `dpr`, 각 도구의 종료 코드와 JSON, 탐색 화면 아랫줄의 CPU/GPU ms, 처음 F9에서 멈춘 시간. "천체력 있음"과 "없음"은 표를 나눠 적는다.

## 4. 미검증

- **Windows 전부**: 실제 창, 실제 GPU·드라이버, 실제 모니터 125%(여기서는 Qt 배율 값으로만 흉내), 글꼴, Windows에서의 해시 대조와 테스트.
- 설치본(EXE): 만들지 않았다. 설치본에 천체력 파일이 없는지도 실제 산출물로는 확인하지 않았다. 저장소에 천체력 파일이 없는 것만 확인했다.
- 실제 재생(1~5배속)으로 오래 진행하면서 세 화면을 켜 둔 상태의 속도와 메모리. 여기서는 한 주씩 진행했다.
- 손으로 누르는 F9 단축키. 자동 점검은 같은 메뉴 항목을 직접 실행했다.
- 제외한 후보(전력, 지역 자치, C 후속, M4-6)와 합친 상태.

## 5. 알려진 한계와 사용자 결정 (각 후보에서 그대로 이어짐)

- B: 핵연료 값이 한 주에 4~5배 뛰면 비축이 있어도 기지 전력이 모자란다. 이번 후보에 전력 수정은 들어 있지 않다.
- C: 모든 정의는 "실제 미적용"이다. 저장소의 기획서 사본은 v4.1 그대로다(v4.4 갱신은 C 후속 커밋에 있고 제외했다).
- D: 게임 주 → 실제 날짜 규칙, 천체력 배포 방식, 좌표축 대응은 사용자 결정 대기다. 일식·월식 그림자는 없고 화성~해왕성은 계 질량중심 근사다.

원본 보고서: `docs/m5b_arcadia_resupply_r1_report.md`, `docs/m5c_polity_foundation_r1_report.md`, `docs/m5d_dated_renderer_r1_report.md`.
