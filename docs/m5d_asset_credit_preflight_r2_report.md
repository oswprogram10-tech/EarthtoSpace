# 1.0 천체 자산 권리 고지 검사 도구 R2 (m5d/asset-credit-preflight-r2)

- **출발점:** 조사 기록 `research/m5d-asset-credits-r1` `3e90b5da`.
- **병합:** main을 두 번 보통 병합했다.
  - 먼저 지시된 `17d3b49a10877869e61b965e83f6558964b2b260`(#50).
  - 작업 중 main이 `854da49bd2f555b919f673a1f884c9b56ac31015`(#51)로 바뀌어 그것도 합쳤다.
  - 두 번 모두 충돌은 HANDOFF 맨 위 줄뿐이었고, 양쪽 줄을 모두 남겼다(지워진 줄 0).
  - main과 다른 파일은 이 작업의 6개뿐이다(조사 기록, 조사 보고서, 도구, 시험 2개, HANDOFF). 이 보고서를 더하면 7개다.
- **성격:** 조사 기록과 검사 도구만 다루는 후보다.
  - 바꾸지 않은 것: 제품 코드, 등록기(`assets/bodies/body_asset_ids.json`), `assets/THIRD_PARTY_ASSETS.md`, 권리 표시, GLB.
  - 하지 않은 것: 활성화, 배포, main 병합. 자산을 외부에 올리거나 커밋하지도 않았다.
  - 공개된 공식 출처만 적었다. 비공개 경로·링크는 적지 않았다.

## 1. 무엇이 문제였나

독립 검수(D:)에서 아래 결함이 나왔다.

- 17종 후보 가운데 15종은 저장소에 원본 해시 기록이 없다(`NO_REPO_RECORD`).
- 이 15종에 아무렇게나 만든, 형식만 맞는 SHA-256을 넣었다. 기록이 있는 나머지 2종(팔라스, 히기에이아)만 맞추면 `compare`가 **통과**했다.
- 원인: 비교할 기준이 없는 해시를 "문제없음"으로 셌다. 해시 자체는 아무것도 증명하지 못한다.

이 브랜치에서 R1 도구로 재현해도 같았다: 가짜 15개 + 일치 2개 → `ok = True`.

## 2. 무엇이 바뀌었나

### 2.1 `compare`: 확실하지 않으면 통과하지 않음 (fail closed)

결과는 세 가지다.

| 판정 | 뜻 | 종료 코드 |
|---|---|---|
| **PASS** | 모든 후보의 모든 필요 파일이 확인됨. 문서에 기록된 기준 해시와 같고, 파일 이름·크기·공식 출처가 맞음. **권리 승인은 아님.** | 0 |
| **UNVERIFIED** | 기록과 어긋나는 것은 없지만 확인이 덜 됨. 파일이 빠졌거나, 출처 정보가 없거나, 비교할 기준 해시가 없음. | 3 |
| **HOLD** | 기록과 어긋나거나 입력이 잘못됨. | 1 |

HOLD가 되는 경우:
- 해시가 다름, 크기가 다름, 이름이 다름;
- 공식 주소가 아닌 출처(비슷한 가짜 도메인, http 포함);
- 없는 행, 필요 없는 역할;
- 한 역할에 파일 여러 개;
- HOLD 행에 입력을 넣음 (예전에는 조용히 무시했다);
- 서로 다른 파일에 같은 해시;
- JSON 키 중복 (예전에는 뒤의 것이 앞의 것을 조용히 덮었다);
- R1의 단순 입력 형식.

핵심 규칙: **기준 해시가 없는 파일은 해시를 넣어도 UNVERIFIED다.** 기준은 입력 파일이 아니라 git에 기록된 문서에서만 온다.

기타:
- 출력에는 파일 이름만 찍는다. 검수자 컴퓨터의 폴더 경로는 찍지 않는다(Windows `D:\...`와 `/home/...` 모두).
- 입력 형식 (파일마다 역할, 해시, 크기, 출처):

```json
{"schema": "ets.asset_credits.inputs/1",
 "rows": {"sss.earth": {"day":    {"file": "...", "sha256": "...", "bytes": 0, "source_url": "https://...", "retrieved": "YYYY-MM-DD"},
                        "clouds": {"file": "...", "sha256": "...", "bytes": 0, "source_url": "https://...", "retrieved": "YYYY-MM-DD"}}}}
```

실행:

```bash
python tools/asset_credit_candidates_check.py compare --inputs inputs.json
```

### 2.2 파일별 근거 표(evidence matrix), 문서 형식 2

후보마다 `input_files` 칸이 생겼다. 필요한 파일은 모두 19개다.

| 행 | 필요한 파일(역할) | 기준 해시 | 기준의 근거 |
|---|---|---|---|
| SSS 지구 | 낮 지도 `day` + 구름 `clouds` | 없음 | — |
| SSS 금성 | 표면 `surface` + 대기 `atmosphere` | 없음 | — |
| SSS 나머지 8종 | 텍스처 1개씩 | 없음 | — |
| DAMIT 프시케 (model 1806) | 형상 1개 | 없음 | — |
| DAMIT 팔라스 (model 4395) | `shape.txt` | `43a882fc…f3a6` | 저장소 기록 `assets/maps/provinces/pallas/surface_runtime_manifest.json` |
| DAMIT 히기에이아 (model 4392) | `shape.txt` | `783fd95c…53f2` | 저장소 기록 `assets/maps/provinces/hygiea/surface_runtime_manifest.json` |
| USGS 이오 | `Io_GalileoSSI-Voyager_Global_Mosaic_ClrMerge_1km.tif` | `135f88cb…81ac`, 196,637,696 B | 공식 내려받기 |
| USGS 가니메데 | `Ganymede_Voyager_GalileoSSI_Global_ClrMosaic_1435m.tif` | `da47087e…5a33`, 199,204,541 B | 공식 내려받기 |
| USGS 칼리스토 | `Callisto_Voyager_GalileoSSI_global_mosaic_1km.tif` | `e1f0bd2e…baa3`, 114,640,717 B | 공식 내려받기 |
| USGS 트리톤 | `Triton_Voyager2_ClrMosaic_GlobalFill_600m.tif` | `f20ed332…07db`, 299,994,887 B | 공식 내려받기 |

- 지구 2개 + 금성 2개가 P팩 "텍스처 12장 / 천체 10개"의 차이를 설명한다(검수 근거).
- **USGS 4개 새 해시:** 이 클라우드 세션에서 `planetarymaps.usgs.gov/mosaic/…` 공식 주소에서 한 번 받아 흘려보내며 SHA-256을 계산했다(2026-12-22).
  - 저장하거나 커밋하지 않았다.
  - 받은 바이트 수는 서버의 Content-Length와 같다.
  - Last-Modified와 ETag도 기록했다.
  - 검수에서 "네 USGS TIFF 새 해시는 돌리지 않음"이라고 했던 부분이다. 이제 비교할 기준이 생겼다.
- **나머지 13개 파일**(SSS 12, 프시케 1)은 기준 해시가 없다. 원본을 여기서 받을 수 없어서(solarsystemscope.com과 damit.cuni.cz에 접속할 수 없음) 가짜 값 대신 비워 두었다. 그래서 이 13개는 **UNVERIFIED**로 나온다.

`check`가 새로 막는 것:
- 지구·금성 파일 구성이 다름;
- 기준 해시에 근거가 없음;
- 저장소 기록 근거가 가리키는 파일에 그 해시가 실제로 없음;
- 공식 내려받기 근거의 날짜·크기가 맞지 않음;
- 문서에 로컬 경로가 들어감;
- 형식 1의 칸(`input_sha256`)이 남아 있음.

### 2.3 출처·고지 문구 갱신

**Solar System Scope 10종** (CC BY 4.0)
- 표기 후보: "Texture: Solar System Scope (INOVE), based on NASA data, CC BY 4.0, modified".
- 표기 틀에 `Changes:` 변경 고지를 넣었다.
- 지구 변경 고지 틀: "구름 텍스처를 낮 지도 위에 screen 합성 83 %로 얹음".
- 공식 페이지 원문은 이 환경에서 읽지 못했다. 검수 근거(USER_BRIEF)로 기록했다.

**DAMIT 3종**
- model 1806(프시케), 4395(팔라스), 4392(히기에이아).
- 셋 모두 공통 인용 Ďurech et al. (2010) A&A 513, A46과 모델별 논문을 둔다.
  - 팔라스: Marsset et al. (2020).
  - 히기에이아: Vernazza et al. (2020).
  - **프시케 model 1806의 논문은 저장소에 기록이 없고 DAMIT 페이지에도 접속할 수 없어 비워 두었다(남은 일).**

**USGS 4종**
- 이 세션에서 공식 제품 페이지를 직접 읽었다. 페이지 SHA-256을 기록했다.
- 원문 "Access Constraints: public domain"을 옮겼다.

| 천체 | 정확한 제품 | 페이지 원문 |
|---|---|---|
| 이오 | Io Galileo SSI / Voyager Color Merged Global Mosaic 1km | 저자 USGS Astrogeology Science Center, 원작 Planetary Data System; Access Constraints: public domain; Use Constraints: None |
| 가니메데 | Ganymede Voyager - Galileo SSI Color Global Mosaic 1.4km | Access Constraints: Public domain; Use Constraints: None |
| 칼리스토 | Callisto Galileo/Voyager Global Mosaic 1km | Access Constraints: public domain; Use Constraints: None |
| 트리톤 | Triton Voyager 2 Global Color Mosaic 600m | 저자 Lunar and Planetary Institute; 원작 NASA, Jet Propulsion Laboratory, Dr. Paul Schenk; 발행 USGS Astrogeology Science Center, 2014-08-21; Access Constraints: public domain; **Use Constraints: Please cite authors**; Edition Name PIA18668 |

- R1이 고른 이오 제품("Io Voyager - Galileo SSI Global Mosaic 1km", 63 MB)은 검수가 지정한 색 합성 제품과 다른 제품이었다. 그래서 바로잡았다.
- 트리톤 표기 틀: LPI; NASA/JPL/Dr. Paul Schenk; USGS; PIA18668; "please cite authors".

**HOLD 유지**
- 7종: 직접 만든 3종(하우메아·마케마케·에리스), 베누, 류구, 명왕성, 카론.
- 명왕성·카론 DOI 불일치는 미해결 그대로다.
- 천왕성 위성 5종(미란다·아리엘·움브리엘·티타니아·오베론)은 R2 검수대로 HOLD로 따로 기록했다(`held_outside_record`). 후보로 올리면 `check`가 막는다.

## 3. 어떻게 확인했나

**결함 재현과 수정**
- R1 도구: 가짜 15 + 일치 2 → 통과(`ok = True`).
- R2: 같은 상황 → **UNVERIFIED**, 종료 코드 3. 기준이 없는 13개 파일은 `NO_REFERENCE`로 나온다.

**새 시험 70개 통과** (`tests/test_m5d_asset_credit_preflight_r2.py`)
- 시험용 사본에서 19개 파일 모두에 기준을 주면 PASS가 나온다(PASS가 실제로 가능함을 확인).
- 거기서 하나씩만 바꾼 25가지가 모두 UNVERIFIED나 HOLD가 된다. 예:
  - 지구 구름 누락, 금성 대기 누락;
  - 구름 두 개;
  - 낮·구름 해시 맞바꿈;
  - 금성 대기 칸에 표면 파일;
  - 대문자·짧은 해시, 크기·이름 불일치;
  - 가짜 도메인, http;
  - 날짜 형식;
  - 없는 행·역할, HOLD 행 입력.
- 그 밖에 확인한 것:
  - 입력이 비어 있음 → UNVERIFIED.
  - 문서 자체가 망가짐 → HOLD.
  - JSON 키 중복·읽을 수 없는 파일 → HOLD.
  - 출력에 폴더 경로 없음.
- `check`가 잡아야 할 문서 결함 27가지를 각각 잡는다.

**도구가 결함을 놓치지 않는지(일부러 망가뜨려 보기)**
- "기준 없는 해시 = 통과"로 되돌리면 시험 3개가 실패했다.
- "같은 해시 두 파일" 규칙을 끄면 시험 1개가 실패했다.
- 둘 다 확인 후 원래대로 되돌렸다.

**기존 R1 시험 21개 통과.** 기대값을 바꾼 4개와 이유:
- 문서에 입력 해시 칸이 없어짐.
- `"abc"` 해시 검사가 `input_files` 안으로 옮겨짐.
- `compare` 결과가 `(result, ok)`에서 판정 세 가지로 바뀜.
- `test_compare_passes_only_when_all_17_have_hashes`는 **결함 자체를 기대값으로 삼고 있었다**(가짜 해시 하나로 17종 통과). 반대로 바꾸어 `test_compare_never_passes_on_made_up_hashes`가 되었다.

**`check` 실제 문서:** 24행, 후보 17, HOLD 7, 문제 0.

**빠른 전체 시험:** 4절.

## 4. 빠른 전체 시험

- 대상: 커밋 `7fb5e28` (main `17d3b49` 병합 뒤 수정 커밋), `-m "not slow"`.
- 메모리 때문에 두 묶음으로 나누고, 무거운 파일 5개는 따로 돌렸다.

| 묶음 | 결과 |
|---|---|
| 묶음 1 | 1,471개 통과, 69개 건너뜀 |
| 묶음 2 | 1,871개 통과, 34개 건너뜀 |
| 무거운 파일 5개 | 2 + 10 + 19 + 101 + 82 = 214개 통과 |
| **합계** | **3,556개 통과, 103개 건너뜀, 실패 0** |

- `854da49` 병합 커밋 `52100c1`에서 다시 돌린 시험: 권리 시험 2개 파일과, `17d3b49` 뒤 main이 바꾼 시험 12개 파일.
  - 결과: 615개 통과, 4개 건너뜀, 실패 0. `check`는 문제 0.
- main과 다른 파일은 조사 기록·도구·시험·보고서·HANDOFF뿐이다. 제품 코드는 main과 같다.

## 5. 남은 일과 미검증

- **SSS 12개·프시케 1개는 기준 해시가 없어 UNVERIFIED이다.** PASS까지 가려면:
  1. 공식 원본(solarsystemscope.com, damit.cuni.cz)을 새로 받는다.
  2. 그 해시를 `reference_evidence`(`OFFICIAL_DOWNLOAD`: 주소, 날짜, 크기)와 함께 문서에 기록하고 커밋한다.
  3. 팩 파일을 비교한다.
  - 팩 파일의 해시만으로는 기준이 되지 않는다. 이 환경은 두 사이트에 접속할 수 없다.
- **USGS 4개는 기준이 생겼지만, 실제 1.0 모델이 쓴 파일과의 대조는 D:에서 해야 한다.** 크기를 줄이거나 다시 저장한 사본이면 해시가 달라 HOLD가 맞다. 그때는 원본과 변경 내역을 따로 기록한다.
- 프시케 model 1806의 모델별 논문이 없다.
- SSS·DAMIT 공식 페이지 라이선스 문장 원문은 이 환경에서 읽지 못했다(검수 근거로만 기록).
- 권리 승인, 등록기 표시, 활성화는 하지 않았다. PASS가 나와도 승인이 아니다.
