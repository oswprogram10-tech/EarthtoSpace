"""M5-D detail kit builder: GLB / embedded-house parsing and the source lock (synthetic inputs only)."""

from __future__ import annotations

import base64
import io
import json
import struct
import zipfile

import numpy as np
import pytest

from tools import m5d_detail_kit as kit


def _glb(positions, indices, color=None, factor=(1, 1, 1, 1), translation=(0, 0, 0)) -> bytes:
    pos = np.asarray(positions, dtype="<f4")
    idx = np.asarray(indices, dtype="<u2")
    nrm = np.tile(np.array([0, 1, 0], dtype="<f4"), (pos.shape[0], 1))
    blobs = [pos.tobytes(), nrm.tobytes(), idx.tobytes()]
    attrs = {"POSITION": 0, "NORMAL": 1}
    acc = [{"bufferView": 0, "componentType": 5126, "count": len(pos), "type": "VEC3"},
           {"bufferView": 1, "componentType": 5126, "count": len(pos), "type": "VEC3"},
           {"bufferView": 2, "componentType": 5123, "count": len(idx), "type": "SCALAR"}]
    if color is not None:
        col = np.asarray(color, dtype="<u2")
        blobs.append(col.tobytes())
        acc.append({"bufferView": 3, "componentType": 5123, "normalized": True, "count": len(col), "type": "VEC4"})
        attrs["COLOR_0"] = 3
    views, off = [], 0
    for b in blobs:
        views.append({"buffer": 0, "byteOffset": off, "byteLength": len(b)})
        off += (len(b) + 3) // 4 * 4
    binb = b"".join(b + b"\0" * ((4 - len(b) % 4) % 4) for b in blobs)
    j = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
         "nodes": [{"mesh": 0, "translation": list(translation)}],
         "meshes": [{"primitives": [{"attributes": attrs, "indices": 2, "material": 0}]}],
         "materials": [{"pbrMetallicRoughness": {"baseColorFactor": list(factor)}}],
         "accessors": acc, "bufferViews": views, "buffers": [{"byteLength": len(binb)}]}
    js = json.dumps(j).encode()
    js += b" " * ((4 - len(js) % 4) % 4)
    body = struct.pack("<I4s", len(js), b"JSON") + js + struct.pack("<I4s", len(binb), b"BIN\0") + binb
    return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body


def test_glb_reader_applies_node_translation_and_colour_factor():
    m = kit.read_glb(_glb([[0, 0, 0], [1, 0, 0], [0, 1, 0]], [0, 1, 2],
                          color=[[65535, 32768, 0, 65535]] * 3, factor=(0.5, 1, 1, 1), translation=(2, 0, -1)))
    assert m["idx"].tolist() == [0, 1, 2]
    assert np.allclose(m["pos"][1], [3, 0, -1])
    assert np.allclose(m["col"][0], [0.5, 32768 / 65535, 0], atol=1e-4)


def test_glb_reader_without_colour_uses_the_material_factor():
    m = kit.read_glb(_glb([[0, 0, 0], [1, 0, 0], [0, 0, 1]], [0, 1, 2], factor=(0.1, 0.2, 0.3, 1)))
    assert np.allclose(m["col"], [[0.1, 0.2, 0.3]] * 3)


def _house_html(n_tri=1) -> str:
    v = np.zeros((3, 9), dtype="<f4")
    v[:, 0:3] = [[-1, 0, -1], [1, 0, -1], [0, 2, 1]]
    v[:, 4] = 1
    v[:, 6:9] = 0.5
    entry = {"data": base64.b64encode(v.tobytes()).decode(), "index": base64.b64encode(np.array([0, 1, 2], "<u2").tobytes()).decode(),
             "bounds": [[-1, 0, -1], [1, 2, 1]], "triangles": n_tri, "sha256": "x"}
    return "<script>const exactHouses= " + json.dumps({"h": entry, "h-mid": entry}) + ";\n</script>"


def test_embedded_houses_are_parsed_as_data():
    t = kit.read_exact_houses(_house_html())
    m = kit.house_mesh(t["h"])
    assert m["pos"].shape == (3, 3) and m["idx"].tolist() == [0, 1, 2]
    assert np.allclose(m["col"], 0.5)
    with pytest.raises(ValueError):
        kit.house_mesh(kit.read_exact_houses(_house_html(n_tri=2))["h"])


def test_mismatched_zip_is_blocked_never_replaced(tmp_path, monkeypatch):
    src = {"sources": {"pack": {"file": "pack.zip", "bytes": 1, "sha256": "0" * 64}}, "blocked_sources": [],
           "models": [{"id": "m", "kind": "rock", "source": "pack", "near": "a.glb", "far": "b.glb"}]}
    p = tmp_path / "sources.json"
    p.write_text(json.dumps(src))
    monkeypatch.setattr(kit, "SOURCES", p)
    zdir = tmp_path / "zips"
    zdir.mkdir()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("a.glb", _glb([[0, 0, 0], [1, 0, 0], [0, 0, 1]], [0, 1, 2]))
        z.writestr("b.glb", _glb([[0, 0, 0], [1, 0, 0], [0, 0, 1]], [0, 1, 2]))
    (zdir / "pack.zip").write_bytes(buf.getvalue())
    man = kit.build(zdir, tmp_path / "out")
    assert man["models"] == {} and "differs from the lock" in man["blocked"]["m"]
    assert not (tmp_path / "out" / "models" / "m.npz").exists()
    data = buf.getvalue()
    src["sources"]["pack"].update(bytes=len(data), sha256=kit.sha256(data))
    p.write_text(json.dumps(src))
    man = kit.build(zdir, tmp_path / "out")
    assert list(man["models"]) == ["m"] and man["models"]["m"]["near"]["triangles"] == 1


def test_kit_sources_lock_is_complete():
    src = json.loads(kit.SOURCES.read_text(encoding="utf-8"))
    ids = [m["id"] for m in src["models"]]
    assert len(ids) == len(set(ids))
    for m in src["models"]:
        assert m["source"] in src["sources"]
        if m["kind"] == "house":
            assert m["porch_m"] > 0 and m["approach_h_m"] > 0
    for s in src["sources"].values():
        assert len(s["sha256"]) == 64 and s["bytes"] > 0
