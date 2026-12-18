# M4-3A 기술 등록부 파일럿 — 자동 기록

- 등록부 오류 0, 대조표 오류 0, 효과 측정 불일치 0
- 런타임 분류: 확정 동일 0, 후보 16, 1:N 4, N:1 0, 설계만 0, 기존 전용 0
- 설계 124행 분류: 확정 동일 0, 후보 16, 1:N 8, N:1 0, 설계만 100, 기존 전용 0
- 런타임 효과: 실효 14, 선행 전용 4, 효과 없음 2

## 런타임 20종 ↔ 설계 행

| 슬롯 | 런타임 ID | 이름 | Era | 분류 | 설계 후보(임시 검토키) | 실제 효과 | 비고 |
|---|---|---|---|---|---|---|---|
| 0 | `tech.multistage_rockets` | 다단 로켓 | 4 | 1:N | 다단 로켓·궤도 역학(태양계 개방) (`review.e4.mil.01`): 이름·§8.1 최초 위성 필요 기술 일치<br>액체연료 로켓 공학(발사장·궤도 개방) (`review.e3.mil.05`): 런타임 효과 '궤도 발사 기본 해금'이 설계 Era 3 행의 궤도 개방 역할을 겸함 | 실효: mission_gate, prereq_of | 런타임 Era 4, 선행 없음. 설계는 Era 3 액체연료 로켓 공학이 따로 있어 선행·시대가 다를 수 있음 |
| 1 | `tech.solid_state_semiconductors` | 고체 반도체 | 4 | 1:N | 트랜지스터·반도체 (`review.e4.prd.01`): 이름 유사(고체 반도체)<br>유인 캡슐·ECLSS (`review.e4.mil.02`): 런타임 최초 유인 궤도 미션이 이 기술을 요구(§8.1은 유인 캡슐·ECLSS를 요구) — 역할 대리 | 실효: mission_gate, mission_reliability, advanced_pm_gate, prereq_of | 설계 효과 '반도체 파운드리 생산성 +15%'는 코드에 없음. 실제 효과는 미션 요구·신뢰도 +0.04·고급 PM 잠금 |
| 2 | `tech.commercial_fission` | 상용 핵분열 | 4 | 후보 | 상업 원자력 (`review.e4.prd.03`): 이름 유사(상용 핵분열) | 실효: mission_gate, prereq_of | 설명 '상용 원자력 발전 해금'에 해당하는 건물 잠금은 없음(모든 건물 required_tech_idx=-1). 달 착륙 미션 요구·NTP 선행으로만 작동 |
| 3 | `tech.pv_and_rtg` | 태양전지 및 RTG | 4 | 후보 | 태양광·RTG (`review.e4.prd.04`): 이름 유사 | 실효: mission_gate | 심우주·정거장·달 착륙 미션 요구로 작동 |
| 4 | `tech.rendezvous_docking` | 궤도 랑데부·도킹 | 4 | 후보 | 랑데부·도킹 (`review.e4.mil.03`): 이름 유사, §8.1 영구 정거장 필요 기술 일치 | 실효: mission_gate, reliability_on_complete, prereq_of | 완료 시 발사 신뢰도 +0.03 |
| 5 | `tech.deep_space_probes` | 심우주 탐사선 | 4 | 후보 | 달 착륙·심우주 탐사선 (`review.e4.mil.04`): §8.1 달 착륙 필요 기술 일치, 이름 부분 일치 | 실효: mission_gate, prereq_of |  |
| 6 | `tech.equatorial_launch_leases` | 적도 발사장 조차 | 4 | 후보 | 적도 발사장 조차 외교 (`review.e4.soc.02`): 이름 유사, 분야 다름(런타임 LAUNCH, 설계 사회) | 실효: launch_cost_mult | 발사비 x0.90 |
| 7 | `tech.global_reserve_currency` | 글로벌 기축 통화 | 4 | 후보 | 글로벌 금융·다국적 기업 (`review.e4.soc.03`): 주제만 유사(기축 통화 vs 글로벌 금융) — 약한 후보 | 선행 전용: prereq_of | 설명 '국채 조달 및 세수 안정 +5%'는 코드에 없음. 상업 우주 특허령의 선행으로만 작동 |
| 8 | `tech.reusable_launch_vehicles` | 재사용 발사체(RLV) | 5 | 후보 | 재사용 발사체 (RLV) (`review.e5.mil.01`): 이름 일치 | 실효: launch_cost_mult, reliability_on_complete, ai_rlv[AI], prereq_of | 런타임 발사비 x0.70·신뢰도 +0.05, 설계는 발사 비용 60% 절감·민간 우주 투자 기금 개방 — 효과 다름 |
| 9 | `tech.nuclear_thermal_propulsion` | 핵열 추진(NTP) | 5 | 후보 | 핵열 추진 (NTP / DRACO) (`review.e5.mil.02`): 이름 일치 | 실효: propulsion_tier[화면 표시], prereq_of<br>미연결 보조 계산: transfer_mult x0.60 | 추진 단계 NTP — 화면 표시 경로(물류 패널 간선 비용·'활성 추진 기술'): 기본 배율 x0.60, 주기 보정 진폭 3.00→1.80. 주간 운송비·교역 정산은 기술과 무관한 고정 계수라 정산 효과는 확인되지 않음. 런타임 설명 '델타-V 수송비 -40%'는 화면 표시에만 맞음. 궤도 이동 헬퍼 x0.60은 미연결 보조 계산(효과 아님) |
| 10 | `tech.orbital_propellant_depots` | 궤도 추진제 저장소 | 5 | 후보 | 궤도 추진제 저장소·급유망 (`review.e5.mil.03`): 이름 유사 | 실효: launch_cost_mult, prereq_of | 런타임 발사비 x0.90, 설계는 궤도 수송선 용량 +100% — 효과 다름 |
| 11 | `tech.orbital_shipyard_complexes` | 궤도 조선소 단지 | 5 | 후보 | 궤도 조선소 (무중력 건조) (`review.e5.mil.04`): 이름 유사 | 선행 전용: prereq_of | 설명 '효율 +25%'는 코드에 없음 |
| 12 | `tech.lunar_regolith_3d_printing` | 달 표토 3D 프린팅 | 5 | 후보 | 달 표토 소결 3D 프린팅 (`review.e5.prd.04`): 이름 유사 | 효과 없음: - | 설명 '기지 건설비 절감'은 코드에 없음. 보유해도 게임 동작 없음(완료 위신 +15 공통만) |
| 13 | `tech.centrifugal_artificial_gravity` | 원심 인공중력 | 5 | 1:N | 회전 인공중력 정거장 (0.67G+) (`review.e5.prd.05`): 이름 유사<br>MW급 핵전기·MPD 추진 (`review.e6.mil.01`): 런타임 추진 단계 'MPD'의 대리 조건(logistics 주석 'advanced orbital ops proxy for MPD') | 실효: propulsion_tier[화면 표시] | 설명 '장기 체류 SoL 개선'은 코드에 없음. 실제 효과는 추진 단계(MPD) 대리 — 화면 표시 경로만: 기본 배율 x0.35, 주기 보정 진폭 1.00. 정산 효과는 확인되지 않음 |
| 14 | `tech.agentic_ai_automation` | 에이전틱 AI 자동화 | 5 | 후보 | 에이전트 AI (Agentic AI) (`review.e5.prd.01`): 이름 유사 | 실효: research_mult, prereq_of | 연구 x1.15 |
| 15 | `tech.early_agi_systems` | 초기 AGI 시스템 | 5 | 후보 | 초기 AGI 및 자율 연구소 (`review.e5.prd.02`): 이름 유사 | 실효: research_mult | 연구 x1.25 |
| 16 | `tech.dt_fusion_breakthrough` | D-T 핵융합 돌파 | 5 | 1:N | 상업 핵융합 (D-T 방식) (`review.e5.prd.06`): 이름 유사<br>핵융합 토치 드라이브 및 궤도 함대 (`review.e6.mil.06`): 런타임 추진 단계 '핵융합'(화면 표시 경로) — 설계상 Era 6 토치 드라이브 역할 | 실효: propulsion_tier[화면 표시]<br>미연결 보조 계산: transfer_mult x0.65 | 설계 D-T는 지구 에너지·전력 PM, 런타임 효과는 추진 — 효과 다름. 화면 표시 경로만: 단계 이름 'D-He3 핵융합 토치', 기본 배율 x0.15, 주기 보정 진폭 0.40(9·13보다 우선). 정산 효과는 확인되지 않음. 궤도 이동 헬퍼 x0.65는 미연결 보조 계산(효과 아님) |
| 17 | `tech.commercial_space_charters` | 상업 우주 특허령 | 5 | 후보 | 상업 우주법 및 민간 채굴권 (`review.e5.soc.01`): 주제 유사(상업 우주 특허령). 법률 선택지 '초국가 기업 특허령'과 이름이 겹치니 혼동 금지 | 선행 전용: prereq_of | 설명 '민간 투자 풀 +10%'는 코드에 없음 |
| 18 | `tech.belter_labor_unions` | 소행성 노동 협약 | 5 | 후보 | 우주 노조 및 벨터 정체성 (`review.e5.soc.02`): 주제 유사 | 선행 전용: prereq_of | 설명 '벨터 급진화 완화'는 코드에 없음 |
| 19 | `tech.ai_tripartite_compact` | 노사정 AI 대타협 | 5 | 후보 | AI·자동화 노사 합의제 (`review.e5.soc.04`): 주제 유사 | 효과 없음: - | 설명 '자동화 반발 -30%'는 코드에 없음 |

