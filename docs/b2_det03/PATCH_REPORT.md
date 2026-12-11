# DET-03 변경 내용 (PATCH_REPORT)

- 기준: 브랜치 `b2-det-03-save-safety`
  - DET-02 커밋 6개를 새 main `9255a54` 위로 옮겼다. patch-id가 모두 원래 커밋과 같다(`BASELINE_COMMIT_TRACE.csv`).
  - 그 위에 아래 커밋 4개를 더했다.

| 커밋 | 내용 | 파일 |
|---|---|---|
| `73730f5` | D02: 손상된 current_week를 SaveLoadError로 거부. OverflowError가 나오지 않게 함 | `game/core/numeric_contract.py`(+16), `game/core/persistence.py`(+5) |
| `cbb146d` | D01/D03: 원자적 덮어쓰기 금지 게시, I/O 오류 계약, 임시 파일 복구 | `game/core/numeric_contract_migration.py`, `game/core/persistence.py`(`serialize_simulation`), `tools/b2_det02/convert_numeric_contract.py` |
| `77fea77` | 시험 46개(실제 별도 프로세스 경쟁·강제 종료, UI 컨트롤러 포함) | `tests/test_b2_det03_save_safety.py` |
| `b2cd686` | 재현·비교 도구 | `tools/b2_det03/*` |

## 바꾸지 않은 것
- A0·B_cos 수치 계약, 커널, 상수, 기본값(`LEGACY_A0`)
- 저장 형식 6/7의 구조와 바이트: A0 저장 8쌍이 main과 바이트 동일하고, 고정 시각으로 변환한 B_cos 파일 8개가 DET-02와 바이트 동일하다.
- 공식/후보 해시 7개
- 정치 canonical
- 최대 플레이 기간: 새로 정하지 않았다. B_cos 정의역 경계(주 491,519까지 모든 간선 안전)는 DET-02와 같다.

## 사용자에게 보이는 변화
- 변환 도구 실패 사유: "대상 파일이 이미 있습니다"가 "대상 경로에 이미 무언가 있습니다 …; 덮어쓰지 않았습니다"로 바뀐다. 폴더와 링크도 같은 사유로 거부한다.
- 변환 도구 종료 코드 4: 변환은 완료됐지만 임시 파일을 지우지 못했을 때 낸다.
- 새 옵션: `--list-temps`, `--remove-stale-temps`
- int64를 넘는 주차를 가진 손상 저장: 오류 문구가 "불러온 상태로 게임을 진행할 수 없습니다 (OverflowError…)"에서 "current_week가 64비트 정수 범위를 넘습니다"로 바뀐다. A0는 원래도 거부였으므로 판정은 같다.
