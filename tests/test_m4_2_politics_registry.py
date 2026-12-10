"""M4-2d: v4.2 politics data contract (40/157/18/6), save format 4 migration, RegionLawOverride, 1836 profiles."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import msgpack
import numpy as np
import pytest
import zstandard as zstd

import game.core  # noqa: F401  (import order: core before politics)
from game.core import constants as K
from game.core.commands import ReleaseRegionCommand
from game.core.engine import SimulationCore
from game.core.snapshot import StateSnapshot
from game.core.persistence import SAVE_FORMAT_VERSION, load_simulation, save_simulation
from game.politics.independence import release_region_as_subject
from game.politics.laws import LAW_ID_ALIASES, LAW_OPTION_LIST
from game.politics.registry import (
    DATA_DIR,
    PoliticsRegistryError,
    build_registry,
    effective_law,
    registry,
    widen_country_laws,
)

ROOT = Path(__file__).resolve().parents[1]
S1836 = ROOT / "data" / "scenario_1836.json"


def _raw(name: str) -> dict:
    return json.loads((DATA_DIR / name).read_text(encoding="utf-8"))


def test_contract_counts_and_slots():
    reg = registry()
    assert (len(reg.categories), len(reg.options), len(reg.interest_groups), len(reg.institutions)) == (40, 157, 18, 6)
    per_group = {g: (sum(1 for c in reg.categories if c.group == g), sum(len(c.options) for c in reg.categories if c.group == g))
                 for g in "ABCD"}
    assert per_group == {"A": (11, 46), "B": (8, 34), "C": (11, 43), "D": (10, 34)}  # design 8.3.3
    slots = {v for k, v in vars(K).items() if k.startswith("LAW_SLOT_")}
    assert slots == set(range(K.LAW_CATEGORY_COUNT))
    m3 = {"D02": K.LAW_SLOT_SPACE, "D04": K.LAW_SLOT_LIFE_SUPPORT, "D05": K.LAW_SLOT_AI, "B06": K.LAW_SLOT_TRADE,
          "D03": K.LAW_SLOT_COLONY, "D06": K.LAW_SLOT_ENV}
    for cid, slot in m3.items():
        assert reg.category(cid).slot == slot
    assert [r["id"] for r in reg.interest_groups[:7]] == [
        "ig_terrestrial_bureaucrats", "ig_sol_corporations", "ig_belter_unions", "ig_technocrats",
        "ig_ecologists", "ig_earth_welfare", "ig_space_forces"]
    priority = sorted(c.id for c in reg.categories if c.stage == "M4-2")
    assert len(priority) == 23 and "D01" in priority and "C11" not in priority  # design 8.3.9


def test_every_m3_law_id_is_kept():
    reg = registry()
    legacy = {o.option_id for o in LAW_OPTION_LIST}
    assert len(legacy) == 22
    composites = {c.id for c in reg.composites}
    assert composites == {"law.ai_ubi_dividend", "law.env_terraforming"}
    for law_id in legacy - composites:  # the 20 one-to-one IDs keep their slot and engine value
        opt = reg.option(law_id)
        m3 = next(o for o in LAW_OPTION_LIST if o.option_id == law_id)
        assert (opt.slot, opt.value) == (m3.group_idx, m3.value)
    for comp in reg.composites:
        m3 = next(o for o in LAW_OPTION_LIST if o.option_id == comp.id)
        assert (comp.slot, comp.value) == (m3.group_idx, m3.value)
    assert not composites & set(reg.options)  # legacy composites are not counted in the 157
    for alias, target in LAW_ID_ALIASES.items():
        assert reg.option(alias).id == target


@pytest.mark.parametrize("breaker", ["duplicate_id", "missing_option", "wrong_slot", "ig_gap", "value_clash"])
def test_registry_refuses_broken_data(breaker):
    laws, igs, insts = _raw("laws.json"), _raw("interest_groups.json"), _raw("institutions.json")
    laws = copy.deepcopy(laws)
    if breaker == "duplicate_id":
        laws["categories"][1]["options"][0]["id"] = laws["categories"][0]["options"][0]["id"]
    elif breaker == "missing_option":
        laws["categories"][7]["options"].pop()
    elif breaker == "wrong_slot":
        laws["categories"][0]["slot"] = 39
    elif breaker == "ig_gap":
        igs = copy.deepcopy(igs)
        igs["interest_groups"].pop(9)
    elif breaker == "value_clash":
        laws["categories"][2]["options"][1]["value"] = laws["categories"][2]["options"][0]["value"]
    with pytest.raises(PoliticsRegistryError):
        build_registry(laws, igs, insts)


def test_widening_keeps_old_columns_and_splits_ubi():
    old = np.array([[1, 0, 3, 3, 1, 0], [1, 0, 1, 3, 1, 1]], dtype=np.int16)  # UBI; terraforming
    new = widen_country_laws(old)
    assert new.shape == (2, 40) and (new[:, :6] == old).all()
    assert registry().option_at(K.LAW_SLOT_SOCIAL_SECURITY, int(new[0, K.LAW_SLOT_SOCIAL_SECURITY])).id == "law.c08_ubi"
    assert registry().option_at(K.LAW_SLOT_TERRAFORMING, int(new[1, K.LAW_SLOT_TERRAFORMING])).id == "law.d07_active"
    assert int(new[0, K.LAW_SLOT_TERRAFORMING]) == K.LAW_VALUE_UNSET
    assert int((new[:, 6:] != K.LAW_VALUE_UNSET).sum()) == 2


def _payload(path: Path) -> dict:
    return msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)


def _write(path: Path, payload: dict) -> None:
    path.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(payload, use_bin_type=True)))


def _narrow(field: dict, width: int) -> dict:
    arr = np.frombuffer(field["data"], dtype=np.dtype(field["dtype"])).reshape(field["shape"])[:, :width].copy()
    return {"__ndarray__": True, "dtype": field["dtype"], "shape": list(arr.shape), "data": arr.tobytes()}


def test_format_3_save_loads_into_the_same_state(tmp_path):
    core = SimulationCore.load_scenario(str(ROOT / "data" / "scenario_2035.json"), seed=7)
    for _ in range(3):
        core.step_week()
    path = save_simulation(core, tmp_path / "v4.sav")
    payload = _payload(path)
    assert payload["__save_format__"] == SAVE_FORMAT_VERSION == 6  # 6: B2 pop model + UIDs
    payload["__save_format__"] = 3
    for k in ("pop_model_version", "country_uid", "pop_uid", "bldg_uid", "next_country_uid", "next_pop_uid",
              "next_bldg_uid", "__politics_model_version__"):
        del payload[k]  # format 3 had no B2 fields (format 6)
    for k in ("bldg_anchor_uid", "bldg_anchor_kind", "pop_anchor_uid", "pop_anchor_kind", "geo_split_log"):
        del payload[k]  # format 3 had no anchors (format 5, M42-005)
    payload["country_laws"] = _narrow(payload["country_laws"], 6)
    payload["country_ig_clout"] = _narrow(payload["country_ig_clout"], 7)
    payload["country_ig_approval"] = _narrow(payload["country_ig_approval"], 7)
    del payload["country_institution_levels"]
    for k in [k for k in payload if k.startswith("lawovr_")]:
        del payload[k]
    old = tmp_path / "v3.sav"
    _write(old, payload)
    loaded = load_simulation(old)
    st = loaded.state
    assert st.country_laws.shape == (st.country_id.shape[0], 40)
    assert st.country_ig_clout.shape[1] == 18 and st.country_institution_levels.shape[1] == 6
    assert st.compute_state_hash() == core.state.compute_state_hash()
    loaded.step_week()
    core.step_week()
    assert loaded.state.compute_state_hash() == core.state.compute_state_hash()


def test_1836_profiles_follow_the_design_checks():
    core = SimulationCore.load_scenario(str(S1836), seed=1)
    st, reg = core.state, registry()
    idx = st.country_code_to_idx

    def law(code: str, slot: int) -> str:
        return reg.option_at(slot, int(st.country_laws[idx[code], slot])).id

    assert law("GBR", K.LAW_SLOT_SUFFRAGE) == "law.a04_property"
    assert law("PRU", K.LAW_SLOT_MILITARY_SERVICE) == "law.c11_universal_service"
    assert law("DEI", K.LAW_SLOT_GOVERNMENT_FORM) != "law.a01_chartered_company_rule"
    priority = [c.slot for c in reg.categories if c.stage == "M4-2"]
    assert (st.country_laws[:, priority] != K.LAW_VALUE_UNSET).all()
    assert (st.country_laws[:, K.LAW_SLOT_JUDICIARY] == K.LAW_VALUE_UNSET).all()  # not a priority category
    ri = st.region_code_to_idx
    abolished = reg.option("law.c01_abolished").value
    assert effective_law(st, ri["hist1836.USA_NEW_YORK"], K.LAW_SLOT_SLAVERY) == abolished
    assert effective_law(st, ri["hist1836.USA_VIRGINIA"], K.LAW_SLOT_SLAVERY) == reg.option("law.c01_legal").value
    assert st.lawovr_region_uid.shape[0] == 14


def test_1836_save_roundtrip_keeps_politics(tmp_path):
    core = SimulationCore.load_scenario(str(S1836), seed=3)
    core.step_week()
    loaded = load_simulation(save_simulation(core, tmp_path / "s.sav"))
    for name in ("country_laws", "country_institution_levels", "lawovr_region_uid", "lawovr_slot", "lawovr_value", "lawovr_until_week"):
        assert np.array_equal(getattr(loaded.state, name), getattr(core.state, name)), name
    assert loaded.state.compute_state_hash() == core.state.compute_state_hash()
    snap = StateSnapshot.from_state(core.state)
    assert snap.country_laws.shape[1] == 40 and snap.lawovr_slot.shape[0] == 14
    assert snap.country_institution_levels.shape == (core.state.country_id.shape[0], 6)
    with pytest.raises(ValueError):
        snap.lawovr_value[0] = 0  # read-only for UI and AI


def test_released_country_inherits_the_v42_laws():
    core = SimulationCore.load_scenario(str(S1836), seed=5)
    st = core.state
    gbr = st.country_code_to_idx["GBR"]
    region = st.region_code_to_idx["hist1836.GBR_JAMAICA"]
    res = release_region_as_subject(st, ReleaseRegionCommand(country_id=gbr, region_ids=(region,), province_ids=(), release_type="INDEPENDENT"))
    assert res is not None
    new = res["new_country_id"]
    assert (st.country_laws[new, 6:] == st.country_laws[gbr, 6:]).all()
    assert st.country_ig_approval.shape == (st.country_id.shape[0], 18)
    assert st.country_institution_levels.shape == (st.country_id.shape[0], 6)


@pytest.mark.parametrize("bad", [{"D02": "law.space_ppp"}, {"A01": "law.a02_presidential"}, {"A01": "law.nope"}])
def test_scenario_law_categories_are_checked(tmp_path, bad):
    raw = json.loads(S1836.read_text(encoding="utf-8"))
    raw["countries"][0]["law_categories"] = bad
    raw["geography"]["geo_dir"] = str(ROOT / "assets" / "maps" / "earth")
    p = tmp_path / "bad.json"
    p.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    with pytest.raises((PoliticsRegistryError, KeyError)):
        SimulationCore.load_scenario(str(p), seed=1)
