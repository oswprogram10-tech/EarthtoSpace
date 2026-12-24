"""Extended sky (32 bodies outside DE440): reader, chain, dates, file checks and fallback.

The kernels here are SYNTHETIC files (tests/sky_ext_synth.py) whose numbers are JPL Horizons vectors
(tests/data/sky/horizons_ext_vectors.json), so that parent, frame, units and time are checked against official numbers
without any official file. The last tests use real files and skip without them:
EARTHTOSPACE_SKY_KERNEL_DIR (DE440 set) and ETS_TEST_SKY_EXT_DIR (short Horizons samples; test-only name).
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))

import sky_ext_check  # noqa: E402
from sky_ext_synth import (cheb_segment, horizons_comment, line_segment, mda_segment, random_mda,  # noqa: E402
                           spk_bytes)

from game.sky import ext_manifest  # noqa: E402
from game.sky import source_catalog as SC  # noqa: E402
from game.sky.daf import DafError, SpkKernel  # noqa: E402
from game.sky.ext_provider import (REASONS, ExtendedSky, file_name, rotation_decided, rotation_evidence,  # noqa: E402
                                   rotation_model, size_of, tdb_day)
from game.sky.naif_text import parse_text_kernel_checked  # noqa: E402
from game.sky.provider import ENV_KERNEL_DIR, SkyDataUnavailable, SkyRangeError  # noqa: E402
from game.sky.spk_ext import SpkFile, comment_area  # noqa: E402
from game.sky.timescale import instant_from_tdb_calendar  # noqa: E402

FIX = json.loads((ROOT / "tests" / "data" / "sky" / "horizons_ext_vectors.json").read_text(encoding="utf-8"))
CAT = SC.load()
MAN = ext_manifest.load()
BODIES = {b["body_id"]: b for b in CAT["bodies"]}
DAY = 86400.0
# Horizons takes these moons with their own newer system barycentre (ura184 = DE442, nep098), not with DE441's
OTHER_BARYCENTER = {7: (1.5e3, 8.0e3), 8: (4.0e2, 2.1e3)}


def et_of(jd: float) -> float:
    return (jd - 2451545.0) * DAY


def rows(body_id: str, which: str):
    return [(et_of(r[0]), np.array(r[1:4]), np.array(r[4:7])) for r in FIX["bodies"][body_id][which]["rows"]]


class StubSpk:
    """Sun and system barycentres straight from the Horizons fixture (only at its dates, +- half a day)."""

    def covers(self, target, center, lo, hi):
        return True

    def state(self, target, center, et):
        assert center == 0
        r = min(FIX["centers"][str(target)]["rows"], key=lambda r: abs(et_of(r[0]) - et))
        dt = et - et_of(r[0])
        return np.array(r[1:4]) + dt * np.array(r[4:7]), np.array(r[4:7])


def mda_line(target, et, pos, vel, half=43200.0, center=10, frame=1):
    rec = np.concatenate([[et], [half] * 3, np.stack([pos, vel], axis=1).ravel(), np.zeros(9), [2, 1, 1, 1]])
    return mda_segment(target, center, [rec], np.array([et + half]), et - half, dim=3, frame=frame)


def pck_text(cat: dict, key: str) -> str:
    lines = ["KPL/PCK", "\\begindata"]
    for b in cat["bodies"]:
        n, r = b["naif_id"], b["rotation"]
        if r["source"] == key and r["kind"] == "full_model":
            for part, field in (("POLE_RA", "pole_ra"), ("POLE_DEC", "pole_dec"), ("PM", "prime_meridian")):
                lines.append(f"BODY{n}_{part} = ( {' '.join(repr(float(v)) for v in r[field])} )")
        for z in b["size"]:
            if z["source"] == key or (key == "ryugu_v10" and z["source"] == "ryugu_coord_doc"):
                lines.append(f"BODY{n}_RADII = ( {' '.join(repr(float(v)) for v in z['km'])} )")
    return "\n".join([*lines, "\\begintext", ""])


def make_files(folder: Path) -> dict:
    """All external files, synthetic, and a catalogue copy whose sizes and hashes are those of the synthetic files."""
    cat, segs = copy.deepcopy(CAT), {}
    for b in cat["bodies"]:
        key, n = b["orbit"]["source"], b["naif_id"]
        for et, p, v in rows(b["body_id"], "wrt_center"):
            name = file_name(cat, b, key)
            segs.setdefault(name, []).append(
                mda_line(b["naif_id_extended"], et, p, v) if key == "horizons"
                else line_segment(n, b["orbit"]["center_naif_id"], et, p, v))
        if key == "horizons":
            text = horizons_comment(n - 2_000_000, b["orbit"]["solution"]["id"])
            (folder / file_name(cat, b, key)).write_bytes(spk_bytes(segs.pop(name), text))
    for key, s in cat["sources"].items():
        k = s.get("kernel")
        if not k:
            continue
        if s["title"] in segs:
            raw = spk_bytes(segs[s["title"]])
            k["md5"] = hashlib.md5(raw).hexdigest() if k["md5"] else None
        elif key in ("pck00011", "bennu_v17", "ryugu_v10"):
            raw = pck_text(cat, key).encode()
            if k.get("sha256"):
                k["sha256"] = hashlib.sha256(raw).hexdigest()
        else:
            continue
        k["bytes"] = len(raw)
        (folder / s["title"]).write_bytes(raw)
    return cat


def cat_bytes(cat: dict) -> bytes:
    """A synthetic catalogue as file bytes: the adapter reads bytes, hashes them and parses the same bytes."""
    return json.dumps(cat, ensure_ascii=False, indent=1).encode("utf-8")


def synced(cat: dict, man: dict | None = None) -> dict:
    """The shipped manifest with the synthetic files' sizes and MD5s (the catalogue copy carries the same ones), bound
    to the synthetic catalogue's bytes."""
    man = copy.deepcopy(MAN if man is None else man)
    man["catalogue"]["sha256"] = hashlib.sha256(cat_bytes(cat)).hexdigest()
    for f in man["files"].values():
        if f["role"] == "source":
            k = cat["sources"][f["catalogue_source"]]["kernel"]
            f.update(bytes=k["bytes"], md5=k["md5"])
    return man


