"""S32 runtime R1 on the official files: the explore page's moons equal the S32 adapter exactly and NAIF CSPICE to
rounding, at the four game dates (1836 start, 1957 start, 2035 start, last week by 2100-12-31).

Skipped where the files are not given (they are never in git):
    EARTHTOSPACE_SKY_KERNEL_DIR  = folder with the DE440 set
    ETS_TEST_SKY_SATELLITE_DIR   = folder with mar099.bsp, jup365.bsp, sat441.bsp, ura184_part-3.bsp, nep098_part-1.bsp
The CSPICE values are tests/data/sky/cspice_ext_reference.json (R5, tools/sky_ext_cspice_reference.py).
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import numpy as np
import pytest

from game.engine1.adapters import dated_sky as D
from game.engine1.nav import BODY, View
from game.engine1.session import ExploreSession
from game.sky.contract import engine_body_to_world, engine_world_m
from game.sky.provider import ENV_KERNEL_DIR

ROOT = Path(__file__).resolve().parents[1]
KDIR, SDIR = os.environ.get(ENV_KERNEL_DIR, ""), os.environ.get("ETS_TEST_SKY_SATELLITE_DIR", "")
pytestmark = pytest.mark.skipif(not (KDIR and SDIR), reason="the official kernels are not in the repository: the "
                                "satellites on real files are NOT checked here")
REF = json.loads((ROOT / "tests/data/sky/cspice_ext_reference.json").read_text(encoding="utf-8"))
GAME = {i["label"]: i for i in json.loads((ROOT / "tests/data/sky/horizons_vectors.json").read_text(encoding="utf-8"))
        ["instants"] if i["label"] in REF["game_instants"]}
ULPS = 8.0  # the CSPICE sum, then the scene's axis turn and km -> m: a few last places of the largest component


@pytest.fixture(scope="module")
def src():
    s = D.load_source(KDIR, satellites=True, satellite_dir=SDIR)
    yield s
    D.release_source(s)


def at(src, label) -> ExploreSession:
    g = GAME[label]
    ses = ExploreSession(week=g["week"], source=src, start_year=g["start_year"])
    assert ses.dated and ses.scene.sky(ses.t_s).snap.et_tdb_s == REF["game_instants"][label]
    return ses


def test_switched_on_it_opens_the_five_files_and_nothing_of_other_bodies(src):
    assert src.provider is not None and src.satellites.state == D.SAT_OPEN
    assert {n: f.status for n, f in src.satellites.sky.files.items()} == {**dict.fromkeys(D.SATELLITE_FILES, "ok"),
                                                                          "pck00011.tpc": "ok"}
    assert set(src.satellites.sky.bodies) == set(D.SATELLITES)


@pytest.mark.parametrize("label", sorted(REF["game_instants"]))
def test_scene_equals_the_adapter_exactly_and_cspice_to_rounding(src, label):
    ses = at(src, label)
    et = REF["game_instants"][label]
    assert len(ses.drawn_moons()) == 19 and len(ses.unsupported()) == 13
    for k in D.SATELLITES:
        st = src.satellites.sky.body_state(k, et)
        p, r = ses.scene.position(k, ses.t_s), ses.scene.body_rotation(k, ses.t_s)
        assert np.array_equal(p, engine_world_m(st.position_km)) and np.array_equal(r, engine_body_to_world(st.icrf_to_body))
        ref = REF["bodies"][k]
        i = ref["ets"].index(et)
        km = np.array(ref["anchor"][i][:3]) + np.array(ref["relative"][i][:3])
        want = engine_world_m(km)
        assert np.max(np.abs(p - want)) <= ULPS * np.spacing(np.max(np.abs(want))), (k, p - want)
        want_r = engine_body_to_world(np.array(ref["icrf_to_body"][i]))
        assert np.max(np.abs(r - want_r)) <= 1e-9, k  # CSPICE agrees to 1.8e-10 (R5), in the scene's axes too
        # offset from the drawn planet (system barycentre): the satellite file's relative part, in metres
        rel = engine_world_m(np.array(ref["relative"][i][:3]))
        off = p - ses.scene.position(st.parent_id, ses.t_s)
        assert np.max(np.abs(off - rel)) <= ULPS * np.spacing(np.max(np.abs(want))), k


@pytest.mark.parametrize("label", sorted(REF["game_instants"]))
def test_labels_name_the_real_sources_and_dates(src, label):
    ses = at(src, label)
    inst = ses.scene.sky(ses.t_s)
    words = {k: inst.ext[k].position_evidence for k in D.SATELLITES}
    if label == "start_1957_w0":
        assert set(words.values()) == {"fitted_unsplit"}
    if label in ("start_2035_w0", "start_1836_last_week_by_2100_12_31"):
        assert set(words.values()) == {"predicted"}
    if label == "start_1836_w0":  # files fitted from later data: before their fitted span they are predictions too
        assert {k for k, v in words.items() if v == "predicted"} == {"phobos", "deimos", "miranda", "ariel", "umbriel",
                                                                     "triton"}
    for k in D.SATELLITES:
        lines = D.moon_lines(inst, k)
        assert lines[0].startswith("위치 출처: ") and D.EVIDENCE_KO[words[k]] in lines[0]
        assert ("DE442" in " ".join(lines)) == (k in ("miranda", "ariel", "umbriel", "titania", "oberon", "triton"))


def test_titan_local_solar_time_and_paths(src):
    ses = at(src, "start_2035_w0")
    for v in (View(BODY, "saturn"), View(BODY, "titan")):
        assert ses.nav.open(v, 0.0, ses.t_s)
        ses.nav.finish(ses.t_s)
    facts = ses.facts()
    assert facts[0].startswith("자전 15.945일") and "현지 태양시" in facts[2]
    ses.nav.back(0.0, ses.t_s)
    ses.nav.finish(ses.t_s)
    fr = ses.frame(0.0, 800, 500)
    assert len(fr.guide_lines) == 7 and {m.view.focus for m in fr.markers} == {"mimas", "enceladus", "tethys", "dione",
                                                                               "rhea", "titan", "iapetus"}
    path = ses.scene.guide_orbit("titan", ses.t_s)
    here = ses.scene.position("titan", ses.t_s) - ses.scene.position("saturn", ses.t_s)
    assert any(np.array_equal(p, here) for p in path)
    radius = np.linalg.norm(path, axis=1)
    assert 1.18e9 < radius.min() and radius.max() < 1.27e9  # Titan's real distance from Saturn, metres


def test_missing_and_same_size_damaged_files_hide_only_their_moons(tmp_path):
    for n in D.SATELLITE_FILES:
        if n != "nep098_part-1.bsp":
            (tmp_path / n).symlink_to(Path(SDIR, n).resolve())
    bad = tmp_path / "ura184_part-3.bsp"
    bad.unlink()
    shutil.copyfile(Path(SDIR, "ura184_part-3.bsp"), bad)
    with bad.open("r+b") as f:  # same size, one byte changed in the middle
        f.seek(bad.stat().st_size // 2)
        b = f.read(1)
        f.seek(-1, 1)
        f.write(bytes([b[0] ^ 0xFF]))
    s = D.load_source(KDIR, satellites=True, satellite_dir=tmp_path)
    try:
        ses = ExploreSession(week=0, source=s, start_year=2035)
        assert s.satellites.sky.files["nep098_part-1.bsp"].status == "missing"
        assert s.satellites.sky.files["ura184_part-3.bsp"].status == "rejected"
        hidden = {"miranda", "ariel", "umbriel", "titania", "oberon", "triton"}
        assert {k for k in D.SATELLITES if not ses.scene.drawn(k, ses.t_s)} == hidden
        text = ses.sky_report()
        assert "  트리톤: 그리지 않음 · 위성 커널 파일 없음" in text
        assert "  아리엘: 그리지 않음 · 위성 커널 파일 검사 실패(손상되었거나 다른 파일)" in text
        assert len(ses.unsupported()) == 13 + 6
    finally:
        D.release_source(s)
    bad.unlink()  # released: the file can be removed (Windows too)
