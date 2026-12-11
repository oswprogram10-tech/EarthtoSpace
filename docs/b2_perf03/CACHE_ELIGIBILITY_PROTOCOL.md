# 캐시 사용 자격 절차 (CACHE_ELIGIBILITY_PROTOCOL) — B2-PERF-03

`game.ai.snapshot_cache.cached(snapshot, family, key, arrays, build)` 한 번의 호출:

1. 캐시가 꺼져 있으면 `build()`를 부르고 `disabled`로 센다.
2. 이 스레드의 칸이 같은 스냅숏 객체(`is`)이면 그 칸을 쓴다.
   아니면 `issued_arrays(snapshot)`을 본다. 없으면 `build()`를 부르고 `untrusted_snapshot`으로 센다. 이 경우 칸을 바꾸지 않는다.
   있으면 새 칸을 만든다(스냅숏 강한 참조, 발급 배열 목록, 확인한 배열 집합, 값 저장소).
3. 입력 배열마다 아직 확인하지 않았으면:
   - 발급 목록의 같은 id 항목이 그 배열 객체 자신인지 본다(`is`). 아니면 `foreign_array`.
   - `has_immutable_memory(a)`를 본다. 읽기 전용이고, base 사슬 끝이 `bytes`여야 한다. 아니면 `mutable_memory`.
   - 통과하면 확인한 집합에 넣는다.
4. 우회 사유가 있으면 `build()`를 부르고 그 사유를 센다. 값은 저장하지 않는다.
5. 자격이 있으면 (family, key)로 찾는다. 있으면 적중, 없으면 `build()`를 저장한다(미적중).

비용
- 정상 경로에서 같은 칸·같은 배열을 다시 부르면 집합 조회 한 번이다.
- 처음 확인할 때만 등록부 조회 + base 사슬 1~2단계 + `type(...) is bytes` 비교를 한다.
- 실측은 `eligibility_cost.json`(측정 도구 `tools/b2_perf03/eligibility_cost.py`)에 있다.

시험
- `tests/test_b2_perf03_cache_safety.py`: 반례 23개, 캐시 경로와 비캐시 기준 경로의 값을 비교한다.
- `tools/b2_perf03/repro_alias.py`: 같은 반례 6개를 PERF-02(수정 전)와 PERF-03(수정 후)에서 실행한다.
