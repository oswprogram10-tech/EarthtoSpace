# M5-D 설치본 천체 모델 합성 시험 R3 (ETS-M5D-INSTALLED-BODY-SYNTHETIC-R3)

날짜: 2026-12-24 · 브랜치 `build/m5d-installed-body-slice-r3`
- 바탕: R2 `1e85cffbf6898506b7aade0ca8fe06819ab4ef92`에서 갈라졌고, 최신 main #73 `c88914e02e03a843f9659a3d1ff611026455a314`를 병합해 검증했다.
- PR·main 병합·RC·배포·기본 ON 없음.
- 실제 모델·커널 파일은 git에도 패키지에도 없다. 126개 배포 행은 그대로 PENDING이다.

## 한 줄 요약
독립 Windows 검수(R2 → #72 합성본, 실제 WGL/EXE 24/25 통과)가 HOLD로 남긴 **검수 도구 판정 3건만** 고쳤다.
- 게임 엔진, 등록기, 권리 규칙, 제품 동작은 바꾸지 않았다.
- 합성 파일 5개의 바이트도 R2와 같다.

## 1. 무엇이 바뀌었나
| HOLD | R2에서 일어난 일 | R3 |
|---|---|---|
| ① 복합 손상 | LOD1이 빠지고 **동시에** 예상 밖 파일이 있어도, fallback 줄이 성공(종료 0)이었다. 기대 문장이 거절 목록의 "어딘가에 들어 있으면" 통과였기 때문이다 | 기대값이 **정확한 거절 문장 목록(JSON)**이 되었다. 실제 거절 목록이 그 목록과 하나도 더하거나 빼지 않고 같을 때만 통과한다 |
| ② 모드 공백 | ` draw `(양쪽 공백)가 앞뒤 공백을 지운 뒤 draw로 돌았다 | `draw` / `fallback` / `off` 정확한 값만 받는다. 공백·대소문자가 다르면 종료 2로 거절하고, 아무것도 읽지 않고 사용자 자료도 만들지 않는다 |
| ③ compare | 상세 검사 하나가 실패해도, nonce가 달라도, 자동 LOD 그림 기록(그림 해시·그렸는지 여부·읽기 수·만료)이 빠져도 통과했다 | 아래 2절의 항목을 모두 확인한다 |

바뀐 파일(R2 대비):
- `build/body_slice_selftest.py`
  - 모드는 정확한 값만 받는다.
  - 기대값은 정확한 목록이어야 한다: 비어 있지 않고, 서로 다르고, 앞뒤 공백이 없어야 한다.
  - 검사 이름을 상수로 두고, 경우별 필수 검사 목록 `required_checks`를 둔다.
  - fallback 보고서에는 `expected_problems`가 들어간다(보고서 형식 `/3`).
- `tools/stage_body_slice_test.py`
  - `damage()`가 손상마다 정확한 거절 문장 목록을 돌려준다.
  - `compare`를 다시 썼고, `--nonce`·`--commit`이 필수다.
- `tests/test_m5d_body_slice.py`: 시험 99개 → 171개. 기존 "포함" 기대를 "같음"으로 바꾼 이유는 커밋에 적었다.
- 게임(`game/`), 설치 자기 검사 갈래(`build/installer_selftest.py`), CI 파일은 그대로다.

## 2. compare가 이제 확인하는 것
- **보고서 형식**
  - 필수 칸이 모두 있어야 한다(draw는 `credits`, fallback은 `expected_problems`까지).
  - 형식 `/3`, 합성 ID, 세레스.
- **신원**
  - 모든 보고서의 nonce와 빌드 커밋이 이번 실행 값과 같아야 한다.
  - EXE·STAGE_MANIFEST·표지 파일 SHA-256과 게임 상태 해시·저장 바이트가 모든 보고서에서 같아야 한다.
- **검사 결과**
  - 상세 검사가 **모두** `true`여야 하고, 같은 이름이 두 번 나오면 안 된다.
  - 경우별 필수 검사가 다 있어야 한다. 그린 경우에는 고정 검사 3개, 자동 검사 7개가 필요하다.
  - 보고서의 "통과"와 종료 코드가 맞아야 한다. NOT_RUN 허용 모드에서도 다른 검사는 모두 확인한다.
- **경우 구성**: draw와 off가 정확히 하나씩 있어야 한다. draw·off는 정확히 합성 파일만, fallback은 정확히 자기 기대 목록만 있어야 한다.
- **그림 기록 완전성**
  - 고정 level 0/1/2, 자동 7단계가 순서대로 있어야 한다. 각 단계에 거리, 단계, 선택기 종류, 그림 해시, 기존 그림 해시, 그렸는지 여부가 있어야 한다.
  - draw는 LOD 2/1/0과 자동 LOD를 모두 그렸어야 한다. 재진입 그림은 첫 근접 그림과 같아야 하고, 단계 변경 4번, 파일 읽기 3번, 만료 시 기존 그림이어야 한다.
  - off·fallback은 모든 프레임이 draw 보고서의 기존 그림과 같아야 한다.

## 3. 어떻게 확인했나 (수치)
### 3-1. R2 코드에서 세 HOLD 재현 → R3에서 거절
같은 입력을 각 판의 인터페이스로 넣었다:

| 경우 | R2 | R3 |
|---|---|---|
| LOD1 빠짐 + 예상 밖 파일, fallback | 종료 0(통과로 오판) | 종료 1, 정확한 기대 검사 실패, 그리기 안 함 |
| 모드 ` draw ` | 종료 0, 격리 검사 통과 | 종료 2, 거절 |
| compare: 상세 검사 1개 실패 | 문제 0개 | "detailed checks failed" |
| compare: nonce 다름 | 문제 0개 | "nonce … is not this run's" |
| compare: 자동 프레임의 그림 해시·그렸는지 여부 없음 | 문제 0개 | "lacks its pictures or draw flag" |
| compare: 자동 한 단계 안 그림 | 문제 0개 | "did not draw the expected LOD at every step" |
| compare: 읽기 수·만료 기록 없음 | 문제 0개 | 문제 2개 |
| compare: 정상 보고서 묶음 | 문제 0개 | 문제 0개(정당한 결과 유지) |

### 3-2. 시험
- `tests/test_m5d_body_slice.py`: **169 통과 / 2 건너뜀**(Windows 전용 2개).
  - 손상 12종 각각 "정확히 같은 목록".
  - LOD1 빠짐 + 다른 손상 6종이 동시에 있으면 어느 쪽 기대와도 다름.
  - 일부만 기대하면 실패.
  - 모드 9가지 변형 거절.
  - 기대값 형식 13가지 거절.
  - compare 단일 결함 31가지 각각 거절.
  - 정상 묶음은 통과.
  - NOT_RUN 모드에서도 상세 검사·nonce 확인.
  - CLI는 nonce·commit 필수.
- 빠른 시험 전체(main #73 병합본, `-m "not slow"`, 파일 279개를 하나씩): **6,535 통과 / 0 실패 / 138 건너뜀**.

### 3-3. 실제 Linux 패키지 EXE (main #73 병합본, llvmpipe EGL)
- 패키지: `7c1fb77`(R3 + main #73 병합). 일반 패키지는 GLB 0, 커널 0, staged 205개, PyYAML 0.
- 검사표 25줄: **24 PASS, 1 NOT_RUN(ADS: Linux에는 없음), 0 FAIL.** R2와 같은 결과를 더 엄격한 판정으로 얻었다.
  - fallback 11줄은 모두 정확한 목록이 일치했다(예: 대소문자 쌍 3줄 그대로).
  - C1 compare는 nonce·commit을 포함한 보고서 13개 모두 통과했다.
- 정당한 결과 유지:
  - 고정 LOD 2/1/0, 자동 level 0·1·1·2·0·0·2, 단계 변경 4번, 파일 읽기 3번, 만료 시 기존 그림.
  - 게임 상태 해시 `33cfd254…`, 저장 `eacd3d7a…`는 R2와 같다.
  - 배포 감사·GLB 허용 목록은 합성 GLB 3개만 거절했다.
- 같은 실제 EXE에서 HOLD 세 경우를 다시 확인했다:

| 경우 | 결과 |
|---|---|
| LOD1 빠짐 + `ceres/notes.txt`, LOD1만 기대 | 종료 1. 정확한 기대 검사가 실패하고 그리기는 하지 않음(실제 문제 2개 기록) |
| 모드 ` draw ` / `Draw` | 종료 2. 격리 검사 거절 |
| 모드 `"   "`(공백뿐) | 합성 모드가 아니라 일반 자기 검사로 돌고, 묶음 검사 실패로 종료 1(통과 아님) |
| 실제 보고서 13개 compare | 이번 nonce면 통과, 다른 nonce면 13개 모두 거절 |
| draw 보고서의 검사 하나 false / nonce 변경 / 자동 기록 삭제 | 각각 거절 |

### 3-4. CI (정확한 최종 SHA)
- **정확한 비교가 찾은 것(첫 CI `f657f12`, Windows pytest 1개 실패):**
  - 'manifest+파일 동시 수정' 손상 도구가 Windows에서 manifest를 텍스트 모드로 써서 줄 끝이 CRLF가 되었다. 그래서 크기가 1,629 → 1,685바이트로 바뀌어, 거절 이유가 "modified"가 아니라 "size"였다.
  - R2의 "포함" 판정은 이것을 못 봤다.
  - 도구가 모든 OS에서 같은 LF 바이트를 쓰도록 고치고, 크기 유지 시험을 하나 추가했다(시험 171개).
  - 게임·자기 검사 코드 문제는 아니다.
- 고친 뒤 `43d4cb4`:
  - CI(run 51496970115): **8/8 성공**.
  - Installer foundation(run 51496972904): **2/2 성공**.
    - Linux: 926 통과 / 12 건너뜀. native 그리기 시험도 CI Linux(EGL)에서 통과.
    - Windows: 912 통과 / 27 건너뜀. 패키지 파일 486개.
      - 일반 패키지: GLB 0, 커널 0, staged 205개. 합성 복사본을 돌린 뒤에도 원래 패키지는 그대로.
      - 실제 Windows EXE 검사표 19줄: **19 PASS**. 그리기 8줄은 GL 3.3이 없어 native NOT_RUN(종료 3)이고, 통과로 세지 않는다.
      - fallback 정확 목록 일치: junction 폴더, **ADS `lod0.glb:ets-extra:$DATA`**, 별칭, EXE 옆 사본, manifest+파일, LOD 맞바꿈.
      - G1~G7 종료 2, L1·L2 종료 1(아무것도 안 씀), 배포 거절은 합성 GLB 3개뿐, C1 compare(nonce·commit 포함) 통과.
- 최종 문서 판에서 다시 돈 결과는 최종 보고에 적는다(코드는 `43d4cb4`와 같음).

## 4. 남은 문제
- **Windows WGL 실제 그리기는 D: 실기에서만 확인된다.** GitHub Windows 실행기는 OpenGL 3.3이 없어 그리기 줄이 NOT_RUN(종료 3)이고, 통과로 세지 않는다. R2 독립 검수에서는 실제 WGL로 24/25가 통과했다. R3 판정으로 다시 돌려 달라.
- **공백뿐인 모드 값**(예: `"   "`)은 설치 자기 검사 갈래(`build/installer_selftest.py`, 이번 범위 밖)에서 합성 모드로 넘어가지 않고, 일반 자기 검사가 돈다. 합성 모드로 받아들이는 것은 아니다. 합성 파일이 있는 복사본에서는 일반 묶음 검사가 실패한다(아래 3-3 확인). 이 갈래를 고칠지는 다음 판단이다.
- 손상별 정확한 거절 문장 중 Windows에서만 생기는 것이 있다. junction 폴더와 ADS(`lod0.glb:ets-extra:$DATA`)는 Windows CI 줄에서 확인한다.
- 실제 모델 등록·배포 권리는 별도 작업이다.

## 5. 독립 Windows 검수(D:) 인계
```
git fetch origin build/m5d-installed-body-slice-r3
git checkout <최종 SHA>
.venv\Scripts\python -m pytest -q tests/test_m5d_body_slice.py
powershell -File build\build_windows.ps1 -Tool pyinstaller -Target stable
.venv\Scripts\python tools/stage_body_slice_test.py matrix --dist dist\stable_app --work D:\ETS-BodySliceR3\work --commit <최종 SHA> --summary D:\ETS-BodySliceR3\matrix.json
.venv\Scripts\python tools/stage_body_slice_test.py compare --nonce <BODY_SLICE_TEST_BUILD.json의 nonce> --commit <최종 SHA> D:\ETS-BodySliceR3\work\reports\D1-draw.json D:\ETS-BodySliceR3\work\reports\O1-off.json D:\ETS-BodySliceR3\work\reports\F-*.json
```
- `--allow-native-not-run` 없이 돌린다. 실제 GPU에서는 D1·O1·F 줄이 모두 native RUN이어야 한다.
- HOLD 세 경우 다시 보기:
  - 복사본에 손상 두 개를 직접 넣고 fallback 하나만 기대하면 종료 1이어야 한다.
  - 모드 ` draw `는 종료 2여야 한다.
  - 보고서의 검사 하나를 `false`로 바꾸거나, nonce를 바꾸거나, 자동 기록을 지우면 compare가 실패해야 한다.
- 끝나면 `D:\ETS-BodySliceR3\work`를 지운다. 공개하지 않는다.
