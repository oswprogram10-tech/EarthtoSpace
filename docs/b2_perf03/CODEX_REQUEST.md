# Codex 독립 재검수 요청 — B2-PERF-03 (AI 캐시 안전성)

브랜치 `b2-perf-03-cache-safety`, 기준 main `9255a54`. **병합 요청이 아니라 재검수 요청이다.** PERF-B2는 계속 OPEN이다.

## 1. 감사06 B2-A06-P01 재현
```
python -I tools/b2_perf03/repro_alias.py --root <PERF-02 checkout> --out before.csv   # 5 STALE expected
python -I tools/b2_perf03/repro_alias.py --root <this branch> --out after.csv         # 6 PASS expected
```

## 2. 소유권 계약 반증 시도
`CACHE_OWNERSHIP_CONTRACT.md` 기준이다. 아래 방법으로 오래된 값을 얻을 수 있는지 시도해 주기 바란다.
- 발급 스냅숏의 배열을 바꾸거나 바꿔 끼우기
- 같은 id를 가진 다른 객체 만들기
- 스레드 또는 프로세스 사이에 캐시 공유시키기
- bytes 메모리를 파이썬 수준에서 고치기

시험: `pytest tests/test_b2_perf03_cache_safety.py tests/test_b2_perf02_ai_cache.py`

## 3. 불변성
- 9개 사례(2035×3시드, 1957×2, M1, 1836, 600/40, 500/1)에서 AI 명령과 주별 상태 해시가 같아야 한다. 비교 대상은 main, PERF-02, PERF-03(캐시 켬/끔/신뢰하지 않는 스냅숏)이다.
  - 실행: `tools/b2_perf03/inv_run.py`, 그다음 `tools/b2_perf02/invariance.py`
- 저장→불러오기→계속 결과가 네 트리에서 같아야 한다: `tools/b2_perf03/resume_check.py`

## 4. Linux 성능 재측정
- 감사06과 같은 기준으로 600/40 AI 켬, 500/1, 1000/1, 1836을 측정한다: `tools/b2_perf02/paired.py`
- 변형 5개: base, perf02, perf03, `perf03|--snapshot untrusted`, `perf03|--cache off`
