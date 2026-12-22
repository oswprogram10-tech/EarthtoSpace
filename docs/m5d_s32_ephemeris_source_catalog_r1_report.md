# M5-D S32 천체력 자료목록 R1 보고서

작업 `m5d/s32-ephemeris-source-catalog-r1`, 시작점 main `caaf5b33d36aaa1e10d5b95cabaab8a29e0b6984`, 조사일 2026-12-22.
R1.1에서 최신 main `aa336eed5cef8d515c37cc2ac2374ef006359ce7`을 반영하고 프시케 분류를 고쳤다(10절).
R1.2에서 main `8ba1a35ca2e3321f7a0bf821c50ad464af1c66e1`을 반영하고 트리톤 궤도 출처를 nep098로 고쳤다(11절).
R1.3에서 main `68f00aa05ac695bfd31a45474496a98019804ff7`을 반영하고, 해왕성계 절대 위치가 Horizons와 같다는 잘못된 설명을 고쳤다(12절).
화면·경제·저장·설정은 바꾸지 않았다. 자료의 출처 정보만 있고, 커널이나 논문 파일은 저장소에 없다.

## 1. 결론

DE440으로 날짜별 위치를 낼 수 없는 32개 천체를 1836-01-01부터 2100-12-31(TDB)까지 조사했다.

| 구분 | 뜻 | 수 | 천체 |
|---|---|---|---|
| A | 공식 외부 파일이 있으면 전 기간의 위치와 회전을 계산할 수 있음 | 26 | 위성 20개, 명왕성, 세레스, 베스타, 팔라스, 프시케, 류구 |
| B | 위치는 가능. 회전 수치는 논문에만 있고 공식 커널이 없음 | 0 | (없음. R1의 프시케는 임무 공식 PCK가 있어 A로 옮김) |
| C | 회전은 가능. 위치는 1900-01-01부터만 있음 | 1 | 베누 |
| D | 위치만 가능. 회전 방향은 모식으로 남겨야 함 | 5 | 히기에이아, 아포피스, 하우메아, 마케마케, 에리스 |

- "가능"은 공식 자료가 있다는 뜻이다. 지금 게임에서는 32개 모두 여전히 모식이다.
- 분류는 **공식 커널이 있는지**로 정한다. 회전이 "가능"이려면 회전 출처가 커널이어야 하고, 검사 코드가 이를 확인한다.
- 프시케는 공식 커널(`psyche_v01.tpc`)과 논문(Shepard 2021)의 회전 값이 서로 다르다. 이 목록은 둘 다 적기만 하고 어느 쪽을 쓸지는 정하지 않는다(10절).
- 위치 자료가 전혀 없는 천체는 없다. 위치 공백은 **베누의 1836~1899년**뿐이다.
- 소천체 11개 중 1836년이 관측 기간 안인 것은 팔라스(1804년부터)뿐이다. 베누를 뺀 나머지 9개의 1836년 위치는 거꾸로 계산한 값이다.
- 위성의 공식 궤도 파일은 관측 시작일과 마지막 날을 밝히지 않는다. 그래서 위성 위치는 어느 날짜도 "관측"으로 표시하지 않았다.

## 2. 무엇을 만들었나

- `assets/sky/s32_source_catalog.json`: 자료목록. 천체별 궤도·회전·크기의 출처, 단위, 좌표계, 중심 천체, NAIF ID, 날짜 구간, 오차, 빠진 것.
- `game/sky/source_catalog.py`: 목록을 읽고 검사하는 코드. 실행 중인 게임은 이 파일을 불러오지 않는다.
- `tests/test_sky_source_catalog.py`: ID, 중복, 날짜 구간, 분류, 원본 수치 대조 시험.

### 근거 표시 다섯 가지

| 표시 | 코드 값 | 뜻 |
|---|---|---|
| 관측 | `observed` | 기기로 잰 값을 발표한 것. 궤도에서는 출처가 밝힌 관측 기간 안이며, 관측에 맞춘 궤도로 계산한 위치다 |
| 구분 불명 | `fitted_unsplit` | 관측에 맞춘 공식 궤도지만 관측 기간을 밝히지 않음. 관측으로 표시하면 안 됨 |
| 예측 | `predicted` | 맞춘 궤도를 관측 기간 앞이나 뒤로 늘린 것 |
| 근사 | `approximate` | 가정이나 반올림이 있거나, 유효 기간이 적혀 있지 않은 공식 |
| 없음 | `none` | 쓸 수 있는 자료를 찾지 못함 |

요청한 네 가지에 "구분 불명"을 더했다. 이 칸이 없으면 위성 궤도를 관측이나 예측 중 하나로 짐작해 적어야 한다.
위성의 경계는 발견 연도와 파일 공개일로 정했다. 명왕성은 카론을 발견한 1978년을 썼다. 명왕성이 계의 질량중심에서 벗어난 정도가 카론으로 정해지기 때문이다.

## 3. 천체별 목록

궤도는 모두 ICRF, km, km/s, TDB다. "중심"은 궤도 파일의 중심 NAIF ID이며 4~9는 행성계 질량중심, 10은 태양이다.
회전 단위는 도, 도/일이고 기준 시각은 J2000.0 TDB다. 표의 크기는 반지름(km)이고, 숫자가 셋이면 세 축 반지름이다.

