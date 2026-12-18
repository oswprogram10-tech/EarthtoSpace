"""M4-2.1A ideology registry: IDEO-01, IDEO-02, IDEO-04 (design 8.3.24-8.3.26, 8.3.33) and broken-input checks.

Expected values are typed in from the design text (v4.3.5), independently of the data files they check.
"""

from __future__ import annotations

import copy
import json

import numpy as np
import pytest

import game.core  # noqa: F401  (import order: core before politics)
from game.core import constants as K
from game.politics.ideology_registry import (
    AXES,
    FAMILY_IDS,
    POLITICS_MODEL_VERSION,
    IdeologyRegistryError,
    build_ideology_registry,
    ideology_registry,
)
from game.politics.registry import DATA_DIR, PoliticsRegistryError


def _raw(name: str) -> dict:
    return json.loads((DATA_DIR / name).read_text(encoding="utf-8"))


def _inputs() -> list[dict]:
    return [_raw("ideologies.json"), _raw("ig_ideology_affinity.json"), _raw("profession_politics.json"),
            _raw("interest_groups.json"), _raw("r2a_dplus/alaw_dplus_source.json")]


# 8.3.24 display order (ordinal = number - 1)
DOC_IDS = """monarchism aristocratic_elitism traditional_conservatism reactionary religious_politics classical_liberalism
social_liberalism republicanism christian_democracy social_democracy democratic_socialism syndicalism marxism leninism
council_communism anarchism nationalism national_liberation ultranationalism fascism nazism corporatism
state_industrialism federal_autonomism technocracy ecologism terracentrism planetary_autonomism planetary_separatism
solar_integrationism corporate_hegemonism automationism transhumanism humanocentrism digital_rights
post_scarcity_socialism""".split()

# 8.3.25, display numbers
DOC_FAMILIES = {
    "traditional": [1, 2, 3, 4, 5, 9],
    "liberal_market": [6, 7, 8, 31],
    "socialist": [10, 11, 12, 13, 14, 15, 16, 36],
    "national_state": [17, 19, 20, 21, 22, 23, 27],
    "self_determination": [18, 24, 28, 29],
    "preservation": [26, 34],
    "technology": [25, 32, 33],
    "solar_digital": [30, 35],
}

# 8.3.26 IG rows: slot -> (primary display numbers, secondary display numbers)
DOC_IG = {
    0: ([23, 3], [25, 27]), 1: ([31, 6], [32, 30]), 2: ([28, 12], [29, 11]), 3: ([25, 7], [33, 35]),
    4: ([26], [36, 7]), 5: ([10, 27], [11, 7]), 6: ([17, 19], [4, 22]), 7: ([2, 1], [4, 3]), 8: ([3, 18], [5, 24]),
    9: ([5, 3], [9, 34]), 10: ([6, 8], [9, 7]), 11: ([6, 23], [32, 22]), 12: ([6, 31], [7]),
    13: ([10, 12], [13, 14, 15, 34]), 14: ([7, 8], [11, 16]), 15: ([24, 18], [3]), 16: ([28, 29], [30, 8]),
    17: ([33, 35], [32, 36]),
}

# 8.3.26 profession rows: name | primary IG | secondary IGs | a_job | display number:value (unlisted = 0)
DOC_PROF = """
UNEMPLOYED | 5 | 14,13 | -0.04 | 7:1.175 8:0.375 10:1.875 11:1 12:0.375 13:0.2 14:0.2 15:0.2 16:0.2 27:1.5 34:0.2
FARMER | 8 | 9,15 | -0.03 | 3:2 5:1.175 9:0.2 18:1.875 24:1.175 34:0.2
LABORER | 13 | 5 | 0 | 7:0.4 10:2 11:0.4 12:1.5 13:0.8 14:0.8 15:0.8 27:0.75 34:0.8
MINER | 13 | 2,15 | 0 | 3:0.2 10:1.5 11:0.2 12:1.875 13:0.8 14:0.8 15:0.8 18:0.375 24:0.375 28:0.375 29:0.2 34:0.8
MACHINIST | 13 | 10,3 | 0.02 | 6:0.375 7:0.575 8:0.375 9:0.2 10:1.5 12:1.5 13:0.8 14:0.8 15:0.8 25:0.375 33:0.2 34:0.8 35:0.2
CLERK | 10 | 0,14 | 0.04 | 3:0.375 6:1.5 7:1.175 8:1.875 9:0.8 11:0.2 16:0.2 23:0.375 25:0.2 27:0.2
ENGINEER | 3 | 13 | 0.04 | 7:1.5 10:0.75 12:0.75 13:0.4 14:0.4 15:0.4 25:1.5 33:0.8 34:0.4 35:0.8
ACADEMIC | 3 | 4,14 | 0.08 | 7:2 8:0.375 11:0.2 16:0.2 25:1.5 26:0.375 33:0.8 35:0.8 36:0.2
BUREAUCRAT | 0 | 15,5 | 0.06 | 3:1.7 7:0.2 10:0.375 11:0.2 18:0.375 23:1.5 24:0.375 25:0.8 27:1.175
CAPITALIST | 11 | 12,1 | 0.05 | 6:2 7:0.2 22:0.8 23:1.5 30:0.2 31:0.75 32:1
OFFICER_SOLDIER | 6 | 0,15 | 0.03 | 3:0.575 4:0.8 17:1.5 18:0.375 19:1.5 22:0.8 23:0.375 24:0.375 25:0.2 27:0.2
ARISTOCRAT | 7 | 9,15 | 0.05 | 1:1.5 2:1.5 3:1.375 4:0.8 5:0.375 9:0.2 18:0.375 24:0.375 34:0.2
CLERGYMAN | 9 | 5,15 | 0.06 | 3:1.7 5:1.5 7:0.2 9:0.8 10:0.375 11:0.2 18:0.375 24:0.375 27:0.375 34:0.8
"""

