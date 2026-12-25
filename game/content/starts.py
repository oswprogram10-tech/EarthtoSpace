"""The test settings a new game can be started with, in the order they are switched on (ETS-20-E01).

Every setting is OFF by default. It goes on only when the start asks for it (``load_scenario(farm_pilot=True)``) or its own
environment switch is set; each checks for itself whether the scenario and the settings before it allow it, which is why the
order matters. A later one that cannot be combined with an earlier one refuses the start with its own text.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

Wanted = Mapping[str, Any]  # name of the ``load_scenario`` argument -> True, False or None (None: ask the environment switch)


def enable_politics(state: Any, pol21: bool | None, profile: Any, scenario_id: str = "", civil: bool | None = None) -> None:
    """The political runtime (M4-2.1B/C) and, on top of it, the civil transition test."""
    from game.politics import civil_transition as _civil
    from game.politics import pol21 as _pol21

    requested = _pol21.env_requested() if pol21 is None else bool(pol21)
    want_civil = _civil.env_requested() if civil is None else bool(civil)
    if not requested:
        if civil:
            raise _civil.CivilError("정치운동·헌정 전환은 2.1B/C 정치 실험(1836)을 함께 켤 때만 쓸 수 있습니다")
        return
    from game.history.belgium_pilot import SCENARIO_ID as _BEL_PILOT

    if scenario_id == _BEL_PILOT:  # ETS-M4-6: the Belgium pilot is not combined with the politics experiments
        if pol21:
            raise _pol21.Pol21Error("M4-2.1B 정치 실험은 벨기에 플레이 파일럿(M4-6) 시나리오와 함께 켤 수 없습니다")
        _pol21.log.warning("ETS_POL21_EXPERIMENT ignored: %s keeps the default 1836 politics", scenario_id)
        return
    if profile is None and pol21 is None:
        profile = _pol21.env_profile()
    if int(state.pop_model_version) != 2:
        if pol21:
            raise _pol21.Pol21Error("M4-2.1B 정치 런타임은 인구 모델 2(1836 시나리오)에서만 켤 수 있습니다")
        _pol21.log.warning("ETS_POL21_EXPERIMENT ignored: pop model %s scenario keeps legacy politics",
                           state.pop_model_version)
        return
    _pol21.enable(state, profile, scenario_id=scenario_id)
    if want_civil:
        _civil.enable(state)  # ETS-M44-CIVIL-TRANSITION: its own block inside pol21 (absent = OFF)


def _politics(state: Any, scenario_id: str, wanted: Wanted) -> None:
    enable_politics(state, wanted["pol21"], wanted["pol21_profile"], scenario_id, wanted["civil"])


def _farm(state: Any, scenario_id: str, wanted: Wanted) -> None:
    from game.economy.farm_pilot import maybe_enable

    maybe_enable(state, wanted["farm_pilot"], scenario_id)


def _treaty(state: Any, scenario_id: str, wanted: Wanted) -> None:
    from game.diplomacy import ideology_diplomacy  # the only switch that lets the treaty pilot run with the political experiment
    from game.diplomacy.treaties import maybe_enable

    maybe_enable(state, wanted["treaty_pilot"], scenario_id,
                 allow_pol21=ideology_diplomacy.requested(wanted["ideology_diplomacy"]))
    ideology_diplomacy.check_enabled(state, wanted["ideology_diplomacy"])


def _relief(state: Any, scenario_id: str, wanted: Wanted) -> None:
    from game.economy.relief_pilot import maybe_enable

    maybe_enable(state, wanted["relief_pilot"], scenario_id)


def _journal(state: Any, scenario_id: str, wanted: Wanted) -> None:
    from game.history.civil_journal import maybe_enable

    maybe_enable(state, wanted["civil_journal"], scenario_id)


def _settlement(state: Any, scenario_id: str, wanted: Wanted) -> None:
    """True = the Shackleton uncrewed start; "m5b_arcadia_passengers" = the Arcadia passenger test instead. The environment flag
    only offers the start in the dialog, it does not switch it on."""
    from game.space.settlement import maybe_enable

    maybe_enable(state, wanted["m5b_settlement"], scenario_id)


def _resources(state: Any, scenario_id: str, wanted: Wanted) -> None:
    from game.history.resource_discovery import maybe_enable

    maybe_enable(state, wanted["resource_discovery"], scenario_id, wanted["resource_data"])


def _power(state: Any, scenario_id: str, wanted: Wanted) -> None:
    from game.economy.power_rules import maybe_enable
    from game.space import settlement_power  # together with the settlement test only when the start asks for the combined test

    maybe_enable(state, wanted["m5b_power"], scenario_id, with_settlement=settlement_power.requested(wanted["m5b_combined"]))
    settlement_power.check_enabled(state, wanted["m5b_combined"])


def _delivery(state: Any, scenario_id: str, wanted: Wanted) -> None:
    """Last, because it is never combined with any setting above."""
    from game.economy.delivery_settlement import maybe_enable

    maybe_enable(state, wanted["m5c_delivery"], scenario_id)


STARTS: tuple[Callable[[Any, str, Wanted], None], ...] = (
    _politics, _farm, _treaty, _relief, _journal, _settlement, _resources, _power, _delivery)


def switch_on(state: Any, scenario_id: str, wanted: Wanted) -> None:
    for start in STARTS:
        start(state, scenario_id, wanted)
