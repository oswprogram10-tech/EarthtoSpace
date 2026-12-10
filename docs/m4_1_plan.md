# M4-1 지도·지리 — 계획과 공통 계약

기준: 마스터 기획서 v4.1 9.2·9.8·9.9·11.8.2절. 시작 2026-12-10(사용자 승인).
이 문서의 "계약"은 병렬 작업자(워커)와 Claude Code가 함께 지키는 인터페이스다. 바꾸려면 Claude Code가 이 문서를 먼저 고친다.

## 0. 범위

포함:
- 역사적 지구 지도 기반: 4096×2048 ID 지도, State/Province 2계층, 해역 노드·운하, 고정 지리 앵커
- 영구 지리 ID와 조밀한 렌더 인덱스 분리
- 분할 주(Split State)와 프로빈스 단위 해방(`ReleaseRegionCommand.province_ids`)
- 물류 그래프 변경(간선 추가, 용량 변경·봉쇄, 운하 개통)과 캐시 무효화(I01의 정확한 키)
- 고지도풍 기본 테마, 교체 가능한 선언형 테마 애드온, 시대 자동/고정 설정
- 마우스 휠 연속 확대와 LOD(히스테리시스), 3D 지구본 카메라·광선 피킹
- 지구 공개 자산의 출처·라이선스·해시 원장과 변환 파이프라인
- I03: 같은 프레임의 캡처 이미지와 피킹 좌표

제외:
- 1836 실제 역사 소유권 데이터 → M4-2. 이번에는 매핑 형식과 검증만 만든다.
- 천체 3D와 새 우주 콘텐츠 → M5
- 군사 렌즈 → M4-4~5

기존 규칙, 2035·1957·M1 상태 해시, 저장 호환은 유지한다. 지리 블록이 없는 시나리오와 옛 저장 파일은 지금과 똑같이 돈다.

## 1. 작업 분담

> 2026-12-10 갱신: 워커 실행이 막혀 사용자 결정("네가 직접 구현해")으로 B·C·D 모두 Claude Code가 직접 구현했다. 아래 표는 원래 분담 계획이다. 결과는 `docs/m4_1_report.md`.

| 갈래 | 담당 | 고치는 곳(소유) | 읽기만 하는 곳 |
|---|---|---|---|
| A 지리 계약 핵심 | Claude Code | `game/core/*`, `game/politics/independence.py`, `game/economy/logistics.py`, `game/geo/regions.py`, `game/geo/graph.py` | — |
| B 지구 지도 생성 도구 | 워커 1 | `tools/build_earth_map.py`, `assets/maps/earth/*`, `data/geo/*`, `assets/THIRD_PARTY_ASSETS.md`, `assets/manifest/*`, `tests/test_earth_map_*.py` | `game/geo/schema.py` |
| C 3D 지구본·카메라·피킹·LOD | 워커 2 | `game/renderer/globe/*`, `tools/check_gpu_viewport.py`(I03), `tests/test_globe_*.py` | `game/geo/*`, `game/themes/style.py`, `game/core/state_diff.py` |
| D 테마 애드온 | 워커 3 | `game/themes/*`(단 `style.py`는 필드 추가만), `themes/*`, `tests/test_themes_*.py` | — |

- 공통 파일(`state.py`, `snapshot.py`, `persistence.py`, `commands.py`, `engine.py`, `main_window.py`, `viewport.py`, `pyproject.toml`)은 Claude Code만 고친다.
- 워커는 각자 git 작업 폴더·브랜치에서 일하고 푸시하지 않는다. 병합은 검수 뒤 하나씩 한다.
- `game/geo/schema.py`, `game/geo/fixtures.py`, `game/themes/style.py`는 Claude Code가 먼저 만든 계약 파일이다. 워커 3만 `style.py`에 기본값 있는 필드를 **추가**할 수 있고, 이름을 바꾸거나 지울 수 없다.

## 2. 계약 ① 지리 자산 형식 (`game/geo/schema.py`)

출력 폴더: `assets/maps/earth/`