# 8.3.24: the 14 Round-1B difference cells, all null
ROUND_1B_NULL = [
    ("federal_autonomism", "citizenship"), ("ecologism", "tradition"), ("ecologism", "regional_power"),
    ("planetary_autonomism", "citizenship"), ("planetary_separatism", "power"),
    ("solar_integrationism", "regional_power"), ("corporate_hegemonism", "environment"),
    ("corporate_hegemonism", "automation"), ("transhumanism", "citizenship"), ("transhumanism", "tradition"),
    ("transhumanism", "international_order"), ("digital_rights", "power"),
    ("digital_rights", "international_order"), ("post_scarcity_socialism", "citizenship"),
]


def _prof_rows():
    out = []
    for line in DOC_PROF.strip().splitlines():
        name, prim, sec, aj, cells = (x.strip() for x in line.split("|"))
        out.append((name, int(prim), [int(x) for x in sec.split(",")] if sec else [], float(aj),
                    {int(a) - 1: float(b) for a, b in (kv.split(":") for kv in cells.split())}))
    return out


# --- IDEO-01 ------------------------------------------------------------------------------------------------

def test_ideo01_36_ids_360_cells_8_families():
    reg = ideology_registry()
    assert POLITICS_MODEL_VERSION == 1
    assert [i.id for i in reg.ideologies] == ["ideo." + x for x in DOC_IDS]
    assert [i.ordinal for i in reg.ideologies] == list(range(36))
    assert reg.axes == AXES and len(AXES) == 10
    # B2-FIX-02 A-N01: storage is int8 x 2 (vectors_x2) + mask; vectors is the decoded float32 view
    assert reg.vectors_x2.shape == (36, 10) and reg.vectors_x2.dtype == np.int8
    assert reg.vectors.shape == (36, 10) and reg.vectors.dtype == np.float32
    np.testing.assert_array_equal(reg.vectors_x2, (reg.vectors * 2).astype(np.int8))
    assert reg.vector_valid.shape == (36, 10) and reg.vector_valid.dtype == np.bool_
    assert reg.vectors.size == 360
    assert reg.families == FAMILY_IDS == tuple(DOC_FAMILIES)
    for f, nums in DOC_FAMILIES.items():
        assert reg.family_members[f] == tuple("ideo." + DOC_IDS[n - 1] for n in nums)
    every = [m for f in reg.families for m in reg.family_members[f]]
    assert sorted(every) == sorted(i.id for i in reg.ideologies) and len(every) == 36  # each exactly once
    for i in reg.ideologies:
        assert reg.families[int(reg.family_of[i.ordinal])] == i.family
        assert i.id in reg.family_members[i.family]


def test_registry_arrays_are_read_only():
    reg = ideology_registry()
    for arr in (reg.vectors, reg.vectors_x2, reg.vector_valid, reg.family_of, reg.ig_affinity, reg.prof_affinity,
                reg.a_job):
        with pytest.raises(ValueError):
            arr[0] = 1


# --- IDEO-02 ------------------------------------------------------------------------------------------------

