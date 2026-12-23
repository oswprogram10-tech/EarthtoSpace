# 천체 자료 설치본 인수 검사 R3 보고서 (2026-12-23)

브랜치 `build/installer-celestial-acceptance-r3`.
- 바탕: 최신 main `1e5a9e0`(PR #64)에 천체 자료 줄기(강화 R1 + 인수 검사 R2)만 얹었다.
- R3 보고서 가드(cross61)와 한 천체 시험 조각(body slice)은 섞지 않았다.
- PR·병합 없음. 게임 동작, 자료, 권리, 기본값 변경 없음. GLB 126개는 PENDING 그대로다.

## 0. 바탕 만들기 (`a48e7b4`)

천체 자료 변경분(cross61 `a17e243` → 인수 R2 `a95d291`)만 3-way로 main `1e5a9e0`에 적용했다. 그래서 R3 변경은 들어오지 않는다.
- 파일 비교 결과:
  - 1,593개는 main과 바이트가 같다.
  - 35개는 `a95d291`과 같다.
  - 손으로 합친 파일은 3개다.
- 손으로 합친 파일:
  - `tools/audit_release_payload.py`: 천체 자료판에서 R3의 개발용 패키지 검사 부분만 뺐다(main에는 없는 기능).
  - `installer-foundation.yml`: 천체 자료 시험 목록과 S32/GLB 단계는 넣었다. R3의 시험 파일 2개, 개발용 패키지 로그 단계, 보고서 가드 업로드 조건은 넣지 않았다. main의 `always()` 업로드는 그대로다.
  - `docs/HANDOFF.md`: main의 최신 줄과 천체 자료 4줄. R3 cross61 줄은 넣지 않았다.
- R3 전용 파일 3개는 없다: guard self-test 워크플로, 시험 2개.
- `build_windows.ps1`, `pyproject.toml`, `ci.yml`은 main 판 그대로다.
- 설치 시험 14개 파일: 537 통과.

## 1. 무엇이 바뀌었나

### P1. 보고서 칸끼리의 모순을 거절 (`tools/ci_celestial_acceptance.py`)

Windows 독립 검수(D:)가 실제로 맞는 full 보고서에서 칸 하나만 고쳐 보았다. 다음 네 가지가 각각 PASS였고, `--replay`도 종료 코드 0이었다:
- 기본 파일 상태를 HASH로.
- 상태 코드 지우기.
- 위성 스위치 끄기.
- 날짜별 합계를 "observed 19"로.

이제 `evaluate()`가 `sky_case_contract()`도 돌린다.
- **칸 목록이 정확해야 한다.** 하늘 경우 칸과 날짜 줄 칸이 빠져도, 모르는 칸이 있어도 거절한다. 형식(참/거짓, 글, 표)도 본다.
- **경우마다 정해진 값**:

  | 경우 | 커널 폴더 | 위성 폴더 | 스위치 | 상태 코드 |
  |---|---|---|---|---|
  | `none` | 없음 | 없음 | - | `DIR_NOT_SET` |
  | `base` | 있음 | - | 꺼짐 | `READY` |
  | `full`·`sat-missing`·`sat-rejected` | 있음 | 있음 | 켜짐 | `READY` |
  | `base-missing` | 있음 | - | - | `FILE_MISSING` |
  | `base-bad` | 있음 | - | - | `SIZE`/`HASH` |
  | `pair-mismatch` | - | - | 켜짐 | `READY` 또는 `DIR_NOT_SET` |

  "-"는 그 경우가 정하지 않는 값이다.
- **서로 맞아야 하는 값**:
  - 상태 코드와 파일 4개 상태가 같은 이야기를 해야 한다. 예: `READY`이면 모두 `OK`, `DIR_NOT_SET`이면 모두 `UNCHECKED`.
  - 기본 천체력 이유 글: 게임의 `game/sky/status.reason`으로 다시 만들어 비교한다.
  - 위성 상태와 그 글: 게임 규칙(스위치 → 기본 자료 → 위성 폴더)으로 다시 정해 비교한다. FAILED라면 `SkyDataUnavailable`까지 정확히 같아야 한다.
  - 위성 파일 표: OPEN이면 위성 커널 5개와 `pck00011.tpc`가 정확히 있어야 한다. 아니면 비어 있어야 한다.
  - 위성 계열 수(`families`): 게임에 든 목록에서 다시 계산한다.
  - 날짜마다:
    - 근거 합계는 위성마다의 단어를 다시 센 값이어야 한다. `observed`는 나올 수 없다.
    - 그린 위성 + 거절된 위성 = 19개(OPEN일 때).
    - 날짜별 천체 수 = 기본 10개(자료가 있을 때) + 그린 위성 수.
  - `pair-mismatch`: `base_present` = 상태 `READY` = 커널 폴더 지정.
- **`sky_metadata`**: 정확히 정책 고정값의 짝(SHA-256 두 개, 천체 32, 파일 8)이어야 한다. `pair-mismatch`에서는 정확히 `ManifestError` 거절이어야 한다.

### P2. STAGE_MANIFEST.json은 한 곳만 (`build/installer_selftest.py`, `tools/installed_metadata_pair_check.py`)

세 곳이 서로 다른 곳을 먼저 보고 있었다.
- 자가 시험의 묶음 검사: `_internal`을 먼저.
- 빌드 신원: EXE 옆을 먼저.
- 짝 검사: EXE 옆, 다음으로 짝 폴더.

그래서 EXE 옆에 후보의 목록, `_internal`에 옛 `3b0a332` 목록이 있는 실제 EXE 복사본이 하위 검사 20개를 모두 통과했다.

이제 `stage_manifest_choice()` 하나만 쓴다.
- **EXE 옆의 정확한 이름 `STAGE_MANIFEST.json`만** 인정한다.
  - `build_windows.ps1`이 놓는 곳이고, `build/numba_cache.py`도 같은 파일을 안정판 표식으로 쓴다.
- 다른 곳의 사본이나 다른 철자는 바이트가 같아도 거절한다:
  - `_internal` 안의 사본.
  - 다른 대소문자, 다른 구분자, 덧붙은 이름, 같은 이름의 폴더, 링크.
- 없으면 거절한다.
- 자가 시험의 묶음 검사, 빌드 신원, 짝 검사가 모두 이 결과를 쓴다. 짝 검사는 더 이상 짝 폴더에서 목록을 찾지 않는다.
- `--stage-manifest`를 직접 주어도 폴더 안의 사본·별칭은 거절한다.

CI 패키지 단계에 두 줄을 더했다(`ci_celestial_acceptance.py --dist`, 실제 EXE).
- **M2**: `_internal`에 같은 목록을 하나 더 둔 복사본.
  - 기대: 종료 1, 묶음 검사만 실패, 둘째 사본의 이름.
- **M3**: 목록이 `_internal`에만 있는 복사본.
  - 기대: 종료 1. 묶음 검사와 Numba 캐시 검사 두 개만 실패. 같은 파일이 안정판 표식이라, 없으면 게임이 캐시를 쓰지 않기 때문이다. 기존 동작이다.
  - 빌드 신원에는 커밋이 없다.

### 시험

`tests/test_installer_acceptance_evidence_r3.py`: 119개.
- 이 가운데 처음 113개를 옛 코드(`a48e7b4`, 즉 a95d291 코드)에서 돌리면 95개가 실패한다.
  - D:가 고친 네 가지(HASH ×4, 상태 코드·상태 삭제, 스위치 끄기, 날짜별 observed ×5)는 모두 옛 코드에서 통과하던 것이다.
  - 옛 코드도 이미 잡던 고침 17개는 지킴 시험으로 남겼다.
- 나중에 더한 6개(실제 거절 보고서 재판정 5개, 소문자 이름 바꾸기 1개)는 이번 빌드와 Windows CI에서 나온 것이다.
- 실제 보고서 11개(`tests/data/acceptance_r2_reports`)는 새 계약에서도 모두 PASS다. 기존 거절 시험도 그대로 통과한다.
- 새 실제 거절 보고서 6개(`tests/data/acceptance_r3_reports`, 경로만 가림):
  - M2, M3.
  - D:의 쌍둥이 배치 양방향 × `none`/`full`.
  - 모두 실제 EXE가 묶음 검사로 거절했다. 빌드 신원은 양방향 모두 묶음 검사와 같은 목록(EXE 옆)을 가리킨다.

Windows CI에서 처음에 시험 5개가 실패했다(`582b937`). 원인은 시험 쪽이다. Windows는 파일 이름의 대소문자를 구분하지 않아서, `STAGE_MANIFEST.json` 옆에 `stage_manifest.json`을 쓰면 같은 파일을 덮어쓴다. 그래서 두 이름을 나란히 둔 경우는 대소문자를 구분하는 파일 시스템에서만 돌린다. Windows에서는 "다른 대소문자 이름만 있음"(거절됨, Windows에서도 통과)과 "소문자로 이름 바꾸기"(새로 추가)로 확인한다. 검사 코드는 바꾸지 않았다.

기존 시험에서 바꾼 것은 하나다. `test_installer_celestial_acceptance.py`의 mismatch 묶음 검사 시험이 목록을 앱 폴더(`_internal` 자리)에 두고, 설치 폴더는 Python bin 폴더로 남겨 두었다. 이 배치가 바로 이번에 거절하는 배치다. 그래서 설치 폴더를 목록이 있는 폴더로 바꿨고, 기대값 네 개는 그대로다.

## 2. 어떻게 확인했나

- 설치 시험 15개 파일: 650 통과(`66977f9`), 바꾼 파일 재실행 238 통과 / 7 건너뜀.
- 실제 패키지 빌드(Linux PyInstaller 6.22.3, `66977f9`):
  - 단계 205개.
  - 11개 경우 모두 새 계약으로 PASS:
    - none 0 OFF, base 10 OFF.
    - full ×3: 29/19 OPEN.
    - jup365 없음 25/15, ura184 손상 24/14.
    - moon_pa 없음 0 NO_BASE, pck00011 손상 0 OFF.
    - 짝 불일치: 커널 있음 10 FAILED, 커널 없음 0 NO_BASE.
  - 기대를 틀리게 준 3개는 FAIL.
  - CI 줄: P1·N1·M1·M2 PASS. M3은 처음 판정에서 Numba 검사 때문에 FAIL이었고, 규칙을 고친 뒤 같은 보고서를 다시 판정해 PASS.
  - D:의 쌍둥이 배치: 양방향, `none`과 `full` 모두 종료 1, 묶음 검사만 실패.
- 빠른 시험 전체(파일 262개를 하나씩): 5,283 통과 / 0 실패 / 132 건너뜀.
- CI(`606b7ee`):
  - CI 8/8 성공(run 51344087698).
  - 설치 기초 CI 성공(run 51344091052):
    - Linux 648 통과 / 8 건너뜀.
    - Windows 639 통과 / 18 건너뜀. 건너뜀에는 대소문자를 구분하지 않는 파일 시스템이라 건너뛴 경우가 들어 있다.
    - Windows 패키지 486개 파일, 단계 tree `26de7e55…`.
    - 패키지 줄: P1, N1, M1, M2, M3 모두 PASS(실제 Windows EXE). M3은 Windows에서도 묶음 검사와 Numba 캐시 검사 두 개만 실패했다.
    - 설치 줄: I1, N2, U1 PASS.
- 처음 설치 기초 CI(`582b937`)는 Windows 시험 단계에서 실패했다(아래 "시험" 절의 대소문자 문제). 고친 뒤 위와 같이 통과했다.

## 3. 패키지 파일 수 484 대 486

CI의 실제 파일 목록 두 개(`stable-dist-SHA256SUMS.txt`)를 비교했다.
- `a95d291` 설치 CI run 51304431938: 486개. 목록 SHA-256 `3b2050e6…`.
- main 기반 조각 CI run 51320625806: 484개.
- 486개 목록 = 484개 목록 + 정확히 두 파일: `_internal/assets/sky/s32_source_catalog.json`, `s32_ext_manifest.json`.
  - 빠진 파일은 양쪽 모두 없다.
  - 바이트가 다른 것은 빌드마다 다른 파일뿐이다: EXE, STAGE_MANIFEST, base_library.zip, egg-info, numpy RECORD, setuptools Lorem.
- 그래서 CI의 486은 단계 자산 205개(main 203 + S32 2)와 맞다.
- D:의 패키지가 205개 자산을 맞게 가졌는데 484개라면, 자산이 아닌 파일 두 개가 CI와 다르다.
  - 그 목록 없이는 원인을 말할 수 없다. 결함이라고 주장하지 않는다.
  - 확인 방법: D:의 `dist\stable_app`에서 CI와 같은 형식의 목록을 만들어, run 51304431938의 `installer-foundation-windows` 산출물 안 `stable-dist-SHA256SUMS.txt`와 경로만 비교한다.

```powershell
$d = 'D:\<빌드>\dist\stable_app'
Get-ChildItem $d -Recurse -File | ForEach-Object { $_.FullName.Substring($d.Length + 1).Replace('\', '/') } | Sort-Object > D:\ets-paths-local.txt
Get-Content D:\<내려받은 산출물>\stable-dist-SHA256SUMS.txt | ForEach-Object { ($_ -split '  ', 2)[1] } | Sort-Object > D:\ets-paths-ci.txt
Compare-Object (Get-Content D:\ets-paths-ci.txt) (Get-Content D:\ets-paths-local.txt)
```

## 4. Windows 확인 순서 (D:만, 새 작업 폴더)

1. 이 브랜치의 정확한 SHA로 `build/build_windows.ps1 -Target stable -SkipTests -SkipInstaller`를 실행한다.
2. `python tools/ci_celestial_acceptance.py --dist dist\stable_app --out <보고서 폴더>`
   - 기대: P1, N1, M1, M2, M3 모두 PASS.
3. 공식 커널 경우들: 검사표 4장. 각 보고서를 `--replay`로 판정해 `PASS (official-kernels)`를 확인한다.
4. 고친 보고서 확인: 맞는 full 보고서 사본에서 칸 하나를 고친 뒤 `--replay` → 종료 1. 예: `kernel_status.files.de440.bsp`를 `HASH`로.
5. 쌍둥이 확인:
   - EXE 옆에 후보 목록, `_internal`에 옛 목록을 둔 복사본의 자가 시험 → 종료 1, 묶음 검사 실패. 반대 방향도 같다.
   - `python tools/installed_metadata_pair_check.py <복사본>` → DIFFERENT, "second STAGE_MANIFEST copy or alias".

## 5. 남은 것

- 공식 커널이 필요한 경우들은 Windows 실기에서 확인하지 않았다(미검증). CI의 Windows는 커널 없는 줄만 돈다. Windows 독립 확인이 필요하다.
- M3에서 Numba 캐시 검사가 함께 실패하는 것은 기존 표식 규칙 때문이다. Linux 실제 빌드와 Windows CI 패키지에서 확인했다.
- 484/486: CI 쪽 설명은 위와 같다. D: 쪽 차이 두 파일은 D:의 목록이 있어야 알 수 있다.
- R3 보고서 가드와 body slice는 이 브랜치에 없다. 공통/설치 쪽 병합을 기다린 뒤 최신판 위에 다시 올려야 한다.
