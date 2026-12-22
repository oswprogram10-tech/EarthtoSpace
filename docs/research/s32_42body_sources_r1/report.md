# S32 42천체 1836–2100 날짜 자료 출처 조사 R1 (연구 전용)

- 브랜치: `research/s32-42body-dated-sources-r1` (origin/main `e0038df`에서 분기). 검토 전용이며 PR, main 병합, 제품 코드, registry, ON 전환, 배포는 하지 않았다.
- R4 브랜치(`m5d/s32-ephemeris-adapter-r4`, `2f7545bf`)는 건드리지 않았다. 어댑터 통합은 다른 작업이 맡는다.
- 이 폴더의 변경은 보고서, 연구 스크립트 5개, 증거 JSON 6개뿐이다. 게임, 테스트, 저장, 해시, 자료목록(`assets/sky/s32_source_catalog.json`)은 바꾸지 않았다.
- 조사일: 2026-12-22 (UTC).

## 0. 지킨 것

**대형 파일은 받지 않았다.** 대형 커널 13개를 내려받거나 첨부하지 않았다.
- 크기와 체크섬은 HTTP 헤더(HEAD)와 NAIF가 공개한 `aa_checksums.txt`, `aa_summaries.txt`로 확인했다.
- 구간은 DAF 파일 머리의 구간 목록만 HTTP range로 읽었다.
- 위치 비교는 시각마다 체비셰프 레코드 1개만 range로 읽었다(수 KB).

**작은 문서는 내려받았다.** 내려받은 것은 다음뿐이고, 저장소에는 넣지 않았다.
- `pck00011.tpc`(131 KB 텍스트)
- SB441 IOM PDF(0.99 MB)
- NAIF 규칙과 크레딧 HTML
- SSD 위성 목록 HTML
- 위성 커널의 `.cmt`, `.mrg` 주석

**그 밖에 지킨 것**
- 제3자 개인정보는 모으지 않았다.
- 출처 활성화도 하지 않았다. 어떤 커널도 게임에 연결하지 않았다.
- 계산값(적분·보간·예측)은 "관측"이라고 쓰지 않았다. §5에 따로 나눴다.

## 1. 결론 요약

**42천체의 범위.** 기본 10개는 DE440에 들어 있다(태양, 수성, 금성, 지구, 달, 화성계, 목성계, 토성계, 천왕성계, 해왕성계). 자료목록의 32개를 더하면 42개다.

**독립 검수가 이미 본 14개.** 기본 10개에 트리톤, 베누, 명왕성, 카론을 더한 14개다.
- 트리톤(NEP098)은 실행하지 않았다(NOT_RUN).
- 베누는 1900년 이전 자료가 없다.
- 명왕성과 카론은 부분 파일 HOLD 상태다.

**나머지 28개를 공식 자료로 나누면 아래와 같다.** "전 구간"은 [1836-01-01, 2101-01-01) 전체를 말한다.

| 분류 | 개수 | 천체 | 근거 |
|---|---|---|---|
| 공식 고정 커널이 전 구간을 덮음 | 26 | 포보스, 데이모스 | 공식 파일 머리의 천체별 구간 목록에 빈틈이 없다. 위성 18개는 Horizons와 1e-9 km 이내로 같다. |
| | | 이오, 유로파, 가니메데, 칼리스토 | |
| | | 미마스, 엔켈라두스, 테티스, 디오네, 레아, 타이탄, 이아페투스 | |
| | | 미란다, 아리엘, 움브리엘, 티타니아, 오베론 | |
| | | 세레스, 팔라스, 베스타, 히기에이아, 프시케 | |
| | | 하우메아, 마케마케, 에리스 | |
| 일부 구간만 | 2 | 류구 2014–2050, 아포피스 2021–2050 | 그 밖의 연도는 고정 공식 파일이 없다. Horizons 요청 생성만 된다. |
| 출처 없음 | 0 | (해당 없음) | |

**14개 쪽 결과**
- 베누: 1900-01-01 ~ 2135-10-01은 공식 파일이 있다. 1836-01-01 ~ 1900-01-01은 공식 출처가 없다.
  - Horizons가 직접 "No ephemeris … prior to A.D. 1900-JAN-02"라고 답한다.
  - 다른 장기 공식 출처는 찾지 못했다(§4.6).
