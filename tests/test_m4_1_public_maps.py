"""M4-1-PUBLIC-MAIN-08/09: the era map data may ship in assets/maps/history only once its sources are cleared.

Until every BLOCK/UNKNOWN row of docs/sb05/public_map_blockers.tsv is resolved, the shipped folder must not
exist: the game then reads the git-ignored local_data folders (developer builds) and a clean checkout has no
era map data. When the folder is added, it must match its SHA-256 allowlist exactly.
"""

from __future__ import annotations

import csv

import pytest

from game.geo import map_data
from tools.check_public_maps import ROOT, REL, check, read_allow

BLOCKERS = ROOT / "docs" / "sb05" / "public_map_blockers.tsv"
DRAFT = ROOT / "docs" / "sb05" / "public_map_draft"


def _open_blockers() -> list[dict]:
    lines = [ln for ln in BLOCKERS.read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#")]
    return [r for r in csv.DictReader(lines, delimiter="\t") if r["status"] in ("BLOCK", "UNKNOWN")]


def test_map_data_is_not_shipped_while_sources_are_blocked():
    open_rows = _open_blockers()
    if open_rows:
        assert not (ROOT / REL).exists(), f"{len(open_rows)} source blockers still open: do not ship assets/maps/history"


def test_blockers_name_the_known_uncleared_sources():
    text = BLOCKERS.read_text(encoding="utf-8")
    for need in ("ODbL", "Overture", "Nominatim", "GPL-3.0", "Naissance", "Rumsey", "Approximate_Shoreline_1964"):
        assert need in text


def test_shipped_folder_matches_allowlist_exactly():
    folder = ROOT / REL
    if not folder.exists():
        pytest.skip("era map data held (see docs/sb05/public_map_blockers.tsv)")
    assert check(folder) == []
    assert len(read_allow(folder)) == 23


def test_attribution_draft_names_the_licensed_sources():
    text = (DRAFT / "ATTRIBUTION_draft.md").read_text(encoding="utf-8")
    for need in ("Natural Earth", "Cliopatria v0.2.2", "CC BY 4.0", "10.5281/zenodo.24518977", "Changes made",
                 "Terrain Tiles", "GMTED2010", "SRTM", "ETOPO1", "10.7289/V5C8276M", "GeoNames",
                 "International Boundary Commission"):
        assert need in text


def test_game_reads_shipped_data_only_when_present_or_asked(monkeypatch, tmp_path):
    monkeypatch.delenv(map_data.ENV, raising=False)
    monkeypatch.setattr(map_data, "SHIPPED", tmp_path / "absent")
    assert map_data.data_dir("display") == map_data.LOCAL / "m4_1_world_display"
    monkeypatch.setattr(map_data, "SHIPPED", tmp_path)
    assert map_data.data_dir("display") == tmp_path / "display"
    monkeypatch.setenv(map_data.ENV, "local")
    assert map_data.data_dir("bindings") == map_data.LOCAL / "m4_1_state_bindings"
    monkeypatch.setenv(map_data.ENV, "shipped")
    assert map_data.data_dir("world_1836") == tmp_path / "world_1836"


def test_loader_constants_follow_data_dir():
    # read at import time (no reload: other tests hold these modules' classes)
    import game.geo.state_bindings as sb
    import game.geo.world1836 as w
    import game.geo.world_display as wd

    assert wd.FOLDER == map_data.data_dir("display") and wd.LOCAL_FOLDER == map_data.LOCAL / "m4_1_world_display"
    assert sb.FOLDER == map_data.data_dir("bindings") and sb.LOCAL_FOLDER == map_data.LOCAL / "m4_1_state_bindings"
    assert w.DEFAULT_DIR == map_data.data_dir("world_1836") and w.LOCAL_DIR == map_data.LOCAL / "m4_1_1836_world"
