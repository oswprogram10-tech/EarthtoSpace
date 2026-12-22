"""Strict manifest of the external orbit files: official sources, SPKSUB derivatives, HOLD and load priority.

The shipped manifest is checked against the shipped catalogue; the rest uses synthetic files (tests/sky_ext_synth.py)
whose numbers are the Horizons vectors of the adapter tests. A synthetic plu060.bsp holds Pluto and Charon (over the
whole game window) plus other pairs of the real file's header; the "SPKSUB" subset keeps the segments of 901 and 999
only, in file order, as NAIF SPKSUB does for type 2 without a time limit. No real kernel is used or downloaded.
"""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))

import sky_ext_subset_check as T  # noqa: E402
import test_sky_ext_adapter as A  # noqa: E402
from sky_ext_synth import cheb_segment, line_segment, spk_bytes  # noqa: E402

from game.sky import ext_manifest as M  # noqa: E402
from game.sky import source_catalog as SC  # noqa: E402
from game.sky.ext_provider import REASONS, tdb_day  # noqa: E402
from game.sky.provider import SkyDataUnavailable  # noqa: E402
from game.sky.timescale import RANGE_END_ET, RANGE_START_ET  # noqa: E402

DAY = 86400.0
DERIV = "plu060_901_999.bsp"
KEEP = {(901, 9), (999, 9)}
SHIPPED = M.load()
REF_FILES = json.loads((ROOT / "tests" / "data" / "sky" / "cspice_ext_reference.json").read_text(encoding="utf-8"))["files"]


LAST = float(np.nextafter(RANGE_END_ET, -np.inf))  # the last instant of the half-open window [1836, 2101)


def plu_segments(*, hole=False, extra=True, span=None, dates=True):
    """Pluto and Charon: one constant segment over the whole window, then the Horizons dates (later in the file, so
    they answer at those dates); then other pairs of the real header, which a subset must drop. ``span``: the exact
    (start, end) of the whole-window segments, as SPKSUB would cut them."""
    segs = []
    for key, n in (("pluto", 999), ("charon", 901)):
        lo = RANGE_START_ET + (400 * DAY if hole else -DAY)
        a, z = span or (lo, RANGE_END_ET + DAY)
        segs.append(cheb_segment(n, 9, [[[1.0e3 + n], [2.0e3], [-3.0e3]]], a, z - a, bounds=(a, z)))
        if dates:  # (the 1836-01-01 one reaches half a day before the window)
            segs += [line_segment(n, 9, et, p, v) for et, p, v in A.rows(key, "wrt_center")]
    if extra:
        rng = np.random.default_rng(4)
        for t, c in ((902, 9), (903, 9), (9, 0), (10, 0), (3, 0), (399, 3)):
            segs.append(cheb_segment(t, c, rng.normal(size=(2, 3, 5)) * 1e6, RANGE_START_ET, 5e9))
    return segs


def subset(segs, keep=KEEP):
    return spk_bytes([s for s in segs if (s[2], s[3]) in keep])


def pin(man: dict, raw: bytes) -> dict:
    man = copy.deepcopy(man)
    man["files"][DERIV].update(status="pinned", bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest(), hold_reason=None)
    man["files"][DERIV]["recipe"].update(begin_tdb="1836-01-01", end_tdb="2101-01-01")  # what the synthetic file holds
    return man


@pytest.fixture
def plu(tmp_path):
    """Synthetic files, plu060.bsp replaced by the whole-window version; returns (folder, catalogue, source segments)."""
    cat = A.make_files(tmp_path)
    segs = plu_segments()
    raw = spk_bytes(segs)
    (tmp_path / "plu060.bsp").write_bytes(raw)
    cat["sources"]["spk_plu060"]["kernel"].update(bytes=len(raw), md5=hashlib.md5(raw).hexdigest())
    return tmp_path, cat, segs


# ----------------------------------------------------------------------------------------- shipped manifest
def test_shipped_manifest_matches_the_catalogue_exactly():
    assert M.problems(SHIPPED, SC.load()) == []
    cat_file = ROOT / SHIPPED["catalogue"]["path"]
    assert SHIPPED["catalogue"]["sha256"] == hashlib.sha256(cat_file.read_bytes()).hexdigest()
    assert (tdb_day(RANGE_START_ET), tdb_day(RANGE_END_ET)) == M.WINDOW
    assert SHIPPED["redistribution"] == "NOT_APPROVED"
    assert set(REASONS) >= {"file_on_hold", "rotation_not_decided"}


