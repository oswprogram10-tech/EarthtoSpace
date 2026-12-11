# B2-DET-04 보고서 — 저장 변환 파일 정체성·소유권 안전성

사용자 결정 B2-U16·U17·U18에 따른 감사07 D01~D04 보완. 브랜치 `b2-det-04-file-identity-safety`(미병합). 자세한 자료는 `docs/b2_det04/`.

## 1. 무엇이 바뀌었나
- `game/core/numeric_contract_migration.py`: 임시 파일을 핸들로 만들고, 쓰고, 다시 읽고, 게시하고, 폐기한다. 경로로 지우는 코드가 없다. 자동 임시 파일 정리를 없앴다. 결과를 4가지로 구분한다.
- `game/core/persistence.py`: 바이트를 받아 검증하는 `load_simulation_bytes`를 추가했다(본문 이동만, 규칙 변경 없음).
- `tools/b2_det02/convert_numeric_contract.py`: 종료 코드 0/4/1/5.

## 2. 어떻게 확인했나
`docs/b2_det04/EXECUTIVE_SUMMARY.md` 표 참조. 핵심 수치:
- 감사07 반례: FAIL 8 → PASS 9.
- 실제 동시 게시: 200/200회.
- 회귀 행렬: DET-03과 110/110 폴더 동일.
- 변환 바이트: 8/8 동일.

## 3. 남은 문제
- Linux 실행은 NOT RUN이다. Codex에 요청한다(`docs/b2_det04/CODEX_REQUEST.md`).
- 병합 승인 전이다. B2-AUDIT-08 독립 검수 대상이다.

## TODO(balance)
없음.
