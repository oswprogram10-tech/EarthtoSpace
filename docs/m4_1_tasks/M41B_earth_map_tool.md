# M41B — 지구 지도 생성 도구 (Natural Earth → ID 지도)

계약: `docs/m4_1_plan.md` 2절, `game/geo/schema.py`. 모든 출력은 `load_geo()`의 검사를 통과해야 한다.

## 목표
Natural Earth 10m 원본에서 다음 파일을 결정론적으로 만든다.
- `assets/maps/earth/earth_provinces.png`
- `assets/maps/earth/earth_geo.json`
- `assets/maps/earth/earth_coast_mask.png`
- `assets/maps/earth/earth_rivers_mask.png`

## 입력 (이미 내려받아 있음. 도구가 내려받지 않는다)
`--source-dir` 기본값은 없다. 이번 실행 경로는 `D:/지도 게임/.cache/naturalearth`이고, 그 아래 폴더는 다음과 같다.
- `ne_10m_admin_1_states_provinces/` (v5.1.1, 4,596개)
- `ne_10m_coastline/`
- `ne_10m_lakes/`
- `ne_10m_rivers_lake_centerlines/`

모두 `.shp/.dbf` 형식이다. 읽기는 `pyshp`(`import shapefile`, encoding utf-8), 그리기는 Pillow다(둘 다 설치돼 있다).

## 구현 결정

**1. 파일과 실행**
- 파일은 `tools/build_earth_map.py` 하나다. 함수 단위로 나눠 테스트할 수 있게 한다.
- CLI 형식: `python tools/build_earth_map.py --source-dir <dir> --out assets/maps/earth --registry data/geo/province_uid_registry.json --seas data/geo/sea_nodes.json [--width 4096 --height 2048]`

**2. 프로빈스**
- admin-1 피처 하나가 프로빈스 하나다. 코드는 `adm1_code`다.
- uid는 레지스트리 JSON(`{"version":1,"next_land":N,"next_sea":..,"next_lake":..,"codes":{code: uid}}`)으로 고정한다.
  - 처음 만들 때는 코드를 정렬한 순서로 육지 `1..`, 해역 `0x800000..`, 호수 `0xC00000..`를 부여한다.
  - 이후 실행에서는 기존 코드의 uid를 유지하고, 새 코드에만 다음 번호를 준다. 사라진 코드는 레지스트리에 남기되 출력에서는 뺀다.

**3. 래스터화**
- Pillow `Image.new("I", (W,H), 0)` + `ImageDraw.polygon`(fill=uid)를 쓴다. 좌표는 경도 -180..180 → x 0..W, 위도 90..-90 → y 0..H다.
- 그리는 순서: 피처의 바깥 고리를 **면적이 큰 것부터** 그리고 구멍은 무시한다. 그러면 안쪽의 작은 고립 지역이 나중에 덮어쓴다. 면적이 같으면 코드 순서다.
- 픽셀이 0개인 프로빈스는 uid 순서대로 `latitude/longitude`(라벨 점)의 픽셀에 칠한다. 그 픽셀이 다른 프로빈스의 유일한 픽셀이면, 가장 가까운 "유일하지 않은" 픽셀을 고른다(거리가 같으면 y, x 순).
- 호수: `ne_10m_lakes` 중 래스터에서 픽셀 64개 이상인 것만 호수 프로빈스(uid 호수 범위, kind "lake")로 만든다. 나머지 호수는 그리지 않는다. 호수는 육지 위에 덮어 그린다.

**4. 바다 노드**
- `data/geo/sea_nodes.json`을 새로 만든다. 이름이 있는 해역 시드 40~50개이고, 항목은 `code`(예: `sea.north_atlantic`), `name`, `name_ko`, `lat`, `lon`이다.
  - 지중해, 홍해, 카리브해, 동태평양, 서태평양, 북해, 발트해, 흑해, 페르시아만, 벵골만, 남중국해, 동중국해, 일본해, 오호츠크해, 베링해, 멕시코만, 허드슨만, 북극해 등을 포함한다.
- 바다 픽셀(육지·호수가 아닌 곳)을 시드에서 시작하는 다중 출발 BFS(4방향, 경도 래핑)로 나눈다.
  - 동시에 도달하면 시드 순서가 빠른 쪽이 갖는다.
  - 어느 시드에서도 닿지 않는 바다 덩어리는 호수 프로빈스 `inland_water.<n>`으로 만든다(픽셀 수 내림차순, 같으면 첫 픽셀 순).

**5. 주(State) 묶기 (목표 450~600, 기본 목표 550, `--target-states`)**
- 시작 단위: 같은 `adm0_a3` 안에서 `region` 필드가 비어 있지 않으면 `(adm0_a3, region)`, 비어 있으면 피처 하나가 한 단위다.
- 그다음 총수가 목표 이하가 될 때까지 다음을 되풀이한다.
  - 면적(픽셀 수)이 가장 작은 주를 고른다.
  - 같은 나라 안에서 맞닿은 주 가운데 가장 작은 주와 합친다.
  - 동률이면 코드 순서로 정한다. 맞닿은 같은 나라 주가 없으면 그 주는 건너뛴다.