| 천체 | NAIF ID | 모체 / 중심 | 궤도 자료 | 위치의 근거(시작 연도) | 회전 | 크기(km) | 구분 |
|---|---|---|---|---|---|---|---|
| 포보스 `phobos` | 401 | 화성 / 4 | mar099.bsp | 1836 예측 → 1877 구분 불명 → 2025 예측 | 극·자오선·속도 전부 · 근사 (`pck00011`) | 11.08 (±0.04) · 관측 (`ssd_sat_phys`) | A |
| 데이모스 `deimos` | 402 | 화성 / 4 | mar099.bsp | 1836 예측 → 1877 구분 불명 → 2025 예측 | 극·자오선·속도 전부 · 근사 (`pck00011`) | 6.2 (±0.24) · 관측 (`ssd_sat_phys`) | A |
| 세레스 `ceres` | 2000001 | 태양 / 10 | Horizons JPL#48 | 1836 예측 → 1995 관측 → 2021 예측 | 극·자오선·속도 전부 · 관측 (`pck00011`) | 482.1 × 482.1 × 445.94 · 관측 (`dawn_ceres_v06`) | A |
| 베스타 `vesta` | 2000004 | 태양 / 10 | Horizons JPL#36 | 1836 예측 → 1950 관측 → 2021 예측 | 극·자오선·속도 전부 · 관측 (`pck00011`) | 284.62 × 277.24 × 226.33 · 관측 (`dawn_vesta_grv221108`) | A |
| 프시케 `psyche` | 2000016 | 태양 / 10 | Horizons JPL#92 | 1836 예측 → 1984 관측 → 2025 예측 | 극·자오선·속도 전부 · 근사 (`psyche_v01`, 논문 `shepard2021` 병기, 채택 미정) | 139 × 119 × 85.5 (−2/+4, −2/+3, −0.5/+2.5) · 관측 (`shepard2021`) | A |
| 팔라스 `pallas` | 2000002 | 태양 / 10 | Horizons JPL#74 | 1836 관측 → 2026 예측 | 극·자오선·속도 전부 · 근사 (`pck00011`) | 284 × 266 × 224 (±6) · 관측 (`marsset2020`) | A |
| 히기에이아 `hygiea` | 2000010 | 태양 / 10 | Horizons JPL#129 | 1836 예측 → 1849 관측 → 2026 예측 | 극·주기만 · 관측 (`vernazza2020`) | 225 × 215 × 212 (±5, ±10) · 관측 (`vernazza2020`) | D |
| 베누 `bennu` | 2101955 | 태양 / 10 | sb-101955-118_long.bsp | 1836 없음 → 1900 예측 → 1999 관측 → 2021 예측 | 극·자오선·속도 전부 · 관측 (`bennu_v17`) | 0.283065 × 0.271215 × 0.24972 · 관측 (`bennu_v17`) | C |
| 류구 `ryugu` | 2162173 | 태양 / 10 | Horizons JPL#270 | 1836 예측 → 1986 관측 → 2026 예측 | 극·자오선·속도 전부 · 관측 (`ryugu_v10`) | 0.502 × 0.502 × 0.438 (±0.002) · 관측 (`ryugu_coord_doc`) | A |
| 아포피스 `apophis` | 2099942 | 태양 / 10 | Horizons JPL#220 | 1836 예측 → 2004 관측 → 2023 예측 | 비틀거림(한 축으로 표현 불가) · 관측 (`pravec2014`) | 0.17 (±0.02) · 관측 (`brozovic2018`) | D |
| 이오 `io` | 501 | 목성 / 5 | jup365.bsp | 1836 구분 불명 → 2021 예측 | 극·자오선·속도 전부 · 근사 (`pck00011`) | 1821.49 (±0.5) · 관측 (`ssd_sat_phys`) | A |
| 유로파 `europa` | 502 | 목성 / 5 | jup365.bsp | 1836 구분 불명 → 2021 예측 | 극·자오선·속도 전부 · 근사 (`pck00011`) | 1560.8 (±0.3) · 관측 (`ssd_sat_phys`) | A |
| 가니메데 `ganymede` | 503 | 목성 / 5 | jup365.bsp | 1836 구분 불명 → 2021 예측 | 극·자오선·속도 전부 · 근사 (`pck00011`) | 2631.2 (±1.7) · 관측 (`ssd_sat_phys`) | A |
| 칼리스토 `callisto` | 504 | 목성 / 5 | jup365.bsp | 1836 구분 불명 → 2021 예측 | 극·자오선·속도 전부 · 근사 (`pck00011`) | 2410.3 (±1.5) · 관측 (`ssd_sat_phys`) | A |
| 타이탄 `titan` | 606 | 토성 / 6 | sat441.bsp | 1836 구분 불명 → 2021 예측 | 극·자오선·속도 전부 · 근사 (`pck00011`) | 2574.76 (±0.02) · 관측 (`ssd_sat_phys`) | A |
| 엔셀라두스 `enceladus` | 602 | 토성 / 6 | sat441.bsp | 1836 구분 불명 → 2021 예측 | 극·자오선·속도 전부 · 근사 (`pck00011`) | 252.1 (±0.2) · 관측 (`ssd_sat_phys`) | A |
| 레아 `rhea` | 605 | 토성 / 6 | sat441.bsp | 1836 구분 불명 → 2021 예측 | 극·자오선·속도 전부 · 근사 (`pck00011`) | 763.5 (±0.6) · 관측 (`ssd_sat_phys`) | A |
| 이아페투스 `iapetus` | 608 | 토성 / 6 | sat441.bsp | 1836 구분 불명 → 2021 예측 | 극·자오선·속도 전부 · 근사 (`pck00011`) | 734.3 (±2.8) · 관측 (`ssd_sat_phys`) | A |
| 미마스 `mimas` | 601 | 토성 / 6 | sat441.bsp | 1836 구분 불명 → 2021 예측 | 극·자오선·속도 전부 · 근사 (`pck00011`) | 198.2 (±0.4) · 관측 (`ssd_sat_phys`) | A |
| 테티스 `tethys` | 603 | 토성 / 6 | sat441.bsp | 1836 구분 불명 → 2021 예측 | 극·자오선·속도 전부 · 근사 (`pck00011`) | 531.1 (±0.6) · 관측 (`ssd_sat_phys`) | A |
| 디오네 `dione` | 604 | 토성 / 6 | sat441.bsp | 1836 구분 불명 → 2021 예측 | 극·자오선·속도 전부 · 근사 (`pck00011`) | 561.4 (±0.4) · 관측 (`ssd_sat_phys`) | A |
| 미란다 `miranda` | 705 | 천왕성 / 7 | ura184_part-3.bsp | 1836 예측 → 1948 구분 불명 → 2024 예측 | 극·자오선·속도 전부 · 근사 (`pck00011`) | 235.8 (±0.7) · 관측 (`ssd_sat_phys`) | A |
| 아리엘 `ariel` | 701 | 천왕성 / 7 | ura184_part-3.bsp | 1836 예측 → 1851 구분 불명 → 2024 예측 | 극·자오선·속도 전부 · 근사 (`pck00011`) | 578.9 (±0.6) · 관측 (`ssd_sat_phys`) | A |
| 움브리엘 `umbriel` | 702 | 천왕성 / 7 | ura184_part-3.bsp | 1836 예측 → 1851 구분 불명 → 2024 예측 | 극·자오선·속도 전부 · 근사 (`pck00011`) | 584.7 (±2.8) · 관측 (`ssd_sat_phys`) | A |
| 티타니아 `titania` | 703 | 천왕성 / 7 | ura184_part-3.bsp | 1836 구분 불명 → 2024 예측 | 극·자오선·속도 전부 · 근사 (`pck00011`) | 788.9 (±1.8) · 관측 (`ssd_sat_phys`) | A |
| 오베론 `oberon` | 704 | 천왕성 / 7 | ura184_part-3.bsp | 1836 구분 불명 → 2024 예측 | 극·자오선·속도 전부 · 근사 (`pck00011`) | 761.4 (±2.6) · 관측 (`ssd_sat_phys`) | A |
| 트리톤 `triton` | 801 | 해왕성 / 8 | nep098_part-1.bsp | 1836 예측 → 1846 구분 불명 → 2026 예측 | 극·자오선·속도 전부 · 근사 (`pck00011`) | 1352.6 (±2.4) · 관측 (`ssd_sat_phys`) | A |
| 명왕성 `pluto` | 999 | 태양 / 9 | plu060.bsp | 1836 예측 → 1978 구분 불명 → 2024 예측 | 극·자오선·속도 전부 · 근사 (`pck00011`) | 1188.3 (±1.6) · 관측 (`horizons`) | A |
| 카론 `charon` | 901 | 명왕성 / 9 | plu060.bsp | 1836 예측 → 1978 구분 불명 → 2024 예측 | 극·자오선·속도 전부 · 근사 (`pck00011`) | 606 (±0.5) · 관측 (`ssd_sat_phys`) | A |
| 하우메아 `haumea` | 2136108 | 태양 / 10 | Horizons JPL#132 | 1836 예측 → 1955 관측 → 2026 예측 | 극·주기만 · 근사 (`ortiz2017`) | 1161 × 852 × 513 (±30, ±4, ±16) · 근사 (`ortiz2017`) | D |
| 마케마케 `makemake` | 2136472 | 태양 / 10 | Horizons JPL#130 | 1836 예측 → 1955 관측 → 2026 예측 | 주기만 · 근사 (`hromakina2019`) | 717 × 717 × 711 (±7) · 근사 (`brown2013`) | D |
| 에리스 `eris` | 2136199 | 태양 / 10 | Horizons JPL#103 | 1836 예측 → 1954 관측 → 2026 예측 | 주기만 · 관측 (`bernstein2023`) | 1163 (±6) · 관측 (`sicardy2011`) | D |

