"""R5: the extended sky against NAIF CSPICE on the official satellite kernels (18 moons + Triton).

``tests/data/sky/cspice_ext_reference.json`` was made by ``tools/sky_ext_cspice_reference.py`` (CSPICE through
spiceypy, outside the game's environment) from the official files, size- and MD5-checked, in a cloud session; the
files themselves are not in the repository. The first tests check that record and the comparison logic without any
kernel. The last one compares the adapter with it and runs only when the files are given:

    EARTHTOSPACE_SKY_KERNEL_DIR  = folder with the DE440 set (de440.bsp, pck00011.tpc, Moon PCK/FK)
    ETS_TEST_SKY_SATELLITE_DIR   = folder with mar099.bsp, jup365.bsp, sat441.bsp, ura184_part-3.bsp, nep098_part-1.bsp
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from game.sky import ext_manifest as M
from game.sky import source_catalog as SC
from game.sky.provider import ENV_KERNEL_DIR
from game.sky.timescale import RANGE_END_ET, RANGE_START_ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import sky_ext_cspice_compare as C  # noqa: E402

REF = json.loads((ROOT / "tests" / "data" / "sky" / "cspice_ext_reference.json").read_text(encoding="utf-8"))
CAT, MAN = SC.load(), M.load()
SATELLITES = {"phobos", "deimos", "io", "europa", "ganymede", "callisto", "mimas", "enceladus", "tethys", "dione",
              "rhea", "titan", "iapetus", "miranda", "ariel", "umbriel", "titania", "oberon", "triton"}
GAME_INSTANTS = {"start_1836_w0", "start_1957_w0", "start_2035_w0", "start_1836_last_week_by_2100_12_31"}


# ------------------------------------------------------------------------------------------ the recorded reference
def test_reference_covers_the_18_moons_and_triton_from_the_published_files():
    assert set(REF["bodies"]) == SATELLITES
    assert REF["cspice"].startswith("CSPICE_N00")
    for name, f in REF["files"].items():  # exactly the bytes NAIF publishes (size and MD5 of the manifest)
        src = MAN["files"][name]
        assert src["role"] == "source" and (f["bytes"], f["md5"]) == (src["bytes"], src["md5"]), name
        assert len(f["sha256"]) == 64
    assert {b: CAT["sources"][SC.body(CAT, b)["orbit"]["source"]]["title"] for b in SATELLITES} == \
        {b: r["file"] for b, r in REF["bodies"].items()}
    base = json.loads((ROOT / "assets" / "sky" / "kernel_manifest.json").read_text(encoding="utf-8"))
    pinned = {f["file"]: f["sha256"] for f in base["files"]}
    assert all(v["sha256"] == pinned[k] for k, v in REF["base"].items())


def test_not_run_is_separate_and_nothing_stands_in_for_absent_files():
    # Pluto/Charon (plu060) and Bennu were not among the files: they are listed, with no values made up for them
    assert REF["not_run"] == {"plu060.bsp": "file not present", "sb-101955-118_long.bsp": "file not present"}
    assert not {"pluto", "charon", "bennu", "ryugu", "apophis"} & set(REF["bodies"])


def test_reference_instants_are_the_game_instants_window_ends_and_every_segment_boundary():
    assert set(REF["game_instants"]) == GAME_INSTANTS
    for body, r in REF["bodies"].items():
        ets = r["ets"]
        assert ets == sorted(set(ets)) and min(ets) == RANGE_START_ET and max(ets) == RANGE_END_ET - 1.0, body
        assert set(REF["game_instants"].values()) <= set(ets)
        assert len(r["boundaries_in_window"]) == 1, body  # each pair has one split inside 1836..2101
        for e in r["boundaries_in_window"]:
            assert {e - 1.0, e, e + 1.0} <= set(ets)
        assert len(r["relative"]) == len(r["anchor"]) == len(r["icrf_to_body"]) == len(ets)


def test_solutions_named_in_the_catalogue_are_the_segment_names_in_the_files():
    names = {"mar099": "MAR099.01", "jup365": "JUP365.26", "sat441": "SAT441.24", "ura182": "URA182.21",
             "nep098": "NEP098"}
    for body, r in REF["bodies"].items():
        o = SC.body(CAT, body)["orbit"]
        assert {s["name"] for s in r["segments"]} == {names[o["solution"]["id"]]}, body
        assert {(s["center"], s["type"], s["frame"]) for s in r["segments"]} == {(o["center_naif_id"], 2, 1)}
        assert r["naif_id"] == SC.body(CAT, body)["naif_id"] and r["frame"] == f"IAU_{body.upper()}"


def test_the_file_s_own_barycentre_is_recorded_apart_from_the_de440_anchor():
    # mar099, jup365 and sat441 carry DE440's barycentre; ura184_part-3 and nep098_part-1 carry DE442's, which the game
    # does not use (DE440 anchor): the distance is information only
    own = {b: r["file_anchor_minus_de440_km"] for b, r in REF["bodies"].items()}
    assert {b for b, v in own.items() if v == 0.0} == SATELLITES - {"miranda", "ariel", "umbriel", "titania", "oberon",
                                                                     "triton"}
    assert 9000 < own["miranda"] < 9400 and 2200 < own["triton"] < 2400


# ------------------------------------------------------------------------------------------ the comparison logic
def fake_sky(shift_km: float = 0.0, drop: str | None = None):
    """Answers exactly what the reference says (plus ``shift_km`` on x), with no real file behind it."""
    rows = {b: {et: (np.array(rel), np.array(anc), np.array(m))
                for et, rel, anc, m in zip(r["ets"], r["relative"], r["anchor"], r["icrf_to_body"])}
            for b, r in REF["bodies"].items()}

    def body_state(body, et):
        rel, anc, m = rows[body][et]
        if body == drop:
            return SimpleNamespace(position_km=None, position_reason="file_missing", icrf_to_body=None,
                                   rotation_reason="")
        off = rel[:3] + [shift_km, 0.0, 0.0]
        return SimpleNamespace(offset_from_center_km=off, position_km=anc[:3] + off, velocity_km_s=anc[3:] + rel[3:],
                               position_reason="", icrf_to_body=m, rotation_reason="")
    return SimpleNamespace(bodies={b: SC.body(CAT, b) for b in REF["bodies"]}, body_state=body_state)


def test_compare_passes_the_reference_itself_and_catches_one_millimetre_or_a_missing_state():
    assert C.compare(fake_sky(), REF)["failures"] == []
    bad = C.compare(fake_sky(shift_km=1e-6), REF)["failures"]
    assert any(f.startswith("phobos: relative_position_ulps") for f in bad)
    missing = C.compare(fake_sky(drop="triton"), REF)["failures"]
    assert missing and all(f.startswith("triton at ET") and "file_missing" in f for f in missing)


# ------------------------------------------------------------------------------------------ the real files
KDIR, SDIR = os.environ.get(ENV_KERNEL_DIR), os.environ.get("ETS_TEST_SKY_SATELLITE_DIR")


@pytest.mark.skipif(not (KDIR and SDIR), reason="the official satellite kernels are not in the repository")
def test_adapter_equals_cspice_on_the_official_files():
    from game.sky.ext_provider import ExtendedSky
    from game.sky.provider import SkyProvider
    with ExtendedSky(SDIR, SkyProvider(KDIR)) as sky:
        assert {n: f.status for n, f in sky.files.items() if n in REF["files"]} == dict.fromkeys(REF["files"], "ok")
        res = C.compare(sky, REF)
    assert res["failures"] == []
    assert set(res["bodies"]) == SATELLITES and sum(r["instants"] for r in res["bodies"].values()) == 152
