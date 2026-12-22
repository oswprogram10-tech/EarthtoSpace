# ETS-M5D-DATED-RENDERER-R1 보고서 — 실제 날짜의 태양계를 엔진 1.0 탐색 화면에 연결

- 브랜치: `m5d/dated-renderer-integration-r1` (시작 시점 origin/main `ff7dbf9464f88dfce098ac5887a46d51f6eefcc0`)
- 가져온 것: `m5d/dated-sky-r1` R2 `5ba1edde87f025964b8324f82bd95fdcfdb48e1c`. 그 안에 `m5d/engine-foundation-r1` `5a4db2fc3d7a762734ececaffd1bb2c9ef78dd6c`가 들어 있다. 병합 `4a99ec0`, 충돌 0건.
- 상태: **후보, HOLD — 실제 Windows GPU와 통합 검수(Codex) 대기.** 기본값은 그대로 꺼짐(`EARTHTOSPACE_ENGINE1`이 없으면 메뉴도 없고 패키지도 읽지 않음). PR·main 병합·기본 켜기·릴리스 없음. 2.0/3.0 자산과 새 엔진 전환 없음.
- JPL 커널은 저장소·설치본에 없고, 게임이 내려받지도 않는다. 재배포 상태는 여전히 `NOT_APPROVED`.

## 1. 무엇이 바뀌었나

켜는 법: `EARTHTOSPACE_ENGINE1=1`, 검증된 커널 폴더를 `EARTHTOSPACE_SKY_KERNEL_DIR`로 지정, 게임에서 F9. 커널이 없으면 예전 도식이 나오고 화면 위에 "도식: … 실제 날짜의 하늘이 아님"과 이유가 주황색으로 뜬다.

| 요구 | 구현 |
|---|---|
| 시간 접점 | 로드맵 시험안: 시작 연도 1월 1일 00:00 TDB + 게임 주 × 604800초 + 미리보기 시간. **표시 전용.** 경제·52주 달력·저장 형식에 새 값이 없고 아무것도 쓰지 않는다. 화면에 실제 날짜, HUD 날짜, 둘의 차이("HUD가 실제 날짜보다 1일 앞섬"), "시험 기준"을 항상 적는다 |
| 한 시각의 스냅숏 | 한 프레임의 위치·자전·햇빛·위상·글자를 모두 같은 `SkySnapshot` 하나에서 읽는다(`DatedScene.sky`). 날짜 배치와 도식이 섞이지 않는다 |
| 위치·궤적 | 태양, 8행성, 달. 궤도선은 같은 천체력을 한 주기 192점으로 읽은 실제 경로이고 천체를 정확히 지난다. 달 궤도도 같다 |
| 자전·달 방향 | NAIF 자전 모델, 달은 DE440 달 프레임(칭동 포함). "자전 표시" 버튼: 축, 경도 0 선, 도는 방향 화살표(금성·천왕성은 서쪽) |
| 햇빛 | 태양 방향 → 낮과 밤, 달 위상("지구에서 본 방향" 버튼), 토성 고리 그림자, 지표의 태양 고도·방위·현지 태양시 |
| 실제 크기와 표시 압축 | 천체·지점 화면은 실제 반지름과 거리(m, float64), 지구·토성 등은 타원체. 보기 좋은 로그 압축은 태양계 개요의 `DisplayMapping`에만 있고 위치 자료를 바꾸지 않는다 |
| 숨기지 않는 한계 | 화성~해왕성은 "계 질량중심 근사 … 최대 N km"를 화면에 적는다. 날짜 위치가 없는 32개 천체는 그리지 않고 "날짜 정보"에 이름을 적는다 |
| 1픽셀 누락 | `int(폭×배율)`이 소수를 버려 Qt가 만든 화면보다 1픽셀 작았다. Qt와 같은 반올림(`device_size`)으로 바꿨다 |

