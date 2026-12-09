# EarthtoSpace — M3.5 안정화 및 코드 결함 수정 완료 보고서

- **기준 커밋:** `c104ead83a1f9f049cee64bf20fe61eed2b3df6b`
- **작업 범위:** M3.5 안정화 (`P0-01`~`P0-06`, `P1-01`~`P1-04`, M3 외부 감사 `P0-1`~`P0-5`, `P1-1`~`P1-5`, `P2-1`~`P2-7`, §5 정합성, §6 테스트/CI/장기 검증)
- **실행 환경:** Windows 11, Python 3.12.9 (`.venv`), NumPy 2.x, Numba (JIT 활성), PySide6, ModernGL

---

## 1. 발견된 문제의 실제 재현 여부

| ID | 결함 / 감사 항목 | 재현 여부 | 기준 커밋(`c104ead`) 확인 내용 |
|---|---|---|---|
| **P0-01** | 지역 재화 공급 0일 때 충족률 100% 오류 | **재현됨** | `game/economy/market.py` 구 441행: `fill_r = 1.0 if (loc_sup <= 0.0 or loc_sup >= loc_dem)`로 공급 0이 전량 충족(적자율 0) 처리됨. |
| **P0-02** | 건물 파산 조건(`wages_paid < 0.5*wages_due and total_emp == 0`) 모순 | **재현됨** | `total_emp == 0`이면 `wages_due == 0`이므로 비음수 임금에서 발동 불가. |
| **P0-03** | 동일 시장 내 전략 재화 순간 이동 | **재현됨** | `market.py` 구 354~378행이 동일 시장 소속 지역 비축고를 합산하여 타 지역 재고 직접 차감 허용. |
| **P0-04** | 다중 경유 물류 경로가 병목 1개 엣지만 전달 | **재현됨** | `game/economy/logistics.py` 구 `find_market_connecting_edge_or_multihop()`가 병목 엣지 1개만 반환, CHI->BRZ 화물이 엉뚱한 기점/종점 매핑. |
| **P0-05** | 건설 및 PM 변경 명령 검증 부재 (국고 0 증축 등) | **재현됨** | `game/core/engine.py` 구 394~435행이 `bldg_level`을 즉시 +1하고 `min(500, treasury)`만 차감, `construction_queue` 미사용. |
| **P0-06** | 식민지 자립도 `S`가 외부 수입·비축 인출과 구분 안 됨 | **재현됨** | `game/politics/independence.py` 구 121행이 `1 - avg_def`만 사용해 전량 수입·비축 의존 시에도 100% 산출. |
| **P0-1** | 교역법을 슬롯 0(우주개발법)에서 읽음 | **재현됨** | `market.py`가 `country_laws[:, 0]` 참조, `loader.py`는 M2/M3 교역법을 슬롯 3에 적재. 1957 SOV/CHI 교역 차단 유발. |
| **P0-2** | AI 건설 키(`solar_array` vs `building.space_reactor`) 불일치 | **재현됨** | `c104ead` 스모크에서 1957 260주 `186->186`, 2035 156주 `286->286` (건설 0회). |
| **P0-3** | 건설 비용·기간·자재 부재 | **재현됨** | 자재 차감 및 `construction_queue` 미구현 상태였음. |
| **P0-4** | 다중 홉 엣지 미보존 교역 | **재현됨** | P0-04와 동일 원인. |
| **P0-5** | AI가 M3 미션/리스/독립 위기 미참여 | **재현됨** | `c104ead` 스모크 1957 260주 `first_*` 시도 0회, 리스 0건. |
| **P1-01 / P2-2** | 위도 배율 수식 이중화 (`1+0.003*deg` vs `1+0.4*sin²(rad)`) | **재현됨** | `missions.py`와 `leases.py`가 선형 근사식 사용, `market.py`/`loader.py`와 불일치. |
| **P1-02 / P2-4** | 팝 출생/사망 정체 및 우주 세대 미분화 | **재현됨** | `lifecycle.py` `base_birth = base_death = 0.0001`, 2035 156주 인구 `773900->773900`, `pop_generation` 미갱신. |
| **P1-03 / P2-7** | 2035 시나리오 M3 공통 기능 미연동 및 `m3_mode` 불명확 | **재현됨** | `scenario_2035.json`에 M3 정치·독립 플래그 부재, `worker.py`가 로드 후 플래그만 덮어씀. |
| **P1-04 / P1-2** | 일반 재화(0~46) 국제 교역 미구현 | **재현됨** | `market.py`와 `ai/layers.py`가 `range(47, MARKET_GOOD_COUNT)`만 순회. |
| **P1-1** | 미션이 추진제/모듈을 물리 차감하지 않음 | **재현됨** | `missions.py`가 `prop_cost`만 계산하고 현금만 소각해 시장 하한(`0.25x`) 고착 유발. |
| **P1-3** | 독립 위기 26주 초과 시 단계 미격화 | **재현됨** | `independence.py`가 표시만 하고 12주 소요/24주 일방 독립 선언 격화 부재. |
| **P1-4** | M3 신뢰도가 미션별 `base_reliability` 무시 | **재현됨** | `missions.py`가 `c_rel`만 사용해 인공위성과 달 착륙 성공률 동일. |
| **P1-5** | 1957 시나리오 우주 거점에 시대착오 팝/건물 존재 | **재현됨** | `earth_leo_hub` 등 4개 우주 거점에 팝 각 80명·가동 건물 존재. |
| **P2-1 / P2-3 / P2-5** | 리스 호스트 동의 부재, 수입관세 자기 환급, AI 교역 커맨드 중복 | **재현됨** | `leases.py` 무동의/고정 1500, `market.py` 819~821행 국고 자기 환급, `c104ead` 1957 `OpenTradeRouteCommand` 1755회 스팸. |
| **§5 정합성** | 무효 독립 해결/태그 충돌/무허가 발사장/연료 고갈 발전 | **재현됨** | 잘못된 `choice`가 위기 삭제, `Sxx`->`Xxx` 무한 루프 가능, `market_inbound_general_supply` 행 미추가, 타국 발사장 무단 지정 가능, Tier 0~2 연료 0 시 정상 공급. |

