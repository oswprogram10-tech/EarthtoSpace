# ETS-M46-1836-APPLY-PREVIEW-R2-POP-ONLY — 인구 전용 미리보기 표 (자동 생성)

`python tools/m46_1836_apply_preview_r2.py --write`로 만든다. 손으로 고치지 않는다. 적용하지 않은 미리보기이며, 적용 가능한 시나리오 자료는 쓰지 않는다(요약과 차이만).

- 기준: main `076abb03adca877be5f9eaeb99dd3d5925be3b62`, 감사 R4 `e0640cdb48be4880dc0aecb8818f453c3a2f380c`, R1 `676952b1c6508f08353874c13454c8b92efbe01b`, 요약 `359f5bbb7d960329…`
- 사람/단위 10, 주 최소 단위 100

## 1. R1 최소 집합 6주의 R2 결정과 단위 기록

| 주 | 결정 | 근거 | 원수치·후보(명) | 천 명 | R1 후보 | 원수치−R1 | 내림 단위 | 반올림(half-up) 단위 | 기존 생성기 규칙 단위 | 사용 단위 | 적용 인원 | 반올림 차 | 기존 단위 | 기존 인원 | 메모 |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `hist1836.FRA_BOURBON` 부르봉섬 | B 시뮬레이션 | approved_year_end_proxy | 108,538 | 108.538 | 108,538 | +0 | 10,853 | 10,854 | 10,854 | 10,854 | 108,540 | +2 | 10,000 | 100,000 | 1836-12-31 연말 등록 인구(36803+69296+1346+1093)를 1836-01-01 대용으로 쓰는 사용자 승인값(2026-12-20 12:53:17 KST). R1 Windows 검수에서 독립 확인. 주둔군·무재산 관리 포함 여부는 미상 |
| `hist1836.GBR_MALACCA` 말라카 | 사료 대기 | year_proxy_low | 31,800 | 31.8 | 31,800 | +0 | 3,180 | 3,180 | 3,180 | — | — | — | 3,000 | 30,000 | 관할 범위(주거지·내륙 포함 여부)와 표 판독(항목 합산) 증명이 없어 사료 대기. 기존값 유지 |
| `hist1836.GBR_MAURITIUS` 모리셔스 | 사료 대기 | year_proxy_low | 88,500 | 88.5 | 88,500 | +0 | 8,850 | 8,850 | 8,850 | — | — | — | 10,000 | 100,000 | 종속 도서 포함 여부와 표의 열 배치 판독 증명이 없어 사료 대기. 기존값 유지 |
| `hist1836.GBR_NEWFOUNDLAND` 뉴펀들랜드 | B 시뮬레이션 | statcan_raw_count | 73,705 | 73.705 | 73,700 | +5 | 7,370 | 7,371 | 7,370 | 7,371 | 73,710 | +5 | 7,000 | 70,000 | 캐나다 통계청 역사 인구조사 표의 1836 원수치 73,705. R1은 백 명 단위로 반올림한 73,700을 썼다(차 +5). R1 Windows 검수에서 독립 확인. 이 작업 환경에서는 통계청 사이트가 막혀 원문을 다시 열람하지 못함 |
| `hist1836.GBR_SINGAPORE` 싱가포르 | 기존과 같음(변경 없음) | year_proxy_low | 30,000 | 30 | 30,000 | +0 | 3,000 | 3,000 | 3,000 | — | — | — | 3,000 | 30,000 | 후보 30,000이 기존 게임값 30,000과 같아 바꿀 것이 없다(근거 확정과는 별개) |
| `hist1836.GBR_UPPER_CANADA` 어퍼캐나다 | B 시뮬레이션 | statcan_raw_count | 374,099 | 374.099 | 374,000 | +99 | 37,409 | 37,410 | 37,410 | 37,410 | 374,100 | +1 | 37,000 | 370,000 | 캐나다 통계청 역사 인구조사 표의 1836 원수치 374,099. R1은 천 명 단위로 반올림한 374,000을 썼다(차 +99). R1 Windows 검수에서 독립 확인. 이 작업 환경에서는 통계청 사이트가 막혀 원문을 다시 열람하지 못함 |

출처(인용만, 원문 복사 없음): `FRA_BOURBON` SRC-POP-EVIDENCE rows[row_id=POP-0001]; SRC-POP-R3 line 170 <https://beta-omk.manioc.org/files/original/11294/SCH13274.pdf>; `GBR_MALACCA` SRC-POP-R3 line 374 (E107) <https://www.asau.ru/files/pdf/3124415.pdf#page=39>; `GBR_MAURITIUS` SRC-POP-R3 line 981 (E108) <https://books.codesria.org/index.php/pub/en/catalog/download/37/125/287?inline=1#page=11>; `GBR_NEWFOUNDLAND` SRC-POP-R3 line 906 (E099) <https://www150.statcan.gc.ca/n1/pub/98-187-x/4064809-eng.htm>; `GBR_SINGAPORE` SRC-POP-R3 line 975 (E106) <https://www.asau.ru/files/pdf/3124415.pdf#page=39>; `GBR_UPPER_CANADA` SRC-POP-R3 line 632 (E098) <https://www150.statcan.gc.ca/n1/pub/98-187-x/4064809-eng.htm>

## 2. 메모리 시뮬레이션 B — 기존 코호트 비중·ID 고정, 결정론적 최대잔여

### `hist1836.FRA_BOURBON` — 목표 10,854단위, 합계 10,854단위, 최대 비중 이동 0.000050

POP 현금 합계는 그대로(389,542.48)이므로 단위당 현금은 38.9542 → 35.8893로 바뀐다(사람이 늘면 1인당 현금은 준다).

