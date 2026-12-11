# B2-DET-03 — 저장 변환 안전성 (감사06 D01·D02·D03)

- 날짜: 2026-12-11
- 사용자 결정: B2-U10(D01·D02 필수, D03 포함), B2-U11(D04는 OPEN, 병합 차단 아님), B2-U12(순서)
- 브랜치: `b2-det-03-save-safety`. 새 main `9255a54` 기준이며, DET-02 커밋 6개를 patch-id 그대로 옮긴 위에 커밋 4개를 더했다.
- **판정: READY_FOR_INDEPENDENT_AUDIT**
  - 스스로 GO를 선언하지 않는다.
  - main에 병합하지 않았다.

## 1. 무엇이 바뀌었나
| 지적 | 수정 | 커밋 |
|---|---|---|
| D01 (P1) 변환 게시가 덮어쓸 수 있음 | O_EXCL 임시 파일 → fsync → 재검증 → 운영체제 호출 한 번으로 "있으면 실패" 게시(POSIX `link`, Windows `MoveFileExW` 교체 없음). 덮어쓰는 rename으로의 대체 없음 | `cbb146d` |
| D02 (P1) 주차 2^63 이상 B_cos 저장에서 OverflowError | 정의역 검사가 int64 변환 전에 형식·범위를 확인. 불러오기가 int64 밖 주차를 모든 형식에서 SaveLoadError로 거부 | `73730f5` |
| D03 (P2) I/O 오류가 계약 밖으로 나옴, 익명 임시 파일 | 모든 처리 가능 OSError → ConversionError(사유+원인). 임시 파일 이름에 pid·토큰. 목록·정리 명령(죽은 프로세스의 것만) | `cbb146d` |
| D04 (P2) 주 524287 물류 다음 창 조회 | **변경 없음, OPEN** (`docs/b2_det03/DEFERRED_ITEMS.md`) | - |

절차와 지원 범위는 `docs/b2_det03/ATOMIC_NO_CLOBBER_PROTOCOL.md`에 있다.

## 2. 어떻게 확인했나 (Windows 11, 이 PC)
| 확인 | 결과 |
|---|---|
| 감사06 반례: DET-02에서 실행 | race 2건 FAIL(한쪽 PermissionError), 늦은 대상 FAIL(덮어씀), 게시 OSError FAIL, 강제 종료 PARTIAL, B_cos 주차 2건 FAIL(OverflowError) |
| 같은 반례: DET-03에서 실행 | 10/10 PASS. 패자는 ConversionError(종료 코드 5), 늦은 파일 유지, 오류 시 dst·임시 파일 없음, 강제 종료 시 이름 있는 임시 파일 1개, 주차는 SaveLoadError |
| 새 시험 `test_b2_det03_save_safety.py` | 44 통과, 2 건너뜀(심볼릭 링크: Windows 권한 → LIMITED) |
| DET-02 시험 + DET-03 시험 | 86 통과, 2 건너뜀 |
| 빠른 전체 시험 | 811 통과, 3 건너뜀, 0 실패 |
| 전체 시험(느린 시험 포함) | 820 통과, 4 건너뜀, 0 실패 |
| 회귀 행렬(86작업, 1000주 포함)을 DET-02 증거와 파일 단위로 비교 | 110/110 폴더 동일. 감사06 증거 수와 같음: 행 3,006, 배열 지문 655,308, 회계 243,486, 구성요소 지문 282,965, AI 명령 1,695 |
| A0 24조건 × 1000주 | DET-02 증거와 동일, main 9255a54 코드 실행과 동일 |
| A0 저장 8쌍 | main과 바이트 동일, 서로 읽기 가능 |
| B_cos 저장→불러오기→계속 | 3 시나리오 50/50주 |
| 변환 결과 바이트 | 고정 UTC에서 8/8 파일이 DET-02와 동일 |
| 골든 벡터 88,512 | 통과 |
| IR/어셈블리 | libm 0, FMA 0, fast-math 0. 함수별 수치가 DET-02와 같음 |
| 기준 해시 `--check` | 7개 모두 main과 같음, 종료 코드 0 |

## 3. 남은 문제
- Linux: NOT RUN. `link()` 경로, 심볼릭 링크 시험, 하드 링크 없는 파일 시스템 거부를 Codex에 요청한다(`docs/b2_det03/CODEX_REQUEST.md`).
- 네트워크 파일 시스템: 검증하지 않았고 지원을 주장하지 않는다. 전원 장애 내구성도 주장하지 않는다.
- D04: OPEN(후속 과제).
- B203-HASH01 제품 해결: OPEN. B_cos는 후보이며 기본값이 아니다.
