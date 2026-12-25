모듈 254개, 79,669줄, 모듈 사이 import 1074개

| 층 (아래에서 위로) | 모듈 | 줄 |
|---|---:|---:|
| kernel | 0 | 0 |
| base | 7 | 731 |
| data model | 9 | 2,508 |
| rules | 90 | 35,829 |
| host | 11 | 6,950 |
| ai | 8 | 2,338 |
| render | 96 | 20,610 |
| ui | 23 | 7,783 |
| audit | 1 | 408 |
| start | 8 | 2,511 |

행이 열을 import한 횟수. 굵은 칸은 아래층이 위층을 부른 것이다.

| | kernel | base | data model | rules | host | ai | render | ui | audit | start |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| kernel |  |  |  |  |  |  |  |  |  |  |
| base |  |  |  |  |  |  |  |  |  |  |
| data model |  | 5 | 2 | **13** | **1** | **1** |  |  |  |  |
| rules |  | 65 | 40 | 195 | **53** |  |  |  |  | **1** |
| host |  | 16 | 18 | 175 | 17 |  |  |  |  |  |
| ai |  | 2 | 8 | 11 | 3 | 13 |  |  |  |  |
| render |  | 3 |  | 8 | 4 |  | 197 | **1** |  | **2** |
| ui |  | 4 | 10 | 53 | 13 | 1 | 11 | 34 |  |  |
| audit |  |  |  | 6 | 4 | 3 |  |  |  |  |
| start |  | 9 |  | 4 | 7 |  | 38 | 4 |  | 19 |

- 불러올 때의 순환: [35]
- 함수 안의 늦은 import까지 센 순환(모듈 수): [83, 2, 3, 2, 6, 2]
- 아래층이 위층을 부르는 모듈 쌍: 39

  - `endgame.save` → `game.core.experiment_save`
  - `endgame.save` → `game.core.persistence`
  - `game.body_assets.contract` → `build.numba_cache`
  - `game.core.commands` → `game.ai.determinism`
  - `game.core.layout` → `game.population.income_ledger`
  - `game.core.layout` → `game.population.movement_ledger`
  - `game.core.map_markers` → `game.core.engine`
  - `game.core.state` → `game.diplomacy.treaties`
  - `game.core.state` → `game.economy.delivery_settlement`
  - `game.core.state` → `game.economy.farm_pilot`
  - `game.core.state` → `game.economy.power_rules`
  - `game.core.state` → `game.economy.relief_pilot`
  - `game.core.state` → `game.history.civil_journal`
  - `game.core.state` → `game.history.resource_discovery`
  - `game.core.state` → `game.politics.pol21`
  - `game.core.state` → `game.space.settlement`
  - `game.diplomacy.treaties` → `game.core.persistence`
  - `game.economy.delivery_settlement` → `game.core.persistence`
  - `game.economy.farm_pilot` → `game.core.persistence`
  - `game.economy.forecast_pair` → `build.numba_cache`
  - `game.economy.forecast_pair` → `game.core.engine`
  - `game.economy.forecast_pair` → `game.core.forecast_worker`
  - `game.economy.life_support_account` → `game.core.state_diff`
  - `game.economy.power_rules` → `game.core.persistence`
  - `game.economy.procurement_check` → `game.core.construction_status`
  - `game.economy.relief_pilot` → `game.core.engine`
  - `game.economy.relief_pilot` → `game.core.persistence`
  - `game.history.belgium_pilot` → `game.core.experiment_save`
  - `game.history.belgium_pilot` → `game.core.persistence`
  - `game.history.civil_journal` → `game.core.persistence`
  - `game.history.civil_journal` → `game.core.state_diff`
  - `game.history.resource_discovery` → `game.core.persistence`
  - `game.politics` → `game.core`
  - `game.renderer.asteroids.surface` → `build.numba_cache`
  - `game.space.settlement` → `game.core.persistence`
  - `game.space.settlement_power` → `game.core.persistence`
  - `game.space.settlement_r1_convert` → `game.core.persistence`
  - `game.space.supply_readiness` → `game.core.engine`
  - `game.surface_hub` → `game.ui.scenario_meta`