- 이 묶음은 "현대 행정구역에서 자동 생성"한 것이다. `earth_geo.json`의 `source.state_grouping = "auto_modern_admin1_v1"`로 표시한다. 1836 역사 매핑은 M4-2다.
- 주 코드: `f"{adm0_a3}_{slug(대표 이름)}"`이다. 대표 이름은 region 이름, 또는 가장 큰 구성원의 `name`이다. 겹치면 `_2`, `_3`을 붙인다. 이름은 영문 `name`, `name_ko`도 넣는다.

**6. 표 채우기**
- `neighbors`: 4방향 픽셀 인접에 경도 ±180 래핑을 더해 대칭으로 만든다.
- `coastal`: 육지 프로빈스가 바다 픽셀과 인접하면 참이다.
- `lat/lon`: 픽셀 중심의 평균이다. 경도는 원형 평균으로 구해 소수 4자리로 반올림한다.
- `area_km2`: 픽셀 면적(위도 cos 보정)의 합이다.
- 그 밖에 `pixels`, `adm0`, `name`, `name_ko`(`name_ko` 필드, 없으면 `name`)를 넣는다.

**7. 운하**
- 수에즈: sea_a=지중해, sea_b=홍해.
- 파나마: sea_a=카리브해, sea_b=동태평양.
- 해당 위치(수에즈 30.5N 32.35E, 파나마 9.1N 79.7W)의 육지 프로빈스 uid를 `land_province_uids`에 넣는다.

**8. 마스크**
- coast: 육지/물 경계 픽셀을 255로 한다(8비트 L).
- rivers: `scalerank <= 6`인 선을 폭 1로 그린다.

**9. 결정론과 기록**
- 같은 입력이면 출력 PNG·JSON이 바이트 단위로 같아야 한다. JSON은 `ensure_ascii=False, indent=1, sort_keys=False`, 고정 순서로 쓴다. PNG는 `compress_level=9, optimize=False`다.
- `earth_geo.json`의 `id_map.sha256`과 `masks.*.sha256`을 채운다.
- 원장:
  - `assets/manifest/earth_assets.json`에 원본 zip 4개와 출력 4개를 기록한다. 필드는 v4.1 9.9.5절의 원장 필드다: asset_id, source_page_url, download_url, provider, license_id "public-domain", license_url `https://www.naturalearthdata.com/about/terms-of-use/`, redistribution_status "allowed", retrieval_date 2026-12-10, original_format, original_sha256, conversion_tool+version, output_sha256, output 크기.
  - 원본 zip SHA-256은 다음과 같다.
    - admin_1: `efc59726337323058f9446210adc96673179cd344e053666ee3d28cb58ba2b05`
    - coastline: `bfa04cdbcbef07ef90dfca1dabb48062eca29900a113df0f389303e255484017`
    - lakes: `0803a06f9c3cb4671d89b68c48b142aad9366ba40f665245e12a913fbc61722a`
    - rivers: `ded71b01870855ccfe19b51f2ec14c9bb48fae23c0e9f3c11974d426433b5c38`
    - 다운로드 주소: `https://naciscdn.org/naturalearth/10m/{cultural|physical}/<이름>.zip`
  - `assets/THIRD_PARTY_ASSETS.md`에 사람이 읽는 크레딧("Made with Natural Earth")과 위 표를 쓴다.

**10. 끝나면 출력**
- 총 프로빈스(육지·바다·호수), 주 수, 0픽셀 보정 수, 출력 파일 크기, 실행 시간을 출력한다.

## 테스트 (`tests/test_earth_map_build.py`)
- pyshp로 tmp 폴더에 작은 가짜 shapefile 세트(나라 2개, 피처 6개, 호수 1개, 강 1개)를 만들고, 작은 크기(512×256)에 시드 3개로 도구 함수를 돌린다.
  - `load_geo` 통과, 이웃 대칭, 0픽셀 보정, 레지스트리 재실행 시 uid 유지, 새 코드 추가 시 기존 uid 불변, 두 번 실행 출력 바이트 동일을 검사한다.
- 커밋한 실제 자산에 `load_geo("assets/maps/earth")`를 돌린다. 프로빈스 4,000개 이상, 주 450~600, 해역 40~50, 운하 2개, 원장의 output_sha256이 실제 파일과 일치하는지 검사한다.

## 건드리지 말 것
- `game/` 아래 전부(특히 `game/geo/schema.py`). 계약이 안 맞으면 멈추고 질문한다.
- `pyproject.toml`, 다른 테스트, `.cache/` 원본.

## 완료 확인
- [ ] 실제 자산 4개와 표·레지스트리·시드·원장을 생성해 커밋했다(PNG 크기 보고).
- [ ] 같은 명령을 두 번 실행해 SHA-256이 같다.
- [ ] `pytest -m "not slow"` 전체 통과.
