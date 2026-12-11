# B2-MERGE-01 — VALIDATION-02 단독 병합과 B204-01 종료

- 날짜: 2026-12-11
- 사용자 승인: B2-U07(VALIDATION-02 제품 범위만 단독 병합), B2-U08(B204-01 CLOSED)
- 근거: Codex B2-AUDIT-06 `GO_FOR_USER_APPROVAL`, 감사05 종료 조건 C01~C12 12/12 충족(감사06 `AUDIT05_CONDITION_RECHECK.csv`)

## 병합 범위
승인 커밋 `cd571658c3ae9eadf062fa968a2a5e286a60100d`(브랜치 `b2-validation-02`)에서 아래 파일만 가져왔다. 4개 모두 승인 커밋의 Git blob과 같다.

| 파일 | 종류 | blob |
|---|---|---|
| `build/sol_drift.py` | 제품(M1 검증 도구) | `826fb96d95a7` |
| `game/core/persistence.py` | 제품(불러오기 SoL 검사 10줄) | `d63e7aee9255` |
| `tests/test_b2_validation01_sol_inputs.py` | 정식 시험 37개 | `f4ea598384ef` |
| `tests/test_b2_validation02_load_atomicity.py` | 정식 시험 2개(실제 SimWorker) | `42d851cbcf51` |

**넣지 않은 것**
- 검수용 로그·JSON: `docs/b2_validation01/*`, `docs/b2_validation02/*`
- 검수 도구: `tools/b2_validation01/*`, `tools/b2_validation02/*`
- VALIDATION-01 시점의 HANDOFF 한 줄

이 자료들은 원격 브랜치 `b2-validation-02`에 그대로 남아 있다. PERF-02, DET-02, R2D는 포함하지 않았다.

## 병합 전 검증 (임시 브랜치 `b2-merge-01`, main `1fa78d3` + 위 4개 파일)
- 저장 140개 불러오기: 승인 브랜치 결과와 140/140행이 완전히 같다(판정, 주차, 해시 3종, SoL 최소·최대).
  - main 대비 판정이 바뀐 것은 SoL 0·NaN·무한대 저장 3개뿐이다.
  - 정상 103개는 해시 3종(불러온 직후, 다음 주, 저장→불러오기)이 모두 같다.
  - 거부 37개(기존 34개 + 새 거부 3개)는 모두 SaveLoadError로 거부됐다.
- 전체 pytest와 기준 해시 도구 결과는 `b2_merge_01_validation_completion.zip`의 POST_MERGE_VALIDATION.csv에 있다.

## B204-01
- 상태: **CLOSED**(사용자 승인 B2-U08, 2026-12-11)
- 제품 반영: 이 문서와 함께 들어간 main 커밋(SHA는 병합 보고서 MERGE_COMMIT_TRACE.csv)
- 범위: SoL이 NaN·±Inf·0·음수인 저장을 SaveLoadError로 거부한다(자동 보정·클램핑 없음). M1 검증 도구의 SoL 입력 계약은 `SolInputError`이고, 15% 기준·식·분모는 그대로다.

이번 작업으로 바뀐 상태는 VALIDATION 병합과 B204-01 종료뿐이다. 나머지 상태는 그대로다.
- B203-HASH01 제품 해결, PERF-B2: OPEN
- B2·M4-2.1A: CONDITIONAL GO
- M4-2.1B/C·M4-3: LOCKED
- B2-ID-01·N03: HOLD
