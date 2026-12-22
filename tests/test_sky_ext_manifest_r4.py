"""R4 (independent Windows review of 2732377): what the R3 manifest check still let through.

* dates: ``2100-14-77``, ``1836-01-01junk`` and a reversed SPKSUB range were accepted; the SPKSUB range was not tied
  to the game window nor to what the pinned file really covers;
* catalogue: an all-zero SHA-256 or commit was accepted, and the SHA-256 was never compared with the catalogue the
  adapter actually read, so a valid subset opened under a manifest that pointed at no catalogue at all.

Every test here failed on R3 (2732377). Synthetic files only.
"""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import test_sky_ext_adapter as A  # noqa: E402
import test_sky_ext_manifest as X  # noqa: E402

from game.sky import ext_manifest as M  # noqa: E402
from game.sky import source_catalog as SC  # noqa: E402
from game.sky.provider import SkyDataUnavailable  # noqa: E402
from game.sky.timescale import RANGE_END_ET, RANGE_START_ET  # noqa: E402

plu = X.plu  # the synthetic plu060 set: (folder, catalogue, source segments)
SHIPPED, DERIV = M.load(), X.DERIV
LAST = float(np.nextafter(RANGE_END_ET, -np.inf))


def recipe(begin, end, man=None):
    man = copy.deepcopy(SHIPPED if man is None else man)
    man["files"][DERIV]["recipe"].update(begin_tdb=begin, end_tdb=end)
    return man


# ------------------------------------------------------------------------------------------------------ dates
BAD_DAYS = ["2100-14-77", "1836-01-01junk", "1836-02-30", "1836-1-1", "18360101", " 1836-01-01", "1836-01-01T00:00",
            "1836-01-01\n", "", "１８３６-01-01", 1836, None]


@pytest.mark.parametrize("day", BAD_DAYS[:-1])
@pytest.mark.parametrize("end", [False, True])
def test_a_spksub_date_must_be_an_exact_iso_day(day, end):
    man = recipe("1836-01-01", day) if end else recipe(day, "2101-01-01")
    assert any("exact ISO date" in p for p in M.problems(man, SC.load())), M.problems(man, SC.load())


@pytest.mark.parametrize("begin,end,word", [
    ("2199-12-31", "1800-01-02", "before"),  # reversed
    ("2000-01-01", "2000-01-01", "before"),  # empty
    ("1836-01-01", None, "both or neither"),
    (None, "2101-01-01", "both or neither"),
    ("1836-01-02", "2101-01-01", "game window"),  # starts a day late
    ("1836-01-01", "2100-12-31", "game window"),  # half-open: must reach 2101-01-01
    ("1900-01-01", "2199-12-30", "game window")])
def test_a_spksub_range_is_ordered_and_holds_the_game_window(begin, end, word):
    man = recipe(begin, end)
    assert any(word in p for p in M.problems(man, SC.load())), M.problems(man, SC.load())


@pytest.mark.parametrize("begin,end", [("1836-01-01", "2101-01-01"), ("1800-01-02", "2199-12-30")])
def test_a_good_spksub_range_is_accepted(begin, end):
    assert M.problems(recipe(begin, end), SC.load()) == []


@pytest.mark.parametrize("field,value", [
    ("header_coverage_tdb", ["1800-01-02junk", "2199-12-30"]),
    ("header_coverage_tdb", ["2199-12-30", "1800-01-02"])])
def test_published_coverage_dates_are_exact_days_in_order(field, value):
    man = copy.deepcopy(SHIPPED)
    man["files"]["plu060.bsp"][field] = value
    assert any("exact ISO date" in p or "before" in p for p in M.problems(man, SC.load()))


def test_the_window_check_parses_days_not_strings():
    """String order is not date order for malformed days; R4 compares parsed dates only."""
    assert M.iso_day("2101-01-01") and M.iso_day("2100-14-77") is None and M.iso_day("1836-01-01junk") is None
    assert M.iso_day(True) is None and M.iso_day(b"1836-01-01") is None


# ------------------------------------------------------------------------- actual coverage of a pinned subset
def open_pinned(plu, span, begin, end):
    folder, cat, _ = plu
    raw = X.subset(X.plu_segments(dates=False, span=span))
    sub = folder.parent / f"{folder.name}_r4_{begin}_{end}"
    shutil.copytree(folder, sub, ignore=shutil.ignore_patterns("plu060.bsp"))
    (sub / DERIV).write_bytes(raw)
    return A.open_sky(sub, cat, recipe(begin, end, X.pin(SHIPPED, raw)))


