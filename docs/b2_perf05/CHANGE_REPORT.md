# CHANGE_REPORT — B2-PERF-05 (브랜치 `b2-perf-05-small-scenario`)

브랜치는 보류 브랜치 `b2-merge-02-perf04-held`의 `de21c84`(= `9255a54` + PERF-04 제품 `1893b6e` + 문서)에서 갈라졌다.

| 커밋 | 내용 | 바뀐 파일 |
|---|---|---|
| `3ce491a` | P05-01: 스냅숏 발급 비용 절감 | `game/core/snapshot.py` |
| `fe97244` | P05-03: 교역로 쌍을 스냅숏당 한 번만 만듦 | `game/ai/layers.py` |
| `5104c30` | P05-02: 한 필드 캐시 적중 빠른 경로 | `game/ai/snapshot_cache.py`, `game/ai/layers.py` |
| `b70cf8a` | 시험 27개 | `tests/test_b2_perf05_small_scenario.py` (새 파일) |
| (문서 커밋) | 보고서 | `docs/b2_perf05/`, `docs/b2_perf_05_report.md`, `docs/HANDOFF.md` |

## 1. P05-01 스냅숏 (`snapshot.py`)
- `_ro_copy`:
  - 1차원 배열은 `np.frombuffer(bytes)` 결과를 그대로 쓴다. 이 결과는 이미 원래 배열과 같은 모양·간격의 C 연속 배열이다. 2차원 이상과 0차원은 이전처럼 reshape한다.
  - 메모리는 여전히 변경할 수 없는 bytes이고, 쓰기 불가이며, 원래 상태와 메모리를 공유하지 않는다.
  - 1차원 배열의 `base`는 이제 frombuffer 배열이 아니라 bytes 객체다. 발급 기록은 그 시점의 base를 그대로 기록하고, 자격 확인도 그 기록과 비교하므로 계약은 같다.
- `_register_issued`:
  - 필드 이름 튜플을 모듈 로드 때 한 번만 만든다(`_SNAPSHOT_FIELD_NAMES`).
  - IssuedField를 `tuple.__new__`로 만든다. 같은 타입, 같은 값이다.
  - has_immutable_memory를 함수 호출 대신 같은 두 조건(WRITEABLE 꺼짐, base 사슬의 끝이 bytes)으로 직접 확인한다.
- 측정(최솟값): 93개 필드 복사 125~133→80~88µs, 발급 기록 94~112→53µs.

## 2. P05-03 교역로 쌍 (`layers.py`)
- `_active_route_pairs`는 교역로 배열 4개에만 의존하고, 묻는 국가와는 무관하다.
- `cached()`를 거쳐 스냅숏당 한 번만 만든다. 같은 4개 필드에 대해 정체성·메타데이터 확인을 하고, 거절되면 현재 배열로 계산한다. 값은 frozenset으로 보관한다.
- 호출한 쪽은 매번 새 `set`을 받는다. `evaluate_l1_emergency`가 이 집합에 원소를 추가하기 때문이다.
- 측정: AI 주당 0.096ms(main) → 0.053ms(5개국). 국가가 많을수록 효과가 크다(PERFORMANCE_COMPARISON 참조).

## 3. P05-02 한 필드 적중 경로 (`snapshot_cache.py`, `layers.py`)
- `cached_field(snapshot, family, name, build)`는 `cached(snapshot, family, name, (name,), build)`와 같다.
- 적중일 때만 직접 답한다. 확인 항목은 `cached()`와 똑같다.
  - 슬롯의 스냅숏 정체성, 매번 부르는 `os.getpid()`
  - 발급된 배열인지, 불변 메모리인지
  - 발급 시점의 dtype·shape·strides·base
- 키와 적중 카운터도 `cached()`와 같다.
- 꺼짐, 비신뢰 스냅숏, 확인 실패, 미적중은 모두 `cached()`로 넘긴다. 따라서 우회 사유와 미적중 집계, 값 생성은 이전 코드가 그대로 한다.
- `_snap_list`가 이 경로를 쓴다.
- 첫 구현은 `os.getpid`를 가져올 때 한 번만 바인딩했다. 그래서 기존 시험 `test_simulated_pid_boundary`(getpid를 바꿔 프로세스 경계를 흉내 냄)가 실패했고, 커밋 전에 매번 `os.getpid()`를 부르도록 고쳤다.
- 측정: 적중 1.20→0.78µs.

## 4. 시도했지만 넣지 않은 것
- **P05-02a (dtype 정체성 우선 비교):** 효과가 측정 잡음 안에 있어 뺐다.
- **P05-04 (작은 배열은 직접 계산하는 결정론적 규칙):** 넣지 않았다.
  - 남은 차이의 대부분은 호출마다 하는 필드 확인 비용이다. 국가당 몇십 번의 작은 배열 조회마다 0.4~0.8µs가 든다.
  - 이 규칙을 넣으면 값은 같지만 캐시 카운터가 바뀐다. 기존 시험이 작은 스냅숏에서 정확한 카운터(예: `STATS["tolist"] == [1, 1, 0]`)를 확인하고 있다. 그러면 기존 시험의 기대값을 바꿔야 하는데, 이번 작업 범위에서 하지 않았다.
  - 필수 목표(기존 한도 통과)는 이 규칙 없이 달성했다.

## 5. 바뀌지 않은 것
- AI 판단 함수의 후보·판단 요소·주기·정보 범위, 국가별 규칙
- 엔진·경제·인구·저장 코드, 저장 형식 6, A0 계약
- 기존 시험과 합격 기준(시간 한도 포함). 기존 시험 파일은 하나도 바꾸지 않았다.
- DET-04, B_cos, R2D, SPACE-FUTURE-01, 공식 기획서
