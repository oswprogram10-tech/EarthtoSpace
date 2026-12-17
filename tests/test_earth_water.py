"""Verify the exact Earth payload, supersession scope and historical water rules."""
import csv
import hashlib
import json
from pathlib import Path

import numpy as np

from game.geo.holds_overlay import coords_sha256
from tools.check_public_maps import read_allow

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs/sb05"
K = ROOT / "assets/maps/history"
W = K / "world_1836"


def read(path):
    return json.loads(path.read_bytes())


def rows(path):
    with path.open(encoding="utf8", newline="") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_replacement_register_applies_to_this_grid_only():
    proof = read(DOC / "earth-proof.json")
    register = DOC / "public_map_blockers.tsv"
    assert digest(register) == proof["ledger_sha256"]
    assert digest(K / "ALLOWLIST.sha256") == proof["allowlist_sha256"]
    assert digest(K / "ATTRIBUTION.md") == proof["credits_sha256"]
    assert read_allow(K) == proof["assets"]
    entries = rows(register)
    assert len(entries) == 14
    assert sum(r["original_status"] in {"BLOCK", "UNKNOWN"} for r in entries) == 8
    for r in entries:
        assert r["status"] in {"COND", "SUPERSEDED"}
        assert r["allowlist_sha256"] == proof["allowlist_sha256"]
        if r["original_status"] != "COND":
            assert r["status"] == "SUPERSEDED"
        assert r["current_evidence"]
    assert proof["south"]["citation_ablation"]["changed_fields"] == {"basis": 3307}
    assert proof["south"]["matched_group_and_parent"] == 38180


def test_independent_earth_cells_and_1836_only_water():
    proof = read(DOC / "earth-proof.json")
    assert digest(DOC / "aral.tsv") == proof["aral_model_sha256"]
    data = rows(DOC / "aral.tsv")
    model = {(int(r["row"]), int(r["col"])): r for r in data}
    assert len(data) == len(model) == 1004
    grid = np.load(W / "world_1836_uid.npz")["uid"]
    geo = {r["uid"]: r for r in read(W / "world_1836_geo.json")["provinces"]}
    assert sum(r["kind"] == "land" for r in geo.values()) == 79988
    overlay = read(W / "holds_overlay_1836.json")
    approx = {(e["row"], e["col"]): e for e in overlay["redirects"] if e["kind"] == "aral_default"}
    expected = {k for k, q in model.items() if q["display"] == "water" and q["baseline"] == "hold"}
    assert len(expected) == 556 and set(approx) == expected
    assert coords_sha256(expected) == overlay["aral_water_default_sha256"]
    assert {(491, 2733), (494, 2727), (499, 2723), (517, 2709), (518, 2709), (522, 2711)} <= expected
    assert len(overlay["aral_neutral_land"]) == 3
    assert sum(q["baseline"] == "water" for q in data) == 442
    for k, r in model.items():
        u = int(grid[k])
        assert geo[u]["parent_uid"] == int(r["parent"])
        assert (geo[u]["kind"] == "lake") == (r["baseline"] == "water")
        if k in approx:
            assert approx[k]["layer_uid"] == u
            target = geo[approx[k]["target_uid"]]
            assert target["kind"] == "lake" and target["parent_uid"] == geo[u]["parent_uid"]
    for year in (1836, 1957, 2035):
        display = read(K / "display" / f"world_display_{year}.json")
        assert ({14680064, 14680065, 14680073} <= set(display["pieces"]["uids"])) == (year == 2035)