- 트리톤: NEP098 공식 파일 `nep098_part-1.bsp`에 정상으로 접근된다(HTTP 200, 821,838,848 B, NAIF md5 일치). 실제 구간은 1800-01-01 ~ 2199-12-31이다.
- 명왕성과 카론: PLU060 1800-01-02 ~ 2199-12-30. 빈틈이 없다.

**이번에 새로 찾은 것**
- 공식 소행성 섭동체 커널 `sb441-n16.bsp`와 `sb441-n373s.bsp`(JPL SSD, DE441용)에 소행성 5개와 왜행성 3개가 고정 파일로 들어 있다. 하우메아, 마케마케, 에리스는 `n373s`에만 있다.
- 자료목록은 이 8개를 Horizons(요청할 때마다 생성)로 적어 두었다. 같은 날짜에 다시 만들 수 있는 고정 파일 출처가 있다는 점이 정확도 면에서 개선이다.

**자료목록의 오류 1건.** 천왕성 큰 위성 5개의 궤도 해는 URA184가 아니라 URA182다(§4.2).

## 2. 42천체 표

### 읽는 법

**위치 기준**
- "중심"은 천체 자체의 중심이다.
- "질량중심 N"은 행성계 질량중심이고, 행성 중심과의 차이 한계를 km로 적었다(`game/sky/provider.py`의 BODIES).
- 위성은 "모행성계 질량중심 기준"이고, 소행성과 왜행성은 "태양(10) 기준"이다.

**판정**
- 전체: 1836–2101 전 구간이 공식 고정 커널의 천체별 구간으로 빈틈없이 덮인다.
- 부분: 일부 구간만 덮인다.

**바이트와 해시**
- 확인됨: NAIF `aa_checksums` md5 또는 저장소 manifest SHA-256과 일치.
- HEAD만: 크기만 확인했고 공개 체크섬이 없다.

전체 열은 `bodies_42.json`에 있다(스크립트 `build_table.py`가 자료목록과 증거 JSON에서 그대로 옮긴다).

### 기본 10개 (DE440)

| 천체 | NAIF | 위치 기준 | 궤도 자료 | 공식 범위 | 판정 | 회전 |
|---|---|---|---|---|---|---|
| 태양 | 10 | 중심 | `de440.bsp` (SHA-256 고정, 119,799,808 B) | 1549-12-31 ~ 2650-01-25 | 전체 | pck00011 IAU |
| 수성 | 199 | 중심 | DE440 | 같음 | 전체 | pck00011 |
| 금성 | 299 | 중심 | DE440 | 같음 | 전체 | pck00011 |
| 지구 | 399 | 중심 | DE440 | 같음 | 전체 | 게임은 GMST. IAU_EARTH는 NAIF가 150″ 이상 오차라고 경고. ITRF93 bpc는 1962–2126, 개발 비교 전용 |
| 달 | 301 | 중심 | DE440 | 같음 | 전체 | `moon_pa_de440_200625.bpc` 1549–2650 |
| 화성 | 499 | 질량중심 4 (≤0.001 km) | DE440 | 같음 | 전체 | pck00011 |
| 목성 | 599 | 질량중심 5 (≤221 km) | DE440 | 같음 | 전체 | pck00011 |
| 토성 | 699 | 질량중심 6 (≤312 km) | DE440 | 같음 | 전체 | pck00011 |
| 천왕성 | 799 | 질량중심 7 (≤45 km) | DE440 | 같음 | 전체 | pck00011 |
| 해왕성 | 899 | 질량중심 8 (≤75 km) | DE440 | 같음 | 전체 | pck00011 |

### 위성 21개 (기준: 모행성계 질량중심)

자료목록의 커널 파일은 모두 NAIF md5가 자료목록과 일치한다.

