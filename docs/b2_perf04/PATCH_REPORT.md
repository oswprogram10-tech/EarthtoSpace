# PATCH_REPORT — B2-PERF-04 (캐시 의존성 계약)

- 브랜치: `b2-perf-04-cache-contract`
- 기반: PERF-03 `7b9e7f2`, 기준 main `9255a54`
- 커밋: `520be61`(수정), `b716985`(시험), `dc05a08`(도구), 이후 문서 커밋
- DET 후보 코드는 섞이지 않았다.

## 1. 바뀐 제품 파일

| 파일 | 바뀐 것 | 이유 |
|---|---|---|
| `game/core/snapshot.py` | `from_state`에서 배열 필드마다 `IssuedField(name, array, dtype, shape, strides, base, immutable)`를 기록한다. 등록부 값에 (약참조, 발급 pid, 읽기 전용 기록)을 둔다. `issued_fields()`를 추가했고, `issued_arrays()`는 읽기 전용 사본을 돌려준다. `os.register_at_fork`로 fork 자식에서 등록부를 비운다 | P01: 발급 이후 dtype·shape·strides가 바뀌어도 알 수 없었다. P02: 진단 dict가 내부 자료 자체였다. P03: fork 자식이 부모 등록을 물려받았다 |
| `game/ai/snapshot_cache.py` | `cached(snapshot, family, key, names, build)`. 필드 **이름**을 받아 매 호출마다 확인한다(발급 배열과 `is`, 불변 메모리, dtype·shape·strides·base). 확인된 배열을 build에 넘긴다. 키에 이름 목록을 넣었다. 슬롯에 pid를 둔다. `current_store()`는 읽기 전용 사본이다. 우회 사유 6종을 집계한다 | P01·P02: 배열 객체 정체성만 비교했다. 그래서 같은 객체의 해석 변경이나 같은 스냅숏의 다른 발급 배열로의 교체를 놓쳤다. P03: 슬롯이 fork로 복제됐다 |
| `game/ai/layers.py` | `_snap_list`·`_reachable_markets`가 필드 이름으로 캐시를 부른다. `_market_adjacency`는 스냅숏 대신 확인된 배열 5개를 인자로 받는다 | 확인한 배열과 계산에 쓰는 배열이 같아야 한다. 계산식과 반복 순서는 그대로다 |

계산식, 후보 생성, 판단 주기, 국가 순회 순서는 바꾸지 않았다(B2-U20).

## 2. 시험

| 파일 | 내용 |
|---|---|
| `tests/test_b2_perf04_cache_contract.py` (신규) | 41개 시험(+ POSIX 실제 fork 1개, Windows에서 건너뜀). 메타데이터 변경·복원, 필드 교체, 그래프 입력 교체·순서, 외부 배열, 진단 사본, pid 경계, at-fork 훅, pickle, 프로세스 풀 |
| `tests/test_b2_perf02_ai_cache.py`, `tests/test_b2_perf03_cache_safety.py` | 새 내부 API에 맞춘 도우미 호출만 고쳤다(`_market_adjacency(*arrays)`, `issued[f.name] is ...`). 기대값은 바꾸지 않았다 |

## 3. 도구

| 파일 | 용도 |
|---|---|
| `tools/b2_perf04/repro_a07.py` | 감사07 반례를 어떤 트리에서든 재현한다(PERF-03 → PERF-04 비교) |
| `tools/b2_perf04/eligibility_cost.py` | 자격 확인 비용 마이크로벤치마크 |
| `tools/b2_perf04/summarize.py` | 쌍비교 표. PERF-03 summarizer에 PERF-03 대비 비율을 추가했다 |
| `tools/b2_perf04/tail_report.py` | P99·최대 꼬리 재검토. 측정만 하고 원인은 특정하지 않는다 |
| `tools/b2_perf02/bench.py` | 읽기 전용 캐시 저장소(MappingProxyType) 크기 추정 1줄 |

## 4. 바뀌지 않은 것
- 엔진, 경제, 저장 형식, 수치 계약, 공식 해시
- `test_ai_tick_overhead` 한도
- 캐시 대상 2종(tolist, reachable/market_adj). 새로 캐시한 것은 없다.
