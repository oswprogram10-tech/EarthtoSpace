모듈 293개, 82,241줄, 모듈 사이 import 1136개

| 층 (아래에서 위로) | 모듈 | 줄 |
|---|---:|---:|
| kernel | 18 | 1,518 |
| base | 8 | 708 |
| data model | 10 | 2,496 |
| rules | 91 | 36,465 |
| host | 29 | 7,395 |
| ai | 8 | 2,328 |
| render | 96 | 20,610 |
| ui | 23 | 7,800 |
| audit | 1 | 408 |
| start | 8 | 2,512 |

행이 열을 import한 횟수. 굵은 칸은 아래층이 위층을 부른 것이다.

| | kernel | base | data model | rules | host | ai | render | ui | audit | start |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| kernel | 19 |  |  |  |  |  |  |  |  |  |
| base | 1 |  |  |  |  |  |  |  |  |  |
| data model | 2 | 5 | 3 | **2** | **2** |  |  |  |  |  |
| rules |  | 109 | 41 | 196 | **9** |  |  |  |  | **1** |
| host | 28 | 27 | 25 | 154 | 36 |  |  |  |  |  |
| ai | 1 | 2 | 8 | 11 | 3 | 13 |  |  |  |  |
| render |  | 3 |  | 8 | 4 |  | 197 | **1** |  | **2** |
| ui |  | 4 | 11 | 51 | 16 | 1 | 11 | 34 |  |  |
| audit |  |  |  | 6 | 4 | 3 |  |  |  |  |
| start |  | 9 |  | 4 | 8 |  | 38 | 4 |  | 19 |

- 불러올 때의 순환: 없음
- 함수 안의 늦은 import까지 센 순환(모듈 수): [67, 2, 3, 2, 6, 2]
- 아래층이 위층을 부르는 모듈 쌍: 15

  - `endgame.save` → `game.core.experiment_save`
  - `game.body_assets.contract` → `build.numba_cache`
  - `game.core.blocks` → `game.content.blocks`
  - `game.core.layout` → `game.population.income_ledger`
  - `game.core.layout` → `game.population.movement_ledger`
  - `game.core.map_markers` → `game.core.engine`
  - `game.economy.forecast_pair` → `build.numba_cache`
  - `game.economy.forecast_pair` → `game.core.engine`
  - `game.economy.forecast_pair` → `game.core.forecast_worker`
  - `game.economy.procurement_check` → `game.core.construction_status`
  - `game.economy.relief_pilot` → `game.core.engine`
  - `game.history.belgium_pilot` → `game.core.experiment_save`
  - `game.renderer.asteroids.surface` → `build.numba_cache`
  - `game.space.settlement_r1_convert` → `game.core.persistence`
  - `game.surface_hub` → `game.ui.scenario_meta`
