# 설치 프로그램 보고서 가드 R3 — 최신 main #61 교차 병합(cross61, R3만)

브랜치 `build/installer-report-guard-r3-cross61`
- 최신 main `7276e87`(#61)에서 분기하고, 독립 native Windows 검수가 GO를 준 R3만 담은 후보 `8fae0ba`(cross60)을 보통 병합했다.
- main 병합·PR·RC·배포 없음.
- **R3만** 담는다. 천체 자료 후보는 따로 둔다.
- 새 제품 변경 없음.

## 1. 바뀐 것

- 병합 커밋 `02207867663f9e8ec99d8609cd84f9e2102f2e11`, tree `d3e3d6e73dcd41c50274c82080a7a25c8ce2c100`.
- 충돌은 `docs/HANDOFF.md` 한 곳뿐이었다(양쪽이 맨 위에 줄을 추가).
  - 양쪽 줄을 모두 남기고 R3 줄을 맨 위에 두었다. #61 줄은 그 아래에 그대로 있다.
- `.github/workflows/ci.yml`은 자동으로 합쳐졌다. #61 파일에 R3의 한 줄(`--exclude-module yaml --exclude-module _yaml`)만 더해졌다.
- #61이 바꾼 것은 그대로 남았다:
  - 화물 화면 코드 `game/ui/column_fit.py`, `game/ui/panels/market_logistics_panel.py`
  - 시험 3개, 보고서 3개
  - CI 항목, HANDOFF 줄

## 2. Windows GO 후보와의 대조

- 이 브랜치 트리의 파일 1602개를 GO 후보 `8fae0ba`와 하나씩 비교했다(HANDOFF 제외).
  - 1592개는 `8fae0ba`와 같은 blob이다.
  - 8개는 #61이 바꾼 파일이고, `7276e87`의 blob과 같다.
  - `ci.yml` 하나는 위에 적은 대로 #61 파일 + R3 한 줄이다.
  - 그 밖에 다른 파일은 0개, 빠진 파일도 0개다.
- R3 제품·시험·CI 파일은 바이트까지 같다: `installer-foundation.yml`, `installer-report-guard-selftest.yml`, `build_windows.ps1`, `audit_release_payload.py`, `pyproject.toml`, 시험 2개.
- #61은 설치 프로그램, 스테이징 정책, 자료 파일을 건드리지 않는다.
  - 화물 화면 코드는 EXE 안의 모듈 내용만 바꾼다. `column_fit.py`는 새 모듈 하나다.

## 3. 확인

- 빠른 시험 전체는 다시 돌리지 않았다. 대신 바뀐 부분과 관련된 시험만 돌렸다.
  - 이유: R3 파일이 GO 후보와 바이트까지 같고, 바뀐 것은 #61 파일뿐이다. cross60에서 빠른 시험 전체를 이미 돌렸다(4796 통과).
  - 돌린 시험: #61 새 시험 3개, #60 시험, 설치 프로그램 시험 전체.
  - 결과: **405 통과 / 0 실패**.
- CI 범위와 결과는 HANDOFF와 최종 보고에 적는다(이 문서 커밋이 SHA를 바꾸므로).
- CI는 이 브랜치의 정확한 SHA로 새로 돌린다: 일반 CI 8개, 설치 프로그램 CI 2개, 가드 자가 시험.

## 4. 남은 문제

- 이 결과를 Windows 독립 GO로 부르지 않는다. 독립 GO는 Codex가 `8fae0ba`에 준 것이다.
- 패키지 파일 목록은 #61의 새 모듈 하나만큼 EXE 내부가 달라질 수 있다. 이 차이는 CI 결과에서 확인한다.
- R3 보고서 5절의 남은 문제(Nuitka 경로 미검증, 패키지 안 egg-info)는 그대로다.