## 효과 종류별 작동 경로

| 효과 | 경로 | 위치 |
|---|---|---|
| mission_gate | 실행 | 미션 시작 조건 can_country_launch_mission(required_techs) — 발사 명령 start_mission과 화면·AI가 같은 함수 사용 |
| mission_reliability | 실행 | missions.preview_launch의 기술 1 신뢰도 +0.04 — 발사 명령 start_mission이 이 값을 씀 |
| advanced_pm_gate | 실행 | engine 고급 PM 잠금(기술 1), AI layers의 같은 조건 |
| prereq_of | 실행 | tech_research_block_reason — 엔진·화면·AI 공통 연구 조건 |
| reliability_on_complete | 실행 | advance_research_week 연구 완료 시 발사 신뢰도 증가 |
| launch_cost_mult | 실행 | missions.preview_launch 발사 현금 비용 — 발사 명령 start_mission이 이 값으로 결제 |
| research_mult | 실행 | advance_research_week 주간 연구 진척 |
| ai_rlv | AI | ai/layers의 RLV 보유 판단(AI 선택만) |
| propulsion_tier | 화면 표시 | state_diff.build_state_diff → 물류 패널 간선 비용(기본 배율 × (1 + 주기 보정 진폭 × 위상))과 '활성 추진 기술' 표시 |

