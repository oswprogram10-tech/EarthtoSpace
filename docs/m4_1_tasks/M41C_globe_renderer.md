# M41C — 3D 지구본 렌더러·카메라·피킹·LOD (+ I03)

계약: `docs/m4_1_plan.md` 2·4·5절, `game/geo/schema.py`, `game/geo/fixtures.py`, `game/themes/style.py`(읽기만). 실제 지구 지도는 다른 작업이 만드는 중이다. 이 작업은 `game.geo.fixtures.write_synthetic_geo()`로 만든 합성 지도로 개발·테스트한다. 같은 계약이라 실제 지도로 바꿔 끼우면 그대로 돌아야 한다.

## 구현 결정 (모두 새 폴더 `game/renderer/globe/`)

**1. `camera.py` — `OrbitCamera`**
- 상태: `yaw_deg`, `pitch_deg`(-85..85), `distance`(지구 반지름 1 기준, 표면에서 카메라까지. 범위 0.05..6.0), `fov_deg=35`.
- 메서드:
  - `view_matrix()`, `proj_matrix(aspect)` (float32 4×4, 넘파이)
  - `ray_from_ndc(x, y, aspect) -> (origin, dir)`
  - `rotate_by(dx_px, dy_px, viewport_h)`: 회전 속도는 거리에 비례한다.
  - `zoom_at(steps, ndc_x, ndc_y, aspect)`: 휠 한 칸에 `distance *= 0.87**steps`. 확대 전에 커서 아래 구면 점을 구해 두고, 확대 뒤 그 점이 같은 화면 위치에 오도록 yaw/pitch를 보정한다. 커서가 구 밖이면 중심 기준이다.
  - `snapshot()`: 불변 튜플이다. I03에서 프레임과 함께 기록한다.

**2. `picking.py` (순수 넘파이. GL·Qt 없이 테스트 가능해야 한다)**
- `ray_sphere(origin, dir) -> t|None`
- `latlon_of_point(p)`: 구면 좌표계는 +Y가 북극, 경도 0이 +Z, 경도 +90이 +X다.
- `pick(camera_snapshot, ndc_x, ndc_y, aspect, dense_map) -> dense_index|-1`: 위경도에서 픽셀을 구할 때 `schema.pixel_of_latlon`을 쓴다.
- `region_of_dense(dense, province_region_index)`

**3. `mesh.py`**
- UV 구 생성(`lat_segments`, `lon_segments`, 정점에 위치·uv). LOD별 세그먼트 수를 바꿀 수 있다.
- 경도 ±180 이음매에서 uv가 끊기지 않게 정점을 복제한다.

**4. `lod.py` — `LodTracker(rules: LodRules)`**
- `update(distance) -> level(0..3)`, `MapStyle.lod`의 `enter`와 `hysteresis`를 쓴다.
- 경계 근처를 오가도 히스테리시스 폭 안에서는 단계가 바뀌지 않는다.
- `label_candidates(level, geo, province_region_index)`: 단계별로 라벨을 고른다. 0단계는 owner region 그룹의 대표점, 1단계는 State 중심, 2단계는 Province 중심이다. 결과는 `(text, lat, lon, kind)`다.

**5. `gpu.py` — `GlobeRenderer(ctx)`** (ModernGL, OpenGL 3.3 Core)
- 텍스처:
  - dense ID 맵: `ctx.texture((W,H), 1, data, dtype="i4")` + `isampler2D` + `texelFetch`. 필터는 NEAREST다.
  - 프로빈스 상태: RGBA32F 2D, 가로 1024 고정, 세로 = ceil(P/1024). texelFetch로 읽는다.
  - 행은 두 개다. 0 = 표시색(소유국 색, 선택·호버 플래그 포함), 1 = (region index, state index, kind, owner/country group id)다.
- 프래그먼트 셰이더:
  - 위경도에서 ID 픽셀을 구하고, 이웃 픽셀(±1)과 region·state·kind를 비교해 국경, 주 경계, 프로빈스 경계, 해안선을 그린다. 선 굵기와 색은 `MapStyle`을 따르고, LOD 단계별로 프로빈스·주 경계 표시를 켜고 끈다.
  - 고지도풍 기본: 종이색 위에 소유국 색을 `owner_tint_strength`로 섞고, 바다는 `ocean`/`ocean_deep`(위도 기반 단순 그라데이션), 간단한 램버트 음영을 준다.
