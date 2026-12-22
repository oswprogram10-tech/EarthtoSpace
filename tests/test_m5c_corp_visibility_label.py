"""ETS-M5C-CORP-VISIBILITY-ID-LABEL-R1: the corporation page hides what the settlement page hides, and an unusable
corporation number is never shown as a reference."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from game.core.constants import LAYER_EARTH, OWNER_CORP, encode_owner_entity_id
from game.core.engine import SimulationCore
from game.core.semantic_hash import compute_semantic_hash
from game.politics import polity_foundation as pf

ROOT = Path(__file__).resolve().parents[1]
WHERE = "그 시설이 있는 곳을 다스리는 나라"


def _state(name: str = "scenario_2035"):
    return SimulationCore.load_scenario(ROOT / "data" / f"{name}.json", seed=42).state


def _facts(row) -> dict:
    return {f.label: f for f in row.facts}


def _own(st, corp_row: int, *codes: str) -> None:
    """Test input: the corporation owns the first facility of each place."""
    for c in codes:
        b = np.flatnonzero(st.bldg_region_id == st.region_code_to_idx[c])[0]
        st.bldg_owner_entity_id[b] = encode_owner_entity_id(OWNER_CORP, corp_row)


def _name(st, code: str) -> str:
    return st.country_display_names[st.region_owner_country_id[st.region_code_to_idx[code]]]


def test_a_hidden_foreign_site_does_not_name_its_government():
    st = _state()
    _own(st, 0, "luna_shackleton", "luna_tranquillitatis", "mars_arcadia")
    usa, mars = 0, st.region_code_to_idx["mars_arcadia"]
    names = [_name(st, c) for c in ("luna_shackleton", "luna_tranquillitatis", "mars_arcadia")]
    assert len(set(names)) == 3
    st.region_explored[mars] = 1
    assert _facts(pf.view(st, usa).corporations[0])[WHERE].text == ", ".join(f"{n} 1곳" for n in sorted(names))
    st.region_explored[mars] = 0
    before = st.compute_state_hash(), compute_semantic_hash(st)
    v = pf.view(st, usa)
    f = _facts(v.corporations[0])
    assert f[WHERE].text == ", ".join(f"{n} 1곳" for n in sorted(names[:2])) + ", 공개되지 않은 곳 1곳"
    assert names[2] not in pf.page_html(v, "corporation").split("<h4>")[1]  # nowhere in the recorded corporations
    assert (f["소유 시설"].status, f["소유 시설"].text) == (pf.KNOWN, "3곳")
    assert v.hidden_settlements and f"region:{int(st.region_uid[mars])}" not in {x.ref for x in v.settlements}
    # the country that governs the site sees it on both pages
    own = pf.view(st, int(st.region_owner_country_id[mars]))
    assert f"{names[2]} 1곳" in _facts(own.corporations[0])[WHERE].text
    assert f"region:{int(st.region_uid[mars])}" in {x.ref for x in own.settlements}
    assert (st.compute_state_hash(), compute_semantic_hash(st)) == before


def test_both_pages_agree_on_every_site_for_every_country():
    st = _state()
    space = np.flatnonzero(st.region_layer != LAYER_EARTH)
    st.region_explored[space[::2]] = 0
    st.region_owner_country_id[space[2]] = -1  # unexplored and governed by nobody
    for c in range(int(st.country_id.shape[0])):
        listed = {x.ref for x in pf.view(st, c).settlements}
        for r in space.tolist():
            text = pf._where_owned(st, c, np.flatnonzero(st.bldg_region_id == r)[:1])
            if text:
                assert (f"region:{int(st.region_uid[r])}" in listed) == (text != "공개되지 않은 곳 1곳")
    earth = np.flatnonzero(st.region_layer[st.bldg_region_id] == LAYER_EARTH)[:1]
    assert "공개되지 않은" not in pf._where_owned(st, 0, earth)


@pytest.mark.parametrize("ids,reasons", [((55, 55), ("겹쳐", "겹쳐")), ((-3, 7), ("음수", None)), ((-1, -1), ("음수", "음수"))])
def test_an_unusable_number_is_said_and_never_shown_as_a_reference(ids, reasons):
    st = _state()
    st.corp_id[:] = ids
    v = pf.view(st, 0)
    recorded = pf.page_html(v, "corporation").split("<h4>")[1]
    for k, (row, value, why) in enumerate(zip(v.corporations, ids, reasons)):
        number = _facts(row)["영구 번호"]
        if why is None:
            assert (row.ref, row.name, number.status, number.text) == ("corp:7", "기업 7번", pf.KNOWN, "corp:7")
            assert "[corp:7]" in recorded
            continue
        assert (row.ref, row.name) == ("", f"번호가 잘못된 기업 (목록 {k + 1}번째)")
        assert number.status == pf.INVALID and str(value) in number.text and why in number.text
        assert f"corp:{value}" not in recorded and f"기업 {value}번" not in recorded and "[]" not in recorded
        assert pf.resolve_ref(st, f"corp:{value}").code != pf.OK  # still refused
    assert len({r.name for r in v.corporations}) == 2 and "잘못된 참조" in recorded


def test_shipped_corporations_read_as_before():
    for name, refs in (("scenario_2035", ["corp:0", "corp:1"]), ("m1_scenario", ["corp:0"]), ("scenario_1836", []),
                       ("scenario_1957", [])):
        rows = pf.view(_state(name), 0).corporations
        assert [r.ref for r in rows] == refs and [r.name for r in rows] == [f"기업 {x[5:]}번" for x in refs]
        for r in rows:
            f = _facts(r)
            assert f["소유 시설"].text == "0곳 (실제로 없음)" and WHERE not in f and f["운영하는 시설"].status == pf.MISSING