| POP ID | 직업 | 기존 단위 | B 단위 | 차이 | 기존 비중 | B 비중 |
|---:|---|---:|---:|---:|---:|---:|
| 253 | ARISTOCRAT | 80 | 87 | +7 | 0.008000 | 0.008015 |
| 254 | CAPITALIST | 30 | 33 | +3 | 0.003000 | 0.003040 |
| 255 | CAPITALIST | 30 | 33 | +3 | 0.003000 | 0.003040 |
| 256 | MACHINIST | 680 | 738 | +58 | 0.068000 | 0.067993 |
| 257 | ENGINEER | 195 | 212 | +17 | 0.019500 | 0.019532 |
| 258 | CLERK | 390 | 423 | +33 | 0.039000 | 0.038972 |
| 2096 | FARMER | 5,952 | 6,460 | +508 | 0.595200 | 0.595172 |
| 2097 | LABORER | 1,916 | 2,080 | +164 | 0.191600 | 0.191634 |
| 2098 | MINER | 457 | 496 | +39 | 0.045700 | 0.045697 |
| 2102 | BUREAUCRAT | 80 | 87 | +7 | 0.008000 | 0.008015 |
| 2108 | OFFICER_SOLDIER | 100 | 108 | +8 | 0.010000 | 0.009950 |
| 2114 | ACADEMIC | 40 | 43 | +3 | 0.004000 | 0.003962 |
| 2120 | CLERGYMAN | 50 | 54 | +4 | 0.005000 | 0.004975 |

### `hist1836.GBR_NEWFOUNDLAND` — 목표 7,371단위, 합계 7,371단위, 최대 비중 이동 0.000066

POP 현금 합계는 그대로(272,679.74)이므로 단위당 현금은 38.9542 → 36.9936로 바뀐다(사람이 늘면 1인당 현금은 준다).

| POP ID | 직업 | 기존 단위 | B 단위 | 차이 | 기존 비중 | B 비중 |
|---:|---|---:|---:|---:|---:|---:|
| 643 | ARISTOCRAT | 35 | 37 | +2 | 0.005000 | 0.005020 |
| 644 | LABORER | 1,379 | 1,452 | +73 | 0.197000 | 0.196988 |
| 645 | MINER | 345 | 363 | +18 | 0.049286 | 0.049247 |
| 646 | MACHINIST | 482 | 508 | +26 | 0.068857 | 0.068919 |
| 647 | ENGINEER | 138 | 145 | +7 | 0.019714 | 0.019672 |
| 648 | CLERK | 276 | 291 | +15 | 0.039429 | 0.039479 |
| 3678 | FARMER | 4,240 | 4,465 | +225 | 0.605714 | 0.605752 |
| 3683 | BUREAUCRAT | 21 | 22 | +1 | 0.003000 | 0.002985 |
| 3689 | OFFICER_SOLDIER | 35 | 37 | +2 | 0.005000 | 0.005020 |
| 3694 | ACADEMIC | 21 | 22 | +1 | 0.003000 | 0.002985 |
| 3700 | CLERGYMAN | 28 | 29 | +1 | 0.004000 | 0.003934 |

### `hist1836.GBR_UPPER_CANADA` — 목표 37,410단위, 합계 37,410단위, 최대 비중 이동 0.000011

POP 현금 합계는 그대로(1,441,307.19)이므로 단위당 현금은 38.9542 → 38.5273로 바뀐다(사람이 늘면 1인당 현금은 준다).

| POP ID | 직업 | 기존 단위 | B 단위 | 차이 | 기존 비중 | B 비중 |
|---:|---|---:|---:|---:|---:|---:|
| 805 | ARISTOCRAT | 185 | 187 | +2 | 0.005000 | 0.004999 |
| 806 | CAPITALIST | 148 | 150 | +2 | 0.004000 | 0.004010 |
| 807 | CAPITALIST | 148 | 150 | +2 | 0.004000 | 0.004010 |
| 808 | MACHINIST | 2,550 | 2,578 | +28 | 0.068919 | 0.068912 |
| 809 | ENGINEER | 729 | 737 | +8 | 0.019703 | 0.019701 |
| 810 | CLERK | 1,457 | 1,473 | +16 | 0.039378 | 0.039374 |
| 4290 | FARMER | 22,410 | 22,658 | +248 | 0.605676 | 0.605667 |
| 4291 | LABORER | 7,142 | 7,221 | +79 | 0.193027 | 0.193023 |
| 4292 | MINER | 1,676 | 1,695 | +19 | 0.045297 | 0.045309 |
| 4296 | BUREAUCRAT | 111 | 112 | +1 | 0.003000 | 0.002994 |
| 4302 | OFFICER_SOLDIER | 185 | 187 | +2 | 0.005000 | 0.004999 |
| 4308 | ACADEMIC | 111 | 112 | +1 | 0.003000 | 0.002994 |
| 4314 | CLERGYMAN | 148 | 150 | +2 | 0.004000 | 0.004010 |

### A·B 전 필드 비교

- A(stock 복제)와 stock 동일: 예. 시나리오 경로 차이 37개 = 지정 POP size 경로 37개만: 예
- 실제 로더로 만든 SimState 필드 차이: pop_size; 바뀐 POP ID 37개 = 지정 코호트: 예
- 지정 필드 불변: bldg_id 예, bldg_uid 예, bldg_owner_entity_id 예, bldg_level 예, pop_id 예, pop_uid 예, pop_cash 예, region_stockpile 예, region_stockpile_max 예, country_treasury 예, country_investment_pool 예, country_innovation_per_week 예
- 시설 개수 변화 0, 시설 ID 변화 주 0, 소유자·레벨 변화 주 0, 재고 변화 주 0, POP ID 변화 주 0, POP 현금 변화 주 0, 국가 필드 변화 0, 목표합 불일치 0
- 총통화 A 950847352.8000 / B 950847352.8000; 상태 해시 stock `486b159e085882b3` = A `486b159e085882b3`, B `66726fa20cebf5ba`

## 3. 기존 생성기(naive B)와 코호트 방식 대비

| 입력 | 방식 | 시설 개수 변화 | 시설 ID 변화 주 | 재고 변화 주 | POP ID 변화 주 | POP 현금 변화 주 | 국가 필드 변화 | 목표합 불일치 | 지정 POP size 밖 경로 차이 |
|---|---|---|---:|---|---:|---:|---|---|---:|
| r1_minimal_set | 기존 생성기(naive B) | GBR_MAURITIUS 5→3 | 75 | FRA_BOURBON, GBR_MALACCA, GBR_MAURITIUS, GBR_NEWFOUNDLAND, GBR_UPPER_CANADA | 3 | 5 | FRA.investment_pool, FRA.treasury, GBR.investment_pool, GBR.treasury | GBR_MALACCA +1, GBR_NEWFOUNDLAND -1 | 438 |
| r1_minimal_set | 코호트 방식(B) | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| r2_memory_b_set | 기존 생성기(naive B) | 0 | 0 | FRA_BOURBON, GBR_NEWFOUNDLAND, GBR_UPPER_CANADA | 0 | 3 | FRA.investment_pool, FRA.treasury, GBR.investment_pool, GBR.treasury | GBR_NEWFOUNDLAND -1, GBR_UPPER_CANADA -1 | 53 |
| r2_memory_b_set | 코호트 방식(B) | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## 4. C — 시설·자원(승인 범위 밖, 비교만)

