# 1.0 천체 자산 출처·권리 근거 조사 R1 (research/m5d-asset-credits-r1)

- 기준: main `e0038df9bb9e59429c6c2e0b0654413ce92333c2`
- 조사일: 2026-12-22
- 대상 등록기: ETS-GFX-S10-41-ASSEMBLY-01
- 성격: **조사 기록만**이다.
  - 사용권을 승인하거나 켠 것이 없다.
  - 제품 코드, `assets/bodies/body_asset_ids.json`, `assets/THIRD_PARTY_ASSETS.md`는 바꾸지 않았다.
  - GLB나 큰 원본 파일은 받지 않았고, 비공개 드라이브 링크는 어디에도 적지 않았다.

## 0. 한눈에 보기

| 묶음 | 개수 | 상태 | 핵심 |
|---|---|---|---|
| Solar System Scope 텍스처 (태양, 8행성, 달) | 10 | 후보 (CC BY 4.0) | 공식 페이지를 이 환경에서 못 읽음. 지구 낮 지도 출처 확인 필요 |
| DAMIT 형상 (프시케, 팔라스, 히기에이아) | 3 | 후보 (CC BY 4.0) | Ďurech et al. 2010 A&A 513 A46 + 모델별 논문 둘 다 표기. 프시케는 모델 번호 미기록 |
| USGS 지도 (이오, 가니메데, 칼리스토, 트리톤) | 4 (신규) | 후보 (미국 공공 영역) | 제품 페이지 원문 확인 필요. 트리톤은 저자 인용 필수 |
| 하우메아, 마케마케, 에리스 | 3 | **HOLD** | 직접 만들었다는 팩 문서를 보지 못함 |
| 베누 (NASA), 류구 (JAXA) | 2 | **HOLD** | 임무·제품마다 권리자가 다름. 사용한 제품이 기록돼 있지 않음 |
| 명왕성, 카론 | 2 | **HOLD** (미해결) | 표기된 DOI 10.26007/qc8b-6p65는 지구물리 묶음. 색 지도는 다른 DOI |

- 기존 18종: 후보 13, HOLD 5.
- 신규 4종: 후보 4.
- **PD/CC 후보 합계 17종.** 실제 입력 파일의 SHA-256은 나중에 Codex가 비교한다(6절).

## 1. 무엇을 만들었나

1. `docs/m5d_asset_credits_r1_candidates.json`: 자산별 후보 기록(24행).
   - 각 행에 들어 있는 것:
     - 공식 출처 링크;
     - 표기 문구 후보(credit);
     - 필수 인용;
     - 출처 표기 틀;
     - 변경 사항 표기 틀;
     - 정확한 원본 판(알려진 경우);
     - 저장소에 이미 기록된 원본 해시(있는 경우);
     - 비워 둔 `input_sha256`;
     - 남은 확인 항목;
     - 증거 목록.
   - 모든 행은 `approval: NOT_APPROVED`이다.
2. `tools/asset_credit_candidates_check.py`: 읽기만 하는 검사 도구.
   - `check`: 기록이 "조사 기록"의 규칙을 지키는지 본다.
   - `compare`: 나중에 실제 파일 해시를 넣으면 17종 후보와 대조한다.
3. `tests/test_m5d_asset_credit_candidates.py`: 21개 시험.
   - 정상 기록을 통과시키는지 본다.
   - 일부러 망가뜨린 기록 15가지를 각각 잡아내는지 본다.
   - 해시 대조 결과가 맞는지 본다.

## 2. 증거의 등급

추정은 적지 않았다. 증거마다 종류를 붙였다.

| 종류 | 뜻 | 이번에 있는 것 |
|---|---|---|
| `OFFICIAL_PAGE` | 이 환경에서 공식 페이지를 직접 받아 원문을 옮김 (받은 페이지 SHA-256 기록) | PDS 소천체 노드의 New Horizons 두 묶음, PDS 인용 안내 |
| `REPO_RECORD` | 이 저장소에 이미 있는 출처 기록 (파일과 위치) | DAMIT 팔라스·히기에이아, P팩 문서 요약, 베누·류구 지도 기록 등 |
| `WEB_SEARCH_SUMMARY` | 검색 엔진 요약. 원문이 아니므로 단독으로는 근거가 안 됨 | SSS 라이선스, DAMIT 인용 요청, USGS 제품 정보 |
| `NOT_REACHABLE` | 공식 페이지에 접속하지 못함 | 아래 표 |
| `USER_BRIEF` | 사용자 지시에 적힌 내용 | USGS 4종이 공공 영역이라는 내용 |