**`earth_provinces.png`** — ID 지도
- 4096×2048 RGB 8비트 무손실 PNG, 정거원통(equirectangular) 도법
- x = 0..W-1은 경도 -180..+180, y = 0..H-1은 위도 +90..-90. 픽셀 중심은 `(x+0.5, y+0.5)`
- 픽셀 값 = `province_uid = R<<16 | G<<8 | B`. 0은 "데이터 없음"(금지, 생성 도구가 0을 남기면 실패)
- uid 범위: 육지 `1..0x7FFFFF`, 바다(해역 노드) `0x800000..0xBFFFFF`, 호수 `0xC00000..0xFFFFFF`

**`earth_geo.json`** — 표 (`schema: "earth_geo/1"`)
```
{ "schema": "earth_geo/1", "map_id": "earth_ne10m_v1", "width": 4096, "height": 2048,
  "projection": "equirectangular",
  "id_map": {"file": "earth_provinces.png", "sha256": "..."},
  "masks": {"coast": {"file": "...", "sha256": "..."}, "rivers": {...}},   # 선택
  "provinces": [ {"uid": 1, "code": "USA-3521", "kind": "land"|"sea"|"lake",
                  "state_code": "USA_FLORIDA" | "" (바다·호수),
                  "name": "Florida", "name_ko": "...", "adm0": "USA",
                  "lat": 28.1, "lon": -81.6, "area_km2": 151000.0, "pixels": 5120,
                  "coastal": true, "neighbors": [uid, ...]} ...],   # uid 오름차순
  "states": [ {"code": "USA_FLORIDA", "name": "Florida", "adm0": "USA", "province_uids": [...]} ...],
  "canals": [ {"code": "canal.suez", "name": "Suez", "sea_a": uid, "sea_b": uid,
               "land_province_uids": [...], "lat": .., "lon": ..} ],
  "source": {"dataset": "Natural Earth 10m admin-1", "version": "5.1.1", ...} }
```
- `provinces`는 uid 오름차순이다. **조밀한 인덱스(dense index) = 이 목록의 위치**이고 렌더러·시뮬레이션 배열이 이것을 쓴다. uid는 저장·데이터·애드온이 쓰는 영구 ID다.
- uid는 `data/geo/province_uid_registry.json`(코드 → uid)으로 고정한다. 자료를 다시 받아 재생성해도 기존 코드는 같은 uid를 받고, 새 코드만 뒤에 붙는다. 지워진 코드의 uid는 재사용하지 않는다.
- 이웃(`neighbors`)은 ID 지도에서 4방향으로 맞닿은 픽셀로 정한다. 경도 ±180은 이어 붙인다. 대칭이어야 한다.
- `schema.py`의 `load_geo(dir)`와 `validate_geo(geo, id_map)`가 이 규칙을 검사한다.

## 3. 계약 ② 시뮬레이션 쪽 지리 상태 (Claude Code)

시나리오 JSON의 선택 블록:
```
"geography": {"map_id": "earth_ne10m_v1",
              "region_provinces": {"<region code>": [uid, ...]}}
```

SimState에 추가하는 것:
- `province_uid` int32[P]: 영구 ID, 오름차순
- `province_region_id` int32[P]: 현재 속한 RegionNode의 조밀 인덱스. -1이면 시뮬레이션 밖(바다·미배정)
- `province_state_idx` int32[P]
- `state_codes` list[str]
- `region_uid` int64[R]
- `next_region_uid`
- `geo_map_id`

규칙:
- 지리 블록이 없으면 P=0이다. 해시에는 P>0일 때만 넣으므로 옛 해시가 유지된다. 옛 저장 파일은 기본값으로 읽힌다.
- 분할 주: `split_region(state, region_idx, province_uids)`가 RegionNode 행을 하나 추가하고 프로빈스를 옮긴다. 인구·현금·재고는 면적 비율로 나눠 옮기고 합계를 보존한다. 건물은 원래 주에 남긴다(M4-2에서 재검토).
- 해방: `ReleaseRegionCommand(province_ids=...)`가 먼저 분할한 뒤, 새로 생긴 지역을 해방한다.
- 물류 그래프 변경: `game/geo/graph.py`의 `add_edge`, `set_edge_capacity`, `open_canal`. 캐시는 I01의 정확한 키로 저절로 무효화된다.
- 렌더러는 `RendererFrameData`의 `province_region_index`(dense → region)로 상태 텍스처를 만든다.

