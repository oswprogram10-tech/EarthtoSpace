# ETS-M5B-ROUTE-INTAKE-R2 — B 단독 최적화 × 주문 예치 가격 비교 (진행 중)

2026-12-25. 비교 실험만 승인됨. 채택·PR·병합·공식 해시 변경 없음, 기본 꺼짐.
브랜치 `claude/m5b-route-intake-r2-comparison`, 시작점 R1 `7d65ac469af3df38669c4ebd68e01b7a502fae4c`(main #83 `7f7f2ba0` 위).

**상태: 미완료.** 지금까지 저장한 것은 좁은 재현 증거뿐이다. 최적화 B와 예치 가격 후보 P의 코드·장기 비교는 아직 이 브랜치에 없다.

- 예치 가격: `geo_fuel_B1000.csv`. 시드 1000 B, GEO, W2501~2700. 198주 모두 W−2 가격을 썼다. W2616 예치 1539.0100898, 정산가 1079.0050720805, 구매 1.4263233136.
- 프시케: `psyche_cargo.csv`(B 시드 42 W2848~2958, B 시드 8 W3117~3180과 같은 기간의 기본), `psyche_uid91132_legs.csv`.
- Windows/Linux 차이: `cos_linux.npz`와 `tools/m5b_route_intake_r2_cos.py --compare`. Windows에서 돌리면 어느 각도가 다른지 바로 나온다.
