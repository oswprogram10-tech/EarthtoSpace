# M5-D 설치본 천체 모델 합성 시험 R2 (ETS-M5D-INSTALLED-BODY-SYNTHETIC-R2)

날짜: 2026-12-23 · 브랜치 `build/m5d-installed-body-slice-r2` (main #70 `3b1d682` 위, 별도 후보)
PR·main 병합·RC·배포·기본 ON 없음. 실제 모델·커널 파일은 git에도 패키지에도 없음. 126개 배포 행은 그대로 PENDING.

## 한 줄 요약
실제 42개 모델을 넣기 전에, **설치된 게임 안의 "정식 자리"에 합성 세레스 모델 3단계를 놓고, 진짜 EXE가 그 파일을 정확히 검사하고 그리는지** 시험하는 바탕을 만들었다. 게임 코드는 한 줄도 바꾸지 않았다.

## 1. 바탕과 범위
- 바탕: main #70 `3b1d682546c84a957d9a87a8633d08ea0ec1acc5` (tree `0ca26ae019761c2451ad5758467ae7a1883e943a`).
- R1(`3ed1bb1`, 문서 `1a0d79e`)에서 **골라서만** 가져왔다: 합성 파일 생성기, 복사본 도구, 시험, 설치 CI 단계.
- R1의 엔진·`session.py`·`body_models.py` 변경은 **가져오지 않았다.** 그래서 일반 실행에는 새 갈림길이 없다.
- main 대비 바뀐 파일은 요청한 6개 + 보호 시험 한 줄 + 문서다(`game/` 아래 0개):

| 파일 | 내용 |
|---|---|
| `build/body_slice_selftest.py` (새 파일) | 합성 모델 공급자, 정확한 파일 검사, 격리 모드 확인, 고정·자동 단계 그리기, 저장 확인 |
| `build/installer_selftest.py` (+5줄) | `EARTHTOSPACE_SELFTEST_BODY_SLICE`일 때 위 모듈로 넘기는 갈래 하나뿐 |
| `tools/body_slice_fixture.py` | 합성 파일 5개 생성(GLB 3개는 R1과 바이트 동일) |
| `tools/stage_body_slice_test.py` | 일회용 복사본 만들기, 일부러 망가뜨리기, 되돌리기, 실제 EXE 검사표, 비교 |
| `tests/test_m5d_body_slice.py` | 시험 99개(Windows 전용 2개는 Linux에서 건너뜀) |
| `.github/workflows/installer-foundation.yml` | 두 작업에서 시험 실행. Windows는 패키지 복사본으로 검사표 실행, 원래 패키지가 그대로인지 확인 |
| `tests/test_body_assets.py` (+1줄, 주석 3줄) | 등록기를 쓰는 파일 목록(정확히 같아야 하는 보호 시험)에 새 자기 검사 모듈을 이름으로 추가. R1도 같은 방식이었다. 우회 import로 숨기지 않으려고 명시했다 |

## 2. 무엇이 바뀌었나
### 2-1. 파일은 정식 자리에, 바이트는 코드에 고정
- 합성 GLB 3개의 자리는 `_internal/assets/bodies/glb/ceres/lod0.glb`, `lod1.glb`, `lod2.glb`다. 배포 목록 `build/body_glb_release_manifest.json`의 세레스 `payload_path`와 정확히 같다(시험으로 확인).
- 합성 manifest와 안내문은 `assets/bodies/glb/ets-synthetic-slice/`에 둔다. 복사본 EXE 옆에는 `BODY_SLICE_TEST_BUILD.json`을 둔다.
- 파일 5개의 크기와 SHA-256은 manifest가 아니라 코드(`FILES`)에 따로 고정돼 있다. 그래서 파일과 manifest를 **같이** 고쳐도 거절된다.

| 파일 | 바이트 | SHA-256 앞부분 |
|---|---:|---|
| ceres/lod0.glb | 46,776 | `bda227b4…` (R1과 같음) |
| ceres/lod1.glb | 12,972 | `3647f3a3…` (R1과 같음) |
| ceres/lod2.glb | 4,516 | `f7631467…` (R1과 같음) |
| ets-synthetic-slice/body_assets_manifest.json | 1,629 | `ec20e379…` |
| ets-synthetic-slice/SYNTHETIC_TEST_ONLY.md | 638 | `6df620f6…` |

### 2-2. 격리 모드: 모두 정확해야 켜진다
아래 조건 중 하나라도 어긋나면 종료 코드 2로 거절한다. 거절할 때는 아무 파일도 읽지 않고, 사용자 자료도 만들지 않는다.
- 모드: `EARTHTOSPACE_SELFTEST_BODY_SLICE` = `draw` / `fallback` / `off`.
- 스위치: draw·fallback은 `ETS_M5D_BODY_RENDER=1`, `ETS_M5D_BODY_SLICE_TEST=ETS-M5D-BODY-SLICE-SYNTH-01`(대소문자·공백 하나도 다르면 거절). off는 둘 다 없어야 한다.
- 빌드 신원: `EARTHTOSPACE_SELFTEST_NONCE`와 `ETS_M5D_BODY_SLICE_BUILD`가 `BODY_SLICE_TEST_BUILD.json`의 nonce·빌드 커밋과 같아야 한다. 그 빌드 커밋은 `STAGE_MANIFEST.json`의 source_commit과 같아야 한다. 표지 파일의 EXE·STAGE_MANIFEST SHA-256도 실제 파일과 같아야 한다.
- 사용자 자료: 따로 지정한 폴더여야 하고, 패키지 폴더와 서로 안에 들어 있으면 안 된다.
- 섞인 설정 거절: 외부 모델 폴더(`ETS_M5D_BODY_ASSETS`, `EARTHTOSPACE_BODY_ASSET_DIR`, `_MANIFEST`), 하늘 커널·위성 설정, 다른 하늘 경우, `ALLOW_REAL`.

### 2-3. 거절하는 것
- 정확한 파일 검사: 빠진 파일, 남는 파일·폴더, 대소문자만 다른 쌍, 별칭 같은 이름(`LOD0~1.GLB`, 끝의 점·공백, `:`), 링크·junction·reparse point, NTFS 대체 데이터 스트림(ADS), 패키지 어디든 다른 곳의 모델 파일이나 같은 이름 사본(EXE 옆의 `assets/` 포함).
- 정확한 파일을 통과한 뒤에도 게임의 등록기(`game.body_assets`)가 그대로 다시 확인한다. pin까지 위조했다고 가정한 시험에서도 다음을 모두 거절했다:
  - 경로: 절대 경로, 드라이브 문자, UNC, ADS, `..` → `PATH_UNSAFE`
  - 단계 맞바꿈 → `LOD_MISMATCH`, 같은 파일 두 번 → `FILE_DUPLICATE`, 크기 글자 → `SIZE_UNCONFIRMED`
  - 권리: 만료 → `RIGHTS_EXPIRED`, 철회 → `RIGHTS_UNCONFIRMED`, 보류 → `RIGHTS_UNCONFIRMED`, 안내문 digest 불일치 → `RIGHTS_DOC_MISMATCH`
  - 거짓 권리: `redistribution APPROVED`나 다른 승인 문구 → "합성 기록이 아님", 다른 묶음 추가 → 거절

### 2-4. 그리는 방법
- 합성 공급자는 `ModelSource`를 이어받은 시험 전용 클래스다. `model_view.inspection_frame`·`frame.build_frame`의 `models` 인자로 직접 넘긴다.
  - ceres의 합성 기록 하나만 받는다(재배포 `SYNTHETIC_TEST_ONLY`, 승인 `NONE`).
  - 그다음 `ModelSource`의 기존 확인(권리 재확인, 공급자 토큰, 실패 시 기존 그림)을 그대로 거친다.
  - 게임 자신의 경로(`session._model_source` → `ModelSource.from_env`)는 #70 그대로다. 같은 환경에서 확인해도 세레스 단계를 하나도 내주지 않는다(packaged = release=True, 외부 폴더 OFF).
- **고정 단계**: `inspection_frame`(강제 선택기)으로 engine level 0/1/2 → 파일 LOD 2/1/0. 보고서에 "forced, not automatic"이라고 적는다. 자동이라고 부르지 않는다.
- **자동 단계(따로)**: 실제 선택기(`frame.BODY_LOD_PX` 160/700px, 히스테리시스 15%)로 먼 곳 → 중간 → 히스테리시스 구간 → 가까운 곳 → 먼 곳 → 구간 → 재진입을 차례로 그린다.
- **cold / warm**: 파일마다 처음 한 번만 읽고 다시 쓴다.
- **그리는 중 무효화**: 권리 날짜가 지나면 다음 재확인(2초 제한)에서 모델을 내리고, 같은 프레임이 기존 그림과 픽셀까지 같아진다.
- GL context가 없으면 `NOT_RUN`(종료 코드 3)이고, 절대 PASS가 아니다.

### 2-5. 기존 안전장치 유지
- #70의 엄격한 STAGE_MANIFEST 규칙(EXE 옆 정확한 이름 하나, `_internal` 우선 없음)과 R4 조기 배치 거절은 그대로이고, 합성 모드보다 먼저 돈다.
  - M3(`_internal`에만 manifest)와 쌍둥이 사본은 합성 스위치를 다 켜도 종료 1, 검사 2개로 끝나고, 아무 곳에도 아무것도 쓰지 않는다.
- 다음은 건드리지 않았다(변경 파일 0): #66 가드, PyYAML·개발용 제외, #69 닫기 직전 저장, 하늘 경우 0/10/29/25 인수 규칙.
- 세레스는 42개 목록 천체지만, 날짜 하늘 10개(기본)나 29개(기본 + 위성 19)에는 없다. 합성 그림은 "목록 천체를 1 AU에서 보는 검사 화면"이고 날짜 위치가 아니라고 보고서에 적는다.

## 3. 어떻게 확인했나 (수치)
### 3-1. 시험
- `tests/test_m5d_body_slice.py`: **97 통과 / 2 건너뜀**(ADS 2개는 Windows 전용).
- 설치 시험 19개 파일 전체(R2·R3·R4 인수 포함): 모두 통과. 예: R3 119, metadata hardening 125, lifecycle 60, 본 시험 97.
- 빠른 시험 전체(`-m "not slow"`, 파일 270개를 하나씩): **6,154 통과 / 0 실패 / 136 건너뜀**(커널 폴더 없이 실행). 처음에는 `test_body_assets`의 등록기 사용 파일 보호 시험 1개가 새 모듈 때문에 실패했다. 목록에 이름을 명시한 뒤 209 통과.

### 3-2. 실제 Linux 패키지 EXE (`612639f`, PyInstaller one-folder, llvmpipe EGL)
- 일반 패키지: GLB 0, 커널 0, staged 파일 205개.
- 검사표 25줄: **24 PASS, 1 NOT_RUN(ADS: Linux에는 없음), 0 FAIL.**

| 줄 | 결과 |
|---|---|
| D1 draw | 종료 0, 검사 20개 모두 통과, native RUN |
| O1 off | 종료 0, 검사 16개, 모든 프레임이 draw의 기존 그림과 같음 |
| F 손상 11종 | 각각 정확한 이유로 거절되고 기존 그림. 종류: 빠짐, 1바이트, 크기, LOD 맞바꿈, 파일+manifest 동시 수정, 안내문 수정, 다른 천체 자리, 8.3 별칭, 대소문자 쌍, EXE 옆 사본, 링크 폴더 |
| G 격리 거절 7종 | 종료 2(약 2초, 아무것도 읽지 않음). 종류: 외부 폴더 섞임, 하늘 경우 섞임, 스위치 값 다름, 그리기 스위치 꺼짐, nonce 다름, 빌드 다름, off에 스위치 |
| L1 M3 / L2 manifest 쌍둥이 | 종료 1, 검사 2개(조기 정지, "loaded: nothing"). 작업 폴더·사용자 자료·LOCALAPPDATA·HOME·XDG·TEMP·패키지 모두 그대로 |
| R1 배포 거절 | 배포 감사와 GLB 허용 목록이 **정확히 합성 GLB 3개만** 거절 |
| C1 비교 | 모든 보고서의 EXE·상태 해시·저장 바이트가 같고, off·fallback 그림이 draw의 기존 그림과 같음 |

D1의 숫자:
- 고정 level 0/1/2 → LOD 2/1/0. 각자의 색(파랑·초록·빨강)이고, 덮인 픽셀은 12,420 / 12,884 / 13,040.
- 자동 run:

| 거리(반지름 배) | 투영 크기(px) | 선택된 level | 그린 LOD |
|---:|---:|---:|---:|
| 10 | 35.3 | 0 | 2 |
| 2 | 203.0 | 1 | 1 |
| 2.6 | 146.5 | 1 (히스테리시스로 유지) | 1 |
| 1.1 | 767.4 | 2 | 0 |
| 10 | 35.3 | 0 | 2 |
| 2.6 | 146.5 | 0 (유지) | 2 |
| 1.1 | 767.4 | 2 (재진입 그림이 첫 근접 그림과 같음) | 0 |

- 단계 변경 4번, 파일 읽기 3번(cold 뒤 warm).
- 만료 뒤에는 모델이 없고, 그림이 기존 그림과 같고, live key 0개, 등록기 이유 `RIGHTS_EXPIRED`.
- 게임 상태 해시 `33cfd254…`, 저장 `eacd3d7a…`: draw·off·fallback 모두 같다.

### 3-3. 이번에 찾아서 고친 것(정직하게 적음)
- 첫 검사표에서 **EXE 옆 사본(F-twin-top)** 줄이 실패했다. 묶음 검사가 "EXE 옆에 assets/ 사본"도 정확히 알렸는데, 내 규칙이 그 문장을 몰랐다. 규칙을 "staged 배포 파일이 빠지거나 바뀌지 않았고, 모든 발견이 합성 파일이나 그 사본"으로 고쳤다(커밋 `612639f`에 이유를 적음).
- native로 그린 줄은 모두 `XDG_CACHE_HOME/mesa_shader_cache`에 파일을 남겼다(13줄, 21~26개). Mesa GL 드라이버가 스스로 쓰는 셰이더 캐시이고, 보통 게임을 해도 생긴다.
  - 숨기지 않으려고 드라이버 캐시를 끄지 않았다.
  - native로 그린 줄에 한해 이 폴더의 새 파일만 따로 세어 보고(`driver_shader_cache_files`)하고, 다른 곳에 남은 것은 그대로 실패로 둔다.
- 내 로컬 Linux 빌드 스크립트에 PyYAML 제외가 빠져 있어, 배포 감사가 `_yaml.so`를 찾아냈다. 공식 `build_windows.ps1`처럼 제외를 넣어 다시 빌드했다. 제품 문제는 아니고, 감사가 제 역할을 한 것이다.

### 3-4. CI (정확한 SHA `687a9d0`, 코드는 이 보고서 판과 같음)
- CI(run 51457785456): **8/8 성공**.
- Installer foundation(run 51457788946): **성공**.
  - Linux: 854 통과 / 12 건너뜀. 본 시험의 native 그리기 시험도 CI Linux(EGL)에서 통과했다.
  - Windows: 840 통과 / 27 건너뜀. 패키지 파일 486개.
    - 일반 패키지: **GLB 0, 커널 0, staged 205개**. 합성 복사본을 돌린 뒤에도 **원래 패키지는 그대로**(파일 해시 목록 동일).
    - 실제 Windows EXE 검사표 19줄: **19 PASS**(그중 그리기 줄 8개는 "native NOT_RUN", 종료 3).
      - GitHub Windows 실행기에는 OpenGL 3.3이 없다(`glCreateContextAttribsARB not found`). 그래서 그리기는 미검증이고, PASS로 세지 않는다.
      - Windows에서만 되는 확인은 실제로 됐다: **junction 폴더(F-linked-folder)와 ADS(F-ads)가 정확한 이유로 거절**됐다. Windows pytest의 ADS 목록 시험·junction 시험도 통과했다.
      - 격리 거절 G1~G7은 종료 2. M3·쌍둥이 L1·L2는 종료 1이고 아무것도 안 썼다. 배포 감사·GLB 허용 목록이 합성 GLB 3개만 거절했다(R1).
    - Windows에서 건너뛴 본 시험: 대소문자 쌍·끝 점/공백(Windows 파일 시스템이 허용하지 않음), 파일 symlink(권한 필요, junction 줄이 대신 확인), GL 시험 3개(GL 3.3 없음).

## 4. 남은 문제
- **Windows WGL 실제 그리기는 미검증이다.** GitHub Windows 실행기는 OpenGL 3.3이 없어서 CI는 `--allow-native-not-run`으로 돌리고, 그리기 줄을 NOT_RUN으로 기록한다(PASS로 세지 않음). D:의 실제 GPU에서는 이 옵션 없이 돌려야 한다.
- junction·ADS 거절은 Windows CI에서 실제 EXE로 확인했다(위 3-4). 실제 GPU 위의 그리기와 함께 D:에서 한 번 더 확인하면 좋다.
- 합성 manifest의 권리 기록은 등록기 규칙상 `status: CONFIRMED`를 가진다.
  - 뜻은 "이 저장소에서 만든 구 모양"뿐이다. 재배포는 `SYNTHETIC_TEST_ONLY`, 승인은 `NONE`이다.
  - 게임의 패키지 경로는 `APPROVED`만 받으므로 이 기록으로는 절대 그리지 않는다. 이 기록은 일회용 복사본에만 있다.
  - 이 표현이 괜찮은지는 독립 검수가 판단할 몫이다.
- 실제 모델 등록·배포 권리는 별도 작업이다. 이번 작업은 결정한 것이 없다.

## 5. 독립 Windows 검수(D:) 인계
저장소 venv(빌드와 같은 판)에서, PowerShell로:
```
git fetch origin build/m5d-installed-body-slice-r2
git checkout <최종 SHA>
.venv\Scripts\python -m pytest -q tests/test_m5d_body_slice.py
powershell -File build\build_windows.ps1 -Tool pyinstaller -Target stable
.venv\Scripts\python tools/stage_body_slice_test.py matrix --dist dist\stable_app --work D:\ETS-BodySliceR2\work --commit <최종 SHA> --summary D:\ETS-BodySliceR2\matrix.json
```
- `--allow-native-not-run` 없이 돌린다. 실제 GPU에서 D1·O1·F 줄이 모두 native RUN이어야 한다.
- 같은 결과여야 할 것: 고정 LOD 2/1/0, 자동 level 0·1·1·2·0·0·2, 파일 읽기 3번, 만료 시 기존 그림.
- 끝나면 `D:\ETS-BodySliceR2\work`를 지운다. 공개하지 않는다.
