# ETS-M46-FINAL closeout R1 — 1836 주 1,295개 처리 내역 요약 (자동 생성)

`python tools/m46_1836_closeout.py --write`로 만든다. 행 전체는 `review/m46_1836_closeout_r1/state_dispositions_1836.json`(주마다 인구·자원·산업 처리와 이유, 미상은 null). 기준 main `ff7dbf9464f88dfce098ac5887a46d51f6eefcc0`.

- 주 1,295개 = 플레이(실제 연결) 178개 + 읽기 전용 1,117개
- 기존 상한(10) 초과 쌍 169개(5,056단계): 그대로 유지, 새 시설 단계 0

## 인구

| 연결 | 처리 | 주 수 |
|---|---|---:|
| 플레이 | `applied` | 3 |
| 플레이 | `isolated_review` | 175 |
| 읽기 전용 | `hold` | 1 |
| 읽기 전용 | `readonly_unchanged` | 1,116 |

## 자원

| 연결 | 처리 | 주 수 |
|---|---|---:|
| 플레이 | `added_known_undeveloped` | 2 |
| 플레이 | `hold` | 1 |
| 플레이 | `official_unchanged` | 4 |
| 플레이 | `record_only` | 1 |
| 플레이 | `unknown` | 170 |
| 읽기 전용 | `official_unchanged` | 4 |
| 읽기 전용 | `unknown` | 1,113 |

## 산업

| 연결 | 처리 | 주 수 |
|---|---|---:|
| 플레이 | `candidate_record_only` | 1 |
| 플레이 | `hold` | 1 |
| 플레이 | `no_facility` | 1 |
| 플레이 | `unchanged` | 175 |
| 읽기 전용 | `readonly_unchanged` | 1,117 |

## 이름이 나온 주

| 주 | UID | 인구 | 자원 | 산업 |
|---|---:|---|---|---|
| 모턴베이 `hist1836.GBR_MORETON_BAY` | 37335339 | `isolated_review` | `added_known_undeveloped` +ets36_goodna_ipswich | `unchanged` |
| 앨라배마 `hist1836.USA_ALABAMA` | 83603493 | `isolated_review` | `unknown` | `unchanged` |
| 부르봉섬 `hist1836.FRA_BOURBON` | 250066549 | `applied` 100,000→108,540 | `unknown` | `unchanged` |
| 미주리 `hist1836.USA_MISSOURI` | 319740525 | `isolated_review` | `record_only` | `unchanged` |
| 밴디먼스랜드 `hist1836.GBR_VAN_DIEMENS_LAND` | 421416898 | `isolated_review` | `added_known_undeveloped` +ets36_south_cape | `no_facility` |
| 말라카 `hist1836.GBR_MALACCA` | 593277528 | `isolated_review` | `unknown` | `candidate_record_only` |
| 어퍼캐나다 `hist1836.GBR_UPPER_CANADA` | 1003313560 | `applied` 370,000→374,100 | `unknown` | `unchanged` |
| 테네시 `hist1836.USA_TENNESSEE` | 1267017413 | `isolated_review` | `unknown` | `unchanged` |
| 아삼 `hist1836.GBR_ASSAM` | 1292166265 | `isolated_review` | `hold` | `unchanged` |
| 조지아 `hist1836.USA_GEORGIA` | 1340900511 | `isolated_review` | `unknown` | `unchanged` |
| 뉴펀들랜드 `hist1836.GBR_NEWFOUNDLAND` | 1435200715 | `applied` 70,000→73,700 | `unknown` | `unchanged` |
| 마리아나 제도 `hist1836.NAO.ESP_MARIANAS` | 1518607254 | `hold` | `unknown` | `readonly_unchanged` |
| 싱가포르 `hist1836.GBR_SINGAPORE` | 1547487471 | `isolated_review` | `unknown` | `unchanged` |
| 모리셔스 `hist1836.GBR_MAURITIUS` | 1561563671 | `isolated_review` | `unknown` | `hold` |
| 노스캐롤라이나 `hist1836.USA_NORTH_CAROLINA` | 2013911353 | `isolated_review` | `unknown` | `unchanged` |