- 상태 업로드:
  - `set_frame(province_region_index, region_rgba)`는 바뀐 경우에만 업로드한다.
  - `set_geo(geo, dense_map)`는 지도를 바꿀 때만 쓴다.
- ModernGL에 없는 `Context.buffer_texture`는 쓰지 않는다.

**6. `widget.py` — `GlobeViewport(QOpenGLWidget)`**
- 시그널: `region_selected(int)`, `province_hovered(int)`.
- 메서드: `set_geo(geo, uid_map)`, `set_frame_data(RendererFrameData)`, `set_style(MapStyle)`.
- 조작: 왼쪽 드래그 회전, 휠 확대(커서 초점), 왼쪽 클릭 선택, 더블클릭 시 기본 시점.
- 라벨: QPainter 오버레이로 그린다. 앞면(카메라를 향한 반구)의 후보만 그리고, 겹치면 생략한다.
- `renderer_status()`: frames_drawn, gpu, error, last_frame_ms, lod_level.
- GL 3.3이 안 되거나 그리다 실패하면 2D 정거원통 소프트웨어 화면으로 대체한다. 넘파이로 색칠한 QImage를 쓰고, 같은 피킹 함수를 2D용으로 제공한다. 실패 이유도 기록한다.
- 기존 `game/renderer/viewport.py`와 `main_window.py`는 고치지 않는다. 연결은 Claude Code가 한다.

**7. I03 — 같은 프레임 보장**
- `GlobeViewport.capture_frame()`은 `(QImage, camera_snapshot, frame_serial)`을 함께 돌려준다.
- 피킹 검증은 그 snapshot으로 한다. 같은 frame_serial의 이미지 픽셀 위치에서 넘파이 피킹을 하고, 렌더 색이 그 프로빈스 색과 일치하는지 본다.
- 이 방식을 새 도구 `tools/check_globe_viewport.py`에 넣는다(기존 `check_gpu_viewport.py`와 같은 종료 코드 규칙: 0/1/2).
- 기존 `check_gpu_viewport.py`도 화면 노드 좌표와 이미지를 같은 paint 직후에 함께 기록하도록 고친다. 고치기 전에 기존 실패 원인을 추정해 보고서에 쓴다.
- **검사 기준을 느슨하게 하지 않는다.**

**8. `tools/bench_globe.py`**
- 오프스크린(standalone context, 1600×900)에서 확대 단계별로 300프레임씩 그려 평균, P95, 텍스처 업로드 시간을 출력한다. 합성 지도와 `--geo-dir` 실제 지도를 모두 지원한다.

## 테스트 (`tests/test_globe_*.py`)
- 넘파이만 쓰는 테스트:
  - 카메라 행렬·광선 왕복
  - 휠 확대 후 커서 아래 위경도 유지(오차 0.05° 이하)
  - 경도 ±180 피킹
  - LOD 히스테리시스(경계 ±5%를 오가도 단계 불변)
  - 라벨 후보
- GL 테스트: `moderngl.create_standalone_context(require=330)`가 안 되면 skip한다(`tests/test_d04_gpu_renderer.py` 방식). 합성 지도를 오프스크린으로 렌더해 화면 중앙 픽셀 색이 피킹된 프로빈스의 표시색과 맞는지(LOD 0, 경계선 아닌 위치) 확인한다.

## 건드리지 말 것
- `game/core/*`, `game/geo/*`, `game/themes/*`, `game/renderer/viewport.py`, `game/renderer/gpu.py`, `game/ui/*`, `pyproject.toml`.
- 계약이 부족하면 멈추고 질문한다.

## 완료 확인
- [ ] 넘파이 테스트와 GL 테스트가 통과한다(GL을 skip했다면 이유를 보고).
- [ ] `tools/check_globe_viewport.py`를 실제 창에서 실행한 결과(종료 코드, 출력)를 보고한다.
- [ ] `tools/bench_globe.py` 합성 지도 결과를 보고한다.
- [ ] `pytest -m "not slow"` 전체 통과.
