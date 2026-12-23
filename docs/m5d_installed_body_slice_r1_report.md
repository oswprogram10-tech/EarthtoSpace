# ETS-M5D-INSTALLED-BODY-SLICE R1: 시험 전용 합성 천체 1개 × 3단계 (설치본 경로 확인용)

- 브랜치: `build/m5d-installed-body-slice-r1`. main `7276e87`(PR #61 병합)에서 따로 시작했다. R3 전용, 천체 자료(metadata), 인수 검사 R2 브랜치와는 섞지 않았다.
- **배포가 아니다.**
  - 이 기능은 시험 빌드의 **복사본**에만 들어간다.
  - 권리를 승인하지 않고, 기본값을 바꾸지 않는다.
  - 실제 모델 파일은 쓰지 않는다.
  - 커밋된 126개 PENDING 행은 건드리지 않았다. 이 브랜치(main 기준)에는 그 파일이 아예 없다.

## 1. 무엇을 만들었나

설치된 게임에서 다음 경로가 처음부터 끝까지 실제로 도는지 확인하는 장치다:
`_internal`의 정해진 자리 → 실행 중 등록기와 출처 표기 → 각 단계의 실제 그림.
진짜 모델(권리 확인이 끝난 첫 묶음)이 생기기 전에, 버려도 되는 합성 파일로 먼저 확인한다.

| 파일 | 내용 |
|---|---|
| `game/engine1/adapters/body_slice.py` (새 파일) | 시험 전용 모델 공급원. 정해진 폴더 한 곳(`<앱 폴더>/assets/bodies/glb/ets-synthetic-slice`, PyInstaller에서는 `_internal` 아래)만 읽는다 |
| `game/engine1/adapters/body_models.py` | 배포판 규칙을 `release_ok()`/`release_refusal`로 옮겼다. 규칙과 문구는 같다(redistribution `APPROVED`만 허용) |
| `game/engine1/session.py` | 문(gate) 변수가 있을 때만 시험 공급원을 고른다. 없으면 기존 경로 그대로 |
| `tools/body_slice_fixture.py` (새 파일) | 합성 파일 5개를 만든다. 어느 컴퓨터에서나 같은 바이트 |
| `tools/stage_body_slice_test.py` (새 파일) | 빌드된 앱을 **새 폴더로 복사**한 뒤 그 안에 합성 파일을 넣는다(원본 빌드는 그대로). `--compare`로 보고서 여러 개를 맞대 본다 |
| `build/installer_selftest.py` | `EARTHTOSPACE_SELFTEST_BODY_SLICE=draw\|fallback\|off` 자가 시험(아래 3절) |
| `tests/test_m5d_body_slice.py` (새 파일, 59개) | 거절 경우, 문, 실제 그림, OFF와 대체 그림의 동일성, 게임 해시 |
| `tests/test_body_assets.py` | 등록기 사용 파일 목록에 `body_slice.py`를 더했다. 검사 방식은 그대로이고, 기대 목록만 늘었다 |
| `.github/workflows/installer-foundation.yml` | 새 시험을 Linux와 Windows 시험 목록에 넣었다. Windows 작업에 단계 하나를 추가: 시험 복사본을 만들고, 배포 감사가 그것을 거절하는지, 배포 패키지가 바뀌지 않았는지 확인 |

### 켜는 방법 (둘 다 정확해야 함, 기본 OFF)

```
ETS_M5D_BODY_RENDER=1
ETS_M5D_BODY_SLICE_TEST=ETS-M5D-BODY-SLICE-SYNTH-01
```

- 문 값이 조금이라도 다르면 거절한다. 예: `1`, 소문자, 뒤에 글자가 붙은 값. 거절되면 기존 그림을 쓴다.
- **모델 폴더를 바꾸는 환경 변수는 없다.** 폴더는 코드에 고정돼 있다.
  - 개발자용 외부 폴더 변수(`ETS_M5D_BODY_ASSETS`, `EARTHTOSPACE_BODY_ASSET_DIR`, `EARTHTOSPACE_BODY_ASSET_MANIFEST`)를 문과 함께 설정하면, 섞지 않고 거절한다.
- 기존 규칙은 그대로다. 개발자 외부 폴더를 게임 폴더 안으로 지정하면 `ModelSource.from_env`가 계속 거절한다. 이 시험 폴더를 지정해도 마찬가지다.

### 합성 파일 5개 (SHA-256 고정, `body_slice.FILES`)

| 파일 | 크기 | SHA-256 |
|---|---|---|
| `body_assets_manifest.json` (이 묶음만의 실행용 목록) | 1,577 B | `8f6ce9d18761360924b2151d1c8c98c96a22b8efb145af641c9550856ad8d2ba` |
| `SYNTHETIC_TEST_ONLY.md` (합성 권리 메모) | 545 B | `6b9a50ead5ffc65ea5bf0e4ae53e393db02dc7a1bc3033769523175513bb6b93` |
| `ceres-LOD0.glb` (삼각형 2,048개, 빨강) | 46,776 B | `bda227b41696ab5f66ed16741fa51597c26bd85bba59dc5797c9b914cb8e5d48` |
| `ceres-LOD1.glb` (512개, 초록) | 12,972 B | `3647f3a342d6c780cd14f584c1a9cd024459ea71f9e581394e05911cfc4acbe6` |
| `ceres-LOD2.glb` (128개, 파랑) | 4,516 B | `f7631467e4388beec05b43aed5899f67ae6a245a5af054185d8880ff1ac480dd` |

- 완전히 새로 만든 공이다.
  - 정팔면체를 잘게 나눈 구이고, 쓰는 연산은 + − × ÷ √뿐이다. 그래서 운영체제마다 결과가 달라지지 않는다.
  - 단계마다 단색 PNG를 쓴다. 압축하지 않은 deflate 블록이라 zlib 판에 따라 바뀌지 않는다.
- 실제 세레스 모델이 아니다. 실제 자료나 제3자 자료가 전혀 없다.
- 커밋된 GLB는 0개다. 시험과 복사 도구가 그때그때 만든다.
- 합성 권리 기록:
  - `license_id = ETS-SYNTHETIC-TEST-ONLY`
  - `redistribution = SYNTHETIC_TEST_ONLY`
  - `approval = NONE ...`
  - 배포판에서 이 공급원은 `APPROVED` 대신 **이 기록과 이 천체 하나만** 받는다.
  - 파일 바이트가 고정돼 있으므로 실제 묶음은 이 길로 통과할 수 없다.
- 등록기 출처 표기: "EarthtoSpace synthetic test sphere (test only; not a model of the real body)".

### 거절 (모두 같은 순서의 이유 문장을 남기고, 모든 천체를 기존 그림으로 그림)

| 경우 | 이유 문장 |
|---|---|
| 파일 없음 (5개 각각) | `missing file: <이름>`. 목록 파일이면 `(the slice's runtime manifest)`가 붙음 |
| 폴더 없음 | `no slice folder at assets/bodies/glb/ets-synthetic-slice` |
| 남는 파일·폴더 | `unexpected file: <이름>` / `unexpected folder: <이름>` |
| 1바이트 바뀜 (5개 각각) | `modified: <이름> is not the pinned synthetic file` |
| 대소문자만 다른 둘째 파일 | `found twice: …` |
| EXE 옆 둘째 사본 | `second copy outside the canonical place: assets/bodies/glb/ets-synthetic-slice next to the EXE` |
| `assets/bodies` 아래 다른 곳의 사본 | `second copy outside the canonical place: <경로>` |
| 링크 폴더 | `the slice folder is a link or leaves the application folder` |
| 승인 안 된 목록 항목 | `unapproved entry: …` |
| 문 값 틀림 / 외부 변수와 섞임 | `ETS_M5D_BODY_SLICE_TEST must be exactly …` / `… never mixed with them (…)` |
| 연 뒤에 파일이 바뀜 | 등록기가 읽을 때마다 크기와 SHA-256을 다시 보고 그 단계를 뺀다 |

"승인 안 된 목록 항목"은 다음 경우다.
- 다른 천체, 같은 천체 두 번, 다른 묶음의 권리, `APPROVED`나 실제 라이선스, 승인 문구, `test_only` 꺼짐, 다른 묶음 ID, 넷째 단계, 경로 바뀜, 다른 권리 문서.
- 이 검사는 목록 바이트 검사와 따로 돈다. 시험에서는 고정 SHA를 바꿔 끼워, 이 둘째 검사만으로도 거절되는지 확인했다.

## 2. 어떻게 확인했나 (수치)

### 개발 환경 시험

- `tests/test_m5d_body_slice.py`: 59 통과.
  - EGL(Mesa llvmpipe)에서 실제로 그렸다.
  - 대소문자 둘째 파일 경우는 Linux에서 실제로 실행했다.
- 기존 모델·엔진·등록기 시험 묶음 320개 통과:
  - `test_engine1_body_models`, `test_engine1_body_render_r2/r3`, `test_engine1_core`, `test_body_assets`, `test_installer_selftest*`.
  - 그중 `test_body_assets`의 사용 파일 목록은 위 표대로 갱신했다.

### 빠른 시험과 CI (커밋 `3ed1bb1`)

- 빠른 시험 전체(파일 254개를 하나씩): 4,904 통과 / 0 실패 / 124 건너뜀.
- CI 8/8 성공(run 51313419378).
- 설치 기초 CI 성공(run 51313423105).
  - Linux 317 통과.
    - 이 중 그림 시험 `test_draw_fallback_and_off_through_the_selftest`는 xvfb 아래에서 실제로 그려 통과했다.
  - Windows 309 통과 / 8 건너뜀.
    - Windows에서 생성기 바이트 = 고정 SHA를 확인했다.
    - 건너뜀: 대소문자 둘째 파일(대소문자를 구분하지 않는 파일 시스템), GL 그림(EGL 없음).
  - Windows 추가 단계:
    - 시험 복사본을 만들었다.
    - 감사가 거절했고, 금지 파일은 정확히 GLB 3개였다.
    - `dist/stable_app` 484개 파일은 바이트 그대로였다.
  - 배포 단계 tree `22e1b7e7…`: main과 같다.
- 첫 설치 기초 CI(`44a436d`)는 실패했다. 원인과 처리:
  - 화면이 있는 Linux(xvfb)에서 기본 GLX 문맥이 `BadAccess`로 프로세스를 끝냈다. 예외로 잡히지 않는 종료였다.
  - 여기서 xvfb로 재현했다.
  - `3ed1bb1`에서 Linux는 EGL을 먼저 쓰도록 고쳤다. Windows는 원래대로 WGL이다. 검사 내용은 바꾸지 않았다.

### 실제 패키지 빌드 (Linux PyInstaller 6.22.3, 커밋 `4577f02`, 같은 경우를 `3ed1bb1`에서 다시 실행해 같은 결과)

- 배포 단계(stage):
  - 203개, `tree_sha256 22e1b7e794d98673f9a6ebaa7e52922960ae2ddd5679acd8ebaadca04b96dd5e`.
  - main과 같다. 이 기능은 배포 묶음에 아무것도 더하지 않는다.
- 빌드된 PYZ에 `game.engine1.adapters.body_slice`가 있다.
- 복사본 `slice_app`에 5개 파일을 넣고, 새 작업 폴더에서 EXE를 실행했다.

| # | 경우 | 종료 코드 | 결과 |
|---|---|---|---|
| 01 | `draw` | 0 | 단계 0/1/2 → 파일 LOD 2/1/0 실제 그림. 평균색 파랑 [64,79,172], 초록 [57,162,73], 빨강 [170,65,57]. 덮인 화소 12,420 / 12,884 / 13,040. 그림 SHA 셋 모두 다르고 기존 그림과도 다름. 출처 표기 = 합성 표기 |
| 02 | `off` | 0 | 공급원 없음. 세 단계 모두 기존 그림과 화소 하나까지 같음 |
| 03–09 | `fallback` (복사본마다 결함 하나) | 0 | LOD1 없음 / 남는 파일 / LOD0 1바이트 / 목록 없음 / EXE 옆 둘째 사본 / `assets/bodies/glb`의 사본 / vesta 행 추가. 각각 위 표의 이유 문장. 세 단계 모두 기존 그림과 같음 |
| 10 | `fallback` 문 값 `1` | 0 | `ETS_M5D_BODY_SLICE_TEST must be exactly …` |
| 11 | `fallback` 외부 폴더 변수 같이 설정 | 0 | `… never mixed with them (EARTHTOSPACE_BODY_ASSET_DIR)` |
| — | `--compare` 11개 | OK | 같은 EXE SHA. 같은 게임 해시(`33cfd254…`)와 저장 파일 SHA(`eacd3d7a…`). OFF와 모든 대체 그림 = draw 보고서의 기존 그림 SHA(`8e55c1e6…`) |
| W1 | 손상 복사본에 `draw` 기대 | 1 | 실패(정상) |
| W2 | 온전한 복사본에 `fallback` 기대 | 1 | 실패(정상) |
| W3 | 문을 켠 채 `off` 기대 | 1 | 실패(정상) |
| R1 | 손대지 않은 빌드의 보통 자가 시험 | 0 | 배포 묶음 검사 통과 |
| R2 | 시험 복사본의 보통 자가 시험 | 1 | 묶음 검사가 시험 파일 5개를 이름으로 거절 |

- GL: Mesa llvmpipe 4.5 Core. Linux 화면 없는 환경이다.
- 묶음 검사가 찾은 차이는 정확히 8줄이다: 시험 파일 5개의 "not staged" + GLB 3개의 "NOT_APPROVED". 그 밖의 차이는 0이다.
- 감사 도구(`audit_release_payload`): 복사본을 거절한다. 금지 파일은 정확히 GLB 3개다(시험으로 확인).

## 3. Windows Codex 실기 순서 (D: 전용, 설치 등록·바로가기 없음)

이번에는 실제 설치를 하지 않았다. 아래는 독립 검증용 순서다. 모든 경로는 D: 아래에 둔다.

```powershell
# 0) D: 전용 임시 폴더 (새 PowerShell)
New-Item -ItemType Directory -Force D:\ETS-slice\tmp, D:\ETS-slice\out, D:\ETS-slice\cwd | Out-Null
$env:TEMP = "D:\ETS-slice\tmp"; $env:TMP = $env:TEMP
$env:PIP_CACHE_DIR = "D:\ETS-slice\pipcache"; $env:PYINSTALLER_CONFIG_DIR = "D:\ETS-slice\pyicfg"
Get-ChildItem Env:ETS_*, Env:EARTHTOSPACE_* -ErrorAction SilentlyContinue   # 아무것도 없어야 함

# 1) 정확한 커밋
git clone --branch build/m5d-installed-body-slice-r1 https://github.com/oswprogram10-tech/earthtospace D:\ETS-slice\repo
cd D:\ETS-slice\repo
git checkout <보고서의 전체 SHA>; git rev-parse HEAD

# 2) 빌드 (배포판과 같은 스크립트, 설치 파일은 만들지 않음)
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]" "pyinstaller==6.22.3"
.venv\Scripts\python tools\body_slice_fixture.py --print-sha        # 마지막 줄 "PINNED: same"
.venv\Scripts\python -m pytest tests\test_m5d_body_slice.py -q    # GL 시험은 EGL용이라 Windows에서 건너뜀
pwsh -NoProfile -File build\build_windows.ps1 -Tool pyinstaller -Target stable -SkipTests -SkipInstaller

# 3) 시험 복사본 (dist\stable_app은 그대로 두고 새 폴더에)
.venv\Scripts\python tools\stage_body_slice_test.py --dist dist\stable_app --out D:\ETS-slice\app
```

경우 하나는 **새 PowerShell 창 하나**에서 돌린다. 작업 폴더는 `D:\ETS-slice\cwd`다. 창이 없는 EXE이므로 `Start-Process -Wait`로 기다린다.

```powershell
cd D:\ETS-slice\cwd
$env:EARTHTOSPACE_SELFTEST = "1"
$env:EARTHTOSPACE_USER_DATA = "D:\ETS-slice\ud-<이름>"
$env:EARTHTOSPACE_SELFTEST_BODY_SLICE = "<draw|fallback|off>"
$env:EARTHTOSPACE_SELFTEST_OUT = "D:\ETS-slice\out\<이름>.json"
# draw·fallback만:
$env:ETS_M5D_BODY_RENDER = "1"; $env:ETS_M5D_BODY_SLICE_TEST = "ETS-M5D-BODY-SLICE-SYNTH-01"
# fallback만: 기대 이유
$env:EARTHTOSPACE_SELFTEST_BODY_SLICE_EXPECT = "<아래 표의 이유>"
(Start-Process -FilePath D:\ETS-slice\app\EarthtoSpace.exe -Wait -PassThru).ExitCode   # 0 = 기대대로
```

| 이름 | 앱 폴더 | 경우 | 만드는 법 | 기대 이유 |
|---|---|---|---|---|
| 01-draw | `app` | draw | — | — |
| 02-off | `app` | off | 문 변수 두 개를 **설정하지 않음** | — |
| 03-fb-missing-lod1 | `fb3` | fallback | `robocopy D:\ETS-slice\app D:\ETS-slice\fb3 /E` 뒤 `...\ets-synthetic-slice\ceres-LOD1.glb` 삭제 | `missing file: ceres-LOD1.glb` |
| 04-fb-extra-file | `fb4` | fallback | 복사본의 시험 폴더에 `extra.txt` 추가 | `unexpected file: extra.txt` |
| 05-fb-modified-lod0 | `fb5` | fallback | 복사본의 `ceres-LOD0.glb` 가운데 1바이트 XOR 1 (아래) | `modified: ceres-LOD0.glb` |
| 06-fb-no-manifest | `fb6` | fallback | 복사본의 `body_assets_manifest.json` 삭제 | `missing file: body_assets_manifest.json` |
| 07-fb-twin | `fb7` | fallback | 복사본 `_internal\assets\bodies\glb\ets-synthetic-slice`를 EXE 옆 `assets\bodies\glb\ets-synthetic-slice`로 복사 | `next to the EXE` |
| 08-fb-elsewhere | `fb8` | fallback | 복사본 `ceres-LOD0.glb`를 `_internal\assets\bodies\glb\`에도 복사 | `second copy outside the canonical place: assets/bodies/glb/ceres-LOD0.glb` |
| 09-fb-unapproved | `fb9` | fallback | 복사본 목록에 vesta 행 추가 (아래) | `unapproved entry: models[1] is 'vesta'` |
| 10-fb-gate | `app` | fallback | `ETS_M5D_BODY_SLICE_TEST = "1"` | `must be exactly` |
| 11-fb-mixed | `app` | fallback | 추가로 `EARTHTOSPACE_BODY_ASSET_DIR = "D:\ETS-slice\tmp"` | `never mixed with them` |

```powershell
# 05: 1바이트 바꾸기
$f = "D:\ETS-slice\fb5\_internal\assets\bodies\glb\ets-synthetic-slice\ceres-LOD0.glb"
$b = [IO.File]::ReadAllBytes($f); $i = [int]($b.Length / 2); $b[$i] = $b[$i] -bxor 1; [IO.File]::WriteAllBytes($f, $b)
# 09: vesta 행 추가 (저장소 venv로)
D:\ETS-slice\repo\.venv\Scripts\python -c "import json,sys; p=sys.argv[1]; d=json.load(open(p)); r=json.loads(json.dumps(d['models'][0])); r['body_id']='vesta'; d['models'].append(r); json.dump(d,open(p,'w'))" D:\ETS-slice\fb9\_internal\assets\bodies\glb\ets-synthetic-slice\body_assets_manifest.json
```

마무리 (저장소 폴더에서):

```powershell
cd D:\ETS-slice\repo
.venv\Scripts\python tools\stage_body_slice_test.py --compare (Get-ChildItem D:\ETS-slice\out\*.json).FullName   # "COMPARE OK: 11 reports agree"
.venv\Scripts\python tools\audit_release_payload.py --payload D:\ETS-slice\app --root . --no-pyz              # 종료 1, 금지 파일 = GLB 3개
```

- 그림:
  - `D:\ETS-slice\out\01-draw_level0.png`: 파랑(LOD2).
  - `01-draw_level1.png`: 초록(LOD1).
  - `01-draw_level2.png`: 빨강(LOD0) 공.
  - OFF와 대체 경우: 기존 그림(회색 공).
- 기대와 다르게 넣으면 실패해야 한다. 예: `fb3`에 `draw` → 종료 1. 문을 켠 채 `off` → 종료 1.
- 보고할 것: 11개 JSON과 그림, 종료 코드, `--compare`와 감사 결과, `GL_VENDOR/RENDERER`(보고서 `body_slice.gl`).
- 끝나면 `D:\ETS-slice\app`과 `fb*`를 지운다. 이 폴더들은 절대 배포하지 않는다.
- 위성 19개 검사는 이 시험과 따로다. 천체 자료(metadata)와 인수 검사 R2 브랜치의 문(gate)과 순서를 그대로 쓴다. 이 브랜치는 날짜별 하늘을 건드리지 않는다.

## 4. 남은 문제와 한계

- **Windows 실기: 미검증.**
  - 위 3절은 Codex 독립 검증용 준비다.
  - Windows GPU/WGL에서 실제로 그리는지, 파일 바이트가 같은지는 Windows에서 확인해야 한다.
  - CI Windows 작업은 생성기 바이트 = 고정 SHA와 거절 규칙만 확인한다. GL이 없어 그림 시험은 건너뛴다.
- 실제 그림 증거는 Linux(Mesa llvmpipe, 화면 없음)뿐이다. 게임 창 안에서 사람이 보는 탐사 화면은 이번 범위가 아니다. 자가 시험이 쓰는 렌더러는 탐사 화면과 같은 `EngineRenderer`다.
- 이 시험 기능은 첫 실제 묶음이 아니다.
  - 실제 묶음(권리 확인 완료)의 배포 경로는 따로 승인과 설계가 필요하다:
    - 배포 정책
    - 허용 목록
    - redistribution `APPROVED`
- 사용자가 지적한 `tools/body_glb_release_allowlist.py` 결함(빈 페이로드 통과, `_internal` 제거 뒤 중복)은 인수 검사 R2 브랜치에서 고쳤다. 이 브랜치(main 기준)에는 그 도구가 없다.
- 등록기 사용 파일 목록(`tests/test_body_assets.py`)에 새 파일 1개를 더했다. 이유는 커밋 메시지에 적었다.
