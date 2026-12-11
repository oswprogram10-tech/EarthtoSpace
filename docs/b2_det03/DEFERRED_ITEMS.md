# 미룬 항목 (DEFERRED_ITEMS) — B2-DET-03

| ID | 상태 | 분류 | 우선순위 | 처리 | 근거 | 사용자 결정 |
|---|---|---|---|---|---|---|
| B2-A06-D04 | OPEN | 장기 실행·물류 UI 경계값 | P2(기존 유지) | 후속 과제, 병합 차단 아님 | B2-AUDIT-06 | B2-U11 |

**재현 조건**(감사06 `evidence/domain-save.json`)
- `logistics.compute_next_window_weeks(week, offset=0, synodic=2, numeric_contract=B_cos)`
- 주차 524282~524286은 정상이다. 주차 524287에서는 다음 창을 524288까지 찾다가 `NumericDomainError`가 난다.
- 현재 위상 값 자체(`compute_edge_phase_penalty`)는 유효하다.

**영향 범위**
- B_cos 게임만 해당한다. 약 1만 년 뒤의 물류 다음 창 조회(UI·경로 표시)에서만 생긴다.
- 일반 시나리오 실행에서는 재현되지 않았다(int16 위상에서 주차 0~491,519는 모든 간선이 정의역 안).
- 불러오기 검사(`phase_domain_errors`)는 그 주의 틱 계산이 정의역을 벗어나는 저장을 이미 거부한다.

**이번 작업에서 하지 않은 것**
- 물류 조회 구조를 바꾸지 않았다.
- 주차 제한을 낮추지 않았다.
- 새 최대 플레이 기간을 정하지 않았다.