## 4. 계약 ③ 지도 스타일 인터페이스 (`game/themes/style.py`)

`MapStyle`은 렌더러가 읽는 확정된 표현 값이다(불변 dataclass, 모든 필드에 기본값). 테마 로더(D)가 만들고, 렌더러(C)는 읽기만 한다.
- 렌즈 값의 의미 색(경고·위험)은 `LensPalette`의 공통 값이다. 테마가 의미를 바꿀 수 없고 대비 범위 안에서만 바꾼다.

## 5. 갈래별 완료 기준

**B 지도 도구**
- 자료를 내려받는 기능은 없다. `--source-dir`로 받은 원본을 읽는다.
- 같은 입력이면 출력이 바이트 단위로 같다(결정론).
- State는 450~600개, Province는 admin-1 전체(약 4,600)다.
- 해역 노드는 40~50개이고, 시드 목록으로 바다 픽셀을 나눈다. 운하는 수에즈·파나마이며 기본은 닫힘.
- 해안 여부, 이웃 대칭, uid 0 없음을 검사한다.
- 원장(출처 URL, 버전, 원본·출력 SHA-256, 라이선스: 퍼블릭 도메인)을 남긴다.
- 출력 크기를 보고한다.

**C 지구본**
- QOpenGLWidget + ModernGL. 구체 메시에 ID 텍스처(조밀 인덱스, -1 = 없음이라 `isampler2D`·`texelFetch`)와 상태 텍스처(RGBA32F·`texelFetch`)를 쓴다.
- 카메라: 드래그 회전, 휠 연속 확대(커서 아래 지점 유지).
- 피킹: 광선-구 교차 → 위경도 → 픽셀 → dense → region. 넘파이로 검증 가능해야 한다.
- LOD는 4단계(대륙·국가 / State / Province / 시설)이고 히스테리시스로 깜빡임을 막는다.
- GPU가 없으면 2D 정거원통 소프트웨어 대체 화면을 쓴다.
- I03: 같은 프레임에서 캡처와 피킹을 함께 얻는다.
- 프레임 평균·P95를 측정한다.

**D 테마**
- `theme.json` 매니페스트를 쓴다: `theme_id`, `schema_version`, `game_version_compat`, 이름, 저작자, 라이선스, 지원 시대·뷰·렌즈, 팔레트, 서체, 선 스타일, LOD 표식 규칙, 자산 경로.
- 경로·크기·형식을 검증한다. 누락·손상·미호환 테마는 기본 테마로 되돌린다.
- 기본 고지도풍 테마 1개와 교체 시험용 테마 1개를 둔다.
- 설정은 자동(시대 연동) / 고정이다. 설정 파일은 저장 파일과 분리하고, 애드온을 지워도 게임이 열려야 한다.
- 외부 실행 코드와 셰이더는 받지 않는다.

## 6. 검증 (M4-1 완료 판정)

- 기존 상태 해시 6개, 400주 `--assert` 3개, 전체 테스트가 모두 그대로 통과해야 한다.
- 지리 블록이 있는 합성 시나리오에서 다음을 확인한다.
  - 분할·해방 뒤 돈과 인구 보존
  - 시장·물류·인구 연결
  - 저장 복원 해시 동일
  - 운하 개통·봉쇄 시 경로 변화
- 지도 자산이 검증을 통과하고 원장이 완비돼야 한다.
- Windows 실기에서 지구본 렌더, 휠 확대·LOD, 피킹, 테마 전환을 확인하고, 프레임 측정값을 기록한다(측정 못 하면 "미검증").
