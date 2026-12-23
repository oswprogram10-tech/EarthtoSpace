# 새 천체 개척 공용 인터페이스 계약 (ETS-M5B-SOLID-WORLD-EXPANSION-R1)

대상: 거대 행성 4개(목성·토성·천왕성·해왕성) 어댑터를 맡은 병렬 작업자, 그리고 이 코드를 고칠 사람.
공용 코드는 `game/space/frontier.py`이고, 고체 31개 쪽은 `game/space/solid_worlds.py` + `data/m5b/solid_worlds.json`이다.

## 1. 누가 무엇을 고치나

| 파일 | 담당 | 비고 |
|---|---|---|
| `game/space/frontier.py`, `commands.py`, `engine.py`, `state.py`, `persistence.py`, `loader.py`, `market.py`, `logistics.py` | 고체 작업(이 브랜치) | 거대 행성 쪽은 고치지 않는다 |
| `game/space/solid_worlds.py`, `data/m5b/solid_worlds*.json`, `tests/test_m5b_solid_worlds*.py`, `tools/m5b_solid_*` | 고체 작업 | |
| 새 `game/space/<이름>.py`, 자기 자료, 자기 시험 | 거대 행성 작업 | 자기 브랜치 |
| `frontier.adapters()`의 한 줄(가져오기와 목록) | **합칠 때만** | 두 작업이 만나는 유일한 줄. 이 브랜치가 먼저 들어간 뒤 거대 행성 브랜치에서 자기 모듈 이름을 뒤에 더한다 |

거대 행성 작업은 `m5b/giant-orbital-settlement-r1`에 있다. `066528f`까지는 독립 모듈이었고, `306960f`(R2)부터는 이 공용 규칙의 어댑터다. 궤도 거점에 필요한 공용 코드 변경은 그쪽의 `docs/m5b_giant_orbit_shared_request.patch`에 요청으로 있으며 **아직 넣지 않았다**.
두 브랜치를 합치면 `docs/HANDOFF.md`만 충돌한다. 함께 지키는 약속은 6절에 있다.

## 2. 어댑터가 내놓는 것

모듈에 `WORLD_ADAPTER = WorldAdapter(kind, catalog, solid, plots)` 하나.

- `kind`: 겹치지 않는 이름. 저장에 `catalogs[kind] = 자료 해시`로 남고, 자료가 다르면 저장을 열지 않는다.
- `catalog`: `{"bodies": [행, ...]}` JSON. 천체 id는 모든 어댑터를 통틀어 한 번만 나온다(겹치면 시작 거부).
- `solid`: 표면 거점을 세울 수 있으면 `True`. 거대 행성은 `False`.
- `plots`: `solid=True`일 때 0단계 부지로 주는 정식 건물 키. `solid=False`는 비운다.

모든 행의 필수 칸: `body_id`, `name_ko`. `solid=True`이면 추가로 `parent_id`, `gravity_g`(자료 없으면 `null`), `sun_distance_au`, `solar_flux`,
`design_uncrewed`, `leg_from_leo{delta_v_km_s, transit_weeks, synodic_weeks, window_offset}`.

## 3. `solid=False`인 천체에 지금 일어나는 일

- 목록에 오르고 자료 해시가 저장에 묶인다.
- `survey`, `found`, `dispatch`, `withdraw`, `cancel`은 모두 `M5B_NO_SURFACE`로 거부되고 상태는 바뀌지 않는다(시험 있음).
- `frontier.status()`에는 나오지 않는다(고체만).

궤도 거점, 대기 채집 같은 규칙은 이 계약에 **없다**. 필요하면 자기 모듈에 두고, 공용 코드에 끼워 넣을 자리가 필요해지면 먼저 요청한다.
`survey`만 거대 행성에 열고 싶을 때도 마찬가지다(`check`의 순서를 바꾸는 일은 공용 코드 변경).

## 4. 쓸 수 있는 읽기 함수

