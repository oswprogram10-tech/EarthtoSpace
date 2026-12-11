# B2-FIX-03 수정 전·후 시험

- 수정 전 트리: `D:/e2s-fix03-base`(`c99c0c9` = 코드 `519e4e4` + FIX-02 문서). 새 시험 파일과 재현 스크립트를 이 트리에 복사해 그 트리의 코드로 실행했다(`tests/test_zz_tree.py`가 불러온 `game`이 수정 전 트리의 것인지 확인).
- 수정 후 트리: `main` `0f7bfdf`.

## 1. Codex 반례 (`tools/b2_fix03/before_after.py`, B202-01은 `repro_b202_01.py`, B202-03은 실제 ZIP)

| 결함 | 수정 전 | 수정 후 | 로그 |
|---|---|---|---|
| B202-01 | FAIL: 7단계 행 2,274개 중 2,056개의 시작 잔액이 다른 UID 값으로 밀림(UID 174: 기대 22,883.518854, 실제 0.0), `IL.check` 오류 3건 | PASS, 재사용 3개·추가 3개를 더한 경우도 PASS(은퇴 UID 4개, 새 UID 8개) | `logs/b202_01_before.log`, `logs/b202_01_after.log` |
| B202-02 | DEFECT: 운송 중 41칸 / 화물 번호 40개 저장이 불러와짐 | FIXED: "운송 중 화물 번호 7가 2칸에서 겹칩니다 (칸 [6, 51])"로 거부 | `logs/before_after_*.log` |
| B202-03 | 실제 ZIP, 기본 명령: `r3/ref/r6/SHA256SUMS.txt` 없음, 종료 코드 1 | `--ref-dir` 없이 성공. A 재현, B RESULT PASS, A+B 2,880 CSV SHA 일치 | `logs/b202_03_before.log`, `logs/b202_03_after.log` |
| B202-04 | DEFECT: 순열 뒤 인구 2,238개·시설 852개의 외부 ID가 다른 엔티티로 넘어감 | FIXED: 외부 ID가 UID를 따라감 | `logs/before_after_*.log` |
| B202-05 | DEFECT: `True`, `1.9`, `"2"`, `2.0`, 마스크 `1`, `(3, False)` 6개 모두 해독됨 | FIXED: 6개 모두 거부 | `logs/before_after_*.log` |
| B202-06 | DEFECT: `compile_dplus`가 근거 없는 `monarchism power=0.5`를 받아들임 | FIXED: `E-AXIS-BASIS`로 거부 | `logs/before_after_*.log` |

## 2. 새 시험 (`logs/new_tests_BEFORE.log`, `logs/new_tests_AFTER.log`)

| 파일 | 수정 전 | 수정 후 |
|---|---|---|
| `test_b2_fix03_ledgers.py` | 8개 모두 실패 | 8개 통과 |
| `test_b2_fix03_cargo_ids.py` | 3개 실패, 2개 통과(정상 경우 확인용: 유일 번호·빈 칸 불러오기, 저장된 화물 운송·정산) | 5개 통과 |
| `test_b2_fix03_rows.py` | 3개 모두 실패(400주 느린 시험 포함) | 3개 통과 |
| `test_b2_fix03_axis_codec.py` | 불러오기 실패(새 검사 함수 `axis_code_error` 없음). 동작 반례는 위 1절 | 통과 |
| `test_b2_fix03_axis_basis.py` | 불러오기 실패(공통 함수 `axis_vector_errors` 없음). 동작 반례는 위 1절 | 통과 |
| `test_b2_fix02_pkg.py`(갱신) | 불러오기 실패(`text_difference` 등 없음). 옛 시험은 옛(틀린) 배치를 흉내 낸 가짜 컴파일러로 통과했었다 | 10개 통과(실제 ZIP 시험 포함, 환경 변수로 ZIP 지정 시) |

수정 후 새 시험 전체: 76개 통과, 1개 건너뜀(실제 ZIP 시험: 이 실행에서는 ZIP 경로를 주지 않음. 전체 시험 실행에서는 경로를 주어 통과).

## 3. 기존 시험에서 기대값을 바꾼 곳 (이유는 커밋 메시지에도 적음)

- `tests/test_b2_fix02_pkg.py`(B202-03): 가짜 B 컴파일러가 실제 승인 컴파일러의 ROOT 계약(`ROOT = 자기 폴더`, `R6DIR = ROOT/ref/r6`, 출력 `ROOT/out_final`)을 따르도록 바꿨다. 옛 시험은 옛 도구의 틀린 위치를 그대로 흉내 내서 결함을 못 잡았다. 매니페스트 기대 위치가 `<B>/ref/r6`에서 `<컴파일러 폴더>/ref/r6`로 바뀌었다.
- `tests/test_b2_fix02_ideology.py`(B202-06): 0.5 값 시험 데이터에서 D+ 원본 행에도 레지스트리 행과 같은 `axis_basis`를 넣었다. 직접 컴파일 API가 이제 레지스트리와 같은 근거를 요구하기 때문이다. 기대 점수는 그대로다.

시험을 지우거나 assert를 느슨하게 한 곳은 없다.
