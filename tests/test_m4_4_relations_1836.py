"""ETS-M44: the read-only 1836 relations fixture (Zollverein, Steuerverein, German Confederation, personal union,
Habsburg internal administration): kinds kept apart, dates only as recorded (nothing forced), no historical tariff,
and no effect on the game."""

from __future__ import annotations

import copy
import json

import pytest

import game.core  # noqa: F401
from game.core.engine import SimulationCore
from game.diplomacy import customs_union as CU
from game.diplomacy import relations_1836 as R
from game.diplomacy import treaties as T


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    monkeypatch.delenv(T.ENV_FLAG, raising=False)


def _raw() -> dict:
    return json.loads(R.PATH.read_text(encoding="utf-8"))


def _mem(fx, rid: str, polity: str) -> R.Member:
    return next(m for m in fx.get(rid).members if m.polity == polity)


def test_relation_kinds_are_separate_records():
    fx = R.load()
    kinds = {r.id: r.kind for r in fx.relations}
    assert kinds == {"zollverein": "customs_union", "steuerverein": "customs_union",
                     "german_confederation": "political_defence_confederation",
                     "personal_union_gbr_han": "personal_union", "habsburg_internal": "internal_administration"}
    assert R.customs_relations_of("BAD") == ("zollverein",)  # also a Confederation member: not a customs relation
    assert R.customs_relations_of("HAN") == ("steuerverein",)
    assert R.customs_relations_of("GBR") == ()  # personal union with Hanover is no customs union
    assert R.customs_relations_of("AUS") == ()  # Confederation and Habsburg internal: no customs union
    for r in fx.relations:
        assert r.internal_exemption == r.is_customs_union
        assert r.common_external_tariff == ("unverified" if r.is_customs_union else "none")


def test_zollverein_start_state_baden_nassau_frankfurt():
    fx = R.load()
    s = fx.start_date
    assert s == "1836-01-01"
    bad, nas, frm = (_mem(fx, "zollverein", p) for p in ("BAD", "NAS", "FRM"))
    assert bad.entry_date == "1836-01-01" and R.status_on(bad, s, s) == "IN_FORCE"
    assert nas.status_at_start == "SIGNED" and nas.entry_date is None
    assert frm.status_at_start == "UNSIGNED" and frm.entry_date is None
    assert nas.historical_entry_reference == frm.historical_entry_reference == "1836-04-01"
    # recorded, never forced: after the historical date they are still as at the start
    for d in ("1836-04-01", "1836-04-02", "1837-01-01"):
        assert R.status_on(nas, d, s) == "SIGNED" and R.status_on(frm, d, s) == "UNSIGNED"
    assert R.status_on(bad, "1835-12-31", s) == "UNKNOWN"
    assert "NAS" not in R.in_force_on(fx.get("zollverein"), "1836-06-01", s)


def test_oldenburg_date_is_not_an_entry_date():
    fx = R.load()
    old = _mem(fx, "steuerverein", "OLD")
    assert old.undetermined_date == "1836-05-07" and old.entry_date is None and old.historical_entry_reference is None
    assert "발효일로 추정하지 않는다" in old.undetermined_date_kind_ko
    assert R.status_on(old, "1836-06-01", fx.start_date) == "NOT_YET"
    raw = _raw()
    o = next(m for m in raw["relations"][1]["members"] if m["polity"] == "OLD")
    o["status_at_start"], o["entry_date"] = "IN_FORCE", "1836-05-07"
    with pytest.raises(R.FixtureError):
        R.parse(raw)


def test_comparison_of_the_two_unions():
    cmp_ = {c["id"]: c for c in R.comparison()}
    zv, sv = cmp_["zollverein"], cmp_["steuerverein"]
    assert set(zv["in_force_at_start"]) == {"PRU", "HED", "HES", "BAV", "WUR", "SAX", "THURINGIA", "BAD"}
    assert zv["signed_only_at_start"] == ("NAS",) and zv["not_member_at_start"] == ("FRM",)
    assert set(sv["in_force_at_start"]) == {"HAN", "BRA"} and sv["not_member_at_start"] == ("OLD",)
    assert not set(zv["in_force_at_start"]) & set(sv["in_force_at_start"])
    assert zv["internal_exemption"] and sv["internal_exemption"]
    assert zv["common_external_tariff"] == sv["common_external_tariff"] == "역사 세율 미입력(검증 전)"
    assert zv["game_countries"] == ("PRU",) and sv["game_countries"] == ()
    assert sv["undetermined_dates"] == {"OLD": "1836-05-07"} and zv["reference_dates_not_forced"] == {
        "NAS": "1836-04-01", "FRM": "1836-04-01"}


@pytest.mark.parametrize("mutate", [
    lambda r: r["relations"][0].__setitem__("cet_rate", 0.1),
    lambda r: r["relations"][0]["members"][0].__setitem__("duty_per_weight", 1.0),
    lambda r: r["relations"][0].__setitem__("tariff_schedule", "1837-39"),
    lambda r: r["tariff_policy"].__setitem__("historical_rates_entered", True),
    lambda r: r["relations"][0]["members"][8].__setitem__("entry_date", "1836-01-01"),  # NAS signed only
    lambda r: r["relations"][0]["members"][8].__setitem__("historical_entry_reference", "1835-12-01"),
    lambda r: r["relations"][2].__setitem__("internal_exemption", True),  # Confederation is no customs union
    lambda r: r["relations"][3].__setitem__("kind", "customs_union_auto"),
    lambda r: r["relations"][0]["members"][7].__setitem__("entry_date", "1836-02-30"),
])
def test_fixture_refuses_rates_forced_dates_and_mixed_kinds(mutate):
    raw = _raw()
    mutate(raw)
    with pytest.raises(R.FixtureError):
        R.parse(raw)


def test_the_fixture_never_touches_the_game():
    core = SimulationCore.load_scenario("data/scenario_1836.json", seed=1000, treaty_pilot=True)
    st = core.state
    before = copy.deepcopy(st.m44_treaty)
    h = st.compute_state_hash()
    R.load.cache_clear()
    fx = R.load()
    lines = R.display_lines(fx)
    assert st.compute_state_hash() == h and st.m44_treaty == before and CU.block(st) is None
    assert lines[0].startswith("역사 기록(읽기 전용, 게임에 적용하지 않음)")
    assert any("기록만, 강제 안 함" in x for x in lines) and any("종류 미확인, 발효일 아님" in x for x in lines)
    codes = set(st.country_idx_to_code)
    for r in fx.relations:
        for m in r.members:
            assert (m.game_country is None) or m.game_country in codes
            if m.game_country is None:
                assert m.polity not in codes  # every polity the game lacks stays a record only
