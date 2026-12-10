# M41D — 선언형 지도 테마 애드온

계약: `docs/m4_1_plan.md` 4·5절, `game/themes/style.py`. `style.py`에는 기본값 있는 필드를 **추가**만 할 수 있고, 기존 필드 이름·기본값은 바꾸지 않는다. 기획서 v4.1 9.8.1절을 따른다.

## 구현 결정

**1. 패키지 형식** — 폴더 하나 + `theme.json`
```
{ "theme_id": "builtin.antique", "schema_version": 1,
  "game_version_compat": ">=0.3.6,<0.5",
  "display_name": "고지도", "author": "...", "license": "CC0-1.0",
  "eras": [1, 2],                 # 자동 모드에서 이 테마를 쓰는 시대
  "views": ["EARTH"], "lenses": ["political", ...],
  "style": { ... MapStyle 필드와 같은 이름. 색은 "#RRGGBB", "#RRGGBBAA" 또는 [r,g,b,a] 0..1 ...,
             "lod": {...}, "lens": {...} },
  "assets": { "paper_texture": "textures/paper.png" } }
```
- `style`에서 빠진 필드는 `DEFAULT_STYLE` 값을 쓴다.

**2. `game/themes/manifest.py`**
- `parse_manifest(dict, package_dir) -> ThemeManifest | ThemeError`
- 검증 항목:
  - 필수 키, 타입
  - theme_id 형식: `^[a-z0-9_]+(\.[a-z0-9_]+)+$`
  - schema_version == 1
  - `game_version_compat` 범위: 게임 버전은 `importlib.metadata.version("solaris-grand-strategy")`, 실패하면 `"0.3.6"`
  - 색 형식과 0..1 범위
  - 숫자 범위: 선 굵기 0..8, 글자 크기 4..48, LOD enter는 감소 순서, hysteresis 0..0.5
- 자산 경로:
  - 패키지 안의 상대 경로만 허용한다(`..`, 절대 경로, 심볼릭 링크로 밖을 가리키는 것 금지).
  - 확장자는 png/jpg, 파일 크기 16MB 이하, 이미지 크기 8192 이하다(Pillow로 헤더만 읽는다).
- 알 수 없는 키는 경고 목록에 넣고 무시한다.
- 패키지 안에 `.py .pyc .dll .exe .glsl .vert .frag .comp` 파일이 있으면 거부한다(외부 실행 코드·셰이더 없음).
- 오류 메시지는 플레이어가 읽을 한국어다.

**3. `game/themes/loader.py` — `ThemeRegistry`**
- 내장 폴더 `game/themes/builtin/*`와 사용자 폴더(인자로 받음. 기본값은 저장소 루트 `themes/`)를 찾는다.
- 같은 theme_id가 둘이면 내장이 이기고 경고를 남긴다.
- 손상·미호환 패키지는 목록에 "사용 불가 + 이유"로 남기고 고를 수 없게 한다.
- `resolve(theme_id) -> MapStyle`: 없거나 사용 불가면 `builtin.antique`로 되돌리고 이유를 돌려준다.
- `resolve_for_era(era, settings) -> (MapStyle, reason)`

**4. `game/themes/settings.py` — `MapThemeSettings`**
- 필드: `mode: "auto"|"fixed"`, `theme_id: str`, 기본값 auto / builtin.antique.
- `load(path)`와 `save(path)`가 있다. 손상된 파일은 기본값과 경고를 돌려주고, 쓰기는 원자적으로 한다(임시 파일 후 교체).
- 설정 파일은 저장 파일과 별개다. 경로는 인자로 받는다. 기본 경로를 계산하는 함수 `default_settings_path()`는 `%APPDATA%/EarthtoSpace/settings.json`이고, 테스트는 tmp만 쓴다.
- 자동 모드: 시대 → 테마 순으로 고른다. 가능한 테마 가운데 `eras`에 그 시대가 있는 것을 고르고, 여럿이면 내장 우선, 그다음 theme_id 순이다. 없으면 기본 테마다.
- 고정 모드: 그 테마를 계속 쓴다. 지워졌으면 기본 테마로 표시하되, 설정값은 지우지 않는다(다시 설치하면 복귀).

**5. 내장 테마**
- `game/themes/builtin/antique/theme.json`: 값이 `DEFAULT_STYLE`과 같고, eras [1,2,3,4,5,6]이다(다른 시대 프리셋이 아직 없으므로 대체 역할).
- 종이 질감 `textures/paper.png`: 512×512, 결정론적 넘파이 노이즈(시드 고정)로 만든다. 만드는 스크립트 `tools/make_paper_texture.py`도 커밋한다. 라이선스는 CC0(자체 생성)이다.

**6. 교체 시험 테마**
- `themes/test_survey/theme.json`: "근대 측량도(시험)"이고 eras [3]이다. 색과 선 굵기를 확실히 다르게 하되, `lens` 의미 색은 대비 범위 안에서만 바꾼다.
- 정식 아트가 아니라 애드온 계약 시험용임을 display_name과 README에 밝힌다.

**7. 렌즈 의미 색 보호**
- 테마가 `lens`를 바꿀 때 good/warn/bad의 색상(hue) 순서와 서로 간 대비(상대 휘도 차 0.15 이상)가 유지되지 않으면 그 테마의 `lens`를 무시하고 기본값을 쓴다. 경고도 남긴다.

## 테스트 (`tests/test_themes_*.py`)
- 다음 경우마다 결과를 확인한다.
  - 내장·시험 테마 로드
  - 필드 일부만 있는 테마의 기본값 채움
  - 손상된 JSON, 미호환 버전, 경로 탈출(`../x.png`), 실행 파일 포함, 너무 큰 이미지
  - 같은 ID 충돌
  - 자동 모드 시대 전환(1→기본, 3→test_survey)
  - 고정 모드에서 테마 삭제 후 복귀
  - 설정 손상 파일
  - 렌즈 대비 위반 무시
- `resolve()` 결과가 시뮬레이션 상태를 건드리지 않는지 확인한다: 테마를 바꿔도 `SimulationCore` 상태 해시가 같은지 `data/scenario_2035.json`으로 3주 돌려 비교한다.

## 건드리지 말 것
- `game/core/*`, `game/geo/*`, `game/renderer/*`, `game/ui/*`, `pyproject.toml`.
- `style.py`의 기존 필드.

## 완료 확인
- [ ] 위 테스트가 모두 통과한다.
- [ ] `pytest -m "not slow"` 전체 통과.
- [ ] `style.py`에 필드를 추가했다면 목록과 이유를 보고한다.
