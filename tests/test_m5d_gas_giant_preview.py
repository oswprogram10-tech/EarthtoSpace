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
    assert [n for n, b in c["bodies"].items() if b["rings"]] == ["saturn"]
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
    assert gg.expected_axis_ratio(0.0, 26.73, v) == pytest.approx(1.0)
    sat = gg.expected_axis_ratio(0.09796, 26.73, v)
    assert 0.90 < sat < 0.92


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