def test_nineteen_moons_have_type2_sources_over_the_whole_window_from_known_headers():
    cat = SC.load()
    moons = [b for b in cat["bodies"] if b["orbit"]["center_naif_id"] in (4, 5, 6, 7, 8)]
    assert len(moons) == 19
    ephemeris = {}
    for b in moons:
        name = cat["sources"][b["orbit"]["source"]]["title"]
        f = SHIPPED["files"][name]
        pair = [b["naif_id"], b["orbit"]["center_naif_id"]]
        assert f["role"] == "source" and f["data_type"] == 2 and f["frame"] == 1 and f["covers_game_window"]
        assert pair in f["header_pairs"] and pair in f["used_pairs"] and f["md5"]
        # R5: the five satellite files were read whole once (cloud): size and MD5 equal, SHA-256 recorded, not pinned
        assert f["full_file"].startswith("verified 2026-12-22") and f["sha256"] is None
        assert REF_FILES[name]["sha256"] in f["full_file"]
        ephemeris[b["body_id"]] = f["relative_planetary_ephemeris"]
    assert {k for k, v in ephemeris.items() if v != "DE440"} == {"ariel", "umbriel", "titania", "oberon", "miranda", "triton"}
    assert SHIPPED["files"]["nep098_part-1.bsp"]["used_pairs"] == [[801, 8]]
    assert [8, 0] in SHIPPED["files"]["nep098_part-1.bsp"]["header_pairs"]  # carried, never used (DE442 centre)
    assert SHIPPED["files"]["plu060.bsp"]["covers_game_window"] and not SHIPPED["files"]["sb-101955-118_long.bsp"]["covers_game_window"]


def test_the_plu060_subset_is_on_hold_until_its_bytes_and_hash_are_pinned():
    f = SHIPPED["files"][DERIV]
    assert (f["role"], f["derived_from"], f["status"], f["bytes"], f["sha256"]) == ("derivative", "plu060.bsp", "hold", None, None)
    assert sorted(map(tuple, f["header_pairs"])) == sorted(KEEP) and f["hold_reason"]
    assert (f["review"]["source_mb"], f["review"]["derivative_mb"], f["review"]["epochs_compared"]) == (135.2, 25.8, 273)
    assert f["recipe"]["begin_tdb"] is None and f["recipe"]["end_tdb"] is None  # not reported: not invented


def broken(change):
    man = copy.deepcopy(SHIPPED)
    change(man["files"], man)
    return man