이 환경에서 **공식 원문을 읽지 못한 곳**은 아래와 같다. 그래서 이 곳들의 라이선스 문장은 "원문 확인 필요"로 남겼다.

| 곳 | 결과 |
|---|---|
| solarsystemscope.com | 접속 불가 (이 환경의 네트워크가 막음) |
| creativecommons.org | 접속 불가 |
| damit.cuni.cz | 접속 불가 |
| astrogeology.usgs.gov 제품 페이지 | 사이트가 403으로 거부 |
| www.usgs.gov 저작권 안내 | 접속 불가 |
| doi.org, api.datacite.org | 접속 불가 |
| darts.isas.jaxa.jp, global.jaxa.jp | 접속 불가 |
| www.nasa.gov | 접속 불가 |

## 3. 자산별 후보

표의 링크는 공식 출처 주소이다. 각 행의 세부 내용은 JSON에 있다.

### 3.1 Solar System Scope 텍스처 10종 (후보, CC BY 4.0)

- **대상:** 태양, 수성, 금성, 지구, 달, 화성, 목성, 토성, 천왕성, 해왕성.
- **공식 출처:** https://www.solarsystemscope.com/textures/
- **표기 후보:** "Texture: Solar System Scope (INOVE), CC BY 4.0"
- **표기 틀:** "{천체} texture: Solar System Scope, https://www.solarsystemscope.com/textures/, licensed under CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/). Changes: {changes}."
- **증거:**
  - 저장소 `assets/THIRD_PARTY_ASSETS.md:46`, P팩 동봉 문서 요약(SHA-256 `1cba2cd2…e50a`): "12 textures by Solar System Scope (INOVE), CC BY 4.0 … not a release approval".
  - 검색 요약: 제3자 페이지들이 이 텍스처를 CC BY 4.0으로 표기한다.
- **남은 확인:**
  - 공식 페이지의 라이선스 문장 원문.
  - 천체별 파일 이름과 해상도. P팩은 "텍스처 12장"이라고만 하고, 어느 파일이 어느 천체인지 기록이 없다.
  - 변경 내역. 팩의 CHANGES에서 옮긴다.
  - 실제 파일 SHA-256.
- **지구만 추가로 확인할 것:** 한 제3자 출처 표는 "지구 낮 지도"를 SSS가 아닌 다른 출처로 적는다. 우리 지구 낮 텍스처가 정말 SSS 파일인지 확인해야 한다.

### 3.2 DAMIT 형상 3종 (후보, CC BY 4.0)

**공통 필수 인용(추가 필수):** Ďurech, J., Sidorin, V., Kaasalainen, M. (2010). DAMIT: a database of asteroid models. *Astronomy & Astrophysics* 513, A46. doi:10.1051/0004-6361/200912693.
- 이 인용의 근거:
  - 저장소 기록 "Ďurech et al. (2010) A&A 513 A46".
  - 검색으로 확인한 ADS 기록 `2010A&A...513A..46D`.
  - 출판사 주소에 들어 있는 DOI.
- 제목과 DOI는 원문 페이지에서 한 번 더 대조한다.

**공통 표기:** "DAMIT, © Astronomical Institute of Charles University, Josef Ďurech, Vojtěch Sidorin". 이 문구는 저장소 기존 기록 그대로이다.

**공통 표기 틀:** "{천체} shape: DAMIT model {model_id} ({model_paper}), https://damit.cuni.cz/projects/damit/; Ďurech et al. (2010), A&A 513, A46; licensed under CC BY 4.0. Changes: {changes}."

| 천체 | 모델과 판 | 모델별 논문 | 저장소에 기록된 원본 해시 | 남은 문제 |
|---|---|---|---|---|
| 팔라스 | DAMIT model 4395, 2020-02-13, D = 513 ± 6 km | Marsset et al. (2020), 2020NatAs...4..569M | `43a882fc…f3a6` (shape.txt, 지역 지도용) | 1.0 모델이 같은 파일인지 해시로 대조 |
| 히기에이아 | DAMIT model 4392, 2020-02-11, D = 434 ± 14 km | Vernazza et al. (2020), 2020NatAs...4..136V | `783fd95c…53f2` (지역 지도용) | 같음 |
| 프시케 | **기록 없음** | **기록 없음** | 없음 | 아래 참고 |

