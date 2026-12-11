# B2-PERF-03 판정

**READY_FOR_INDEPENDENT_AUDIT**

이 판정은 독립 재검수를 받을 준비가 됐다는 뜻이다. GO가 아니다. main에 병합하지 않았고, PERF-B2는 OPEN이다.

| 항목 | 결과 |
|---|---|
| B2-A06-P01 반례(감사06 + 변형 5) | PASS: PERF-02 5 STALE → PERF-03 6/6 PASS |
| 소유권 계약(발급 스냅숏 + 발급 배열 + bytes 메모리) | PASS |
| 반례 시험 23개(aliasing, 플래그 재설정, 외부 참조, 저장/불러오기/새 게임, id 재사용, 스레드, 프로세스, 메모리 증가 등) | PASS |
| AI 명령·주별 상태 불변성(main / PERF-02 / PERF-03 켬·끔·신뢰 안 함, 9사례) | PASS 36/36 |
| 캐시 켬/끔 직접 비교 | PASS 27/27 |
| 저장→불러오기→계속 | PASS |
| 성능(Windows): PERF-03 ≈ PERF-02 | PASS. 600/40 AI 0.978×PERF-02, 0.496×main |
| 성능(Linux) | NOT RUN |
| 빠른 전체 시험 / 전체 시험 | PASS / 770 통과, 2 건너뜀, 0 실패 |
| 기준 해시 | PASS(변경 없음) |
| `test_ai_tick_overhead` 제한 | 변경 없음. 부하 중 1회 실패 후 단독 재실행 통과 |
| 독립 반증 시도 | NOT AVAILABLE(Codex 요청) |
