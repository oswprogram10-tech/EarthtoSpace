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

이 문서를 쓸 때 원격에는 거대 행성용 개척 브랜치가 없었다. 겹치는 편집은 없고, 거대 행성 쪽 규칙은 여기서 만들지 않았다.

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
6. `region_*`·`bldg_*` 배열을 새로 만들면 `frontier._REGION_SET/_ZERO`, `_BLDG_SET/_ZERO` 중 하나에 넣는다(빠지면 시험이 실패한다).