def open_sky(folder: Path, cat: dict, man: dict | None = None, spk=None) -> ExtendedSky:
    return ExtendedSky(folder, SimpleNamespace(spk=spk or StubSpk(), kernel_dir=folder), cat_bytes(cat), synced(cat, man))


@pytest.fixture(scope="module")
def full(tmp_path_factory):
    folder = tmp_path_factory.mktemp("ext")
    cat = make_files(folder)
    with open_sky(folder, cat) as sky:  # released at the end of the module, before pytest removes the folder
        yield SimpleNamespace(dir=folder, cat=cat, sky=sky)


@pytest.fixture
def own(tmp_path):
    """A private set of files for tests that damage one."""
    return tmp_path, make_files(tmp_path)


# ---------------------------------------------------------------------------------- chain, frame, time, evidence
def test_every_body_is_placed_like_horizons_on_every_date(full):
    assert {f.status for f in full.sky.files.values()} == {"ok"} and len(full.sky.bodies) == 32
    checked = 0
    for k, b in BODIES.items():
        c = b["orbit"]["center_naif_id"]
        for (et, p, v), (_, p0, v0) in zip(rows(k, "wrt_center"), rows(k, "wrt_ssb")):
            s = full.sky.body_state(k, et)
            assert (s.naif_id, s.parent_id, s.center_naif_id) == (b["naif_id"], b["parent_id"], c)
            assert np.max(np.abs(s.offset_from_center_km - p)) < 1e-5
            assert s.position_evidence == SC.position_evidence(b, s.day_tdb) != "none" and s.position_reason == ""
            gap = np.max(np.abs(s.position_km - p0))
            if c in OTHER_BARYCENTER:  # same place by its planet; the planet system itself is placed by DE440
                assert OTHER_BARYCENTER[c][0] < gap < OTHER_BARYCENTER[c][1], (k, gap)
            else:
                assert gap < 1e-4 and np.max(np.abs(s.velocity_km_s - v0)) < 1e-9, (k, gap)
            checked += 1
    assert checked == 31 * 5 + 3


def test_charon_is_measured_from_pluto_and_moons_from_the_drawn_barycentre(full):
    s = full.sky.snapshot(et_of(2464328.5))
    d = s["charon"].offset_from_parent_km
    assert 19_000 < np.linalg.norm(d) < 20_200
    assert np.allclose(d, s["charon"].position_km - s["pluto"].position_km, atol=1e-5)
    assert s["titan"].offset_from_parent_km is s["titan"].offset_from_center_km


def test_pluto_offset_from_its_parent_is_measured_from_the_sun(full):
    """Pluto's parent is the Sun but its orbit centre is the system barycentre: the two offsets must not be mixed up."""
    s = full.sky.body_state("pluto", et_of(2464328.5))
    sun = StubSpk().state(10, 0, s.et_tdb_s)[0]
    assert np.allclose(s.offset_from_parent_km, s.position_km - sun, atol=1e-5)
    assert np.linalg.norm(s.offset_from_center_km) < 2_300


def test_date_is_tdb_and_switches_at_midnight():
    assert tdb_day(-43200.0) == "2000-01-01" and tdb_day(-43200.0 - 1e-5) == "1999-12-31"
    assert tdb_day(instant_from_tdb_calendar(1836, 1, 1.0).et) == "1836-01-01"
    assert tdb_day(instant_from_tdb_calendar(2100, 12, 31.999).et) == "2100-12-31"
    assert tdb_day(instant_from_tdb_calendar(1900, 3, 1.0).et - 1e-3) == "1900-02-28"  # 1900 is not a leap year


def test_bennu_before_1900_is_a_named_fallback_even_if_a_file_would_cover_it(own):
    folder, cat = own
    edge = instant_from_tdb_calendar(1900, 1, 1.0).et
    raw = spk_bytes([line_segment(2101955, 10, edge, [1e8, 0, 0], [0, 30, 0], half=9e9)])
    (folder / "sb-101955-118_long.bsp").write_bytes(raw)
    cat["sources"]["spk_bennu_long"]["kernel"]["bytes"] = len(raw)
    sky = open_sky(folder, cat)
    for et in (instant_from_tdb_calendar(1836, 1, 1.0).et, edge - 1e-3):
        s = sky.body_state("bennu", et)
        assert s.position_km is s.velocity_km_s is s.offset_from_center_km is s.offset_from_parent_km is None
        assert (s.position_evidence, s.position_reason, s.position_source) == ("none", "no_official_data", "")
        assert s.icrf_to_body is not None and s.rotation_evidence == "approximate"
    assert sky.body_state("bennu", edge).position_evidence == "predicted"
    assert sky.body_state("bennu", instant_from_tdb_calendar(2010, 1, 1.0).et).position_evidence == "observed"


