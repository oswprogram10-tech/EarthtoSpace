# 설치 프로그램 보고서 가드 R3 — 최신 main #57 교차 병합(cross57)

브랜치 `build/installer-report-guard-r3-cross57`
- 최신 main `6ff0731`(#57)에서 분기하고, R3 `24639af`(tree `b25c77f`)를 보통 병합했다.
- main 병합·PR·RC·배포 없음.
- 이 브랜치는 **R3 제품 교차본만** 담는다. 새 천체 자료 작업은 별도 브랜치 `build/installer-celestial-metadata-r1`
  (이 브랜치에서 분기)과 별도 보고서 `docs/installer_celestial_metadata_r1_report.md`에 있다.

## 1. 바뀐 것

- R3의 제품·시험·CI 파일 8개가 R3와 **바이트까지 같다**(git blob 비교).
  - `.github/workflows/ci.yml`
  - `.github/workflows/installer-foundation.yml`
  - `.github/workflows/installer-report-guard-selftest.yml`
  - `build/build_windows.ps1`
  - `tests/test_installer_ci_report_guard.py`
  - `tests/test_installer_dev_dependency_payload.py`
  - `tools/audit_release_payload.py`
  - `docs/installer_report_guard_r3_report.md`
- `pyproject.toml`은 두 쪽 변경이 겹치지 않아 자동으로 합쳐졌다.
  - R3 쪽: 개발 의존성 PyYAML 한 줄.
  - main 쪽: 패키지 목록에 `endgame*` 추가.
- 충돌은 `docs/HANDOFF.md` 한 곳뿐이었다(양쪽이 맨 위에 줄을 추가). 양쪽 줄을 모두 남기고 R3 줄을 맨 위에 두었다.
- main #55~#57(위성 실행, 기술 문구, 결산 미리보기)의 코드는 그대로다. 게임 코드는 바꾸지 않았다.

## 2. 확인

- 깨끗한 새 venv(`pip install -e ".[dev]"`)에서 빠른 시험 전체를 돌렸다(`-m "not slow"`, 시험 파일 234개를 하나씩).
  - 결과: **4157 통과 / 1 실패 / 116 건너뜀**.
  - 실패 1개는 `test_m1_suite::test_determinism_and_benchmark`의 속도 기준(주 1회 계산 10 ms 이하)이었다. 그때 측정값은 40.5 ms였다.
    - 같은 기계에서 다른 무거운 시험과 내려받기를 동시에 돌리던 때였다.
    - 이 파일만 다시 돌리자 두 번 모두 11개 통과했다. 결정론(같은 시드면 같은 해시) 검사는 그때도 통과했다.
- CI 범위(일반 CI 8개, 설치 프로그램 CI, 보고서 가드 자가 시험 5경우)와 결과는 이 문서 커밋 뒤의 정확한 SHA로 돌리고 최종 보고에 적는다.
  - 문서 커밋이 SHA를 바꾸기 때문에 여기에는 적지 않는다.

## 3. 남은 문제

- Windows 독립 검수는 없다. Codex가 하는 일이며, 이 결과를 Windows 독립 GO로 부르지 않는다.
- R3 보고서 5절의 남은 문제(Nuitka 경로 미검증, 패키지 안 egg-info)는 그대로다.
