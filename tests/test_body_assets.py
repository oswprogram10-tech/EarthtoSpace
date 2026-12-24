"""ETS-GFX-S10-41-ASSEMBLY-01 registration: 42 IDs, 126 synthetic files, and a safe fallback for everything wrong."""

import copy
import json
import os
import subprocess
import sys
from pathlib import Path

import body_asset_fixtures as F
import numpy as np
import pytest

from game.body_assets import contract as C
from game.body_assets import registry as R
from game.body_assets.glb import GlbError, read_info
from game.body_assets.validate import Report, safe_path, validate
from game.engine1.assets import AssetStore, Provider
from game.engine1.lod import LEGACY

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import body_asset_check as T  # noqa: E402

ALL = (0, 1, 2)


@pytest.fixture(scope="module")
def pack(tmp_path_factory):
    root = tmp_path_factory.mktemp("bodies")
    return root, F.build(root)


@pytest.fixture()
def case(pack, tmp_path):
    """run(change) -> Report for a changed manifest; the shared files stay as they are."""
    root, good = pack

    def run(change=None, where=root) -> Report:
        doc = copy.deepcopy(good)
        rows = {r["body_id"]: r for r in doc["models"]}
        if change:
            change(doc, rows)
        path = tmp_path / "m.json"
        path.write_text(json.dumps(doc), encoding="utf-8")
        return validate(where, path, F.synthetic_table())

    return run


def codes(rep, body):
    return {i.code for i in rep.of(body)}


def only(rep, body, code, usable=()):
    """``body`` falls back (or keeps ``usable``) for ``code``; every other body still has all three levels."""
    assert rep.check_files(body) == usable
    assert code in codes(rep, body)
    assert all(rep.check_files(b) == ALL for b in rep.table if b != body)


# ---------------------------------------------------------------------- the 42 IDs
def test_table_is_exactly_the_42_main_ids():
    def load(p):
        return json.loads((ROOT / p).read_text(encoding="utf-8"))

    a, b, c = list(load(T.SCENE)["bodies"]), list(load(T.CATALOG)), load(T.ASTEROIDS)["bodies"]
    assert (len(a), len(b), len(c)) == (10, 27, 5)
    assert list(C.body_table()) == a + b + c and len(set(a + b + c)) == 42


def test_table_file_matches_what_main_says_now():
    doc = json.loads((ROOT / C.TABLE_PATH).read_text(encoding="utf-8"))
    assert T.build_ids({b["body_id"]: b for b in doc["bodies"]}) == doc


def test_table_leaves_unchecked_data_empty_and_holds_no_links():
    t = C.body_table()
    assert {b for b, r in t.items() if r.known} == {"jupiter", "saturn", "uranus", "neptune"}
    assert all(set(r.known) <= {0} for r in t.values())
    assert sum(r.pack == "P" for r in t.values()) == 10 and all(r.pack in ("P", None) for r in t.values())
    assert "http" not in (ROOT / C.TABLE_PATH).read_text(encoding="utf-8")
    assert not [p for p in (ROOT / "assets").rglob("*") if p.suffix.lower() in (".glb", ".gltf")]


def test_scenario_codes_are_not_body_ids(case):
    space = {"neo_bennu": "bennu", "asteroid_ceres": "ceres", "asteroid_psyche": "psyche"}
    text = (ROOT / "data/scenario_2035.json").read_text(encoding="utf-8")
    for code, body in space.items():
        assert f'"{code}"' in text and code not in C.body_table() and body in C.body_table()
        rep = case(lambda d, r, c=code, b=body: r[b].update(body_id=c))
        assert rep.check_files(body) == () and "MODEL_MISSING" in codes(rep, body)
        assert any(i.code == "ID_UNKNOWN" and code in i.text for i in rep.issues)


# ---------------------------------------------------------------------- the good case
def test_all_126_files_pass(case):
    rep = case()
    s = T.summary(rep)
    assert not rep.issues, rep.issues[:3]
    assert (s["bodies_expected"], s["files_expected"], s["files_usable"], s["bodies_complete"]) == (42, 126, 126, 42)


def test_lod_directions_are_opposite():
    assert [C.engine_level(k) for k in ALL] == [2, 1, 0] and [C.glb_lod(k) for k in ALL] == [2, 1, 0]
    for f in (C.engine_level, C.glb_lod):
        with pytest.raises(ValueError):
            f(3)


# ---------------------------------------------------------------------- one body wrong, 41 stay
@pytest.mark.parametrize("body, change, code", [
    ("moon", {"id_status": "PROPOSED"}, "ID_UNCONFIRMED"),
    ("moon", {"id_status": None}, "ID_UNCONFIRMED"),
    ("moon", {"revision_status": "SUPERSEDED"}, "MODEL_OUTDATED"),
    ("moon", {"revision_status": None}, "REVISION_UNCONFIRMED"),
    ("moon", {"pack": None}, "PACK_UNKNOWN"),
    ("moon", {"pack": "S", "metres_per_unit": 1.0}, "PACK_MISMATCH"),
    ("moon", {"metres_per_unit": None}, "UNIT_UNCONFIRMED"),
    ("moon", {"metres_per_unit": True}, "UNIT_UNCONFIRMED"),
    ("moon", {"metres_per_unit": 1.0}, "UNIT_MISMATCH"),
    ("bennu", {"metres_per_unit": 1.0e6}, "UNIT_MISMATCH"),
    ("bennu", {"pack": "M", "rights_id": "M", "metres_per_unit": 1.0e6}, "UNIT_MISMATCH"),  # the file says 1 m
    ("moon", {"axes": None}, "AXES_UNCONFIRMED"),
    ("moon", {"equatorial_radius_m": None, "representative_radius_m": None}, "RADIUS_UNCONFIRMED"),
    ("moon", {"representative_radius_m": 1737.4}, "RADIUS_MISMATCH"),  # km typed as metres
    ("saturn", {"representative_radius_m": 60268000.0}, "RADIUS_MISMATCH"),  # equatorial given as representative
    ("saturn", {"equatorial_radius_m": 58232000.0}, "RADIUS_MISMATCH"),  # representative given as equatorial
    ("oberon", {"representative_radius_m": 788900.0}, "RADIUS_MISMATCH"),  # Titania's
    ("moon", {"rights_id": None}, "RIGHTS_UNCONFIRMED"),
    ("moon", {"rights_id": "M"}, "RIGHTS_UNCONFIRMED"),  # confirmed, but for another pack
])
def test_one_bad_field_stops_only_that_body(case, body, change, code):
    only(case(lambda d, r: r[body].update(change)), body, code)


@pytest.mark.parametrize("change", [{"status": "UNCONFIRMED"}, {"status": None}, {"license_id": None}, {"credit": " "},
                                    {"third_party_doc": None}, {"third_party_doc": {"file": None, "sha256": None}}])