소천체에는 새 8자리 NAIF ID(20000000 + 번호)도 `naif_id_extended`로 적었다. 새로 받는 파일은 이 번호를 쓸 수 있다.

### 소천체 위치의 통계 오차

Horizons가 준 1σ 값 중 가장 큰 방향(대부분 진행 방향)이다. 통계 오차일 뿐 전체 오차가 아니다.

| 천체 | 관측 기간 | 관측 수 | 1836-01-01 (km) | 2100-12-31 (km) |
|---|---|---|---|---|
| 세레스 | 1995~2021 | 1,075 | 0.537 | 0.275 |
| 베스타 | 1950~2021 | 9,451 | 103 | 52.2 |
| 프시케 | 1984~2024 | 7,401 | 163 | 76.3 |
| 팔라스 | 1804~2025 | 9,772 | 72.8 | 50.6 |
| 히기에이아 | 1849~2026 | 5,207 | 103 | 60.4 |
| 류구 | 1986~2025 | 5,124 | 236 | 9,270 |
| 아포피스 | 2004~2022 | 7,370 | 1,070,000 | 241,000 |
| 하우메아 | 1955~2026 | 6,692 | 98,500 | 44,300 |
| 마케마케 | 1955~2026 | 6,348 | 86,000 | 38,600 |
| 에리스 | 1954~2026 | 4,064 | 401,000 | 176,000 |

- 아포피스는 1836년에 약 107만 km, 2100년에 약 24만 km까지 벌어진다. 2029년에 지구를 가까이 지난다.
- 에리스, 하우메아, 마케마케는 수만~수십만 km다. 태양계 전체 화면에서는 작지만 "정확한 위치"라고 쓰면 안 된다.
- 베누는 Horizons가 오차를 주지 않는다.

## 4. 회전에서 모식으로 남는 것

| 천체 | 있는 것 | 없는 것 |
|---|---|---|
| 히기에이아 | 극(319°, −46°, ±3°), 주기 13.82559 ± 0.00005시간 | 어느 날 어느 면이 보이는지 정하는 자오선 각도 |
| 하우메아 | 고리의 극(285.1°, −10.6°)을 적도 극으로 본 값, 주기 3.915341시간 | 자오선 각도 |
| 마케마케 | 주기 22.8266시간. 11.4133시간일 가능성도 있음 | 극, 자오선 각도 |
| 에리스 | 주기 15.771 ± 0.008일 | 극, 자오선 각도. Horizons에는 옛 값 25.9시간이 남아 있음 |
| 아포피스 | 비틀거리는 회전(27.38시간과 263시간, 2012~2013년 측정) | 다른 날짜의 방향. 2029년 지구 접근 뒤의 변화도 모름 |

회전 전체가 있는 천체도 옛날로 갈수록 방향이 어긋날 수 있다. 출처가 밝힌 속도 오차만으로 단순 계산하면 1836년에 베스타 약 3.9°, 류구 약 6.0°, 프시케 약 29°다.
이 값은 `meridian_sigma_deg()`가 계산하며 발표된 값이 아니다. 나머지는 출처에 자오선 각도나 속도 오차 중 하나가 없어 계산하지 않는다.

