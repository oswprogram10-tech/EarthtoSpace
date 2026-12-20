"""M5-D detail map R2/R3: placement identity is stable.

Codex (R1 review): the layout seed was hashed from the raw bytes of the config and catalog, so re-indenting a
file, or changing an unused lod.far, re-drew every layout. Now every random stream derives from the state's
fixed placement_seed (and the group / entry id); the raw file hashes are provenance only.

The build tests need the local DEM cache and model kit (tools/m5d_detail_map.py fetch, tools/m5d_detail_kit.py)
and are skipped without them. They build one coastal state (all three nature groups) a few times (~15 s each).
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from tools import m5d_detail_map as dm

ROOT = Path(__file__).resolve().parents[1]
DEM = ROOT / "local_data" / "m5d_dem"
KIT = ROOT / "local_data" / "m5d_detail_kit"
STATE = "jeolla_beopseongpo"
# plan (x, y, yaw, scale, model of every object; heights left out) of the R1 scene (head 5bd15e6), computed with
# dm.plan_sha. R2 re-seats heights on the drawn surface (layout_sha256 moves by those millimetres-centimetres) and,
# in this coastal window without a drawn stream, removes nothing: the whole plan is kept.
R1_PLAN = "ffd61da90d761807dfb54568257c8d6a183ebc3ea04a92ee7e07736be285cffd"
# R3 (Codex): the landing continued past its routed end (R1: 33 points) to the drawn water, and shore objects over
# the drawn water moved inland or went; everything else stayed the R1 plan (R3_PLAN).
R1_LANDING_POINTS = 33
R3_PLAN = "7e6d9bcf3c32d63eea99ceb11851a7c3de82b972e016ca75247f73ddb0a94a66"
# Placement R1 (P1, user request): fields are re-laid in rows on both sides of the roads and every door path runs on
# to its road's centre line, so the fields, the door paths and the nature kept clear of them move (P1_PLAN). The
# houses and every road but the door paths are exactly R3's (houses_roads_sha of the R3 scene, head a29b876).
R3_HOUSES_ROADS = "565e939c2d53ed0cd2317b478399534dba2377b048e8c25a013c454e136319d2"
P1_PLAN = "51d836fd872696fca04c13bcc50da2aac97ce82b7e0e6c1651b4a15881ce2cba"
# R2-QA (independent review + user: level the house sites): the door paths start at each model's real door, the house
# sites are levelled on the drawn grid, and fields are fitted to the drawn surface. Two houses of this window move a
# few metres along their road (h002: more than 1 m of cut / fill; h001: its graded band steeper than 14 degrees);
# every other house and every road but the door paths stay R3's (roads only: R3_ROADS), the fields re-fitted and
# the nature kept clear of them move (R2QA_PLAN).
R3_ROADS = "bbc1986bc83f009da953f2e2bd09e05c21125253c5208013b68be802c9f96f6e"
R2QA_PLAN = "d2d640b79984305edeb6634728313c0c76e4a967c56422b7951f3049605c4096"
R2QA_MOVED = {"h001": (504.731, 544.295), "h002": (504.731, 529.705)}  # their R3 / P1 places
# R3 facility grading (review): the straw houses' door paths start on the plinth front (local Z 2.94 / 2.665 instead
# of the eaves line), so only the door paths move (R3FG_PLAN); the houses, every other road, the fields and the
# nature are exactly R2-QA's (R2QA_NO_DOORS: plan_sha without the door paths, of the R2-QA scene at 30ed4a3).
R2QA_NO_DOORS = "e47c8fd3c5559eeb3ef18fb3d6a49de7f5c4f7ea24fe5ececb1c4640964c7a6d"
R3FG_PLAN = "f4309c19317e2bfbf2dac318ce08cbced2ae8306c0c5c465d7c3faf904c4ca87"

need_data = pytest.mark.skipif(not (DEM.is_dir() and any(DEM.glob("15_*.png")) and (KIT / "kit_manifest.json").is_file()),
                               reason="local DEM cache / model kit not built")


def houses_roads_sha(scene: dict) -> str:
    """Houses (id, model, x, y, yaw, scale) and every road except door paths (id, class, width, x/y points)."""
    import hashlib

    body = {"houses": [[h["id"], h["model"], h["x"], h["y"], h["yaw_deg"], h["scale"]] for h in scene["houses"]],
            "roads": [[r["id"], r["class"], r["width_m"], [p[:2] for p in r["points"]]]
                      for r in scene["roads"] if r["class"] != "door"]}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def plan_without_doors_sha(scene: dict) -> str:
    """dm.plan_sha's body without the door paths (and without the facilities)."""
    import hashlib

    def xy(pts):
        return [[p[0], p[1]] for p in pts]
    body = {"houses": [[h["id"], h["model"], h["role"], h["x"], h["y"], h["yaw_deg"], h["scale"], h["footprint"]]
                       for h in scene["houses"]],
            "roads": [[r["id"], r["class"], r["width_m"], xy(r["points"])] for r in scene["roads"] if r["class"] != "door"],
            "fields": [[f["id"], f["type"], f["polygon"]] for f in scene["fields"]],
            "nature": [[n["e"], n["x"], n["y"], n["s"], n["yaw"]] for n in scene["nature"]]}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def _cfg():
    return json.loads(dm.STATES_FILE.read_text(encoding="utf-8"))


