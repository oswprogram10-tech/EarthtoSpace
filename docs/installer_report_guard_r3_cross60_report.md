# 설치 프로그램 보고서 가드 R3 — 최신 main #60 교차 병합(cross60, R3만)

브랜치 `build/installer-report-guard-r3-cross60`
- 최신 main `4337cd4`(#60)에서 분기하고, 독립 Windows 검수가 GO를 준 R3만 담은 후보 `189bc61`(cross59)을 보통 병합했다.
- main 병합·PR·RC·배포 없음.
- **R3만** 담는다. 천체 자료 후보(인수 검사, 강화)는 이 브랜치 위의 별도 브랜치에서 따로 교차한다.
- 새 제품 변경 없음.

## 1. 바뀐 것

- 병합 커밋 `c933ceb07d5d146f35fb5ff302887565f6fb69f2`, tree `0bb3cb41a16769e2f37d39dc73ed20714f84847f`.
- 충돌은 `docs/HANDOFF.md` 한 곳뿐이었다(양쪽이 맨 위에 줄을 추가).
  - 양쪽 줄을 모두 남기고 R3 줄을 맨 위에 두었다. #60 줄은 그 아래에 그대로 있다.
- #60이 바꾼 것은 그대로 남았다:
  - `game/core/state_diff.py`
  - `game/ui/panels/politics_panel.py`
  - 시험 `tests/test_m5c_negotiation_selection_guard.py`
  - 보고서 `docs/m5c_negotiation_selection_guard_r1_report.md`
  - HANDOFF 줄
- R3 파일과 #59, 이전 R3 보고서(R3, cross57, cross59)도 그대로다.

## 2. Windows GO 후보와의 대조

- 이 브랜치 트리의 파일 1595개를 GO 후보 `189bc61`과 하나씩 비교했다(HANDOFF 제외).
  - 1590개는 `189bc61`과 같은 blob이다.
  - 4개는 #60이 바꾼 파일이고, `4337cd4`의 blob과 같다.
  - 그 밖에 다른 파일은 0개, `189bc61`에서 빠진 파일도 0개다.
- 즉 GO를 받은 R3 제품·시험·CI 파일(예: `installer-foundation.yml`, `installer-report-guard-selftest.yml`, `build_windows.ps1`, `audit_release_payload.py`, `ci.yml`, `pyproject.toml`)은 바이트까지 같다.
- #60은 설치 프로그램, 스테이징 정책, 패키지 파일 목록을 건드리지 않는다.
  - `state_diff.py`와 `politics_panel.py`는 게임 코드라서 EXE 안의 모듈 내용만 바뀐다. 새 모듈이나 새 자료 파일은 없다.

## 3. 확인

- 깨끗한 새 venv(`pip install -e ".[dev]"`)에서 빠른 시험 전체를 돌렸다(`-m "not slow"`, 시험 파일을 하나씩).
  - 결과: **4796 통과 / 1 실패 / 124 건너뜀**(시험 파일 252개).
  - 실패 1개는 `test_build_m1_app`의 속도 기준(주 계산 평균 10 ms 이하)이다. 다른 무거운 작업과 동시에 돌린 때였다.
    - 기계가 한가할 때 이 파일만 다시 돌리자 세 번 모두 통과했다. 결정론 등 나머지 기준은 그때도 통과했다.
  - #60의 새 시험 `test_m5c_negotiation_selection_guard.py`는 27개 모두 통과했다.
- CI 범위와 결과는 HANDOFF와 최종 보고에 적는다(이 문서 커밋이 SHA를 바꾸므로).
- CI는 이 브랜치의 정확한 SHA로 새로 돌린다. 다른 브랜치의 결과를 다시 쓰지 않는다.

## 4. 남은 문제

- 이 결과를 Windows 독립 GO로 부르지 않는다. 독립 GO는 Codex가 `189bc61`에 준 것이다.
  - 이 브랜치는 그 트리에 #60 파일 4개(와 HANDOFF 줄)만 더했다.
- R3 보고서 5절의 남은 문제(Nuitka 경로 미검증, 패키지 안 egg-info)는 그대로다.
