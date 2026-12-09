# EarthtoSpace — M3.6 시뮬레이션 정상화 및 최종 안정화 완료 보고서

- **기준 커밋:** `55a1752307f09a7c8ff2c7b5e8f575521f30fca6`
- **최종 안정화 커밋 체인 (Stage B~G):** `a699424` → `412c049` → `e61ea89` → `c5c6fdd` → `74eb97b` → `3c17602` (GitHub Actions `main` 통과 확인)
- **실행 환경:** Windows 11, Python 3.12.9 (`.venv`), NumPy, Numba (JIT 활성), PySide6, ModernGL

---

## 1. 기준 상태(`55a1752`) 발견 문제 재현 여부

| ID | 결함 / 검증 항목 | 재현 여부 | 기준 커밋(`55a1752`) 및 Stage A~F 관측 근거 |
|---|---|---|---|
| **P0-01** | 2035 우주 거점 장기 인구 붕괴 및 `water_ice` 고갈 | **재현됨** | 2035 400주 무AI 실행 시 우주 인구 `13,850 -> 0 (0/8 생존)`, 전체 AI 시 `13,850 -> 588 (1/8 생존)`, `asteroid_psyche` w=57 고갈 후 `1,908.4` 화물이 운송 중 적체됨. 또한 1,000주 장기 검증에서 지구 `earth_power_plant` 현금 고갈(w=745 `cash=10.3`)→정전→`alloys` 중단으로 6개 거점이 2차 소멸하는 루프가 추가 확인됨. |
| **P0-02** | AI가 투입재 부족 거점에 생명유지 시설을 계속 증축 | **재현됨** | `water_ice` 결핍 상태에서 투입재 vs 용량 병목을 구분하지 않고 `life_support_plant` 증축을 반복하고 무인 거점에도 증축을 시도함. |
| **P0-03** | 1957 우주 경쟁이 2년(104주) 내 조기 종료 | **재현됨** | `seed=1000`에서 `first_satellite`(w=5)→`first_lunar_landing`(w=82)으로 82주 만에 5대 마일스톤 종료. 반복 위성 발사 경험만으로 달 착륙 신뢰도가 `0.83+`까지 상승. |
| **P0-04** | 타국의 글로벌 마일스톤으로 후속 미션 해금 | **재현됨** | `can_country_launch_mission`이 `global_milestones`를 참조해 IDN이 자국 위성 발사 전에 유인 궤도 비행 달성 (`country_prereq_violations=10`). |
| **P0-05** | AI 스태거링·순서에 따른 경쟁 편향 (`country_id` 순서) | **재현됨** | 1957 스모크 및 동일 조건 2개국 경쟁 8시드 테스트에서 `(week+cid)%12` 및 `cid` 정렬로 `cid=0`(ALPHA/USA) 또는 특정 오프셋 국가에 편향 발생 (`ties=0, solo0=5`). |
| **P0-06** | 건설 자재의 실제 시장 소비·정산 누락 | **재현됨** | `_advance_construction_queue`가 Stage 4 시장 배분 없이 `market_sell_orders` 임시 복사본을 읽고, 완료 시 `escrow_cash` 전액을 `bldg_cash_reserve`로 단순 이전함. |
| **P0-07** | 다중 경유 화물 최초 발송 시 후속 구간 용량 중복 차감 | **재현됨** | `market.py` 755·1076행 부근이 첫 주 발송 시 `0..hlen-1` 모든 경유 엣지의 `edge_capacity_used`를 일괄 차감함. |
| **P1-01** | 국가 건설력(`country_construction_capacity`) 100 고정 | **재현됨** | `construction_sector` 증축/조업 중단(`throttle=0`)과 무관하게 100.0으로 고정. |
| **P1-02** | AI 반복 무효 교역/파산 건설 명령 스팸 | **재현됨** | 기준 2035 400주 실행 시 `NO_FREE_ROUTE_SLOT: 738`, `BUILDING_BANKRUPT: 125`, `INVALID_ROUTE_ID: 74`, `UNAUTHORIZED_TRADE_ROUTE: 39` 거부 다량 발생. |
| **P1-03** | 교역법(`LAW_SLOT_TRADE`) 정치 UI/StateDiff 미노출 | **재현됨** | `laws.py` 및 `state_diff.py`의 `law_groups`에 `trade_law` 그룹이 누락되어 `resolve_law_option("law.trade_protectionism")`이 `None` 반환. |
| **P1-04** | 독립 위기 시스템 정상 발동 및 해제 검증 | **검증됨** | M3 활성화·장기 착취·세대 정체성 조건에서 `QUAD_CRISIS`→26주 위기 개시→AI 대응 및 배열·회계 보존 확인. |
| **P1-05** | 국고 집중 및 민간 구매력 고갈 점검 | **재현·개선됨** | `country_investment_pool` 미사용(2.65M 적체) 및 지구 전력망 무상 공급으로 745주경 지구 팝 현금 고갈→전력 블랙아웃 유발. |
| **V-01** | CI 의존성 설치 실패 (`project.version` PEP 440 위반) | **재현됨** | `pyproject.toml` `0.2.0-m2`로 GitHub Actions `48330845053` 3개 잡 모두 실패. |
| **V-02** | `test_m35_regressions.py` `or True` 회귀 테스트 무력화 | **재현됨** | 219행 `assert abs(...) < 1e-4 or True` 확인. |
| **V-03** | 다중 경유 정상 도착·대기·경쟁·손실·저장/복원 분리 테스트 보강 | **보강됨** | 3구간 정량 입고·발사 창 대기·경쟁·봉쇄·저장/복원·에스크로 정산 분리 검증 추가. |
| **V-04** | 스모크 도구의 지구/우주 인구 분리 및 거부 사유 추적 부재 | **보강됨** | [tools/run_headless.py](file:///d:/지도%20게임/tools/run_headless.py)에 156/260/400/1000주 체크포인트, 지구/우주 분리, 거점별 고갈 주수·출생·사망·거부 통계·선행 위반 검증 추가. |

---

## 2. 문제별 수정 내용 및 판단 근거

- **`V-01`, `V-02`, `V-04` (`a699424`, `3c17602`)**:
  - [pyproject.toml](file:///d:/지도%20게임/pyproject.toml) 버전을 PEP 440 호환 `"0.3.6"`으로 수정하고, [.github/workflows/ci.yml](file:///d:/지도%20게임/.github/workflows/ci.yml)의 `headless-tests`에 [tests/test_m36_regressions.py](file:///d:/지도%20게임/tests/test_m36_regressions.py)를 추가했다.
  - [tests/test_m35_regressions.py](file:///d:/지도%20게임/tests/test_m35_regressions.py) 219행의 `or True` 우회를 제거해 Stage 7 정산 후 실제 `total_system_money()` 보존을 검증한다.
  - [tools/run_headless.py](file:///d:/지도%20게임/tools/run_headless.py)에 지구/우주 인구 분리, 거점별 생존·사망·출생·고갈 주수, 자재 소비 합계, 명령 거부 분류, 국가별 선행 조건 위반 검출을 구현하고 `_check_smoke_assertions`에서 `country_prereq_violations == 0`, `2035` 우주 인구 생존 및 `space_colonies_extinct <= 1`을 검증하도록 강화했다.
- **`P0-07`, `V-03` (`412c049`)**:
  - [market.py](file:///d:/지도%20게임/game/economy/market.py) Stage 4 재주문/교역 발송 시 전 구간 봉쇄/용량 존재 여부를 확인하되 실제 용량 차감은 진입 구간 `edge_capacity_used[e0]` 1회만 수행하고, 후속 구간 진입 시 [escrow.py](file:///d:/지도%20게임/game/economy/escrow.py) Stage 1에서 구간별로 차감하도록 분리했다.
- **`P0-01`, `P0-02` (`412c049`, `3c17602`)**:
  - [infrastructure.py](file:///d:/지도%20게임/game/economy/infrastructure.py)에 원자로 유휴 냉시동 방열 부팅 전력을 추가하고 [orders.py](file:///d:/지도%20게임/game/economy/orders.py)에서 Tier 0~2 유틸리티 발주가 0/0 블랙아웃에 빠지지 않도록 `lvl * emp_r` 기준 발주 및 회합 공백기 안전 버퍼(`synodic` 고려)를 반영했다.
  - [market.py](file:///d:/지도%20게임/game/economy/market.py)에서 `alloys` 등 일반 재화 우선 배분 대상을 `<= TIER_LIFE_SUPPORT` 전체(방열/발전/생명유지)로 통일하고, 전략 무역 재주문/동적 교역(`(orig_r, dest_r)`) 시 생명유지·전력 연료를 우선 매칭하되 지역 소비 시설이 있는 우주 허브의 50% 안전 비축고 반출을 차단했다. 또한 Earth 산업 전력망(`TIER_POWER`)이 국고 한도 내에서 유틸리티 유지 계약을 받도록 보완해 745주 장기 블랙아웃 2차 붕괴를 해소했다.
  - [scenario_2035.json](file:///d:/지도%20게임/data/scenario_2035.json)의 `earth_power_plant` 초기 `nuclear_fuel` 투입량을 조정(3.0→2.0)해 0주차 전역 연료 적자를 해소하고 초기 임금(`earth_mine`, `earth_power_plant`, `spaceport`)의 수리적 적자 출발을 정상화했으며, [accounting.py](file:///d:/지도%20게임/game/economy/accounting.py)에서 완충 현금 25% 미만일 때만 점진적으로 임금을 하향하도록 조정했다.
  - [snapshot.py](file:///d:/지도%20게임/game/core/snapshot.py)에 `region_pop`, `bldg_is_bankrupt`, `bldg_min_input_ratio`, `in_transit_summary`를 추가하고 [layers.py](file:///d:/지도%20게임/game/ai/layers.py)의 `_diagnose_space_colony`가 `water_ice`/투입재 결핍 vs 시설 부족·전력·방열 병목을 구분하며 도착 예정 화물 ETA 기반 고갈 예측과 무인 거점 무분별 증축 차단을 수행하도록 개선했다.
- **`P0-06`, `P1-01`, `P1-05` (`e61ea89`, `3c17602`)**:
  - [engine.py](file:///d:/지도%20게임/game/core/engine.py)와 [market.py](file:///d:/지도%20게임/game/economy/market.py)를 연결해 건설 프로젝트가 Stage 3/4 시장에 실제 일반 재화(`steel`, `alloys`) 구매 주문을 제출(`cproj_*`)하고 실제 배분량(`cproj_alloc_qty`)과 지역 전략 비축고만 소비하며 공급자 매출 및 `construction_sector` 서비스 비용을 정산하도록 수정했다. 완공 시 잔여 에스크로는 국고(또는 신규/저현금 거점에 한해 15% 명시적 운영자금 지원 후 잔액)로 정산한다.
  - `_update_country_construction_capacity()`로 `building.construction_sector` 레벨·고용·효율·투입재 충족률·가동률에 비례해 `country_construction_capacity`가 동적으로 변동되도록 구현했으며, `LAW_SLOT_SPACE != 0`일 때 `country_investment_pool`이 건설비 50%를 공동 부담하도록 연동해 `P1-05` 투자 풀 사장을 해소했다.
- **`P0-03`, `P0-04`, `P0-05` (`c5c6fdd`)**:
  - [constants.py](file:///d:/지도%20게임/game/core/constants.py), [state.py](file:///d:/지도%20게임/game/core/state.py), [snapshot.py](file:///d:/지도%20게임/game/core/snapshot.py), [independence.py](file:///d:/지도%20게임/game/politics/independence.py)에 6종 분리 미션 경험(`country_mission_exp`)과 국가별 완료 기록(`country_completed_missions`, `country_milestones`)을 추가했다.
  - [missions.py](file:///d:/지도%20게임/game/space/missions.py)에서 `can_country_launch_mission`이 타국의 `global_milestones`가 아니라 자국의 `country_milestones`, `required_techs`, `min_domain_exp`를 검증하도록 분리하고, 동일 틱 공동 성공 시 동률 순위(`rank_base`) 보상과 국가 태그 기반 대칭 RNG(`_deterministic_tag_rng`)를 적용했다.
  - [controller.py](file:///d:/지도%20게임/game/ai/controller.py)와 [layers.py](file:///d:/지도%20게임/game/ai/layers.py)에서 우주 경쟁 연구/발사 판단의 `country_id` 오프셋 스태거링을 제거해 공통 주기로 평가하도록 통일했다.
- **`P1-02`, `P1-03`, `P1-04` (`74eb97b`)**:
  - [laws.py](file:///d:/지도%20게임/game/politics/laws.py)에 `LAW_SLOT_TRADE` 기반 `TRADE_LAW_GROUP`(`law.trade_isolationism`, `law.trade_mercantilism`, `law.trade_protectionism`, `law.trade_free_trade`)을 추가하고 [state_diff.py](file:///d:/지도%20게임/game/core/state_diff.py)에 노출해 Politics UI에서 직접 변경 가능하도록 연결했다.
  - [layers.py](file:///d:/지도%20게임/game/ai/layers.py)와 [controller.py](file:///d:/지도%20게임/game/ai/controller.py)에서 L2 `CloseTradeRouteCommand`를 수입국 단독 권한으로 제한하고 전역 무역 슬롯 및 동일 틱 예산을 사전 추적해 `NO_FREE_ROUTE_SLOT` / `INVALID_ROUTE_ID` / `BUILDING_BANKRUPT` 스팸을 제거했다.

---

## 3. 변경 파일 및 스키마 변경 사항

- **수정 파일:** [pyproject.toml](file:///d:/지도%20게임/pyproject.toml), [.github/workflows/ci.yml](file:///d:/지도%20게임/.github/workflows/ci.yml), [data/scenario_2035.json](file:///d:/지도%20게임/data/scenario_2035.json), [tools/run_headless.py](file:///d:/지도%20게임/tools/run_headless.py), [game/core/constants.py](file:///d:/지도%20게임/game/core/constants.py), [game/core/state.py](file:///d:/지도%20게임/game/core/state.py), [game/core/snapshot.py](file:///d:/지도%20게임/game/core/snapshot.py), [game/core/state_diff.py](file:///d:/지도%20게임/game/core/state_diff.py), [game/core/engine.py](file:///d:/지도%20게임/game/core/engine.py), [game/economy/market.py](file:///d:/지도%20게임/game/economy/market.py), [game/economy/infrastructure.py](file:///d:/지도%20게임/game/economy/infrastructure.py), [game/economy/orders.py](file:///d:/지도%20게임/game/economy/orders.py), [game/economy/accounting.py](file:///d:/지도%20게임/game/economy/accounting.py), [game/space/missions.py](file:///d:/지도%20게임/game/space/missions.py), [game/politics/laws.py](file:///d:/지도%20게임/game/politics/laws.py), [game/politics/independence.py](file:///d:/지도%20게임/game/politics/independence.py), [game/ai/controller.py](file:///d:/지도%20게임/game/ai/controller.py), [game/ai/layers.py](file:///d:/지도%20게임/game/ai/layers.py)
- **신규/수정 테스트:** [tests/test_m36_regressions.py](file:///d:/지도%20게임/tests/test_m36_regressions.py) (신규 16종), [tests/test_m35_regressions.py](file:///d:/지도%20게임/tests/test_m35_regressions.py) (`or True` 제거 + `test_p0_06` 초기 인구 반영 대기 12→10주 조정), [tests/test_m3_integration.py](file:///d:/지도%20게임/tests/test_m3_integration.py) & [tests/test_m3_ui.py](file:///d:/지도%20게임/tests/test_m3_ui.py) (`trade_law` UI 노출에 따라 `len(diff.politics.law_groups)` 기대값 `5 -> 6` 갱신)
- **`SimState` / `StateSnapshot` 스키마 추가:**
  - `country_mission_exp` `(n_countries, 6) int32`, `country_milestones: dict[str, list[str]]`, `country_completed_missions: dict[str, list[str]]` (저장/불러오기 및 `compute_state_hash`, `independence.py` 신규 국가 확장 경로 포함)
  - `StateSnapshot` 추가 읽기 전용 뷰: `region_pop`, `bldg_is_bankrupt`, `bldg_min_input_ratio`, `bldg_efficiency`, `bldg_employment_ratio`, `in_transit_summary`, `country_mission_exp`, `country_milestones`, `country_completed_missions`
  - `LawGroupEntry.group_id: str = ""` 추가 (`state_diff.py`)

---

## 4. 신규 회귀 테스트 및 전체 테스트 결과

- **신규 회귀 테스트 ([tests/test_m36_regressions.py](file:///d:/지도%20게임/tests/test_m36_regressions.py), 16종 전체 통과):**
  1. `test_v01_pyproject_pep440_version`
  2. `test_v02_money_invariant_not_bypassed_and_catches_leak`
  3. `test_v04_headless_diagnostics_separate_earth_space_and_track_rejections`
  4. `test_p0_07_multihop_capacity_charged_only_on_actual_hop_entry`
  5. `test_v03_multihop_normal_arrival_window_competition_blockade_and_saveload`
  6. `test_p0_01_2035_colony_survival_no_ai_and_ai_plus_shock`
  7. `test_p0_01_blackout_cold_start_recovery`
  8. `test_p0_02_ai_root_cause_diagnosis_forecast_and_depopulated_guard`
  9. `test_p0_06_construction_materials_actual_consumption_and_cost_settlement`
  10. `test_p1_01_construction_capacity_coupled_to_construction_sector`
  11. `test_p0_04_country_mission_prereqs_separated_from_global_milestones`
  12. `test_p0_03_1957_pacing_tech_gating_and_split_experience`
  13. `test_p0_05_ai_race_no_country_id_order_bias`
  14. `test_p1_02_ai_no_repeated_invalid_route_or_bankrupt_commands`
  15. `test_p1_03_trade_law_enactment_and_state_diff_exposure`
  16. `test_p1_04_independence_crisis_lifecycle_and_ai_resolution`
- **전체 자동 테스트 결과 (`.venv\Scripts\python.exe -m pytest -v -s`, 최종 코드 `3c17602` 기준):**
  - **통과:** `80 passed`
  - **실패:** `0 failed`
  - **Skip / 미실행:** `0 skipped` (단, 아래 Windows 네이티브 패키저 빌드 제외)

---

## 5. 1,000주 장기 · 다중 시드 시뮬레이션 및 보존 검증

| 시나리오 | 조건 | 평균 틱 시간 (p95) | 최종 건물 합 (파산) | 최종 인구 | 물질 최대 오차 | 화폐 최대 오차 | RSS 메모리 |
|---|---|---|---|---|---|---|---|
| M1 3거점 | 1,000주 무AI | `0.323 ms` (`0.549 ms`) | `78` (`3`) | `6,376,018` (`14` 그룹) | `3.49e-10` | `1.49e-07` | `209.6 -> 209.6 MB` |
| 2035 태양계 | 1,000주 All-AI (`seed=1000`) | `4.980 ms` (`5.970 ms`) | `297` (`9`) | `5,947,184` (`125` 그룹) | `9.31e-10` | `1.79e-07` | `209.6 -> 210.4 MB` |
| 1957 우주경쟁 | 1,000주 All-AI (`seed=1000`) | `2.599 ms` (`3.262 ms`) | `388` (`9`) | `5,954,460` (`36` 그룹) | `9.31e-10` | `1.19e-07` | `210.4 -> 210.6 MB` |

- **2035 우주 거점 장기 생존 (`tools/run_headless.py`, `3c17602`):**
  - 무AI 400주(`seed=1000`): 우주 거점 **`8/8` 생존**, 우주 인구 `13,850 -> 23,161`, 파산 `0`, 총 화폐 `234,544,000.00` 정확 보존 (`mean=4.476 ms`).
  - 전체 AI 다중 시드 400주(`seeds = 42, 777, 1000`): **3개 시드 모두 `8/8` 거점 생존 (`extinct=0`), 우주 인구 `20,303 ~ 20,317`, 명령 거부 `0`건 (`rej=0`)**.
  - 전체 AI 1,000주(`seed=1000`): 156주 `8/8`(`15,113`), 260주 `8/8`(`17,349`), 400주 `8/8`(`20,303`), 1,000주 **`7/8` 생존 (`27,519`)**, 총 `3,384`건 명령 100% 승인(`rej=0`). (소행성 `neo_bennu` 1곳만 극후반 1,000주 구간에서 소멸, 전체 우주 인구는 시작 대비 약 2배 성장.)
- **1957 우주 경쟁 다중 시드 (`seeds = 42, 777, 1000`, 260주 All-AI):**
  - **3개 시드 모두 `country_prereq_violations = 0`, `rej = 0`**, 마일스톤 달성 시점: `first_satellite` w=6~14, `first_crewed_orbit` w=30, `first_deep_space_probe` w=48~64, `first_orbital_station` w=54, `first_lunar_landing` w=116.

---

## 6. 성능 측정 및 패키징 · CI 검증 결과

- **성능 벤치마크 (Numba 워밍업 후):**
  - M1 100주 평균 주간 틱: **`0.328 ms`** (`test_determinism_and_benchmark`, 목표 `< 10 ms` 충족)
  - 5개 AI 국가 스태거링 주간 오버헤드: **`mean=1.778 ms`, `peak=2.644 ms`** (`test_ai_tick_overhead`, 목표 `< 2 ms` 충족)
  - 2035 / 1957 1,000주 All-AI 평균 주간 틱: **`4.980 ms` / `2.599 ms`**
- **GitHub Actions CI 검증:**
  - `a699424` (`48335681289`), `412c049` (`48339413257`), `e61ea89` (`48341039595`), `c5c6fdd` (`48342719121`), `74eb97b` (`48343843208`) 모두 `completed / success` 확인 (`headless-tests`, `ui-tests`, `windows-packaging`).
- **Windows 패키징 및 로컬 설치 미검증 항목 (환경 제약 명시):**
  - `python -m py_compile build/m1_app.py build/m2_app.py build/numba_cache.py` 및 `build.numba_cache.warmup_numba_kernels()`(`D:\지도 게임\.numba_cache`) 통과, [test_build_m1_app.py](file:///d:/지도%20게임/tests/test_build_m1_app.py) 및 `test_m2_packaging_artifacts` 통과.
  - **미검증 사항:** 현재 로컬 `.venv` 환경에 `setuptools`, `PyInstaller`, `Nuitka`, Inno Setup(`ISCC.exe`)가 설치되어 있지 않아, 로컬 `pip install --no-build-isolation --no-deps -e .` (`No module named 'setuptools'`)와 실제 `SolarisM2_Setup.exe` / 바이너리 `.exe` 생성·설치 실행은 로컬에서 직접 검증하지 못함 (`pip install -e ".[dev]"`는 GitHub Actions `48343843208`까지 3개 OS/잡에서 정상 통과 확인).

---

## 7. 잔여 과제 및 M4 착수 판단

- **잔여 백로그 (`TODO(balance)`, M4 이후 이관 가능):**
  - [scenario_1957.json](file:///d:/지도%20게임/data/scenario_1957.json)과 [scenario_2035.json](file:///d:/지도%20게임/data/scenario_2035.json)의 `16개 건물 건설 비용/기간/자재 계수`([buildings.py](file:///d:/지도%20게임/game/core/buildings.py)), `M3 5대 미션 비용/기간/신뢰도 곡선`([missions.py](file:///d:/지도%20게임/game/space/missions.py)) 및 장기 국고 배당·세수 균형(`P1-05`)은 회계 결함 없이 닫힌 루프로 동작하나 플레이테스트 기준 세부 수치 튜닝 대상이다.
  - 실제 배포 직전 단계에서는 `PySide6`/`ModernGL`/`Nuitka`/`ISCC.exe`가 설치된 릴리스 빌드 머신에서 [build_windows.ps1](file:///d:/지도%20게임/build/build_windows.ps1)로 `setup.exe` 생성·실행 최종 점검이 필요하다.
- **M4 착수 가능 여부:** **착수 가능 (조건 충족)**. M3.6의 P0·P1·V01~V04 핵심 결함 수정, 80개 전체 자동 테스트 통과, 3개 시나리오 1,000주 장기 검증, 물질·화폐 보존(`max_g_err <= 9.31e-10`, `max_m_err <= 1.79e-07`), 다중 시드 결정론 및 GitHub Actions 3개 잡 통과가 모두 실측으로 확인되었다.