---

## 2. 문제별 수정 내용 및 판단 근거

- **법 슬롯 레이아웃 통일 (`P0-1`)**: [constants.py](file:///d:/지도%20게임/game/core/constants.py)에 `LAW_SLOT_SPACE=0`, `LAW_SLOT_LIFE_SUPPORT=1`, `LAW_SLOT_AI=2`, `LAW_SLOT_TRADE=3`, `LAW_SLOT_COLONY=4`, `LAW_SLOT_ENV=5` 상수를 정의하고 [loader.py](file:///d:/지도%20게임/game/core/loader.py), [engine.py](file:///d:/지도%20게임/game/core/engine.py), [market.py](file:///d:/지도%20게임/game/economy/market.py), [layers.py](file:///d:/지도%20게임/game/ai/layers.py) 등 전 모듈에서 상수 인덱스로 통일해 1957 SOV/CHI의 무역 차단을 해소했다.
- **지역 재화 공급 0 처리 (`P0-01`)**: `loc_sup <= 0.0`일 때 `fill_r = 0.0`, `deficitRatio = 1.0`, 대금/소비량 0이 되도록 [market.py](file:///d:/지도%20게임/game/economy/market.py)를 수정했다.
- **파산 판정 및 연료 부족 스케일링 (`P0-02`, `§5`)**: [state.py](file:///d:/지도%20게임/game/core/state.py)에 `bldg_insolvent_streak`를 추가하고, [accounting.py](file:///d:/지도%20게임/game/economy/accounting.py)에서 계획 휴업(`throttle<=1e-6`)·현금 보유 일시 적자와 현금 고갈 후 장기 지급 불능(`>=8주` 임금 50% 미달 또는 `>=12주` 운영 붕괴)을 분리했다. 파산 시 생산·고용·주문을 중단하고 Stage 7 청산 시 잔여 일반 재화를 `tick_goods_lost`에 `RegionNode.id` 직렬 순서로 반영해 물질 보존 오차 `< 1e-9`를 유지했다. 또한 [infrastructure.py](file:///d:/지도%20게임/game/economy/infrastructure.py)에서 Tier 0~2 시설(발전·방열·생명유지)의 출력을 `bldg_min_input_ratio`로 스케일링해 연료·냉각재 고갈 시 무상 공급을 차단했다.
- **건설 큐, 자재 소모 및 명령 사전 검증 (`P0-05`, `P0-2`, `P0-3`)**: [buildings.py](file:///d:/지도%20게임/game/core/buildings.py)에 정규화 함수(`canonical_building_key`)와 16종 건물 건설 비용/기간/자재/해금 기술 명세를 통합했다. [engine.py](file:///d:/지도%20게임/game/core/engine.py)의 `apply_pending_commands`는 상태 변경 전 국고·소유권·기술·환경·중복 지출을 검증하며, 실패 시 `last_command_rejections`에 사유만 남기고 상태를 보존한다. 승인된 건설은 `construction_queue`에 등록되어 예치금(`escrow_cash`)과 건설력·자재를 소비한 뒤 완료 주에 `level += 1` 처리된다.
- **동일 시장 전략 재화 순간 이동 차단 (`P0-03`)**: [market.py](file:///d:/지도%20게임/game/economy/market.py) 2~4단계에서 전략 실물 재화(47~58)를 거점별 `region_stockpile[r, sp_idx]`로만 청산해 타 지역 비축고 직접 소비를 금지했다. 일반 산업과 팝은 20% 비상 비축고 인출이 불가하며, 필수 생존 티어(`TIER_POWER`, `TIER_RADIATOR`, `TIER_LIFE_SUPPORT`)만 지역 비상 비축고를 사용할 수 있다. 타 거점 보충은 물리적 물류망(`escrow.py`)의 재주문 경로로만 수행된다.
- **다중 경유 물류 실제 운송 엔진 (`P0-04`, `P0-4`)**: [logistics.py](file:///d:/지도%20게임/game/economy/logistics.py)에 토폴로지 키 캐싱 기반 최단 경로 테이블(`build_region_path_tables`, `build_market_path_tables`, `find_market_connecting_path`)을 구축하고, [state.py](file:///d:/지도%20게임/game/core/state.py)에 `route_hop_edges`, `route_hop_count`, `escrow_path_edges`, `escrow_current_hop`, `escrow_waiting_window` SoA 배열을 추가했다. [escrow.py](file:///d:/지도%20게임/game/economy/escrow.py) 1단계는 구간별 운송 기간·발사 창 대기·구간 봉쇄 손실 정산·최대 용량 차감을 순차 수행한다.
- **위도 배율 통일 및 리스/미션 물리 소비 (`P1-01`, `P2-1`, `P2-2`, `P2-6`, `P1-1`, `P1-4`)**: `1.0 + 0.4 * sin(|lat_rad|)^2` 공식을 [constants.py](file:///d:/지도%20게임/game/core/constants.py)로 일원화해 [leases.py](file:///d:/지도%20게임/game/space/leases.py)와 [missions.py](file:///d:/지도%20게임/game/space/missions.py)까지 모두 통일했다. 리스는 호스트 동의(`evaluate_lease_consent`), 위도 이득 기반 요율 상하한, 만료 기간(`expires_week`)을 적용했고, 타국 발사장 무단 사용을 차단했다. 미션 발사 시 시대·선행 마일스톤(`can_country_launch_mission`)을 플레이어/AI 공통 검증하며 발사장 `goods.propellants`와 `goods.spacecraft_modules`를 물리 차감해 `tick_goods_consumed`에 계상했다. [scenario_2035.json](file:///d:/지도%20게임/data/scenario_2035.json) 우주 거주/차폐 모듈에 유지 수요(`spacecraft_modules 1.5`, `propellants 4.0`)와 심우주 합 위상 공백기 버퍼를 반영했다.
- **일반 재화 국제 교역 및 관세 정산 (`P1-04`, `P1-2`, `P2-3`)**: [market.py](file:///d:/지도%20게임/game/economy/market.py)가 57종 전체 시장 재화(`0..56`) 교역을 처리하며 일반 재화(0~46) 수출분은 국내 소비에서 공제한 뒤 `EscrowLedger`를 거쳐 도착 주 `market_inbound_general_supply`로 입고된다. 수입관세는 수입국 국고가 자체 부담 후 환급받던 오류를 제거하고, 국내 구매자 가산금(`p_buyer`)으로 징수·국고 귀속되도록 수정했다.
- **식민지 자립도 분리, 위기 격화 및 배열 정합성 (`P0-06`, `P1-3`, `§5`)**: [state.py](file:///d:/지도%20게임/game/core/state.py)에 `region_self_sufficiency_ema`와 `region_crisis_stage`를 추가했다. [independence.py](file:///d:/지도%20게임/game/politics/independence.py)는 실제 소비 충족률(`life_support_fulfillment`)과 현지 건물 생산량 기준 지속 가능 자립도(`self_sufficiency_s`, 필수 생존재 결핍 시 안티-마스킹 가중 + EMA α=0.25)를 분리했다. 26주 위기 방치 시 +12주 소요 격화 및 +24주 일방 독립 선언(`INDEPENDENCE_UNILATERAL_DECLARATION`)을 구현했고, 무효 선택지 거부(위기 미삭제), `release_region_as_subject`의 `market_inbound_general_supply` 행 확장 및 태그 충돌 루프 해소를 반영했다.
- **인구 동태, 세대 분화 및 고용 상한 보존 (`P1-02`, `P2-4`, `§6.3`)**: [lifecycle.py](file:///d:/지도%20게임/game/population/lifecycle.py)에 SoL·생명유지 연동 출생/사망률을 도입하고, 지구 출생 이주민의 `pop_generation=0`을 유지한 채 우주 거점 출생분(`pop_weekly_births`)만 자녀 세대(`0->1->2`, 거점당 코호트 상한 48개 병합)로 분리했으며, 4주 주기 수송·거주 여유 연동 지구->우주 이주(현금 비례 이체)를 추가했다. 또한 [qualifications.py](file:///d:/지도%20게임/game/population/qualifications.py)에서 지역 인구 감소 시 Tier 3 산업 인력을 우선 축소하고 필요시 Tier 0~2를 비례 축소해 `고용 인원 <= 지역 인구`를 매 주 엄격히 보장했다.
- **1957 정리, 2035 M3 연동 및 국가 AI 완비 (`P1-5`, `P1-03`, `P2-7`, `P0-5`, `P2-5`)**: [scenario_1957.json](file:///d:/지도%20게임/data/scenario_1957.json)의 우주 거점 팝을 0으로, 시작 우주 건물을 level 0 템플릿으로 정리했다. [scenario_2035.json](file:///d:/지도%20게임/data/scenario_2035.json)에는 `m3_politics_enabled=true`, `m3_independence_enabled=true`, `m3_space_race_enabled=false`를 설정하고 `m3_override` 인자를 [loader.py](file:///d:/지도%20게임/game/core/loader.py)/[engine.py](file:///d:/지도%20게임/game/core/engine.py)/[worker.py](file:///d:/지도%20게임/game/ui/worker.py)에 일관 연결했다. [snapshot.py](file:///d:/지도%20게임/game/core/snapshot.py), [layers.py](file:///d:/지도%20게임/game/ai/layers.py), [controller.py](file:///d:/지도%20게임/game/ai/controller.py)는 교역 루트 중복 발행 제거, 일반+전략 재화 다중 홉 탐색, 선행 마일스톤 준수 M3 `first_*` 발사, 적도 리스 협상, 독립 위기 해소를 수행한다.

---

## 3. 변경 파일 및 주요 함수

- **신규 파일**
  - [game/core/buildings.py](file:///d:/지도%20게임/game/core/buildings.py): `canonical_building_key`, `candidate_building_keys`, `get_construction_spec`, `BUILDING_CONSTRUCTION_SPECS`
  - [tools/run_headless.py](file:///d:/지도%20게임/tools/run_headless.py): `run_headless`, `_check_smoke_assertions`, CLI `--assert`
  - [tests/test_m3_ui.py](file:///d:/지도%20게임/tests/test_m3_ui.py): `test_m3_main_window_1957_and_2035_ui` (PySide6/Qt 분리)
  - [tests/test_m35_regressions.py](file:///d:/지도%20게임/tests/test_m35_regressions.py): M3.5 P0/P1/P2/§5 회귀 테스트 12종
  - [tests/test_smoke_scenarios.py](file:///d:/지도%20게임/tests/test_smoke_scenarios.py): 1957/2035 스모크·병렬 AI·저장/불러오기·1,000주 장기 검증 6종
  - [.github/workflows/ci.yml](file:///d:/지도%20게임/.github/workflows/ci.yml): `headless-tests`, `ui-tests`, `windows-packaging` 3개 CI 잡
- **수정 파일**
  - 코어/상태: [constants.py](file:///d:/지도%20게임/game/core/constants.py), [state.py](file:///d:/지도%20게임/game/core/state.py), [snapshot.py](file:///d:/지도%20게임/game/core/snapshot.py), [loader.py](file:///d:/지도%20게임/game/core/loader.py), [engine.py](file:///d:/지도%20게임/game/core/engine.py) (`apply_pending_commands`, `_advance_construction_queue`, `SimulationCore.load_scenario`)
  - 경제/물류: [market.py](file:///d:/지도%20게임/game/economy/market.py), [escrow.py](file:///d:/지도%20게임/game/economy/escrow.py), [logistics.py](file:///d:/지도%20게임/game/economy/logistics.py), [accounting.py](file:///d:/지도%20게임/game/economy/accounting.py), [infrastructure.py](file:///d:/지도%20게임/game/economy/infrastructure.py), [orders.py](file:///d:/지도%20게임/game/economy/orders.py), [production.py](file:///d:/지도%20게임/game/economy/production.py)
  - 인구/정치/우주: [lifecycle.py](file:///d:/지도%20게임/game/population/lifecycle.py), [qualifications.py](file:///d:/지도%20게임/game/population/qualifications.py), [independence.py](file:///d:/지도%20게임/game/politics/independence.py), [interest_groups.py](file:///d:/지도%20게임/game/politics/interest_groups.py), [leases.py](file:///d:/지도%20게임/game/space/leases.py), [missions.py](file:///d:/지도%20게임/game/space/missions.py), [tech.py](file:///d:/지도%20게임/game/space/tech.py)
  - AI/UI/데이터/설정: [controller.py](file:///d:/지도%20게임/game/ai/controller.py), [layers.py](file:///d:/지도%20게임/game/ai/layers.py), [profiles.py](file:///d:/지도%20게임/game/ai/profiles.py), [country_select.py](file:///d:/지도%20게임/game/ui/country_select.py), [worker.py](file:///d:/지도%20게임/game/ui/worker.py), [m1_scenario.json](file:///d:/지도%20게임/data/m1_scenario.json), [scenario_1957.json](file:///d:/지도%20게임/data/scenario_1957.json), [scenario_2035.json](file:///d:/지도%20게임/data/scenario_2035.json), [pyproject.toml](file:///d:/지도%20게임/pyproject.toml)
  - 기존 테스트 조정: [test_ai_m2.py](file:///d:/지도%20게임/tests/test_ai_m2.py), [test_economy_kernels.py](file:///d:/지도%20게임/tests/test_economy_kernels.py), [test_m2_playable.py](file:///d:/지도%20게임/tests/test_m2_playable.py), [test_m3_integration.py](file:///d:/지도%20게임/tests/test_m3_integration.py)

---

## 4. 아키텍처·스키마 변경 및 수정한 기존 테스트

- **SoA 스키마 확장 (`SimState`)**: `bldg_insolvent_streak`, `region_self_sufficiency_ema`, `region_crisis_stage`, `pop_weekly_births`, `market_inbound_general_supply`, `route_hop_edges`, `route_hop_count`, `route_origin_region`, `route_dest_region`, `escrow_path_edges`, `escrow_path_len`, `escrow_current_hop`, `escrow_waiting_window`를 추가해 `persistence.py`(동적 `fields(SimState)` 직렬화) 및 `compute_state_hash()`에 통합했다.
- **기존 테스트 수정 내역 및 사유 (검증 완화 없음)**:
  1. [test_m3_integration.py](file:///d:/지도%20게임/tests/test_m3_integration.py) + [test_m3_ui.py](file:///d:/지도%20게임/tests/test_m3_ui.py): 최상단 `PySide6`/`MainWindow` import를 `test_m3_ui.py`(`pytest.importorskip("PySide6")`)로 분리; `build_state_diff(core)` 인자 불일치 수정; Baikonur(45.9°) 위도 배율 기대값을 통일 수식(`1+0.4*sin²(rad)`) 기준 `1.2063`으로 갱신 (`P2-2`).
  2. [test_economy_kernels.py](file:///d:/지도%20게임/tests/test_economy_kernels.py): `country_laws` 교역법 인덱스를 `LAW_SLOT_TRADE`(3)로 갱신 (`P0-1`), 수입관세 대금 지불은 구매자 측 가산금징수 방식에 맞춰 검증 (`P2-3`).
  3. [test_ai_m2.py](file:///d:/지도%20게임/tests/test_ai_m2.py): synthetic LEO 비축고에 `goods.grain`/`goods.packaged_food` 설정 추가(동일 시장 전략 재화 격리 `P0-03` 반영) 및 `LAW_SLOT_TRADE` 적용 (`P0-1`).
  4. [test_m2_playable.py](file:///d:/지도%20게임/tests/test_m2_playable.py): `test_m2_statediff_and_ui_worker_offscreen`는 M2 4-IG 계약 검증 목적이므로 `enable_m3=False` 명시 (`P1-03`/`P2-7`, M3 7-IG는 `test_m3_integration.py`에서 계속 검증).

---

## 5. 신규 회귀 테스트 및 전체 테스트 결과

- **`tests/test_m35_regressions.py` (12종 전체 통과)**:
  `test_p0_01_local_good_zero_partial_excess_and_zero_demand`, `test_p0_02_bankruptcy_criteria_and_post_bankruptcy_halt`, `test_p0_03_same_market_strategic_good_cannot_teleport`, `test_p0_04_multihop_chain_bottleneck_window_blockade_and_saveload`, `test_p0_05_command_validation_and_construction_queue`, `test_p0_06_colony_self_sufficiency_crisis_escalation_and_validation`, `test_p1_01_unified_latitude_and_lease_authorization`, `test_p1_02_real_birth_generations_and_residency_preservation`, `test_p1_03_p1_5_p2_7_scenario_separation_and_1957_cleanup`, `test_p1_04_p2_3_general_good_trade_and_tariff_effect`, `test_p0_2_p0_5_p2_5_p1_1_p1_4_and_starved_power_plant`, `test_p0_1_law_slot_separation_and_1957_free_trade`
- **`tests/test_smoke_scenarios.py` (6종 전체 통과)**:
  `test_smoke_1957_260w_all_ai_and_determinism`, `test_smoke_2035_156w_all_ai_and_determinism`, `test_parallel_ai_and_mid_campaign_saveload_determinism`, `test_endurance_1000w_m1`, `test_endurance_1000w_2035`, `test_endurance_1000w_1957`
- **최종 전체 pytest 집계 (`.venv/Scripts/pytest.exe -v -s tests/`, task-1543 기준)**:
  - **통과 (Passed): 64 / 64**
  - **실패 (Failed): 0**
  - **건너뜀 (Skipped): 0**
  - **미실행 (Not run): 0** (단, Windows 설치 패키지 `setup.exe` 생성 및 Inno Setup 실행은 별도 §8 참조)

---

## 6. 수정 전·후 스모크 테스트 비교표 (`tools/run_headless.py --assert`)

| 지표 | 1957 (260주) 수정 전 (`c104ead`) | 1957 (260주) 수정 후 | 2035 (156주) 수정 전 (`c104ead`) | 2035 (156주) 수정 후 |
|---|---|---|---|---|
| 건물 레벨 합 | `186 -> 186` (완료 0) | `174 -> 562` (완료 388, 파산 0) | `286 -> 286` (완료 0) | `286 -> 618` (완료 332, 파산 0) |
| M3 `first_*` 마일스톤 | 0개 | **5 / 5 달성** | N/A (공통 M3: 4종) | 4종 달성 |
| 선행 조건 위반 | 0 | **0** | 0 | **0** |
| 활성 교역 루트 / 재화 종수 | 1 / 1종 (`water_ice`) | **98 / 11종** | 6 / 2종 | **127 / 15종** |
| `OpenTradeRouteCommand` 발행 | 1,755 (중복 스팸) | **333** (-81%) | 1,133 (중복 스팸) | **260** (-77%) |
| 활성 적도 리스 | 0건 | **3건** | 0건 | **1건** |
| 하한(`0.25x`) 고착 핵심 재화 | 전 시장 5~7종 | 5~6종 (미션 소모 본격화) | 전 6개 시장 반도체·추진제·모듈·우라늄 고착 | Market 0/1: 2종, Market 2/4/5: 3~4종으로 감소 |
| 인구 변화 (USA 기준) | `773,900` 정체 | `765,000 -> 819,799` | `773,900 -> 773,900` 정체 | `773,900 -> 806,660` |
| 평균 주간 틱 (ms) | `2.673 ms` | `4.922 ms` (`p95=4.973 ms`) | `3.300 ms` | `8.825 ms` (`p95=8.482 ms`) |
| 스모크 Gate (`--assert`) | 실패 (미구현) | **ALL SMOKE ASSERTIONS PASSED** | 실패 (미구현) | **ALL SMOKE ASSERTIONS PASSED** |

- **국고 추이 설명 (단조 증가 여부)**:
  - 1957(260주): 초기 기반 시설 가동 및 교역 흑자 덕에 6개국 모두 국고가 증가했다(`USA 0.75M->17.20M`, `SOV 0.72M->4.90M`, `EUR 0.56M->1.90M`, `CHI 0.48M->24.23M`, `BRZ 0.32M->4.43M`, `IDN 0.29M->0.40M`). 1957 시나리오에서는 대규모 건설 완료(`388건`)와 발사(`113회`) 지출을 세수·관세·무역 배당이 상회했다. 향후 장기 밸런싱 시 유지보수·행정비 싱크 조정을 고려할 수 있다.
  - 2035(156주): `CHI(1.10M->41.42M)`·`USA(1.20M->10.41M)` 등 수출 강대국은 흑자 누적, `BRZ(0.45M->0.75k)`·`IDN(0.38M->42.2k)`은 적극적 건설·수입·발사 지출로 국고가 크게 감소해 일방적 단조 증가 없이 자원 배분 차별화가 발생했다.

---

## 7. 1,000주 장기 시뮬레이션·보존·성능·결정론 검증

| 시나리오 (1,000주, `seed=1000`) | 평균 틱 (ms) | P95 (ms) | 건물 레벨 / 파산 | 최종 총인구 / 팝그룹 수 | 최대 물질 오차 | 최대 화폐 오차 | 메모리 RSS 변화 |
|---|---|---|---|---|---|---|---|
| **M1 3거점** (`m1_scenario.json`) | **0.484 ms** | 0.709 ms | 78 / 2 | 6,376,842 / 14 | `3.49e-10` | `1.49e-07` | `202.6 -> 202.7 MB` (+0.1 MB) |
| **2035 AI 전체** (`scenario_2035.json`) | **7.388 ms** | 11.030 ms | 1,416 / 30 | 5,886,573 / 124 | `9.31e-10` | `1.49e-07` | `202.7 -> 203.3 MB` (+0.6 MB) |
| **1957 AI 전체** (`scenario_1957.json`) | **3.830 ms** | 5.786 ms | 1,053 / 31 | 5,877,838 / 36 | `4.66e-10` | `1.19e-07` | `203.3 -> 203.3 MB` (+0.0 MB) |

- **전 항목 0건 위반**: NaN/Inf, 음수 재고·인구, 용량 초과, 고용 인원 > 지역 인구, 팝 그룹 폭발(`<= 48 * n_regions`) 모두 전 틱 0건.
- **M1 / AI 단독 벤치마크**:
  - M1 Numba 워밍업 후 평균 주간 틱(`test_determinism_and_benchmark`): **0.472 ms** (목표 `< 10 ms` 충족, 수정 전 대비 사실상 동등한 sub-ms 수준 유지).
  - M2 5개 AI 국가 스태거링 오버헤드(`test_ai_tick_overhead`): **mean = 1.490 ms, peak = 2.280 ms** (목표 `< 2.0 ms`, peak `< 8.0 ms` 충족).
- **저장·불러오기 및 결정론**:
  - 1957(260주) 및 2035(156주) 동일 시드 2회 실행 SHA-256 100% 일치.
  - `evaluate_all_ai_countries(..., max_workers=2)` 병렬 실행과 `max_workers=1` 순차 실행의 커맨드 해시 및 최종 상태 해시 100% 일치.
  - 건설 큐 + 다중 경유 화물 + 적도 리스 + 분리 독립국(7번째 국가) 활성 상태에서 저장 후 재개하여 16주 추가 실행 시 연속 실행과 해시 100% 일치.

---

## 8. Windows 패키징 검증 현황

- **검증 완료 항목**:
  - [build/m1_app.py](file:///d:/지도%20게임/build/m1_app.py), [build/m2_app.py](file:///d:/지도%20게임/build/m2_app.py), [build/numba_cache.py](file:///d:/지도%20게임/build/numba_cache.py) `py_compile` 통과.
  - `tests/test_build_m1_app.py` (Numba JIT 캐시 워밍업 + M1 헤드리스 100주 검증 앱 엔트리포인트 + `build_windows.ps1`/`installer.iss` 존재 검증) 및 `test_m2_packaging_artifacts` 통과.
- **미검증 항목 (로컬 환경 도구 미설치)**:
  - `pyinstaller.EXE`는 로컬 경로(`C:\Users\oswtv\AppData\Local\Programs\Python\Python312\Scripts\pyinstaller.EXE`)에 존재하나, **`nuitka`** 및 Inno Setup 컴파일러(**`ISCC.exe`**)가 현재 환경에 설치되어 있지 않아 실제 `SolarisM1.exe` / `SolarisM2.exe` / `setup.exe` 단독 바이너리 생성 및 설치 실행은 본 세션에서 수행하지 못함.
  - **추가 검증 방법**: Inno Setup 6 및 Nuitka(또는 PyInstaller 실행 권한 환경)를 갖춘 Windows 머신 또는 CI `windows-latest`에서 `.\build\build_windows.ps1 -Tool pyinstaller -Target m2` 실행 후 생성된 `dist\SolarisM2_Setup.exe` 설치·실행을 직접 확인해야 함.

---

## 9. `TODO(balance)` 임시 수치 목록

| 위치 | 항목 | 현재 임시 수치 | 비고 |
|---|---|---|---|
| [game/core/buildings.py](file:///d:/지도%20게임/game/core/buildings.py) | `BUILDING_CONSTRUCTION_SPECS` | 16종 건물의 `cash_cost`, `required_points`, `min_weeks`, 자재 묶음 | P0 명세에 건물별 정량 테이블 미기재분 임시 설정 |
| [game/space/missions.py](file:///d:/지도%20게임/game/space/missions.py) | `MissionDefinition.base_modules` | 기본 2.0 (미션별 1.0~10.0) | 발사 시 `spacecraft_modules` 실물 소모량 |
| [game/space/leases.py](file:///d:/지도%20게임/game/space/leases.py) | `MIN_LEASE_FEE` / `MAX_LEASE_FEE` | `400.0` / `15000.0` | 위도 이득 연동 주간 리스료 상하한 |
| [game/politics/independence.py](file:///d:/지도%20게임/game/politics/independence.py) | `_SELF_SUFF_EMA_ALPHA` 및 자립도 가중치 | `EMA alpha=0.25`, `0.65*유틸 + 0.30*원료 + 0.05*식량` | 급격한 정치 변동 완화 및 수입 의존도 분리 가중치 |
| [game/population/lifecycle.py](file:///d:/지도%20게임/game/population/lifecycle.py) | SoL 연동 주간 출생·사망률 계수 | 출생 `0.00018~0.00055`, 사망 `0.00008~0.00032` | 1,000주 장기 성장률 밸런스 튜닝 대상 |
| [data/scenario_2035.json](file:///d:/지도%20게임/data/scenario_2035.json) | 우주 유지 수요 & 심우주 합 위상 버퍼 | `space_hab_module` 모듈 `1.5`, `radiation_shield_dome` 추진제 `4.0`, 심우주 초기 비축 | 67~112주 발사 창 공백기 생존용 임시 수치 |

---

## 10. M4 착수 가능 여부 판단

- **판단: 착수 가능 (단, Windows `setup.exe` 최종 바이너리 빌드는 CI/로컬 Inno Setup 환경에서 별도 마감 실행 권장)**
- **근거**: P0 6종 및 M3 감사 P0~P2 결함이 모두 코드 수준에서 제거되었고, 회귀 12종·스모크 6종 포함 **전체 64개 테스트가 0건 실패/건너뜀으로 통과**했다. 1,000주 장기 실행 3종에서 물질·화폐 보존 오차(`<= 9.31e-10` / `<= 1.49e-07`), NaN/Inf 0건, 고용 상한 준수, 결정론 및 병렬 AI 일관성, M1 sub-ms(`0.472 ms`) 및 2035 스모크 `< 10 ms`(`8.825 ms`) 성능이 모두 실측 확인되어 M4 신규 기능 개발의 안정적 기반이 확보되었다.