**프시케 주의:**
- 이 저장소의 프시케 지도는 DAMIT가 아니다. NAIF DSK `psyche_shepard2021_k003_v1.bds`(Shepard et al. 2021, NAIF 규칙)를 쓴다.
- 따라서 그 기록을 DAMIT 모델에 다시 쓰면 안 된다.
- 팩 SOURCES와 DAMIT 모델 페이지에서 모델 번호, 날짜, 모델별 논문을 받아야 한다.

**DAMIT 공통 남은 문제:**
- 검색 요약에 따르면 소개 페이지는 "따로 밝힌 것을 빼고" CC BY 4.0이다.
- 또 DAMIT 모델이 원 논문의 모델과 다를 수 있다고 적혀 있다.
- 두 문장 모두 원문 확인이 필요하다.

### 3.3 USGS 신규 4종 (후보, 미국 공공 영역)

**공통 표기 틀:** "{천체} texture: {제품 이름}, USGS Astrogeology Science Center, {링크} (public domain). Changes: {changes}."

**공통 남은 확인:**
- 제품 페이지의 Access/Use Constraints 원문.
- 내려받은 정확한 파일 이름과 크기.
- 실제 파일 SHA-256.
- USGS 저작권 안내 원문. 공공 영역 문장과 제3자 자료 예외 문장.

| 천체 | 제품 (검색으로 찾은 공식 페이지) | 특이 사항 |
|---|---|---|
| 이오 | Io Voyager - Galileo SSI Global Mosaic 1km. https://astrogeology.usgs.gov/search/map/io_voyager_galileo_ssi_global_mosaic_1km | 이오는 1 km 제품이 여러 개이다(흑백, 색 합성, 가색 등). 실제 쓴 제품을 지정해야 한다 |
| 가니메데 | Ganymede Voyager - Galileo SSI Global Mosaic 1km. https://astrogeology.usgs.gov/search/map/ganymede_voyager_galileo_ssi_global_mosaic_1km | 이 주소의 페이지는 검색으로 확인되지 않았다. 비슷한 "Simple Cylindrical" 페이지의 내려받기 이름은 2km이다. 제품과 해상도를 확인해야 한다 |
| 칼리스토 | Callisto Galileo/Voyager Global Mosaic 1km. https://astrogeology.usgs.gov/search/map/callisto_galileo_voyager_global_mosaic_1km | 검색 요약: 공공 영역, TIFF 약 110 MB |
| 트리톤 | Triton Voyager 2 Global Color Mosaic 600m. https://astrogeology.usgs.gov/search/map/triton_voyager_2_global_color_mosaic_600m | 아래 참고 |

**트리톤은 저자 인용이 필수이다.**
- 검색 요약에 따르면 주 저자는 Lunar and Planetary Institute, 작성자는 Paul Schenk, 발행일은 2014-08-21이다.
- 인용 후보: "Schenk, P. (Lunar and Planetary Institute), Triton Voyager 2 Global Color Mosaic 600m, 2014-08-21; USGS Astrogeology Science Center." 페이지의 인용 문장을 그대로 옮겨 바꿔야 한다.
- 저자가 USGS가 아니므로, 페이지 제약 문구가 그래도 공공 영역이라고 하는지 원문으로 확인해야 한다.
- 1998년 "Global Color Orthomosaic 600m"(T. Becker)와 혼동하지 않는다.

### 3.4 HOLD 7종

| 천체 | HOLD 이유 | 풀려면 필요한 것 |
|---|---|---|
| 하우메아, 마케마케, 에리스 | 1.0 팩에서 "직접 만들었다"는 문서를 보지 못했다. 저장소 기록("Independently calculated geometry", "Numerical dimensions only")은 지역 지도에만 해당하고 GLB에는 해당하지 않는다 | 제작자 진술(도구, 날짜, 제3자 이미지·메시·텍스처 미사용). 외부 입력이 있으면 그 출처로 옮겨 다시 확인 |
| 베누 | 어느 OSIRIS-REx 제품으로 만들었는지 기록이 없다. NASA 조건에는 협력 기관·제3자 예외가 있다(원문 미확인). 저장소의 지도 기록(NAIF DSK v021)은 지도용이다 | 제품(LIDVID 또는 파일 이름) 지정, 그 제품의 권리 문장 원문 |
| 류구 | 제품마다 권리자(JAXA 또는 기기·형상 팀)가 다를 수 있다. 저장소 지도 기록은 DARTS DSK를 CC-BY-4.0으로 적지만, 이번에 다시 확인하지 못했고 같은 제품인지도 모른다 | 제품 지정, DARTS·JAXA 조건과 제품 권리 문장 원문 |
| 명왕성, 카론 | 5절의 DOI 불일치 | 실제 쓴 파일과 그 묶음의 DOI 지정, 권리 문장 원문 |