| 주 | 시설 | 기존 | 신규 후보 | R1 | R2 | 사유 | 근거 방법 | GDP 역할 | 산업 근거 | 현 정의(레벨당) |
|---|---|---:|---:|---|---|---|---|---|---|---|
| `hist1836.GBR_VAN_DIEMENS_LAND` | earth_mine | 0 | 1 | hold | hold | insufficient_basis | POP_UID_SUBSET | none | indirect_only: IND0015 BROAD_CONTEXT 1830s, IND0149 NEAR_INFERENCE 1834 | 탄광·철광산: 투입 {} → 산출 {'goods.iron': 3.5, 'goods.coal': 2.5} |
| `hist1836.USA_DELAWARE` | earth_hitech_fab | 0 | 1 | minimal | pending | facility_type_unconfirmed | MPD_1836 | quantity_auxiliary_only | indirect_only: IND0026 NEAR_INFERENCE 1831, IND0038 LATER_ONLY 1840, IND0058 NEAR_INFERENCE pre-1836 | 매뉴팩처(직물·잡화): 투입 {'goods.coal': 0.6, 'goods.iron': 1.0} → 산출 {'goods.clothes': 26.0, 'goods.pharmaceuticals': 25.0} |

- `hist1836.GBR_VAN_DIEMENS_LAND` earth_mine: R1과 같은 보류(인구 부분집합 모형, 문헌 근거 없음)
- `hist1836.USA_DELAWARE` earth_hitech_fab: 현 정의는 석탄·철을 넣어 직물과 의약품을 함께 내는 복합 시설이다. 1831·1840 면방 관련 간접 근거와 1836 GDP만으로는 이 복합 유형을 확정할 수 없어 최소안에서 대기로 옮긴다. GDP는 수량 보조로만 남기고, 확증 없이 어떤 시설도 새로 고르지 않는다
- 신규 시설 자동 선택 0쌍. 기존 상한 초과 169쌍(5,056수준)은 그대로.
- #19 광상 7개는 현행 계약대로 표시만, 새 적용 0: ets36_coalcliff(known_undeveloped), ets36_oignies(hidden_post_start), ets36_newcastle_a(producing), ets36_plunkett(producing), ets36_gersweiler(producing), ets36_gerhard(producing), ets36_betts(known_undeveloped)

## 5. 178주 인구 상태

상태별 수: B 시뮬레이션 3, 기존과 같음(변경 없음) 1, 확대 권고 없음 135, 사료 대기 2, 사용자 판단 37. 표 안 보류·미상 0, 세계 42. 인도 15주는 모두 격자 추정이며 원 셀·권역 총량 대조 전에는 확대를 권고하지 않는다.

