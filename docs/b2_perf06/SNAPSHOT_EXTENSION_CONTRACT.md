# SNAPSHOT_EXTENSION_CONTRACT — FIX06-01 (StateSnapshot 확장 유형의 발급 범위)

## 1. 문제 (B2-AUDIT-09)
PERF-05 P05-01b는 발급 기록을 만들 때 `StateSnapshot` 자신의 필드 이름 튜플(`_SNAPSHOT_FIELD_NAMES`)을 모든 유형에 썼다. 그래서 `StateSnapshot.from_state()`를 거쳐 만들어지는 데이터클래스 하위 유형이 배열 필드를 추가하면, 그 필드는 발급 기록에서 빠졌다. PERF-04는 `dataclasses.fields(snap)`로 실제 필드를 읽었으므로 빠지지 않았다.

결과적으로 값이 틀리지는 않았다. 기록에 없는 필드는 `unknown_field`로 우회되어 매번 정확하게 계산된다. 다만 다음 두 가지가 PERF-04와 달랐다.
- 기록 범위
- 그 필드의 캐시 사용과 우회 사유(예: 쓰기 가능한 필드는 PERF-04에서 `mutable_memory`, PERF-05에서 `unknown_field`)

제품 안에는 하위 유형을 쓰는 코드가 없다.

## 2. 고른 방식 (최소 변경)
`_register_issued`에서 필드 목록을 고르는 한 줄만 바꿨다.
```python
names = _SNAPSHOT_FIELD_NAMES if type(snap) is StateSnapshot else tuple(f.name for f in fields(snap))
```
- 정확히 `StateSnapshot`이면 미리 만든 튜플을 그대로 쓴다. PERF-05의 최적화는 유지된다.
- 다른 유형(하위 유형, 데이터클래스가 아닌 하위 클래스)이면 PERF-04처럼 매번 실제 필드 구성을 읽는다.
- 레코드를 만드는 나머지 코드(IssuedField, 불변 메모리 판정)는 같다.

| 검토한 대안 | 판단 |
|---|---|
| 유형별 필드 이름 캐시(`{type: names}`) | 하위 유형에서도 `fields()` 비용(약 9µs)을 아낄 수 있다. 하지만 제품에 하위 유형 사용처가 없어 이득이 없다. 상태(사전)가 하나 늘고, 클래스가 나중에 바뀌는 특이한 경우를 따로 다뤄야 한다. 넣지 않았다 |
| 모든 유형에 `fields()`를 다시 쓰기 | PERF-05 P05-01b 이득의 일부(약 9µs/스냅숏)를 되돌린다. 넣지 않았다 |

표준 경로에 더해진 것은 `type(snap) is StateSnapshot` 비교 하나다. 비용은 측정 잡음 수준이고, `eligibility_cost` 결과는 PERFORMANCE_COMPARISON에 있다.

## 3. 확인
### 3.1 세 트리 비교 (`code/ext_probe.py`, 같은 하위 유형 정의)
| 유형 | 배열 필드 | PERF-04 기록 | PERF-05 기록 | PERF-06 기록 | PERF-04 구성과 같음 (04 / 05 / 06) |
|---|---|---|---|---|---|
| StateSnapshot | 93 | 93 | 93 | 93 | 예 / 예 / 예 |
| Ext (읽기 전용 1차원 1개 추가) | 94 | 94 | **93** | 94 | 예 / **아니오** / 예 |
| Ext2 (Ext + 2차원 읽기 전용 + 쓰기 가능 1차원) | 96 | 96 | **93** | 96 | 예 / **아니오** / 예 |

추가 필드에서 캐시를 켰을 때의 동작:

| 필드 | PERF-04 | PERF-05 | PERF-06 |
|---|---|---|---|
| 읽기 전용 추가 필드 | 적중 1 / 미적중 1 | 우회 2 (`unknown_field`) | 적중 1 / 미적중 1 |
| 쓰기 가능 추가 필드 | 우회 2 (`mutable_memory`) | 우회 2 (`unknown_field`) | 우회 2 (`mutable_memory`) |

모든 경우 캐시를 켠 값과 끈 값이 같다. 2035 0~100주의 표준 스냅숏 101개는 세 트리 모두 PERF-04 구성과 같다(101/101).

### 3.2 새 시험 15개 (`tests/test_b2_perf06_snapshot_extension.py`)
- 발급 기록이 PERF-04 구성과 같다: StateSnapshot, 1단계·2단계 하위 유형, 데이터클래스가 아닌 하위 클래스. 표준 필드가 먼저 오고 순서도 같다.
- 추가 필드의 불변 여부가 메모리 종류대로 기록된다.
- 표준 유형은 `fields()`를 부르지 않고, 확장 유형만 부른다.
- 추가 필드에서 캐시가 표준 필드와 똑같이 동작한다: 적중·미적중, 메타데이터 변경과 되돌림, 다른 배열로 바꿔치기, 쓰기 가능 메모리, 다른 pid, 비신뢰 복사본. `cached_field`와 `cached()`의 결과·카운터도 같다.
- 확장 스냅숏으로 6주 동안 AI를 돌린 명령과 상태 해시가 표준 스냅숏과 같다(캐시 켬·끔 모두).

| 같은 시험을 돌린 곳 | 결과 |
|---|---|
| PERF-06 | 15/15 통과 |
| 수정을 뺀 PERF-05 코드 | 9개 실패 |
| PERF-04 트리 | PERF-05 전용 기능을 쓰는 2개만 실패, 계약 항목 13개 통과 |

### 3.3 유지된 계약
- 읽기 전용: 복사본 생성은 그대로다.
- 프로세스별 격리: `_ISSUED`의 pid 확인, fork 훅, 빠른 경로의 `os.getpid()`가 그대로다.
- 진단 분리: `issued_fields`와 `issued_arrays`는 읽기 전용 프록시다.
- 회귀 결과는 CACHE_CONTRACT_REGRESSION.md에 있다.