## 4. 미해결 표 (무엇이 확인됐고 무엇이 남았나)

표의 기호:
- 확인 = 공식 원문 또는 저장소 기록으로 확인됨
- 요약 = 검색 요약뿐
- 없음 = 근거 없음
- (기록) = 지도용 기록이 있으나 이 모델에 해당하는지 모름

| 행 | 공식 링크 | 라이선스 원문 | 표기·저자 | 정확한 판 | 변경 내역 | 입력 SHA |
|---|---|---|---|---|---|---|
| SSS 10종 | 주소 확인 | 요약 | 확인(P팩 요약) | 없음 | 없음 | 없음 |
| DAMIT 팔라스·히기에이아 | 확인(저장소) | 요약 | 확인(저장소) | 확인(저장소, 지도용) | 없음 | 저장소 해시만(지도용) |
| DAMIT 프시케 | 소개 페이지만 | 요약 | 없음 | 없음 | 없음 | 없음 |
| USGS 이오·칼리스토 | 요약 | 요약 | 요약 | 요약 | 없음 | 없음 |
| USGS 가니메데 | 요약(주소 미확인) | 없음 | 요약 | 불일치(1km/2km) | 없음 | 없음 |
| USGS 트리톤 | 요약 | 요약 | 요약(LPI·Schenk) | 요약 | 없음 | 없음 |
| 하우메아·마케마케·에리스 | 해당 없음 | 없음 | 없음 | 없음 | 없음 | 없음 |
| 베누·류구 | (기록) | (기록) | (기록) | (기록) | 없음 | 없음 |
| 명왕성·카론 | 확인(PDS) | 없음 | 확인(PDS 인용) | **불일치** | 없음 | 없음 |

## 5. 명왕성·카론 DOI 불일치 (공식 원문으로 확인)

PDS 소천체 노드 페이지 두 곳을 직접 받아 읽었다. 받은 날짜는 2026-12-22이다.

**지구물리 묶음**
- 주소: https://pds-smallbodies.astro.umd.edu/holdings/pds4-nh_derived:plutosystem_geophysics-v1.0/SUPPORT/dataset.shtml
- 받은 페이지 SHA-256: `cbcd94a5d6859450378e04253f20ac7145a400e246b3fc55ad0a796afc5453b7`
- 원문: "Stern, S.A., New Horizons Encounter with the Pluto System: Mosaics, Topographic Maps, and Bond Albedo Maps for Pluto and Charon from LORRI and MVIC Observations, Version 1.0, … urn:nasa:pds:nh_derived:plutosystem_geophysics::1.0, NASA Planetary Data System, 2025." **DOI: 10.26007/qc8b-6p65**

**조성 묶음**
- 주소: https://pds-smallbodies.astro.umd.edu/holdings/pds4-nh_derived:plutosystem_composition-v1.0/SUPPORT/dataset.shtml
- 받은 페이지 SHA-256: `e9b74053e8b80be69234c1f462d09a3deef683c4d70362f5abe78b8e982ea436`
- 원문: "Stern, S.A., New Horizons Encounter with the Pluto System: Global Color Maps, Image Cubes, and Absorption Band Maps from the LEISA and MVIC Instruments, Version 1.0, … urn:nasa:pds:nh_derived:plutosystem_composition::1.0, NASA Planetary Data System, 2025." **DOI: 10.26007/mc7j-ef52**

