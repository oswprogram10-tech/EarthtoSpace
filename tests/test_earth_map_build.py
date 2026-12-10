"""M4-1 earth map build tool (tools/build_earth_map.py) and the committed earth map assets."""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import build_earth_map as B  # noqa: E402

from game.geo.schema import dense_id_map, load_geo  # noqa: E402

shapefile = pytest.importorskip("shapefile")


def _box(x0, y0, x1, y1):  # clockwise ring (shapefile outer ring)
    return [[x0, y0], [x0, y1], [x1, y1], [x1, y0], [x0, y0]]


def _write_sources(src: Path, extra_feature: bool = False) -> None:
    (src / B.ADMIN1).mkdir(parents=True)
    w = shapefile.Writer(str(src / B.ADMIN1 / B.ADMIN1), shapeType=shapefile.POLYGON, encoding="utf-8")
    for name in ("adm1_code", "name", "name_ko", "adm0_a3", "region"):
        w.field(name, "C", size=40)
    w.field("latitude", "N", decimal=4)
    w.field("longitude", "N", decimal=4)
    feats = [
        ("AAA-1", "A one", "가1", "AAA", "R1", _box(-60, 0, -50, 20)),
        ("AAA-2", "A two", "가2", "AAA", "R1", _box(-50, 0, -40, 20)),
        ("AAA-3", "A three", "가3", "AAA", "", _box(-40, 0, -30, 20)),
        ("BBB-1", "B one", "나1", "BBB", "", _box(10, 0, 30, 20)),
        ("BBB-2", "B two", "나2", "BBB", "", _box(30, 0, 40, 20)),
        ("BBB-ISL", "B islet", "나섬", "BBB", "", _box(17.0, 8.0, 17.05, 8.05)),  # under the lake: no pixel left
    ]
    if extra_feature:
        feats.append(("CCC-1", "C one", "다1", "CCC", "", _box(100, -20, 110, -10)))
    for code, nm, ko, a3, reg, ring in feats:
        w.poly([ring])
        lat = (ring[0][1] + ring[1][1]) / 2
        lon = (ring[0][0] + ring[2][0]) / 2
        w.record(code, nm, ko, a3, reg, lat, lon)
    w.close()
    (src / B.LAKES).mkdir(parents=True)
    w = shapefile.Writer(str(src / B.LAKES / B.LAKES), shapeType=shapefile.POLYGON, encoding="utf-8")
    w.field("name", "C", size=20)
    w.field("name_ko", "C", size=20)
    w.field("ne_id", "N")
    w.poly([_box(14, 4, 22, 14)])
    w.record("Big lake", "큰 호수", 101)
    w.close()
    (src / B.RIVERS).mkdir(parents=True)
    w = shapefile.Writer(str(src / B.RIVERS / B.RIVERS), shapeType=shapefile.POLYLINE, encoding="utf-8")
    w.field("scalerank", "N")
    w.field("ne_id", "N")
    w.line([[[-58, 2], [-32, 18]]])
    w.record(3, 7)
    w.close()


def _seas(path: Path) -> Path:
    seas = {
        "version": 1,
        "seeds": [
            {"code": "sea.north", "name": "North", "name_ko": "북", "lat": 60.0, "lon": -100.0},
            {"code": "sea.south", "name": "South", "name_ko": "남", "lat": -60.0, "lon": 0.0},
            {"code": "sea.east", "name": "East", "name_ko": "동", "lat": 40.0, "lon": 120.0},
        ],
        "canals": [{"code": "canal.t", "name": "T", "sea_a": "sea.north", "sea_b": "sea.south", "lat": 10.0, "lon": -45.0}],
        # at 512x256 north/south share 326 boundary pixels, east/north 300 and east/south 381 (A05): with
        # this threshold only east/south is open sea, so the canal joins two seas that are not linked
        "open_sea_min_contact_px": 330,
    }
    path.write_text(json.dumps(seas), encoding="utf-8")
    return path


def _build(tmp: Path, src: Path, out: str, registry: Path) -> dict:
    return B.build(src, tmp / out, registry, _seas(tmp / "seas.json"), None, width=512, height=256,
                   target_states=3, lake_min_px=4)


def _digest(folder: Path) -> dict[str, str]:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.iterdir())}