`frontier.worlds()`, `frontier.leg_of(state, body)`, `frontier.holds(state, body, action)`, `frontier.check(...)`, `frontier.status(state)`,
`frontier.site_bodies(state)`, `frontier.site_region(state, body)`, `frontier.site_view(state, body)`(기존 여객 규칙을 그 거점에 빌려주는 구간).

## 5. 깨면 안 되는 것

1. 천체 id로 갈라지는 코드(`if body == "titan"`)를 넣지 않는다. 다른 점은 자료 행이나 정책 값으로 적는다.
2. 자료에 없는 값은 만들지 않는다. 정책 값이 비어 있으면 `M5B_HOLD:<항목>`으로 거부한다.
3. 상태는 명령으로만 바꾼다. 시작 인구·재고·돈·시설·소유권을 미리 넣지 않는다.
4. 꺼져 있으면(`state.m5b_frontier == {}`) 계산·저장·해시가 예전과 같아야 한다.
5. 저장 형식 번호 5207은 이 시험이 쓴다. 거대 행성 쪽이 별도 저장 봉투를 쓰면 다른 번호를 고른다.
6. `region_has_atmosphere`는 물리적 대기가 아니라 "야외에서 지구 규칙으로 산다"는 엔진 스위치다. 타이탄·금성을 포함해 새 거점은 모두 0이다. 물리적 대기 자료가 필요하면 자료 행에 `physical_atmosphere`라는 다른 이름으로 두고, 규칙이 읽지 않게 한다.
7. `region_*`·`bldg_*` 배열을 새로 만들면 `frontier._REGION_SET/_ZERO`, `_BLDG_SET/_ZERO` 중 하나에 넣는다(빠지면 시험이 실패한다).

## 6. 거대 행성 작업과 함께 지키는 약속

| 항목 | 약속 | 상태 |
|---|---|---|
| 영구 번호 | 지역 코드에서 만든 UID(`derive_region_uids`)만 쓴다. 다음 빈 번호나 배열 순번은 쓰지 않는다. 이미 쓰는 번호면 바꾸지 않고 거절한다 | 양쪽 같음. 31 + 4개 코드 모두 다름 |
| 대기 표시 | 새 거점은 모두 0 | 양쪽 같음 |
| 공짜 값 | 배터리, 교육 기관, 방어, 정체성, 시장 접근성은 0에서 시작 | 양쪽 같음 |
| 첫 건설 자리 | 시설 종류마다 0단계 행 하나, 모두 5개 | 양쪽 같음. 방법 자체는 승인 전(이쪽 `site_activation`, 그쪽 `GIANT_ACTIVATION_HOLD`) |
| 저장 형식 번호 | 이쪽 5207. 그쪽 5230~5234는 `306960f`부터 쓰지 않음 | 겹치지 않음 |
| **정착 기록** | 이쪽은 거점마다 하나(`m5b_frontier["sites"][천체]`), 그쪽은 게임에 하나(`m5b_settlement`) | `066528f`까지의 차단 사항. `306960f`부터 그쪽도 거점별 기록을 쓰므로, 요청 패치를 넣으면 풀린다. 섞인 저장을 거부하는 안전장치는 남긴다 |
| 착수 명령 | 이쪽 `found`는 빈 거점을 열고, 그쪽은 첫 모듈 주문이 받아들여질 때 연다 | 정책 결정 뒤 하나로 맞춘다 |
| **새 시설의 고용** | 플레이 중에 연 거점의 새 시설은 그 거점에 실제로 살고 일자리가 없는 주민만 고용한다. 주민이 없으면 고용 0, 급여 0 | 공용 규칙 `settlement.bases_founded_in_play()`. 정착 기록의 `site_code`가 시나리오의 네 정착 거점이 아니면 자동으로 적용된다. **어댑터가 따로 할 일은 없다** |

`engine.M5B_LUNAR_BASE_CODES`에 새 거점 코드를 넣지 않는다. 보급 화면(`supply_readiness.py`)이 같은 목록으로 섀클턴을 찾기 때문에 다른 거점을 섀클턴으로 잘못 보게 된다. 거대 행성 쪽 `HOOKS`의 `STAFFING` 계획은 이 공용 규칙으로 대신한다.
