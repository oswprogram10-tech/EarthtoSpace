"""M5-D detail map, world regions: which approved model may stand where and when (1836 / 1957 / 2035).

The registry and the selection rules are checked from the repository alone; the scene lookup and the game window
with a synthetic scene and kit; the three regions' real scenes when they are built locally
(tools/m5d_detail_world.py). The GL-window path is driven by tools/m5d_detail_world_capture.py.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from game.renderer.detail_map import selection as sel  # noqa: E402
from tools import m5d_detail_map as dm  # noqa: E402
from tools import m5d_detail_world as dw  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / "local_data" / "m5d_detail_scenes"
S2035 = ROOT / "data" / "scenario_2035.json"
HOUSES = {"house_straw_small", "house_straw_long", "house_tile", "house_tile_hall"}
GYEONGSANG = {1836: "hist1836.JOS_GYEONGSANG", 1957: "hist1957.ASI.KOR_GYEONGNAM", 2035: "hist2035.ASI.KOR_SOUTH_GYEONGSANG"}
UIDS = {"inner_niger_delta": {1836: 961868411, 1957: 1391625810, 2035: 2019800761},
        "banks_peninsula_coast": {1836: 531188116, 1957: 675132325, 2035: 1279310610},
        "gyeongsang_tongyeong": {1836: 1240285317}}
JEOLLA = "hist1836.JOS_JEOLLA"
MOPTI = {1836: "hist1836.AFR.MASSINA_DJENNE", 1957: "hist1957.AFR.SOUDAN_MOPTI", 2035: "hist2035.AFR.MLI_MOPTI"}


@pytest.fixture()
def reg():
    return copy.deepcopy(sel.read_registry())


# ----------------------------------------------------------------------------- registry
def test_registry_agrees_with_the_model_lock_and_the_catalogs(reg):
    src = json.loads((ROOT / "tools" / "m5d_detail" / "kit_sources.json").read_text(encoding="utf-8"))
    by = {m["id"]: m for m in src["models"]}
    assert {a["id"] for a in reg["assets"]} == set(by)
    for a in reg["assets"]:
        assert a["source"] == by[a["id"]]["source"] in src["sources"]
        assert (a["category"] == "dwelling") == (by[a["id"]]["kind"] == "house")
    clim = {a["id"]: a["climates"] for a in reg["assets"] if a["category"] == "nature"}
    placed = {}
    for f in ("nature_detail_catalog.json", "nature_dry_catalog.json"):
        for e in json.loads((ROOT / "tools" / "m5d_detail" / f).read_text(encoding="utf-8"))["entries"]:
            placed[e["lod"]["lod0"].split(":", 1)[1]] = e["climates"]
    assert placed == clim


def test_nothing_unmade_is_registered_as_a_model(reg):
    """No facility, crop or prop model exists; every missing file is named and none is claimed as an asset."""
    assert {a["category"] for a in reg["assets"]} == {"dwelling", "nature"}
    assert {a["id"] for a in reg["assets"] if a["category"] == "dwelling"} == HOUSES
    ids = {a["id"] for a in reg["assets"]}
    names = []
    for r in reg["required_files"]:
        assert r["status"] == "not_made" and r["id"] not in ids and r["why"]
        names += r["files"]
        assert all(f.startswith("ets_") and f.endswith(("__near.glb", "__map.glb")) for f in r["files"])
    assert len(names) == len(set(names))
    for p in reg["pending_sources"]:
        assert p["bytes"] > 0 and p["status"] in ("not_readable_in_cloud", "held_no_confirmed_region")
        assert (p["sha256"] is None) == (p["status"] == "not_readable_in_cloud")
    tracked = [p for p in (ROOT / "assets").rglob("*") if p.suffix.lower() in (".glb", ".gltf", ".zip", ".blend")]
    assert tracked == []


@pytest.mark.parametrize("break_it, word", [
    (lambda r: r["assets"].append(dict(r["assets"][0])), "중복"),
    (lambda r: next(a for a in r["assets"] if a["category"] == "dwelling").update(years=None), "연도"),
    (lambda r: next(a for a in r["assets"] if a["category"] == "dwelling").update(years=[1836, 1957]), "연도"),
    (lambda r: next(a for a in r["assets"] if a["category"] == "dwelling").update(style="somewhere"), "양식"),
    (lambda r: r["styles"][0].update(evidence=[]), "근거"),
    (lambda r: r["styles"][0]["states"].update({"1836": ["hist1836.JOS_*"]}), "정확히"),
    (lambda r: r["styles"].append(dict(r["styles"][0], id="second")), "양식이 둘"),
    (lambda r: r["required_files"].append({"id": "house_tile", "files": ["x"]}), "이미 자산"),
    (lambda r: r.update(schema="other"), "schema"),
    (lambda r: r.pop("state_uids"), "state_uids"),
    (lambda r: r["state_uids"]["1957"].update({MOPTI[1957]: "1391625810"}), "지역 번호"),
    (lambda r: r["state_uids"]["1957"].update({MOPTI[1957]: 675132325}), "지역 번호"),
])
def test_a_contradicting_registry_is_refused(reg, break_it, word):
    break_it(reg)
    with pytest.raises(sel.RegistryError, match=word):
        sel.validate_registry(reg)


def test_unreadable_registry_says_so(tmp_path):
    for text in ("{", "[]", '{"schema": "ets.m5d.detail_asset_registry/1", "eras": [1836], "assets": [{}]}'):
        p = tmp_path / "r.json"
        p.write_text(text, encoding="utf-8")
        with pytest.raises(sel.RegistryError):
            sel.read_registry(p)
    with pytest.raises(sel.RegistryError):
        sel.read_registry(tmp_path / "none.json")


# ----------------------------------------------------------------------------- selection by state, year, climate
def test_the_1836_houses_stay_in_1836_and_in_their_states():
    s = sel.select(1836, GYEONGSANG[1836], "Cfa")
    assert set(s.dwellings) == HOUSES and s.match == "exact" and not s.reason
    for code in ("JEOLLA", "GANGWON", "GYEONGGI"):  # the reviewed pilots, recorded as approximations
        q = sel.select(1836, f"hist1836.JOS_{code}", "Cfa")
        assert set(q.dwellings) == HOUSES and q.match == "approved_approximation"
    for y in (1957, 2035):
        q = sel.select(y, GYEONGSANG[y], "Cfa")
        assert q.dwellings == () and q.facilities == () and str(y) in q.reason and q.nature
    # a neighbour, the same climate, or the 1836 code in another year is not enough
    for y, code in ((1836, "hist1836.JOS_CHUNGCHEONG"), (1836, "hist1836.JPN_KYUSHU"), (1836, GYEONGSANG[1957]),
                    (1957, GYEONGSANG[1836]), (1836, MOPTI[1836]), (1836, "")):
        q = sel.select(y, code, "Cfa")
        assert q.dwellings == () and q.reason, (y, code)
    assert sel.select(1900, GYEONGSANG[1836], "Cfa").nature == ()


def test_a_style_of_several_years_keeps_each_year_apart(reg):
    """A later style may span two eras: its states and its models still count only for their own year."""
    reg["styles"].append({"id": "two", "years": [1957, 2035], "states": {"1957": ["a57"], "2035": ["a35"]}, "evidence": ["test"]})
    for i, ys in (("h57", [1957]), ("h35", [2035]), ("both", [1957, 2035])):
        reg["assets"].append({"id": i, "category": "dwelling", "source": "test", "years": ys, "style": "two"})
    sel.validate_registry(reg)
    assert sel.select(1957, "a57", "Cfa", reg).dwellings == ("both", "h57")
    assert sel.select(2035, "a35", "Cfa", reg).dwellings == ("both", "h35")
    for y, c in ((2035, "a57"), (1957, "a35"), (1836, "a57")):
        q = sel.select(y, c, "Cfa", reg)
        assert (q.dwellings, q.style, q.match) == ((), "", "") and q.reason


def test_nature_follows_the_climate_not_the_year():
    dry = {y: sel.select(y, MOPTI[y], "BSh").nature for y in MOPTI}
    assert len(set(dry.values())) == 1 and set(dry[1836]) == {"steppe_grass_a", "steppe_grass_b", "umbrella_tree_a", "umbrella_tree_b"}
    humid = sel.select(2035, "x", "Cfb").nature
    assert humid and not set(humid) & set(dry[1836])
    for k in ("BWh", "Af", "ET"):  # no approved model: nothing, not the nearest one
        assert sel.select(1836, "x", k).nature == ()


# ----------------------------------------------------------------------------- regions
def test_regions_lie_in_their_states_in_every_year(reg):
    maps = {y: dw.YearStates(y) for y in reg["eras"]}
    zones = {z["id"]: z for z in json.loads((ROOT / "tools/m5d_preview/nature_zones.json").read_text(encoding="utf-8"))["zones"]}
    regions = dw.load_regions()["regions"]
    assert len(regions) == 3
    for r in regions:
        for y in reg["eras"]:
            c = dw._state_cells(r, y, maps[y])
            assert c == {"centre": r["states"][str(y)], "window": [r["states"][str(y)]]}, (r["id"], y, c)
            assert sel.state_uid(y, r["states"][str(y)], reg) == maps[y].region_uid[r["states"][str(y)]]
        z = zones[r["climate_from"].split("zone ")[1].split()[0]]
        assert (r["koppen"], r["climate_confidence"]) == (z["koppen"], z["climate_confidence"])
        assert len(r["tiles_sha256"]) == 9 and r["placement_seed"] == dm.placement_seed(r)
        assert r["blocked_assets"]


def test_scene_years_and_missing_files(reg):
    got = {r["id"]: dw.scene_years(r, reg) for r in dw.load_regions()["regions"]}
    assert got["gyeongsang_tongyeong"][0] == [1836] and set(got["gyeongsang_tongyeong"][1]) == {"1957", "2035"}
    assert got["inner_niger_delta"] == ([1836, 1957, 2035], {}) == got["banks_peninsula_coast"]
    need = {r["id"]: {n["id"] for n in dw.needed_files(r, reg)} for r in dw.load_regions()["regions"]}
    assert {"dwelling_korea_south_coast_1957", "dwelling_korea_south_coast_2035", "crop_rice_season"} <= need["gyeongsang_tongyeong"]
    assert need["inner_niger_delta"] == {"dwelling_inner_niger_delta"}


def test_natural_region_config_cannot_hold_houses_or_fields(tmp_path):
    cfg = dw.load_regions()
    r = next(q for q in cfg["regions"] if q["kind"] == "natural")
    for key, val in (("mix", {"dwelling": {"house_tile": 1.0}}), ("main_road", [["N", 1]]), ("field_target_ha", 3.0)):
        bad = copy.deepcopy(cfg)
        next(q for q in bad["regions"] if q["id"] == r["id"])[key] = val
        p = tmp_path / "r.json"
        p.write_text(json.dumps(bad), encoding="utf-8")
        with pytest.raises(ValueError, match="natural region"):
            dw.load_regions(p)


def test_settlement_refuses_a_model_of_another_style(tmp_path):
    r = copy.deepcopy(dw.load_regions()["regions"][0])
    r["mix"]["dwelling"]["house_modern"] = 0.1
    with pytest.raises(ValueError, match="house_modern"):
        dw._settlement(r, 1836, sel.select(1836, GYEONGSANG[1836], "Cfa"), tmp_path, tmp_path, tmp_path)
    r = copy.deepcopy(dw.load_regions()["regions"][0])
    with pytest.raises(ValueError, match="not approved"):  # the approved houses in 1957
        dw._settlement(r, 1957, sel.select(1957, GYEONGSANG[1957], "Cfa"), tmp_path, tmp_path, tmp_path)


# ----------------------------------------------------------------------------- the check before a scene is shown
def _raw(kind="natural", years=MOPTI, koppen="BSh", **kw):
    raw = {"state": years[1836], "region_kind": kind, "koppen": koppen, "states_by_year": {str(y): c for y, c in years.items()},
           "region_uid_by_year": {str(y): sel.state_uid(y, c) for y, c in years.items()},
           "houses": [], "roads": [], "fields": [], "facilities": [], "nature": [{"e": "t"}], "nature_models": {"t": "umbrella_tree_a"}}
    return dict(raw, **kw)


def test_scene_check():
    for y, c in MOPTI.items():
        assert sel.scene_problems(_raw(), y, c) == []
    assert sel.scene_problems(_raw(), 1957, MOPTI[2035])
    assert sel.scene_problems(_raw(), 1836, GYEONGSANG[1836])
    house = [{"model": "house_tile"}]
    assert any("house_tile" in p for p in sel.scene_problems(_raw(houses=house), 1836, MOPTI[1836]))
    for k in ("roads", "fields", "facilities"):
        assert sel.scene_problems(_raw(**{k: [{}]}), 1836, MOPTI[1836]), k
    assert any("기후" in p for p in sel.scene_problems(_raw(nature_models={"t": "grass_sward_a"}), 1836, MOPTI[1836]))
    town = _raw("settlement", GYEONGSANG, "Cfa", houses=house, nature=[], roads=[{}], fields=[{}])
    assert sel.scene_problems(town, 1836, GYEONGSANG[1836]) == []
    assert any("house_tile" in p for p in sel.scene_problems(town, 1957, GYEONGSANG[1957]))
    assert sel.scene_problems(dict(town, houses=[]), 1836, GYEONGSANG[1836])
    assert any("시설" in p for p in sel.scene_problems(dict(town, facilities=[{"model": "castle"}]), 1836, GYEONGSANG[1836]))


def test_a_scene_without_years_is_only_ever_one_of_the_three_pilots():
    """R2 P1: a missing or null states_by_year must not skip the state / year / model checks."""
    cfg = {s["id"]: s["state"] for s in dm.load_states()["states"]}
    assert {i: s for i, (s, _u) in sel.PILOTS.items()} == cfg
    uid = dm.StateMap().region_uid
    house = [{"model": "house_tile"}]
    for sid, (state, u) in sel.PILOTS.items():
        assert u == uid[state]
        pilot = {"id": sid, "state": state, "region_uid": u, "houses": house}
        assert sel.scene_problems(pilot, 1836, state) == []
        others = [s for s, _ in sel.PILOTS.values() if s != state]
        for y, c in [(1957, state), (2035, state), (1836, MOPTI[1836]), *((1836, o) for o in others)]:
            assert sel.scene_problems(pilot, y, c), (sid, y, c)
        for broken in ({"id": "copy"}, {"id": None}, {"state": others[0]}, {"region_uid": 1}, {"region_uid": None},
                       {"states_by_year": None}, {"states_by_year": {}}, {"states_by_year": []}):
            bad = dict(pilot, **broken)
            assert sel.scene_problems(bad, 1836, bad["state"]), (sid, broken)
    # the overseas scene of the review (Djenne with a Korean tiled house), and every region, clean or not
    for years, koppen in ((MOPTI, "BSh"), (GYEONGSANG, "Cfa")):
        for y, c in years.items():
            for houses in (house, []):
                raw = _raw(years=years, koppen=koppen, houses=houses, id="inner_niger_delta", region_uid=sel.state_uid(y, c), state=c)
                gone = {k: v for k, v in raw.items() if k != "states_by_year"}
                for bad in (gone, dict(raw, states_by_year=None), dict(raw, states_by_year={}), dict(raw, states_by_year="x")):
                    assert any("states_by_year" in p for p in sel.scene_problems(bad, y, c)), (y, c)
    # a pilot's id on an overseas scene does not help either
    fake = {k: v for k, v in _raw(id="jeolla_beopseongpo", region_uid=961868411, houses=house).items() if k != "states_by_year"}
    assert sel.scene_problems(fake, 1836, MOPTI[1836]) and sel.scene_problems(fake, 1836, JEOLLA)


ABSENT = object()
PILOT_FORGERIES = {  # R3 P1: what someone may add to a reviewed pilot, as (states_by_year, region_uid_by_year)
    "djenne uid": (ABSENT, {"1836": 961868411}), "uid {}": (ABSENT, {}), "uid null": (ABSENT, None),
    "years null": (None, ABSENT), "years {}": ({}, ABSENT), "years own": ("own", ABSENT), "own uid": (ABSENT, "own"),
    "null + null": (None, None), "null + {}": (None, {}), "{} + null": ({}, None), "{} + {}": ({}, {}),
    "null + djenne uid": (None, {"1836": 961868411}), "own + djenne uid": ("own", {"1836": 961868411}),
    "own + own": ("own", "own"), "djenne + djenne": ({"1836": "hist1836.AFR.MASSINA_DJENNE"}, {"1836": 961868411}),
}


def _forge(raw: dict, years, uids) -> dict:
    out = dict(raw)
    if years is not ABSENT:
        out["states_by_year"] = {"1836": raw["state"]} if years == "own" else years
    if uids is not ABSENT:
        out["region_uid_by_year"] = {"1836": raw["region_uid"]} if uids == "own" else uids
    return out


@pytest.mark.parametrize("name", PILOT_FORGERIES)
def test_a_pilot_with_any_per_year_field_is_refused(name):
    """A reviewed pilot has neither field. One of them, or both, whatever the value, is not that pilot any more."""
    for sid, (state, u) in sel.PILOTS.items():
        pilot = {"id": sid, "state": state, "region_uid": u, "koppen": "Cfa", "houses": [{"model": "house_tile"}]}
        assert sel.scene_problems(pilot, 1836, state) == []
        bad = _forge(pilot, *PILOT_FORGERIES[name])
        for y in (1836, 1957, 2035):
            for c in (state, MOPTI[1836], MOPTI[1957]):
                assert any("없어야 할 연도별 정보" in p for p in sel.scene_problems(bad, y, c)), (sid, y, c)


def test_a_world_scene_names_the_registered_uid_of_every_year():
    ok = _raw()
    good = ok["region_uid_by_year"]
    assert good == {str(y): u for y, u in UIDS["inner_niger_delta"].items()}
    old = {str(y): 961868411 for y in MOPTI}  # R1: the 1836 uid in every year
    for bad in (None, {}, [], old, {"1836": good["1836"]}, dict(good, **{"1957": None}), dict(good, **{"1957": "1391625810"}),
                dict(good, **{"1957": good["2035"], "2035": good["1957"]}), dict(good, **{"1900": 5})):
        for y, c in MOPTI.items():
            assert any("지역 번호" in p for p in sel.scene_problems(dict(ok, region_uid_by_year=bad), y, c)), (bad, y)
    assert sel.scene_problems({k: v for k, v in ok.items() if k != "region_uid_by_year"}, 1836, MOPTI[1836])


# ----------------------------------------------------------------------------- lookup and game window (synthetic data)
def _tri(col):
    p = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], np.float32)
    return {"pos": p, "nrm": np.tile(np.array([0, 0, 1], np.float32), (3, 1)), "col": np.tile(np.array(col, np.float32), (3, 1)),
            "idx": np.arange(3, dtype=np.uint32)}


@pytest.fixture()
def world(tmp_path, monkeypatch):
    """One natural world scene (Mopti, three years) + one 1836 pilot, with a tiny kit."""
    d, k = tmp_path / "scenes", tmp_path / "kit"
    d.mkdir()
    (k / "models").mkdir(parents=True)
    arrs = {f"{lod}_{q}": v for lod in ("near", "far") for q, v in _tri((0.1, 0.5, 0.1)).items()}
    np.savez(k / "models" / "umbrella_tree_a.npz", **arrs)
    h = hashlib.sha256()
    for lod in ("near", "far"):
        for q in ("pos", "nrm", "col", "idx"):
            h.update(np.ascontiguousarray(arrs[f"{lod}_{q}"]).tobytes())
    (k / "kit_manifest.json").write_text(json.dumps({"schema": "test", "models": {"umbrella_tree_a": {
        "kind": "tree", "footprint_r_m": 1.0, "height_m": 1.0, "arrays_sha256": h.hexdigest()}}}), encoding="utf-8")
    n = 11
    pilot = "jeolla_beopseongpo"
    for sid in ("mopti", pilot):
        np.savez(d / f"{sid}_terrain.npz", heights=np.zeros((n, n), np.float32), water=np.zeros((n, n), bool),
                 stream=np.zeros((n, n), bool), step_m=np.float32(4.0))
    base = {"schema": "ets.m5d.detail_scene/1", "region_uid": 1, "name": "시험", "window_m": 40.0, "anchor": [20, 20]}
    tree = [{"e": "t", "x": 20.0, "y": 20.0, "z": 0.0, "s": 1.0, "yaw": 0.0}]
    m = dict(_raw(nature=tree), **base, id="mopti", terrain={"file": "mopti_terrain.npz", "step_m": 4.0}, ground_base=[170, 146, 98, 225])
    j = dict(_raw(nature=tree), **base, id=pilot, terrain={"file": f"{pilot}_terrain.npz", "step_m": 4.0})
    j.pop("states_by_year"), j.pop("region_uid_by_year"), j.pop("region_kind")
    j["state"], j["region_uid"] = sel.PILOTS[pilot]
    for sid, raw in (("mopti", m), (pilot, j)):
        (d / f"{sid}.json").write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    (d / "summary.json").write_text(json.dumps({"states": {pilot: {"state": JEOLLA}}}), encoding="utf-8")
    (d / "summary_world.json").write_text(json.dumps({"regions": {
        "mopti": {"states_by_year": {str(y): c for y, c in MOPTI.items()}},
        "not_built": {"states_by_year": {"1957": "hist1957.X"}}}}), encoding="utf-8")
    monkeypatch.setenv("EARTHTOSPACE_DETAIL_SCENES", str(d))
    monkeypatch.setenv("EARTHTOSPACE_DETAIL_KIT", str(k))
    return d, k


def test_scene_lookup_by_year(world):
    from game.renderer.detail_map import scene_ids_for

    d, _ = world
    pilot = {JEOLLA: "jeolla_beopseongpo"}
    assert scene_ids_for(1836) == {**pilot, MOPTI[1836]: "mopti"}
    assert scene_ids_for(1957) == {MOPTI[1957]: "mopti"} and scene_ids_for(2035) == {MOPTI[2035]: "mopti"}
    assert scene_ids_for(1900) == {}
    for text in ("{", "[]", '{"regions": []}', '{"regions": {"mopti": {}}}'):
        (d / "summary_world.json").write_text(text, encoding="utf-8")
        assert scene_ids_for(1836) == pilot and scene_ids_for(1957) == {}
    (d / "summary_world.json").unlink()
    assert scene_ids_for(1836) == pilot
    # the old summary offers nothing but the pilots, each for its own state
    for sid, code in (("mopti", MOPTI[1836]), ("mopti", JEOLLA), ("jeolla_beopseongpo", "hist1836.JOS_GANGWON")):
        (d / "summary.json").write_text(json.dumps({"states": {sid: {"state": code}}}), encoding="utf-8")
        assert scene_ids_for(1836) == {}


def test_load_scene_for_refuses_another_year_state_or_model(world):
    from game.renderer.detail_map.scene import SceneUnavailable, load_scene_for

    d, k = world
    for y, c in MOPTI.items():  # R2 P1: the scene handed to the view is this year's state, inside and out
        s = load_scene_for(d, k, "mopti", y, c)
        want = (c, UIDS["inner_niger_delta"][y])
        assert (s.state, s.region_uid) == want == (s.raw["state"], s.raw["region_uid"]) and s.counts()["nature"] == 1
    s = load_scene_for(d, k, "jeolla_beopseongpo", 1836, JEOLLA)
    assert (s.state, s.region_uid) == sel.PILOTS["jeolla_beopseongpo"] and s.counts()["houses"] == 0
    for sid, y, c in (("mopti", 2035, MOPTI[1957]), ("jeolla_beopseongpo", 1957, JEOLLA), ("absent", 1836, "x")):
        with pytest.raises(SceneUnavailable):
            load_scene_for(d, k, sid, y, c)
    p = d / "mopti.json"
    raw = json.loads(p.read_text(encoding="utf-8"))
    p.write_text(json.dumps(dict(raw, houses=[{"model": "house_tile"}])), encoding="utf-8")
    with pytest.raises(SceneUnavailable, match="house_tile"):
        load_scene_for(d, k, "mopti", 1836, MOPTI[1836])
    for bad, word in ((dict(raw, states_by_year=None), "states_by_year"), (dict(raw, id="other"), "이름"),
                      ({q: v for q, v in raw.items() if q != "states_by_year"}, "states_by_year"),
                      ({q: v for q, v in raw.items() if q != "region_uid_by_year"}, "다시 만드세요")):
        p.write_text(json.dumps(bad), encoding="utf-8")
        for y, c in MOPTI.items():
            with pytest.raises(SceneUnavailable, match=word):
                load_scene_for(d, k, "mopti", y, c)
    p.write_text(json.dumps(dict(raw, nature=[{}])), encoding="utf-8")
    with pytest.raises(SceneUnavailable, match="확인할 수 없습니다"):
        load_scene_for(d, k, "mopti", 1836, MOPTI[1836])


def test_a_refused_scene_is_refused_before_terrain_or_models_are_read(world, monkeypatch):
    from game.renderer.detail_map import scene as sc

    d, k = world
    pilot, mopti = (json.loads((d / f"{n}.json").read_text(encoding="utf-8")) for n in ("jeolla_beopseongpo", "mopti"))
    before = dict(sc.COUNTERS)

    def no_read(*a, **kw):
        raise AssertionError("terrain or model data was read")

    monkeypatch.setattr(sc.np, "load", no_read)
    monkeypatch.setattr(sc, "load_kit_models", no_read)
    for name, forged in PILOT_FORGERIES.items():
        (d / "jeolla_beopseongpo.json").write_text(json.dumps(_forge(pilot, *forged)), encoding="utf-8")
        with pytest.raises(sc.SceneUnavailable, match="없어야 할 연도별 정보"):
            sc.load_scene_for(d, k, "jeolla_beopseongpo", 1836, JEOLLA)
    for key in sel.YEAR_FIELDS:  # a world scene needs both, complete and right
        for v in (ABSENT, None, {}, [], {"1836": None}):
            bad = {q: x for q, x in mopti.items() if q != key} | ({} if v is ABSENT else {key: v})
            (d / "mopti.json").write_text(json.dumps(bad), encoding="utf-8")
            for y, c in MOPTI.items():
                with pytest.raises(sc.SceneUnavailable):
                    sc.load_scene_for(d, k, "mopti", y, c)
    assert sc.COUNTERS == before
    # the check is what stops them: a good record does go on to read the data
    (d / "mopti.json").write_text(json.dumps(mopti), encoding="utf-8")
    with pytest.raises(AssertionError, match="was read"):
        sc.load_scene_for(d, k, "mopti", 1957, MOPTI[1957])


def test_the_checked_record_is_the_one_that_is_shown(world, monkeypatch):
    """The scene file is read once: a file changed after the check cannot bring another state or uid in."""
    from game.renderer.detail_map import scene as sc

    d, k = world
    p = d / "mopti.json"
    good = sel.scene_problems

    def check_then_swap(raw, year, state):
        out = good(raw, year, state)
        p.write_text(json.dumps(dict(raw, region_uid_by_year={"1836": 1}, name="바뀐 파일")), encoding="utf-8")
        return out

    monkeypatch.setattr(sel, "scene_problems", check_then_swap)
    s = sc.load_scene_for(d, k, "mopti", 1957, MOPTI[1957])
    assert (s.state, s.region_uid, s.name) == (MOPTI[1957], 1391625810, "시험")


def test_ground_base_only_changes_scenes_that_name_it(world):
    from game.renderer.detail_map.scene import ground_overlay

    raw = {"roads": [], "fields": [], "facilities": []}
    z = np.zeros((11, 11), bool)
    plain = ground_overlay(raw, z, z, 40.0, 64)
    dry = ground_overlay(dict(raw, ground_base=[170, 146, 98, 225]), z, z, 40.0, 64)
    a, b = (np.asarray(x if not isinstance(x, tuple) else x[0]) for x in (plain, dry))
    assert a.shape == b.shape and a[..., 3].max() == 0 and (b[32, 32] == (170, 146, 98, 225)).all()


def test_window_2035_button_follows_the_panel_and_changes_nothing(world, monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from game.ui.main_window import MainWindow

    monkeypatch.delenv("EARTHTOSPACE_DETAIL_MAP", raising=False)
    w = MainWindow(str(S2035), player_country_id=0, start_worker=False)
    try:
        w.resize(1460, 900)
        w.show()
        app.processEvents()
        w._btn_layer_globe.click()
        app.processEvents()
        h0 = w.worker._core.state.compute_state_hash()
        sb = w.state_bindings
        uid = dw.YearStates(2035).region_uid

        def show(code):
            assert sb.by_uid(uid[code]).code == code
            w.region_inspector.show_map_detail(SimpleNamespace(region_uid=uid[code], kind="state", title="t", lines=("l",)))
            w._refresh_detail_button()
            return w._selected_detail_code(), not w._btn_detail_map.isHidden()

        assert show(MOPTI[2035]) == (MOPTI[2035], False)  # switch OFF
        assert not w.enter_detail_map(MOPTI[2035])
        monkeypatch.setenv("EARTHTOSPACE_DETAIL_MAP", "1")
        assert show(MOPTI[2035]) == (MOPTI[2035], True)
        assert w.enter_detail_map()  # the page's scene is the selected 2035 state, not the 1836 one
        s = w._detail_view.scene
        assert (s.state, s.region_uid) == (MOPTI[2035], w.region_inspector.readonly_state_uid) == (MOPTI[2035], 2019800761)
        w.exit_detail_map()
        assert show(GYEONGSANG[2035]) == (GYEONGSANG[2035], False)  # no approved 2035 house: no scene
        for code in (GYEONGSANG[2035], GYEONGSANG[1836], "hist1836.JOS_JEOLLA", MOPTI[1836], ""):
            assert w.detail_map_scene_for(code) == ""
        assert not w.enter_detail_map("hist1836.JOS_JEOLLA") and w._detail_view is None
        w.region_inspector.show_map_detail(SimpleNamespace(region_uid=uid[MOPTI[2035]], kind="water", title="t", lines=()))
        w._refresh_detail_button()
        assert w._selected_detail_code() == "" and w._btn_detail_map.isHidden()
        assert w.worker._core.state.compute_state_hash() == h0
    finally:
        w.close()


# ----------------------------------------------------------------------------- the built scenes (local data)
need_world = pytest.mark.skipif(not (LOCAL / "summary_world.json").is_file(), reason="local world scenes not built")


@need_world
def test_local_world_scenes_are_clean_and_allowed(reg):
    s = json.loads((LOCAL / "summary_world.json").read_text(encoding="utf-8"))
    assert set(s["regions"]) == {r["id"] for r in dw.load_regions()["regions"]}
    for sid, v in s["regions"].items():
        assert sum(v["validation"].values()) == 0, (sid, v["validation"])
        raw = json.loads((LOCAL / f"{sid}.json").read_text(encoding="utf-8"))
        assert raw["states_by_year"] == v["states_by_year"]
        assert raw["region_uid_by_year"] == v["region_uid_by_year"] == {str(y): u for y, u in UIDS[sid].items()}
        for y in reg["eras"]:
            code = v["states_by_year"].get(str(y))
            if code:
                assert sel.scene_problems(raw, y, code) == [], (sid, y)
        if v["kind"] == "natural":
            assert not any(raw[k] for k in dw.NATURAL_KEYS) and raw["nature"] and len(v["states_by_year"]) == 3
        else:
            assert list(v["states_by_year"]) == ["1836"] and raw["houses"] and raw["fields"]
            assert {h["model"] for h in raw["houses"]} <= HOUSES
            doors = {q["id"] for q in raw["roads"]}
            assert all(f"door_{h['id']}" in doors for h in raw["houses"])
            assert all("road_join" in h and h["door_path_m"] <= 7.0 for h in raw["houses"])
            assert all(f["road"] in doors and f["tier"] in (1, 2, 3) and f["type"] in ("paddy", "dry") for f in raw["fields"])
            assert dm.road_graph(raw["roads"])["disconnected"] == [] and not raw["facilities"]
            assert raw["crop_layer"]["status"] == "not_placed" and any("작물" in x for x in raw["regional_assets"]["not_placed"])
            assert "근사" in raw["regional_assets"]["houses"] and raw["grading"]["sites"]


@need_world
@pytest.mark.skipif(not (dm.DEFAULT_KIT / "kit_manifest.json").is_file(), reason="model kit not built")
def test_local_scenes_open_as_the_year_they_are_opened_in():
    from game.renderer.detail_map.scene import load_scene_for

    for sid, years in UIDS.items():
        raw = json.loads((LOCAL / f"{sid}.json").read_text(encoding="utf-8"))
        for y, u in years.items():
            s = load_scene_for(LOCAL, dm.DEFAULT_KIT, sid, y, raw["states_by_year"][str(y)])
            assert (s.id, s.state, s.region_uid) == (sid, raw["states_by_year"][str(y)], u)
    for sid, (state, u) in sel.PILOTS.items():
        s = load_scene_for(LOCAL, dm.DEFAULT_KIT, sid, 1836, state)
        assert (s.id, s.state, s.region_uid) == (sid, state, u) and s.counts()["houses"]


@need_world
def test_local_pilots_use_only_registered_models():
    s = json.loads((LOCAL / "summary.json").read_text(encoding="utf-8"))
    for sid in s["states"]:
        raw = json.loads((LOCAL / f"{sid}.json").read_text(encoding="utf-8"))
        q = sel.select(1836, raw["state"], raw["koppen"])
        assert {h["model"] for h in raw["houses"]} <= set(q.dwellings), sid
        assert {raw["nature_models"][n["e"]] for n in raw["nature"]} <= set(q.nature), sid


need_dem = pytest.mark.skipif(not (dm.DEFAULT_KIT / "kit_manifest.json").is_file() or not (ROOT / "local_data" / "m5d_dem").is_dir(),
                              reason="local DEM cache / model kit not built")


@need_dem
@need_world
def test_natural_rebuild_is_identical_and_leaves_the_pilots_alone(tmp_path):
    out = tmp_path / "out"
    s = dw.build(ROOT / "local_data" / "m5d_dem", dm.DEFAULT_KIT, out, only=["inner_niger_delta"])
    v = s["regions"]["inner_niger_delta"]
    old = json.loads((LOCAL / "summary_world.json").read_text(encoding="utf-8"))["regions"]["inner_niger_delta"]
    assert v["layout_sha256"] == old["layout_sha256"] and v["plan_sha256"] == old["plan_sha256"]
    assert sorted(p.name for p in out.iterdir()) == ["inner_niger_delta.json", "inner_niger_delta_terrain.npz", "summary_world.json"]