def test_evidence_follows_the_single_date(full):
    word = lambda k, y, m=1, d=1.0: SC.position_evidence(BODIES[k], tdb_day(instant_from_tdb_calendar(y, m, d).et))  # noqa: E731
    assert [word("ceres", y) for y in (1836, 1994, 1995, 2021, 2022)] == ["predicted"] * 2 + ["observed"] * 2 + ["predicted"]
    assert word("ceres", 2021, 4, 12.9) == "observed" and word("ceres", 2021, 4, 13.0) == "predicted"
    assert word("io", 1957) == "fitted_unsplit" and word("io", 2035) == "predicted"
    for s in full.sky.snapshot(et_of(2464328.5)).values():  # nothing in 2035 can have been observed
        assert "observed" not in (s.position_evidence, s.rotation_evidence)


def test_window_and_bad_times_are_refused(full):
    for et in (instant_from_tdb_calendar(1836, 1, 1.0).et - 1, instant_from_tdb_calendar(2100, 12, 31.0).et + DAY, math.nan):
        with pytest.raises(SkyRangeError):
            full.sky.body_state("io", et)


# --------------------------------------------------------------------------------- anchor and relative part
def test_every_state_names_its_relative_part_and_the_de440_anchor(full):
    s = full.sky.snapshot(et_of(2464328.5))
    mixed = set()
    for k, v in s.items():
        b = BODIES[k]
        c, eph = b["orbit"]["center_naif_id"], CAT["sources"][b["orbit"]["source"]].get("kernel", {}).get("planetary_ephemeris")
        assert v.anchor_source == f"de440.bsp: {c} wrt 0" and v.relative_ephemeris == eph
        assert v.relative_source.startswith(f"{file_name(CAT, b, b['orbit']['source'])}: ") and f" wrt {c} (" in v.relative_source
        if v.ephemerides_mixed:
            mixed.add(k)
    assert mixed == {"ariel", "umbriel", "titania", "oberon", "miranda", "triton", "bennu"}  # DE442 x6, DE424
    assert s["triton"].relative_source == "nep098_part-1.bsp: 801 wrt 8 (nep098)" and s["triton"].relative_ephemeris == "DE442"
    assert s["io"].relative_ephemeris == "DE440" and not s["io"].ephemerides_mixed
    assert s["ceres"].relative_ephemeris is None and not s["ceres"].ephemerides_mixed  # Horizons: not stated
    s = full.sky.body_state("bennu", instant_from_tdb_calendar(1850, 1, 1.0).et)  # no position: nothing is named
    assert (s.relative_source, s.relative_ephemeris, s.anchor_source, s.ephemerides_mixed) == ("", None, "", False)


def test_the_de440_anchor_is_described_as_a_choice_not_as_horizons_absolute_position():
    """Catalogue R1.3: Horizons' 801@0 stands on DE442's barycentre 8; the adapter's DE440 anchor is a choice."""
    src = (ROOT / "game" / "sky" / "ext_provider.py").read_text(encoding="utf-8")
    report = (ROOT / "docs" / "m5d_s32_ephemeris_adapter_r2_report.md").read_text(encoding="utf-8")
    assert "Horizons does the same" not in src and "is a choice" in src and "DE442 barycentre 8" in src
    assert "**선택**" in report and "Horizons 기준표와 같은 결과를 얻으려면 다음" not in report
    chk = CAT["sources"]["spk_nep098_part1"]["absolute_check"]
    assert max(chk["de440_anchor_distance_km"]) == 2294.503 and min(chk["de440_anchor_distance_km"]) > 100.0


def test_the_centre_comes_from_the_base_set_only(full):
    class Shifted(StubSpk):
        def state(self, target, center, et):
            p, v = super().state(target, center, et)
            return (p + np.array([1.0, -2.0, 0.5]), v) if target == 8 else (p, v)
    sky = open_sky(full.dir, full.cat, spk=Shifted())
    for et, _, _ in rows("triton", "wrt_center"):
        a, b = full.sky.body_state("triton", et), sky.body_state("triton", et)
        assert np.array_equal(a.offset_from_center_km, b.offset_from_center_km)
        assert np.allclose(b.position_km - a.position_km, [1.0, -2.0, 0.5], rtol=0, atol=1e-6)


