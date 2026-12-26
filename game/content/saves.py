"""The save envelopes of the game: which one a running game is written in and which one opens a file (ETS-20-E01).

A normal save is no entry here: it is what is left when no kind wants the game. Every kind below is a test setting whose games no
version or window without that setting may open. The four orders of ``DESK`` are the orders the hand-written branches had in
``save_simulation`` and ``load_save_bytes``; old files are judged by them, so they do not change by accident
(``tests/test_e01_saves.py`` pins them).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from game.content.blocks import _delivery, _farm, _journal, _pol21, _power, _relief, _resources, _settlement, _treaty
from game.content import module_saves
from game.core.experiment_save import NO_CONTEXT, ExperimentContext
from game.kernel.saves import PlainBlock, SaveDesk, SaveKind


def _experiment():
    from game.core import experiment_save

    return experiment_save


def _belgium():
    from game.history import belgium_pilot

    return belgium_pilot


def _pair():
    from game.space import settlement_power

    return settlement_power


def _kind(kind_id: str, rules: Callable[[], Any], wanted: Callable[[Any], bool], owns: tuple[str, ...], *, strict: bool,
          unwrap: Callable[[dict, Any], tuple[dict, dict]] | None = None, player: Callable[[], Any] | None = None) -> SaveKind:
    """A kind whose module has the usual functions: is_payload, wrap, unwrap, resolve_player and, if strict, strict_unpack and
    raw_marks_envelope."""
    return SaveKind(
        id=kind_id, owns=frozenset(owns), wanted=wanted,
        is_payload=lambda payload: rules().is_payload(payload),
        wrap=lambda core, payload: rules().wrap(core, payload),
        unwrap=unwrap or (lambda env, ctx: rules().unwrap(env, ctx)),
        find_player=lambda state, record: (player or rules)().resolve_player(state, record),
        marks_raw=(lambda raw: rules().raw_marks_envelope(raw)) if strict else None,
        strict_unpack=(lambda raw: rules().strict_unpack(raw)) if strict else None)


def _single(rules: Callable[[], Any]) -> Callable[[dict, Any], tuple[dict, dict]]:
    """Settlement or power rules alone: a session that runs both together says so before anything else is judged."""
    def unwrap(env: dict, ctx: Any) -> tuple[dict, dict]:
        _pair().refuse_single(ctx)
        return rules().unwrap(env, ctx)

    return unwrap


def _on(*fields: str) -> Callable[[Any], bool]:
    return lambda core: all(getattr(core.state, f) for f in fields)


BELGIUM = _kind("history.belgium_pilot", _belgium, lambda core: _belgium().state_has_pilot(core.state), (), strict=True)
EXPERIMENT = SaveKind(
    id="politics.pol21", owns=frozenset({"pol21", "m44_treaty"}), wanted=_on("pol21"),
    is_payload=lambda payload: _experiment().is_experiment_payload(payload),
    wrap=lambda core, payload: _experiment().encode(core, payload),
    unwrap=lambda env, ctx: _experiment().unwrap(env, ctx),
    find_player=lambda state, record: _experiment().resolve_player(state, record))
FARM = _kind("economy.farm_pilot", _farm, _on("m43_farm"), ("m43_farm",), strict=False)
TREATY = _kind("diplomacy.treaty_pilot", _treaty, _on("m44_treaty"), ("m44_treaty",), strict=False)
RELIEF = _kind("economy.relief_pilot", _relief, _on("m45_relief"), ("m45_relief",), strict=False)
JOURNAL = _kind("history.civil_journal", _journal, _on("m5a_journal"), ("m5a_journal",), strict=True)
PAIR = _kind("space.settlement_power", _pair, _on("m5b_settlement", "m5b_power"), ("m5b_settlement", "m5b_power"), strict=True,
             player=_settlement)
SETTLEMENT = _kind("space.settlement", _settlement, _on("m5b_settlement"), ("m5b_settlement",), strict=True,
                   unwrap=_single(_settlement))
POWER = _kind("economy.power_rules", _power, _on("m5b_power"), ("m5b_power",), strict=True, unwrap=_single(_power))
DELIVERY = _kind("economy.delivery_settlement", _delivery, _on("m5c_delivery"), ("m5c_delivery",), strict=True)
RESOURCES = _kind("history.resource_discovery", _resources, _on("m46_resources"), ("m46_resources",), strict=True)
MODULES = _kind("kernel.modules", lambda: module_saves, _on("module_blocks"), ("module_blocks",), strict=True)

DESK = SaveDesk(
    write_order=(BELGIUM, EXPERIMENT, FARM, TREATY, RELIEF, JOURNAL, PAIR, SETTLEMENT, POWER, DELIVERY, RESOURCES, MODULES),
    strict_order=(JOURNAL, SETTLEMENT, POWER, PAIR, DELIVERY, BELGIUM, RESOURCES, MODULES),
    # EXPERIMENT last: it answers for every file with an experiment mark that no kind before it knows
    read_order=(MODULES, RESOURCES, BELGIUM, JOURNAL, PAIR, SETTLEMENT, POWER, DELIVERY, RELIEF, FARM, TREATY, EXPERIMENT),
    plain=(
        PlainBlock("pol21", lambda raw: _experiment().MSG_LEGACY_V6, only_without_envelope=True),
        PlainBlock("m43_farm", lambda raw: _farm().MSG_PLAIN_BLOCK, only_without_envelope=True),
        PlainBlock("m44_treaty", lambda raw: _treaty().MSG_PLAIN_BLOCK, only_without_envelope=True),
        PlainBlock("m45_relief", lambda raw: _relief().MSG_PLAIN_BLOCK),
        PlainBlock("m46_resources", lambda raw: _resources().MSG_PLAIN_BLOCK),
        PlainBlock("m5a_journal", lambda raw: _journal().MSG_PLAIN_BLOCK),
        PlainBlock("m5b_settlement", lambda raw: _settlement().plain_block_message(raw)),
        PlainBlock("m5b_power", lambda raw: _power().MSG_PLAIN_BLOCK),
        PlainBlock("m5c_delivery", lambda raw: _delivery().MSG_PLAIN_BLOCK),
        PlainBlock("module_blocks", lambda raw: module_saves.MSG_PLAIN_BLOCK),
    ),
)

# --- what a running game may open -----------------------------------------------------------------
# (state block, scenario it must come from or None for any, session kind). The first match of a running game counts.
_SESSIONS: tuple[tuple[str, str | None, Callable[[Any], str]], ...] = (
    ("m43_farm", "scenario_1836", lambda st: _farm().CONTEXT_KIND),
    ("m44_treaty", "scenario_1836", lambda st: _treaty().CONTEXT_KIND),
    ("m45_relief", "scenario_1836", lambda st: _relief().CONTEXT_KIND),
    ("m5a_journal", "scenario_1957", lambda st: _journal().CONTEXT_KIND),
    ("m5b_settlement", "scenario_2035",
     lambda st: _pair().session_kind(st) if getattr(st, "m5b_power", None) else _settlement().site_spec(st).kind),
    ("m5b_power", "scenario_2035", lambda st: _power().CONTEXT_KIND),
    ("m5c_delivery", None, lambda st: _delivery().CONTEXT_KIND),
    ("m46_resources", "scenario_1836", lambda st: _resources().CONTEXT_KIND),
)


def running_context(core: Any) -> ExperimentContext:
    """The session kind of a running game: it opens saves of that kind only. NO_CONTEXT = it opens normal saves only."""
    st = getattr(core, "state", None)
    if st is None:
        return NO_CONTEXT
    if getattr(core, "modules", None) is not None:  # the session was started with a set of modules: it opens saves that need no other one
        return ExperimentContext(True, "", str(st.geo_map_id), module_saves.CONTEXT_KIND, modules=core.modules.specs)
    political = getattr(st, "pol21", None)
    if political:
        sid = str(political.get("scenario_id", ""))
        if sid != _pol21().SCENARIO_1836:
            return NO_CONTEXT
        return ExperimentContext(True, sid, str(st.geo_map_id), _experiment().session_kind(st))
    for field, scenario, kind in _SESSIONS:
        block = getattr(st, field, None)
        if block and (scenario is None or str(block.get("scenario_id", "")) == scenario):
            return ExperimentContext(True, str(block.get("scenario_id", "")), str(st.geo_map_id), kind(st),
                                     str(block.get("data_sha256", "")) if field == "m46_resources" else "")
    if "BEL" in st.country_code_to_idx:  # a running Belgium pilot game with ETS_M46_BELGIUM_PILOT=1 opens only pilot saves
        return _belgium().session_context(core)
    return NO_CONTEXT
