# B2-DET-02 보고서 — B_cos 제품 적용 후보와 수치 규약

- 브랜치: `b2-det-02`
- 기준: main `1fa78d3`
- 최종 SHA: 보고서 커밋 뒤 `docs/b2_det02/TEST_RESULTS.md` 끝에 적는다
- 상태: **제품 적용 후보.** main 병합, 기본값 변경, 공식 해시 변경 없음. B2 완료 아님.

## 1. 무엇이 바뀌었나
- **수치 규약 두 가지.**
  - `LEGACY_A0`(0): 지금 제품 그대로이며 기본값이다.
  - `DETERMINISTIC_B_COS`(1): 궤도 위상 벌점 하나만 결정론 cos(`det_cos`)로 계산한다.
- **켜는 방법.** 새 게임을 만들 때 직접 지정하거나(`load_scenario(..., numeric_contract=...)`, `run_headless --numeric-contract`), 기존 저장을 명시적으로 변환할 때만 B_cos가 된다. 자동 전환은 없다.
- **바뀐 파일(제품 코드 10개, +607/−28).**
  - 새 파일:
    - `game/core/detmath.py`: 커널, 상수 19개, 라이선스.
    - `game/core/numeric_contract.py`: 규약 상수, 파싱, 정의역 검사.
    - `game/core/numeric_contract_migration.py`: 명시적 변환.
  - `state.py`: 필드 2개, 해시 태그(B_cos일 때만).
  - `persistence.py`: 형식 7 머리, 손상 검사, 정의역 검사.
  - `engine.py`: 로드와 매주 틱 앞에서 정의역 검사, 질의 도우미.
  - `market.py`: stage4 커널에 규약 인자를 추가하고 위상 호출 9곳을 바꿨다.
  - `escrow.py`: stage1 커널 `_c`와 옛 서명의 감싸기 함수.
  - `logistics.py`, `state_diff.py`: 질의·UI 표시가 규약을 따르도록 했다.
- **도구와 테스트(+1,484줄).**
  - `tests/test_b2_det02_numeric_contract.py`: 42개.
  - `tests/data/b2_det02_golden_cos.npz`: 골든 벡터 88,512개.
  - `tools/b2_det02/*`: 증거 수집, 매트릭스, 비교, IR, 저장, 변환 CLI, 후보 해시.
  - `tools/run_headless.py`: 옵션 하나.

## 2. 어떻게 확인했나 (수치)
| 확인 | 결과 |
|---|---|
| A0 회귀: DET-02 A0 vs main, 24조건 × 1000주(m1/1836/1957/2035 × 시드 42/777/1000 × AI 켬/끔), 매주 해시·AI 명령·원장·지역 인구 | **24/24 같음** |
| A0 vs EVIDENCE-01 A0 (전체 구성요소 92~93개, 배열 218개) | **5/5 같음** |
| 제품 B_cos vs 실험 B_cos(EVIDENCE-01), 6조건 | **6/6 같음** (배열만 본 해시, 구성요소, 배열, 원장, AI) |
| B_cos 반복 실행 | 2/2 같음 |
| B_cos 24조건 × 1000주 | 모든 주가 유한, 원장 합계 일치, smoke/규약 실패 0. 2035는 278주 또는 335주부터, 1957 AI 켬은 335주부터 A0와 갈라진다. 1836, m1, 1957 AI 끔은 갈라지지 않는다. 1000주째 지역별 인구는 A0와 같고, B_cos에서만 무너진 지역은 0개 |
| 골든 벡터 88,512개 | Numba와 Python 결과가 비트 단위로 같음 |
| IR / 기계어 | B_cos 경로: libm 0, FMA 0, fast-math 플래그 0. 숙주 커널 2개도 FMA·플래그 0. 대조군(fastmath=True)은 플래그와 FMA를 찾아냄 |
| 저장 | A0 저장이 main과 8/8 바이트 같음. B_cos 저장→불러오기→계속이 3시나리오 모두 50/50주 같음. main은 B_cos 저장을 거부 |
| 변환 | 원본 sha256 그대로, 배열 해시 그대로, 변환본 10주 진행 정상. 거부 3종은 파일을 남기지 않음 |
| 정의역 | 경계 d / d+1, ±0, NaN, ±Inf, 1e7, -1e300, 2^30주, 손상 저장 12종 → 거부하거나 NaN(플랫폼 cos 대체 없음, 상태 변경 없음) |
| 공식 해시 | `--check` 1 OK + 6 CANDIDATE, `--check --official` 종료 코드 1. 둘 다 main과 같다 |
| 빠른 테스트 | 726 통과, 1 실패, 1 건너뜀. 실패는 `test_ai_tick_overhead`(시간 측정)로, 세 브랜치를 동시에 돌린 부하 때문이다. 단독으로 다시 돌리면 통과하고 main도 같다. 그 뒤 추가한 fastmath 테스트 1개도 통과 |
| 전체 테스트 | `TEST_RESULTS.md` |

## 3. 남은 문제
- **Linux 재현(미검증).** B_cos가 Linux에서도 같은 비트를 내는지는 Codex에 요청해야 한다(`CODEX_REQUEST.md`).
- **새 게임 기본값, 최종 필드·버전 이름, 공식 해시 교체.** 사용자 결정이 필요하다(`USER_DECISIONS_REQUIRED.md`).
- **UI 표시.** 다음 창 계산은 약 9,400년 경계 직전에 오류를 낼 수 있다(도달 불가). PySide6 화면 자체는 미검증이다.
- **변환 도구의 경쟁 조건.** 대상 파일을 동시에 만들면 덮어쓸 수 있다(문서화함).
- **A0 자체의 교차 OS 차이.** B203-HASH01은 A0에 그대로 남는다. 제품 해결 상태는 OPEN 유지.