def test_unconfirmed_rights_stop_the_whole_pack(case, change):
    rep = case(lambda d, r: d["rights"]["S"].update(change))
    for b, ref in rep.table.items():
        s = F.pack_of(ref) == "S"
        assert rep.check_files(b) == (() if s else ALL)
        assert ("RIGHTS_UNCONFIRMED" in codes(rep, b)) == s


def test_changed_third_party_document_stops_the_pack(case):
    rep = case(lambda d, r: d["rights"]["P"]["third_party_doc"].update(sha256="0" * 64))
    assert rep.check_files("earth") == () and "RIGHTS_DOC_MISMATCH" in codes(rep, "earth")
    assert rep.check_files("io") == ALL


def test_missing_and_duplicate_rows(case):
    only(case(lambda d, r: d["models"].remove(r["io"])), "io", "MODEL_MISSING")
    only(case(lambda d, r: d["models"].append(copy.deepcopy(r["io"]))), "io", "ID_DUPLICATE")
    only(case(lambda d, r: r["io"].update(body_id=None)), "io", "MODEL_MISSING")

    def same_file(d, r):
        r["io"]["lods"][0] = dict(r["europa"]["lods"][0])

    rep = case(same_file)
    assert rep.check_files("io") == rep.check_files("europa") == () and "FILE_DUPLICATE" in codes(rep, "europa")


def test_lod_rows(case):
    def lods(d, r):
        return r["io"]["lods"]

    only(case(lambda d, r: lods(d, r).append(dict(lods(d, r)[1]))), "io", "LOD_DUPLICATE")
    only(case(lambda d, r: lods(d, r)[1].update(lod=None)), "io", "LOD_UNCONFIRMED")
    only(case(lambda d, r: lods(d, r)[1].update(lod=3)), "io", "LOD_UNCONFIRMED")
    only(case(lambda d, r: lods(d, r).pop(0)), "io", "FILE_MISSING", (1, 2))

    def swapped(d, r):
        lods(d, r)[0]["lod"], lods(d, r)[2]["lod"] = 2, 0

    only(case(swapped), "io", "LOD_MISMATCH")
    only(case(swapped), "io", "LOD_ORDER")


@pytest.mark.parametrize("change, code", [
    ({"sha256": "0" * 64}, "HASH_MISMATCH"), ({"sha256": None}, "HASH_UNCONFIRMED"),
    ({"sha256": "XY"}, "HASH_UNCONFIRMED"),
    ({"bytes": 5}, "SIZE_MISMATCH"), ({"bytes": None}, "SIZE_UNCONFIRMED"), ({"file": None}, "FILE_MISSING"),
    ({"file": "M/glb/none.glb"}, "FILE_MISSING"), ({"file": "../x.glb"}, "PATH_UNSAFE"),
    ({"file": "/etc/x.glb"}, "PATH_UNSAFE"), ({"file": "C:/x.glb"}, "PATH_UNSAFE"),
    ({"file": "a\\b.glb"}, "PATH_UNSAFE"),
    ({"file": "M/THIRD_PARTY_ASSETS.md"}, "PATH_UNSAFE")])
def test_one_bad_file_costs_one_level(case, change, code):
    only(case(lambda d, r: r["io"]["lods"][1].update(change)), "io", code, (0, 2))


def test_link_out_of_the_folder_is_refused(tmp_path):
    (tmp_path / "in").mkdir()
    (tmp_path / "out.glb").write_bytes(b"x")
    try:
        os.symlink(tmp_path / "out.glb", tmp_path / "in" / "a.glb")
    except OSError:
        pytest.skip("no permission to make links here")
    assert safe_path(tmp_path / "in", "a.glb") is None


def _swap_file(case, pack, tmp_path, body, lod, data):
    """The whole pack linked to a new folder with one other file, registered with its true size and hash."""
    root = tmp_path / "copy"
    for p in pack[0].rglob("*"):
        if p.is_file():
            q = root / p.relative_to(pack[0])
            q.parent.mkdir(parents=True, exist_ok=True)
            q.write_bytes(p.read_bytes())

    def change(d, r):
        row = r[body]["lods"][lod]
        row.update(F.write(root, row["file"], data))

    return case(change, root)


@pytest.mark.parametrize("extras, half, code", [
    ({"body": "Europa"}, 1.8215, "ID_MISMATCH"), ({"body_id": "europa"}, 1.8215, "ID_MISMATCH"),
    ({"lod": 0}, 1.8215, "LOD_MISMATCH"), ({"km_per_unit": 1}, 1.8215, "UNIT_MISMATCH"),
    ({"lod": 1}, 1821.5, "SIZE_NOT_PHYSICAL"), ({"lod": 1}, 1.5608, "SIZE_NOT_PHYSICAL")])
def test_registered_but_wrong_content_stops_the_body(case, pack, tmp_path, extras, half, code):
    rep = _swap_file(case, pack, tmp_path, "io", 1, F.model(half, 12, extras))
    only(rep, "io", code)


def test_level_nobody_confirms(case, pack, tmp_path):
    """Same triangle count as LOD0 and no note inside: nothing shows which level it is."""
    only(_swap_file(case, pack, tmp_path, "io", 1, F.model(1.8215, F.SEGMENTS[0])), "io", "LOD_UNCONFIRMED")


def test_file_other_than_the_recorded_real_one_is_outdated(pack, tmp_path):
    """With the real table, synthetic giants are not the files this project checked: LOD0 is refused."""
    (tmp_path / "m.json").write_text(json.dumps(pack[1]), encoding="utf-8")
    rep = validate(pack[0], tmp_path / "m.json")
    assert rep.check_files("saturn") == (1, 2) and "MODEL_OUTDATED" in codes(rep, "saturn")
    assert rep.check_files("earth") == ALL


# ---------------------------------------------------------------------- the manifest itself
@pytest.mark.parametrize("text, code", [
    (None, "MANIFEST_MISSING"), ("{", "MANIFEST_BROKEN"), ("[]", "MANIFEST_BROKEN"), ("null", "MANIFEST_BROKEN"),
    ('{"schema": 1, "schema": 2}', "MANIFEST_BROKEN"), ("{}", "MANIFEST_SCHEMA"), ("\udcff", "MANIFEST_BROKEN")])
def test_unreadable_manifest_stops_everything(tmp_path, text, code):
    p = tmp_path / "m.json"
    if text is not None:
        p.write_bytes(text.encode("utf-8", "surrogateescape"))
    rep = validate(tmp_path, p)
    assert [i.scope for i in rep.issues][:1] == ["manifest"] and code in {i.code for i in rep.issues}
    assert all(rep.check_files(b) == () for b in rep.table)


