# 설치 프로그램 보고서 가드 R3 — 개발용 PyYAML이 설치 파일에 들어가던 문제

브랜치 `build/installer-report-guard-r3-cross54` — 최신 main `9c8e859`(#54)에서 분기하고 R2 `45eeb43`을 보통 병합했다.
main 병합·PR·RC·배포 없음. 게임 코드, 자산·권리 설정, 실제 사용자 자료는 바꾸지 않았다.

## 1. 무엇이 문제였나

- R2는 `tests/test_installer_ci_report_guard.py`(워크플로 YAML을 읽는 시험)를 위해 PyYAML을 **개발용**(`pyproject` `[dev]`)으로 추가했다.
- 설치 프로그램 CI의 Windows 작업은 `pip install -e ".[dev]"`를 한 `.venv`로 PyInstaller 빌드를 한다.
- `numba.core.config`와 `numpy.__config__`는 PyYAML이 **설치돼 있으면** `import yaml`을 한다(없으면 그냥 넘어감).
  그래서 PyInstaller가 PyYAML을 같이 묶었다.
- 독립 검토 B가 R1·R2의 실제 Inno Setup 설치 파일 목록을 비교했다. 새로 생긴 바이너리는
  `_internal/yaml/_yaml.cp312-win_amd64.pyd` 하나였다.
  - CI 결과물로 다시 확인한 값: R1 484개 → R2 485개. 추가된 것은 위 파일 하나(252,416 바이트).
  - 바뀐 파일은 EXE(PyYAML 모듈 17개가 EXE 안에 묶임)와 이 프로젝트의 패키지 정보 3개다. 아래 4절에 따로 적었다.
- 이전 assertion은 빌드 스크립트 글자만 읽었다(`hidden-import`에 yaml이 없는지). 실제로 만들어진 파일은 보지 않았다.
  그래서 설치 프로그램 CI 세 경로(분리 / 포함 / 안쪽)가 모두 통과했는데도 이 문제를 막지 못했다.

## 2. 재현과 판정 (리눅스, PyInstaller 6.22.3, 같은 빌드 옵션)

| 빌드 환경 | 결과 파일 | EXE 안 모듈 | yaml 파일 | yaml 모듈 |
|---|---|---|---|---|
| `.[dev]` 설치(PyYAML 있음), 제외 없음 | 378 | 1566 | 1 (`_internal/yaml/_yaml…so`) | 17 |
| `.[dev]` 설치, `--exclude-module yaml --exclude-module _yaml` | 377 | 1549 | 0 | 0 |
| PyYAML을 지운 환경, 제외 없음 | 377 | 1549 | 0 | 0 |

- 제외 옵션으로 만든 결과는 PyYAML이 없는 환경의 결과와 **파일 이름 목록과 모듈 목록이 똑같다**.
  다른 것은 빠지지 않았다.
- PyYAML을 불러오는 곳은 `numba.core.config`(선택적: `.numba_config.yaml`), `numpy.__config__`(선택적: 설정 출력),
  그리고 `numba.tests.support`뿐이다. `game/`과 `build/`에는 yaml을 쓰는 곳이 없다(시험으로 고정).
  → **게임 실행에는 필요 없다. 개발(시험) 전용이다.**
- 제외한 빌드에 승인 자산 스테이징을 넣고 패키지 자가 시험(`EARTHTOSPACE_SELFTEST`)을 돌렸다.
  - 결과: 18개 점검 모두 통과(3개 시나리오 자료, 번들 = 스테이지 목록, Numba 캐시, 테마, 설정, 저장·불러오기 해시).
  - 덤: PyYAML이 묶이면 Numba가 작업 폴더의 `.numba_config.yaml`을 읽을 수 있다. 빼면 그 경로도 없어진다.

## 3. 바꾼 것

1. `build/build_windows.ps1`
   - PyInstaller 빌드 두 곳(안정판 후보, m1/m2)에 `--exclude-module "yaml" --exclude-module "_yaml"`를 넣었다.
   - 이유를 주석으로 적었다. Nuitka 경로는 바꾸지 않았다(5절).
2. `.github/workflows/ci.yml`
   - Windows M2 PyInstaller 시험 빌드에 같은 두 옵션을 넣었다.
   - 이 빌드는 `build_windows.ps1` m2 옵션과 같아야 한다는 기존 원칙(C-PR-CI-01)을 지키려는 것이다. 이 작업의 결과물은 보고서뿐이고 배포하지 않는다.
3. `tools/audit_release_payload.py`
   - 이 감사는 빌드가 1번 돌리고, 설치 프로그램 CI가 컴파일 직전에 2번 다시 돌린다.
   - 이제 개발 전용 패키지(PyYAML, pytest, pytest-benchmark, pyshp)가 들어 있으면 **거절**한다.
     - 파일·폴더로 들어간 경우: `_internal/yaml/`, `_yaml.*.pyd`, `PyYAML-*.dist-info` 등.
     - EXE 안 모듈로 들어간 경우: PyInstaller를 불러올 수 있을 때 검사한다.
   - 비슷한 이름은 거절하지 않는다: `yamlish/`, `numpy/yaml_helper`, `.yaml` 자료 파일, `numpy-*.dist-info`.
4. `.github/workflows/installer-foundation.yml`
   - 컴파일 전 감사 단계에 개발 전용 패키지 파일 검사를 하나 더 넣었다. 로그에 증거가 보이게 하려는 것이다.
   - 리눅스·Windows 시험 목록에 새 시험 파일을 넣었다. Windows 목록에는 R2 가드 시험도 같이 넣었다.
   - 설치된 폴더는 감사한 목록과 정확히 같아야 한다(기존 `--payload-list`). 그래서 설치본에도 PyYAML은 들어갈 수 없다.
5. 새 시험 `tests/test_installer_dev_dependency_payload.py` (22개)
   - R2의 실제 파일(`_internal/yaml/_yaml.cp312-win_amd64.pyd`)과 리눅스판·dist-info·pytest·pyshp를 거절하는지 본다.
   - 비슷한 이름 5종은 통과시키는지 본다.
   - EXE 안 yaml/_pytest 모듈을 거절하고, 실행에 필요한 모듈만 있으면 통과하는지 본다.
   - `pyproject` 개발 의존성과 거절 목록이 정확히 같은지 본다. 새 개발 의존성이 생기면 거절 목록도 고쳐야 통과한다.
   - 게임 코드에 개발 전용 import가 없는지 본다.
   - PyInstaller 세 빌드가 모두 제외 옵션을 갖는지 본다.
   - 설치 CI가 감사를 2번 하고 설치본을 목록과 비교하는지 본다.
   - 이 시험은 R2 코드(감사 함수에 개발 전용 검사가 없음)에서는 실패한다.

R2의 14개 가드 시험은 손대지 않았다. assert를 느슨하게 한 곳도 없다.

## 4. 확인 (숫자)

- 깨끗한 새 venv(`python -m venv` → `pip install -e ".[dev]"`)에서:
  - PyYAML 6.0.5, pytest 9.2.0 설치됨.
  - `tests/test_installer_ci_report_guard.py` **14개 수집·통과**.
  - 새 시험 22개 통과.
- 감사 도구로 실제 빌드를 검사한 결과:
  - 제외 없는 빌드: **거절**. `_internal/yaml/_yaml…so`와 EXE 안 yaml 모듈 17개가 잡힘.
  - 제외한 빌드 2종: 통과(EXE 모듈 1530개 검사).
  - 제외한 빌드에 `pyyaml-6.0.5.dist-info`를 넣으면: 거절.
- 빠른 시험 전체(`-m "not slow"`, 시험 파일 226개를 하나씩, 새 venv): **4047 통과 / 0 실패 / 105 건너뜀** (느린 시험 16개 제외).
- 코드 커밋 `3ee4d89`(tree `21c3974`)의 CI:
  - 일반 CI(run 51207066505): **8/8 성공**.
  - 설치 프로그램 CI(run 51207070908): 리눅스·Windows 모두 성공.
    - Windows 단계 25개 모두 성공(빌드, 컴파일 전 감사, 이동식 EXE 자가 시험, Inno Setup 컴파일, 설치 수명 시험).
    - 설치 수명 시험 3경로 PASS: 분리(separate), 사용자 폴더가 설치 폴더 안(inside), 설치 폴더가 사용자 폴더 안(contains).
    - 이동식 시험도 PASS.
  - 보고서 가드 자가 시험 5경우: 기대한 대로 동작.
    - healthy, earlier-failure: 업로드됨.
    - decoy-binary, oversize: 업로드 안 됨.
    - cancel(run 51209856918): 기다리는 동안 밖에서 취소 → 가드·업로드 건너뜀, 결과물 0, 확인 단계 성공.
    - 처음 보낸 cancel run(51207087449)은 제가 취소를 보내지 않아서 600초를 다 기다리고 업로드까지 간 뒤 "실패"가 났다. 이 경우는 밖에서 취소해야 하는 시험이라 절차상 실수였다.
      그 결과물은 무해한 글자 파일 2개(`report.txt`, `report.json`)뿐이다.
- 실제 설치 파일 목록 비교(Windows CI 결과물 `payload-files.sha256`. 설치된 폴더는 이 목록과 정확히 같아야 통과한다):

  | | R1 `8c15915` | R2 `45eeb43` | R3 `3ee4d89` |
  |---|---|---|---|
  | 파일 수 | 484 | 485 | **484** |
  | `_internal/yaml/_yaml.cp312-win_amd64.pyd` | 없음 | **있음** | **없음** |
  | 이름에 yaml이 들어간 파일 | 0 | 1 | **0** |
  | EXE 안 모듈(감사 도구가 셈) | 1536 | 1554 | 1538 |
  | 감사 결과 / 거절 | OK / 0 | OK / 0 (그때는 못 잡음) | OK / 0 |
  | Setup SHA-256 | `6d3a2d11…` | `da15da9b…` | `2f6a3326…` |

  - R3 파일 이름 목록은 R1과 **똑같다**(추가 0, 삭제 0).
  - EXE 안 모듈 수 차이는 모두 설명된다.
    - R2 = R1 + 17(yaml) + 1(`game/ui/column_fit.py`, main #53).
    - R3 = R1 + 2(`column_fit.py`, `game/core/construction_status.py`, main #54). yaml은 0.
  - 내용이 바뀐 파일(R1 대비 7개):
    - EXE: main 이후 게임 코드가 바뀌어 크기 +20,032 바이트.
    - `STAGE_MANIFEST.json`: 원본 커밋·트리 두 값만 다름.
    - 이 프로젝트의 egg-info 3개(PKG-INFO, SOURCES.txt, requires.txt): 개발 의존성 1줄과 새 소스 파일 목록 때문.
    - `base_library.zip`, `numpy-2.2.6.dist-info/RECORD`: 크기가 같고 R1→R2 사이에도 똑같이 바뀌었다. 빌드할 때마다 달라지는 것으로 보이지만 원인은 더 파지 않았다(미검증).
  - 컴파일 전 목록과 최종 목록이 같다(감사 뒤 바뀐 파일 없음).
  - 감사 로그: 개발 전용 패키지 파일 0, EXE 안 모듈 1538개 검사, 거절 0.

## 5. 남은 문제

- **Windows 독립 검수는 없다.** Codex 사용량이 끝났다. 이 결과를 Windows 독립 GO로 부르지 않는다.
  CI 결과물 비교는 Windows 러너에서 자동으로 한 것이고, 사람이 실제 Windows에서 확인한 것은 아니다.
- Nuitka 경로(`-Tool nuitka`, 기존 m1/m2 기본값)는 바꾸지 않았다. 실행해 보지도 않았다(미검증).
  안정판 후보는 PyInstaller만 쓴다. Nuitka로 개발 환경에서 빌드하면 같은 이유로 yaml이 묶일 수 있다.
  다만 그 결과물도 이 감사를 거치면 거절된다.
- 패키지 안에 이 프로젝트의 `solaris_grand_strategy.egg-info`(PKG-INFO, SOURCES.txt, requires.txt)가 들어간다.
  - R1부터 있던 일이다.
  - `pyproject`에 개발 의존성이 늘면 이 파일 내용도 바뀐다(R1→R2에서 3개가 바뀐 이유).
  - 개발자 경로는 들어 있지 않다(기존 감사가 확인). 이 파일을 뺄지는 이번 범위 밖이라 그대로 두었다.
