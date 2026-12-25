"""ETS-20-E01: the registered state blocks, save envelopes and start settings keep the orders the hand-written code had.

Old files, state hashes and error texts depend on these orders, so they are written down here a second time on purpose.
"""

from __future__ import annotations

from dataclasses import fields
from pathlib import Path

import msgpack
import numpy as np
import pytest
import zstandard as zstd

from game.content.blocks import BLOCKS
from game.content.saves import DESK, running_context
from game.content.starts import STARTS
from game.core import persistence
from game.core.engine import SimulationCore
from game.core.errors import SaveLoadError
from game.core.experiment_save import NO_CONTEXT
from game.core.persistence import load_simulation, save_simulation
from game.core.snapshot import StateSnapshot
from game.core.state import SimState

ROOT = Path(__file__).resolve().parents[1]
BUILTIN = ["pol21", "m43_farm", "m44_treaty", "m45_relief", "m5a_journal", "m5b_settlement", "m5b_power", "m5c_delivery",
           "m46_resources"]


def test_the_order_of_the_blocks_is_the_order_of_the_hash():
    assert [b.field_name for b in BLOCKS][:9] == BUILTIN
    names = {f.name for f in fields(SimState)}
    shown = {f.name for f in fields(StateSnapshot)}
    for b in BLOCKS:
        assert b.field_name in names and set(b.views) <= shown
        rules = b.rules()
        assert all(callable(getattr(rules, n)) for n in ("encode", "decode", "errors", "hash_update")), b.id


def test_every_optional_field_of_the_state_is_a_registered_block():
    """A dict field that is hashed or saved by nobody would be lost in silence."""
    ordinary = {"country_code_to_idx", "region_code_to_idx", "bldg_code_to_idx", "global_milestones", "country_milestones",
                "country_completed_missions"}
    empty = SimState()
    dicts = {f.name for f in fields(SimState) if isinstance(getattr(empty, f.name), dict)}
    assert dicts - ordinary == set(BLOCKS.fields)


def test_the_orders_that_judge_old_files():
    def ids(kinds):
        return [k.id.split(".")[1] for k in kinds]

    assert [i for i in ids(DESK.write_order) if i != "modules"] == [
        "belgium_pilot", "pol21", "farm_pilot", "treaty_pilot", "relief_pilot", "civil_journal", "settlement_power", "settlement",
        "power_rules", "delivery_settlement", "resource_discovery"]
    assert [i for i in ids(DESK.strict_order) if i != "modules"] == [
        "civil_journal", "settlement", "power_rules", "settlement_power", "delivery_settlement", "belgium_pilot", "resource_discovery"]
    assert [i for i in ids(DESK.read_order) if i != "modules"] == [
        "resource_discovery", "belgium_pilot", "civil_journal", "settlement_power", "settlement", "power_rules",
        "delivery_settlement", "relief_pilot", "farm_pilot", "treaty_pilot", "pol21"]
    assert [p.field for p in DESK.plain if p.field != "module_blocks"] == [
        "pol21", "m43_farm", "m44_treaty", "m45_relief", "m46_resources", "m5a_journal", "m5b_settlement", "m5b_power",
        "m5c_delivery"]
    assert [s.__name__ for s in STARTS] == ["_politics", "_farm", "_treaty", "_relief", "_journal", "_settlement", "_resources",
                                            "_power", "_delivery"]


@pytest.mark.parametrize("scenario", ["m1_scenario.json", "scenario_1957.json", "scenario_2035.json"])
def test_a_normal_game_has_no_block_no_envelope_and_no_trace(tmp_path, scenario):
    core = SimulationCore.load_scenario(ROOT / "data" / scenario, seed=42)
    core.step_week()
    assert not BLOCKS.any_on(core.state) and running_context(core) == NO_CONTEXT
    path = save_simulation(core, tmp_path / "a.sgs")
    payload = msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)
    assert payload["__save_format__"] == persistence.SAVE_FORMAT_VERSION and DESK.kind_of(payload) is None
    assert not set(payload) & set(BLOCKS.fields)
    assert load_simulation(path).get_state_hash() == core.get_state_hash()


def test_no_block_opens_outside_its_own_envelope(tmp_path):
    """Whatever block lies open in a normal save, the file is refused and nothing of it is dropped in silence."""
    core = SimulationCore.load_scenario(ROOT / "data" / "m1_scenario.json", seed=42)
    path = save_simulation(core, tmp_path / "a.sgs")
    payload = msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)
    assert {p.field for p in DESK.plain} == set(BLOCKS.fields)
    for name in BLOCKS.fields:
        path.write_bytes(zstd.ZstdCompressor().compress(msgpack.packb({**payload, name: {"version": 1}}, use_bin_type=True)))
        with pytest.raises(SaveLoadError):
            load_simulation(path)


def test_money_and_goods_of_a_block_are_counted_once():
    core = SimulationCore.load_scenario(ROOT / "data" / "scenario_2035.json", seed=42, m5b_settlement=True)
    st = core.state
    cash = sum(float(v.get("cash", 0.0)) for v in st.m5b_settlement.get("voyages", []) if isinstance(v, dict))
    arrays = (st.country_treasury, st.country_investment_pool, st.corp_capital, st.bldg_cash_reserve, st.bldg_reserved_cash, st.pop_cash)
    from game.space.settlement import cash_in_transit

    assert cash_in_transit(st) >= cash >= 0.0
    plain = sum(float(np.sum(a)) for a in arrays) + sum(float(q.get("escrow_cash", 0.0)) for q in st.construction_queue)
    in_transit = float(np.sum(st.escrow_amount_money[st.escrow_status == 0]))
    assert st.total_system_money() == pytest.approx(plain + in_transit + cash_in_transit(st), rel=1e-15)