@pytest.mark.parametrize("change", [
    lambda d, r: d.update(assembly_id="OLD"), lambda d, r: d.update(glb_lod_order=None),
    lambda d, r: d.pop("rights"), lambda d, r: d.update(models=[1]), lambda d, r: r["io"].update(body_id=[1]),
    lambda d, r: r["io"].update(lods=None), lambda d, r: r["io"].update(pack={}),
    lambda d, r: r["io"]["lods"][0].update(sha256=[1])])
def test_wrong_header_or_types_stop_everything(case, change):
    rep = case(change)
    assert any(i.scope == "manifest" for i in rep.issues) and all(rep.check_files(b) == () for b in rep.table)


# ---------------------------------------------------------------------- GLB reader
def test_glb_reader():
    tilted = {"rotation": [0, 0, 0.3826834, 0.9238795], "scale": [2, 2, 2], "translation": [9, 0, 0]}
    info = read_info(F.model(3.0, 8, {"lod": 2}, tilted))
    assert info.triangles == 64 and info.extras == {"lod": 2}
    assert info.half_extents[0][1] == pytest.approx(6.0)
    good = F.model(1.0, 8)
    for bad in (b"", good[:-4], b"xxxx" + good[4:], F.glb({"asset": {"version": "1.0"}}), F.glb({}),
                F.model(1.0, 8, images=[{"uri": "other.png"}]), F.model(1.0, 8, buffers=[{"uri": "a.bin"}]),
                F.model(1.0, 8, nodes=[{"children": [0]}]), F.model(float("inf"), 8), F.model(1.0, 8, meshes=[])):
        with pytest.raises(GlbError):
            read_info(bad)


# ---------------------------------------------------------------------- registry
@pytest.fixture()
def env(pack, tmp_path, monkeypatch):
    table = F.synthetic_table()
    monkeypatch.setattr(C, "body_table", lambda: table)
    (tmp_path / "m.json").write_text(json.dumps(pack[1]), encoding="utf-8")
    return {C.ENV_SWITCH: "1", C.ENV_DIR: str(pack[0]), C.ENV_MANIFEST: str(tmp_path / "m.json")}


@pytest.mark.parametrize("change", [{C.ENV_SWITCH: ""}, {C.ENV_SWITCH: "0"}, {C.ENV_DIR: ""}, {C.ENV_DIR: "/nope"},
                                    {C.ENV_MANIFEST: "/nope.json"}])
def test_off_or_incomplete_setting_means_existing_view(env, change):
    reg = R.BodyAssetRegistry.from_env({**env, **change})
    assert all(reg.available(b) == (False,) * 3 and reg.model(b, 2) is None for b in C.body_table())
    assert reg.why("earth")
    assert not R.enabled({})


def test_registry_on(env):
    reg = R.BodyAssetRegistry.from_env(env)
    fine, coarse = reg.model("saturn", 2), reg.model("saturn", 0)
    assert (fine.lod, fine.level, coarse.lod, coarse.level) == (0, 2, 2, 0)
    assert reg.model("not_a_body", 2) is None and reg.model("neo_bennu", 2) is None
    assert reg.read(fine)[:4] == b"glTF" and fine.credit == "test P"
    assert reg.model("bennu", 2).metres_per_unit == 1.0 and fine.metres_per_unit == 1e6


def test_physical_and_display_size_are_separate(env):
    m = R.BodyAssetRegistry.from_env(env).model("saturn", 2)
    eq = m.display_scale(10.0, "equatorial")
    assert eq * m.equatorial_radius_m / m.metres_per_unit == pytest.approx(10.0)
    assert m.display_scale(10.0, "representative") / eq == pytest.approx(1.035, abs=0.001)
    assert m.equatorial_radius_m == 60268000.0  # drawing size changes nothing physical
    with pytest.raises(ValueError):
        R.BodyAssetRegistry.from_env(env).model("bennu", 2).display_scale(1.0, "equatorial")


def test_file_changed_after_the_check_is_dropped(env, pack, tmp_path):
    root = tmp_path / "own"
    row = next(r for r in pack[1]["models"] if r["body_id"] == "io")
    for rel in [x["file"] for x in row["lods"]] + ["M/THIRD_PARTY_ASSETS.md"]:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes((pack[0] / rel).read_bytes())
    reg = R.BodyAssetRegistry.from_env({**env, C.ENV_DIR: str(root)})
    m = reg.model("io", 2)
    f = root / row["lods"][0]["file"]
    f.write_bytes(f.read_bytes()[:-1] + b"!")
    assert reg.read(m) is None
    assert reg.available("io") == (True, True, False) and reg.model("io", 2).lod == 1


def test_fits_engine1_asset_levels_without_changing_it(env):
    reg = R.BodyAssetRegistry.from_env(env)
    off = R.BodyAssetRegistry.from_env({})
    store = AssetStore()
    store.register("io", Provider(3, lambda: reg.available("io"), lambda k: None))
    store.register("off", Provider(3, lambda: off.available("io"), lambda k: None))
    assert [store.levels("io").resolve(k) for k in ALL] == [0, 1, 2]
    assert [store.levels("off").resolve(k) for k in ALL] == [LEGACY] * 3


def test_unexpected_error_is_a_fallback(env, monkeypatch):
    reg = R.BodyAssetRegistry.from_env(env)
    monkeypatch.setattr(Report, "_files", lambda *a: 1 / 0)
    assert reg.available("io") == (False,) * 3 and "CHECK_FAILED" in reg.why("io")[-1]


# The render hook R1 (m5d/s10-body-render-hook-r1) is the registry's first and only user: the engine 1.0 files
# below, behind their own default-OFF switch ETS_M5D_BODY_RENDER (tests/test_engine1_body_models.py checks that
# nothing imports the registry while it is off). Anything else in the game must still not use it.
# ETS-M5D-INSTALLED-BODY-SYNTHETIC-R2 adds its TEST-ONLY packaged self-test build/body_slice_selftest.py (not a game module:
# imported only by build/installer_selftest.py when EARTHTOSPACE_SELFTEST_BODY_SLICE is set; tests/test_m5d_body_slice.py),
# which reads only its pinned synthetic file set through the same registry.
REGISTRY_USERS = {"game/engine1/body_mesh.py", "game/engine1/adapters/body_models.py",
                  "game/engine1/adapters/model_view.py", "build/body_slice_selftest.py"}


def test_only_the_engine_render_hook_uses_it():
    hits = {p.relative_to(ROOT).as_posix() for d in ("game", "build") for p in (ROOT / d).rglob("*.py")
            if "body_assets" in p.read_text(encoding="utf-8") and p.parent.name != "body_assets"}
    assert hits == REGISTRY_USERS, hits


