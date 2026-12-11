# Codex 독립 재검수 요청 — B2-PERF-04 (캐시 의존성 계약)

- 브랜치: `b2-perf-04-cache-contract` (기반 PERF-03 `7b9e7f2`, 기준 main `9255a54`)
- 이것은 **병합 요청이 아니라 재검수 요청(B2-AUDIT-08)이다.**

## 1. 감사07 반례 재현
```
python -I tools/b2_perf04/repro_a07.py --root <PERF-03 checkout 7b9e7f2> --out <new empty dir>
python -I tools/b2_perf04/repro_a07.py --root <this branch>             --out <new empty dir>
python -I tools/b2_perf03/repro_alias.py --root <this branch> --out a06.csv    # 감사06 별칭 6개
pytest tests/test_b2_perf02_ai_cache.py tests/test_b2_perf03_cache_safety.py tests/test_b2_perf04_cache_contract.py
```
- 기대 결과:
  - metadata: PERF-03 STALE 5 → PERF-04 MATCH 5
  - 필드 정체성: STALE 4 → MATCH
  - 진단: STALE 3 → BLOCKED_BY_OBJECT
  - 모의 pid 경계: INHERITED → BYPASS

## 2. Linux에서 꼭 확인해 주었으면 하는 것
1. 실제 fork. `test_real_fork_child`는 POSIX 전용이라 Windows에서 건너뛰었다.
   - 부모가 발급한 스냅숏: 자식에서 BYPASS여야 한다.
   - 자식이 새로 만든 스냅숏: CACHE_USED여야 한다.
2. `repro_a07.py`의 fork 행. Windows에서는 NOT_AVAILABLE이었다.
3. 쌍비교 성능(600지역/40국/AI 켬)
   - 감사07 Linux 값: PERF-02 39.150ms, PERF-03 39.806ms
   - PERF-04가 이 수준을 유지하는지 본다.
   - P99·최대 지연을 PERF-02/03과 같은 방식으로 다시 측정한다.
   - 원인은 측정 없이 특정하지 않는다.
   - 명령 예: `python -I tools/b2_perf02/paired.py --out <dir> --reps 5 base=<main> perf02=<..> perf03=<..> perf04=<this> "perf04off=<this>|--cache off"`

## 3. 바뀌지 않았어야 하는 것
- AI 명령과 매주 상태 해시
  - 9개 사례 × 5개 변형 = 45개 비교, 11,775주, 명령 19,770개. Windows에서 main과 모두 같았다.
- 저장→불러오기→계속 진행이 끊지 않고 진행한 것과 같아야 한다.
- `test_ai_tick_overhead` 한도는 그대로다.
