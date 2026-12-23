# ETS-M5-SHARED-UI-R2 보고서

R1(`bb4f698`)의 독립 Windows 검수에서 나온 P2 한 건을 고쳤다. 화면 표시만 바뀌고 새 게임 규칙은 없다.
고친 후보는 #56 main 위에서 검수를 받았고, 이 브랜치는 그것을 #57 main에 합친 것이다.

| 단계 | 브랜치 | 커밋 | tree |
|---|---|---|---|
| 고친 후보 (#56 `70b25a6` 기준) | `m5/ui-shared-window-r2-cross56` | `4f38a8ccd6f043d302ef9da3da0a3ada66d06b8d` | `40c08df4e02f9fb0b95ef42a1bc8584ae0c5dbbe` |
| #57 `6ff0731` 결합 | `m5/ui-shared-window-r2-cross57` | `01e8765dccb6ef5c601fcadf481b8df29e832700` | `4f2c0eac8520efcf0874dbcce76db28af72e13c9` |
| 이 보고서 추가 | 같은 브랜치 | 이 파일을 더한 커밋 | 위 tree + 이 파일 하나 |

**독립 Windows 검수(별도 검수자가 알려 준 결과):** `4f38a8c`에서 281/281·72/72 통과로 GO, #57과의 합성에서 진짜 창 27/27, 23/23, 저장 9개 일치로 GO. 합성 tree는 위 결합 커밋의 tree와 같다. 여기서 직접 돌린 결과는 아니다.

## 1. 무엇이 바뀌었나

**문제.** OS 125%에서 게임을 150%로 켜면 보통 창과 복원된 창의 안쪽이 작업 영역 `[0, 1920)` 대신 `[-2, 1918)`에 놓였다.

**원인.** 창을 띄우기 전에는 Windows 테두리 폭을 알 수 없어 7(`SIDE_FRAME`)로 어림한다. 실제 테두리는 배율에 따라 다르고, Qt는 창 위치를 배율이 적용된 정수 단위로만 놓는다. 숫자 하나를 바꾸면 다른 배율이 어긋난다.

**수정** (`game/ui/window_fit.py` 한 파일, `SIDE_FRAME`은 7 그대로):

- 창이 표시되거나 복원된 뒤, Windows에 창과 그 모니터의 작업 영역을 **화면 픽셀로** 물어 모자란 만큼만 옮긴다. 창 크기는 바꾸지 않는다.
- 픽셀 값끼리 비교하므로 배율이나 왼쪽·위쪽 모니터의 음수 좌표를 따로 환산하지 않는다.
- 표시·복원 한 번에 재는 것도 한 번, 옮기는 것도 많아야 한 번이다. 창 이동에는 반응하지 않으므로 되풀이되지 않는다.
- 최대화·최소화·전체 화면은 건드리지 않는다.
- 처음 표시한 뒤에는 **보이지 않는 테두리보다 작은 어긋남만** 고친다. 플레이어가 일부러 화면 밖으로 걸쳐 둔 창은 복원해도 그 자리에 있다.
- 작업 영역보다 큰 창은 왼쪽 위를 맞춘다.
- Windows가 아니면 아무것도 설치하지 않는다.

`SIDE_FRAME`은 첫 위치를 어림하는 데만 쓴다. 게임 코드에서 R1과 다른 것은 이 파일과 #56·#57뿐이다.

## 2. 어떻게 확인했나

### 진짜 Windows 창 (CI, OS 100%, 1920×1080, 작업 영역 1920×1032)

`tests/test_window_keep_inside.py`의 시험 8개는 화면 없는 모드가 아니라 진짜 창을 띄운다. 위치는 게임이 쓰는 함수와 다른 함수(`GetWindowInfo`)로 읽는다.

| 창 | 게임 배율 | 보정 전 안쪽 x | 보정 뒤 | 옮긴 횟수(표시 + 복원 2회) |
|---|---|---|---|---|
| 시험 창 | 100% | [1, 1921) | [0, 1920) | 1 |
| 시험 창 | 120% | [0, 1920) | [0, 1920) | 0 |
| 시험 창 | 125% | [-1, 1919) | [0, 1920) | 1 |
| 시험 창 | 150% | [-3, 1917) | [0, 1920) | 1 |
| 시험 창 | 175% | [-4, 1916) | [0, 1920) | 1 |
| 시험 창 | 200% | [-6, 1914) | [0, 1920) | 1 |
| 실제 게임 창(2035) | 100% | [230, 1690) | 그대로 | 0 |
| **실제 게임 창(2035)** | **150%** | **[-3, 1917)** | **[0, 1920)** | **1** |

- 검수에서 본 어긋남이 진짜 창에서 재현됐고 보정 뒤 없어졌다. 검수 값(-2)과 1 다른 것은 테두리가 OS 100%에서 8, 125%에서 9이기 때문이다.
- 한 번 바로잡은 위치는 최대화 → 복원을 두 번 해도 그대로였고 추가 이동은 없었다.
- 최대화한 창은 모든 경우 [0, 1920)이었고 옮기지 않았다.
- 왼쪽으로 200픽셀 끌어 둔 창은 최대화 → 복원 뒤에도 그 자리에 있었다.

### 규칙 시험 (모든 OS, 38개)

음수 좌표를 포함한 모니터 다섯 배치, 네 방향의 어긋남, 두 번째 측정에서 이동 0, 복원마다 다시 어긋나는 경우, 끌어 둔 창, 최소화, Windows가 답하지 않는 경우, 다른 OS에서 설치하지 않음.

### 기존 기능

| 확인 | 결과 |
|---|---|
| `4f38a8c` 빠른 시험 전체(시험 파일 244개, Linux) | 5개를 빼고 모두 통과. 5개는 동시에 돌릴 때 속도·응답 시간 기준을 넘은 것으로, 하나씩 돌리면 통과한다 |
| `4f38a8c` CI | [51228472786](https://github.com/oswprogram10-tech/EarthtoSpace/actions/runs/51228472786) 8개 모두 성공 |
| #57 결합 tree: 결산 미리보기 2파일 | 79 통과(1836·1957·2035를 2100년까지 돌리는 느린 시험 3개 포함) |
| #57 결합 tree: 공용 창·창 맞춤·작은 화면 | 187 통과(진짜 Windows 창 시험 8개는 Linux에서 건너뜀, CI에서 돈다) |
| #57 결합 tree: 정전 원인 6파일 / 1957 조달 3파일 / 대기열 문구 2파일 | 203 / 27 / 25 통과 |
| #57 결합 tree: 기술 설명 R3 3파일 | 40 통과 |

동시에 돌릴 때만 실패한 5개: `test_determinism_and_benchmark`, `test_ai_tick_overhead`, `test_numba_cache_and_m1_app_headless`, `test_smoke_2035_156w_all_ai_and_determinism`, `test_a_stale_answer_is_never_used`.


- 기술 설명 R3(`game/space/tech.py`, `space_agency_panel.py`, `data/tech/m43_runtime_crosswalk.json`, 시험 3개)은 main과 같다.
- 엔진, 상태, 저장, 시나리오 데이터는 #57 main과 같다. 기존 시험과 기준 파일은 바꾸지 않았다.
- CI에 새 시험을 더했다. UI 작업에서는 규칙을, Windows 작업에서는 진짜 창을 확인한다.

## 3. Windows 증거를 이어 쓸 수 있는 범위

Git의 blob·tree 값이 같으면 내용이 한 글자도 다르지 않다.

**`4f38a8c`와 #57 결합본이 같은 것** (R2 검수 증거의 대상):

| 경로 | blob 또는 tree |
|---|---|
| `game/ui` | `77203b5e2e42632462ab6f0aff859db6a01d62b1` |
| `game/economy` | `1d3ff272bdbb0d6c8bde7c445b2d70b8e2f51c17` |
| `game/space` | `35187abaa42c3484c09f98d28be6e452371d8046` |
| `data` | `d14d5de2cdb5e3fe068f86a5aa39cdb906ab18e7` |
| `tools` | `79ccc7bc16e264f0142ea04930179005c130ceb9` |
| `.github/workflows/ci.yml` | `09c49af2878c6ad06668b584087be805d8f7c1d6` |
| `game/ui/window_fit.py` | `5deb3a10fc6d5138dd4f50342070503ba2d4d53f` |
| `game/ui/main_window.py` | `1aa5d32b3daf5f236102396c8f806ea36bec5a4b` |
| `game/ui/panel_page.py` | `e835ed4067e5aa9b51fdd98f36a96e83b72389a2` |
| `game/ui/panels/region_inspector.py` | `d67f4b153a692b1268887dca7b4eaee54cbf80f2` |
| `game/ui/panels/politics_panel.py` | `0f7c03fa56e9cdb43e44c611cde95faed3465acf` |
| `game/ui/panels/life_support_strip.py` | `ce5f73a600077e4a186c003557a39477b6ca07ad` |
| `game/core/state_diff.py` | `c296902abf26e23f594888241b0b2c862008e674` |
| `game/core/plant_cause.py` | `9e03d4e5fac27571981ba2371266ec38d459d657` |
| `game/core/construction_status.py` | `7613afcfadec857689e8b7ded66a87d7d85bfe43` |
| `game/economy/procurement_check.py` | `e486fe7dadc46422eb3c249b27cfb71ae220d01c` |
| `tests/test_window_keep_inside.py` | `ee00b97dbdbad46a4588902719a9065e30548656` |
| `tests/test_window_fit.py` | `03d7d8d7cd0ffad6a73c667ea65b9c22c64f097b` |
| `tests/test_small_screen_window.py` | `555744e2fb180190d1dd00b2d3aa58b9b20385de` |
| `tests/test_ui_shared_window.py` | `ee0e73908430e04c1839d514577ad1aca108bfb7` |

**#57 main과 결합본이 같은 것** (결산 미리보기 검수 증거의 대상). `4f38a8c`와 다른 파일은 이 목록과 `docs/HANDOFF.md`가 전부다:

| 경로 | blob 또는 tree |
|---|---|
| `endgame` | `27114a766291b262b513665e7866069d7a0aead3` |
| `build` | `7780f32433bf6c5a1d136897173e5bccfd7bc0c6` |
| `build/m2_app.py` | `fe88d9d7ed191550b605bbf7f9ef291eb01b52c2` |
| `docs/endgame_ui_raw_r1_report.md` | `f79fc5427a40852c4ee6f4b9fa55f159a359c1e1` |
| `endgame/player_view.py` | `744409006c3cb0ed5306ea34bf671c8b85c57332` |
| `endgame/preview.py` | `bb73ce4e8123e75ef2174fd7022ade4a87f2962c` |
| `endgame/snapshot_view.py` | `ec852412e2035c7553a468ca7e78a5c6d7c9d2f8` |
| `endgame/ui.py` | `7cce4849092bb708853b1702dbf615d3e7bea671` |
| `game/core/snapshot.py` | `cffad366749ecdfdd7ea0299b9e506b22ed81462` |
| `pyproject.toml` | `6b5d003a17b31d76f231b5161896edf31653ef43` |
| `tests/test_endgame_foundation.py` | `8c1f084d0067a3257b8604a239b3f441a65ca828` |
| `tests/test_endgame_ui_raw.py` | `c0303452d427734aebea032971c4758c007eee91` |

**문서:** `docs/HANDOFF.md`는 `3458bf06bcb69e99912c30a40ba4632453a9a02c`. 충돌은 이 파일 한 곳뿐이었다. 두 번째 줄 뒤에 #57이 더한 기록, 이어서 공용 창 쪽 기록을 두었고 나머지는 제자리다.

- 제품·시험·CI 파일은 검수한 합성 tree `4f2c0eac…`와 모두 같으므로 합성본의 검수 결과를 그대로 이어 쓸 수 있다.
- 최종 커밋이 그 tree와 다른 점은 **이 보고서 파일 하나가 더해진 것뿐**이다. 검수한 HANDOFF blob을 지키려고 R2 기록은 HANDOFF에 적지 않았다. 병합 때 한 줄 더하면 된다.
- `game` 전체 tree는 #57의 읽기 전용 사본 5개(`game/core/snapshot.py`) 때문에 `4f38a8c`와 다르다. `4f38a8c`만의 결과를 이 부분까지 넓혀 말할 수는 없고, 합성본 검수가 그 근거다.

확인 명령(출력이 이 보고서 파일 한 줄이어야 한다):

```powershell
git diff --name-status 4f2c0eac8520efcf0874dbcce76db28af72e13c9 HEAD
```

## 4. 남은 문제와 한계

1. CI 컴퓨터는 OS 100%다. OS 125% 결과는 별도 검수자의 확인에만 근거한다.
2. **진짜 보조 모니터는 여기서 확인하지 못했다.** 음수 좌표는 규칙 시험으로만 확인했다. 모니터마다 배율이 다른 경우도 마찬가지다.
3. 창이 뜬 직후에 옮기므로 첫 순간에 1~몇 픽셀 움직임이 보일 수 있다.
4. R1 보고서 3절의 나머지 한계는 그대로다.

## 5. Windows 재검수 순서

PowerShell, D: 드라이브의 새 폴더에서 한다. 저장소가 있는 폴더에서 시작한다.

```powershell
git fetch origin m5/ui-shared-window-r2-cross57
```

```powershell
git worktree add --detach D:\ets-shared-window-r2 origin/m5/ui-shared-window-r2-cross57
```

```powershell
Set-Location D:\ets-shared-window-r2; git rev-parse HEAD "HEAD^{tree}"; git status -s
```

```powershell
python -m venv .venv; .venv\Scripts\python -m pip install -e ".[dev]"
```

아래 시험은 진짜 창을 잠깐씩 띄운다. 끝날 때까지 마우스로 창을 건드리지 않는다. `-rA`가 배율마다 보정 전후 좌표를 적는다.

```powershell
.venv\Scripts\python -m pytest -v -rA --basetemp D:\ets-tmp tests/test_window_keep_inside.py
```

```powershell
.venv\Scripts\python -m pytest -q --basetemp D:\ets-tmp tests/test_window_fit.py tests/test_small_screen_window.py tests/test_ui_shared_window.py tests/test_m5c_tech_ui_cap.py tests/test_m5c_tech_ui_cross53.py tests/test_m5c_tech_ui_truth.py tests/test_endgame_foundation.py tests/test_endgame_ui_raw.py
```

그다음 OS 125%에서 R1과 같은 방법으로 본다.

1. 게임 150%, 네 장면의 보통·복원 창 16건: `ClientToScreen` x가 작업 영역 `[0, 1920)` 안인가. 저장·불러오기 뒤에도 같은가.
2. 최대화 창이 R1과 같은가.
3. 창을 화면 왼쪽 밖으로 크게 끌어 둔 뒤 최대화 → 복원: 끌어 둔 자리로 돌아오는가.
4. 보조 모니터가 있으면 주 모니터의 왼쪽이나 위에 두고, 그 모니터에서 최대화 → 복원: 그 모니터의 작업 영역 안에 있는가.
5. F9, 휠, 키보드, 주문·전력·대기열 문구가 R1과 같은가.