### 추진 단계: 화면 표시와 주간 정산 구분(소스 검사)

- 화면 표시 경로에서 추진 단계를 읽는 곳: game/core/state_diff.py:956
- 경로 헬퍼 compute_multihop_path가 읽는 곳: game/economy/logistics.py:142; 게임 경로 호출: 없음
- 주간 운송비·교역 정산의 추진 계수: game/economy/market.py:917 기본 0.05·진폭 1.0; game/economy/market.py:1046 기본 0.05·진폭 1.0; game/economy/market.py:1123 기본 0.05·진폭 1.0; game/economy/market.py:1330 기본 0.05·진폭 1.0
- 정산이 기술을 읽음: 아니요 → 정산 효과: UNCONFIRMED(확인되지 않음)

## 설계 124행

| 임시 검토키 | Era | 분야 | 표시명 | 출처 | §5.5 번호 | 분류 | 런타임 슬롯 |
|---|---|---|---|---|---|---|---|
| `review.e1.prd.01` | 1 | 산업 | 인클로저·집약농업 | §5.3 |  | 설계만 |  |
| `review.e1.prd.02` | 1 | 산업 | 수직갱 채굴 | §5.3 |  | 설계만 |  |
| `review.e1.prd.03` | 1 | 산업 | 베세머 제강 | §5.3 |  | 설계만 |  |
| `review.e1.prd.04` | 1 | 산업 | 대기압 증기기관 | §5.3 |  | 설계만 |  |
| `review.e1.prd.05` | 1 | 산업 | 철도·기관차 | §5.3 |  | 설계만 |  |
| `review.e1.prd.06` | 1 | 산업 | 통조림·기계공구 | §5.3 |  | 설계만 |  |
| `review.e1.mil.01` | 1 | 우주·군사 | 상비군·전열보병 | §5.3 |  | 설계만 |  |
| `review.e1.mil.02` | 1 | 우주·군사 | 후장식 포병 | §5.3 |  | 설계만 |  |
| `review.e1.mil.03` | 1 | 우주·군사 | 건선거·증기선 | §5.3 |  | 설계만 |  |
| `review.e1.mil.04` | 1 | 우주·군사 | 강선·뇌관 | §5.3 |  | 설계만 |  |
| `review.e1.mil.05` | 1 | 우주·군사 | 참모본부 | §5.3 |  | 설계만 |  |
| `review.e1.mil.06` | 1 | 우주·군사 | 군수 보급 | §5.3 |  | 설계만 |  |
| `review.e1.soc.01` | 1 | 사회 | 합리주의·대학 | §5.3 |  | 설계만 |  |
| `review.e1.soc.02` | 1 | 사회 | 관료제·중앙집권 | §5.3 |  | 설계만 |  |
| `review.e1.soc.03` | 1 | 사회 | 주식거래소·은행 | §5.3 |  | 설계만 |  |
| `review.e1.soc.04` | 1 | 사회 | 민주주의·평등주의 | §5.3 |  | 설계만 |  |
| `review.e1.soc.05` | 1 | 사회 | 식민지화 | §5.3 |  | 설계만 |  |
| `review.e1.soc.06` | 1 | 사회 | 전신망 | §5.3 |  | 설계만 |  |
| `review.e2.prd.01` | 2 | 산업 | 평로 제강·철근콘크리트 | §5.3 |  | 설계만 |  |
| `review.e2.prd.02` | 2 | 산업 | 다이너마이트 | §5.3 |  | 설계만 |  |
| `review.e2.prd.03` | 2 | 산업 | 발전·교류송전 | §5.3 |  | 설계만 |  |
| `review.e2.prd.04` | 2 | 산업 | 유정(펌프잭) | §5.3 |  | 설계만 |  |
| `review.e2.prd.05` | 2 | 산업 | 내연기관 | §5.3 |  | 설계만 |  |
| `review.e2.prd.06` | 2 | 산업 | 컨베이어·질소고정 | §5.3 |  | 설계만 |  |
| `review.e2.mil.01` | 2 | 우주·군사 | 철갑선·어뢰 | §5.3 |  | 설계만 |  |
| `review.e2.mil.02` | 2 | 우주·군사 | 연발총·기관총 | §5.3 |  | 설계만 |  |
| `review.e2.mil.03` | 2 | 우주·군사 | 전신 지휘 | §5.3 |  | 설계만 |  |
| `review.e2.mil.04` | 2 | 우주·군사 | 참호전·잠수함 | §5.3 |  | 설계만 |  |
| `review.e2.mil.05` | 2 | 우주·군사 | 드레드노트 | §5.3 |  | 설계만 |  |
| `review.e2.mil.06` | 2 | 우주·군사 | 군용 항공 기초 | §5.3 |  | 설계만 |  |
| `review.e2.soc.01` | 2 | 사회 | 중앙은행·주식회사 | §5.3 |  | 설계만 |  |
| `review.e2.soc.02` | 2 | 사회 | 민족주의·범민족주의 | §5.3 |  | 설계만 |  |
| `review.e2.soc.03` | 2 | 사회 | 노동운동·사회주의 | §5.3 |  | 설계만 |  |
| `review.e2.soc.04` | 2 | 사회 | 퀴닌·근대의학 | §5.3 |  | 설계만 |  |
| `review.e2.soc.05` | 2 | 사회 | 철골 건물 | §5.3 |  | 설계만 |  |
| `review.e2.soc.06` | 2 | 사회 | 다자 동맹 | §5.3 |  | 설계만 |  |
| `review.e3.prd.01` | 3 | 산업 | 홀-에루 알루미늄 제련 | §5.3 |  | 설계만 |  |
| `review.e3.prd.02` | 3 | 산업 | 석유화학·플라스틱 | §5.3 |  | 설계만 |  |
| `review.e3.prd.03` | 3 | 산업 | 자동차 대량생산 | §5.3 |  | 설계만 |  |
| `review.e3.prd.04` | 3 | 산업 | 진공관·초기 전자 | §5.3 |  | 설계만 |  |
| `review.e3.prd.05` | 3 | 산업 | 항생제·정밀제약 | §5.3 |  | 설계만 |  |
| `review.e3.prd.06` | 3 | 산업 | 아크 용접 | §5.3 |  | 설계만 |  |
| `review.e3.mil.01` | 3 | 우주·군사 | 동력 항공기 | §5.3 |  | 설계만 |  |
| `review.e3.mil.02` | 3 | 우주·군사 | 제트 추진 | §5.3 |  | 설계만 |  |
| `review.e3.mil.03` | 3 | 우주·군사 | 기갑·전술 | §5.3 |  | 설계만 |  |
| `review.e3.mil.04` | 3 | 우주·군사 | 레이더·원격 유도 | §5.3 |  | 설계만 |  |
| `review.e3.mil.05` | 3 | 우주·군사 | 액체연료 로켓 공학(발사장·궤도 개방) | §5.3 |  | 1:N | 0 |
| `review.e3.mil.06` | 3 | 우주·군사 | 핵분열 기초 | §5.3 |  | 설계만 |  |
| `review.e3.mil.07` | 3 | 우주·군사 | 해군 항공·상륙 교리 | §5.3 | 1 | 설계만 |  |
| `review.e3.mil.08` | 3 | 우주·군사 | 통합 방공·대전차 체계 | §5.3 | 2 | 설계만 |  |
| `review.e3.soc.01` | 3 | 사회 | 국가 R&D·우주국 | §5.3 |  | 설계만 |  |
| `review.e3.soc.02` | 3 | 사회 | 대중매체·라디오 | §5.3 |  | 설계만 |  |
| `review.e3.soc.03` | 3 | 사회 | 복지국가 | §5.3 |  | 설계만 |  |
| `review.e3.soc.04` | 3 | 사회 | 중앙계획·거시경제 | §5.3 |  | 설계만 |  |
| `review.e3.soc.05` | 3 | 사회 | 국제 기구 | §5.3 |  | 설계만 |  |
| `review.e3.soc.06` | 3 | 사회 | 대중 고등교육 | §5.3 |  | 설계만 |  |
| `review.e4.prd.01` | 4 | 산업 | 트랜지스터·반도체 | §5.3 |  | 1:N | 1 |
| `review.e4.prd.02` | 4 | 산업 | 티타늄·내열복합재 | §5.3 |  | 설계만 |  |
| `review.e4.prd.03` | 4 | 산업 | 상업 원자력 | §5.3 |  | 후보 | 2 |
| `review.e4.prd.04` | 4 | 산업 | 태양광·RTG | §5.3 |  | 후보 | 3 |
| `review.e4.prd.05` | 4 | 산업 | 디지털 통신·데이터센터 | §5.3 |  | 설계만 |  |
| `review.e4.prd.06` | 4 | 산업 | 고속철도 | §5.3 |  | 설계만 |  |
| `review.e4.mil.01` | 4 | 우주·군사 | 다단 로켓·궤도 역학(태양계 개방) | §5.3 |  | 1:N | 0 |
| `review.e4.mil.02` | 4 | 우주·군사 | 유인 캡슐·ECLSS | §5.3 |  | 1:N | 1 |
| `review.e4.mil.03` | 4 | 우주·군사 | 랑데부·도킹 | §5.3 |  | 후보 | 4 |
| `review.e4.mil.04` | 4 | 우주·군사 | 달 착륙·심우주 탐사선 | §5.3 |  | 후보 | 5 |
| `review.e4.mil.05` | 4 | 우주·군사 | 통신·정찰 위성망 | §5.3 |  | 설계만 |  |
| `review.e4.mil.06` | 4 | 우주·군사 | 궤도 조기경보 | §5.3 |  | 설계만 |  |
| `review.e4.mil.07` | 4 | 우주·군사 | 복합장갑·주력전차 | §5.3 | 3 | 설계만 |  |
| `review.e4.mil.08` | 4 | 우주·군사 | 정밀유도·미사일 체계 | §5.3 | 4 | 설계만 |  |
| `review.e4.mil.09` | 4 | 우주·군사 | 원자력 해군 추진 | §5.3 | 5 | 설계만 |  |
| `review.e4.mil.10` | 4 | 우주·군사 | 초음속·다목적 항공기 | §5.3 | 6 | 설계만 |  |
| `review.e4.mil.11` | 4 | 우주·군사 | 회전익·수직이착륙 | §5.3 | 7 | 설계만 |  |
| `review.e4.mil.12` | 4 | 우주·군사 | 조기경보·전자전 | §5.3 | 8 | 설계만 |  |
| `review.e4.soc.01` | 4 | 사회 | 외기권 우주 조약 | §5.3 |  | 설계만 |  |
| `review.e4.soc.02` | 4 | 사회 | 적도 발사장 조차 외교 | §5.3 |  | 후보 | 6 |
| `review.e4.soc.03` | 4 | 사회 | 글로벌 금융·다국적 기업 | §5.3 |  | 후보 | 7 |
| `review.e4.soc.04` | 4 | 사회 | 환경 보호(생태주의자) | §5.3 |  | 설계만 |  |
| `review.e4.soc.05` | 4 | 사회 | 인터넷·정보화 | §5.3 |  | 설계만 |  |
| `review.e4.soc.06` | 4 | 사회 | 지식재산권·안보 기밀 | §5.3 |  | 설계만 |  |
| `review.e5.prd.01` | 5 | 산업 | 에이전트 AI (Agentic AI) | §5.4 |  | 후보 | 14 |
| `review.e5.prd.02` | 5 | 산업 | 초기 AGI 및 자율 연구소 | §5.4 |  | 후보 | 15 |
| `review.e5.prd.03` | 5 | 산업 | 오류 내성 양자컴퓨팅 (FTQC) | §5.4 |  | 설계만 |  |
| `review.e5.prd.04` | 5 | 산업 | 달 표토 소결 3D 프린팅 | §5.4 |  | 후보 | 12 |
| `review.e5.prd.05` | 5 | 산업 | 회전 인공중력 정거장 (0.67G+) | §5.4 |  | 1:N | 13 |
| `review.e5.prd.06` | 5 | 산업 | 상업 핵융합 (D-T 방식) | §5.4 |  | 1:N | 16 |
| `review.e5.mil.01` | 5 | 우주·군사 | 재사용 발사체 (RLV) | §5.4 |  | 후보 | 8 |
| `review.e5.mil.02` | 5 | 우주·군사 | 핵열 추진 (NTP / DRACO) | §5.4 |  | 후보 | 9 |
| `review.e5.mil.03` | 5 | 우주·군사 | 궤도 추진제 저장소·급유망 | §5.4 |  | 후보 | 10 |
| `review.e5.mil.04` | 5 | 우주·군사 | 궤도 조선소 (무중력 건조) | §5.4 |  | 후보 | 11 |
| `review.e5.mil.05` | 5 | 우주·군사 | 우주 태양광 발전 (SBSP) | §5.4 |  | 설계만 |  |
| `review.e5.mil.06` | 5 | 우주·군사 | 궤도 방위망 및 우주군 독트린 | §5.4 |  | 설계만 |  |
| `review.e5.mil.07` | 5 | 우주·군사 | 스텔스·유무인 복합전 | §5.5 | 9 | 설계만 |  |
| `review.e5.mil.08` | 5 | 우주·군사 | 자율 무인 전투체계 | §5.5 | 10 | 설계만 |  |
| `review.e5.mil.09` | 5 | 우주·군사 | 행성 표면전·우주 보병 장비 | §5.5 | 11 | 설계만 |  |
| `review.e5.mil.10` | 5 | 우주·군사 | 궤도 점방어·근거리 초계 | §5.5 | 12 | 설계만 |  |
| `review.e5.mil.11` | 5 | 우주·군사 | 궤도 원정 보급·수리 함대 | §5.5 | 13 | 설계만 |  |
| `review.e5.soc.01` | 5 | 사회 | 상업 우주법 및 민간 채굴권 | §5.4 |  | 후보 | 17 |
| `review.e5.soc.02` | 5 | 사회 | 우주 노조 및 벨터 정체성 | §5.4 |  | 후보 | 18 |
| `review.e5.soc.03` | 5 | 사회 | 무중력 바이오 및 우주 관광 | §5.4 |  | 설계만 |  |
| `review.e5.soc.04` | 5 | 사회 | AI·자동화 노사 합의제 | §5.4 |  | 후보 | 19 |
| `review.e5.soc.05` | 5 | 사회 | 행성 식민지 총독부 체계 | §5.4 |  | 설계만 |  |
| `review.e5.soc.06` | 5 | 사회 | 심우주 장기 체류 의료 | §5.4 |  | 설계만 |  |
| `review.e6.prd.01` | 6 | 산업 | 생물재생형 폐쇄 생태계 (BLSS) | §5.4 |  | 설계만 |  |
| `review.e6.prd.02` | 6 | 산업 | 액적 방열판 (Liquid Droplet Radiator) | §5.4 |  | 설계만 |  |
| `review.e6.prd.03` | 6 | 산업 | 능동 자기장 방사선 차폐 | §5.4 |  | 설계만 |  |
| `review.e6.prd.04` | 6 | 산업 | 달 표토·외행성 헬륨-3 채집 | §5.4 |  | 설계만 |  |
| `review.e6.prd.05` | 6 | 산업 | D-He3 무중성자 핵융합 | §5.4 |  | 설계만 |  |
| `review.e6.prd.06` | 6 | 산업 | 행성 대기·온도 테라포밍 | §5.4 |  | 설계만 |  |
| `review.e6.mil.01` | 6 | 우주·군사 | MW급 핵전기·MPD 추진 | §5.4 |  | 1:N | 13 |
| `review.e6.mil.02` | 6 | 우주·군사 | 달·화성 매스 드라이버 | §5.4 |  | 설계만 |  |
| `review.e6.mil.03` | 6 | 우주·군사 | 회전 스카이훅 (Rotating Skyhook) | §5.4 |  | 설계만 |  |
| `review.e6.mil.04` | 6 | 우주·군사 | 버치 궤도 링 (Birch Orbital Ring) | §5.4 |  | 설계만 |  |
| `review.e6.mil.05` | 6 | 우주·군사 | CNT 우주 엘리베이터 | §5.4 |  | 설계만 |  |
| `review.e6.mil.06` | 6 | 우주·군사 | 핵융합 토치 드라이브 및 궤도 함대 | §5.4 |  | 1:N | 16 |
| `review.e6.mil.07` | 6 | 우주·군사 | 전자기·지향성 에너지 무장 | §5.5 | 14 | 설계만 |  |
| `review.e6.mil.08` | 6 | 우주·군사 | 심우주 원정 함대 교리 | §5.5 | 15 | 설계만 |  |
| `review.e6.mil.09` | 6 | 우주·군사 | 행성 표면 기갑·강하 체계 | §5.5 | 16 | 설계만 |  |
| `review.e6.soc.01` | 6 | 사회 | 보편 기본소득 (UBI) 및 AI 배당 | §5.4 |  | 설계만 |  |
| `review.e6.soc.02` | 6 | 사회 | 식민지 자치 헌장 | §5.4 |  | 설계만 |  |
| `review.e6.soc.03` | 6 | 사회 | 행성 연방제 | §5.4 |  | 설계만 |  |
| `review.e6.soc.04` | 6 | 사회 | 행성 생태 보존 윤리법 | §5.4 |  | 설계만 |  |
| `review.e6.soc.05` | 6 | 사회 | AI 거버넌스 및 정렬(Alignment) 법 | §5.4 |  | 설계만 |  |
| `review.e6.soc.06` | 6 | 사회 | 태양계 중앙은행 및 단일 통화 | §5.4 |  | 설계만 |  |