### 1.1 작업하면서 찾아 고친 기반 화면의 결함

1. **앱이 죽을 수 있던 문제**: 화면을 그리는 도중(`paintGL`)에 버튼을 만들고 숨겼다. 이때 배치가 바뀌면 Qt가 이미 넘겨받은 GL 텍스처가 사라져 `QPlatformBackingStore::rhiFlush`에서 비정상 종료했다. 이 작업의 막대 변경 뒤 Linux에서 실행할 때마다(4회) 재현되었고 gdb 호출 기록으로 위치를 확인했다. 그리기가 끝난 뒤 바꾸도록 고쳤다. 기반 브랜치에서 직접 재현한 것은 아니지만 원인이 된 연결은 기반 브랜치에 있던 것이다.
2. **창이 넓어지던 문제**: 탐색 화면을 열면 게임 창 최소 폭이 1295 → 1846이 됐다. 1920 모니터 125%(논리 폭 1536)에서는 창이 화면 밖으로 나간다. 막대를 경로·이동·시간·날짜 네 줄로 나눠 화면 최소 폭을 1032 → 462로 줄였고 창 폭은 1460 그대로다.

### 1.1a 추가 요청: 기존 세 화면의 1픽셀 누락 (첫 후보 `9d40195` 이후)

전략 뷰포트, 상세 지도, 거대행성 화면도 `int(폭×배율)`로 소수를 버려 마지막 행이나 열이 비었다. 이제 Qt가 만든 실제 버퍼 크기(`fbo.size`)를 읽는다. 지구본·화성·소행성·수성 화면이 이미 쓰던 방식이라 새 공용 코드는 없다. 100% 배율에서는 크기가 전과 같다.

`tools/check_device_pixels.py`가 다섯 화면(지구본·엔진 1.0 포함)을 실제 창으로 띄워 8개 크기에서 잰다. 크기가 모자란 횟수:

| 배율 | 고치기 전 (뷰포트 / 상세 지도 / 거대행성) | 고친 뒤 | 지구본·엔진 1.0 |
|---|---|---|---|
| 100% | 0 / 0 / 0 | 0 | 0 |
| 125% | 6 / 6 / 6 | 0 | 0 |
| 150% | 4 / 4 / 4 | 0 | 0 |
| 175% | 6 / 6 / 6 | 0 | 0 |

상세 지도는 실제 장면이 저장소에 없어 시험용 작은 장면으로 쟀다.

### 1.2 바뀐 파일 (병합 `4a99ec0` 이후)

| 파일 | 내용 |
|---|---|
| `game/engine1/adapters/dated_sky.py` (새) | 게임에서 `game.sky`를 읽는 유일한 곳. 자료 읽기, 날짜 장면, 위상·태양 직하점·현지 태양시 |
| `game/engine1/{scene,frame,session,coords,render,shaders,widget,controller}.py`, `adapters/earthtospace.py` | 날짜 장면 연결, 안내선, 날짜 줄과 버튼, 저장 불러오기 반응, 위의 결함 수정 |
| `assets/engine1/earthtospace_scene.json` | 날짜 위치가 없는 천체 목록 |
| `tools/engine1_dated_capture.py` (새) | 실제 게임을 띄워 자동으로 조작하고 판정·캡처 |
| `tests/test_engine1_dated.py`, `test_engine1_dated_kernels.py`, `test_engine1_dated_app.py`, `engine1_sky_stub.py` (새) | 아래 2절 |
| `tests/test_sky_core.py` | **기대값 변경 1건**: "게임의 어떤 파일도 `game.sky`를 쓰지 않는다" → "`dated_sky.py` 하나만 쓴다". 화면 연결이 이 작업의 목적이라서다 |
| `game/renderer/viewport.py`, `game/renderer/detail_map/view.py`, `game/giants_view/view.py` | 1.1a절, 각 한 곳 |
| `tools/check_device_pixels.py`, `tests/test_device_pixels.py` (새) | 1.1a절 검사(125%·150%) |
| `docs/` | 이 보고서, 캡처, HANDOFF |