# ---------------------------------------------------------------------- tool
def test_draft_confirms_nothing_and_leaves_originals_alone(pack, tmp_path, capsys):
    root = pack[0]
    before = {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in root.rglob("*")}
    out = tmp_path / "draft.json"
    assert T.main(["draft", "--root", str(root), "--out", str(out)]) == 0
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert {m["body_id"] for m in doc["models"]} == set(C.body_table())
    assert sum(len(m["lods"]) for m in doc["models"]) == 126
    assert {m["id_status"] for m in doc["models"]} == {"PROPOSED"}
    assert {r["status"] for r in doc["rights"].values()} == {"UNCONFIRMED"}
    rep = tmp_path / "report.json"
    assert T.main(["check", "--root", str(root), "--manifest", str(out), "--json", str(rep)]) == 1
    s = json.loads(rep.read_text(encoding="utf-8"))
    assert s["files_usable"] == 0 and s["bodies_fallback"] == 42
    assert str(root) not in out.read_text(encoding="utf-8") + rep.read_text(encoding="utf-8")
    with pytest.raises(SystemExit):
        T.main(["draft", "--root", str(root), "--out", str(root / "x.json")])
    assert before == {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in root.rglob("*")}
    capsys.readouterr()


def test_id_table_command_runs_alone():
    r = subprocess.run([sys.executable, "tools/body_asset_check.py", "ids"], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0 and "42 IDs, same" in r.stdout, r.stdout + r.stderr


# ====================================================================== R2
import datetime  # noqa: E402
import hashlib  # noqa: E402
import shutil  # noqa: E402


def _tree_hashes(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


# ---------------------------------------------------------------------- (1) binary content
def test_fixture_files_are_real_drawable_meshes(pack):
    """The 126 synthetic files carry vertices, triangle indices and an embedded image in their BIN chunk."""
    root, doc = pack
    n = 0
    for row in doc["models"]:
        for x in row["lods"]:
            info = read_info((root / x["file"]).read_bytes())
            assert info.triangles == F.SEGMENTS[x["lod"]] ** 2 and info.vertices > 0 and info.images == 1
            n += 1
    assert n == 126


@pytest.mark.parametrize("kind", F.CORRUPT)
def test_six_corrupt_files_r1_accepted_are_refused(kind):
    with pytest.raises(GlbError):
        read_info(F.corrupt(kind))


@pytest.mark.parametrize("kind", F.CORRUPT)
def test_corrupt_file_registered_with_its_true_hash_costs_that_body(case, pack, tmp_path, kind):
    only(_swap_file(case, pack, tmp_path, "io", 1, F.corrupt(kind)), "io", "GLB_INVALID", (0, 2))


@pytest.mark.parametrize("change", [
    lambda d, b: d["buffers"].__setitem__(0, {"byteLength": len(b)}) or b"",  # buffer without its BIN chunk
    lambda d, b: d["accessors"][0].update(count=d["accessors"][0]["count"] + 1),  # accessor past its view
    lambda d, b: d["accessors"][1].update(componentType=5126),  # float indices
    lambda d, b: d["accessors"][1].update(count=d["accessors"][1]["count"] - 1),  # not whole triangles
    lambda d, b: d["accessors"][0].update(min=[-9.0, -9.0, -9.0]),  # declared box wider than the data
    lambda d, b: d["meshes"][0]["primitives"][0]["attributes"].pop("TEXCOORD_0"),  # texture without UVs
    lambda d, b: d["images"][0].update(mimeType="image/gif"),
    lambda d, b: d["images"][0].update(bufferView=1),  # index bytes are not a PNG
    lambda d, b: d["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"].update(index=-1),
    lambda d, b: d["nodes"][0].update(children=[7]),
    lambda d, b: d.update(scene=-1),
    lambda d, b: d["bufferViews"][0].update(byteStride=6),
    lambda d, b: d["accessors"][0].update(sparse={"count": 1}),
    lambda d, b: d.update(extensionsRequired=["KHR_draco_mesh_compression"]),  # cannot be read here: refused
])
def test_more_binary_and_reference_errors(change):
    doc, blob = F.parts(1.0, 8)
    out = change(doc, blob)
    with pytest.raises(GlbError):
        read_info(F.glb(doc, out if isinstance(out, bytes) else blob))


def test_degenerate_or_nan_geometry_is_not_drawable():
    import numpy as np

    doc, blob = F.parts(1.0, 8)
    n = doc["accessors"][0]["count"]
    flat = F.glb({**doc, "accessors": [{**doc["accessors"][0], "min": [0.0] * 3, "max": [0.0] * 3},
                                       *doc["accessors"][1:]]}, b"\0" * (12 * n) + blob[12 * n:])
    nan = np.frombuffer(blob[:12 * n], "<f4").copy()
    nan[5] = np.nan
    for bad in (flat, F.glb(doc, nan.tobytes() + blob[12 * n:])):
        with pytest.raises(GlbError):
            read_info(bad)


def test_khronos_validator_agrees_when_available(tmp_path):
    """Optional: the Khronos glTF-Validator (npm, offline) on a good file and the six damaged ones. Not a game
    dependency; skipped (reported as a skip) without Node or without the package named by ETS_GLTF_VALIDATOR_DIR."""
    vdir = os.environ.get("ETS_GLTF_VALIDATOR_DIR", "")
    if not shutil.which("node") or not vdir or not (Path(vdir) / "node_modules" / "gltf-validator").is_dir():
        pytest.skip("Khronos glTF-Validator not installed here: official cross-check NOT run")
    files = {"good.glb": F.model(71.492, 24, {"lod": 0})} | {f"{k}.glb": F.corrupt(k) for k in F.CORRUPT}
    for name, data in files.items():
        (tmp_path / name).write_bytes(data)
    r = subprocess.run(["node", str(ROOT / "tools/khronos_gltf_validate.mjs"), vdir, *sorted(str(tmp_path / n)
                        for n in files)], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr
    errors = {d["file"]: d["errors"] for d in map(json.loads, r.stdout.splitlines())}
    assert errors.pop("good.glb") == 0 and len(errors) == 6 and all(v > 0 for v in errors.values())


# ---------------------------------------------------------------------- (2) rights at read time, stale references
def _own_copy(pack, tmp_path, env):
    root = tmp_path / "own"
    shutil.copytree(pack[0], root)
    return root, {**env, C.ENV_DIR: str(root)}


def test_rights_document_changed_after_the_check_stops_reading_the_pack(env, pack, tmp_path):
    root, e = _own_copy(pack, tmp_path, env)
    reg = R.BodyAssetRegistry.from_env(e)
    io, earth = reg.model("io", 2), reg.model("earth", 2)
    assert reg.read(io) is not None
    before = _tree_hashes(root)
    (root / "M/THIRD_PARTY_ASSETS.md").write_bytes(b"another text")
    assert reg.read(io) is None
    m_bodies = [b for b, ref in C.body_table().items() if F.pack_of(ref) == "M"]
    assert all(reg.available(b) == (False,) * 3 for b in m_bodies)
    assert any("RIGHTS_DOC_MISMATCH" in w for w in reg.why("europa"))
    assert reg.read(earth) is not None and reg.available("earth") == (True,) * 3  # other packs keep going
    after = _tree_hashes(root)
    assert {k for k in before if before[k] != after[k]} == {"M/THIRD_PARTY_ASSETS.md"}  # nothing else touched


def test_stale_reference_after_rights_change_is_a_safe_none(env, pack, tmp_path):
    root, e = _own_copy(pack, tmp_path, env)
    old = R.BodyAssetRegistry.from_env(e).model("io", 2)
    (root / "M/THIRD_PARTY_ASSETS.md").write_bytes(b"another text")
    new = R.BodyAssetRegistry.from_env(e)  # the M pack is blocked in the new registry: io has no model row
    assert new.model("io", 2) is None and new.read(old) is None  # R1: KeyError
    forged = R.BodyModel("not_a_body", 0, 2, 1.0, None, None, None, "")
    for ref in (forged, R.BodyModel("io", 7, 2, 1.0, None, None, None, ""), None, "io", 3):
        assert new.read(ref) is None
    assert new.model("io", True) is None and new.model(["io"], 2) is None and new.available(["io"]) == (False,) * 3


def test_manifest_changed_after_the_check_stops_everything(env, pack, tmp_path):
    reg = R.BodyAssetRegistry.from_env(env)
    m = reg.model("earth", 2)
    path = Path(env[C.ENV_MANIFEST])
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["rights"]["P"]["status"] = "REVOKED"
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert reg.read(m) is None
    assert all(reg.available(b) == (False,) * 3 for b in C.body_table())
    assert any("MANIFEST_CHANGED" in w for w in reg.why("io"))


@pytest.mark.parametrize("until, today, usable", [
    (None, None, True), ("2099-01-01", None, True), ("2020-01-01", None, False), ("01/01/2099", None, False),
    ("2030-06-30", datetime.date(2030, 6, 30), True), ("2030-06-30", datetime.date(2030, 7, 1), False)])
def test_rights_validity_date(case, until, today, usable):
    rep = case(lambda d, r: d["rights"]["S"].update(valid_until=until))
    if today is not None:
        rep.today = lambda: today
    assert (rep.check_files("bennu") == ALL) is usable and rep.check_files("earth") == ALL
    if not usable:
        assert codes(rep, "bennu") & {"RIGHTS_EXPIRED", "RIGHTS_UNCONFIRMED"}


def test_rights_expire_while_the_game_runs(env, monkeypatch):
    path = Path(env[C.ENV_MANIFEST])
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["rights"]["S"]["valid_until"] = "2040-01-01"
    path.write_text(json.dumps(doc), encoding="utf-8")
    reg = R.BodyAssetRegistry.from_env(env)
    m = reg.model("bennu", 2)
    assert reg.read(m) is not None
    reg._rep.today = lambda: datetime.date(2040, 1, 2)
    assert reg.read(m) is None and reg.available("ceres") == (False,) * 3
    assert reg.available("io") == (True,) * 3 and any("RIGHTS_EXPIRED" in w for w in reg.why("bennu"))


@pytest.mark.parametrize("change", [{"hold": "two documents"}, {"provenance": "AMBIGUOUS"}])
def test_rights_on_hold_are_never_used(case, change):
    rep = case(lambda d, r: d["rights"]["S"].update(change))
    assert rep.check_files("bennu") == () and "RIGHTS_UNCONFIRMED" in codes(rep, "bennu")
    assert rep.check_files("earth") == ALL


# ---------------------------------------------------------------------- (4) numbers too large, safe rejection
BIG = 10 ** 400


@pytest.mark.parametrize("field, value, code", [
    ("equatorial_radius_m", BIG, "RADIUS_UNCONFIRMED"), ("representative_radius_m", BIG, "RADIUS_UNCONFIRMED"),
    ("metres_per_unit", BIG, "UNIT_UNCONFIRMED"), ("metres_per_unit", -BIG, "UNIT_UNCONFIRMED"),
    ("representative_radius_m", float("inf"), "RADIUS_UNCONFIRMED")])
def test_huge_numbers_in_a_row_are_a_structured_rejection(case, field, value, code):
    def change(d, r):
        r["moon"].update({field: value})
        if field != "metres_per_unit":
            r["moon"].update({k: value for k in ("equatorial_radius_m", "representative_radius_m")})

    only(case(change), "moon", code)


@pytest.mark.parametrize("change, code", [
    ({"bytes": BIG}, "SIZE_UNCONFIRMED"), ({"lod": BIG}, "LOD_UNCONFIRMED"), ({"bytes": -BIG}, "SIZE_UNCONFIRMED")])
def test_huge_numbers_in_a_level_row(case, change, code):
    rep = case(lambda d, r: r["io"]["lods"][1].update(change))
    assert rep.check_files("io") in ((0, 2), ()) and code in codes(rep, "io")
    assert all(rep.check_files(b) == ALL for b in rep.table if b != "io")


@pytest.mark.parametrize("change", [
    lambda d, r: r["io"].update(framing_radius_m=BIG), lambda d, r: d["rights"]["P"].update(valid_until=BIG),
    lambda d, r: d["models"].append({"body_id": "io", "lods": [{"lod": BIG, "file": BIG, "sha256": BIG}]})])
def test_huge_numbers_never_raise(case, change):
    rep = case(change)  # must return a Report
    for b in rep.table:
        rep.check_files(b)


@pytest.mark.parametrize("edit", [
    lambda d: d["accessors"][0].update(min=[-BIG] * 3), lambda d: d["accessors"][0].update(count=BIG),
    lambda d: d["accessors"][0].update(byteOffset=BIG), lambda d: d["bufferViews"][0].update(byteLength=BIG),
    lambda d: d["nodes"][1].update(translation=[1e308] * 3, scale=[1e308] * 3),
    lambda d: d["nodes"][1].update(matrix=[BIG] * 16), lambda d: d["nodes"][1].update(mesh=BIG),
    lambda d: d.update(scene=BIG), lambda d: d["buffers"][0].update(byteLength=BIG)])
def test_huge_numbers_in_a_glb_are_a_glb_error(edit):
    doc, blob = F.parts(1.0, 8)
    edit(doc)
    with pytest.raises(GlbError):
        read_info(F.glb(doc, blob))


def test_check_tool_survives_a_manifest_full_of_huge_numbers(pack, tmp_path, capsys):
    doc = copy.deepcopy(pack[1])
    for row in doc["models"]:
        row.update(equatorial_radius_m=BIG, metres_per_unit=BIG)
        for x in row["lods"]:
            x.update(bytes=BIG)
    (tmp_path / "m.json").write_text(json.dumps(doc), encoding="utf-8")
    out = tmp_path / "r.json"
    assert T.main(["check", "--root", str(pack[0]), "--manifest", str(tmp_path / "m.json"), "--json", str(out)]) == 1
    assert json.loads(out.read_text(encoding="utf-8"))["files_usable"] == 0
    capsys.readouterr()


# ---------------------------------------------------------------------- (3) draft of a draft-like folder
@pytest.fixture(scope="module")
def layout(tmp_path_factory):
    root = tmp_path_factory.mktemp("draftlike")
    return root, F.draft_layout(root)


def _draft(layout, tmp_path, monkeypatch):
    table = F.synthetic_table()
    monkeypatch.setattr(C, "body_table", lambda: table)
    out = tmp_path / "draft.json"
    assert T.main(["draft", "--root", str(layout[0]), "--out", str(out)]) == 0
    return json.loads(out.read_text(encoding="utf-8")), out


def test_draft_groups_42_bodies_with_their_three_levels(layout, tmp_path, monkeypatch, capsys):
    doc, out = _draft(layout, tmp_path, monkeypatch)
    rows = doc["models"]
    assert [r["body_id"] for r in rows] == list(C.body_table())  # 42 rows in main's order, not 66
    assert doc["draft"]["files"] == 126 and doc["draft"]["unassigned_groups"] == 0 and doc["unassigned"] == []
    assert all(sorted(x["lod"] for x in r["lods"]) == [0, 1, 2] for r in rows)
    assert {r["id_match"] for r in rows} == {"exact"} and {r["id_status"] for r in rows} == {"PROPOSED"}
    assert all(r["pack"] == layout[1][r["body_id"]] for r in rows)
    assert str(layout[0]) not in out.read_text(encoding="utf-8")
    capsys.readouterr()


def test_draft_keeps_the_physical_radius_of_m_files(layout, tmp_path, monkeypatch, capsys):
    doc, _ = _draft(layout, tmp_path, monkeypatch)
    table = C.body_table()
    m = [r for r in doc["models"] if r["pack"] == "M"]
    assert len(m) == 20
    for r in m:
        ref = table[r["body_id"]]
        assert r["physical_radius_m"] == pytest.approx(ref.mean_radius_m)
        assert r["representative_radius_m"] == pytest.approx(ref.mean_radius_m) and r["equatorial_radius_m"] is None
    capsys.readouterr()


def test_draft_puts_two_s_rights_documents_on_hold(layout, tmp_path, monkeypatch, capsys):
    doc, _ = _draft(layout, tmp_path, monkeypatch)
    s, p = doc["rights"]["S"], doc["rights"]["P"]
    assert s["status"] == "UNCONFIRMED" and s["provenance"] == "AMBIGUOUS" and s["hold"]
    assert s["third_party_doc"] == {"file": None, "sha256": None}
    assert sorted(c["file"] for c in s["third_party_doc_candidates"]) == ["S/THIRD_PARTY_ASSETS.md",
                                                                        "S/docs/THIRD_PARTY_ASSETS.md"]
    assert p["provenance"] == "SINGLE" and p["third_party_doc"]["file"] == "P/THIRD_PARTY_ASSETS.md"
    assert {r["status"] for r in doc["rights"].values()} == {"UNCONFIRMED"}
    capsys.readouterr()


def _fill(doc, rights=("P", "M")):
    """What a person does after checking: confirm IDs, revision, axes and the rights of ``rights``."""
    for r in doc["models"]:
        r.update(id_status=C.CONFIRMED, revision_status="CURRENT", axes=C.AXES)
    for p in rights:
        doc["rights"][p].update(status=C.CONFIRMED, license_id="TEST", credit=f"test {p}")
    return doc


def test_draft_is_unusable_until_filled_and_s_stays_held(layout, tmp_path, monkeypatch, capsys):
    doc, _ = _draft(layout, tmp_path, monkeypatch)
    table = F.synthetic_table()
    path = tmp_path / "m.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert sum(len(validate(layout[0], path, table).check_files(b)) for b in table) == 0
    path.write_text(json.dumps(_fill(doc, ("P", "M", "S"))), encoding="utf-8")
    rep = validate(layout[0], path, table)
    s = [b for b in table if layout[1][b] == "S"]
    assert all(rep.check_files(b) == () and "RIGHTS_UNCONFIRMED" in codes(rep, b) for b in s)  # still on hold
    assert sum(len(rep.check_files(b)) for b in table) == 90  # P + M
    assert all("RADIUS_UNCONFIRMED" in codes(rep, b) for b in s)  # S files state no radius: none is invented
    doc["rights"]["S"].update(provenance="SINGLE", hold=None, third_party_doc={
        "file": "S/THIRD_PARTY_ASSETS.md", "sha256": hashlib.sha256(b"synthetic S rights").hexdigest()})
    for r in doc["models"]:
        if r["body_id"] in s:  # a person enters the radius from the source documents
            r["representative_radius_m"] = table[r["body_id"]].mean_radius_m
    path.write_text(json.dumps(doc), encoding="utf-8")
    rep = validate(layout[0], path, table)
    assert sum(len(rep.check_files(b)) for b in table) == 126 and not rep.issues
    capsys.readouterr()


def test_draft_lists_inexact_and_doubled_names_apart(layout, tmp_path, monkeypatch, capsys):
    root = tmp_path / "lay"
    shutil.copytree(layout[0], root)
    for k in C.GLB_LODS:
        (root / f"S/models/bennu-LOD{k}.glb").rename(root / f"S/models/101955 Bennu-LOD{k}.glb")
        shutil.copy(root / f"M/glb/io_lod{k}.glb", root / f"S/models/io-LOD{k}.glb")
    doc, _ = _draft((root, layout[1]), tmp_path, monkeypatch)
    rows = {r["body_id"]: r for r in doc["models"]}
    assert len(rows) == 42 and rows["bennu"]["id_match"] == "none" and rows["bennu"]["lods"] == []
    assert rows["io"]["id_status"] == "UNMATCHED" and rows["io"]["draft_notes"]  # not chosen between two
    un = {(u["source_name"].casefold(), u["pack"]): u for u in doc["unassigned"]}
    assert set(un) == {("101955 bennu", "S"), ("io", "M"), ("io", "S")}
    assert all(len(u["lods"]) == 3 for u in un.values())
    capsys.readouterr()


def test_draft_level_from_file_and_name_must_agree(tmp_path, monkeypatch, capsys):
    table = F.synthetic_table()
    monkeypatch.setattr(C, "body_table", lambda: table)
    root = tmp_path / "r"
    F.write(root, "M/glb/io_lod1.glb", F.model(1.8215, 12, {"body": "Io", "lod": 2}))
    doc = T.draft_manifest(root)
    io = next(r for r in doc["models"] if r["body_id"] == "io")
    assert io["lods"][0]["lod"] is None and "differ" in io["lods"][0]["named_by"]
    capsys.readouterr()


# ====================================================================== R3
# ---------------------------------------------------------------------- (1) receipts: issuer, generation, fingerprint
import dataclasses  # noqa: E402

YES = (True,) * 3


def test_a_receipt_is_only_good_at_the_registry_that_issued_it(env):
    a, b = R.BodyAssetRegistry.from_env(env), R.BodyAssetRegistry.from_env(env)  # the same folder, twice
    ra, rb = a.model("io", 2), b.model("io", 2)
    assert a.read(ra) is not None and b.read(rb) is not None
    assert ra.fingerprint == rb.fingerprint and ra.issuer != rb.issuer  # the same file, two issuers
    assert a.read(rb) is None and b.read(ra) is None
    assert a.available("io") == YES and b.available("io") == YES  # a foreign receipt takes nothing away
    assert a.model("io", 2) == ra  # issued again: the same receipt


@pytest.mark.parametrize("change", [
    {"lod": 1}, {"level": 1}, {"lod": 1, "level": 1}, {"lod": 2, "level": 2}, {"metres_per_unit": 1.0},
    {"credit": "someone else"}, {"equatorial_radius_m": 1.0}, {"representative_radius_m": 1.0},
    {"framing_radius_m": 9e9}, {"body_id": "europa"}, {"issuer": ""}, {"generation": 99}, {"generation": -1},
    {"fingerprint": "0" * 64}, {"level": True}, {"level": 7}, {"lod": None}])
def test_a_changed_receipt_reads_nothing_and_drops_nothing(env, change):
    reg = R.BodyAssetRegistry.from_env(env)
    good = reg.model("io", 2)
    assert reg.read(dataclasses.replace(good, **change)) is None
    assert reg.available("io") == YES and reg.available("europa") == YES and reg.read(good) is not None


def test_level_and_lod_must_belong_together(env):
    reg = R.BodyAssetRegistry.from_env(env)
    fine, coarse = reg.model("io", 2), reg.model("io", 0)
    assert (fine.lod, fine.level, coarse.lod, coarse.level) == (0, 2, 2, 0)
    assert reg.read(dataclasses.replace(fine, lod=coarse.lod)) is None  # LOD2 bytes for a "finest" receipt
    assert reg.read(dataclasses.replace(fine, level=coarse.level, lod=fine.lod)) is None


# R4: False == 0 == 0.0 and True == 1 == 1.0, so an equal number of another type is not the issued one
ODD = [False, True, 0.0, 1.0, 2.0, -1, 3, 10**30, -10**30, float("nan"), float("inf"), "0", None, np.int64(0), np.int64(1)]


@pytest.mark.parametrize("generation", [0, 1])
@pytest.mark.parametrize("name", ["lod", "level", "generation"])
def test_a_number_of_another_type_or_out_of_range_reaches_no_file_and_drops_nothing(env, monkeypatch, name, generation):
    reg = R.BodyAssetRegistry.from_env(env)
    rep = reg._rep
    assert reg.available("io") == YES
    if generation:
        rep.drop("io", 99)  # no level has this LOD: only the generation moves on
    good = [reg.model("io", k) for k in range(3)]
    assert [m.generation for m in good] == [generation] * 3 and len({m.lod for m in good}) == 3
    before = (dict(rep.usable), dict(rep.epoch), list(rep.issues))
    calls = []
    with monkeypatch.context() as patch:
        patch.setattr(rep, "read", lambda *a: calls.append(("read", a)))
        patch.setattr(rep, "drop", lambda *a: calls.append(("drop", a)))
        for m in good:
            for odd in ODD:
                assert reg.read(dataclasses.replace(m, **{name: odd})) is None, (m.level, odd)
    assert calls == [] and before == (rep.usable, rep.epoch, rep.issues)
    assert reg.available("io") == YES and [reg.model("io", k) for k in range(3)] == good
    assert all(reg.read(m)[:4] == b"glTF" for m in good)  # the issued receipts are as good as before


@pytest.mark.parametrize("change", [{"generation": False}, {"generation": 0.0}, {"lod": False}, {"lod": 0.0}])
def test_the_windows_review_cases_of_r3(env, change):
    reg = R.BodyAssetRegistry.from_env(env)
    fine = reg.model("io", 2)
    assert (fine.lod, fine.generation) == (0, 0)
    assert dataclasses.replace(fine, **change) == fine  # equal, and still not the receipt
    assert reg.read(dataclasses.replace(fine, **change)) is None
    assert reg.available("io") == YES and reg.read(fine) is not None


def test_a_hand_made_or_subclassed_receipt_is_refused(env):
    reg = R.BodyAssetRegistry.from_env(env)
    good = reg.model("io", 2)

    class Fake(R.BodyModel):
        pass

    assert reg.read(Fake(**good.__dict__)) is None
    assert reg.read(R.BodyModel(*[getattr(good, f.name) for f in dataclasses.fields(good)][:8])) is None


def test_an_older_receipt_is_stale_once_its_body_changed(env, pack, tmp_path):
    root, e = _own_copy(pack, tmp_path, env)
    reg = R.BodyAssetRegistry.from_env(e)
    lod0, lod2, other = reg.model("io", 2), reg.model("io", 0), reg.model("europa", 2)
    row = next(r for r in pack[1]["models"] if r["body_id"] == "io")
    (root / next(x for x in row["lods"] if x["lod"] == 2)["file"]).write_bytes(b"changed")
    assert reg.read(lod2) is None  # the file changed: LOD2 is taken away, io's generation moves on
    assert reg.available("io") == (False, True, True)
    assert reg.read(lod0) is None  # issued before the change: stale, although LOD0 itself is fine
    new = reg.model("io", 2)
    assert new.generation > lod0.generation and reg.read(new) is not None
    assert reg.read(other) is not None  # other bodies keep their receipts


# ---------------------------------------------------------------------- (2) a change while the file is being read
def _while_reading(monkeypatch, root, action):
    """Run ``action`` right after a model file under ``root`` was read (between the two checks of a read)."""
    real = Path.read_bytes
    done = []

    def read_bytes(self):
        data = real(self)
        if self.suffix == ".glb" and Path(self).resolve().is_relative_to(root.resolve()) and not done:
            done.append(self.name)
            action()
        return data

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    return done


def _ready(env, pack, tmp_path):
    root, e = _own_copy(pack, tmp_path, env)
    reg = R.BodyAssetRegistry.from_env(e)
    for b in C.body_table():  # every level checked before the race starts
        reg.available(b)
    return root, e, reg


def test_no_change_while_reading_returns_the_bytes(env, pack, tmp_path, monkeypatch):
    root, _, reg = _ready(env, pack, tmp_path)
    m = reg.model("io", 2)
    done = _while_reading(monkeypatch, root, lambda: None)
    assert reg.read(m) is not None and done  # the control: the hook ran and nothing was refused


def test_rights_document_changed_while_reading(env, pack, tmp_path, monkeypatch):
    root, _, reg = _ready(env, pack, tmp_path)
    m = reg.model("io", 2)
    done = _while_reading(monkeypatch, root, lambda: (root / "M/THIRD_PARTY_ASSETS.md").write_bytes(b"other"))
    assert reg.read(m) is None and done
    assert reg.available("europa") == (False,) * 3 and reg.available("earth") == YES
    assert {"RIGHTS_DOC_MISMATCH", "CHANGED_WHILE_READING"} <= codes(reg._rep, "io")


def test_manifest_changed_while_reading(env, pack, tmp_path, monkeypatch):
    root, e, reg = _ready(env, pack, tmp_path)
    m = reg.model("earth", 2)
    path = Path(e[C.ENV_MANIFEST])
    done = _while_reading(monkeypatch, root, lambda: path.write_text(path.read_text(encoding="utf-8") + " ",
                                                                      encoding="utf-8"))
    assert reg.read(m) is None and done
    assert all(reg.available(b) == (False,) * 3 for b in C.body_table())


def test_rights_expired_while_reading(env, pack, tmp_path, monkeypatch):
    root, e, _ = _ready(env, pack, tmp_path)
    path = Path(e[C.ENV_MANIFEST])
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["rights"]["S"]["valid_until"] = "2040-01-01"
    path.write_text(json.dumps(doc), encoding="utf-8")
    reg = R.BodyAssetRegistry.from_env(e)
    day = [datetime.date(2040, 1, 1)]
    reg._rep.today = lambda: day[0]
    m = reg.model("bennu", 2)
    done = _while_reading(monkeypatch, root, lambda: day.__setitem__(0, datetime.date(2040, 1, 2)))
    assert reg.read(m) is None and done and "RIGHTS_EXPIRED" in codes(reg._rep, "bennu")


def test_level_taken_away_while_reading(env, pack, tmp_path, monkeypatch):
    root, _, reg = _ready(env, pack, tmp_path)
    m = reg.model("io", 2)
    done = _while_reading(monkeypatch, root, lambda: reg._rep.drop("io", 1))  # e.g. another reader's failure
    assert reg.read(m) is None and done and "CHANGED_WHILE_READING" in codes(reg._rep, "io")


# ---------------------------------------------------------------------- (3) km -> m without overflow, strict JSON
@pytest.mark.parametrize("value, metres", [
    (1.5, 1500.0), (1, 1000.0), (1e305, 1e308), (1e306, None), (BIG, None), (float("inf"), None),
    (float("nan"), None), (0, None), (-3.0, None), (True, None), ("1", None), (None, None)])
def test_km_to_m_is_finite_and_positive_or_none(value, metres):
    from game.body_assets.validate import km_to_m

    assert km_to_m(value) == metres


@pytest.mark.parametrize("extras, problem", [
    ({"km_per_unit": 1e306}, "km_per_unit"), ({"km_per_unit": BIG}, "km_per_unit"),
    ({"m_per_unit": float("inf")}, "m_per_unit"), ({"km_per_unit": 0}, "km_per_unit"),
    ({"km_per_unit": 1000.0}, ""), ({"km_per_unit": "1000"}, ""), ({}, "")])
def test_unit_problem(extras, problem):
    from game.body_assets.validate import embedded_unit, unit_problem

    assert unit_problem(extras).startswith(problem) and (problem == "") == (unit_problem(extras) == "")
    if problem:
        assert embedded_unit(extras) is None


def test_a_file_with_an_unusable_unit_falls_back(env, pack, tmp_path):
    root, e = _own_copy(pack, tmp_path, env)
    path = Path(e[C.ENV_MANIFEST])
    doc = json.loads(path.read_text(encoding="utf-8"))
    row = next(r for r in doc["models"] if r["body_id"] == "moon")
    x = row["lods"][0]
    big = C.body_table()["moon"].mean_radius_m / 1e6
    x.update(F.write(root, x["file"], F.model(big, F.SEGMENTS[x["lod"]], {"lod": x["lod"], "km_per_unit": 1e306})))
    path.write_text(json.dumps(doc), encoding="utf-8")
    rep = validate(root, path)
    only(rep, "moon", "UNIT_INVALID")  # (Report.check_files answers LODs: ALL)
    assert T.summary(rep)["bodies_fallback"] == 1


def _strict(text):
    def no(c):
        raise ValueError(f"non-standard JSON constant {c}")

    return json.loads(text, parse_constant=no)


def test_draft_refuses_non_finite_numbers_clearly(tmp_path, monkeypatch, capsys):
    table = F.synthetic_table()
    monkeypatch.setattr(C, "body_table", lambda: table)
    root = tmp_path / "r"
    r = table["io"].mean_radius_m / 1e6
    bad = {"body": "Io", "km_per_unit": 1e306, "physical_radius_km": 1e306, "mean_km": BIG,
           "equatorial_km": float("nan"), "fit_radius_km": float("inf"), "temporary_key": float("nan")}
    for k in C.GLB_LODS:
        F.write(root, f"M/glb/io_lod{k}.glb", F.model(r, F.SEGMENTS[k], {**bad, "lod": k}))
    out = tmp_path / "draft.json"
    assert T.main(["draft", "--root", str(root), "--out", str(out)]) == 0
    doc = _strict(out.read_text(encoding="utf-8"))  # strict JSON: no NaN, no Infinity
    io = next(x for x in doc["models"] if x["body_id"] == "io")
    for f in ("metres_per_unit", "physical_radius_m", "representative_radius_m", "equatorial_radius_m",
              "framing_radius_m", "source_key"):
        assert io[f] is None, f
    notes = " ".join(io["draft_notes"])
    for k in ("km_per_unit", "physical_radius_km", "mean_km", "equatorial_km", "fit_radius_km", "temporary_key"):
        assert k in notes, k
    assert io["id_status"] == "PROPOSED" and len(io["lods"]) == 3
    capsys.readouterr()


def test_writing_a_non_finite_number_is_refused_and_writes_nothing(tmp_path):
    out = tmp_path / "x.json"
    for v in (float("inf"), float("-inf"), float("nan")):
        with pytest.raises(SystemExit, match="JSON cannot carry"):
            T._write(tmp_path / "models", out, {"a": [1, {"b": v}]})
        assert not out.exists()
    T._write(tmp_path / "models", out, {"a": 1e308})
    assert _strict(out.read_text(encoding="utf-8")) == {"a": 1e308}