def test_a_de442_centre_carried_in_the_moon_file_is_never_read(own, full):
    """nep098_part-1.bsp also holds 8, 10, 3 wrt 0, 399 wrt 3 and 899 wrt 8 from DE442. Here those segments are
    broken (NaN): Triton must still be answered, bit for bit as without them, because only 801 wrt 8 is read."""
    folder, cat = own
    segs = [line_segment(801, 8, et, p, v) for et, p, v in rows("triton", "wrt_center")]
    junk = np.full((2, 3, 4), np.nan)
    for t, c in ((8, 0), (10, 0), (3, 0), (399, 3), (899, 8)):
        segs.append(cheb_segment(t, c, junk, et_of(2391644.5), 5e9))
    raw = spk_bytes(segs)
    (folder / "nep098_part-1.bsp").write_bytes(raw)
    cat["sources"]["spk_nep098_part1"]["kernel"].update(bytes=len(raw), md5=hashlib.md5(raw).hexdigest())
    sky = open_sky(folder, cat)
    assert sky.files["nep098_part-1.bsp"].status == "ok"
    for et, _, _ in rows("triton", "wrt_center"):
        a, b = full.sky.body_state("triton", et), sky.body_state("triton", et)
        assert np.array_equal(a.position_km, b.position_km) and np.array_equal(a.velocity_km_s, b.velocity_km_s)
    with pytest.raises(DafError):  # the broken centre is really broken: reading it would have failed
        sky._spk["nep098_part-1.bsp"].state(8, 0, et_of(2464328.5))


# ------------------------------------------------------------------------------------------------------ rotation
def test_rotation_classes(full):
    s = full.sky.snapshot(et_of(2391644.5))
    none = {k: v.rotation_reason for k, v in s.items() if v.icrf_to_body is None}
    assert none == {"psyche": "rotation_not_decided", **dict.fromkeys(
        ("hygiea", "apophis", "haumea", "makemake", "eris"), "no_rotation_model")}
    for k, v in s.items():
        if v.icrf_to_body is None:
            assert (v.rotation_evidence, v.rotation_source, v.meridian_sigma_deg) == ("none", "", None)
        else:
            assert v.rotation_evidence == "approximate" and np.allclose(v.icrf_to_body @ v.icrf_to_body.T, np.eye(3), atol=1e-12)
            assert np.linalg.det(v.icrf_to_body) > 0
        assert set(filter(None, (v.rotation_reason, v.position_reason))) <= set(REASONS)
    assert 3.8 < s["vesta"].meridian_sigma_deg < 4.0


def test_rotation_is_called_observed_only_in_whole_measured_months():
    r = BODIES["ryugu"]
    assert [rotation_evidence(r, d) for d in ("2018-06-30", "2018-07-01", "2019-10-31", "2019-11-01", "1836-01-01")] == \
        ["approximate", "observed", "observed", "approximate", "approximate"]
    assert rotation_evidence(BODIES["apophis"], "2013-01-15") == "none"  # tumbling: measured, but no facing side


def test_psyche_rotation_is_not_decided_and_no_candidate_is_opened(own):
    """The catalogue lists the mission kernel and Shepard 2021 and adopts neither: the adapter must not pick one."""
    folder, cat = own
    p = BODIES["psyche"]["rotation"]
    assert p["selection"]["adopted"] is None and not rotation_decided(BODIES["psyche"])
    assert [b for b in BODIES.values() if not rotation_decided(b)] == [BODIES["psyche"]]
    (folder / "psyche_v01.tpc").write_text("KPL/PCK\n\\begindata\nBODY2000016_POLE_RA = ( 36.0 0.0 0.0 )\n\\begintext\n")
    sky = open_sky(folder, cat)
    assert "psyche_v01.tpc" not in sky.files  # not even opened
    s = sky.body_state("psyche", et_of(2464328.5))
    assert (s.icrf_to_body, s.rotation_evidence, s.rotation_reason, s.rotation_source) == (None, "none", "rotation_not_decided", "")
    assert s.position_km is not None  # the orbit is not held back by the open rotation question
    SC.body(cat, "psyche")["rotation"]["selection"]["adopted"] = "psyche_v01"  # what a later decision would look like
    assert rotation_decided(SC.body(cat, "psyche"))


def test_triton_comes_from_nep098_part1_and_not_nep097(full):
    assert file_name(CAT, BODIES["triton"], BODIES["triton"]["orbit"]["source"]) == "nep098_part-1.bsp"
    assert full.sky.files["nep098_part-1.bsp"].status == "ok" and "nep097.bsp" not in full.sky.files
    s = full.sky.body_state("triton", et_of(2464328.5))
    assert s.position_source == "nep098_part-1.bsp (nep098) + de440.bsp"


def test_nep097_never_stands_in_for_a_missing_nep098(own):
    """nep097 is a catalogue alternate with another orbit solution (up to 800 km apart): never a silent substitute."""
    folder, cat = own
    raw = (folder / "nep098_part-1.bsp").read_bytes()
    (folder / "nep098_part-1.bsp").unlink()
    (folder / "nep097.bsp").write_bytes(raw)  # even a file that would read well
    with open_sky(folder, cat) as sky:
        assert "nep097.bsp" not in sky.files and sky.files["nep098_part-1.bsp"].status == "missing"
        assert_only(sky, {"triton"}, "file_missing")
    assert "nep097.bsp" not in json.dumps(ext_manifest.load()["files"])


def test_unknown_facing_side_is_a_fallback(own):
    folder, cat = own
    SC.body(cat, "vesta")["rotation"]["rate_sigma_deg_per_day"] = 0.01
    s = open_sky(folder, cat).body_state("vesta", et_of(2391644.5))
    assert s.icrf_to_body is None and s.rotation_reason == "meridian_unknown" and s.position_km is not None