| 천체 | NAIF | 커널 파일 | 구간 이름(해) | 천체별 구간 | 판정 | Horizons와의 최대 차이 | 회전 |
|---|---|---|---|---|---|---|---|
| 포보스 | 401 | `mar099.bsp` | MAR099.01 | 1600-01-01 ~ 2600-01-02 | 전체 | 2.6e-12 km | pck00011 |
| 데이모스 | 402 | `mar099.bsp` | MAR099.01 | 같음 | 전체 | 8.1e-12 km | pck00011 |
| 이오 | 501 | `jup365.bsp` | JUP365.26 | 1600-01-10 ~ 2200-01-10 | 전체 | 8.7e-11 km | pck00011 |
| 유로파 | 502 | `jup365.bsp` | JUP365.26 | 같음 | 전체 | 1.3e-10 km | pck00011 |
| 가니메데 | 503 | `jup365.bsp` | JUP365.26 | 같음 | 전체 | 1.3e-10 km | pck00011 |
| 칼리스토 | 504 | `jup365.bsp` | JUP365.26 | 같음 | 전체 | 4.8e-10 km | pck00011 |
| 미마스 | 601 | `sat441.bsp` | SAT441.24 | 1749-12-30 ~ 2250-01-06 | 전체 | 5.9e-11 km | pck00011 |
| 엔켈라두스 | 602 | `sat441.bsp` | SAT441.24 | 같음 | 전체 | 5.8e-11 km | pck00011 |
| 테티스 | 603 | `sat441.bsp` | SAT441.24 | 같음 | 전체 | 5.8e-11 km | pck00011 |
| 디오네 | 604 | `sat441.bsp` | SAT441.24 | 같음 | 전체 | 1.2e-10 km | pck00011 |
| 레아 | 605 | `sat441.bsp` | SAT441.24 | 같음 | 전체 | 8.2e-11 km | pck00011 |
| 타이탄 | 606 | `sat441.bsp` | SAT441.24 | 같음 | 전체 | 2.4e-10 km | pck00011 |
| 이아페투스 | 608 | `sat441.bsp` | SAT441.24 | 같음 | 전체 | 6.6e-10 km | pck00011 |
| 아리엘 | 701 | `ura184_part-3.bsp` | **URA182.21** | 1600-01-04 ~ 2399-12-17 | 전체 | 6.5e-11 km | pck00011 |
| 움브리엘 | 702 | 같음 | URA182.21 | 같음 | 전체 | 3.1e-11 km | pck00011 |
| 티타니아 | 703 | 같음 | URA182.21 | 같음 | 전체 | 6.0e-11 km | pck00011 |
| 오베론 | 704 | 같음 | URA182.21 | 같음 | 전체 | 5.8e-11 km | pck00011 |
| 미란다 | 705 | 같음 | URA182.21 | 같음 | 전체 | 4.4e-11 km | pck00011 |
| 트리톤 | 801 | `nep098_part-1.bsp` | NEP098 (1989-10-31에 두 구간으로 나뉨) | 1800-01-01 ~ 2199-12-31 | 전체 | 6.0e-11 km | pck00011 |
| 카론 | 901 | `plu060.bsp` | PLU060 | 1800-01-02 ~ 2199-12-30 | 전체 | 7.3e-12 km | pck00011 |
| 명왕성 | 999 | `plu060.bsp` | PLU060 | 같음 | 전체 | 4.7e-13 km | pck00011 |

### 소행성과 왜행성 11개 (기준: 태양 10)