## scenario_1836 (Era 1, 1836년, 최전선 비용 배율 1.0)

설계 행 중 이 시대까지 18행, 그중 런타임 없음(미지원) 18행. 이후 시대 106행은 계획상 연결만(연구·시설 열지 않음).

| 나라 | 혁신/주 | 보유 | 지금 연구 가능 | 막힌 이유(개수) | 실효 효과가 있는 보유 기술 | 지금 열린 미션 | AI 다음 선택 |
|---|---|---|---|---|---|---|---|
| BRZ | 64 | 없음 | 없음 | TECH_ERA_LOCKED 20 | - | 없음 | 없음 |
| DEI | 151 | 없음 | 없음 | TECH_ERA_LOCKED 20 | - | 없음 | 없음 |
| FRA | 340 | 없음 | 없음 | TECH_ERA_LOCKED 20 | - | 없음 | 없음 |
| GBR | 340 | 없음 | 없음 | TECH_ERA_LOCKED 20 | - | 없음 | 없음 |
| PRU | 206 | 없음 | 없음 | TECH_ERA_LOCKED 20 | - | 없음 | 없음 |
| USA | 229 | 없음 | 없음 | TECH_ERA_LOCKED 20 | - | 없음 | 없음 |

## scenario_1957 (Era 4, 1957년, 최전선 비용 배율 12.0)