# ``tipbod_c`` (CSPICE N0067) with the official pck00011.tpc and bennu_v17.tpc at 1836-01-01 00:00 TDB
SPICE_1836 = {
    "pallas": [[-0.32066139450356046, 0.5667993291154874, 0.7588904997358086],
               [0.4424189317458569, -0.6188047605973821, 0.6491118217186245],
               [0.8375211990796929, 0.5438926261462366, -0.05233595624294384]],
    "bennu": [[0.24529973304782055, -0.8479806068430099, -0.4698477746939199],
              [-0.9686563646425874, -0.19481660743036744, -0.1541146868625077],
              [0.03915211621451261, 0.49292532891654356, -0.8691902737079163]],
}


@pytest.mark.parametrize("body_id", sorted(SPICE_1836))
def test_rotation_matches_spice(full, body_id):
    m = full.sky.body_state(body_id, et_of(2391644.5)).icrf_to_body
    assert np.max(np.abs(m - np.array(SPICE_1836[body_id]))) < 1e-9


def test_pallas_takes_separate_radii_and_nothing_else_does():
    pck = parse_text_kernel_checked(pck_text(CAT, "pck00011"), "PCK")
    assert "BODY2000002_RADII" not in pck
    radii, kind, source = size_of(BODIES["pallas"])
    assert (radii, kind, source) == ((284.0, 266.0, 224.0), "triaxial_radii", "marsset2020")
    a, b = rotation_model(pck, 2000002, radii), rotation_model(pck, 2000002, (300, 300, 300))
    assert a.radii_km == radii and np.array_equal(a.matrix(1e9), b.matrix(1e9))  # size never changes the spin
    assert "BODY2000002_RADII" not in pck  # the official text is not altered
    with pytest.raises(ValueError, match="would override"):
        rotation_model(pck, 2000001, (482.1, 482.1, 445.94))
    for bad in (None, (), (284, 266), (266, 284, 224), (284, 266, 0), (284, 266, -1), (284, math.nan, 224), (math.inf, 1, 1)):
        with pytest.raises(ValueError, match="no valid separate radii"):
            rotation_model(pck, 2000002, bad)


def test_pallas_rotation_and_size_reach_the_state_with_their_own_sources(full):
    s = full.sky.body_state("pallas", et_of(2391644.5))
    assert (s.position_evidence, s.rotation_evidence) == ("observed", "approximate")
    assert (s.rotation_source, s.radii_source, s.radii_km) == ("pck00011.tpc", "marsset2020", (284.0, 266.0, 224.0))


# ------------------------------------------------------------------------------------------- files: fail closed
def users(cat, name):
    return {b["body_id"] for b in cat["bodies"] if file_name(cat, b, b["orbit"]["source"]) == name}


def assert_only(sky, broken: set, reason: str, et=et_of(2464328.5)):
    s = sky.snapshot(et)
    assert {k for k, v in s.items() if v.position_km is None} == broken
    assert {s[k].position_reason for k in broken} == {reason} and {s[k].position_evidence for k in broken} == {"none"}


def test_a_missing_file_only_affects_its_bodies(own):
    folder, cat = own
    (folder / "plu060.bsp").unlink()
    (folder / "ryugu_v10.tpc").unlink()
    sky = open_sky(folder, cat)
    assert_only(sky, {"pluto", "charon"}, "file_missing")
    assert sky.body_state("ryugu", 0.0 + et_of(2464328.5)).rotation_reason == "file_missing"
    assert sky.files["plu060.bsp"].status == "missing"


def test_bodies_selection_opens_only_their_files_and_gives_the_same_states(own, full):
    folder, cat = own
    moons = ("titan", "triton", "charon")
    (folder / "bennu_v17.tpc").write_bytes(b"garbage")  # files of bodies not selected are never looked at
    with ExtendedSky(folder, SimpleNamespace(spk=StubSpk(), kernel_dir=folder), cat_bytes(cat), synced(cat),
                     bodies=moons) as sky:
        assert set(sky.bodies) == set(moons)
        assert set(sky.files) == {"sat441.bsp", "nep098_part-1.bsp", "plu060.bsp", "pck00011.tpc"}
        et = et_of(2464328.5)
        for k in ("titan", "triton"):
            a, b = sky.body_state(k, et), full.sky.body_state(k, et)
            assert np.array_equal(a.position_km, b.position_km) and np.array_equal(a.icrf_to_body, b.icrf_to_body)
        c = sky.body_state("charon", et)  # its parent Pluto is not served here: no offset from it is made up
        assert c.position_km is not None and c.offset_from_parent_km is None
        with pytest.raises(KeyError):
            sky.body_state("bennu", et)
    for bad in ((), ("titan", "nonexistent")):
        with pytest.raises(ValueError):
            ExtendedSky(folder, SimpleNamespace(spk=StubSpk(), kernel_dir=folder), cat_bytes(cat), synced(cat), bodies=bad)


def test_no_files_at_all_gives_32_fallbacks(tmp_path, full):
    sky = open_sky(tmp_path / "nowhere", full.cat)
    for s in sky.snapshot(0.0).values():
        assert s.position_km is None and s.icrf_to_body is None and s.position_reason == "file_missing"