| # | 지역 | 주 코드 | 이름 | 분류 | 기존 | 후보 | R1 단계 | R2 상태 | 인도 |
|---:|---|---|---|---|---:|---:|---|---|---|
| 1 | ASI | `hist1836.DEI_BANGKA_BELITUNG` | 방카벨리퉁 | 격자 추정 | 50,000 | 99,000 | user_judgment | 확대 권고 없음 |  |
| 2 | NAO | `hist1836.USA_OHIO` | 오하이오 | 다른 날짜 기록 | 1,300,000 | 1,260,000 | user_judgment | 사용자 판단 |  |
| 3 | ASI | `hist1836.DEI_MOLUCCAS` | 말루쿠 | 격자 추정 | 150,000 | 190,000 | user_judgment | 확대 권고 없음 |  |
| 4 | NAO | `hist1836.GBR_MORETON_BAY` | 모턴베이 | 격자 추정 | 30,000 | 29,000 | user_judgment | 확대 권고 없음 |  |
| 5 | SAM | `hist1836.BRZ_PARAIBA` | 파라이바 | 격자 추정 | 120,000 | 190,000 | user_judgment | 확대 권고 없음 |  |
| 6 | NAO | `hist1836.USA_MICHIGAN_TERRITORY` | 미시간 준주 | 격자 추정 | 150,000 | 140,000 | user_judgment | 확대 권고 없음 |  |
| 7 | NAO | `hist1836.USA_ALABAMA` | 앨라배마 | 다른 날짜 기록 | 520,000 | 467,000 | user_judgment | 사용자 판단 |  |
| 8 | NAO | `hist1836.GBR_NEW_BRUNSWICK` | 뉴브런즈윅 | 다른 날짜 기록 | 120,000 | 132,000 | user_judgment | 사용자 판단 |  |
| 9 | EUR | `hist1836.PRU_POSEN` | 포젠 | 격자 추정 | 1,200,000 | 910,000 | user_judgment | 확대 권고 없음 |  |
| 10 | ASI | `hist1836.GBR_MYSORE` | 마이소르 | 격자 추정 | 4,000,000 | 11,000,000 | user_judgment | 확대 권고 없음 | 예 |
| 11 | NAO | `hist1836.USA_NEW_JERSEY` | 뉴저지 | 다른 날짜 기록 | 350,000 | 350,000 | user_judgment | 사용자 판단 |  |
| 12 | AFR | `hist1836.GBR_ST_HELENA` | 세인트헬레나·어센션 | 부분 추정 | 5,000 | 5,200 | user_judgment | 사용자 판단 |  |
| 13 | ASI | `hist1836.DEI_TIMOR` | 네덜란드령 티모르 | 격자 추정 | 100,000 | 280,000 | user_judgment | 확대 권고 없음 |  |
| 14 | ASI | `hist1836.DEI_PADANG` | 파당 | 격자 추정 | 500,000 | 350,000 | user_judgment | 확대 권고 없음 |  |
| 15 | ASI | `hist1836.GBR_ORISSA` | 오리사 | 격자 추정 | 3,000,000 | 9,200,000 | user_judgment | 확대 권고 없음 | 예 |
| 16 | EUR | `hist1836.PRU_EAST_PRUSSIA` | 동프로이센 | 격자 추정 | 1,300,000 | 670,000 | user_judgment | 확대 권고 없음 |  |
| 17 | EUR | `hist1836.GBR_NORTHUMBRIA` | 노섬브리아·컴브리아 | 격자 추정 | 800,000 | 910,000 | user_judgment | 확대 권고 없음 |  |
| 18 | SAM | `hist1836.GBR_BRITISH_GUIANA` | 영국령 기아나 | 격자 추정 | 100,000 | 190,000 | user_judgment | 확대 권고 없음 |  |
| 19 | SAM | `hist1836.BRZ_SANTA_CATARINA` | 산타카타리나 | 격자 추정 | 60,000 | 91,000 | user_judgment | 확대 권고 없음 |  |
| 20 | ASI | `hist1836.GBR_ARAKAN` | 아라칸 | 격자 추정 | 250,000 | 460,000 | user_judgment | 확대 권고 없음 |  |
| 21 | NAO | `hist1836.GBR_WINDWARD_ISLANDS` | 윈드워드 제도 | 격자 추정 | 120,000 | 130,000 | user_judgment | 확대 권고 없음 |  |
| 22 | NAO | `hist1836.GBR_BERMUDA` | 버뮤다 | 다른 날짜 기록 | 9,000 | 9,200 | user_judgment | 사용자 판단 |  |
| 23 | AFR | `hist1836.FRA_BONE` | 본 | 격자 추정 | 50,000 | 78,000 | user_judgment | 확대 권고 없음 |  |
| 24 | EUR | `hist1836.FRA_TOULOUSE` | 툴루즈·가스코뉴 | 격자 추정 | 2,000,000 | 2,700,000 | user_judgment | 확대 권고 없음 |  |
| 25 | NAO | `hist1836.USA_MAINE` | 메인 | 다른 날짜 기록 | 470,000 | 457,000 | user_judgment | 사용자 판단 |  |
| 26 | NAO | `hist1836.USA_NEW_YORK` | 뉴욕 | 다른 날짜 기록 | 2,200,000 | 2,200,000 | user_judgment | 사용자 판단 |  |
| 27 | AFR | `hist1836.FRA_BOURBON` | 부르봉섬 | 승인 연말 대용 | 100,000 | 108,538 | minimal | B 시뮬레이션 |  |
| 28 | ASI | `hist1836.GBR_KANDY` | 캔디 | 격자 추정 | 400,000 | 730,000 | user_judgment | 확대 권고 없음 |  |
| 29 | ASI | `hist1836.DEI_BANJARMASIN` | 반자르마신 | 격자 추정 | 200,000 | 230,000 | user_judgment | 확대 권고 없음 |  |
| 30 | EUR | `hist1836.FRA_CORSICA` | 코르시카 | 격자 추정 | 200,000 | 190,000 | user_judgment | 확대 권고 없음 |  |
| 31 | NAO | `hist1836.USA_MISSOURI` | 미주리 | 다른 날짜 기록 | 270,000 | 276,000 | user_judgment | 사용자 판단 |  |
| 32 | AFR | `hist1836.GBR_SIERRA_LEONE` | 시에라리온 | 부분 추정 | 40,000 | 36,000 | user_judgment | 사용자 판단 |  |
| 33 | ASI | `hist1836.GBR_MALABAR` | 말라바르 | 격자 추정 | 2,500,000 | 5,800,000 | user_judgment | 확대 권고 없음 | 예 |
| 34 | EUR | `hist1836.GBR_WEST_COUNTRY` | 웨스트컨트리 | 격자 추정 | 1,600,000 | 1,400,000 | user_judgment | 확대 권고 없음 |  |
| 35 | SAM | `hist1836.BRZ_ESPIRITO_SANTO` | 이스피리투산투 | 격자 추정 | 40,000 | 92,000 | user_judgment | 확대 권고 없음 |  |
| 36 | ASI | `hist1836.DEI_PALEMBANG` | 팔렘방 | 격자 추정 | 250,000 | 450,000 | user_judgment | 확대 권고 없음 |  |
| 37 | SAM | `hist1836.BRZ_RIO_GRANDE_DO_NORTE` | 히우그란지두노르치 | 격자 추정 | 80,000 | 130,000 | user_judgment | 확대 권고 없음 |  |
| 38 | NAO | `hist1836.FRA_MARTINIQUE` | 마르티니크 | 격자 추정 | 120,000 | 130,000 | user_judgment | 확대 권고 없음 |  |
| 39 | NAO | `hist1836.GBR_NEW_SOUTH_WALES` | 뉴사우스웨일스 | 격자 추정 | 130,000 | 89,000 | user_judgment | 확대 권고 없음 |  |
| 40 | NAO | `hist1836.GBR_VAN_DIEMENS_LAND` | 밴디먼스랜드 | 격자 추정 | 45,000 | 45,000 | user_judgment | 확대 권고 없음 |  |
| 41 | EUR | `hist1836.FRA_LYONNAIS` | 리오네·도피네 | 격자 추정 | 2,200,000 | 2,600,000 | user_judgment | 확대 권고 없음 |  |
| 42 | ASI | `hist1836.GBR_MADRAS` | 마드라스 | 격자 추정 | 9,000,000 | 17,000,000 | user_judgment | 확대 권고 없음 | 예 |
| 43 | SAM | `hist1836.BRZ_PIAUI` | 피아우이 | 격자 추정 | 80,000 | 150,000 | user_judgment | 확대 권고 없음 |  |
| 44 | EUR | `hist1836.GBR_EAST_MIDLANDS` | 이스트미들랜즈 | 격자 추정 | 1,300,000 | 1,500,000 | user_judgment | 확대 권고 없음 |  |
| 45 | ASI | `hist1836.DEI_EAST_JAVA` | 동부 자바·마두라 | 격자 추정 | 2,800,000 | 3,200,000 | user_judgment | 확대 권고 없음 |  |
| 46 | NAO | `hist1836.USA_LOUISIANA` | 루이지애나 | 다른 날짜 기록 | 300,000 | 292,000 | user_judgment | 사용자 판단 |  |
| 47 | SAM | `hist1836.BRZ_RIO_DE_JANEIRO` | 리우데자네이루 | 격자 추정 | 450,000 | 880,000 | user_judgment | 확대 권고 없음 |  |
| 48 | SAM | `hist1836.BRZ_ALAGOAS` | 알라고아스 | 격자 추정 | 120,000 | 200,000 | user_judgment | 확대 권고 없음 |  |
| 49 | EUR | `hist1836.FRA_BURGUNDY` | 부르고뉴 | 격자 추정 | 1,700,000 | 1,300,000 | user_judgment | 확대 권고 없음 |  |
| 50 | EUR | `hist1836.FRA_NORMANDY` | 노르망디 | 격자 추정 | 2,600,000 | 2,000,000 | user_judgment | 확대 권고 없음 |  |
| 51 | SAM | `hist1836.BRZ_PARANA` | 파라나 | 격자 추정 | 50,000 | 83,000 | user_judgment | 확대 권고 없음 |  |
| 52 | ASI | `hist1836.GBR_MALACCA` | 말라카 | 1836년 기록 | 30,000 | 31,800 | minimal | 사료 대기 |  |
| 53 | SAM | `hist1836.BRZ_BAHIA` | 바이아 | 격자 추정 | 700,000 | 870,000 | user_judgment | 확대 권고 없음 |  |
| 54 | NAO | `hist1836.USA_DELAWARE` | 델라웨어 | 다른 날짜 기록 | 80,000 | 77,500 | user_judgment | 사용자 판단 |  |
| 55 | EUR | `hist1836.GBR_SOUTH_COAST` | 잉글랜드 남부 | 격자 추정 | 1,500,000 | 1,600,000 | user_judgment | 확대 권고 없음 |  |
| 56 | NAO | `hist1836.GBR_NORTH_AUSTRALIA` | 북오스트레일리아 | 격자 추정 | 30,000 | 29,000 | user_judgment | 확대 권고 없음 |  |
| 57 | AFR | `hist1836.GBR_EASTERN_CAPE` | 동케이프 | 격자 추정 | 60,000 | 99,000 | user_judgment | 확대 권고 없음 |  |
| 58 | EUR | `hist1836.PRU_SAXONY` | 작센 주 | 격자 추정 | 1,500,000 | 2,000,000 | user_judgment | 확대 권고 없음 |  |
| 59 | ASI | `hist1836.GBR_BIHAR` | 비하르 | 격자 추정 | 12,000,000 | 28,000,000 | user_judgment | 확대 권고 없음 | 예 |
| 60 | EUR | `hist1836.PRU_BRANDENBURG` | 브란덴부르크 | 격자 추정 | 1,800,000 | 1,800,000 | user_judgment | 확대 권고 없음 |  |
| 61 | AFR | `hist1836.FRA_BOUGIE` | 부지 | 격자 추정 | 30,000 | 120,000 | user_judgment | 확대 권고 없음 |  |
| 62 | ASI | `hist1836.DEI_BENGKULU` | 븡쿨루 | 격자 추정 | 100,000 | 90,000 | user_judgment | 확대 권고 없음 |  |
| 63 | EUR | `hist1836.GBR_CONNACHT` | 코노트 | 격자 추정 | 1,400,000 | 2,700,000 | user_judgment | 확대 권고 없음 |  |
| 64 | NAO | `hist1836.USA_PENNSYLVANIA` | 펜실베이니아 | 다른 날짜 기록 | 1,600,000 | 1,560,000 | user_judgment | 사용자 판단 |  |
| 65 | EUR | `hist1836.FRA_POITOU` | 푸아투 | 격자 추정 | 1,500,000 | 980,000 | user_judgment | 확대 권고 없음 |  |
| 66 | ASI | `hist1836.DEI_MANADO` | 마나도 | 격자 추정 | 100,000 | 120,000 | user_judgment | 확대 권고 없음 |  |
| 67 | NAO | `hist1836.GBR_SWAN_RIVER` | 스완강 식민지 | 격자 추정 | 50,000 | 59,000 | user_judgment | 확대 권고 없음 |  |
| 68 | ASI | `hist1836.DEI_BATAVIA` | 바타비아·반탐 | 격자 추정 | 500,000 | 1,100,000 | user_judgment | 확대 권고 없음 |  |
| 69 | NAO | `hist1836.USA_MARYLAND` | 메릴랜드·컬럼비아 특별구 | 다른 날짜 기록 | 480,000 | 460,000 | user_judgment | 사용자 판단 |  |
| 70 | SAM | `hist1836.BRZ_CEARA` | 세아라 | 격자 추정 | 200,000 | 350,000 | user_judgment | 확대 권고 없음 |  |
| 71 | EUR | `hist1836.FRA_ALSACE` | 알자스 | 격자 추정 | 1,100,000 | 970,000 | user_judgment | 확대 권고 없음 |  |
| 72 | ASI | `hist1836.GBR_DELHI` | 델리 지구 | 격자 추정 | 2,500,000 | 4,400,000 | user_judgment | 확대 권고 없음 | 예 |
| 73 | EUR | `hist1836.FRA_PROVENCE` | 프로방스 | 격자 추정 | 1,300,000 | 1,200,000 | user_judgment | 확대 권고 없음 |  |
| 74 | NAO | `hist1836.USA_VERMONT` | 버몬트 | 다른 날짜 기록 | 290,000 | 287,000 | user_judgment | 사용자 판단 |  |
| 75 | EUR | `hist1836.GBR_LANCASHIRE` | 랭커셔·체셔 | 격자 추정 | 2,000,000 | 1,400,000 | user_judgment | 확대 권고 없음 |  |
| 76 | SAM | `hist1836.BRZ_MARANHAO` | 마라냥 | 격자 추정 | 200,000 | 270,000 | user_judgment | 확대 권고 없음 |  |
| 77 | SAM | `hist1836.FRA_FRENCH_GUIANA` | 프랑스령 기아나 | 부분 추정 | 20,000 | 22,000 | user_judgment | 사용자 판단 |  |
| 78 | NAO | `hist1836.FRA_SAINT_PIERRE` | 생피에르 미클롱 | 격자 추정 | 1,000 | 4,200 | user_judgment | 확대 권고 없음 |  |
| 79 | EUR | `hist1836.FRA_AUVERGNE` | 오베르뉴 | 격자 추정 | 1,300,000 | 1,400,000 | user_judgment | 확대 권고 없음 |  |
| 80 | ASI | `hist1836.DEI_PREANGER` | 프리앙에르(서자바) | 격자 추정 | 1,200,000 | 1,900,000 | user_judgment | 확대 권고 없음 |  |
| 81 | NAO | `hist1836.FRA_GUADELOUPE` | 과들루프 | 격자 추정 | 130,000 | 150,000 | user_judgment | 확대 권고 없음 |  |
| 82 | SAM | `hist1836.BRZ_GOIAS` | 고이아스 | 격자 추정 | 100,000 | 160,000 | user_judgment | 확대 권고 없음 |  |
| 83 | SAM | `hist1836.BRZ_PERNAMBUCO` | 페르남부쿠 | 격자 추정 | 550,000 | 530,000 | user_judgment | 확대 권고 없음 |  |
| 84 | EUR | `hist1836.FRA_BERRY` | 베리·오를레아네 | 격자 추정 | 1,300,000 | 1,100,000 | user_judgment | 확대 권고 없음 |  |
| 85 | NAO | `hist1836.USA_FLORIDA_TERRITORY` | 플로리다 준주 | 다른 날짜 기록 | 50,000 | 45,800 | user_judgment | 사용자 판단 |  |
| 86 | NAO | `hist1836.GBR_UPPER_CANADA` | 어퍼캐나다 | 1836년 기록 | 370,000 | 374,000 | minimal | B 시뮬레이션 |  |
| 87 | AFR | `hist1836.GBR_GOLD_COAST` | 골드코스트 | 격자 추정 | 50,000 | 320,000 | user_judgment | 확대 권고 없음 |  |
| 88 | EUR | `hist1836.PRU_WESTPHALIA` | 베스트팔렌·니더라인 | 격자 추정 | 2,200,000 | 5,600,000 | user_judgment | 확대 권고 없음 |  |
| 89 | ASI | `hist1836.DEI_PONTIANAK` | 폰티아낙 | 격자 추정 | 100,000 | 230,000 | user_judgment | 확대 권고 없음 |  |
| 90 | AFR | `hist1836.FRA_ALGIERS` | 알제 | 격자 추정 | 250,000 | 290,000 | user_judgment | 확대 권고 없음 |  |
| 91 | ASI | `hist1836.GBR_PENANG` | 페낭 | 격자 추정 | 80,000 | 100,000 | user_judgment | 확대 권고 없음 |  |
| 92 | NAO | `hist1836.USA_KENTUCKY` | 켄터키 | 다른 날짜 기록 | 750,000 | 739,000 | user_judgment | 사용자 판단 |  |
| 93 | NAO | `hist1836.GBR_PRINCE_EDWARD_ISLAND` | 프린스에드워드아일랜드 | 다른 날짜 기록 | 35,000 | 37,800 | user_judgment | 사용자 판단 |  |
| 94 | EUR | `hist1836.GBR_SCOTTISH_HIGHLANDS` | 스코틀랜드 고지대 | 격자 추정 | 600,000 | 720,000 | user_judgment | 확대 권고 없음 |  |
| 95 | ASI | `hist1836.DEI_LAMPUNG` | 람풍 | 격자 추정 | 100,000 | 350,000 | user_judgment | 확대 권고 없음 |  |
| 96 | AFR | `hist1836.FRA_SENEGAL` | 세네갈 | 격자 추정 | 20,000 | 220,000 | user_judgment | 확대 권고 없음 |  |
| 97 | ASI | `hist1836.GBR_JAFFNA` | 자프나 | 격자 추정 | 250,000 | 100,000 | user_judgment | 확대 권고 없음 |  |
| 98 | AFR | `hist1836.GBR_CAPE` | 희망봉 식민지 | 격자 추정 | 120,000 | 62,000 | user_judgment | 확대 권고 없음 |  |
| 99 | EUR | `hist1836.FRA_FLANDERS` | 플랑드르·아르투아 | 격자 추정 | 1,700,000 | 1,400,000 | user_judgment | 확대 권고 없음 |  |
| 100 | ASI | `hist1836.GBR_TENASSERIM` | 테나세림 | 격자 추정 | 100,000 | 450,000 | user_judgment | 확대 권고 없음 |  |
| 101 | SAM | `hist1836.BRZ_RIO_GRANDE_DO_SUL` | 히우그란지두술 | 격자 추정 | 150,000 | 210,000 | user_judgment | 확대 권고 없음 |  |
| 102 | EUR | `hist1836.GBR_WEST_MIDLANDS` | 웨스트미들랜즈 | 격자 추정 | 1,600,000 | 2,000,000 | user_judgment | 확대 권고 없음 |  |
| 103 | NAO | `hist1836.GBR_TRINIDAD` | 트리니다드 토바고 | 격자 추정 | 50,000 | 68,000 | user_judgment | 확대 권고 없음 |  |
| 104 | NAO | `hist1836.USA_TENNESSEE` | 테네시 | 다른 날짜 기록 | 780,000 | 764,000 | user_judgment | 사용자 판단 |  |
| 105 | ASI | `hist1836.GBR_ASSAM` | 아삼 | 격자 추정 | 1,000,000 | 2,900,000 | user_judgment | 확대 권고 없음 | 예 |
| 106 | NAO | `hist1836.USA_INDIANA` | 인디애나 | 다른 날짜 기록 | 570,000 | 534,000 | user_judgment | 사용자 판단 |  |
| 107 | ASI | `hist1836.FRA_FRENCH_INDIA` | 프랑스령 인도 | 격자 추정 | 170,000 | 480,000 | user_judgment | 확대 권고 없음 |  |
| 108 | ASI | `hist1836.DEI_RIAU` | 리아우 | 격자 추정 | 30,000 | 22,000 | user_judgment | 확대 권고 없음 |  |
| 109 | NAO | `hist1836.USA_GEORGIA` | 조지아 | 다른 날짜 기록 | 630,000 | 614,000 | user_judgment | 사용자 판단 |  |
| 110 | EUR | `hist1836.FRA_CHAMPAGNE` | 샹파뉴 | 격자 추정 | 1,300,000 | 1,400,000 | user_judgment | 확대 권고 없음 |  |
| 111 | EUR | `hist1836.GBR_GIBRALTAR` | 지브롤터 | 다른 날짜 기록 | 16,000 | 15,200 | user_judgment | 사용자 판단 |  |
| 112 | EUR | `hist1836.GBR_WALES` | 웨일스 | 격자 추정 | 900,000 | 1,000,000 | user_judgment | 확대 권고 없음 |  |
| 113 | ASI | `hist1836.GBR_NORTHERN_CIRCARS` | 북부 시르카르 | 격자 추정 | 7,000,000 | 9,700,000 | user_judgment | 확대 권고 없음 | 예 |
| 114 | NAO | `hist1836.USA_MASSACHUSETTS` | 매사추세츠 | 다른 날짜 기록 | 700,000 | 681,000 | user_judgment | 사용자 판단 |  |
| 115 | EUR | `hist1836.GBR_YORKSHIRE` | 요크셔 | 격자 추정 | 1,500,000 | 1,300,000 | user_judgment | 확대 권고 없음 |  |
| 116 | EUR | `hist1836.PRU_POMERANIA` | 포메른 | 격자 추정 | 1,000,000 | 550,000 | user_judgment | 확대 권고 없음 |  |
| 117 | NAO | `hist1836.GBR_BARBADOS` | 바베이도스 | 격자 추정 | 100,000 | 120,000 | user_judgment | 확대 권고 없음 |  |
| 118 | ASI | `hist1836.GBR_BOMBAY` | 봄베이 | 격자 추정 | 7,000,000 | 17,000,000 | user_judgment | 확대 권고 없음 | 예 |
| 119 | ASI | `hist1836.GBR_RAJSHAHI` | 라지샤히 | 격자 추정 | 6,000,000 | 6,100,000 | user_judgment | 확대 권고 없음 | 예 |
| 120 | EUR | `hist1836.PRU_SILESIA` | 슐레지엔 | 격자 추정 | 2,800,000 | 2,600,000 | user_judgment | 확대 권고 없음 |  |
| 121 | NAO | `hist1836.GBR_NEWFOUNDLAND` | 뉴펀들랜드 | 1836년 기록 | 70,000 | 73,700 | minimal | B 시뮬레이션 |  |
| 122 | NAO | `hist1836.GBR_JAMAICA` | 자메이카 | 격자 추정 | 380,000 | 420,000 | user_judgment | 확대 권고 없음 |  |
| 123 | EUR | `hist1836.GBR_ULSTER` | 얼스터 | 격자 추정 | 2,300,000 | 2,000,000 | user_judgment | 확대 권고 없음 |  |
| 124 | EUR | `hist1836.FRA_TOURAINE` | 투렌·앙주 | 격자 추정 | 1,600,000 | 1,400,000 | user_judgment | 확대 권고 없음 |  |
| 125 | ASI | `hist1836.GBR_DACCA` | 다카 | 격자 추정 | 7,000,000 | 10,000,000 | user_judgment | 확대 권고 없음 | 예 |
| 126 | ASI | `hist1836.GBR_TRINCOMALEE` | 트링코말리 | 격자 추정 | 100,000 | 160,000 | user_judgment | 확대 권고 없음 |  |
| 127 | ASI | `hist1836.GBR_CHITTAGONG` | 치타공 | 격자 추정 | 2,500,000 | 3,800,000 | user_judgment | 확대 권고 없음 | 예 |
| 128 | EUR | `hist1836.PRU_WEST_PRUSSIA` | 서프로이센 | 격자 추정 | 1,000,000 | 1,400,000 | user_judgment | 확대 권고 없음 |  |
| 129 | EUR | `hist1836.FRA_FRANCHE_COMTE` | 프랑슈콩테 | 격자 추정 | 900,000 | 1,100,000 | user_judgment | 확대 권고 없음 |  |
| 130 | EUR | `hist1836.GBR_MALTA` | 몰타 | 격자 추정 | 120,000 | 120,000 | user_judgment | 확대 권고 없음 |  |
| 131 | ASI | `hist1836.GBR_SINGAPORE` | 싱가포르 | 1836년 기록 | 30,000 | 30,000 | minimal | 기존과 같음(변경 없음) |  |
| 132 | ASI | `hist1836.GBR_SYLHET` | 실헷 | 격자 추정 | 1,500,000 | 1,400,000 | user_judgment | 확대 권고 없음 | 예 |
| 133 | AFR | `hist1836.GBR_MAURITIUS` | 모리셔스 | 1836년 기록 | 100,000 | 88,500 | minimal | 사료 대기 |  |
| 134 | ASI | `hist1836.GBR_COLOMBO` | 콜롬보 | 격자 추정 | 400,000 | 640,000 | user_judgment | 확대 권고 없음 |  |
| 135 | NAO | `hist1836.USA_SOUTH_CAROLINA` | 사우스캐롤라이나 | 다른 날짜 기록 | 590,000 | 589,000 | user_judgment | 사용자 판단 |  |
| 136 | NAO | `hist1836.GBR_NOVA_SCOTIA` | 노바스코샤 | 다른 날짜 기록 | 200,000 | 200,000 | user_judgment | 사용자 판단 |  |
| 137 | AFR | `hist1836.GBR_GAMBIA` | 감비아 | 부분 추정 | 5,000 | 3,200 | user_judgment | 사용자 판단 |  |
| 138 | NAO | `hist1836.USA_ILLINOIS` | 일리노이 | 다른 날짜 기록 | 350,000 | 335,000 | user_judgment | 사용자 판단 |  |
| 139 | NAO | `hist1836.USA_CONNECTICUT` | 코네티컷 | 다른 날짜 기록 | 300,000 | 305,000 | user_judgment | 사용자 판단 |  |
| 140 | EUR | `hist1836.FRA_BRITTANY` | 브르타뉴 | 격자 추정 | 2,700,000 | 3,600,000 | user_judgment | 확대 권고 없음 |  |
| 141 | ASI | `hist1836.DEI_MAKASSAR` | 마카사르 | 격자 추정 | 400,000 | 580,000 | user_judgment | 확대 권고 없음 |  |
| 142 | NAO | `hist1836.GBR_SOUTH_AUSTRALIA` | 남오스트레일리아 | 격자 추정 | 20,000 | 13,000 | user_judgment | 확대 권고 없음 |  |
| 143 | EUR | `hist1836.FRA_PARIS` | 일드프랑스 | 격자 추정 | 1,600,000 | 2,300,000 | user_judgment | 확대 권고 없음 |  |
| 144 | EUR | `hist1836.GBR_LONDON` | 런던·홈카운티 | 격자 추정 | 2,600,000 | 3,800,000 | user_judgment | 확대 권고 없음 |  |
| 145 | ASI | `hist1836.GBR_BENGAL` | 벵골 | 격자 추정 | 18,000,000 | 14,000,000 | user_judgment | 확대 권고 없음 | 예 |
| 146 | EUR | `hist1836.FRA_LORRAINE` | 로렌 | 격자 추정 | 1,400,000 | 1,500,000 | user_judgment | 확대 권고 없음 |  |
| 147 | NAO | `hist1836.GBR_PORT_PHILLIP` | 포트필립 | 격자 추정 | 15,000 | 15,000 | user_judgment | 확대 권고 없음 |  |
| 148 | NAO | `hist1836.GBR_BAHAMAS` | 바하마 | 격자 추정 | 20,000 | 16,000 | user_judgment | 확대 권고 없음 |  |
| 149 | NAO | `hist1836.USA_NEW_HAMPSHIRE` | 뉴햄프셔 | 다른 날짜 기록 | 280,000 | 278,000 | user_judgment | 사용자 판단 |  |
| 150 | SAM | `hist1836.BRZ_GRAO_PARA` | 그랑파라 | 격자 추정 | 150,000 | 240,000 | user_judgment | 확대 권고 없음 |  |
| 151 | ASI | `hist1836.DEI_CENTRAL_JAVA` | 중부 자바 | 격자 추정 | 3,000,000 | 2,800,000 | user_judgment | 확대 권고 없음 |  |
| 152 | EUR | `hist1836.GBR_MUNSTER` | 먼스터 | 격자 추정 | 2,300,000 | 2,100,000 | user_judgment | 확대 권고 없음 |  |
| 153 | SAM | `hist1836.GBR_FALKLANDS` | 포클랜드 제도 | 격자 추정 | 1,000 | 1,700 | user_judgment | 확대 권고 없음 |  |
| 154 | NAO | `hist1836.USA_RHODE_ISLAND` | 로드아일랜드 | 다른 날짜 기록 | 100,000 | 104,000 | user_judgment | 사용자 판단 |  |
| 155 | EUR | `hist1836.FRA_GUYENNE` | 기엔 | 격자 추정 | 1,600,000 | 2,000,000 | user_judgment | 확대 권고 없음 |  |
| 156 | EUR | `hist1836.FRA_LANGUEDOC` | 랑그도크 | 격자 추정 | 1,300,000 | 1,100,000 | user_judgment | 확대 권고 없음 |  |
| 157 | NAO | `hist1836.USA_MISSISSIPPI` | 미시시피 | 다른 날짜 기록 | 270,000 | 270,000 | user_judgment | 사용자 판단 |  |
| 158 | SAM | `hist1836.BRZ_SERGIPE` | 세르지피 | 격자 추정 | 100,000 | 170,000 | user_judgment | 확대 권고 없음 |  |
| 159 | EUR | `hist1836.GBR_SCOTTISH_LOWLANDS` | 스코틀랜드 저지대 | 격자 추정 | 1,800,000 | 1,800,000 | user_judgment | 확대 권고 없음 |  |
| 160 | NAO | `hist1836.GBR_LEEWARD_ISLANDS` | 리워드 제도 | 격자 추정 | 120,000 | 71,000 | user_judgment | 확대 권고 없음 |  |
| 161 | SAM | `hist1836.BRZ_MINAS_GERAIS` | 미나스제라이스 | 격자 추정 | 800,000 | 1,200,000 | user_judgment | 확대 권고 없음 |  |
| 162 | NAO | `hist1836.USA_ARKANSAS` | 아칸소 | 다른 날짜 기록 | 70,000 | 67,900 | user_judgment | 사용자 판단 |  |
| 163 | EUR | `hist1836.GBR_LEINSTER` | 렌스터 | 격자 추정 | 1,900,000 | 2,800,000 | user_judgment | 확대 권고 없음 |  |
| 164 | EUR | `hist1836.FRA_LIMOUSIN` | 리무쟁 | 격자 추정 | 1,000,000 | 1,700,000 | user_judgment | 확대 권고 없음 |  |
| 165 | NAO | `hist1836.GBR_LOWER_CANADA` | 로어캐나다 | 다른 날짜 기록 | 600,000 | 608,000 | user_judgment | 사용자 판단 |  |
| 166 | ASI | `hist1836.DEI_YOGYAKARTA` | 욕야카르타 | 격자 추정 | 600,000 | 360,000 | user_judgment | 확대 권고 없음 |  |
| 167 | NAO | `hist1836.USA_NORTH_CAROLINA` | 노스캐롤라이나 | 다른 날짜 기록 | 750,000 | 747,000 | user_judgment | 사용자 판단 |  |
| 168 | NAO | `hist1836.USA_WISCONSIN_TERRITORY` | 위스콘신 준주 | 격자 추정 | 30,000 | 87,000 | user_judgment | 확대 권고 없음 |  |
| 169 | EUR | `hist1836.FRA_PICARDY` | 피카르디 | 격자 추정 | 1,600,000 | 1,000,000 | user_judgment | 확대 권고 없음 |  |
| 170 | NAO | `hist1836.GBR_BRITISH_HONDURAS` | 영국령 온두라스 | 격자 추정 | 5,000 | 22,000 | user_judgment | 확대 권고 없음 |  |
| 171 | SAM | `hist1836.BRZ_MATO_GROSSO` | 마투그로수 | 격자 추정 | 50,000 | 85,000 | user_judgment | 확대 권고 없음 |  |
| 172 | AFR | `hist1836.FRA_ORAN` | 오랑 | 격자 추정 | 100,000 | 110,000 | user_judgment | 확대 권고 없음 |  |
| 173 | EUR | `hist1836.PRU_RHINELAND` | 라인 주 | 격자 추정 | 1,100,000 | 2,200,000 | user_judgment | 확대 권고 없음 |  |
| 174 | EUR | `hist1836.GBR_EAST_ANGLIA` | 이스트앵글리아 | 격자 추정 | 1,200,000 | 770,000 | user_judgment | 확대 권고 없음 |  |
| 175 | SAM | `hist1836.BRZ_SAO_PAULO` | 상파울루 | 격자 추정 | 350,000 | 460,000 | user_judgment | 확대 권고 없음 |  |
| 176 | NAO | `hist1836.USA_VIRGINIA` | 버지니아 | 다른 날짜 기록 | 1,230,000 | 1,230,000 | user_judgment | 사용자 판단 |  |
| 177 | ASI | `hist1836.GBR_NORTH_WESTERN_PROVINCES` | 북서주 | 격자 추정 | 25,000,000 | 40,000,000 | user_judgment | 확대 권고 없음 | 예 |
| 178 | AFR | `hist1836.GBR_SEYCHELLES` | 세이셸 | 다른 날짜 기록 | 7,000 | 7,500 | user_judgment | 사용자 판단 |  |
