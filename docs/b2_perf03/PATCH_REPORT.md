# PERF-03 변경 내용 (PATCH_REPORT)

- 기준: 브랜치 `b2-perf-03-cache-safety`
  - PERF-02 커밋 10개를 새 main `9255a54` 위로 옮겼다. patch-id가 모두 원래 커밋과 같다.
  - 그 위에 아래 커밋 3개를 더했다.

| 커밋 | 내용 | 파일 |
|---|---|---|
| `ef498e5` | B2-A06-P01 수정: 캐시는 `from_state`가 발급하고 메모리가 불변(bytes)인 스냅숏 배열에서만 쓴다 | `game/core/snapshot.py`(+74/−), `game/ai/snapshot_cache.py`(+86/−) |
| `d799432` | 반례 시험 23개 | `tests/test_b2_perf03_cache_safety.py` |
| `847f0e7` | 재현·불변성·벤치마크 도구 | `tools/b2_perf03/*`, `tools/b2_perf02/bench.py`·`paired.py` 옵션 추가(기본 동작은 그대로) |

## 유지한 것(PERF-02와 같음)
- P00: 스냅숏별 캐시
- P01 + P01b: 배열 변환 결과 고정
- P02: 시장 그래프
- P03 해시 접두사 + P03b: 건설 예치금 캐시 제거 유지, 복원하지 않음

## 바꾸지 않은 것
- AI 규칙, 평가 순서, 동점 처리, 난수, 명령 형식
- 엔진 수식과 Numba 커널
- 저장 형식
- 공식/후보 해시
- `test_ai_tick_overhead` 시간 제한

## StateSnapshot 변화(외부에서 보이는 것)
| 항목 | 이전 | 이후 |
|---|---|---|
| 배열 필드 | 읽기 전용 사본(OWNDATA) | 같은 dtype·shape·값의 C 순서 사본. 메모리는 bytes, `base`가 bytes |
| `setflags(write=True)` | 가능했다 | `ValueError` |
| `StateSnapshot` | — | 약한 참조를 지원(`weakref_slot=True`) |

- 저장소 안에서 스냅숏 배열에 쓰는 코드는 없다. 전체 시험 통과로 확인했다.
- 스냅숏 생성 시간 변화는 `eligibility_cost.json`과 `PAIRED_BENCHMARK_RESULTS.csv`의 snapshot 열에 있다.