def test_ideo02_null_and_explicit_zero_stay_distinct():
    reg = ideology_registry()
    nulls = ~reg.vector_valid
    assert int(nulls.sum()) == 206
    assert int(reg.vector_valid.sum()) == 154
    assert np.all(reg.vectors[nulls] == 0) and np.all(reg.vectors_x2[nulls] == 0)  # stored 0, but not valid
    zeros = reg.vector_valid & (reg.vectors == 0)
    ax = {a: n for n, a in enumerate(AXES)}
    got = sorted((reg.ideologies[i].id, AXES[a]) for i, a in zip(*np.nonzero(zeros)))
    assert got == sorted([("ideo.christian_democracy", "coordination"), ("ideo.social_democracy", "coordination"),
                          ("ideo.social_democracy", "ownership"), ("ideo.state_industrialism", "ownership")])
    sd = reg.index("ideo.social_democracy")
    assert reg.vector_valid[sd, ax["coordination"]] and reg.vectors[sd, ax["coordination"]] == 0
    assert not reg.vector_valid[sd, ax["tradition"]]
    assert reg.ideologies[sd].vector[ax["coordination"]] == 0 and reg.ideologies[sd].vector[ax["tradition"]] is None
    assert not reg.vector_valid[reg.index("ideo.transhumanism")].any()  # all-null allowed (D09 program)


def test_round_1b_difference_cells_are_null():
    reg = ideology_registry()
    assert len(ROUND_1B_NULL) == 14
    for ideo, axis in ROUND_1B_NULL:
        assert not reg.vector_valid[reg.index("ideo." + ideo), AXES.index(axis)], (ideo, axis)


def test_spot_vectors_from_design():
    reg = ideology_registry()
    v = lambda name: [None if not reg.vector_valid[reg.index("ideo." + name), a] else
                      int(reg.vectors[reg.index("ideo." + name), a]) for a in range(10)]
    assert v("monarchism") == [1, None, None, None, None, 2, None, None, None, None]
    assert v("council_communism") == [-2, 1, 2, 2, -2, -2, -2, -2, None, None]
    assert v("technocracy") == [1, 1, None, None, None, -2, 1, -1, None, 1]
    assert v("post_scarcity_socialism") == [None, 1, 2, 2, None, None, None, None, None, 2]


# --- IDEO-04 ------------------------------------------------------------------------------------------------

def test_ideo04_ig_affinity_18x36_reproduces_design():
    reg = ideology_registry()
    assert reg.ig_affinity.shape == (18, 36) and reg.ig_affinity.dtype == np.float32
    want = np.zeros((18, 36), dtype=np.float32)
    for g, (prim, sec) in DOC_IG.items():
        want[g, [n - 1 for n in prim]] = 1.5
        want[g, [n - 1 for n in sec]] = 0.8
    assert np.array_equal(reg.ig_affinity, want)
    # the IG6 fascism/nazism 0.8 is documented, inactive and not in the static matrix
    g6 = reg.ig_ids.index("ig_space_forces")
    assert reg.ig_affinity[g6, reg.index("ideo.fascism")] == 0 and reg.ig_affinity[g6, reg.index("ideo.nazism")] == 0
    (cond,) = reg.conditional_affinities
    assert cond.ig == "ig_space_forces" and cond.ideologies == ("ideo.fascism", "ideo.nazism")
    assert cond.weight == 0.8 and cond.min_crisis == 0.8 and cond.active is False


def test_ideo04_profession_affinity_13x36_reproduces_all_468_design_cells():
    reg = ideology_registry()
    assert reg.prof_affinity.shape == (13, 36) and reg.prof_affinity.dtype == np.float32
    rows = _prof_rows()
    assert [r[0] for r in rows] == K.PROF_NAME_BY_ID == list(reg.profession_names)
    checked = listed = 0
    for p, (name, prim, sec, aj, cells) in enumerate(rows):
        assert reg.prof_primary_ig[p] == reg.ig_ids[prim]
        assert reg.prof_secondary_igs[p] == tuple(reg.ig_ids[s] for s in sec)
        for i in range(36):
            assert round(float(reg.prof_affinity[p, i]), 3) == round(cells.get(i, 0.0), 3), (name, i + 1)
            checked += 1
        listed += len(cells)
    assert checked == 468
    assert listed == int(np.count_nonzero(reg.prof_affinity)) == 125


def test_ideo04_a_job_values():
    reg = ideology_registry()
    assert reg.a_job.dtype == np.float32 and reg.a_job.shape == (13,)
    assert reg.a_job.tolist() == pytest.approx([r[3] for r in _prof_rows()], abs=1e-7)
    assert [round(float(x), 2) for x in reg.a_job] == [-0.04, -0.03, 0, 0, 0.02, 0.04, 0.04, 0.08, 0.06, 0.05, 0.03,
                                                         0.05, 0.06]


def test_profession_affinity_is_compiled_not_stored():
    prof = _raw("profession_politics.json")
    for row in prof["rows"]:
        assert set(row) == {"profession", "primary_ig", "secondary_igs", "a_job"}