def test_changed_kernel_is_rejected_by_size_or_md5(own):
    folder, cat = own
    raw = bytearray((folder / "sat441.bsp").read_bytes())
    raw[-2000] ^= 1  # one bit, same size
    (folder / "sat441.bsp").write_bytes(raw)
    (folder / "nep098_part-1.bsp").write_bytes((folder / "nep098_part-1.bsp").read_bytes() + b"\0" * 1024)
    sky = open_sky(folder, cat)
    assert "MD5" in sky.files["sat441.bsp"].detail and "size" in sky.files["nep098_part-1.bsp"].detail
    assert_only(sky, users(cat, "sat441.bsp") | {"triton"}, "file_rejected")


@pytest.mark.parametrize("change,detail", [
    # the manifest check (published header pairs, type 2, frame 1) now finds the first three before the per-target check
    ({"center": 599}, "holds [(501, 599)], not in the published header"), ({"frame": 17}, "frames [1, 17]"),
    ({"data_type": 13}, "types [2, 13]"), ({"target": 505}, "no data for 501")])
def test_wrong_parent_frame_type_or_target_is_rejected(own, change, detail):
    folder, cat = own
    segs = []
    for k in ("io", "europa", "ganymede", "callisto"):
        et, p, v = rows(k, "wrt_center")[3]
        a = {"target": BODIES[k]["naif_id"], "center": 5, "frame": 1, "data_type": 2, **(change if k == "io" else {})}
        segs.append(line_segment(a["target"], a["center"], et, p, v, frame=a["frame"]))
        segs[-1] = (*segs[-1][:5], a["data_type"], segs[-1][6])
    raw = spk_bytes(segs)
    (folder / "jup365.bsp").write_bytes(raw)
    cat["sources"]["spk_jup365"]["kernel"].update(bytes=len(raw), md5=hashlib.md5(raw).hexdigest())
    sky = open_sky(folder, cat)
    assert detail in sky.files["jup365.bsp"].detail
    assert_only(sky, users(cat, "jup365.bsp"), "file_rejected")


@pytest.mark.parametrize("text,target,detail", [
    (horizons_comment(1, "JPL#49"), 20000001, "JPL#49"), (horizons_comment(4, "JPL#48"), 20000001, "'4'"), ("", 20000001, "unknown"),
    (horizons_comment(1, "JPL#48") + horizons_comment(4, "JPL#36"), 20000001, "JPL#36"),
    (horizons_comment(1, "JPL#48"), 20000004, "holds targets")])
def test_horizons_file_of_another_solution_or_body_is_rejected(own, text, target, detail):
    folder, cat = own
    et, p, v = rows("ceres", "wrt_center")[3]
    (folder / "horizons_20000001.bsp").write_bytes(spk_bytes([mda_line(target, et, p, v)], text))
    sky = open_sky(folder, cat)
    assert detail in sky.files["horizons_20000001.bsp"].detail
    assert_only(sky, {"ceres"}, "file_rejected")


def test_dates_outside_or_between_the_segments_are_not_filled(full):
    s = full.sky.body_state("eris", et_of(2464328.5) + 3 * DAY)
    assert s.position_km is None and s.position_reason == "outside_file"
    assert full.sky._spk["horizons_20136199.bsp"].coverage(20136199)[0] == (et_of(2391644.5) - 43200, et_of(2391644.5) + 43200)


def test_damage_found_while_reading_turns_into_a_fallback(own):
    folder, cat = own
    raw = bytearray((folder / "sb-101955-118_long.bsp").read_bytes())
    raw[3 * 1024: 3 * 1024 + 8] = np.array([np.nan]).tobytes()  # first word of the first record; size is unchanged
    (folder / "sb-101955-118_long.bsp").write_bytes(raw)
    sky = open_sky(folder, cat)
    assert sky.files["sb-101955-118_long.bsp"].status == "ok"  # no published hash exists for this file
    assert sky.body_state("bennu", rows("bennu", "wrt_center")[0][0]).position_reason == "file_rejected"
    assert sky.files["sb-101955-118_long.bsp"].status == "rejected"


@pytest.mark.parametrize("key,old,new,hit", [
    ("ryugu_v10", "1131.98280286", "1131.98280287", {"ryugu"}), ("bennu_v17", "2e-06", "0.0", {"bennu"}),
    ("bennu_v17", "KPL/PCK", "KPL/FK", {"bennu"})])
def test_rotation_file_with_other_constants_is_rejected(own, key, old, new, hit):
    folder, cat = own
    f = folder / cat["sources"][key]["title"]
    text = f.read_text()
    assert old in text
    f.write_text(text.replace(old, new))
    s = open_sky(folder, cat).snapshot(et_of(2464328.5))
    assert {k for k, v in s.items() if v.rotation_reason == "file_rejected"} == hit and s["bennu"].position_km is not None


def test_changed_pck00011_is_rejected_for_everyone(own):
    folder, cat = own
    (folder / "pck00011.tpc").write_text(pck_text(CAT, "pck00011") + " ")
    s = open_sky(folder, cat).snapshot(et_of(2464328.5))
    assert {k for k, v in s.items() if v.icrf_to_body is not None} == {"bennu", "ryugu"}


