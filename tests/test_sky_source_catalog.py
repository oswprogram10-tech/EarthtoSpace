"""Source catalogue of the 32 bodies without a DE440 date position: ids, coverage, evidence words, no kernels."""

from __future__ import annotations

import copy
import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

from game.sky import source_catalog as SC
from game.sky.provider import BODIES, ENV_KERNEL_DIR
from game.sky.timescale import RANGE_END, RANGE_START

ROOT = Path(__file__).resolve().parents[1]
CAT = SC.load()
IDS = [b["body_id"] for b in CAT["bodies"]]


def _text(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def _json(rel):
    return json.loads(_text(rel))


def test_exactly_the_32_repo_bodies_with_their_repo_names():
    provinces = _json("assets/maps/provinces/catalog.json")
    asteroids = _json("assets/maps/asteroids/index.json")["bodies"]
    assert sorted(IDS) == sorted([*provinces, *asteroids]) and len(set(IDS)) == 32
    listed = [n for region, names in _json("assets/engine1/earthtospace_scene.json")["no_dated_position"].items()
              if not region.startswith("_") for n in names]
    assert [b["name_ko"] for b in CAT["bodies"]] == listed  # same names, same order as the screen's own list
    assert {i: SC.body(CAT, i)["name_ko"] for i in provinces} == {i: v["title"] for i, v in provinces.items()}
    assert not set(IDS) & set(BODIES) and len(set(IDS) | set(BODIES)) == 42


def test_naif_ids_are_the_published_ones():
    want = {"phobos": 401, "deimos": 402, "io": 501, "europa": 502, "ganymede": 503, "callisto": 504, "mimas": 601,
            "enceladus": 602, "tethys": 603, "dione": 604, "rhea": 605, "titan": 606, "iapetus": 608, "ariel": 701,
            "umbriel": 702, "titania": 703, "oberon": 704, "miranda": 705, "triton": 801, "charon": 901, "pluto": 999,
            "ceres": 2000001, "pallas": 2000002, "vesta": 2000004, "hygiea": 2000010, "psyche": 2000016,
            "bennu": 2101955, "ryugu": 2162173, "apophis": 2099942, "haumea": 2136108, "makemake": 2136472,
            "eris": 2136199}
    assert {b["body_id"]: b["naif_id"] for b in CAT["bodies"]} == want
    parents = {b["parent_id"] for b in CAT["bodies"]}
    assert parents <= set(BODIES) | set(IDS)


def test_window_is_the_sky_window_and_every_day_has_one_word():
    assert SC.WINDOW == tuple("%04d-%02d-%02d" % d for d in (RANGE_START, RANGE_END))
    for b in CAT["bodies"]:
        assert SC.position_evidence(b, "1836-01-01") in SC.EVIDENCE
        assert SC.position_evidence(b, "2100-12-31") == "predicted"
        for outside in ("1835-12-31", "2101-01-01"):
            with pytest.raises(ValueError):
                SC.position_evidence(b, outside)


def test_only_bennu_has_a_date_gap():
    assert [b["body_id"] for b in CAT["bodies"] if b["orbit"]["gaps"]] == ["bennu"]
    bennu = SC.body(CAT, "bennu")
    assert [SC.position_evidence(bennu, d) for d in ("1899-12-31", "1900-01-01", "2010-01-01", "2030-01-01")] == \
        ["none", "predicted", "observed", "predicted"]


def test_outcome_groups():
    groups = {}
    for b in CAT["bodies"]:
        groups.setdefault(b["with_external_files"]["outcome"], set()).add(b["body_id"])
    assert groups["position_only"] == {"hygiea", "apophis", "haumea", "makemake", "eris"}
    # R1.1: Psyche has an official mission PCK (psyche_v01.tpc), so it is counted by that file: 26 / 0 / 1 / 5
    assert "rotation_from_paper" not in groups and groups["position_partial"] == {"bennu"}
    assert len(groups["position_and_rotation"]) == 26 and "psyche" in groups["position_and_rotation"]
    for b in CAT["bodies"]:  # the grouping rests on an official kernel being the rotation source
        if b["with_external_files"]["rotation"] == "full":
            assert CAT["sources"][b["rotation"]["source"]]["kind"] == "kernel", b["body_id"]


def test_psyche_keeps_both_rotation_sources_and_adopts_neither():
    r = SC.body(CAT, "psyche")["rotation"]
    kernel, paper = CAT["sources"]["psyche_v01"], CAT["sources"]["shepard2021"]
    assert kernel["url"] == "https://naif.jpl.nasa.gov/pub/naif/PSYCHE/kernels/pck/psyche_v01.tpc"
    assert kernel["kernel"]["released"] == "2023-01-18" and kernel["kind"] == "kernel" and paper["kind"] == "paper"
    # the mission kernel's \begindata values, and Shepard et al. 2021 table 3, each kept as published
    assert (r["source"], r["pole_ra"], r["pole_dec"], r["prime_meridian"]) == \
        ("psyche_v01", [36.0, 0.0, 0.0], [6.0, 0.0, 0.0], [266.75, 2059.12942677, 0.0])
    assert [(a["source"], a["pole_ra"], a["pole_dec"], a["prime_meridian"]) for a in r["alternates"]] == \
        [("shepard2021", [36.3, 0, 0], [6.1, 0, 0], [270.4, 2059.129427, 0])]
    sel = r["selection"]
    assert sel["adopted"] is None and sel["status"] == "not_decided"
    assert [c["source"] for c in sel["candidates"]] == ["psyche_v01", "shepard2021"]
    for c in sel["candidates"]:
        assert "J2000" in c["frame"] and "J2000.0 TDB" in c["epoch"] and c["for"] and c["against"], c
    assert sel["difference"]["prime_meridian_deg"] == pytest.approx(270.4 - 266.75)
    assert sel["difference"]["prime_meridian_deg"] == 3.65
    assert r["evidence"] == "approximate"  # the kernel rounds the pole to whole degrees
    assert [z["source"] for z in SC.body(CAT, "psyche")["size"]] == ["shepard2021", "psyche_v01", "pck00011"]


def test_triton_uses_the_published_nep098_that_horizons_names_and_keeps_nep097_apart():
    # R1.2: Horizons (the repo's reference table) names nep098_merged for the Neptune system; NAIF publishes the same
    # solution as nep098_part-1.bsp (1800..2199). nep097 stays an alternate with its own provenance and its
    # measured difference; no reference value or tolerance is changed here.
    triton, src = SC.body(CAT, "triton"), CAT["sources"]
    o, k = triton["orbit"], src["spk_nep098_part1"]
    assert (o["source"], o["alternates"], o["solution"]["id"]) == ("spk_nep098_part1", ["spk_nep097", "horizons"], "nep098")
    assert triton["with_external_files"]["kernels"] == ["spk_nep098_part1", "pck00011"]
    assert k["url"] == "https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/satellites/nep098_part-1.bsp"
    assert (k["kernel"]["md5"], k["kernel"]["bytes"], k["kernel"]["released"], k["kernel"]["planetary_ephemeris"]) == \
        ("e83c4bf7d362822d35fd6159f4f3a319", 821838848, "2026-07-13", "DE442")
    a, z = k["kernel"]["coverage_tdb"]
    assert a <= SC.WINDOW[0] and SC.WINDOW[1] <= z and 801 in k["kernel"]["naif_ids"]
    ref = _json("tests/data/sky/horizons_vectors.json")
    assert "{source: nep098_merged}" in ref["headers"]["899@8"][1]
    chk = k["same_version_check"]
    assert chk["horizons_source"] == "nep098_merged" and chk["jd_tdb"] == [i["jd_tdb"] for i in ref["instants"]]
    assert set(chk["max_abs_component_km"]) == {"801@8", "899@8", "801@899"}
    assert max(chk["max_abs_component_km"].values()) < 1e-6  # the same solution: Chebyshev round-off only
    assert (ROOT / chk["tool"]).is_file()
    assert "800.219 km" in src["spk_nep097"]["note"] and "131.717 km" in src["spk_nep097"]["note"]
    assert "DE440" in o["chain"] and "DE442" in o["chain"]
    # R5: the solution date is the day NEP098 was made (file comment "Enter SATEPHGEN ... 07-Jul-2026"), not the day
    # JPL SSD wrote nep098.bsp (2026-07-08); a fit made on 07-07 cannot hold data from that day on.
    assert SC.position_evidence(triton, "2026-07-06") == "fitted_unsplit"
    assert SC.position_evidence(triton, "2026-07-07") == "predicted"
    assert SC.position_evidence(triton, "2026-07-08") == "predicted"


def test_the_de440_anchor_is_a_choice_and_not_horizons_absolute_position():
    # R1.3: 801 and 899 wrt 8 match Horizons, and so does DE440's 8@0; their sum does not. Horizons' own 801@0 and
    # 899@0 stand on the DE442 barycentre 8 of the nep098 file.
    k, o = CAT["sources"]["spk_nep098_part1"], SC.body(CAT, "triton")["orbit"]
    rel, chk = k["same_version_check"], k["absolute_check"]
    assert chk["vectors"] == ["801@0", "899@0", "8@0"] and (ROOT / chk["tool"]).is_file()
    assert max(chk["de442_anchor_max_distance_km"].values()) < 1e-5  # double precision at 30 au
    d = dict(zip((i["label"] for i in _json("tests/data/sky/horizons_vectors.json")["instants"]),
                 chk["de440_anchor_distance_km"], strict=True))
    assert (d["start_1836_w0"], d["start_1957_w0"], d["start_2035_w0"]) == (2294.14, 148.32, 516.542)
    assert min(d.values()) > 100.0  # never close, at no instant
    assert set(chk["de440_anchor_max_distance_km"].values()) == {max(d.values())} == {2294.503}
    one = chk["barycentre_8_alone_max_distance_km"]
    assert one["de440"] < 1e-5 and one["de442"] == rel["barycentre_8_de442_minus_de440_max_km"] == 2294.503
    assert "segment 8 of de440.bsp" in o["chain"] and "a choice, not the absolute position Horizons gives" in o["chain"]
    words = " ".join((_text("assets/sky/s32_source_catalog.json"), _text("docs/m5d_s32_ephemeris_source_catalog_r1_report.md")))
    for claim in ("is the Horizons chain", "the chain Horizons uses", "이것이 Horizons와 같은 연결이다"):
        assert claim not in words


def test_the_range_tool_tells_the_two_anchors_apart_without_the_network():
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        import sky_spk_range_compare as T
    finally:
        sys.path.remove(str(ROOT / "tools"))

    class Spk:
        def __init__(self, table):
            self.position = lambda target, center, et: table[target, center]

    b442, b440, t, n = np.array([4.0e9, 1.0e9, 5.0e8]), np.array([4.0e9, 1.0e9 + 300.0, 5.0e8 - 400.0]), \
        np.array([3.0e5, 0.0, 1.0e5]), np.array([64.0, 0.0, 0.0])
    spk = {"nep098_part-1": Spk({(8, 0): b442, (801, 8): t, (899, 8): n}), "de440": Spk({(8, 0): b440})}
    hz = {p: ({1.5: v}, []) for p, v in
          {"801@8": t, "899@8": n, "801@0": b442 + t, "899@0": b442 + n, "8@0": b440}.items()}
    (row,) = T.absolute_rows([("x", 1.5)], [0.0], spk, hz)
    assert (row["8@0 - de440"], row["8@0 - de442"]) == (0.0, 500.0)
    for b in ("801", "899"):
        assert row[f"{b}@0 - de442 anchor"] == row[f"anchor of {b}@0 - de442"] == 0.0
        assert row[f"{b}@0 - de440 anchor"] == row[f"anchor of {b}@0 - de440"] == 500.0


def test_moons_are_never_called_observed_because_their_arc_is_not_stated():
    for b in CAT["bodies"]:
        words = {s["evidence"] for s in b["orbit"]["spans"]}
        assert ("observed" in words) == (b["naif_id"] >= 2_000_000), b["body_id"]


def test_iau_formulas_are_marked_approximate_and_not_measurements():
    for b in CAT["bodies"]:
        r = b["rotation"]
        assert r["window_evidence"] in ("approximate", "none")
        if r["source"] == "pck00011" and b["body_id"] not in ("ceres", "vesta"):  # those two were measured by Dawn
            assert r["evidence"] == "approximate", b["body_id"]


def test_mean_radius_and_ellipsoid_agree_and_match_the_repo_maps():
    provinces = _json("assets/maps/provinces/catalog.json")
    for b in CAT["bodies"]:
        z = b["size"][0]
        mean = (z["km"][0] * z["km"][1] * z["km"][2]) ** (1 / 3) if z["kind"] == "triaxial_radii" else z["km"][0]
        for other in b["size"]:
            if other["source"] == "pck00011" and b["naif_id"] < 2_000_000:
                assert (other["km"][0] * other["km"][1] * other["km"][2]) ** (1 / 3) == pytest.approx(mean, rel=0.01)
        if b["body_id"] in provinces:  # map area of a sphere-like body: a 6 % window catches a wrong unit or body
            area_radius = (provinces[b["body_id"]]["area_km2"] / 12.566370614359172) ** 0.5
            assert area_radius == pytest.approx(mean, rel=0.06), b["body_id"]


def test_meridian_error_is_only_given_where_the_source_gives_a_rate_error():
    known = {b["body_id"] for b in CAT["bodies"] if SC.meridian_sigma_deg(b, "1836-01-01") is not None}
    assert known == {"vesta", "psyche", "ryugu"}
    assert SC.meridian_sigma_deg(SC.body(CAT, "ryugu"), "2000-01-01") == 0
    assert SC.meridian_sigma_deg(SC.body(CAT, "ryugu"), "1836-01-01") == pytest.approx(5.99, abs=0.01)


def _bad(change):
    cat = copy.deepcopy(CAT)
    change(cat, {b["body_id"]: b for b in cat["bodies"]})
    return SC.validate(cat)


@pytest.mark.parametrize("change, text", [
    (lambda c, b: c["bodies"].append(copy.deepcopy(b["io"])), "duplicate body_id 'io'"),
    (lambda c, b: b["io"].update(naif_id=502), "duplicate naif_id 502"),
    (lambda c, b: b["io"].update(naif_id=601), "does not belong to centre 5"),
    (lambda c, b: b["io"].update(parent_id="saturn"), "parent 'saturn'"),
    (lambda c, b: b["ceres"].update(naif_id_extended=2000001), "20000000 + permanent number"),
    (lambda c, b: b["io"]["orbit"].update(source="spk_mar099"), "does not hold 501"),
    (lambda c, b: b["io"]["orbit"].update(source="nowhere"), "unknown source 'nowhere'"),
    (lambda c, b: b["io"]["orbit"].update(frame="ECLIPJ2000"), "orbit must be ICRF"),
    (lambda c, b: b["io"]["orbit"]["spans"].pop(), "do not end at the window end"),
    (lambda c, b: b["io"]["orbit"]["spans"][1].update({"from": "2022-01-01"}), "hole, an overlap"),
    (lambda c, b: b["io"]["orbit"]["spans"][0].update(evidence="observed"), "called observed outside"),
    (lambda c, b: b["ceres"]["orbit"]["spans"][0].update(evidence="observed"), "called observed outside"),
    (lambda c, b: b["ceres"]["orbit"]["spans"][0].update(evidence="guess"), "bad evidence"),
    (lambda c, b: b["bennu"]["orbit"].update(gaps=[]), "gaps must repeat"),
    (lambda c, b: b["bennu"]["orbit"]["spans"][0].update(evidence="predicted"), "outside the coverage of spk_bennu_long"),
    (lambda c, b: b["bennu"]["orbit"]["vectors_confirmed_tdb"].append("1836-01-01"), "inside a gap"),
    (lambda c, b: b["eris"]["rotation"].update(prime_meridian=[0, 1, 0]), "do not fit kind rate_only"),
    (lambda c, b: b["eris"]["rotation"].update(window_evidence="approximate"), "window_evidence"),
    (lambda c, b: b["eris"]["rotation"].update(missing=[]), "missing must be named"),
    (lambda c, b: b["psyche"]["rotation"].update(period_h=4.2), "rate and period disagree"),
    (lambda c, b: b["psyche"]["rotation"]["selection"].update(adopted="psyche_v01"), "adopts no rotation model"),
    (lambda c, b: b["psyche"]["rotation"]["selection"]["candidates"].pop(), "candidates must be"),
    (lambda c, b: b["psyche"]["rotation"]["selection"]["candidates"][1].update(epoch=""), "each candidate needs"),
    (lambda c, b: b["psyche"]["rotation"].update(source="shepard2021"), "needs an official kernel"),
    (lambda c, b: b["ryugu"]["rotation"].update(source="ryugu_coord_doc"), "needs an official kernel"),
    (lambda c, b: b["eris"]["with_external_files"].update(outcome="position_and_rotation"), "do not fit the outcome"),
    (lambda c, b: b["eris"]["with_external_files"].update(schematic=[]), "stays schematic"),
    (lambda c, b: b["io"]["with_external_files"].update(kernels=["pck00011"]), "must include the orbit"),
    (lambda c, b: b["io"]["size"][0].update(km=[-1]), "positive km"),
    (lambda c, b: b["io"]["size"][0].update(km=[float("nan")]), "positive km"),
    (lambda c, b: b["io"].update(size=[]), "no size entry"),
    (lambda c, b: c.update(redistribution="APPROVED"), "NOT_APPROVED"),
    (lambda c, b: c["sources"]["pck00011"].update(url="http://x"), "not https"),
    (lambda c, b: c["sources"].update(extra=copy.deepcopy(c["sources"]["pck00011"])), "extra: not used"),
    (lambda c, b: b["io"].pop("orbit"), "malformed catalogue"),
])
def test_a_broken_catalogue_is_reported(change, text):
    assert any(text in p for p in _bad(change)), _bad(change)


def test_load_refuses_a_missing_or_broken_file(tmp_path):
    with pytest.raises(SC.CatalogError):
        SC.load(tmp_path / "none.json")
    (tmp_path / "c.json").write_text("{", encoding="utf-8")
    with pytest.raises(SC.CatalogError):
        SC.load(tmp_path / "c.json")
    (tmp_path / "d.json").write_text(json.dumps({**CAT, "schema": "x"}), encoding="utf-8")
    with pytest.raises(SC.CatalogError, match="schema"):
        SC.load(tmp_path / "d.json")


def test_metadata_only_and_not_used_by_the_running_game():
    # ext_provider.py is the external-file adapter; test_sky_ext_adapter.py checks that nothing in the game uses it
    for f in (ROOT / "game").rglob("*.py"):
        if f.name not in ("source_catalog.py", "ext_provider.py"):
            src = f.read_text(encoding="utf-8")
            assert "source_catalog" not in src and "s32_source_catalog" not in src, f
    assert (ROOT / "assets" / "sky" / "s32_source_catalog.json").stat().st_size < 200_000
    assert {p.suffix for p in (ROOT / "assets" / "sky").iterdir()} == {".json"}


def test_document_table_is_the_catalogue():
    doc = (ROOT / "docs" / "m5d_s32_ephemeris_source_catalog_r1_report.md").read_text(encoding="utf-8")
    for b in CAT["bodies"]:
        row = [line for line in doc.splitlines() if line.startswith(f"| {b['name_ko']} `{b['body_id']}` |")]
        assert len(row) == 1 and f"| {b['naif_id']} |" in row[0], b["body_id"]
    for s in CAT["sources"].values():
        assert s["url"] in doc, s["url"]


KDIR = os.environ.get(ENV_KERNEL_DIR)


@pytest.mark.skipif(not KDIR or not Path(KDIR, "psyche_v01.tpc").is_file(),
                    reason=f"{ENV_KERNEL_DIR} has no psyche_v01.tpc: the mission kernel is not in the repository")
def test_psyche_numbers_match_the_real_mission_kernel():
    import hashlib

    from game.sky.naif_text import parse_text_kernel_checked
    raw = Path(KDIR, "psyche_v01.tpc").read_bytes()
    src = CAT["sources"]["psyche_v01"]["kernel"]
    assert (len(raw), hashlib.sha256(raw).hexdigest()) == (src["bytes"], src["sha256"])
    pck = parse_text_kernel_checked(raw.decode("latin-1"), "PCK")
    r = SC.body(CAT, "psyche")["rotation"]
    assert [r[k] for k in ("pole_ra", "pole_dec", "prime_meridian")] == \
        [list(pck[f"BODY2000016_{k}"]) for k in ("POLE_RA", "POLE_DEC", "PM")]
    assert [z["km"] for z in SC.body(CAT, "psyche")["size"] if z["source"] == "psyche_v01"] == \
        [list(pck["BODY2000016_RADII"])]


@pytest.mark.skipif(not KDIR or not Path(KDIR, "pck00011.tpc").is_file(),
                    reason=f"{ENV_KERNEL_DIR} not set: NAIF/JPL kernels are not in the repository")
def test_numbers_match_the_real_pck():
    from game.sky.naif_text import parse_text_kernel_checked
    from game.sky.orientation import IauModel
    pck = parse_text_kernel_checked(Path(KDIR, "pck00011.tpc").read_text(encoding="latin-1"), "PCK")
    checked = 0
    for b in CAT["bodies"]:
        n, r = b["naif_id"], b["rotation"]
        if r["source"] == "pck00011":
            assert [r[k] for k in ("pole_ra", "pole_dec", "prime_meridian")] == \
                [list(pck[f"BODY{n}_{k}"]) for k in ("POLE_RA", "POLE_DEC", "PM")]
            checked += 1
            if b["body_id"] == "pallas":  # the kernel has its rotation but no radii; the reader refuses that today
                with pytest.raises(KeyError):
                    IauModel.from_pck(pck, n)
            else:
                assert IauModel.from_pck(pck, n).pm == tuple(r["prime_meridian"])
        else:
            assert f"BODY{n}_PM" not in pck, b["body_id"]
        radii = [z["km"] for z in b["size"] if z["source"] == "pck00011"]
        assert radii == ([list(pck[f"BODY{n}_RADII"])] if f"BODY{n}_RADII" in pck else [])
    assert checked == 24


# R5: solution names and dates as the real kernels state them (segment names and "Enter SATEPHGEN" lines of the comment
# area, read from the official files size- and MD5-checked in a cloud session; the files are not in the repository).
SOLUTIONS = {
    "spk_mar099": ("mar099", "2025-05-19", ("phobos", "deimos")),
    "spk_jup365": ("jup365", "2021-01-14", ("io", "europa", "ganymede", "callisto")),
    "spk_sat441": ("sat441", "2021-12-01", ("mimas", "enceladus", "tethys", "dione", "rhea", "titan", "iapetus")),
    "spk_ura184_part3": ("ura182", "2024-05-21", ("miranda", "ariel", "umbriel", "titania", "oberon")),
    "spk_nep098_part1": ("nep098", "2026-07-07", ("triton",)),
}


def test_satellite_solutions_are_the_ones_inside_the_files_with_their_creation_dates():
    for key, (sol, made, bodies) in SOLUTIONS.items():
        src = CAT["sources"][key]
        assert src["kernel"]["released"] >= made  # a file cannot be published before its solution was made
        users = sorted(b["body_id"] for b in CAT["bodies"] if b["orbit"]["source"] == key)
        assert users == sorted(bodies)
        for name in bodies:
            o = SC.body(CAT, name)["orbit"]
            assert (o["solution"]["id"], o["solution"]["date"]) == (sol, made), name
            fitted = [s for s in o["spans"] if s["evidence"] == "fitted_unsplit"]
            assert len(fitted) == 1 and fitted[0]["to"] == made, name  # nothing after the fit is called fitted
            day_before = (date.fromisoformat(made) - timedelta(days=1)).isoformat()
            assert SC.position_evidence(SC.body(CAT, name), day_before) == "fitted_unsplit"
            assert SC.position_evidence(SC.body(CAT, name), made) == "predicted"


def test_uranus_major_moons_cite_ura182_and_keep_the_file_name_ura184_part3():
    src = CAT["sources"]["spk_ura184_part3"]
    assert src["title"] == "ura184_part-3.bsp" and src["url"].endswith("/ura184_part-3.bsp")  # the real file name stays
    assert "URA182.21" in src["reference"] and "Jacobson, R.A. and Park, R.S., 2025" in src["reference"]
    assert "AJ 169 (2), 65-82" in src["reference"] and "URA184" in src["reference"]
    assert sorted(src["kernel"]["naif_ids"]) == [701, 702, 703, 704, 705]