## 2. 어떻게 확인했나

환경: Linux 클라우드, Mesa llvmpipe(소프트웨어 GL), xvfb. 실제 GPU 아님.

| 시험 | 결과 |
|---|---|
| 새 시험: `test_engine1_dated.py`(커널 없음) / `_kernels.py`(실제 커널) / `_app.py`(실제 게임 2회) | 21 / 6 / 2 통과 |
| 엔진·하늘 시험 전체(실제 커널 포함) | 166 통과, 1 건너뜀(비교 전용 지구 방향 커널 없음) |
| 전체 빠른 시험(`-m "not slow"`, 2,372개, 153파일) | 세 묶음으로 동시에 돌림. 최종 코드 기준으로 미해결 실패 0 (아래 설명) |

전체 빠른 시험은 한 번에 깨끗하게 끝난 실행이 아니다. 세 묶음을 동시에 돌리다 두 묶음이 메모리 한도(15 GB)로 중단돼, 남은 파일을 파일마다 새 프로세스로 이어서 돌렸다. 동시 실행 중 실패한 5건은 따로 다시 돌려 모두 통과했다: 시간을 재는 `test_ai_tick_overhead`, `test_determinism_and_benchmark`, 예측 작업자 시험 `test_a_stale_answer_is_never_used`(부하 영향으로 보임), 그리고 실행 중에 내가 도구를 고치고 있던 `test_engine1_dated_app` 2건. 느린 장기 시험(`slow`)은 시뮬레이션 코드를 바꾸지 않아 돌리지 않았다.

위 표와 설명은 첫 후보 `9d40195` 기준이다. 1.1a절 수정 뒤에는 전체 빠른 시험 154개 파일을 파일마다 새 프로세스로(동시에 3개) 다시 돌려 151개 파일 통과, 3개 파일에서 1건씩 실패했다. 모두 부하에 민감한 시험이고(틱 10ms 제한 2건, 예측 작업자 1건) 다른 부하 없이 파일 단위로 다시 돌리면 통과했다(3, 2, 51개). 뷰포트·지구본의 GL 시험은 xvfb에서 따로 돌려 8개, 15개 통과. 상세 지도·거대행성 시험은 offscreen에서 통과했고, xvfb에서는 X 오류로 중간에 끝나는데 수정 전 커밋에서도 똑같다.

캡처: `docs/m5d_dated_r1/dated_views.jpg`, `coast_load_schematic.jpg`, 판정 원본 `engine1_dated_*.json`.

### 2.1 실제 게임에서 자동 조작한 결과 (`tools/engine1_dated_capture.py`, 2035 미국, 배율 1.25)

| 확인 | 결과 |
|---|---|
| 태양계→지구→달→섀클턴 마우스 클릭, Esc로 되돌아오기 | 모두 성공, 달·지구 카메라 복원 |
| 금성 역자전 | 화면의 경도 0 방향이 15일마다 −22.22° (자전 모델값 −22.22°), 화살표 서쪽 |
| 달 위상 (0·7·15·22일) | 하현달 54% → 삭 3% → 상현달 37% → 보름달 99%, 캡처의 밝은 쪽과 일치 |
| 토성 고리 그림자 | 태양이 고리 면 아래 21.04°. 그림자를 켠 화면과 끈 화면을 비교하면 원반 넓이의 약 3분의 1이 어두워짐 |
| 통영 파도 | 1.7초 뒤 화면 픽셀 9%가 바뀜, 시간을 멈추면 0%. 현지 태양시 10:29 → 2시간 뒤 12:29 |
| 지구본에 건물 없음 | 지점 상세가 아닌 화면에 건물이 그려진 프레임 0개 |
| 게임 주 진행 | 01-01 → 01-08 → 01-15 → 01-22, 1주 = 실제 7일 |
| 저장 → 3주 진행 + 미리보기 → 불러오기 | 저장한 날짜로 돌아오고 미리보기 0, 상태 해시가 처음과 같음 |
| 시뮬레이션에 영향 없음 | 같은 저장에서 화면을 켠 채 3주 = 화면 없이 3주(상태 해시 같음) |
| 125% 마지막 행·열 | 8개 창 크기에서 안 그려진 픽셀 0. 같은 검사에 옛 계산을 넣으면 마지막 열이 비는 것도 확인 |

