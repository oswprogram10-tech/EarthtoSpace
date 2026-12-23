# 설치 프로그램 보고서 가드 R3 — 최신 main #59 교차 병합(cross59, R3만)

브랜치 `build/installer-report-guard-r3-cross59`
- 최신 main `45dfc7a`(#59)에서 분기하고, 독립 Windows 검수가 GO를 준 R3 후보 `f728234`(cross57)를 보통 병합했다.
- main 병합·PR·RC·배포 없음.
- 이 브랜치는 **R3만** 담는다. 천체 자료 작업은 이 브랜치 위의 별도 브랜치에서 따로 교차한다.

## 1. 바뀐 것

- 병합 커밋 `21e417b7f2ecc6835e996ba0f8de22b8e3c906ca`, tree `215332f97d8f78224ab61720300782ed350fbe94`.
- 충돌은 `docs/HANDOFF.md` 한 곳뿐이었다(양쪽이 맨 위에 줄을 추가). 양쪽 줄을 모두 남기고 R3 줄을 맨 위에 두었다.
- `.github/workflows/ci.yml`은 자동으로 합쳐졌다. main 파일에 R3의 한 줄(`--exclude-module yaml --exclude-module _yaml`)만 더해졌다.
  - main 쪽 추가(창 크기 시험 등)는 그대로다. 약해진 CI·가드는 없다.
- #59(권리 고지 사전 검사 도구·시험·문서, `.gitattributes` 한 줄)는 그대로 남았다.

## 2. Windows GO 트리와의 대조

- 독립 검수의 합성 트리 `b63cf033…`는 `git merge-tree c5110e6 f728234`로 똑같이 다시 만들어진다(#58 위의 R3).
- 이 브랜치 트리의 파일 1592개를 그 트리와 하나씩 비교했다.
  - 1577개는 그 트리와 같은 blob이다.
  - 14개는 #59가 바꾼 파일이고, #59의 blob과 같다.
  - 남은 하나는 `docs/HANDOFF.md`(충돌 해결)다. 그 밖에 다른 파일, 빠진 파일은 0개다.
- R3 제품·시험·CI 파일 8개가 `f728234`와 바이트까지 같다.
  - `installer-foundation.yml`, `installer-report-guard-selftest.yml`, `build_windows.ps1`, `audit_release_payload.py`
  - 시험 2개(`test_installer_ci_report_guard.py`, `test_installer_dev_dependency_payload.py`)
  - R3 보고서 2개
- `pyproject.toml`도 `f728234`와 같다(main은 #57 이후 이 파일을 바꾸지 않았다).

## 3. 확인

- 깨끗한 새 venv(`pip install -e ".[dev]"`)에서 빠른 시험 전체를 돌렸다(`-m "not slow"`, 시험 파일 251개를 하나씩).
  - 결과: **4769 통과 / 1 실패 / 124 건너뜀**.
  - 실패 1개는 cross57 때와 같은 `test_m1_suite::test_determinism_and_benchmark`의 속도 기준(10 ms)이다. 다른 무거운 작업과 동시에 돌린 때였다.
    - 이 파일만 다시 돌리자 두 번 모두 11개 통과했다. 결정론 검사는 그때도 통과했다.
- CI 범위와 결과는 HANDOFF와 최종 보고에 적는다(이 문서 커밋이 SHA를 바꾸므로).
- CI는 이 브랜치의 정확한 SHA로 새로 돌린다. 다른 브랜치의 결과를 다시 쓰지 않는다.

## 4. 남은 문제

- 이 결과를 Windows 독립 GO로 부르지 않는다. 독립 GO는 Codex가 `f728234` + #58에 준 것이다.
  - 이 브랜치는 그 트리에 #59 파일만 더했다.
- R3 보고서 5절의 남은 문제(Nuitka 경로 미검증, 패키지 안 egg-info)는 그대로다.