@pytest.mark.parametrize("change,word", [
    (lambda f, m: m.update(schema="x"), "schema"),
    (lambda f, m: f[DERIV].update(sha256="0" * 64), "carries a size or hash"),
    (lambda f, m: f[DERIV].update(status="pinned", bytes=1, sha256="0" * 64), "begin/end"),
    (lambda f, m: (f[DERIV].update(status="pinned", bytes=1, sha256="XYZ"), f[DERIV]["recipe"].update(
        begin_tdb="a", end_tdb="b")), "SHA-256"),
    (lambda f, m: f[DERIV].update(status="ready"), "status"),
    (lambda f, m: f[DERIV].update(hold_reason=""), "without a reason"),
    (lambda f, m: f[DERIV]["header_pairs"].insert(1, [902, 9]), "not the parent's pairs"),
    (lambda f, m: f[DERIV].update(derived_from="plu058.bsp"), "not a listed source"),
    (lambda f, m: f[DERIV]["recipe"].update(must_cover_tdb=["1900-01-01", "2101-01-01"]), "game window"),
    (lambda f, m: f[DERIV].update(data_type=3), "type 2"),
    (lambda f, m: f["sat441.bsp"].update(md5="0" * 32), "md5"),
    (lambda f, m: f["sat441.bsp"].update(bytes=1), "bytes"),
    (lambda f, m: f["sb-101955-118_long.bsp"].update(covers_game_window=True), "covers_game_window"),
    (lambda f, m: f["jup365.bsp"]["used_pairs"].pop(), "the catalogue needs"),
    (lambda f, m: f["jup365.bsp"]["used_pairs"].append([601, 5]), "not all in the header"),
    (lambda f, m: f["nep098_part-1.bsp"].update(relative_planetary_ephemeris="DE440"), "planetary ephemeris"),
    (lambda f, m: f.pop("mar099.bsp"), "differ from the catalogue's orbit files"),
    (lambda f, m: f["plu060.bsp"].update(full_file="whole file read"), "full_file"),
    (lambda f, m: f["plu060.bsp"].update(md5="ABC"), "md5"),
    # R3 (independent Windows review, P2): each of these used to pass
    (lambda f, m: m["anchor"].update(planetary_ephemeris="DE442"), "anchor must be"),
    (lambda f, m: m["anchor"].update(file="nep098_part-1.bsp"), "anchor must be"),
    (lambda f, m: f["plu060.bsp"].update(frame=True), "exact integers"),
    (lambda f, m: f[DERIV].update(data_type=True), "exact integers"),
    (lambda f, m: f["plu060.bsp"].update(data_type=2.0), "exact integers"),
    (lambda f, m: f["nep098_part-1.bsp"]["used_pairs"].__setitem__(0, [801.5, 8]), "exact int"),
    (lambda f, m: f["nep098_part-1.bsp"]["used_pairs"].__setitem__(0, [801.0, 8]), "exact int"),
    (lambda f, m: f["plu060.bsp"]["header_pairs"].__setitem__(4, [True, 9]), "exact int"),
    (lambda f, m: f[DERIV]["recipe"].update(bodies=[901.0, 999]), "recipe bodies must be exact integers"),
    (lambda f, m: f[DERIV]["recipe"].update(bodies=[901.5, 999]), "recipe bodies must be exact integers"),
    (lambda f, m: f[DERIV]["recipe"].update(bodies=[True, 999]), "recipe bodies must be exact integers"),
    (lambda f, m: f["nep098_part-1.bsp"]["header_pairs"].insert(7, [804, 8]), "not the published header"),
    (lambda f, m: f["plu060.bsp"]["header_pairs"].pop(5), "not the published header"),
    (lambda f, m: f["mar099.bsp"]["header_pairs"].append([401, 4]), "without repeats"),
    (lambda f, m: f["mar099.bsp"].update(header_coverage_tdb=["1600-01-01", "2600-01-03"]), "not the published"),
    (lambda f, m: f["sat441.bsp"].update(covers_game_window=1), "covers_game_window"),
    (lambda f, m: f["sat441.bsp"].update(bytes=float(f["sat441.bsp"]["bytes"])), "bytes"),
    (lambda f, m: f["sat441.bsp"].update(sha256="0" * 64), "must stay null"),
    (lambda f, m: f["sat441.bsp"].update(extra_field=1), "unknown keys"),
    (lambda f, m: f["sat441.bsp"].pop("full_file"), "missing"),
    (lambda f, m: f[DERIV]["recipe"].update(begin_tdb=1836), "recipe begin_tdb"),
    (lambda f, m: m.update(redistribution="APPROVED"), "NOT_APPROVED"),
    (lambda f, m: m.pop("anchor"), "anchor"),
    (lambda f, m: m["catalogue"].update(sha256="bb05"), "full lowercase hex"),
    (lambda f, m: f.update({"x.bsp": "not an object"}), "role None")])
def test_a_manifest_that_does_not_describe_the_files_exactly_is_refused(tmp_path, change, word):
    man = broken(change)
    assert any(word in p for p in M.problems(man, SC.load())), M.problems(man, SC.load())
    cat = A.make_files(tmp_path)
    with pytest.raises(SkyDataUnavailable, match="manifest"):
        A.ExtendedSky(tmp_path, A.SimpleNamespace(spk=A.StubSpk(), kernel_dir=tmp_path), A.cat_bytes(cat), man)


# ---------------------------------------------------------------------------------- derivative at run time
def test_a_subset_on_hold_is_never_opened(plu):
    folder, cat, _ = plu
    (folder / "plu060.bsp").unlink()
    (folder / DERIV).write_bytes(b"not even a DAF file")  # proves it is not opened
    sky = A.open_sky(folder, cat)
    assert (sky.files[DERIV].status, sky.files[DERIV].detail) == ("hold", SHIPPED["files"][DERIV]["hold_reason"])
    assert "plu060.bsp" not in sky.files
    A.assert_only(sky, {"pluto", "charon"}, "file_on_hold")