### 2.2 기대값의 출처 (우리 계산기와 별개)

JPL Horizons 저장값, 2035-09-02 일식 01:56 UT와 2036-02-11 월식 22:12 UT(위키백과), 토성 고리 면을 태양이 지나는 2025-05-06(위키백과), 2035년 춘분 19:04:39 TT(Meeus 27장 식), 통영 태양시는 NOAA 균시차 식(1.5분 이내). 춘분은 처음에 시각을 23:03으로 잘못 적어 시험이 실패했고, 위 식으로 다시 계산해 고쳤다. 허용 오차(0.01°)는 그대로다.

### 2.3 시험이 고장을 잡는지

복사본에 일부러 결함을 넣어 12가지 모두 시험이 실패하는 것을 확인했다: 화살표 방향, 역행 태양시, DPI 버림, HUD 날짜, 시작일 하루 밀림, 불러오기 뒤 미리보기 유지, 그리는 중 버튼 변경, 위상용 태양 방향, 자전 행렬 뒤집힘, 지형 구멍 위치, 도식을 날짜로 표시, 고리 그림자 없음.

도식(커널 없음)은 기반 브랜치와 16장면(800×500)을 비교해 픽셀까지 같다.

## 3. 재현 명령

Linux(커널 폴더가 있으면 `EARTHTOSPACE_SKY_KERNEL_DIR` 지정, 없으면 커널 시험은 건너뜀):

```bash
.venv/bin/python -m pytest tests/test_engine1_core.py tests/test_engine1_e3.py tests/test_engine1_render.py tests/test_engine1_app.py tests/test_engine1_dated.py tests/test_engine1_dated_kernels.py tests/test_engine1_dated_app.py tests/test_sky_core.py tests/test_sky_failclosed.py tests/test_sky_kernels.py
```

```bash
QT_QPA_PLATFORM=xcb xvfb-run -a -s "-screen 0 1700x1100x24" .venv/bin/python tools/engine1_dated_capture.py --out /tmp/dated --kernels KERNEL_DIR --scale 1.25
```

## 4. Windows GPU 검수 절차 (Codex 차례)

준비: 화면 배율 125%, 이 브랜치 체크아웃, `.venv` 설치. 커널 4개(`de440.bsp`, `pck00011.tpc`, `moon_pa_de440_200625.bpc`, `moon_de440_250416.tf`)는 저장소 밖 폴더에 둔다. 크기·해시·주소는 `assets/sky/kernel_manifest.json`에 있고 하나라도 다르면 게임이 거부하고 도식을 보인다.

1. 자동 검사(각 1분 안팎). 모든 줄이 `OK`이고 끝줄이 `dated dpr 1.25`, 종료 코드 0이어야 한다. `--out`은 저장소 밖 폴더로 준다.

```powershell
.venv\Scripts\python tools\engine1_dated_capture.py --out C:\ets_dated\with --kernels C:\ets_kernels
```

```powershell
.venv\Scripts\python tools\engine1_dated_capture.py --out C:\ets_dated\without --no-kernels
```

   기존 화면까지 포함한 가장자리 검사. 다섯 줄이 모두 `OK`, `dpr=1.25`, `short 0/8`이어야 한다.

```powershell
.venv\Scripts\python tools\check_device_pixels.py
```