## 5. 출처끼리 다른 값

평균을 내지 않고 모두 목록에 남겼다. 목록의 첫 번째 값을 권장한다.

- 세레스 적도 반지름: Dawn 최종 482.1 km, IAU 커널 487.3 km.
- 베스타 세 축: Dawn 중력팀 284.62 × 277.24 × 226.33 km, IAU 커널 289 × 280 × 229 km.
- 히기에이아 평균 반지름: 망원경 영상 217 ± 7 km, Horizons 203.56 km.
- 프시케: 2021년 논문의 짧은 반지름 85.5 km(임무 커널 `psyche_v01`도 같음), IAU 커널 94.5 km.
- 프시케 회전: 임무 커널은 극 (36°, 6°), 본초자오선 266.75°, 논문은 극 (36.3°, 6.1°), 본초자오선 270.4°다. 이 항목만은 **첫 번째 값을 권장하지 않는다.** 채택은 별도 회전 어댑터 작업이 정한다(10절).
- 아포피스: 레이더 지름 0.34 ± 0.04 km, 같은 논문이 인용한 적외선 추정 0.375~0.393 km.

## 6. 다음 렌더러 작업에 필요한 것

1. **위성 20개와 명왕성**: 위성 커널 6개(합계 약 4.37 GB, R1의 3.65 GB에서 트리톤 파일이 nep098_part-1로 바뀜)가 필요하다. 파일 머리말을 직접 읽어 확인한 결과 모두 SPK 2형, ICRF라서 `game/sky/daf.py`가 이미 지원하는 형식이다. 실제 파일로 읽어 보지는 않았다.
2. **천왕성 위성**: `ura184_part-3.bsp`는 DE442로 만들었다. 큰 위성 5개(701–705)의 궤도 해는 파일 안 구간 이름대로 URA182.21(2024-05-21 작성, Jacobson & Park 2025)이고, 파일 이름의 URA184는 작은 위성 갱신을 함께 담은 배포판 이름이다(R5 정정). DE440의 천왕성계 중심에 더하면 두 자료가 섞인다. 차이는 재지 않았다.
3. **소천체 10개**(베누 제외): Horizons에서 SPK를 새로 만들어야 한다. 이 파일은 차분표 형식이라 현재 읽기 코드로는 못 읽는다. 읽기 코드를 추가하거나 승인된 변환 절차를 정해야 한다. 생성 요청은 하지 않았고, 1836년과 2100년의 벡터가 나오는 것만 확인했다.
4. **세레스·팔라스·베스타·히기에이아·프시케의 대안**: NAIF의 `codes_300ast_20100725.bsp`가 전 기간을 담지만 2010년 자료, DE405 기준, 13형이라 역시 현재 코드로 못 읽는다.
5. **팔라스**: `pck00011.tpc`에 회전은 있고 반지름이 없다. 현재 `IauModel`은 반지름이 없으면 거부하므로 크기를 따로 넣는 처리가 필요하다.
6. **류구**: 회전 파일 `ryugu_v10.tpc`는 JAXA 서버에 있다. 이 환경에서 접속할 수 없어 열지 않았고, NASA PDS 문서에 인쇄된 값을 적었다.
7. **베누**: 장기 궤도 파일은 반나절짜리 구간이 매우 많다. 현재 코드로 여는 속도는 재지 않았다.

모든 외부 파일의 재배포 상태는 `NOT_APPROVED`다. 설치는 나중에 승인된 로컬 설치와 검수로 한다.

## 7. 확인한 방법

- 새 시험 43개 통과(Linux). 그중 1개는 실제 `pck00011.tpc`가 있을 때만 돌며, 회전 수치 24개 천체와 반지름을 원본과 하나씩 대조한다. 파일이 없으면 건너뛴다.
- 저장소 ID 대조: 지도 목록 27개 + 소행성 목록 5개 = 32개. 기존 날짜 하늘의 10개와 겹치지 않고 합이 42개다. 한국어 이름과 순서도 화면의 목록과 같다.
- 일부러 망가뜨린 목록 30가지(중복 ID, 잘못된 중심, 날짜 구멍, 관측 기간 밖을 "관측"으로 표시, 커널 범위 밖 사용 등)를 모두 잡아낸다.
- 빠른 시험 전체 2,637개: 2,543개 통과, 94개 건너뜀. 이 중 4개는 동시에 돌릴 때 실패했고 단독으로 다시 돌려 통과했다(시간 제한이 있는 시험). 느린 시험 11개는 돌리지 않았다.
- 기존 파일은 하나도 고치지 않았고, 게임 코드가 이 목록을 불러오지 않는지도 시험으로 확인한다.

## 8. 미검증·한계

- 대용량 커널은 내려받지 않았다. 위성 커널 6개와 소행성 커널 1개는 구간 목록 전체를, 베누 파일은 앞 200개와 마지막 10개 구간만 읽었다.
- 크기와 회전 논문은 천체마다 대표 자료를 골랐다. 이후 나온 모든 논문을 훑은 것은 아니다. 읽은 범위는 자료별 `read`에 적었다(초록만 읽은 것도 있음).
- 하우메아·에리스·마케마케는 위성이 있어 계의 질량중심과 본체가 다를 수 있다. 이 차이는 확인하지 않았다.
- Horizons의 소천체 궤도는 새 관측이 들어오면 바뀐다. 목록의 해 번호(`JPL#…`)는 조사일 기준이다.
- Windows와 설치본은 확인하지 않았다. `assets` 폴더가 통째로 설치본에 들어가므로 JSON 파일 하나(약 97 KB)가 추가된다.
- R1에서는 `docs/HANDOFF.md`를 고치지 않았다. R1.1에서 최신 main을 합친 뒤, main의 HANDOFF 내용을 그대로 두고 이 작업의 한 줄만 맨 위에 더했다.

## 9. 출처

