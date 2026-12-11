# Codex 독립 재검수 요청 — B2-DET-04 (파일 정체성 기반 저장 변환)

- 브랜치: `b2-det-04-file-identity-safety` (기반 DET-03 `4d9b294`, 기준 main `9255a54`)
- 이것은 **병합 요청이 아니라 재검수 요청(B2-AUDIT-08)이다.**
- Windows 결과는 이 PC에서 실측했다. Linux는 한 번도 실행하지 않았다(NOT RUN). 아래 2절이 가장 중요하다.

## 1. 감사07 반례 재현 (수정 전 FAIL → 수정 후 PASS)
```
python -I tools/b2_det04/repro_a07.py --root <DET-03 checkout 4d9b294> --out before.csv --work <new empty dir>
python -I tools/b2_det04/repro_a07.py --root <this branch>             --out after.csv  --work <new empty dir>
python -I tools/b2_det04/stress_race.py --root <this branch> --work <new empty dir> --rounds 200 --out race.csv
pytest tests/test_b2_det02*.py tests/test_b2_det03_save_safety.py tests/test_b2_det04_file_identity.py
```
- `repro_a07.py`는 두 트리의 임시 파일 생성 함수(`_create_exclusive` 또는 `_open_owned_temp`)를 자동으로 찾아 같은 반례를 건다.
- 각 반례가 확인하는 것:
  - 심어 둔 다른 파일이 그대로 있는지
  - dst가 검증된 B_cos 저장인지
  - 임시 파일이 남지 않았는지

## 2. Linux에서 꼭 확인해 주었으면 하는 것
1. `O_TMPFILE` + `linkat("/proc/self/fd/N", AT_SYMLINK_FOLLOW)` 게시 경로
   - ext4와 tmpfs에서 위 pytest 전체를 실행한다.
   - 확인할 것:
     - 대상 폴더에 이름 있는 임시 파일이 한 번도 생기지 않는지(`test_owned_temp_has_no_name_on_linux_and_a_locked_name_on_windows`)
     - 늦게 생긴 대상(파일·폴더·끊어진 링크)이 EEXIST로 유지되는지
2. 심볼릭 링크 시험 3개. Windows에서는 권한이 없어 건너뛰었다.
3. 경쟁 200회: 위 `stress_race.py`. 기대 결과는 `rounds_ok=200, temps_left=[]`이다.
4. `O_TMPFILE`을 지원하지 않는 파일 시스템(vfat 루프 장치 등)에서 **ConversionError로 거부**되는지 본다. 경로 rename으로 대체되면 안 된다.
5. 게시 전 강제 종료(SIGKILL) 뒤 대상 폴더에 아무것도 남지 않는지 본다(`test_killed_before_publication_leaves_no_target_and_no_temp`).
6. B_cos 해시 교차 비교: `tools/b2_det02/run_matrix.py --groups full_bcos,bcos24` 결과를 Windows 증거와 비교한다(`tools/b2_det03/compare_runs.py`). 기존에 알려진 Windows/Linux 차이(B203-HASH01)는 이번 범위가 아니다.

## 3. 바뀌지 않았어야 하는 것
- A0·B_cos 수치 계약, 커널, 기본값, 저장 형식 6/7, 공식/후보 해시
- 변환 결과 바이트: 고정 UTC에서 DET-02·DET-03과 같아야 한다(Windows 8/8 확인)
- DET-02/03 시험 88개(이번 실행 86 PASS + 심볼릭 링크 2 SKIP)

## 4. 범위 밖
- B2-A06-D04: OPEN·비차단
- 네트워크 파일 시스템: 명시적 거부
- 전원 장애 내구성: 주장하지 않음
- macOS