2. 자동 시험. Windows에서는 `*_app.py`와 EGL 픽셀 시험이 건너뛰어지므로 1번이 그 자리를 대신한다.

```powershell
$env:EARTHTOSPACE_SKY_KERNEL_DIR="C:\ets_kernels"; .venv\Scripts\python -m pytest tests/test_engine1_core.py tests/test_engine1_dated.py tests/test_engine1_dated_kernels.py tests/test_sky_core.py tests/test_sky_failclosed.py tests/test_sky_kernels.py -rs
```

3. 손으로 확인: 게임을 켜고 2035 미국, F9.

```powershell
$env:EARTHTOSPACE_ENGINE1="1"; $env:EARTHTOSPACE_SKY_KERNEL_DIR="C:\ets_kernels"; .venv\Scripts\python build\m2_app.py
```

| 순서 | 할 일 | 맞는 결과 |
|---|---|---|
| a | 태양계에서 지구 → 달 → 섀클턴 고리를 차례로 클릭, Esc 세 번 | 끊김·깜빡임 없이 이동, 돌아올 때 시점 유지. 건물은 섀클턴 상세에만, 지구본·달에는 없음 |
| b | 금성 → "자전 표시" → "미리보기"를 두 번 눌러 5일/초 | 화살표가 서쪽, 주황 선이 화살표 쪽으로 이동. 지구는 반대 방향 |
| c | 달 → "지구에서 본 방향" | 2035-01-01 왼쪽 절반이 밝은 하현달. 시간을 옮긴 뒤 버튼을 다시 누르면 아랫줄 위상과 모양이 일치 |
| d | 토성, 드래그로 북쪽(어두운 고리 면)에서 보기 | 몸체에 고리 줄무늬 그림자, 고리에 몸체 그림자 |
| e | 지구 → 통영, 낮 시각 | 바다만 움직이고 땅은 정지, 2시간 옮기면 태양시 +2:00 |
| f | 저장 → 5x로 몇 주 진행 → 미리보기 이동 → 불러오기 | 날짜가 1주에 7일씩 이동, 불러오면 저장 날짜와 미리보기 0 |
| g | 창 크기를 여러 번 바꿈, 화면 배율 100%↔125% 전환 | 오른쪽·아래 가장자리에 다른 색 선이 없고 창이 화면 밖으로 커지지 않음 |
| h | 커널 폴더를 없는 이름으로 바꾸고 다시 실행 | 주황색 "도식"과 이유, 오류 창·멈춤 없음 |
| i | `EARTHTOSPACE_ENGINE1`을 지우고 실행 | 메뉴 없음, F9 반응 없음 |

기록할 것: GPU와 드라이버, 아랫줄 CPU/GPU ms(지구·달·토성·통영), 처음 F9를 눌렀을 때 멈춘 시간, `engine1_dated.json` 두 개.

## 5. 연결 지점과 통합 순서

main과 비교해 바뀐 공용 파일은 아래와 같다.

| 공용 파일 | 내용 | 겹칠 곳 |
|---|---|---|
| `build/m2_app.py` | 5줄, 스위치가 켜졌을 때만 `game.engine1.install(win)` | 병렬 M5·M4-6 브랜치와 겹치지 않음(2026-12-21 원격 브랜치 기준) |
| `.gitignore` | 커널 제외 줄 | `m5d/detail-map-multi-state-*`, `m46/1836-*`도 수정 |
| `docs/HANDOFF.md` | 표 1줄, 남은 문제 1줄 | 거의 모든 브랜치가 수정 |
| `game/renderer/viewport.py`, `game/giants_view/view.py` | 각 한 곳(그리는 크기) | 병렬 브랜치와 겹치지 않음 |
| `game/renderer/detail_map/view.py` | `paintGL` 한 곳 | `m5d/detail-map-multi-state-r4`. main과도 이미 2곳이 충돌하던 파일에 1곳이 더해짐. 이 브랜치의 `w, h = fbo.size`를 남기면 된다. 배치 r3와는 충돌 없음 |