| 키 | 주소 | 문헌 | 읽은 범위 |
|---|---|---|---|
| `spk_mar099` | <https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/satellites/mar099.bsp> | Brozovic, Jacobson & Park 2025, AJ 170, 1; https://doi.org/10.3847/1538-3881/addab4 | file header only (segment list by HTTP range, no ephemeris data) |
| `spk_jup365` | <https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/satellites/jup365.bsp> | Jacobson 2021 (JPL internal, listed at https://ssd.jpl.nasa.gov/sats/ephem/files.html) | file header only (segment list by HTTP range, no ephemeris data) |
| `spk_sat441` | <https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/satellites/sat441.bsp> | Jacobson 2022, AJ 164, 199; https://doi.org/10.3847/1538-3881/ac90c9 | file header only (segment list by HTTP range, no ephemeris data) |
| `spk_ura184_part3` | <https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/satellites/ura184_part-3.bsp> | URA182 (Jacobson & Park 2025, AJ 169(2):65-82) in the URA184 part-3 file (Brozovic 2025, listed at https://ssd.jpl.nasa.gov/sats/ephem/files.html) | file header only (segment list by HTTP range, no ephemeris data) |
| `spk_nep098_part1` | <https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/satellites/nep098_part-1.bsp> | Brozovic & Jacobson 2026, NEP098 (Horizons/NAIF 전달, https://ssd.jpl.nasa.gov/sats/ephem/files.html); NAIF 병합 2026-07-13 | 구간 목록과 시험 시각 10개에 필요한 레코드만 HTTP 범위 읽기; .cmt·.mrg 전체 |
| `spk_nep097` | <https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/satellites/nep097.bsp> | Brozovic & Jacobson 2022, AJ 163, 241 (irregular moons); Jacobson 2009, AJ 137, 4322 (Triton); list at https://ssd.jpl.nasa.gov/sats/ephem/files.html | file header only (segment list by HTTP range, no ephemeris data) |
| `spk_plu060` | <https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/satellites/plu060.bsp> | Brozovic & Jacobson 2024, AJ 167, 256; https://doi.org/10.3847/1538-3881/ad39f0 | file header only (segment list by HTTP range, no ephemeris data) |
| `spk_codes_300ast` | <https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/asteroids/codes_300ast_20100725.bsp> | J. Baer, CODES, described in the .cmt file next to the kernel | file header only (segment list by HTTP range, no ephemeris data) |
| `spk_bennu_long` | <https://ssd.jpl.nasa.gov/ftp/xfr/sb-101955-118_long.bsp> | Farnocchia et al. 2021, Icarus 369, 114594; https://doi.org/10.1016/j.icarus.2021.114594 | file header only (first 200 and last 10 of the segment list by HTTP range, no ephemeris data) |
| `horizons` | <https://ssd.jpl.nasa.gov/api/horizons.api> | https://ssd.jpl.nasa.gov/horizons/manual.html | vectors requested at both ends of the window; manual read |
| `pck00011` | <https://naif.jpl.nasa.gov/pub/naif/generic_kernels/pck/pck00011.tpc> | Archinal et al. 2018 (IAU WGCCRE 2015), Celest. Mech. Dyn. Astr. 130, 22; https://doi.org/10.1007/s10569-017-9805-5 | full text |
| `dawn_ceres_v06` | <https://naif.jpl.nasa.gov/pub/naif/pds/data/dawn-m_a-spice-6-v1.0/dawnsp_1000/data/pck/dawn_ceres_v06.tpc> | Label: final official constants for Ceres produced by the project | full text |
| `dawn_vesta_v06` | <https://naif.jpl.nasa.gov/pub/naif/pds/data/dawn-m_a-spice-6-v1.0/dawnsp_1000/data/pck/dawn_vesta_v06.tpc> | Rotation rate 0.222588677 +/- 0.000000009 day/rev, pole +/-0.03 deg (3 sigma), as quoted in the file | full text |
| `dawn_vesta_grv221108` | <https://naif.jpl.nasa.gov/pub/naif/pds/data/dawn-m_a-spice-6-v1.0/dawnsp_1000/data/pck/dawn_vesta_grv221108_v1.tpc> | Dawn gravity team constants, consistent with the November 2022 Vesta shape kernels | full text |
| `bennu_v17` | <https://naif.jpl.nasa.gov/pub/naif/pds/pds4/orex/orex_spice/spice_kernels/pck/bennu_v17.tpc> | Version 1.7, FDS/navigation pole solution, shape model v042 | full text |
| `ryugu_v10` | <https://data.darts.isas.jaxa.jp/pub/pds4/data/hyb2/hyb2_spice/spice_kernels/pck/ryugu_v10.tpc> | Values printed in Ryugu Coordinate System Description, table 1 and 2 | not opened (host not allowed here); values from ryugu_coord_doc, which prints them |
| `ryugu_coord_doc` | <https://sbnarchive.psi.edu/pds4/hayabusa2/hyb2_V2.0/document/Ryugu_Coordinate_System_Description.pdf> | Updated 17-Nov-2020; Watanabe et al. 2019, Science 364, 268; https://doi.org/10.1126/science.aav8032 | full text |
| `ssd_sat_phys` | <https://ssd.jpl.nasa.gov/sats/phys_par/> |  | full table |
| `ssd_sat_discovery` | <https://ssd.jpl.nasa.gov/sats/discovery.html> |  | full table |
| `naif_ids` | <https://naif.jpl.nasa.gov/pub/naif/toolkit_docs/C/req/naif_ids.html> |  | full text |
| `marsset2020` | <https://doi.org/10.1038/s41550-019-1007-5> | Marsset et al. 2020, Nature Astronomy 4, 569; author copy https://par.nsf.gov/servlets/purl/10299088 | main text |
| `vernazza2020` | <https://doi.org/10.1038/s41550-019-0915-8> | Vernazza et al., Nature Astronomy (online 2019-10-28); author copy https://www.eso.org/public/archives/releases/sciencepapers/eso1918/eso1918a.pdf | main text |
| `shepard2021` | <https://doi.org/10.3847/PSJ/abfdba> | Shepard et al. 2021, PSJ 2, 125; https://arxiv.org/abs/2110.03635 | full text |
| `pravec2014` | <https://doi.org/10.1016/j.icarus.2014.01.026> | Pravec et al. 2014, Icarus 233, 48; author copy https://astro.troja.mff.cuni.cz/davok/papers/apophis_Icarus2014.pdf | abstract and first sections |
| `brozovic2018` | <https://doi.org/10.1016/j.icarus.2017.08.032> | Brozovic et al. 2018, Icarus 300, 115; https://echo.jpl.nasa.gov/asteroids/brozovic.etal.apophis.2018.pdf | abstract and size/spin sections |
| `ortiz2017` | <https://doi.org/10.1038/nature24051> | Ortiz et al. 2017, Nature 550, 219; https://arxiv.org/abs/2006.03113 | main text and methods (search) |
| `brown2013` | <https://arxiv.org/abs/1304.1041> | Brown 2013, arXiv:1304.1041 | abstract |
| `hromakina2019` | <https://doi.org/10.1051/0004-6361/201935274> | Hromakina et al. 2019, A&A 625, A46; https://arxiv.org/abs/1904.03679 | abstract and results |
| `sicardy2011` | <https://doi.org/10.1038/nature10550> | Sicardy et al. 2011, Nature 478, 493 | abstract |
| `bernstein2023` | <https://arxiv.org/abs/2303.13445> | Bernstein et al. 2023, PSJ; arXiv:2303.13445 | abstract and results |
| `szakats2023` | <https://arxiv.org/abs/2211.07987> | Szakats et al. 2023, A&A 669, L3; arXiv:2211.07987 | abstract and results |

## 10. R1.1 수정: 프시케 임무 공식 PCK (2026-12-22)

**보류 이유(독립 Windows 검수, PR #41 `b6cdb5d`)**: 프시케의 임무 공식 PCK가 목록에 빠져 있었다. 그래서 R1은 프시케를 "회전은 논문에만 있음(B)"으로 잘못 분류했다.

**확인한 두 출처** (두 파일 모두 직접 열어 읽었다. 저장소에는 넣지 않았다):

| | 임무 공식 커널 `psyche_v01` | 논문 `shepard2021` |
|---|---|---|
| 주소 | <https://naif.jpl.nasa.gov/pub/naif/PSYCHE/kernels/pck/psyche_v01.tpc> | <https://doi.org/10.3847/PSJ/abfdba> (표 3) |
| 판·날짜 | 0.1판, 2023-01-18 (서버 수정일 2023-01-18 20:11 GMT), 5,020바이트, SHA-256 `db3022d9…7dad56` | Shepard et al. 2021, PSJ 2, 125 |
| 극 (적경, 적위) | (36.0°, 6.0°) | (36.3°, +6.1°) ± 2° |
| 본초자오선 W0 | 266.75° | 270.4° |
| 회전 속도 | 2059.12942677 °/일 | 2059.129427 °/일 (주기 4.195948 ± 0.000001시간에서 계산) |
| 좌표계 | J2000(EME2000) 적도. 커널 설명: 논문의 황도 값을 J2000으로 돌리고 1° 단위로 반올림 | J2000 적도. 저자가 황도 극 (36°, −8°)을 IAU 형식으로 바꿈 |
| 기준 시각 | J2000.0 TDB (PCK 관례) | J2000.0 TDB (W0을 이 시각으로 명시) |
| 몸체 좌표 | `PSYCHE_FIXED` (class 2, ID 2000016), +Z 북극, +X 본초자오선 | 2021년 형상 모델의 긴 축이 본초자오선 |
| 쓸 이유 | 공식 임무 커널. 임무의 SPICE 자료가 이 값을 쓴다 | 오차가 있는 심사 논문 값. 반올림하지 않았고 W0이 2021년 형상과 맞는다 |
| 망설일 이유 | 극을 1° 단위로 반올림했다. W0 266.75°는 0.0판(2017년 레이더 형상 맞춤)에서 그대로 가져왔고, 2021년 형상으로 다시 맞췄다는 말이 없다. 오차를 적지 않았다 | 커널이 아니다. 임무 커널과 값이 다르다 |

- **차이**: 본초자오선 3.65°(J2000 기준), 두 속도로 계산하면 1836-01-01에 3.636°, 2100-12-31에 3.658°다. 극은 0.31° 떨어져 있어 논문의 극 오차(2°) 안이다. 본초자오선 차이는 측정 오차가 아니라 "경도 0°를 어디로 잡았나"가 다른 것이다. 0.0판 W0은 2017년 형상, 논문 W0은 2021년 형상이 기준이다.
- **반지름**: 커널 139 × 119 × 85.5 km는 논문 값의 절반과 같다. 크기 목록에 커널 값도 함께 적었다.
- NAIF Psyche PCK 폴더에는 `psyche_v00.tpc`, `psyche_v01.tpc`뿐이다(2026-12-22 기준). 임무 FK(`psyche_fk_v10.tf` 등)는 열지 않았다.

**무엇을 바꿨나**:
- `assets/sky/s32_source_catalog.json`
  - 출처 `psyche_v01`을 추가했다(주소, 크기, SHA-256, 날짜, 판, 각 값의 출처).
  - 프시케의 회전 출처를 커널로 바꾸고 커널의 `\begindata` 값을 적었다. 극을 반올림했으므로 근거는 "근사"다.
  - 논문 값은 `alternates`에 원래 숫자 그대로 남겼다.
  - 새 `selection` 기록에 두 후보의 좌표계·기준 시각·몸체 좌표·쓸 이유·망설일 이유와 차이를 적었다. `adopted`는 비워 두었다(null, `not_decided`).
  - 회전 오차는 커널에 없어서 논문 값(sigma_source `shepard2021`)을 그대로 쓴다. 그래서 1836년 자오선 오차 계산(약 29°)도 바뀌지 않는다.
  - 분류: 위치+회전 가능 26, 논문 회전 0, 1900년부터 1, 위치만 5(25/1/1/5 → 26/0/1/5).
- `game/sky/source_catalog.py`
  - 분류를 공식 커널 존재로 검사한다. 회전이 "full"이면 출처가 커널이어야 하고, "paper_values"면 논문이어야 한다.
  - `selection`이 있으면 다음을 검사한다: 채택하지 않을 것, 후보 = 회전 출처 + 대안(각 한 번), 후보마다 여섯 칸, 차이 기재.
  - 실행 중인 게임은 여전히 이 파일을 읽지 않는다.
- `tests/test_sky_source_catalog.py`
  - 분류 26/0/1/5를 확인하고, "가능"의 회전 출처가 모두 커널인지 확인한다.
  - 프시케의 두 출처 값이 원래 숫자 그대로인지, 채택이 없는지, 후보별 J2000·TDB 기재와 차이 3.65°를 확인한다.
  - 망가뜨린 목록 5가지를 추가했다: 채택 기재, 후보 누락, 기준 시각 누락, 논문을 회전 출처로 둔 A, 문서를 회전 출처로 둔 류구.
  - 실제 `psyche_v01.tpc`가 있을 때만 도는 시험을 추가했다. 크기·SHA-256·회전·반지름을 원본과 대조하며, 파일이 없으면 건너뛴다.

**어떻게 확인했나**:
- 시험 50개를 모았다: 48 통과, 실제 커널이 있어야 하는 2개는 건너뜀. 원래 시험 43개는 그대로 있고, 분류 시험(`test_outcome_groups`)만 기대값을 26/0/1/5로 바꿨다.
- 작업 폴더 밖 임시 폴더에 실제 `psyche_v01.tpc`(5,020바이트)와 `pck00011.tpc`(131,226바이트, SHA-256이 목록과 같음)를 받아 두 시험을 돌렸다: 2/2 통과. `pck00011`과 대조한 천체는 여전히 24개다.
- 궤도 자료(Horizons 해, 날짜 구간, 오차)는 바꾸지 않았다.
- 미검증: Windows와 설치본, 임무 FK. 회전 모델 채택은 별도 어댑터 작업의 몫이라 이 브랜치에서 하지 않았다.

| 키 | 주소 | 문헌 | 읽은 범위 |
|---|---|---|---|
| `psyche_v01` | <https://naif.jpl.nasa.gov/pub/naif/PSYCHE/kernels/pck/psyche_v01.tpc> | Psyche Project Planetary Constants and Models Document Rev. C (커널 설명); W0은 Shepard et al. 2017, Icarus 281 | full text |

## 11. R1.2 수정: 트리톤 궤도 출처 nep097 → nep098 (2026-12-22)

**보류 이유(독립 Windows 실제 어댑터)**: 트리톤의 nep097 위치가 Horizons 기준표(출처 이름 `nep098_merged`)와 맞지 않았다. 같은 nep097을 CSPICE와 비교한 상대 위치는 2.91e-11 km로 같았지만, Horizons와는 성분 최대 886.210 km, 절대거리 2,899.605 km, 2035년 시작에서도 성분 131.717 km 차이가 났다.

**공식 출처 대조** (2026-12-22, 작은 텍스트 파일만 전체로 읽음):

| 확인 항목 | nep098 (새 해) | nep097 (R1의 출처) |
|---|---|---|
| NAIF 공개 파일 | `nep098_part-1.bsp` (2026-07-13, 821,838,848바이트) | `nep097.bsp` (2022-04-10, 105,262,080바이트) |
| MD5 (`aa_checksums.txt`) | `e83c4bf7d362822d35fd6159f4f3a319` | `937e05462aac5e34cb5cfddae6c99199` |
| 담긴 대상 (`aa_summaries.txt`) | 801·802·803·899 (모두 기준 8), 그리고 8·10·3·399 | 801·899 (기준 8), 그리고 8·10·3·399 |
| 기간 | 1800-01-01 ~ 2199-12-31 TDB (게임 기간 1836~2100 포함) | 1600-01-10 ~ 2399-12-31 TDB |
| 행성 천체력 | DE442 | DE440 |
| 원본 | JPL SSD `nep098.bsp` (2026-07-08, 4.01 GB), "Integrated orbits - Fit to Earthbased data" | — |
| 관측/예측 | 관측 기간을 밝히지 않음 → 1846~2026-07-08 "구분 불명", 그 뒤 "예측" | 같은 방식, 2022-04-10까지 구분 불명 |
| 권한 | NAIF 공개 폴더, 재배포는 목록 전체와 같이 `NOT_APPROVED` | 같음 |

- `_part-N`은 기간이 아니라 **위성 묶음**을 나눈 것이다. part-1이 트리톤을 담고, 세 파일 모두 1800~2199년 전체를 덮는다.
- SSD 위성 파일 목록(files.html)에 NEP098이 "Delivery of ephemerides for inner satellites of Neptune and Triton"(Brozović & Jacobson 2026)으로 올라 있다. Horizons는 지금 이 해를 `nep098_merged`라는 이름으로 쓴다.

**같은 판인지 확인**:
- `tools/sky_spk_range_compare.py`(새 개발 도구, 네트워크 필요): 공식 커널에서 필요한 레코드 몇 KB만 범위 요청으로 읽어 NumPy로 계산한다. 같은 시각의 Horizons 값과 비교한다. 시각은 저장소 기준표(`tests/data/sky/horizons_vectors.json`)의 10개다.
- **nep098_part-1 − Horizons**: 트리톤(801 기준 8) 성분 최대 5.8e-11 km, 해왕성(899 기준 8) 1.4e-14 km, 트리톤−해왕성 1.2e-10 km. 같은 해다.
- **nep097 − Horizons**: 트리톤 성분 최대 800.219 km(거리 1,005.4 km), 2035년 시작 131.717 km. 보고하신 2035 값을 그대로 재현했다. 성분 886.210 km와 절대거리 2,899.605 km는 이 10개 시각에는 나오지 않았다. 어댑터가 다른 시각을 쓰거나, 절대 위치에 질량중심 차이(아래)가 섞였을 수 있다. 미확인이다.
- **질량중심 8**: nep098 파일에 들어 있는 DE442 값과 `de440.bsp`가 최대 2,294.5 km 다르다. Horizons에 질량중심 8만 물으면 DE441로 답하고, 이 시각들에서 DE440과 0.000 km 같다. 그러나 Horizons의 트리톤·해왕성 **절대 위치**는 DE442 질량중심 위에 있다(12절).
- 저장소 기준표의 899−8 값은 오늘 Horizons 값과 0 km 차이다. 기준표·허용치는 바꾸지 않았다.

**무엇을 바꿨나**:
- 자료목록: 트리톤 궤도 출처를 `spk_nep098_part1`로 바꿨다.
  - 해 `nep098`(2026-07-08), 구간을 2026-07-08까지 구분 불명, 그 뒤 예측으로 고쳤다.
  - 연결 방법: DE440의 질량중심 8을 더하고, 파일 안의 DE442 값은 쓰지 않는다. 게임 안의 일관성을 위한 선택이다(12절).
  - 출처 기록에 같은 판 확인 결과(`same_version_check`)를 넣었다.
  - nep097은 출처가 분명한 대안으로 남기고, 측정한 차이를 적었다.
- 시험: 트리톤 출처·MD5·기간·DE442, 기준표가 `nep098_merged`인지, 확인 시각이 기준표의 10개와 같은지, 차이가 1e-6 km 미만인지, nep097 차이 기재를 확인한다(네트워크 없이).
- 위성 커널 합계는 약 3.65 GB에서 4.37 GB로 바뀌었다. 분류 26/0/1/5와 Psyche R1.1 내용은 그대로다.

**다음 어댑터 통합에 필요한 것** (이 브랜치에서는 하지 않음):
1. 트리톤과 해왕성(801·899, 기준 8)은 `nep098_part-1.bsp`에서 읽는다. 파일은 821,838,848바이트, MD5 `e83c4bf7…3f3a319`다.
2. 질량중심 8은 `de440.bsp`에서 가져온다. part-1에 함께 든 DE442의 8·10·3·399는 쓰지 않는다. 이미 DE440으로 놓는 10개 천체와 맞추기 위한 선택이며, **Horizons의 절대 위치와 같아지지는 않는다**(최대 2,294.503 km 차이, 12절).
3. 어댑터의 nep097 결과는 "다른 해"로 따로 보관한다. 기준표 비교에는 nep098을 쓴다.
4. 이 브랜치는 Linux에서 원격 범위 읽기로만 확인했다. Windows 실제 어댑터에서 nep098_part-1로 같은 10개 시각을 다시 재는 것은 미검증이다.

## 12. R1.3 수정: 해왕성계 절대 위치의 기준 설명 (2026-12-22)

**보류 이유(독립 Windows 검수, `970537d`)**: 프시케와 nep098 상대 위치는 통과했다. 다만 목록과 이 보고서가 "nep098의 상대 위치 + DE440의 질량중심 8 = Horizons와 같은 연결"이라고 적었는데, 이것이 틀렸다.

**왜 틀렸나**: Horizons는 무엇을 묻는지에 따라 해왕성계 질량중심(8)을 다르게 쓴다.

| Horizons에 묻는 것 | 쓰이는 질량중심 8 | Horizons와의 최대 거리: DE442로 더할 때 | DE440으로 더할 때 |
|---|---|---|---|
| 8 (태양계 질량중심 기준) | DE441. DE440과 같음 | 2,294.503 km | 9.8e-7 km |
| 트리톤 801 | nep098에 든 DE442 | 1.066e-6 km | 2,294.503 km |
| 해왕성 중심 899 | nep098에 든 DE442 | 1.066e-6 km | 2,294.503 km |

R1.2는 첫 줄만 재고 나머지도 같다고 적었다. 이번에 801과 899의 절대 위치를 Horizons에 직접 물어 확인했다.

시각별 DE440 연결의 차이(km, 801과 899가 같음):

| 시작 | 0주 | 26주 | 2100년 말 |
|---|---|---|---|
| 1836 | 2,294.140 | 2,294.503 | 2,222.162 |
| 1957 | 148.320 | 146.945 | 2,222.049 |
| 2035 | 516.542 | 527.932 | 2,222.012 |

나머지 한 시각(2035 시작, 2100년 1주)은 2,204.947 km다.

**DE440을 계속 쓰는 이유**: 게임이 이미 DE440으로 놓는 태양·8행성·달과 기준을 맞추기 위해서다. Horizons의 절대 위치와 같아서가 아니다. 트리톤과 해왕성이 함께 같은 만큼 옮겨지므로 둘의 상대 위치는 어느 쪽이든 같다.

**무엇을 바꿨나**
- 자료목록: 틀린 두 문장을 고치고, 직접 잰 값을 `absolute_check`에 넣었다.
- `tools/sky_spk_range_compare.py`: Horizons의 `801@0`, `899@0`, `8@0`을 두 기준과 직접 비교한다.
- 시험: 상대 위치 확인과 절대 위치 확인을 따로 검사하고, 절대 위치가 Horizons와 같다고 적으면 실패한다. 대조 계산은 네트워크 없이도 검사한다.
- 바꾸지 않은 것: 기준표, 허용치, 상대 위치 판정, 출처 파일, 권리 상태, 게임 기본값, 회전 어댑터 브랜치.

**어댑터가 지킬 것**
- 801·899의 **상대 위치**(기준 8, 또는 서로)는 Horizons와 바로 비교한다.
- **절대 위치**(기준 0)를 비교할 때 DE440 연결의 위 차이는 읽기 오류가 아니다. 절대값까지 검사하려면 DE442의 질량중심 8로 더한 값을 비교한다. 이 차이를 덮으려고 허용치를 늘리면 안 된다.

**아직 하지 않은 것**
- `nep098_part-1.bsp` 전체 내려받기와 전체 해시 확인: **NOT_RUN**. 필요한 레코드만 범위 요청으로 읽었고, MD5는 NAIF 목록의 값이다.
- R1.2에 적은 nep097의 절대거리 2,899.605 km는 여전히 **미확인**이다. 같은 10개 시각에서 nep097에 DE440 기준을 더하면 Horizons와 최대 2,711.596 km다. 기준 차이가 섞였을 수 있지만 그 값은 재현되지 않았다.
- 다른 행성 위성의 절대 위치 기준은 재지 않았다. 천왕성 위성 파일도 DE442로 만들어져 비슷한 차이가 있을 수 있다(6절 2번).