| 천체 | NAIF | 자료목록 출처 | 공식 고정 커널 | 공식 구간 | 판정 | 회전 |
|---|---|---|---|---|---|---|
| 세레스 | 2000001 | Horizons | `sb441-n16.bsp` (645,727,232 B, HEAD만), `sb441-n373s.bsp` (982,106,112 B, HEAD만) | −8000 ~ 9000 (n16), 1549-12-31 ~ 2650-01-25 (n373s) | 전체 | pck00011(Dawn 측정) |
| 팔라스 | 2000002 | Horizons | 같음 | 같음 | 전체 | pck00011(근사. 반지름이 없어 현재 리더는 거부) |
| 베스타 | 2000004 | Horizons | 같음 | 같음 | 전체 | pck00011(Dawn) |
| 히기에이아 | 2000010 | Horizons | 같음 | 같음 | 전체 | 논문 vernazza2020(극과 주기만, 본초자오선 없음) |
| 프시케 | 2000016 | Horizons | 같음 | 같음 | 전체 | `psyche_v01.tpc`(임무 근사) |
| 하우메아 | 2136108 | Horizons | `sb441-n373s.bsp`만 | 1549-12-31 ~ 2650-01-25 | 전체 | 논문 ortiz2017(극과 주기, 위상 없음) |
| 마케마케 | 2136472 | Horizons | `sb441-n373s.bsp`만 | 같음 | 전체 | 논문 hromakina2019(주기만, 모호함) |
| 에리스 | 2136199 | Horizons | `sb441-n373s.bsp`만 | 같음 | 전체 | 논문 bernstein2023(주기만) |
| 베누 | 2101955 | `sb-101955-118_long.bsp` | 같음 (84,648,960 B) | 1900-01-01 ~ 2135-10-01 | **부분**: 1836~1900 출처 없음 | `bennu_v17.tpc` |
| 류구 | 2162173 | Horizons | NAIF PDS4 `2162173_ryugu_v02.bsp` (Horizons JPL#248, 593 KB) | 2014-01-01 ~ 2050-12-31 | **부분** | `ryugu_v10.tpc`(JAXA 호스트, 여기서 열지 못함) |
| 아포피스 | 2099942 | Horizons | NAIF ORX `sb-99942-220.bsp` (JPL#220, 826 KB) | 2021-01-01 ~ 2050-01-01 | **부분** | 논문 pravec2014(텀블링. 2029 근접 뒤 미지) |

## 3. 독립 비교 수치 (작은 표본, Horizons)

모두 geometric, ICRF, km, TDB이다. 비교 시각은 4개다: 1836-01-01, 1957 시작, 2035 시작, 2100-12-31 무렵(`tests/data/sky/horizons_vectors.json`의 기존 시각).

### 3.1 위성 21개: 공식 커널과 Horizons
- 최대 차이는 4.7e-13 ~ 6.6e-10 km다. 같은 해(solution) 파일이라는 뜻이다.
- Horizons가 밝힌 출처: mar099, jup365_merged, sat441l, ura184_merged, nep098_merged, plu060_merged.
- 이것은 해의 판본이 같다는 확인일 뿐, 해가 얼마나 정확한지를 재지는 않는다.
- 스크립트: `compare_satellites_horizons.py`. 결과: `satellites_vs_horizons.json`.

### 3.2 sb441 공식 커널과 Horizons 현재 해 (km)

| 천체 | 1836 | 1957 | 2035 | 2100 | Horizons 해 (해 날짜, 관측 수와 기간) |
|---|---|---|---|---|---|
| 세레스 | 113.6 | 71.6 | 10.9 | 316.2 | JPL#48 (2021-04-13, 1,075건 1995–2021) |
| 팔라스 | 80.4 | 48.4 | 71.7 | 9.6 | JPL#74 (2026-06-05, 9,772건 1804–2025) |
| 베스타 | 178.7 | 56.3 | 7.1 | 137.9 | JPL#36 (2021-04-13, 9,451건 1950–2021) |
| 히기에이아 | 1,067.8 | 220.0 | 73.3 | 1,477.4 | JPL#129 (2026-06-16, 5,207건 1849–2026) |
| 프시케 | 3,726.1 | 159.7 | 208.2 | 669.7 | JPL#92 (2025-02-06, 7,401건 1984–2024) |
| 하우메아 | 116,949 | 9,971 | 5,840 | 44,047 | JPL#132 (2026-06-06, 6,692건 1955–2026) |
| 마케마케 | 23,109 | 15,137 | 13,225 | 56,738 | JPL#130 (2026-06-06, 6,348건 1955–2026) |
| 에리스 | 387,915 | 126,684 | 85,108 | 112,183 | JPL#103 (2026-06-06, 4,064건 1954–2026) |

- 세레스부터 프시케까지 5개는 `n16`과 `n373s`가 소수 첫째 자리까지 같다. 두 공식 파일이 같은 해라는 확인이다.
- 결과 파일: `sb441_vs_horizons.json`(n16), `sb441n373s_vs_horizons.json`(n373s).

### 3.3 Horizons 형식 1σ 위치 오차 (1836 / 2100, km)

| 천체 | 1σ |
|---|---|
| 세레스 | 0.5 / 0.3 |
| 베스타 | 103.6 / 52.5 |
| 팔라스 | 73.5 / 51.7 |
| 히기에이아 | 103.1 / 60.7 |
| 프시케 | 163.5 / 76.9 |
| 류구 | 238.7 / 9,444.2 |
| 아포피스 | 1,082,975 / 244,923 |
| 하우메아 | 99,821 / 49,070 |
| 마케마케 | 88,923 / 47,719 |
| 에리스 | 546,688 / 194,321 |

- 위성은 Horizons가 1σ를 주지 않는다.
- 베누는 1900-01-02에 σ가 "n.a."다.

**형식 σ를 실제 오차로 쓰면 안 된다.** 세레스는 σ가 0.5 km인데, 두 공식 해의 차이는 114 km로 230배다. JPL IOM 392R-21-005도 반복 간 차이에 대해 "should not be interpreted as a measure of the ephemeris uncertainty"라고 적었다. 그래서 불확도 값은 "형식 σ"와 "해 사이 차이"를 따로 적고, 둘 중 큰 쪽도 참 오차의 하한이 아니라 참고치로만 쓴다.

## 4. 출처 정확도 정정 (자료목록에는 아직 반영하지 않음, 연구 기록)

### 4.1 소행성 5개와 왜행성 3개: 고정 공식 커널이 있다
- `https://ssd.jpl.nasa.gov/ftp/eph/small_bodies/asteroids_de441/`에 파일이 있다.
  - `sb441-n16.bsp`: 645,727,232 B, Last-Modified 2021-03-31.
  - `sb441-n373s.bsp`: 982,106,112 B, Last-Modified 2021-09-02.
  - `sb441-n373.bsp`: 15,174,420,480 B.
  - 문서 `SB441_IOM392R-21-005_perturbers.pdf`: 993,300 B, SHA-256 `124fe0fb…4b22`.
- 공개 체크섬 파일은 없다(`aa_checksums.txt` 등 6개 이름 모두 404). 그래서 크기만 확인했고 해시는 미확인이다.
- 출처는 D. Farnocchia, JPL IOM 392R-21-005, 2021-03-30, "Small-Body Perturber Files SB441-N16 and SB441-N343"이다.
  - DE441 섭동체 373개(n373)와 그중 질량 큰 16개(n16)를 담았다.
  - IOM 표 1에 Haumea 2136108, Makemake 2136472, Eris 2136199가 실려 있다.
  - 적합에 쓴 관측은 1950-01 ~ 2021-03의 MPC 광학, Gaia DR2, 레이더, Dawn 자료다.
- Horizons도 소행성을 계산할 때 이 파일을 섭동체로 쓴다("Small perturbers: SB441-N16").
- 판단: 8개 천체의 1836–2100 위치를 날짜별로 다시 만들 수 있는 고정 공식 파일이다. 다만 Horizons의 최신 해(2025–2026)와는 위 표만큼 다르다. 어느 쪽을 쓸지는 1.0 결정 사항이다(§7).

### 4.2 천왕성 큰 위성 5개는 URA182다 (자료목록 인용 오류)
- `ura184_part-3.bsp` 안에서 701–705의 구간 이름은 `URA182.21`이다. 1985-08-01에 두 구간으로 나뉜다.
- SSD 목록(`sats/ephem/files.html`)에 따르면:
  - URA184는 "Uranian rocks"(작은 위성) 갱신이다(Brozovic 2025, 개인 교신).
  - 큰 위성 해 URA182의 문헌은 R. A. Jacobson, R. S. Park (2025), "The Orbits of Uranus, Its Satellites and Rings, …", AJ 169:65–82 (SSD 참고문헌 45번)다.
- 자료목록 `spk_ura184_part3.reference`는 "Brozovic 2025 (URA184)"라고만 적었다. 크레딧에는 Jacobson & Park 2025를 함께 적어야 한다.
- 위치 값 자체는 Horizons(ura184_merged)와 1e-10 km 이내로 같다. 값은 맞고 인용만 틀렸다.

### 4.3 NEP098 구간: 공식 문서끼리 서로 다르다 (미해결로 기록)
- SSD 목록에는 NEP098이 1800-01-01 ~ 2100-01-10이라고 적혀 있다.
- 실제 파일의 구간과 SSD 생성 로그 `nep098.spk.log`("Integration fit to observations - NEP098")는 1800-01-01 ~ 1989-10-31과 1989-10-31 ~ 2199-12-31 두 구간이다.
- 어느 쪽이든 게임 구간 [1836, 2101)은 덮인다.
- 목록이 오기인지 확인할 공식 정정 문서는 찾지 못했다(미확인).

### 4.4 토성: 파일 이름
- Horizons는 출처를 `sat441l`이라고 부르고, NAIF 파일은 `sat441.bsp`다.
- 위치 값은 6.6e-10 km 이내로 같다. 이름만 다르다.

### 4.5 류구와 아포피스: 부분 고정 파일
- 류구: NAIF PDS4 Hayabusa2 보관소 `hyb2_spice/spice_kernels/spk/2162173_ryugu_v02.bsp`.
  - 구간 이름은 `Horizons_SPK:JPL#248`, 구간은 2014-01-01 ~ 2050-12-31.
  - v01은 JPL#102, 2014 ~ 2021.
  - 현재 Horizons 해는 JPL#270이다.
- 아포피스: NAIF ORX `sb-99942-220.bsp`(JPL#220, 1,578개 구간, 2021-01-01 ~ 2050-01-01). Horizons 현재 해와 같은 번호다.
- 1836–2014(류구)와 1836–2021·2050–2100(아포피스)은 고정 공식 파일이 없다. Horizons가 요청할 때 계산해 주는 값만 있다.
  - 아포피스는 1836년 1σ가 108만 km, 류구는 2100년 1σ가 9,444 km다.

### 4.6 베누 1900년 이전
- Horizons 원문: "No ephemeris for target "101955 Bennu (1999 RQ36)" prior to A.D. 1900-JAN-02 00:00:00.0000 TDB".
- 같은 응답에 이렇게 적혀 있다.
  - "trajectory sb-101955-118_long 1900-Jan-01 … 2135-Oct-01"
  - "Horizons won't generate new SPK files for Bennu"
  - 문헌은 Farnocchia et al. (2021), Icarus 369, 114594.
- NAIF ORX 보관소의 `sb-101955-118.bsp`는 2015-01-01 ~ 2023-05-31뿐이다. 76번 해 파일도 2015-01-01 ~ 2023-05-31이고, 103번 해 파일(25 KB)은 구간을 읽지 않았다.
- 다른 공식 장기 출처는 찾지 못했다.
  - sb441 섭동체 파일에는 베누가 없다(n373, n373s 구간 목록에서 2101955 없음).
  - arXiv API는 이 환경에서 다른 호스트로 넘어가 막혔다.
- 결론: 1836–1900 베누 위치에는 공식 출처가 없다. 이 기간에 값을 만들면 그것은 외삽 추정이고, 관측도 공식 출처도 아니다.

## 5. 관측과 계산의 구분 (포장 금지)

**모든 위치는 계산값이다.** 이 조사에서 다룬 위치는 전부 관측에 맞춘 궤도를 적분해 만든 값이다. 날짜마다 관측한 값은 하나도 없다.
- 관측 기간 안쪽은 "관측에 맞춘 적분값"이다.
- 관측 기간 바깥은 "적분 외삽값"이다.

**천체별 관측 기간 근거**
- sb441: IOM에 따르면 1950-01 ~ 2021-03 관측에 적합했다. 1836–1950과 2021–2100은 외삽이다.
- Horizons 소천체: `# obs` 칸의 기간이 관측 기간이다. 예: 프시케 1984–2024, 에리스 1954–2026, 팔라스 1804–2025.
- 위성: 각 해의 논문과 로그에 적합 기간이 있다. 예: NEP098 로그는 "Integration fit to observations"라고 적었다. 구간별 관측 기간은 이번에 재지 않았다(미확인).

**회전 값의 성격**
- pck00011의 회전식은 시간 다항식이다. 측정 기간 밖은 외삽이다.
- 논문 회전(히기에이아, 하우메아, 마케마케, 에리스, 아포피스)은 대부분 위상(본초자오선 각)이 없다. 그래서 1836–2100의 특정 날짜 자전 각은 정할 수 없다.

## 6. 회전(방향) 자료의 한계

**pck00011.tpc**: NAIF, 2022-12-27, 131,226 B, SHA-256 `3dff7b1d…`(저장소 manifest와 일치). NAIF 목록의 최신 텍스트 PCK다(pck00010 다음 판).

원문 "Known Limitations and Caveats":
- "the orientation models given here are claimed by the IAU Working Group Report [1] to be accurate to 0.1 degree … orientation models for natural satellites and asteroids have in some cases changed substantially with the availability of new observational data, so users are urged to investigate the suitability".
- 지구: "NAIF strongly cautions against using the earth rotation model … IAU_EARTH … error in the prime meridian location of magnitude at least 150 arcseconds". 게임은 GMST를 쓰고 ITRF93 bpc는 1962–2126 개발 비교 전용이다.
- 달: IAU_MOON은 근사식이다. 더 정확한 것은 `moon_pa_de440_200625.bpc`(1549–2650)다.

**pck00011에 극과 자전식이 들어 있는 천체**
- 기본 10개
- 위성 21개 전부
- 세레스, 베스타, 팔라스(팔라스는 반지름 값이 없다)

**pck00011에 없는 천체와 대체 출처**

| 천체 | 대체 출처 |
|---|---|
| 프시케 | 임무 `psyche_v01.tpc` |
| 히기에이아 | 논문 |
| 베누 | `bennu_v17.tpc` |
| 류구 | `ryugu_v10.tpc`(JAXA 호스트라 여기서 미확인) |
| 아포피스 | 논문. 텀블링이고 2029 근접의 영향은 미지 |
| 하우메아, 마케마케, 에리스 | 논문 |

## 7. 배포 조건과 정확한 크레딧

### 7.1 NAIF (https://naif.jpl.nasa.gov/naif/rules.html, 2026-12-22 확인, HTML SHA-256 `ae85f851…`)
- "SPICE kernels placed on the NAIF server may be downloaded and used by anyone, consistent with the other rules found on this web page."
- "Redistribution of SPICE kernels distributed by NAIF is permitted as long as they have not been modified. If a kernel distributed by NAIF has been modified in any way, any embedded or otherwise allied attribution of the original kernel producer must be replaced with the name and institution of whomever has made the last modification. Redistribution of kernels distributed by any other entity is subject to the rules on and of that entity."
- 변형 커널: "Such self-modified kernels should be annotated with appropriate metadata … The file name must also be changed to help avoid confusion."
- 상업 사용: "Use of SPICE components in commercial products is allowed … No fees or licensing are required. Acknowledgement of the use of NASA's SPICE system is encouraged."
- 크레딧(https://naif.jpl.nasa.gov/naif/credit.html): NAIF 인용으로 Acton 1996(PSS 44, 65–70, DOI 10.1016/0032-0633(95)00107-7)과 Acton et al. 2017(DOI 10.1016/j.pss.2017.02.013)을 권한다. 커널 제작자의 크레딧도 권한다.
- 이번 일에 미치는 영향: 명왕성·카론 부분 파일(SPKSUB 파생본)은 "modified" 커널이다. 배포하려면 출처 표기를 바꾸고 이름을 바꾸고 메타데이터를 달아야 한다. R3·R4 manifest HOLD의 근거로 유지한다.

### 7.2 JPL SSD (sb441, Horizons, `ssd.jpl.nasa.gov/ftp/xfr`의 베누 파일)
- SSD FAQ: "No permissions are needed. The data provided on this site are considered public domain. However, use of information from this site does not imply NASA/Caltech/JPL endorsement."
- 권장 인용: "NASA/JPL Solar System Dynamics. Data retrieved on (Downloaded Year, Month, Date). (Title of the Page). https://ssd.jpl.nasa.gov". 수정했다면 수정 사실을 밝힌다.
- NAIF 서버가 아닌 SSD 파일은 NAIF 규칙의 "other entity"에 해당하므로 SSD 조건을 따른다.

### 7.3 해별 크레딧 (SSD 위성 참고문헌 목록과 자료목록, 원문 그대로)

| 해 | 크레딧 |
|---|---|
| MAR099 | M. Brozović, R. A. Jacobson, R. S. Park (2025), "Revised Ephemerides of the Martian Satellites, Phobos and Deimos", AJ 170, 1 (자료목록과 DOI 10.3847/1538-3881/addab4 기준. SSD 목록은 아직 "AJ 00 :00"으로 적었다) |
| JUP365 | R. A. Jacobson (2021), "The Orbits of the Regular Jovian Satellites and the Orientation of the Pole of Jupiter", personal communication to Horizons/NAIF |
| SAT441 | R. A. Jacobson (2022), "The Orbits of the Main Saturnian Satellites, the Saturnian System Gravity Field, and the Orientation of Saturn's Pole", AJ 164:199–217 |
| URA182 (큰 위성) | Robert A. Jacobson, Ryan S. Park (2025), "The Orbits of Uranus, Its Satellites and Rings, the Gravity Field of the Uranian System, and the Orientation of the Poles of Uranus and Its Satellites", AJ 169:65–82 |
| URA184 (파일과 작은 위성) | M. Brozovic (2025), "Update of the Uranian rocks orbits with JWST data — URA184", personal communication to Horizons/NAIF |
| NEP098 | M. Brozović, R. A. Jacobson (2026), "Delivery of ephemerides for inner satellites of Neptune and Triton, NEP098", personal communication to Horizons/NAIF |
| PLU060 | M. Brozović, R. A. Jacobson (2024), "Post-New Horizons orbits and masses for the satellites of Pluto", AJ 167:256 |
| DE440/DE441 | Park, Folkner, Williams, Boggs (2021), AJ 161, 105 |
| SB441 | D. Farnocchia (2021), JPL IOM 392R-21-005 |
| 베누 | Farnocchia et al. (2021), Icarus 369, 114594 |
| 논문 회전값 | 각 논문 저작권. 숫자 값만 쓰고 그림과 글은 옮기지 않는다 |

## 8. 미확인으로 남긴 것
1. sb441-n16과 n373s의 SHA-256과 md5: 공개 체크섬이 없다. 받지 않았으므로 계산하지 않았다.
2. NEP098 목록 2100 대 실제 2199의 정정 근거(§4.3).
3. 위성 해별 실제 관측 적합 기간: 논문 본문을 보지 않았다.
4. `ryugu_v10.tpc` 원본: JAXA 호스트가 허용 목록에 없다.
5. 베누 1900년 이전의 비공식이 아닌 다른 공식 장기 자료(§4.6): 찾지 못했다. 없다는 증명은 아니다.
6. sb441 해와 Horizons 최신 해 중 어느 쪽이 더 맞는지: 판정할 공식 근거가 없다. 차이만 적었다.
7. 실제 커널 연결, Windows 실행, UI: 이번 범위 밖이라 하지 않았다.

## 9. 1.0 구현 가능한 우선순위 (제안)

1. **위성 18개(화성 2, 목성 4, 토성 7, 천왕성 5) 연결.** 공식 커널, 전 구간, NAIF md5 일치, Horizons와 1e-9 km 이내라는 근거가 가장 강하다. R4 어댑터의 manifest·부분 파일 방식을 그대로 쓰면 된다. 단 배포 권리는 HOLD(§10).
2. **천왕성 크레딧 정정**(자료목록 reference에 URA182, Jacobson & Park 2025 추가). 값은 바뀌지 않는 문서 정정이다.
3. **세레스, 팔라스, 베스타, 히기에이아, 프시케, 하우메아, 마케마케, 에리스를 `sb441-n373s`(1549–2650, DE440과 같은 범위)로 바꿀지 결정.**
   - 장점: 고정 파일이라 재현할 수 있고 전 구간을 덮는다.
   - 단점: Horizons 최신 해와 수십~수십만 km 다르다.
   - 1 GB 원본은 배포하지 않고 범위만 잘라 쓴다면 파생본 규칙(§7.1)과 HOLD가 같이 적용된다.
4. **트리톤 NEP098 실제 Windows 실행**(현재 NOT_RUN). 공식 접근과 md5는 이번에 확인했다.
5. **류구와 아포피스.** 고정 공식 파일 구간(2014–2050, 2021–2050)만 "공식"으로 표시한다. 그 밖은 Horizons 요청 생성값이며 표시 등급을 낮춰야 한다. 아니면 1.0에서 날짜 위치를 빼고 궤도 요소 근사로 표시하되 "근사"로 밝힌다.
6. **베누 1836–1900.** 출처 없음을 그대로 표시한다. 1900 이전 화면에 날짜 위치를 내지 않거나 "자료 없음"으로 둔다. 외삽값을 관측처럼 내지 않는다.

## 10. 배포 권리 (release rights): HOLD

**NOT_APPROVED.** 이 조사는 어떤 커널, 파생본, 위치표의 배포도 승인하지 않는다.
- NAIF 커널은 수정하지 않은 원본이면 재배포가 허용된다.
- 잘라낸 파생본은 출처 표기를 바꾸고, 이름을 바꾸고, 메타데이터를 달아야 한다. 해당: 명왕성·카론 SPKSUB, 제안된 sb441 부분 파일.
- SSD 자료는 공공 영역으로 안내되지만 "endorsement 아님" 문구와 인용이 필요하다.
- 논문 회전값은 숫자만 쓴다.
- 최종 배포 판단은 사용자 승인 사항이다.

## 11. 재현

저장소 루트에서 실행한다. 1~4번은 네트워크가 필요하고, 5번은 오프라인으로 돈다.

1. 위성 비교: `python docs/research/s32_42body_sources_r1/compare_satellites_horizons.py > …/satellites_vs_horizons.json`
2. sb441 비교:
   - `python …/compare_sb441_horizons.py > …/sb441_vs_horizons.json`
   - `python …/compare_sb441_horizons.py --kernel n373s > …/sb441n373s_vs_horizons.json`
3. 끝점과 σ: `python …/horizons_endpoints.py > …/horizons_endpoints.json`
4. 구간 목록: `python …/segment_coverage.py > …/segment_coverage.json`(베누 17만 구간 파일은 제외)
5. 표: `python …/build_table.py > …/bodies_42.json`

Horizons 해는 바뀐다(예: 팔라스 2026-06-05 해). 그래서 다시 돌리면 sb441 대 Horizons 수치가 달라질 수 있다. 위성 비교는 파일이 바뀌지 않는 한 같아야 한다.
