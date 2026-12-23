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

거대 행성 작업은 `m5b/giant-orbital-settlement-r1`에 있다. `306960f`(R2)와 그쪽 요청 패치는 `m5b/solid31-giant4-integration-r1`에서 이 공용 규칙에 **연결됐다**(보고서 `docs/m5b_solid31_giant4_integration_report.md`).
두 브랜치를 합치면 `docs/HANDOFF.md`만 충돌한다. 함께 지키는 약속은 6절에 있다.

## 2. 어댑터가 내놓는 것

`WorldAdapter(kind, catalog, solid, plots, orbit=False)` 하나.

- `kind`: 겹치지 않는 이름. 저장에 `catalogs[kind] = 자료 해시`로 남고, 자료가 다르면 저장을 열지 않는다.
- `catalog`: `{"bodies": [행, ...]}` JSON. 천체 id는 모든 어댑터를 통틀어 한 번만 나온다(겹치면 시작 거부).
- `solid`: 표면 거점을 세울 수 있으면 `True`. 지역 종류는 `SURFACE_OUTPOST`.
- `orbit`: 표면은 없지만 궤도 정거장을 세울 수 있으면 `True`. 지역 종류는 `ORBITAL_STATION`. 거대 행성 4개가 여기에 해당한다.
- `solid`와 `orbit` 중 정확히 하나가 `True`여야 거점을 열 수 있다(`founds`). 둘 다이거나 둘 다 아니면 거부한다.
- `plots`: 거점을 열 때 0단계 부지로 주는 정식 건물 키.

모든 행의 필수 칸: `body_id`, `name_ko`. 거점을 열 수 있으면 추가로 `parent_id`, `gravity_g`(자료 없으면 `null`), `sun_distance_au`, `solar_flux`,
`leg_from_leo{delta_v_km_s, transit_weeks, synodic_weeks, window_offset}`, 무인 표시 `design_uncrewed`.
`design_conditions`(선택): 기획서가 이 천체에 먼저 요구한 조건의 이름 목록. 정책의 `conditions[천체]`에 같은 이름이 없으면 `found`를 `M5B_HOLD:conditions.<이름>`으로 거부한다.

## 3. 거점을 열 수 없는 천체에 일어나는 일

- 목록에 오르고 자료 해시가 저장에 묶인다.
- `survey`, `found`, `dispatch`, `withdraw`, `cancel`은 모두 `M5B_NO_SURFACE`로 거부되고 상태는 바뀌지 않는다(시험 있음).
- `frontier.status()`에는 나오지 않는다.

대기 채집과 부유 시설 규칙은 이 계약에 **없다**. 공용 코드에 끼워 넣을 자리가 필요해지면 먼저 요청한다.

## 4. 쓸 수 있는 읽기 함수

`frontier.worlds()`, `frontier.leg_of(state, body)`, `frontier.holds(state, body, action)`, `frontier.check(...)`, `frontier.status(state)`,
`frontier.site_bodies(state)`, `frontier.site_region(state, body)`, `frontier.site_view(state, body)`(기존 여객 규칙을 그 거점에 빌려주는 구간).
`check`의 `survey` 답은 실제 발사 조건(`missions.launch_check`)까지 본다. OK이면 같은 상태에서 명령도 반드시 발사된다. 거부이면 두 번째 값에 이유(`NO_LAUNCH_SLOT` 등)가 있다.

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
| 첫 건설 자리 | 시설 종류마다 0단계 행 하나, 모두 5개 | 양쪽 같음. 방법 자체는 승인 전(`site_activation`) |
| 저장 형식 번호 | 이쪽 5207. 그쪽 5230~5234는 `306960f`부터 쓰지 않음 | 겹치지 않음 |
| **정착 기록** | 이쪽은 거점마다 하나(`m5b_frontier["sites"][천체]`), 그쪽은 게임에 하나(`m5b_settlement`) | **풀렸다.** 결합 뒤 둘 다 거점별 기록을 쓰고 한 게임에서 함께 저장된다. 다른 정착 시험과 섞인 저장을 거부하는 안전장치는 남긴다 |
| 착수 명령 | `found` 하나. 그쪽 R2가 자기 착수 규칙을 지웠다 | 양쪽 같음. 허용 여부는 정책 결정(`operator_right`, `site_activation`) |
| **새 시설의 고용** | 플레이 중에 연 거점의 새 시설은 그 거점에 실제로 살고 일자리가 없는 주민만 고용한다. 주민이 없으면 고용 0, 급여 0 | 공용 규칙 `settlement.bases_founded_in_play()`. 정착 기록의 `site_code`가 시나리오의 네 정착 거점이 아니면 자동으로 적용된다. **어댑터가 따로 할 일은 없다** |

`engine.M5B_LUNAR_BASE_CODES`에 새 거점 코드를 넣지 않는다. 보급 화면(`supply_readiness.py`)이 같은 목록으로 섀클턴을 찾기 때문에 다른 거점을 섀클턴으로 잘못 보게 된다. 거대 행성 쪽 `HOOKS`의 `STAFFING` 계획은 이 공용 규칙으로 대신한다.

## 사전 비축·도착 검증 실험 (ETS-M5B-PAID-PRESTOCK-ARRIVAL-COVERAGE-R1, 기본 꺼짐)

`game/space/supply_trial.py`에만 있는 비교 실험이며 채택된 규칙이 아니다. 켜는 곳은 `m5b_supply_trial="A" | "B" | "AB"`(또는 `ETS_M5B_SUPPLY_TRIAL`)이고, 새 천체 개척 시험 안에서만 켜진다.

- 꺼져 있으면 `m5b_frontier`에 `supply_trial` 칸이 없고, 세션 지문·저장·해시·주간 진행이 예전과 같다.
- 켜면 그 칸이 저장에 함께 들어가고, 같은 실험 설정으로 연 게임에서만 다시 열린다.
- A는 3단계와 4단계 사이에서 거점의 자동 재주문 양(`region_reorder_req`)만 정한다. 판매·결제·적재·발송은 4단계 시장 규칙이 예전 순서 그대로 한다.
- B는 파견 확인(`check`)과 정착 항해의 매 구간 출발 확인(`settlement._try_depart`)에 이유 하나(`M5B_COVERAGE`)를 더한다. 귀환에는 묻지 않는다.
- 국적이 바뀐 거점은 A의 대상이 아니다(`NO_PERMIT`). 그런 거점은 예전 재주문과 최소 적재 조건을 그대로 쓴다.