게임에서 읽기만 하는 접점: `win._view_stack`, `win.scenario_meta.start_year`, `win.current_diff.render_frame.week`, `win.worker.read_snapshot()`, `win.worker.load_finished`. 다른 작업이 이 이름을 바꾸면 여기도 고쳐야 한다. `game/ui/worker.py`를 고치는 `m46/resource-discovery-*`와는 `load_finished` 신호의 뜻만 유지되면 된다.

모의 병합(`git merge-tree`, 2026-12-21 원격 브랜치 10개: 상세 지도 r4·배치 r3, 지구 지형, 거대행성 r3, M5-B 임금 r2, M4-6 자원 r3·1836 두 개·주 자료 r4·벨기에)에서 이 브랜치 때문에 **새로 생기는 충돌**은 아래와 위 표의 `detail_map/view.py` 1곳뿐이다. 나머지 충돌은 main만으로도 똑같이 난다.
- `.gitignore`: `m5d/detail-map-multi-state-r4`, `m46/1836-closeout-r2-23` — 양쪽 줄을 모두 남기면 된다.
- `docs/HANDOFF.md`: `m46/1836-closeout-r2-23`. 이 보고서와 함께 HANDOFF에 2줄을 더했으므로 문서 충돌은 더 늘 수 있다.

통합 순서 제안: (1) 이 브랜치가 `engine-foundation-r1`과 `dated-sky-r1`을 모두 담고 있으므로 그 둘을 따로 병합하지 않는다. (2) Windows 검수 통과 뒤 이 브랜치를 한 번에 병합. (3) M4-6 계열과는 코드가 겹치지 않고 상세 지도 계열과는 위의 1곳만 겹치므로 어느 쪽이 먼저여도 된다. 나중 쪽이 문서와 `.gitignore`를 합친다.

## 6. 남은 문제와 미검증

**미검증**
- 실제 Windows GPU 화면·속도, 실제 125% 모니터(여기서는 `QT_SCALE_FACTOR=1.25`), 설치본 패키징.
- 1957·1836 시나리오를 실제 앱에서 연 날짜 화면(1957은 시험용 하늘로 불러오기 시험만, 지구본에서 들어가기는 자동 시험만).
- CI에는 커널이 없어 커널 시험이 건너뛰어진다.

**알려진 한계**
- 일식·월식 그림자는 그리지 않는다.
- 화성~해왕성은 계 질량중심 근사. 지구 자전은 미래 ΔT 예측에 따라 2100년 무렵 약 0.5° 어긋날 수 있다.
- 금성·화성·천왕성 등은 단색이라 자전은 "자전 표시" 선으로만 보인다.
- 태양은 점광원이고 빛이 오는 시간은 보정하지 않는다.
- 처음 F9에서 커널 해시 검사가 화면을 잠깐 멈춘다(여기서 0.18초, 디스크가 느리면 더 길다).
- 창 최소 폭이 상태줄 글 때문에 8 늘어난다(1295 → 1303, 거대행성 R2 보고서의 기존 문제와 같은 원인으로 보임).

**사용자 결정이 필요한 것** (모두 지금은 시험 기준)
1. 게임 주 → 실제 날짜 규칙. 지금은 1주 = 7일이라 HUD가 해마다 1~2일씩 앞서간다.
2. 커널 배포 방식. 승인 전에는 일반 플레이어가 도식만 본다.
3. 엔진 좌표축 대응.

**TODO(balance), 이번에 더한 표시 수치**: 미리보기 범위 ±183일(`session.HOUR_RANGE`, 자리만 옮김), 재생 속도 6시간/초·5일/초(`widget.PLAY`), 궤적 192점(`dated_sky.GUIDE_N`), 자전 화살표 길이 40°(`frame.SPIN_ARC_DEG`).