def test_base_without_the_pluto_barycentre_is_refused(full):
    class NoPluto(StubSpk):
        def covers(self, target, center, lo, hi):
            return target != 9
    with pytest.raises(SkyDataUnavailable, match="no 9 wrt the SSB"):
        open_sky(full.dir, full.cat, spk=NoPluto())


# ------------------------------------------------------------------------------------------------- SPK reader
def test_type21_constant_acceleration_is_exact(tmp_path):
    """With order 1 a difference record is x + v t + a t^2 / 2: the textbook answer."""
    x, v, a = np.array([1e8, -2e7, 3e6]), np.array([10.0, -20.0, 5.0]), np.array([1e-6, 2e-6, -3e-6])
    dt = np.zeros((3, 4))
    dt[:, 0] = a
    rec = np.concatenate([[5e4], np.ones(4), np.stack([x, v], axis=1).ravel(), dt.ravel(), [2, 1, 1, 1]])
    f = tmp_path / "a.bsp"
    f.write_bytes(spk_bytes([mda_segment(20000099, 10, [rec], np.array([1e5]), 0.0, dim=4)]))
    for et in (0.0, 5e4, 1e5):
        t = et - 5e4
        p, u = SpkFile(f).state(20000099, 10, et)
        assert np.allclose(p, x + v * t + a * t * t / 2, rtol=1e-15, atol=0) and np.allclose(u, v + a * t, rtol=1e-14, atol=0)


# spkgeo_c (CSPICE N0067) on the synthetic file random_mda(default_rng(21), 230, 20): record end, directory step, next record
SPICE_TYPE21 = {
    79999999.5: [143504094.57644284, -27296524.26247456, 55006310.20601997, 16.45790321236785, -27.438299073966945, 16.2273577597497],
    80000000.0: [143504102.80539444, -27296537.981624085, 55006318.31969887, 16.457903138600088, -27.438299051377115, 16.227357864219993],
    80500000.0: [-150827514.4426082, -78345794.17560723, -7193619.907512199, -21.142018474434703, -14.582247993465657, 29.373329209750242]}


def type21_segment(n=230):
    recs, epochs = random_mda(np.random.default_rng(21), n, 20)
    return mda_segment(20000099, 10, recs, epochs, 0.0, dim=20)


def test_type21_matches_spice(tmp_path):
    f = tmp_path / "s.bsp"
    f.write_bytes(spk_bytes([type21_segment()], horizons_comment(99, "JPL#1")))
    k = SpkFile(f)
    assert "Horizons_SPK:JPL#1}" in comment_area(k.daf) and k.targets() == [20000099]
    for et, want in SPICE_TYPE21.items():
        p, v = k.state(20000099, 10, et)
        assert np.max(np.abs(p - want[:3])) < 1e-6 and np.max(np.abs(v - want[3:])) < 1e-12
    for et in (-1.0, 230 * 8e5 + 1, math.nan):
        with pytest.raises(DafError):
            k.state(20000099, 10, et)


@pytest.mark.parametrize("where,value", [
    (-1, 229.0), (-1, 230.5), (-1, math.nan), (-2, 21.0), (-2, 0.0), (-2, math.inf), (-3, 7.0),  # N, MAXDIM, directory
    (230 * 91 + 5, 0.0), (230 * 91, math.nan), (0, math.nan), (40, math.inf),  # epochs, records
    (1, 0.0), (90, 21.0), (90, -1.0), (90, 1.5), (87, 1.0), (87, 40.0)])  # step, orders
def test_damaged_type21_is_a_daf_error(tmp_path, where, value):
    seg = type21_segment()
    seg[6][where] = value
    f = tmp_path / "d.bsp"
    f.write_bytes(spk_bytes([seg]))
    with pytest.raises(DafError):
        SpkFile(f).state(20000099, 10, 100.0)


def test_types_2_and_3_agree_with_the_existing_reader(tmp_path):
    rng = np.random.default_rng(5)
    c2, c3 = rng.normal(size=(30, 3, 12)) * 1e5, rng.normal(size=(30, 6, 9)) * 1e5
    f = tmp_path / "c.bsp"
    f.write_bytes(spk_bytes([cheb_segment(501, 5, c2, 0.0, 7e4), cheb_segment(502, 5, c3, 0.0, 7e4, data_type=3),
                             cheb_segment(501, 5, c2[:3] * 2, 1.4e5, 7e4)]))  # a later segment wins where both cover
    new, old = SpkFile(f), SpkKernel(f)
    for et in [0.0, 1.4e5, 1.5e5, 3.5e5, 30 * 7e4, *rng.uniform(0, 30 * 7e4, 60)]:
        for t in (501, 502):
            for a, b in zip(new.state(t, 5, float(et)), old.state(t, 5, float(et))):
                assert np.allclose(a, b, rtol=1e-11, atol=1e-7)


@pytest.mark.parametrize("where,value", [(-1, 2.0), (-2, 13.0), (-3, 0.0), (-4, math.nan), (0, 9.0), (1, -1.0), (5, math.inf)])
def test_damaged_type2_is_a_daf_error(tmp_path, where, value):
    seg = cheb_segment(501, 5, np.ones((3, 3, 4)), 0.0, 7e4)
    seg[6][where] = value
    f = tmp_path / "d.bsp"
    f.write_bytes(spk_bytes([seg]))
    with pytest.raises(DafError):
        SpkFile(f).state(501, 5, 100.0)