def _cat():
    return json.loads(dm.CATALOG_FILE.read_text(encoding="utf-8"))


# ----------------------------------------------------------------------------- no data needed
def test_every_state_has_a_fixed_placement_seed():
    cfg = _cfg()
    seeds = [st["placement_seed"] for st in cfg["states"]]
    assert all(isinstance(s, int) and 0 <= s < 2 ** 64 for s in seeds) and len(set(seeds)) == len(seeds)
    for st in cfg["states"]:
        assert dm.placement_seed(st) == st["placement_seed"]
    # without a pinned value: from the state id and its tiles only, not from any file bytes
    st = dict(cfg["states"][0])
    del st["placement_seed"]
    assert dm.placement_seed(st) == dm.placement_seed(copy.deepcopy(st))
    st2 = dict(st, name="다른 이름", density_per_ha=9.9)
    assert dm.placement_seed(st2) == dm.placement_seed(st)


def test_semantic_hashes_ignore_formatting_notes_and_lod_far_but_see_rules():
    cat = _cat()
    base = dm.catalog_semantic_sha(cat)
    assert dm.catalog_semantic_sha(json.loads(json.dumps(cat, indent=4))) == base
    far = copy.deepcopy(cat)
    for e in far["entries"]:
        e["lod"]["far"] = "kit:rock_rounded"
        e["note"] = "changed note"
    assert dm.catalog_semantic_sha(far) == base
    eco = copy.deepcopy(cat)
    next(e for e in eco["entries"] if e["id"] == "grass_flowers_a")["density_per_ha"] = 1.0
    assert dm.catalog_semantic_sha(eco) != base
    lod0 = copy.deepcopy(cat)
    lod0["entries"][0]["lod"]["lod0"] = "kit:rock_rounded"
    assert dm.catalog_semantic_sha(lod0) != base  # the near model sets the keep-out radius
    cfg = _cfg()
    rules = {k: v for k, v in cfg.items() if k != "states"}
    assert dm.semantic_sha(json.loads(json.dumps(rules, indent=3))) == dm.semantic_sha(rules)


# ----------------------------------------------------------------------------- builds
def _build(tmp: Path, name: str, cfg: dict | None = None, cat: dict | None = None, indent=1) -> dict:
    d = tmp / name
    d.mkdir()
    sf, cf = d / "states.json", d / "catalog.json"
    sf.write_text(json.dumps(cfg or _cfg(), indent=indent, ensure_ascii=False), encoding="utf-8")
    cf.write_text(json.dumps(cat or _cat(), indent=indent, ensure_ascii=False), encoding="utf-8")
    dm.build(DEM, KIT, d / "out", only=[STATE], states_file=sf, catalog_file=cf)
    scene = json.loads((d / "out" / f"{STATE}.json").read_text(encoding="utf-8"))
    scene["_terrain_path"] = str(d / "out" / scene["terrain"]["file"])  # (test only, not in the file)
    return scene


@pytest.fixture(scope="module")
def base_scene(tmp_path_factory):
    if not (DEM.is_dir() and (KIT / "kit_manifest.json").is_file()):
        pytest.skip("local DEM cache / model kit not built")
    return _build(tmp_path_factory.mktemp("base"), "base")


def _by_entry(scene):
    out = {}
    for n in scene["nature"]:
        out.setdefault(n["e"], []).append((n["x"], n["y"], n["s"], n["yaw"]))
    return out


def roads_sha(scene: dict) -> str:
    import hashlib

    body = [[r["id"], r["class"], r["width_m"], [p[:2] for p in r["points"]]] for r in scene["roads"] if r["class"] != "door"]
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