설계 행 중 이 시대까지 80행, 그중 런타임 없음(미지원) 70행. 이후 시대 44행은 계획상 연결만(연구·시설 열지 않음).

| 나라 | 혁신/주 | 보유 | 지금 연구 가능 | 막힌 이유(개수) | 실효 효과가 있는 보유 기술 | 지금 열린 미션 | AI 다음 선택 |
|---|---|---|---|---|---|---|---|
| USA | 340 | multistage_rockets, pv_and_rtg | solid_state_semiconductors, commercial_fission, rendezvous_docking, equatorial_launch_leases, global_reserve_currency | TECH_ALREADY_OWNED 2, TECH_ERA_LOCKED 12, TECH_PREREQ_MISSING 1 | multistage_rockets(mission_gate, prereq_of); pv_and_rtg(mission_gate) | first_satellite, sounding_rocket | solid_state_semiconductors |
| SOV | 350 | multistage_rockets, commercial_fission | solid_state_semiconductors, pv_and_rtg, rendezvous_docking, equatorial_launch_leases, global_reserve_currency | TECH_ALREADY_OWNED 2, TECH_ERA_LOCKED 12, TECH_PREREQ_MISSING 1 | multistage_rockets(mission_gate, prereq_of); commercial_fission(mission_gate, prereq_of) | first_satellite, sounding_rocket | solid_state_semiconductors |
| EUR | 290 | multistage_rockets, equatorial_launch_leases | solid_state_semiconductors, commercial_fission, pv_and_rtg, rendezvous_docking, global_reserve_currency | TECH_ALREADY_OWNED 2, TECH_ERA_LOCKED 12, TECH_PREREQ_MISSING 1 | multistage_rockets(mission_gate, prereq_of); equatorial_launch_leases(launch_cost_mult) | first_satellite, sounding_rocket | solid_state_semiconductors |
| CHI | 230 | multistage_rockets | solid_state_semiconductors, commercial_fission, pv_and_rtg, rendezvous_docking, equatorial_launch_leases, global_reserve_currency | TECH_ALREADY_OWNED 1, TECH_ERA_LOCKED 12, TECH_PREREQ_MISSING 1 | multistage_rockets(mission_gate, prereq_of) | first_satellite, sounding_rocket | solid_state_semiconductors |
| BRZ | 160 | equatorial_launch_leases | multistage_rockets, solid_state_semiconductors, commercial_fission, pv_and_rtg, global_reserve_currency | TECH_ALREADY_OWNED 1, TECH_ERA_LOCKED 12, TECH_PREREQ_MISSING 2 | equatorial_launch_leases(launch_cost_mult) | sounding_rocket | multistage_rockets |
| IDN | 150 | equatorial_launch_leases | multistage_rockets, solid_state_semiconductors, commercial_fission, pv_and_rtg, global_reserve_currency | TECH_ALREADY_OWNED 1, TECH_ERA_LOCKED 12, TECH_PREREQ_MISSING 2 | equatorial_launch_leases(launch_cost_mult) | sounding_rocket | multistage_rockets |