def test_file_with_many_segments_in_several_summary_records(tmp_path):
    f = tmp_path / "m.bsp"
    f.write_bytes(spk_bytes([line_segment(2101955, 10, i * DAY, [i, 0, 0], [0, 0, 0]) for i in range(80)]))
    k = SpkFile(f)
    assert k.coverage(2101955) == [(-43200.0, 79.5 * DAY)]
    assert [k.state(2101955, 10, i * DAY)[0][0] for i in (0, 24, 25, 79)] == [0, 24, 25, 79]


# ------------------------------------------------------------------------------------------- scope and tool
def test_only_the_switched_satellite_path_of_the_dated_sky_uses_the_extended_sky():
    # Until S32 runtime R1 no game file used it. Now exactly one does: game/engine1/adapters/dated_sky.py, inside
    # functions only (never at import), constructing ExtendedSky exactly twice, each behind its own default-off switch:
    # once for the 19 moons and once for Pluto and Charon only (M5-D 1.0 dated bodies P1).
    import ast

    users = []
    for f in (ROOT / "game").rglob("*.py"):
        src = f.read_text(encoding="utf-8")
        if f.name not in ("ext_provider.py", "spk_ext.py", "ext_manifest.py"):
            if any(w in src for w in ("ext_provider", "spk_ext", "ext_manifest")):
                users.append(f.relative_to(ROOT).as_posix())
        else:
            assert not any(w in src for w in ("os.environ", "urllib", "requests", "socket", "http")), f
    assert users == ["game/engine1/adapters/dated_sky.py"]
    tree = ast.parse((ROOT / users[0]).read_text(encoding="utf-8"))
    top = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    assert not [n for n in top if "ext_provider" in ast.unparse(n)]  # importing the page never loads it
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and ast.unparse(n.func) == "ExtendedSky"]
    assert sorted(ast.unparse(c).rsplit("bodies=", 1)[-1] for c in calls) == ["PLUTO_SYSTEM)", "SATELLITES)"]
    from game.engine1.adapters import dated_sky as D

    assert D.SATELLITES_DEFAULT_ON is False and len(D.SATELLITES) == 19
    assert D.PLUTO_DEFAULT_ON is False and D.PLUTO_SYSTEM == ("pluto", "charon")
    assert set(D.SATELLITES) == {b["body_id"] for b in CAT["bodies"] if b["orbit"]["center_naif_id"] in (4, 5, 6, 7, 8)}
    assert not [p for p in ROOT.rglob("*.bsp") if ".git" not in p.parts]


def test_tool_lists_every_needed_file(capsys, monkeypatch):
    need = sky_ext_check.needed_files(CAT)
    # satellite kernels, Horizons files, Bennu orbit, rotation files (psyche_v01.tpc listed; unused until a choice is made)
    assert len(need) == 6 + 10 + 1 + 4
    assert {b for r in need.values() for b in r["bodies"]} == set(BODIES)
    monkeypatch.setattr(sys, "argv", ["x", "--list"])
    assert sky_ext_check.main() == 0
    out = capsys.readouterr().out
    assert all(name in out for name in need) and "46f5740f86ec78b978ab96a82f0e42b7" in out
    assert [n for n, r in need.items() if r.get("note")] == ["psyche_v01.tpc"] and "not opened until" in out


KDIR, XDIR = os.environ.get(ENV_KERNEL_DIR), os.environ.get("ETS_TEST_SKY_EXT_DIR")


@pytest.mark.skipif(not KDIR, reason=f"{ENV_KERNEL_DIR} not set: NAIF/JPL kernels are not in the repository")
def test_with_the_real_de440_and_pck(full):
    """Real Sun, barycentres and rotation constants (IAU periodic terms included) under the synthetic orbit files."""
    from game.sky.provider import SkyProvider
    cat = copy.deepcopy(full.cat)
    cat["sources"]["pck00011"] = CAT["sources"]["pck00011"]
    sky = ExtendedSky(full.dir, SkyProvider(KDIR), cat_bytes(cat), synced(cat))
    assert {f.status for f in sky.files.values()} == {"ok"}
    for k, b in BODIES.items():
        if b["orbit"]["center_naif_id"] not in OTHER_BARYCENTER:
            for et, p, v in rows(k, "wrt_ssb"):
                s = sky.body_state(k, et)
                assert np.max(np.abs(s.position_km - p)) < 1e-4 and np.max(np.abs(s.velocity_km_s - v)) < 1e-9


@pytest.mark.skipif(not (KDIR and XDIR), reason="short official Horizons samples are not in the repository")
def test_with_real_horizons_files():
    from game.sky.provider import SkyProvider
    sky, checked = ExtendedSky(XDIR, SkyProvider(KDIR)), 0
    assert not [f for f in sky.files.values() if f.status == "rejected"]
    for k, b in BODIES.items():
        if b["orbit"]["source"] == "horizons":
            for et, p, v in rows(k, "wrt_ssb"):
                s = sky.body_state(k, et)
                if s.position_km is not None:
                    assert np.max(np.abs(s.position_km - p)) < 1e-4 and np.max(np.abs(s.velocity_km_s - v)) < 1e-9
                    checked += 1
    assert checked >= 10