**뜻:**
- `10.26007/qc8b-6p65`는 모자이크·지형도·본드 반사율 지도 묶음(지구물리)이다.
- 전역 색 지도는 조성 묶음(`10.26007/mc7j-ef52`)이다.
- 색 지도를 썼다면 지금 표기한 DOI가 맞지 않는다.
- 어느 파일을 썼는지 모르므로 **불일치 상태를 그대로 유지(HOLD)** 한다.
- PDS 인용 안내(https://pds.nasa.gov/datastandards/citing/)의 원문은 "cite the most granular product you can"이다. 그래서 실제 쓴 묶음의 DOI를 적어야 한다.
- 이 안내 페이지에는 권리 문장이 없다.

## 6. 검사 방법 (나중에 Codex가 Windows에서)

1. **기록 검사.** 아무것도 바꾸지 않는다.
   ```powershell
   .venv\Scripts\python tools\asset_credit_candidates_check.py check
   ```
   기대 결과: `rows 24, candidates 17, hold 7, problems 0`, 종료 코드 0.
2. **실제 입력 해시 만들기.** 팩을 받아 둔 D: 폴더에서 한다. 저장소 밖에서만 한다.
   ```powershell
   Get-FileHash D:\ets_assets\inputs\<파일> -Algorithm SHA256
   ```
   결과를 저장소 밖 파일에 적는다(예: `D:\ets_tmp\credits\input_sha256.json`). 형식은 아래와 같다.
   ```json
   {"damit.pallas": {"file": "Pallas.shape", "sha256": "<64자리>"}, "usgs.triton": {"file": "<받은 파일 이름>", "sha256": "<64자리>"}}
   ```
   키는 JSON의 행 `id`이다(`sss.sun` … `usgs.triton`, 17개).
3. **대조.**
   ```powershell
   .venv\Scripts\python tools\asset_credit_candidates_check.py compare --sums D:\ets_tmp\credits\input_sha256.json
   ```
   - 행마다 결과가 하나씩 나온다:
     - `MATCH_REPO_RECORD`: 저장소가 이미 표기한 원본과 같음.
     - `DIFFERS_FROM_REPO_RECORD`: 다른 판이므로 표기를 새로 써야 함.
     - `NO_REPO_RECORD`: 대조할 기록 없음.
     - `MISSING`: 해시 없음.
     - `BAD_HASH`: 해시 형식이 틀림.
     - `UNKNOWN_ID`: 없는 행 이름.
   - 17개 모두 해시가 있어야 종료 코드 0이다.
   - HOLD 행은 대조하지 않는다.
4. **팩 동봉 문서 읽기.** 드라이브의 1.0 팩 ZIP 안에 README.md, SOURCES.md, CHANGES.md, SHA256SUMS.txt가 있다고 조립 안내 문서에 적혀 있다.
   - 이번에는 ZIP을 받지 않았으므로 내용을 읽지 않았다.
   - 3절의 "남은 확인" 항목, 즉 파일 이름, 판, 변경 내역, 프시케 모델 번호, 세 왜소행성 제작 진술은 이 문서들에서 채운다.
5. **권리 원문 확인.** 2절 표의 공식 페이지를 브라우저로 열어 라이선스 문장을 원문 그대로 옮긴다.
   - 옮긴 문장은 이 JSON의 증거에 `OFFICIAL_PAGE`로 추가한다.
   - 확인이 끝나도 등록기의 rights를 채우고 승인하는 일은 사용자 결정 후 별도 작업으로 한다. 등록기의 rights는 `status`, `license_id`, `credit`, `third_party_doc`, `valid_until`이다(`game/body_assets/validate.py`).

**검사 도구가 막는 것:**
- `CONFIRMED`·`APPROVED` 같은 승인 표시.
- 비공개 드라이브 링크.
- DAMIT 2010 논문이나 모델별 논문 누락.
- 트리톤 저자 인용 누락.
- 명왕성·카론 불일치를 "해결"로 바꾸는 것.
- 이유 없는 HOLD.
- 라이선스가 붙은 HOLD.
- 등록기에 없는 천체 ID.
- 잘못된 해시 형식.
- 18/4/17 개수 변화.

## 7. 확인한 것 (수치)

- 검사 도구 `check`: 24행, 후보 17, HOLD 7, 문제 0.
- 시험 `tests/test_m5d_asset_credit_candidates.py`: 21개 통과.
  - 정상 기록 통과 1.
  - 개수 확인 1.
  - 승인·해시 미기재 확인 1.
  - 등록기 무변경 1.
  - 오류 주입 15.
  - 대조 2.
- 빠른 테스트 전체(`-m "not slow"`, 이 환경 Linux에서 3묶음으로 나눠 실행): 1,149 + 941 + 1,042 = **3,132 통과, 102 건너뜀, 0 실패**.
- 제품 코드, 등록기, 기존 출처 문서: 변경 없음(`git diff --stat`에 docs와 tools, tests만).

## 8. 남은 문제

1. 공식 원문 확인 미완(2절의 8곳). 이 환경의 네트워크 또는 사이트 거부 때문이다. **미검증.**
2. 1.0 팩 동봉 문서(SOURCES, CHANGES, SHA256SUMS)를 읽지 않았다. 큰 ZIP 내려받기가 금지돼 있기 때문이다.
3. 17종 실제 입력 SHA-256이 없다. Codex가 6절 방법으로 채운다.
4. HOLD 7종은 3.4절의 자료가 생기기 전까지 그대로 둔다.
5. 화면 출처 표시(게임 안 크레딧 화면)는 이번 범위가 아니다. **미검증.**