def test_a_pinned_subset_answers_bit_for_bit_like_its_source(plu):
    """Two separate folders, both open at once: the source set, and the same set with the subset instead of plu060."""
    folder, cat, segs = plu
    raw = subset(segs)
    other = folder.parent / f"{folder.name}_subset"
    shutil.copytree(folder, other, ignore=shutil.ignore_patterns("plu060.bsp"))
    (other / DERIV).write_bytes(raw)
    with A.open_sky(folder, cat) as src, A.open_sky(other, cat, pin(SHIPPED, raw)) as der:
        assert der.files[DERIV].status == "ok" and "SHA-256" in der.files[DERIV].check and "plu060.bsp" not in der.files
        times = [et for k in ("pluto", "charon") for et, _, _ in A.rows(k, "wrt_center")]
        times += np.linspace(RANGE_START_ET, RANGE_END_ET - 1e-3, 273).tolist()
        for et in times:
            for k in ("pluto", "charon"):
                a, b = src.body_state(k, et), der.body_state(k, et)
                if a.position_km is None:
                    assert (b.position_km, b.position_reason) == (None, a.position_reason)
                    continue
                for f in ("position_km", "velocity_km_s", "offset_from_center_km", "offset_from_parent_km"):
                    assert np.array_equal(getattr(a, f), getattr(b, f)), (k, et, f)
                assert b.position_source == f"{DERIV} (plu060) + de440.bsp" and b.relative_source.startswith(DERIV)


def test_with_both_files_the_source_is_used_and_the_subset_is_not(plu):
    folder, cat, segs = plu
    raw = subset(segs)
    (folder / DERIV).write_bytes(raw)
    sky = A.open_sky(folder, cat, pin(SHIPPED, raw))
    assert sky.files["plu060.bsp"].status == "ok" and sky.files[DERIV].status == "unused"
    assert sky.body_state("pluto", A.et_of(2464328.5)).position_source == "plu060.bsp (plu060) + de440.bsp"


def test_a_rejected_source_does_not_fall_back_to_the_subset(plu):
    folder, cat, segs = plu
    raw = subset(segs)
    (folder / DERIV).write_bytes(raw)
    src = bytearray((folder / "plu060.bsp").read_bytes())
    src[-3000] ^= 1
    (folder / "plu060.bsp").write_bytes(bytes(src))
    sky = A.open_sky(folder, cat, pin(SHIPPED, raw))
    assert sky.files["plu060.bsp"].status == "rejected" and sky.files[DERIV].status == "unused"
    A.assert_only(sky, {"pluto", "charon"}, "file_rejected")


@pytest.mark.parametrize("make,repin,word", [
    (lambda s: subset(s), "flip", "SHA-256"),
    (lambda s: subset(s), "size", "size"),
    (lambda s: subset(s, KEEP | {(902, 9)}), True, "lists exactly"),
    (lambda s: subset(plu_segments(hole=True)), True, "without a hole"),
    (lambda s: subset([(*x[:5], 3, x[6]) if i == 6 else x for i, x in enumerate(s)]), True, "types")])  # Charon type 3
def test_a_pinned_subset_that_differs_is_rejected(plu, make, repin, word):
    folder, cat, segs = plu
    raw = make(segs)
    man = pin(SHIPPED, raw)
    if repin == "flip":
        raw = bytearray(raw)
        raw[-200] ^= 1
        raw = bytes(raw)
    elif repin == "size":
        man["files"][DERIV]["bytes"] += 8
    (folder / "plu060.bsp").unlink()
    (folder / DERIV).write_bytes(raw)
    sky = A.open_sky(folder, cat, man)
    assert sky.files[DERIV].status == "rejected" and word in sky.files[DERIV].detail, sky.files[DERIV].detail
    A.assert_only(sky, {"pluto", "charon"}, "file_rejected")


def test_files_the_manifest_does_not_list_are_not_opened(plu):
    folder, cat, _ = plu
    (folder / "plu060.bsp").unlink()
    (folder / "plu060_subset.bsp").write_bytes(subset(plu_segments()))
    sky = A.open_sky(folder, cat)
    assert "plu060_subset.bsp" not in sky.files and sky.files["plu060.bsp"].status == "missing"
    A.assert_only(sky, {"pluto", "charon"}, "file_missing")


# ----------------------------------------------------------------------------------------------- the tool
def test_subset_tool_compares_273_epochs_bit_for_bit(plu, capsys):
    folder, _, segs = plu
    (folder / DERIV).write_bytes(subset(segs))
    r = T.compare(folder / "plu060.bsp", folder / DERIV, KEEP, 273)
    assert r["identical"] and r["epochs"] == 273 and not r["problems"]
    assert T.main(["--source", str(folder / "plu060.bsp"), "--derivative", str(folder / DERIV)]) == 1  # not the published file
    out = json.loads(capsys.readouterr().out)
    assert out["compare"]["identical"] and not out["source"]["is_the_published_file"]
    assert out["derivative"]["sha256"] == hashlib.sha256((folder / DERIV).read_bytes()).hexdigest()