def test_synthetic_build_meets_the_contract(tmp_path):
    src = tmp_path / "src"
    _write_sources(src)
    stats = _build(tmp_path, src, "out", tmp_path / "reg.json")
    geo, uid_map = load_geo(tmp_path / "out")  # contract check (also run inside build)
    assert stats["land"] == 6 and stats["sea"] == 3 and stats["lake"] == 1
    assert stats["zero_pixel_fixed"] >= 1  # the islet got its label pixel
    land = geo.province_kind == 0
    assert np.all(geo.province_state_idx[land] >= 0)
    assert len(geo.state_codes) <= 3 + 1  # budget per country, at least one state each
    # neighbours symmetric (checked by parse_geo) and AAA-1 touches AAA-2
    codes = list(geo.province_codes)
    a1, a2 = codes.index("AAA-1"), codes.index("AAA-2")
    assert a2 in geo.neighbor_idx[geo.neighbor_ptr[a1]: geo.neighbor_ptr[a1 + 1]].tolist()
    # the lake sits inside BBB-1 and is its own province
    lake_d = int(np.flatnonzero(geo.province_kind == 2)[0])
    assert (dense_id_map(uid_map, geo) == lake_d).sum() >= 4
    # canal joins two sea provinces and records land under it
    canal = geo.canals[0]
    assert canal["land_province_uids"]
    # A05: only boundaries at least open_sea_min_contact_px long are open sea
    sea_code = {int(u): c for u, c in zip(geo.province_uid, geo.province_codes, strict=True)}
    assert [(sea_code[ln["a"]], sea_code[ln["b"]], ln["kind"]) for ln in geo.sea_links] == [
        ("sea.east", "sea.south", "open_sea")]
    raw = json.loads((tmp_path / "out" / "earth_geo.json").read_text(encoding="utf-8"))
    assert raw["source"]["state_grouping"] == "auto_modern_admin1_v1"


def test_build_is_byte_deterministic(tmp_path):
    src = tmp_path / "src"
    _write_sources(src)
    reg = tmp_path / "reg.json"
    _build(tmp_path, src, "out1", reg)
    reg2 = tmp_path / "reg2.json"
    shutil.copy(reg, reg2)
    _build(tmp_path, src, "out2", reg)
    _build(tmp_path, src, "out3", reg2)
    assert _digest(tmp_path / "out1") == _digest(tmp_path / "out2") == _digest(tmp_path / "out3")


def test_registry_keeps_uids_when_data_changes(tmp_path):
    src = tmp_path / "src"
    _write_sources(src)
    reg = tmp_path / "reg.json"
    _build(tmp_path, src, "out1", reg)
    before = json.loads(reg.read_text(encoding="utf-8"))["codes"]
    src2 = tmp_path / "src2"
    _write_sources(src2, extra_feature=True)
    _build(tmp_path, src2, "out2", reg)
    after = json.loads(reg.read_text(encoding="utf-8"))["codes"]
    assert all(after[c] == u for c, u in before.items())
    land_uids = [u for c, u in before.items() if not c.startswith(("sea.", "lake.", "inland_water."))]
    assert after["CCC-1"] == max(land_uids) + 1


def test_committed_earth_map_assets():
    folder = ROOT / "assets" / "maps" / "earth"
    geo, uid_map = load_geo(folder)  # contract + SHA-256 of the ID map
    kinds = np.bincount(geo.province_kind, minlength=3)
    assert kinds[0] >= 4000
    # design v4.1 9.2 asks for about 40-50 sea nodes; A05 added Marmara, Azov and the Iberian Atlantic
    # (49 -> 52) so the Turkish straits, Kerch and Gibraltar are real links. Reported as a design gap.
    assert 40 <= kinds[1] <= 52
    assert {"sea.marmara", "sea.azov", "sea.iberian_atlantic"} <= set(geo.province_codes)
    assert {ln["code"] for ln in geo.sea_links if ln["kind"] == "strait"} >= {
        "strait.bosporus", "strait.dardanelles", "strait.kerch", "strait.bab_el_mandeb"}
    assert 450 <= len(geo.state_codes) <= 600
    assert {c["code"] for c in geo.canals} == {"canal.suez", "canal.panama"}
    raw = json.loads((folder / "earth_geo.json").read_text(encoding="utf-8"))
    for m in raw["masks"].values():
        assert hashlib.sha256((folder / m["file"]).read_bytes()).hexdigest() == m["sha256"]
    ledger = json.loads((ROOT / "assets" / "manifest" / "earth_assets.json").read_text(encoding="utf-8"))
    for o in ledger["outputs"]:
        p = ROOT / "assets" / "maps" / o["file"]
        assert hashlib.sha256(p.read_bytes()).hexdigest() == o["output_sha256"]
    assert all(s["license_id"] == "public-domain" for s in ledger["sources"])
    # registry covers every province uid and never reuses one
    reg = json.loads((ROOT / "data" / "geo" / "province_uid_registry.json").read_text(encoding="utf-8"))
    assert set(geo.province_uid.tolist()) <= set(reg["codes"].values())
    assert len(set(reg["codes"].values())) == len(reg["codes"])


def test_straits_are_checked_against_the_built_map(tmp_path):
    """A05: a strait links two seas only if its location is next to water of both."""
    src = tmp_path / "src"
    _write_sources(src)
    seas = json.loads(_seas(tmp_path / "seas.json").read_text(encoding="utf-8"))
    seas["straits"] = [{"code": "strait.t", "name": "T", "sea_a": "sea.north", "sea_b": "sea.east",
                        "lat": 60.0, "lon": -100.0}]  # deep in sea.north, far from sea.east
    (tmp_path / "bad.json").write_text(json.dumps(seas), encoding="utf-8")
    with pytest.raises(SystemExit, match="strait.t"):
        B.build(src, tmp_path / "out", tmp_path / "reg.json", tmp_path / "bad.json", None, width=512, height=256,
                target_states=3, lake_min_px=4)
