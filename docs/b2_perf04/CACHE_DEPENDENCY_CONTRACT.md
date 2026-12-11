# 캐시 의존성 계약 (CACHE_DEPENDENCY_CONTRACT) — B2-PERF-04

관련 결정: B2-U14(필드별 정체성, dtype·shape·strides), B2-U15(읽기 전용 진단, 프로세스 격리), B2-U20(정확성을 희생하는 최적화 금지).
관련 결함: B2-A07-P01, P02, P03.

## 1. 발급 기록 (`game/core/snapshot.py`)

`StateSnapshot.from_state`가 스냅숏을 만들 때, 배열 필드마다 `IssuedField`를 한 번 기록한다. 이 기록은 바꿀 수 없는 튜플이다.

| 항목 | 내용 |
|---|---|
| `name` | 필드 이름 |
| `array` | 그 필드에 발급한 배열 객체 자체(같은지는 `is`로 비교) |
| `dtype`, `shape`, `strides` | 발급 당시 값 |
| `base` | 발급 당시 `array.base`(같은지는 `is`로 비교. NumPy 2.2.6은 `data` 재할당을 거부한다) |
| `immutable` | 발급 당시 메모리가 바꿀 수 없는 `bytes`인지 |

- 등록부는 `id(스냅숏) → (약참조, 발급 pid, 읽기 전용 {필드: IssuedField})` 형태다.
  - 약참조는 `is`로 비교한다. 그래서 해제된 id를 재사용한 객체를 발급 스냅숏으로 오인하지 않는다.
  - pid가 현재 프로세스와 다르면 신뢰하지 않는다.
  - POSIX에서는 `os.register_at_fork`가 fork 자식의 등록부를 비운다.
- 공개 함수
  - `issued_fields(snap)`: 읽기 전용 기록을 돌려준다. 이 프로세스가 발급하지 않은 스냅숏이면 `None`.
  - `issued_arrays(snap)`: 진단용. `{필드: 배열}`의 읽기 전용 **사본**이다.

## 2. 캐시 호출 계약 (`game/ai/snapshot_cache.py`)

`cached(snapshot, family, key, names, build)`

- `names`: 값이 의존하는 스냅숏 필드 이름. 계산이 받는 순서대로 준다.
- `build(arrays, sub)`
  - `arrays`: 확인을 통과한 바로 그 배열들이다. 우회할 때는 현재 필드 값이다.
  - `sub(name, fn)`: 같은 확인에서 나온 중간값(예: 시장 그래프)을 같은 칸에 기억한다.
- 저장 키: `(family, names, key)`. 필드 이름 목록이 키에 들어간다.

### 매 호출(적중과 미적중 모두)에서 확인하는 것

| 순서 | 확인 | 실패 시 우회 사유 |
|---|---|---|
| 0 | 캐시가 켜져 있다 | `disabled` |
| 1 | 이 프로세스가 발급한 스냅숏이다(`issued_fields`가 None이 아님). 칸의 pid가 현재 pid와 같다 | `untrusted_snapshot` |
| 2 | 각 이름에 대한 발급 기록이 있다 | `unknown_field` |
| 3 | `getattr(snapshot, 이름) is 기록.array` | `foreign_array` |
| 4 | 기록.immutable | `mutable_memory` |
| 5 | 현재 `dtype == 기록.dtype`, `shape == 기록.shape`, `strides == 기록.strides`, `base is 기록.base` | `metadata_changed` |

- 우회하면 현재 필드 값으로 원래 비캐시 코드를 실행한다. 입력을 원래 자료형이나 형태로 강제로 되돌리지 않는다. 오류가 나면 비캐시 경로의 오류가 그대로 나온다.
- 메타데이터를 원래대로 돌려놓으면, 저장해 둔 값은 다시 유효하다. 메모리도 해석도 발급 당시와 같기 때문이다. 시험이 이를 확인한다.
- 배열 전체를 다시 복사하거나 해시하지 않는다. 확인 비용은 필드 하나에 비교 5회다(측정값은 eligibility_cost 표).

## 3. 실제 계산 입력 전수 검토

`snapshot_cache.cached`를 부르는 곳은 `game/ai/layers.py`의 두 곳뿐이다(`grep _SC.cached`).

| 캐시 | 계산 | 실제 입력 | `names` | 키에 없는 입력 |
|---|---|---|---|---|
| `tolist` (`_snap_list`) | `_freeze(arr.tolist())` | 그 배열 하나(값·dtype·shape·strides) | `(name,)` | 없음 |
| `reachable` (`_reachable_markets`) | `_bfs_markets(adj, start)` | 그래프 `adj`, `start` | `_REACHABLE_INPUTS` 5개 | 없음. `start`가 key다 |
| `market_adj` (sub) | `_market_adjacency(5개 배열)` | `market_owner_country_id.shape[0]`, `edge_from_region`, `edge_to_region`, `edge_capacity_max`, `region_market_id` | 같은 5개, 같은 순서 | 없음 |

- 그래프 계산은 국가·법률·외교·소유를 보지 않는다(PERF-02 P02 검토와 같다). `_market_adjacency`는 이제 스냅숏이 아니라 확인된 배열 5개를 인자로 받는다. 그래서 확인한 것과 계산에 쓰는 것이 같다.
- `_snap_list_prefix`는 `_snap_list` 결과를 자르기만 한다.
- 캐시를 쓰지 않는 다른 AI 계산(해시 접두부 등)은 순수 함수다. 이번 계약의 대상이 아니다.

## 4. 진단 경로

| 함수 | PERF-03 | PERF-04 |
|---|---|---|
| `current_store()` | 내부 dict 자체(수정 가능) | 읽기 전용 **사본**(MappingProxyType). 값은 튜플·frozenset·숫자 |
| `issued_arrays(snap)` | 내부 `{id: 배열}` dict(수정 가능) | `{필드: 배열}`의 읽기 전용 사본 |
| `issued_fields(snap)` | 없음 | 내부 기록의 읽기 전용 프록시. 기록은 불변 튜플이고, `_replace`는 사본을 만든다 |
| `current_entries()` | 정수 | 정수 |
| `STATS`, `BYPASS_REASONS` | 계수기 | 계수기(그대로). 바꿔도 캐시 값은 바뀌지 않는다 |

- 모듈 내부 이름(`_ISSUED`, `_local`)을 직접 고치는 것은 Python에서 막을 수 없다. 보호 경계로 주장하지 않는다.

## 5. 프로세스

| 경우 | 동작 | 근거 |
|---|---|---|
| 현재 프로세스가 만든 스냅숏 | 캐시 사용 | 시험 |
| fork 전에 부모가 만든 스냅숏 | 자식에서 우회. 등록부는 at-fork 훅이 비우고, pid도 다르다 | Windows: pid 모의 시험, 훅 함수 직접 시험. 실제 fork 시험은 POSIX 전용(Windows에서 건너뜀) |
| fork 자식이 새로 만든 스냅숏 | 캐시 사용 | 위와 같음 |
| spawn/pickle로 전달된 스냅숏 | 우회(등록되지 않은 새 객체) | 시험, repro |
| ProcessPoolExecutor 경로 | 인자가 pickle된다. 자식은 우회한다. 명령은 순차 실행과 같다 | 시험 |
