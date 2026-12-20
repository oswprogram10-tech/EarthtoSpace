"""M5-D gas giant preview (external tool, default OFF): contract, texture lock and layer rules."""
from __future__ import annotations

import copy
import hashlib
import io
import json

import numpy as np
import pytest
from PIL import Image

from tools import m5d_gas_giant_preview as gg


def contract() -> dict:
    return gg.load_contract()


def test_contract_scope_and_forbidden_content():
    c = contract()
    assert sorted(c["bodies"]) == ["jupiter", "neptune", "saturn", "uranus"]
    assert c["scope"]["layers"] == ["body", "atmosphere", "rings", "orbit_markers"]
    joined = " ".join(c["scope"]["forbidden"])
    for word in ("province", "facilities", "ownership", "play-state", "invented rings", "substitute"):
        assert word in joined
    # R2: the four-planet concept (not gfx-prep-10) is canonical: Saturn and Uranus rings are drawn,
    # Jupiter's and Neptune's very faint concept rings are recorded separately and not drawn.
    assert sorted(n for n, b in c["bodies"].items() if b["rings"]) == ["saturn", "uranus"]
    assert c["bodies"]["saturn"]["rings"]["kind"] == "saturn_concept"
    assert c["bodies"]["uranus"]["rings"]["kind"] == "thin_set"
    for name in ("jupiter", "neptune"):
        prior = c["bodies"][name]["rings_in_prior_concept"]
        assert prior["present"] is True and prior["drawn_here"] is False and "faint" in prior["appearance"]
    assert c["provenance"]["four_planet_concept"]["drive_file"] == "M5D-Giants-Source.zip"
    assert c["provenance"]["concept_commit"] == "9df40cddd5cf63e93546be5862744a408c3c6356"


def test_atmosphere_params_match_the_concept_profiles():
    # gfx_lab/celestial.py PROFILES on origin/gfx-prep-10 (tint, specular, exponent, radius multiplier)
    concept = {
        "saturn": ((0.50, 0.39, 0.24), 0.09, 21, 1.3),
        "jupiter": ((0.42, 0.33, 0.3), 0.11, 22, 1.1),
        "uranus": ((0.15, 0.51, 0.55), 0.12, 27, 1.0),
        "neptune": ((0.12, 0.23, 0.61), 0.14, 32, 1.0),
    }
    for name, (tint, spec, expo, mult) in concept.items():
        a = contract()["bodies"][name]["atmosphere"]
        assert tuple(a["tint"]) == tint and a["specular"] == spec and a["exponent"] == expo
        assert a["marker_radius_mult"] == mult


def test_texture_slots_are_locked_and_missing_by_default():
    c = contract()
    for name in c["bodies"]:
        tex, status = gg.load_texture(name, c, None)
        assert tex is None and status["status"] == "missing"
    assert c["texture_rights"]["license"] == "CC BY 4.0"


def _jpeg(size=(2048, 1024)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (90, 80, 70)).save(buf, format="JPEG", quality=70)
    return buf.getvalue()


def test_texture_loader_rejects_anything_but_the_locked_file(tmp_path):
    c = contract()
    data = _jpeg()
    (tmp_path / "jupiter.jpg").write_bytes(data)
    tex, status = gg.load_texture("jupiter", c, tmp_path)
    assert tex is None and status["status"] == "rejected"  # not the original: SHA differs
    # The loader itself accepts a file only when size and SHA-256 both match the lock.
    locked = copy.deepcopy(c)
    locked["bodies"]["jupiter"]["texture"].update(sha256=hashlib.sha256(data).hexdigest(), bytes=len(data))
    tex, status = gg.load_texture("jupiter", locked, tmp_path)
    assert status["status"] == "used" and tex.shape == (1024, 2048, 3)
    small = _jpeg((512, 256))
    (tmp_path / "jupiter.jpg").write_bytes(small)
    locked["bodies"]["jupiter"]["texture"].update(sha256=hashlib.sha256(small).hexdigest(), bytes=len(small))
    tex, status = gg.load_texture("jupiter", locked, tmp_path)
    assert tex is None and "2048x1024" in status["reason"]


def test_contract_validation_rejects_broken_slots(tmp_path):
    bad = json.loads(gg.CONTRACT_FILE.read_text(encoding="utf-8"))
    bad["bodies"]["neptune"]["texture"]["sha256"] = "abc"
    path = tmp_path / "c.json"
    path.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(ValueError, match="sha256"):
        gg.load_contract(path)


def test_expected_axis_ratio_follows_flattening_and_obliquity():
    c = contract()
    v = c["view"]
    sat = c["bodies"]["saturn"]
    assert gg.expected_axis_ratio(dict(sat, flattening=0.0), v) == pytest.approx(1.0)
    assert 0.90 < gg.expected_axis_ratio(sat, v) < 0.92


