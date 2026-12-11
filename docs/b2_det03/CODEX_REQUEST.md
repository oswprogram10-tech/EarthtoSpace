# Codex 독립 재검수 요청 — B2-DET-03 (저장 변환 안전성)

브랜치 `b2-det-03-save-safety`(HEAD는 `BASELINE_COMMIT_TRACE.csv` 참조), 기준 main `9255a54`. **병합 요청이 아니라 재검수 요청이다.**

## 1. 감사06 지적의 재현(수정 전 FAIL → 수정 후 PASS)
```
python -I tools/b2_det03/repro_findings.py --root <DET-02 checkout 2fabb03> --out before.csv --work <new empty dir>
python -I tools/b2_det03/repro_findings.py --root <this branch> --out after.csv --work <new empty dir>
```
- D01: 실제 별도 프로세스 2개를 동시에 출발시킨다. 정확히 하나만 성공하고, 나머지는 ConversionError(종료 코드 5)여야 한다. 검사 뒤에 생긴 대상은 덮어쓰지 않아야 한다.
- D03: 게시 OSError는 ConversionError여야 하고, dst와 임시 파일이 남지 않아야 한다. 게시 전 강제 종료는 이름 있는 임시 파일 하나만 남겨야 한다.
- D02: 형식 6/7에 current_week 2^63, 2^64-1을 넣으면 SaveLoadError여야 한다.

## 2. Linux에서 꼭 봐 주었으면 하는 것 (Windows에서 확인 불가)
1. `link()`+`unlink()` 게시 경로
   - `pytest tests/test_b2_det03_save_safety.py` 전체를 실행한다. 심볼릭 링크 시험 2개는 Windows에서 건너뛰었다.
   - 확인할 것: 살아 있는 링크, 끊어진 링크, 검사 뒤에 생긴 끊어진 링크 모두 유지되는지.
2. 경쟁 시험 반복: `test_two_processes_same_target_exactly_one_wins`를 예를 들어 200회 반복한다.
3. 하드 링크가 없는 파일 시스템(예: vfat 루프 장치)에서 변환이 **거부**되는지 본다. 덮어쓰는 rename으로 대체되면 안 된다.
4. B_cos 해시 교차 비교: `tools/b2_det02/run_matrix.py --groups full_bcos,bcos24` 결과를 Windows 증거와 비교한다(`tools/b2_det03/compare_runs.py`).
5. tmpfs/ext4에서 `--remove-stale-temps`를 확인한다. 실행 중인 변환의 임시 파일을 지우지 않아야 한다.

## 3. 바뀌지 않았어야 하는 것
- A0·B_cos 수치 계약, 커널, 기본값, 저장 형식 6/7, 공식/후보 해시
- A0 24조건 × 1000주가 main 코드와 같은지
- 변환 결과 바이트: 고정 UTC 기준 DET-02와 같은지

## 4. 범위 밖
- D04: OPEN, B2-U11에 따른 후속 과제다.
- 네트워크 파일 시스템
- 전원 장애 내구성