@need_data
def test_base_build_relays_fields_and_keeps_the_r3_houses_and_roads(base_scene):
    assert base_scene["plan_sha256"] == dm.plan_sha(base_scene) == R3FG_PLAN not in (R2QA_PLAN, P1_PLAN, R3_PLAN, R1_PLAN)
    assert plan_without_doors_sha(base_scene) == R2QA_NO_DOORS  # R3 moved only the door paths
    assert roads_sha(base_scene) == R3_ROADS
    assert houses_roads_sha(base_scene) != R3_HOUSES_ROADS  # only the two graded-site moves below
    moved = {m["id"] for m in base_scene["grading"]["moved"]}
    assert moved == set(R2QA_MOVED) and not base_scene["grading"]["dropped"]
    for h in base_scene["houses"]:
        if h["id"] in R2QA_MOVED:
            x0, y0 = R2QA_MOVED[h["id"]]
            assert 0.5 < ((h["x"] - x0) ** 2 + (h["y"] - y0) ** 2) ** 0.5 <= 10.0  # a few metres along its road
    landing = next(r for r in base_scene["roads"] if r["id"] == "landing")
    assert len(landing["points"]) > R1_LANDING_POINTS  # still continued to the drawn water
    assert base_scene["nature_stats"]["moved_inland_off_drawn_water"] > 0
    assert all(f["road"] and f["tier"] for f in base_scene["fields"])
    assert sum(base_scene["validation"].values()) == 0


@need_data
def test_reindented_files_give_the_identical_layout(base_scene, tmp_path):
    s = _build(tmp_path, "reindent", indent=None)  # one-line JSON: every byte offset differs
    assert s["inputs"]["provenance"] != base_scene["inputs"]["provenance"]  # recorded as provenance
    assert s["inputs"]["catalog_semantic_sha256"] == base_scene["inputs"]["catalog_semantic_sha256"]
    assert s["layout_sha256"] == base_scene["layout_sha256"]
    assert (s["houses"], s["nature"]) == (base_scene["houses"], base_scene["nature"])


@need_data
def test_unused_lod_far_change_gives_the_identical_layout(base_scene, tmp_path):
    cat = _cat()
    for e in cat["entries"]:
        e["lod"]["far"] = "kit:rock_rounded"
    s = _build(tmp_path, "far", cat=cat)
    assert s["inputs"]["provenance"]["catalog_file_sha256"] != base_scene["inputs"]["provenance"]["catalog_file_sha256"]
    assert s["layout_sha256"] == base_scene["layout_sha256"]


@need_data
def test_intentional_ecology_change_moves_only_that_entry(base_scene, tmp_path):
    cat = _cat()
    next(e for e in cat["entries"] if e["id"] == "grass_flowers_a")["density_per_ha"] = 1.0  # last in land priority
    s = _build(tmp_path, "eco", cat=cat)
    assert s["layout_sha256"] != base_scene["layout_sha256"]
    assert (s["houses"], s["roads"], s["fields"]) == (base_scene["houses"], base_scene["roads"], base_scene["fields"])
    a, b = _by_entry(base_scene), _by_entry(s)
    changed = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
    assert changed == ["grass_flowers_a"]
    assert 0 < len(b["grass_flowers_a"]) < len(a["grass_flowers_a"])
    assert set(b["grass_flowers_a"]) <= set(a["grass_flowers_a"])  # fewer of the same draws, none moved
    assert sum(s["validation"].values()) == 0


@need_data
def test_intentional_terrain_rule_change_moves_that_entry_and_keeps_earlier_ones(base_scene, tmp_path):
    cat = _cat()
    ent = next(e for e in cat["entries"] if e["id"] == "fallen_trunk_1")
    ent["slope_max_deg"] = 6  # flat ground only
    s = _build(tmp_path, "slope", cat=cat)
    assert (s["houses"], s["roads"], s["fields"]) == (base_scene["houses"], base_scene["roads"], base_scene["fields"])
    a, b = _by_entry(base_scene), _by_entry(s)
    prio = {e["id"]: (e["group"], e["priority"]) for e in cat["entries"]}
    earlier = [k for k in a if prio[k][0] != "land" or prio[k][1] < ent["priority"]]
    assert earlier and all(a[k] == b.get(k) for k in earlier)  # sea, stream and earlier land entries untouched
    assert len(b.get("fallen_trunk_1", [])) < len(a["fallen_trunk_1"])
    assert sum(s["validation"].values()) == 0