# --- ids against the existing registries ---------------------------------------------------------------------

def test_data_ids_match_existing_registries():
    ig_ids = [g["id"] for g in sorted(_raw("interest_groups.json")["interest_groups"], key=lambda g: g["slot"])]
    aff = _raw("ig_ideology_affinity.json")
    assert [r["ig"] for r in aff["rows"]] == ig_ids
    prof = _raw("profession_politics.json")
    assert [r["profession"] for r in prof["rows"]] == K.PROF_NAME_BY_ID
    for r in prof["rows"]:
        assert r["primary_ig"] in ig_ids and all(s in ig_ids for s in r["secondary_igs"])
    ideo_ids = {i["id"] for i in _raw("ideologies.json")["ideologies"]}
    for r in aff["rows"]:
        assert set(r["primary"]) | set(r["secondary"]) <= ideo_ids
    assert ideology_registry().ig_ids == tuple(ig_ids)


def test_dplus_source_cross_check_matches():
    src = _raw("r2a_dplus/alaw_dplus_source.json")
    reg = ideology_registry()
    for s in src["ideologies"]:
        i = reg.ideologies[reg.index("ideo." + s["id"])]
        assert i.ordinal == s["ordinal"] - 1 and list(i.vector) == s["vector"] and sorted(i.tags) == sorted(s["tags"])


# --- broken inputs ----------------------------------------------------------------------------------------------

def _expect_error(mutate, text: str):
    args = copy.deepcopy(_inputs())
    mutate(*args)
    with pytest.raises(IdeologyRegistryError, match=text) as exc:
        build_ideology_registry(*args)
    assert isinstance(exc.value, PoliticsRegistryError)


def test_valid_inputs_build():
    build_ideology_registry(*_inputs())


def test_duplicate_ideology_id_raises():
    def m(ideo, *_):
        ideo["ideologies"][1]["id"] = ideo["ideologies"][0]["id"]
    _expect_error(m, "이념 ID 중복")


def test_ideology_in_two_families_raises():
    def m(ideo, *_):
        ideo["families"][1]["members"].append("ideo.monarchism")
    _expect_error(m, "두 번 이상")


def test_ideology_in_no_family_raises():
    def m(ideo, *_):
        ideo["families"][0]["members"].remove("ideo.monarchism")
    _expect_error(m, "어느 계열에도 없습니다")


def test_vector_differs_from_dplus_source_raises():
    def m(ideo, *_):
        ideo["ideologies"][0]["vector"][1] = 0  # null -> explicit 0 is a real difference
    _expect_error(m, "D\\+ 원본")


def test_tags_differ_from_dplus_source_raises():
    def m(ideo, *_):
        ideo["ideologies"][4]["tags"] = ["religious_authority", "extra"]
    _expect_error(m, "태그")


def test_half_value_or_out_of_range_vector_raises():
    # B2-FIX-02 A-N01 (design 8.3.24): a 0.5 is a legal value only with a recorded axis_basis; without one it is
    # still refused. Off-grid and out-of-range values are refused as before.
    # Since PR #8 every ideology records an axis_basis for every axis, so the record of this axis is removed
    # first: otherwise the 0.5 is legal and only the D+ source cross-check (a different error) fires.
    def m(ideo, *_):
        ideo["ideologies"][0]["vector"][0] = 0.5
        ideo["ideologies"][0].get("axis_basis", {}).pop(ideo["axes"][0], None)
    _expect_error(m, "axis_basis 근거가 없습니다")

    for bad, why in ((0.25, "0.5 단위"), (2.5, "범위 밖"), (3, "범위 밖"), (True, "숫자 또는 null")):
        def m2(ideo, *_, bad=bad):
            ideo["ideologies"][0]["vector"][0] = bad
        _expect_error(m2, why)


def test_unknown_ig_or_ideology_in_affinity_raises():
    def m(_i, aff, *_):
        aff["rows"][3]["secondary"].append("ideo.unknown")
    _expect_error(m, "없는 이념")

    def m2(_i, _a, prof, *_):
        prof["rows"][0]["primary_ig"] = "ig_unknown"
    _expect_error(m2, "IG 참조 오류")


def test_profession_order_must_match_constants_raises():
    def m(_i, _a, prof, *_):
        prof["rows"][0], prof["rows"][1] = prof["rows"][1], prof["rows"][0]
    _expect_error(m, "PROF_NAME_BY_ID")


def test_conditional_affinity_must_stay_inactive():
    def m(_i, aff, *_):
        aff["conditional_affinities"][0]["active"] = True
    _expect_error(m, "비활성")