def test_physics_and_presentation_are_separate_fields():
    c = contract()
    physical = {"jupiter": 3.13, "saturn": 26.73, "uranus": 97.77, "neptune": 28.32}
    for name, obl in physical.items():
        b = c["bodies"][name]
        assert b["obliquity_deg"] == obl
        assert "obliquity_deg" not in b["presentation"]
        assert {"pole_azimuth_deg", "screen_roll_deg"} <= set(b["presentation"])
    ur = c["bodies"]["uranus"]
    assert ur["presentation"]["pole_azimuth_deg"] != 0.0  # turned for the picture, not the physics
    # the pole really is tilted by the physical obliquity whatever the presentation azimuth
    for az in (0.0, 55.0, 140.0):
        body = dict(ur, presentation=dict(ur["presentation"], pole_azimuth_deg=az))
        pole_w = gg.rot_y(az) @ gg.rot_z(body["obliquity_deg"]) @ np.array([0.0, 1.0, 0.0])
        assert np.degrees(np.arccos(pole_w[1])) == pytest.approx(97.77)
        fr = gg.view_frames(c["view"], body)
        assert np.linalg.norm(fr["sun"]) == pytest.approx(1.0)
    bands = ur["rings"]["bands"]
    assert [b["name"] for b in bands][-1] == "epsilon" and 1.6 < bands[0]["radius_eq_radii"] < 2.1


@pytest.fixture(scope="module")
def renderer():
    try:
        r = gg.Renderer(160)
    except Exception as exc:  # no EGL on this machine
        pytest.skip(f"no standalone EGL context: {exc}")
    yield r
    r.release()


def test_render_layers_are_separate_and_deterministic(renderer):
    c = contract()
    res = gg.render_body(renderer, "saturn", c, None, 160)
    again = gg.render_body(renderer, "saturn", c, None, 160)
    for k in res["images"]:
        assert np.array_equal(np.asarray(res["images"][k]), np.asarray(again["images"][k])), k
    assert set(res["images"]) == {"body", "atmosphere", "rings", "markers", "composite"}
    ring = np.asarray(res["images"]["rings"])[..., 3]
    body = np.asarray(res["images"]["body"])[..., 3]
    assert ring.max() == 255 and body.max() == 255
    assert res["axis_ratio_measured"] == pytest.approx(res["axis_ratio_expected"], abs=0.02)
    jup = gg.render_body(renderer, "jupiter", c, None, 160)
    assert "rings" not in jup["images"]


def test_uranus_thin_ring_layer_is_back_and_opacity_is_presentation(renderer):
    c = contract()
    res = gg.render_body(renderer, "uranus", c, None, 160)
    ring = np.asarray(res["images"]["rings"])[..., 3]
    assert np.count_nonzero(ring) > 200
    assert ring.max() <= round(255 * c["bodies"]["uranus"]["presentation"]["ring_opacity"]) + 1  # translucent
    body_before = np.asarray(res["images"]["body"])
    faint = copy.deepcopy(c)
    faint["bodies"]["uranus"]["presentation"]["ring_opacity"] = 0.35
    res2 = gg.render_body(renderer, "uranus", faint, None, 160)
    ring2 = np.asarray(res2["images"]["rings"])[..., 3]
    assert ring2.max() < ring.max()
    assert np.array_equal(np.asarray(res2["images"]["body"]), body_before)  # the body does not move
    assert res2["axis_ratio_measured"] == res["axis_ratio_measured"]


def test_overview_thumbnails_come_from_the_marker_free_composite(renderer):
    c = contract()
    for name in ("saturn", "uranus"):
        res = gg.render_body(renderer, name, c, None, 160)
        reach = gg.ring_reach(c["bodies"][name])
        thumb = np.asarray(gg.overview_thumb(res, 48, reach))
        cx, cy, hx, hy = res["disc_px"]
        crop = int(max(hx, hy) * 1.15 * reach)
        box = (int(cx - crop), int(cy - crop), int(cx + crop), int(cy + crop))
        clean = np.asarray(gg.composite(res["full"], None).convert("RGBA").crop(box).resize((48, 48), Image.LANCZOS))
        assert np.array_equal(thumb, clean)
        marks = np.asarray(res["images"]["markers"].crop(box))[..., 3]
        assert marks.any()  # the old path (marked composite) would have carried these into the overview
        # the per-body screen keeps its markers: its composite differs from the clean one
        assert not np.array_equal(np.asarray(res["images"]["composite"].convert("RGB")), np.asarray(res["clean"]))


def test_markers_cannot_be_read_as_play_state(renderer):
    c = contract()
    for name in c["bodies"]:
        res = gg.render_body(renderer, name, c, None, 160)
        chk = res["markers_check"]
        assert chk["pixels"] > 0
        assert chk["max_saturation"] <= chk["limit"]
        assert chk["near_play_state_colour"] == 0
        # the marker layer draws nothing over the disc itself (no fill, no node circle)
        cx, cy, hx, hy = res["disc_px"]
        m = np.asarray(res["images"]["markers"])[..., 3]
        yy, xx = np.indices(m.shape)
        inside = (xx - cx) ** 2 + (yy - cy) ** 2 < (0.9 * min(hx, hy)) ** 2
        assert not m[inside].any(), name


def test_missing_texture_is_stamped_not_replaced(renderer):
    c = contract()
    res = gg.render_body(renderer, "neptune", c, None, 160)
    assert res["texture"]["status"] == "missing"
    body = np.asarray(res["images"]["body"].convert("RGB"), dtype=np.int32)
    cx, cy, hx, hy = (int(v) for v in res["disc_px"])
    disc = body[cy - hy // 2:cy + hy // 2, cx - hx // 2:cx + hx // 2]
    spread = disc.max(axis=2) - disc.min(axis=2)
    assert spread.max() <= 2  # neutral grey hatch, no colour invented for the body