def test_subset_tool_finds_one_changed_bit(plu):
    folder, _, segs = plu
    changed = [list(s) for s in segs]
    w = changed[len(A.rows("pluto", "wrt_center")) + 1]  # Charon's whole-window segment
    w[6] = w[6].copy()
    w[6][2] = np.nextafter(w[6][2], np.inf)  # first coefficient, one unit in the last place
    one_bit, extra = folder / "one_bit" / DERIV, folder / "extra_pair" / DERIV  # each variant in its own file
    for f, raw in ((one_bit, subset([tuple(s) for s in changed])), (extra, subset(segs, KEEP | {(902, 9)}))):
        f.parent.mkdir()
        f.write_bytes(raw)
    r = T.compare(folder / "plu060.bsp", one_bit, KEEP, 273)
    assert not r["identical"] and r["mismatch"] and {m["target"] for m in r["mismatch"]} == {901}
    assert 0 < max(m["max_km"] for m in r["mismatch"]) < 1e-9
    assert "expected exactly" in T.compare(folder / "plu060.bsp", extra, KEEP, 5)["problems"][0]


# --------------------------------------------------------------------------- half-open window [1836, 2101)
def test_the_window_is_half_open_everywhere():
    assert SHIPPED["files"][DERIV]["recipe"]["must_cover_interval"] == M.WINDOW_INTERVAL == "half_open"
    assert LAST == 3187252799.9999995 and RANGE_START_ET == -5175403200.0  # the reported coverage of the real subset
    assert SHIPPED["files"][DERIV]["review"]["reported_coverage_et"] == [RANGE_START_ET, LAST]
    assert SHIPPED["files"][DERIV]["status"] == "hold"  # still: the full SHA-256 was not reported


@pytest.mark.parametrize("span,ok", [
    ((RANGE_START_ET, LAST), True),  # as the reviewed Windows file: R2 refused it, asking for 2101-01-01 itself
    ((RANGE_START_ET, RANGE_END_ET), True),
    ((RANGE_START_ET, float(np.nextafter(LAST, -np.inf))), False),  # the last instant missing
    ((float(np.nextafter(RANGE_START_ET, np.inf)), LAST), False)])  # the first instant missing
def test_a_pinned_subset_must_hold_every_instant_of_the_half_open_window(plu, span, ok):
    folder, cat, segs = plu
    raw = subset(plu_segments(dates=False, span=span))
    sub = folder.parent / f"{folder.name}_span"
    shutil.copytree(folder, sub, ignore=shutil.ignore_patterns("plu060.bsp"))
    (sub / DERIV).write_bytes(raw)
    with A.open_sky(sub, cat, pin(SHIPPED, raw)) as sky:
        f = sky.files[DERIV]
        assert f.status == ("ok" if ok else "rejected"), f.detail
        if not ok:
            assert "[1836-01-01, 2101-01-01)" in f.detail
            return
        for et in (RANGE_START_ET, float(np.nextafter(RANGE_START_ET, np.inf)), LAST):
            assert sky.body_state("charon", et).position_km is not None
        for et in (RANGE_END_ET, float(np.nextafter(RANGE_START_ET, -np.inf))):
            with pytest.raises(A.SkyRangeError):  # outside the game: refused by time, not by the file
                sky.body_state("charon", et)


def test_subset_tool_checks_the_edges_of_the_half_open_window(plu):
    folder, _, segs = plu
    source = folder / "source" / "plu060.bsp"  # same layout without the Horizons dates, wider than the window
    real_like = folder / "real_like" / DERIV
    for f in (source, real_like):
        f.parent.mkdir()
    source.write_bytes(spk_bytes(plu_segments(dates=False)))
    real_like.write_bytes(subset(plu_segments(dates=False, span=(RANGE_START_ET, LAST))))
    r = T.compare(source, real_like, KEEP, 273)
    assert r["identical"] and r["window"] == "half_open" and r["compared_states"] == (273 + 3) * 2
    assert r["edges"] == {"start": RANGE_START_ET, "just_after_start": float(np.nextafter(RANGE_START_ET, np.inf)),
                          "just_before_end": LAST}
    assert r["outside_window"] == {"901": {"before_start": False, "at_end": False},
                                   "999": {"before_start": False, "at_end": False}}
    short = folder / "short" / DERIV
    short.parent.mkdir()
    short.write_bytes(subset(plu_segments(dates=False, span=(RANGE_START_ET, float(np.nextafter(LAST, -np.inf))))))
    r = T.compare(source, short, KEEP, 273)
    assert not r["identical"] and any("does not hold" in p for p in r["problems"])