@pytest.mark.parametrize("span,begin,end,ok", [
    ((RANGE_START_ET, LAST), "1836-01-01", "2101-01-01", True),  # the reviewed real file and its range
    ((RANGE_START_ET, RANGE_END_ET), "1836-01-01", "2101-01-01", True),
    ((RANGE_START_ET, LAST), "1800-01-02", "2199-12-30", False),  # the manifest claims more than the file holds
    ((RANGE_START_ET, LAST), "1836-01-01", "2101-01-02", False)])
def test_a_pinned_subset_must_really_cover_its_spksub_range(plu, span, begin, end, ok):
    with open_pinned(plu, span, begin, end) as sky:
        f = sky.files[DERIV]
        assert f.status == ("ok" if ok else "rejected"), f.detail
        if not ok:
            assert "SPKSUB range" in f.detail


# ------------------------------------------------------------------------------------------------- catalogue
@pytest.mark.parametrize("field,value", [("sha256", "0" * 64), ("commit", "0" * 40), ("sha256", "f" * 64)])
def test_a_placeholder_catalogue_reference_is_refused(field, value):
    man = copy.deepcopy(SHIPPED)
    man["catalogue"][field] = value
    assert any("placeholder" in p for p in M.problems(man, SC.load()))


def test_the_catalogue_sha256_is_compared_with_the_bytes_the_adapter_reads(plu):
    """A valid pinned subset still opens nothing when the manifest names another catalogue."""
    folder, cat, _ = plu
    raw = X.subset(X.plu_segments(dates=False, span=(RANGE_START_ET, LAST)))
    sub = folder.parent / f"{folder.name}_r4_cat"
    shutil.copytree(folder, sub, ignore=shutil.ignore_patterns("plu060.bsp"))
    (sub / DERIV).write_bytes(raw)
    man = recipe("1836-01-01", "2101-01-01", X.pin(SHIPPED, raw))
    with A.open_sky(sub, cat, man) as sky:  # bound: opens
        assert sky.files[DERIV].status == "ok"
    base = A.SimpleNamespace(spk=A.StubSpk(), kernel_dir=sub)
    good = A.synced(cat, man)
    for sha in ("0" * 64, hashlib.sha256(b"another catalogue").hexdigest()):
        bad = copy.deepcopy(good)
        bad["catalogue"]["sha256"] = sha
        with pytest.raises(SkyDataUnavailable, match="catalogue"):
            A.ExtendedSky(sub, base, A.cat_bytes(cat), bad)
    # the same catalogue with one extra space is other bytes: refused, so what is hashed is what is parsed
    spaced = A.cat_bytes(cat).replace(b'{', b'{ ', 1)
    assert json.loads(spaced) == cat
    with pytest.raises(SkyDataUnavailable, match="catalogue"):
        A.ExtendedSky(sub, base, spaced, good)


def test_a_parsed_catalogue_cannot_be_bound_and_is_refused(plu):
    folder, cat, _ = plu
    with pytest.raises(TypeError, match="bytes"):
        A.ExtendedSky(folder, A.SimpleNamespace(spk=A.StubSpk(), kernel_dir=folder), cat, A.synced(cat))


def test_the_shipped_manifest_is_bound_to_the_shipped_catalogue_bytes():
    assert SHIPPED["catalogue"]["sha256"] == hashlib.sha256(SC.CATALOG_PATH.read_bytes()).hexdigest()
    assert M.problems(SHIPPED, SC.load(), SC.CATALOG_PATH.read_bytes()) == []


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True)


def test_the_recorded_catalogue_commit_holds_exactly_those_bytes():
    """Provenance: the commit named in the manifest has the catalogue whose SHA-256 the manifest records. A shallow
    checkout (CI) fetches that one commit; if it cannot, the test fails: nothing is taken on trust."""
    c = SHIPPED["catalogue"]
    if git("cat-file", "-e", f"{c['commit']}^{{commit}}").returncode:
        fetched = git("fetch", "--no-tags", "--depth=1", "origin", c["commit"])
        assert fetched.returncode == 0, fetched.stderr.decode(errors="replace")
    shown = git("show", f"{c['commit']}:{c['path']}")
    assert shown.returncode == 0, shown.stderr.decode(errors="replace")
    assert hashlib.sha256(shown.stdout).hexdigest() == c["sha256"]