## scenario_2035 (Era 5, 2035년, 최전선 비용 배율 1.0)

설계 행 중 이 시대까지 103행, 그중 런타임 없음(미지원) 81행. 이후 시대 21행은 계획상 연결만(연구·시설 열지 않음).

| 나라 | 혁신/주 | 보유 | 지금 연구 가능 | 막힌 이유(개수) | 실효 효과가 있는 보유 기술 | 지금 열린 미션 | AI 다음 선택 |
|---|---|---|---|---|---|---|---|
| USA | 450 | multistage_rockets, solid_state_semiconductors, commercial_fission, pv_and_rtg, rendezvous_docking | deep_space_probes, equatorial_launch_leases, global_reserve_currency, reusable_launch_vehicles, nuclear_thermal_propulsion, agentic_ai_automation | TECH_ALREADY_OWNED 5, TECH_PREREQ_MISSING 9 | multistage_rockets(mission_gate, prereq_of); solid_state_semiconductors(mission_gate, mission_reliability, advanced_pm_gate, prereq_of); commercial_fission(mission_gate, prereq_of); pv_and_rtg(mission_gate); rendezvous_docking(mission_gate, reliability_on_complete, prereq_of) | first_satellite, geo_comms_sat, lunar_crewed_landing, lunar_polar_probe, mars_crewed_outpost, neo_survey_probe, orbital_module_launch, sounding_rocket | equatorial_launch_leases |
| CHI | 430 | multistage_rockets, solid_state_semiconductors, commercial_fission, rendezvous_docking | pv_and_rtg, deep_space_probes, equatorial_launch_leases, global_reserve_currency, reusable_launch_vehicles, nuclear_thermal_propulsion, agentic_ai_automation | TECH_ALREADY_OWNED 4, TECH_PREREQ_MISSING 9 | multistage_rockets(mission_gate, prereq_of); solid_state_semiconductors(mission_gate, mission_reliability, advanced_pm_gate, prereq_of); commercial_fission(mission_gate, prereq_of); rendezvous_docking(mission_gate, reliability_on_complete, prereq_of) | first_satellite, geo_comms_sat, lunar_crewed_landing, lunar_polar_probe, mars_crewed_outpost, neo_survey_probe, orbital_module_launch, sounding_rocket | pv_and_rtg |
| EUR | 380 | multistage_rockets, pv_and_rtg, rendezvous_docking, equatorial_launch_leases | solid_state_semiconductors, commercial_fission, deep_space_probes, global_reserve_currency | TECH_ALREADY_OWNED 4, TECH_PREREQ_MISSING 12 | multistage_rockets(mission_gate, prereq_of); pv_and_rtg(mission_gate); rendezvous_docking(mission_gate, reliability_on_complete, prereq_of); equatorial_launch_leases(launch_cost_mult) | first_satellite, geo_comms_sat, lunar_crewed_landing, lunar_polar_probe, mars_crewed_outpost, neo_survey_probe, orbital_module_launch, sounding_rocket | solid_state_semiconductors |
| INI | 310 | multistage_rockets, pv_and_rtg, rendezvous_docking | solid_state_semiconductors, commercial_fission, deep_space_probes, equatorial_launch_leases, global_reserve_currency | TECH_ALREADY_OWNED 3, TECH_PREREQ_MISSING 12 | multistage_rockets(mission_gate, prereq_of); pv_and_rtg(mission_gate); rendezvous_docking(mission_gate, reliability_on_complete, prereq_of) | first_satellite, geo_comms_sat, lunar_crewed_landing, lunar_polar_probe, mars_crewed_outpost, neo_survey_probe, orbital_module_launch, sounding_rocket | solid_state_semiconductors |
| BRZ | 220 | multistage_rockets, equatorial_launch_leases | solid_state_semiconductors, commercial_fission, pv_and_rtg, rendezvous_docking, global_reserve_currency | TECH_ALREADY_OWNED 2, TECH_PREREQ_MISSING 13 | multistage_rockets(mission_gate, prereq_of); equatorial_launch_leases(launch_cost_mult) | first_satellite, geo_comms_sat, lunar_crewed_landing, lunar_polar_probe, mars_crewed_outpost, neo_survey_probe, orbital_module_launch, sounding_rocket | solid_state_semiconductors |
| IDN | 180 | multistage_rockets, equatorial_launch_leases | solid_state_semiconductors, commercial_fission, pv_and_rtg, rendezvous_docking, global_reserve_currency | TECH_ALREADY_OWNED 2, TECH_PREREQ_MISSING 13 | multistage_rockets(mission_gate, prereq_of); equatorial_launch_leases(launch_cost_mult) | first_satellite, geo_comms_sat, lunar_crewed_landing, lunar_polar_probe, mars_crewed_outpost, neo_survey_probe, orbital_module_launch, sounding_rocket | solid_state_semiconductors |
