"""TEST-ONLY installed body slice (game/engine1/adapters/body_slice.py): exact file set, gate, fallbacks, native draw.

The five files are written by tools/body_slice_fixture.py into temp folders only; no model file is committed. Every
refusal must name its reason and leave every body to the existing view; OFF and every fallback draw the existing
view pixel for pixel; the game and its save do not change.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from build import installer_selftest as st
from game.body_assets import contract as C
from game.engine1 import session as SES
from game.engine1.adapters import body_slice as S
from game.engine1.adapters.body_models import ModelSource
from tools import body_slice_fixture as F
from tools import stage_body_slice_test as STG

ROOT = Path(__file__).resolve().parents[1]
GATE = {"ETS_M5D_BODY_RENDER": "1", S.ENV_SLICE: S.SLICE_ID}
GLBS = [S.LOD_FILES[k] for k in C.GLB_LODS]


@pytest.fixture()
def app(tmp_path, monkeypatch):
    """A packaged-like application folder (<install>/_internal) holding exactly the slice; the module's fixed
    application folder points at it (the folder is never taken from the environment)."""
    internal = tmp_path / "install" / "_internal"
    F.write(internal / S.SLICE_REL)
    monkeypatch.setattr(S, "APP_ROOT", internal)
    return internal


def slice_dir(app) -> Path:
    return app / S.SLICE_REL


def opened(app, **kw):
    return S.source(dict(GATE), app_root=app, **kw)


def assert_refused(ms, reason: str):
    assert isinstance(ms, S.SliceModelSource) and reason in ms.why, (reason, getattr(ms, "why", None))
    for k in range(3):
        assert ms.resolve(S.BODY, k) is None
    assert ms.levels(S.BODY).available == (False, False, False)


# ================================================================== the file set
def test_the_generator_writes_exactly_the_pinned_bytes_twice():
    a, b = F.files(), F.files()
    assert a == b and list(a) == list(S.FILES)
    assert {k: hashlib.sha256(v).hexdigest() for k, v in a.items()} == S.FILES


def test_the_generator_is_platform_proof_and_original():
    text = (ROOT / "tools" / "body_slice_fixture.py").read_text(encoding="utf-8")
    for word in ("math.sin", "math.cos", "numpy", "PIL", "zlib.compress", "random"):
        assert word not in text, word  # only + - * / sqrt in Python floats; stored deflate; nothing random
    for name, data in F.files().items():
        if name.endswith(".glb"):
            assert b"synthetic body slice (test only)" in data and S.SLICE_ID.encode() in data


def test_three_levels_finest_first_and_each_its_own_colour():
    from game.body_assets.glb import read_info
    from game.engine1.body_mesh import load_mesh

    tri = [read_info(F.glb(k)).triangles for k in C.GLB_LODS]
    assert tri == [2048, 512, 128]
    assert len({S.LOD_RGB[k] for k in C.GLB_LODS}) == 3
    for k in C.GLB_LODS:
        m = load_mesh(F.glb(k))
        assert m is not None


def test_nothing_of_the_slice_is_committed_or_staged_for_a_release():
    tracked = subprocess.run(["git", "-C", str(ROOT), "ls-files"], capture_output=True, text=True, check=True).stdout.split()
    assert not [p for p in tracked if p.lower().endswith((".glb", ".gltf"))]
    assert not [p for p in tracked if "ets-synthetic-slice" in p]
    assert not (ROOT / S.SLICE_REL).exists()
    policy = json.loads((ROOT / "build" / "release_assets_policy.json").read_text(encoding="utf-8"))
    assert "*.glb" in json.dumps(policy)  # the release policy still excludes models (unchanged)
    from tools import audit_release_payload as A

    assert ".glb" in A.FORBIDDEN_SUFFIXES and ".gltf" in A.FORBIDDEN_SUFFIXES


def test_the_module_reads_no_folder_from_the_environment():
    import ast

    tree = ast.parse((ROOT / "game" / "engine1" / "adapters" / "body_slice.py").read_text(encoding="utf-8"))
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    names = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)} | {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    assert "os" not in imported and not {"environ", "getenv", "os"} & names
    assert S.SLICE_REL == "assets/bodies/glb/ets-synthetic-slice"


# ================================================================== the gate
def test_default_off_and_the_existing_hook_untouched(app):
    assert SES._model_source({}) is None
    assert SES._model_source({S.ENV_SLICE: S.SLICE_ID}) is None  # render switch off: nothing at all
    ms = SES._model_source({"ETS_M5D_BODY_RENDER": "1"})  # no gate: the existing external path, OFF registry
    assert type(ms) is ModelSource and ms.resolve(S.BODY, 2) is None


@pytest.mark.parametrize("value", ["1", "yes", S.SLICE_ID.lower(), S.SLICE_ID + "x", "ETS-M5D-BODY-SLICE-SYNTH-02"])
def test_the_gate_must_be_the_exact_slice_id(app, value):
    assert_refused(SES._model_source({"ETS_M5D_BODY_RENDER": "1", S.ENV_SLICE: value}), S.REASON_GATE)


@pytest.mark.parametrize("name", S.EXTERNAL_ENV)
def test_the_external_folder_is_never_mixed_with_the_slice(app, tmp_path, name):
    other = tmp_path / "elsewhere"
    F.write(other)  # a valid copy elsewhere: it must not become the model root either
    env = {**GATE, name: str(other / C.MANIFEST_NAME) if name == C.ENV_MANIFEST else (str(other) if name == C.ENV_DIR else "1")}
    assert_refused(SES._model_source(env), S.REASON_MIXED)


def test_the_developer_folder_inside_the_app_is_still_refused(app):
    env = {C.ENV_SWITCH: "1", C.ENV_DIR: str(slice_dir(app)), "ETS_M5D_BODY_RENDER": "1"}
    ms = ModelSource.from_env(env, app_root=app)
    assert ms.why == "모델 폴더가 게임 폴더 안에 있음" and ms.resolve(S.BODY, 2) is None


# ================================================================== the open slice
def test_the_exact_slice_opens_with_its_registry_and_credit(app):
    assert S.check(app) == []
    ms = SES._model_source(dict(GATE))
    assert isinstance(ms, S.SliceModelSource) and ms.why == ""
    assert ms.levels(S.BODY).available == (True, True, True)
    for k in range(3):
        ref = ms.resolve(S.BODY, k)
        assert ref.lod == C.glb_lod(k) and ref.credit == S.CREDIT and ref.metres_per_unit == 1.0e6
    assert ms.credits() == {S.BODY: S.CREDIT}
    assert ms.status(S.BODY) == "등록 모델"
    for other in ("earth", "saturn", "bennu"):
        assert ms.resolve(other, 2) is None  # every other body: the existing view


def test_packaged_game_accepts_only_this_synthetic_record(app, tmp_path):
    ms = opened(app, release=True)
    assert ms.resolve(S.BODY, 2) is not None
    plain = ModelSource.from_env({C.ENV_SWITCH: "1", C.ENV_DIR: str(slice_dir(app)), "ETS_M5D_BODY_RENDER": "1"},
                                 app_root=tmp_path / "nowhere", release=True)
    assert plain.resolve(S.BODY, 2) is None and "APPROVED" in plain.status(S.BODY)  # the plain hook still needs APPROVED
    for key, value in (("redistribution", "APPROVED"), ("license_id", "CC0-1.0"), ("approval", "yes")):
        ms = opened(app, release=True)
        real = ms._pack_rights

        def changed(b, key=key, value=value, real=real):
            return {**real(b), key: value}

        ms._pack_rights = changed
        assert ms.resolve(S.BODY, 2) is None and ms.release_refusal in ms.status(S.BODY)


# ================================================================== refusals
@pytest.mark.parametrize("name", list(S.FILES))
def test_a_missing_file_is_refused(app, name):
    (slice_dir(app) / name).unlink()
    want = f"missing file: {name}" + (" (the slice's runtime manifest)" if name == C.MANIFEST_NAME else "")
    assert want in S.check(app)
    assert_refused(opened(app), want)


def test_no_folder_is_refused(app):
    shutil.rmtree(slice_dir(app))
    assert S.check(app) == [S.REASON_NO_FOLDER]
    assert_refused(opened(app), S.REASON_NO_FOLDER)


@pytest.mark.parametrize("extra", ["extra.txt", "ceres-LOD3.glb", "notes/readme.md", ".hidden"])
def test_an_extra_file_or_folder_is_refused(app, extra):
    p = slice_dir(app) / extra
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x")
    problems = S.check(app)
    assert f"unexpected file: {extra}" in problems
    if "/" in extra:
        assert "unexpected folder: notes" in problems
    assert_refused(opened(app), f"unexpected file: {extra}")


@pytest.mark.parametrize("name", list(S.FILES))
def test_one_changed_byte_is_refused(app, name):
    p = slice_dir(app) / name
    data = bytearray(p.read_bytes())
    data[len(data) // 2] ^= 0x01
    p.write_bytes(bytes(data))
    want = f"modified: {name} is not the pinned synthetic file"
    assert want in S.check(app)
    assert_refused(opened(app), want)


def test_a_case_twin_is_refused(app):
    src = slice_dir(app) / S.LOD_FILES[0]
    twin = slice_dir(app) / S.LOD_FILES[0].upper()
    twin.write_bytes(src.read_bytes())
    if len(list(slice_dir(app).iterdir())) == len(S.FILES):  # a case-insensitive file system holds one name only
        pytest.skip("case-insensitive file system: a case twin cannot exist here")
    assert any(p.startswith("found twice:") for p in S.check(app))
    assert_refused(opened(app), "found twice:")


def test_a_second_copy_next_to_the_exe_is_refused(app):
    shutil.copytree(slice_dir(app), app.parent / S.SLICE_REL)
    want = f"second copy outside the canonical place: {S.SLICE_REL} next to the EXE"
    assert S.check(app) == [want]
    assert_refused(opened(app), want)


@pytest.mark.parametrize("rel", ["assets/bodies/glb/ceres-LOD0.glb", "assets/bodies/other/model.gltf",
                                 "assets/bodies/glb/SYNTHETIC_TEST_ONLY.md"])
def test_a_copy_elsewhere_under_assets_bodies_is_refused(app, rel):
    p = app / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes((slice_dir(app) / S.LOD_FILES[0]).read_bytes())
    want = f"second copy outside the canonical place: {rel}"
    assert S.check(app) == [want]
    assert_refused(opened(app), want)


def test_a_linked_slice_folder_is_refused(app, tmp_path):
    real = tmp_path / "real_slice"
    shutil.move(str(slice_dir(app)), real)
    try:
        slice_dir(app).symlink_to(real, target_is_directory=True)
    except OSError:
        pytest.skip("no symlinks here")
    assert S.check(app) == ["the slice folder is a link or leaves the application folder"]


def _rewrite(app, monkeypatch, change):
    """Change the manifest AND pin its new bytes, so that only the entry check (not the byte check) can refuse."""
    p = slice_dir(app) / C.MANIFEST_NAME
    doc = json.loads(p.read_text(encoding="utf-8"))
    change(doc)
    data = (json.dumps(doc, indent=1, sort_keys=True) + "\n").encode()
    p.write_bytes(data)
    monkeypatch.setattr(S, "FILES", {**S.FILES, C.MANIFEST_NAME: hashlib.sha256(data).hexdigest()})


def _second_body(doc):
    row = json.loads(json.dumps(doc["models"][0]))
    row["body_id"] = "vesta"
    doc["models"].append(row)


UNAPPROVED = {
    "another body": (_second_body, "unapproved entry: models[1] is 'vesta'"),
    "the body twice": (lambda d: d["models"].append(json.loads(json.dumps(d["models"][0]))), "must have exactly one row"),
    "another pack's rights": (lambda d: d["rights"].update(P=d["rights"]["M"]), "rights must hold only 'M'"),
    "approved redistribution": (lambda d: d["rights"]["M"].update(redistribution="APPROVED"), "rights M.redistribution"),
    "a real licence": (lambda d: d["rights"]["M"].update(license_id="CC-BY-4.0"), "rights M.license_id"),
    "an approval": (lambda d: d["rights"]["M"].update(approval="APPROVED"), "rights M.approval"),
    "not test only": (lambda d: d.update(test_only=False), "slice_id/test_only"),
    "another slice": (lambda d: d.update(slice_id="X"), "slice_id/test_only"),
    "a fourth level": (lambda d: d["models"][0]["lods"].append({**d["models"][0]["lods"][0], "lod": 3}), "levels"),
    "a level renamed": (lambda d: d["models"][0]["lods"][0].update(file="x/ceres-LOD0.glb"), "levels"),
    "another pack": (lambda d: d["models"][0].update(pack="P"), "pack/rights_id"),
    "another rights doc": (lambda d: d["rights"]["M"]["third_party_doc"].update(file="OTHER.md"), "third_party_doc"),
}


@pytest.mark.parametrize("case", sorted(UNAPPROVED))
def test_an_unapproved_manifest_entry_is_refused(app, monkeypatch, case):
    change, want = UNAPPROVED[case]
    _rewrite(app, monkeypatch, change)
    problems = S.check(app)
    assert any(want in p for p in problems), problems
    assert_refused(opened(app), want)


def test_refusals_are_deterministic(app):
    (slice_dir(app) / S.LOD_FILES[1]).unlink()
    (slice_dir(app) / "zz.bin").write_bytes(b"1")
    (slice_dir(app) / "aa.bin").write_bytes(b"1")
    first = S.check(app)
    assert first == S.check(app) == ["unexpected file: aa.bin", "unexpected file: zz.bin", f"missing file: {S.LOD_FILES[1]}"]


def test_a_file_changed_after_opening_falls_back(app):
    ms = opened(app)
    assert ms.levels(S.BODY).available == (True, True, True)
    p = slice_dir(app) / S.LOD_FILES[0]
    data = bytearray(p.read_bytes())
    data[100] ^= 1
    p.write_bytes(bytes(data))
    assert ms.mesh(S.BODY, 0) is None  # the registry checks size and SHA-256 at every read
    assert ms.resolve(S.BODY, 2) is None or ms.resolve(S.BODY, 2).lod != 0


# ================================================================== the self-test bundle lines and the staging tool
def test_the_bundle_check_names_exactly_the_slice(tmp_path):
    app = tmp_path / "_internal"
    (app / "data").mkdir(parents=True)
    (app / "data" / "a.json").write_text("{}", encoding="utf-8")
    sha = hashlib.sha256(b"{}").hexdigest()
    man = tmp_path / "STAGE_MANIFEST.json"
    man.write_text(json.dumps({"files": [{"path": "data/a.json", "bytes": 2, "sha256": sha}]}), encoding="utf-8")
    assert st.verify_bundle(app, man) == []
    F.write(app / S.SLICE_REL)
    got = st.verify_bundle(app, man)
    assert set(got) == st.slice_bundle_lines(S.SLICE_REL, S.FILES) and len(got) == 8


def _fake_dist(tmp_path) -> Path:
    d = tmp_path / "dist" / "EarthtoSpace"
    (d / "_internal" / "data").mkdir(parents=True)
    (d / "EarthtoSpace.exe").write_bytes(b"MZ-test")
    (d / "_internal" / "data" / "a.json").write_text("{}", encoding="utf-8")
    return d


def _tree(d: Path) -> dict:
    return {p.relative_to(d).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(d.rglob("*")) if p.is_file()}


def test_the_staging_tool_copies_and_never_touches_the_build(tmp_path):
    dist = _fake_dist(tmp_path)
    before = _tree(dist)
    out = tmp_path / "slice_app"
    m = STG.stage(dist, out)
    assert _tree(dist) == before
    assert m["test_only"] is True and m["not_a_release"] is True and m["files"] == S.FILES
    assert S.check(out / "_internal") == []
    assert sorted(_tree(out)) == sorted([*before, STG.MARKER, *[f"_internal/{S.SLICE_REL}/{n}" for n in S.FILES]])
    from tools import audit_release_payload as A

    rep = A.audit(out, root=ROOT, inspect=False)
    assert not rep["ok"] and sorted(f["path"] for f in rep["forbidden"]) == sorted(f"_internal/{S.SLICE_REL}/{n}" for n in GLBS)


def test_the_staging_tool_refuses_bad_places(tmp_path):
    dist = _fake_dist(tmp_path)
    with pytest.raises(SystemExit, match="outside the repository"):
        STG.stage(dist, ROOT / "dist" / "slice_test_never")
    with pytest.raises(SystemExit, match="outside the repository and outside --dist"):
        STG.stage(dist, dist / "inner")
    busy = tmp_path / "busy"
    busy.mkdir()
    (busy / "x").write_text("x")
    with pytest.raises(SystemExit, match="not empty"):
        STG.stage(dist, busy)
    (dist / "_internal" / "m.glb").write_bytes(b"x")
    with pytest.raises(SystemExit, match="already holds model files"):
        STG.stage(dist, tmp_path / "o2")
    with pytest.raises(SystemExit, match="not a PyInstaller"):
        STG.stage(tmp_path / "busy", tmp_path / "o3")
    assert not (ROOT / "dist" / "slice_test_never").exists()


# ================================================================== the native draw, OFF and fallback (self-test path)
@pytest.fixture(scope="module")
def egl():
    moderngl = pytest.importorskip("moderngl")
    try:
        moderngl.create_standalone_context(require=330, backend="egl").release()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"no EGL context: {exc}: native draw NOT checked here")


def _selftest(tmp_path, case, extra=None):
    out = tmp_path / "out" / f"{case}.json"
    env = {"EARTHTOSPACE_SELFTEST": "1", "EARTHTOSPACE_USER_DATA": str(tmp_path / "ud"), st.ENV_BODY_SLICE: case,
           st.ENV_OUT: str(out), **(extra or {})}
    code = st.run_selftest(env)
    return code, json.loads(out.read_text(encoding="utf-8"))


def test_draw_fallback_and_off_through_the_selftest(egl, app, tmp_path):
    code, draw = _selftest(tmp_path, "draw", GATE)
    assert code == 0, [c for c in draw["checks"] if not c["ok"]]
    levels = draw["body_slice"]["levels"]
    assert [lv["lod"] for lv in levels] == [2, 1, 0] and all(lv["drawn"] for lv in levels)
    assert len({lv["image_sha256"] for lv in levels}) == 3
    for lv in levels:
        assert int(np.argmax(lv["mean_rgb"])) == int(np.argmax(S.LOD_RGB[lv["lod"]]))
    code, off = _selftest(tmp_path, "off")
    assert code == 0, [c for c in off["checks"] if not c["ok"]]
    (slice_dir(app) / S.LOD_FILES[1]).unlink()
    code, fb = _selftest(tmp_path, "fallback", {**GATE, st.ENV_BODY_SLICE_EXPECT: f"missing file: {S.LOD_FILES[1]}"})
    assert code == 0, [c for c in fb["checks"] if not c["ok"]]
    existing = [lv["existing_view_sha256"] for lv in draw["body_slice"]["levels"]]
    assert [lv["image_sha256"] for lv in off["body_slice"]["levels"]] == existing
    assert [lv["image_sha256"] for lv in fb["body_slice"]["levels"]] == existing
    assert draw["game"] == off["game"] == fb["game"]  # same state hash and same save bytes in every case


def test_the_selftest_fails_when_expectations_are_wrong(egl, app, tmp_path):
    code, rep = _selftest(tmp_path, "draw", {"ETS_M5D_BODY_RENDER": "1"})  # gate missing: not the slice
    assert code == 1
    code, rep = _selftest(tmp_path, "fallback", {**GATE, st.ENV_BODY_SLICE_EXPECT: "missing file: x"})  # it opened
    assert code == 1
    code, rep = _selftest(tmp_path, "off", GATE)  # gate on: not OFF
    assert code == 1
    (slice_dir(app) / S.LOD_FILES[0]).unlink()
    code, rep = _selftest(tmp_path, "draw", GATE)  # damaged: no native draw
    assert code == 1 and not any(lv["drawn"] for lv in rep["body_slice"]["levels"])
    code, rep = _selftest(tmp_path, "nonsense", GATE)
    assert code == 2


def test_the_game_does_not_depend_on_the_gate(app, monkeypatch):
    from build.numba_cache import resolve_resource
    from game.core.engine import SimulationCore

    hashes = []
    for env in ({}, GATE):
        for k in list(os.environ):
            if k.startswith("ETS_M5D_"):
                monkeypatch.delenv(k)
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        core = SimulationCore.load_scenario(str(resolve_resource("data/m1_scenario.json")), seed=42)
        for _ in range(2):
            core.step_week()
        hashes.append(core.state.compute_state_hash())
    assert hashes[0] == hashes[1]


def test_compare_accepts_one_build_and_refuses_disagreement(egl, app, tmp_path):
    _selftest(tmp_path, "draw", GATE)
    _selftest(tmp_path, "off")
    reports = sorted((tmp_path / "out").glob("*.json"))
    assert STG.compare(reports) == []
    assert STG.main(["--compare", *map(str, reports)]) == 0
    draw = json.loads(reports[0].read_text(encoding="utf-8"))
    for name, change, want in (
        ("game", lambda r: r["game"].update(state_hash="0" * 64), "game differs"),
        ("exe", lambda r: r.update(executable_sha256="f" * 64), "executable_sha256 differs"),
        ("failed", lambda r: r.update(passed=False), "not a passed body-slice self-test"),
        ("lod", lambda r: r["body_slice"]["levels"][0].update(lod=0), "not LOD 2, 1, 0"),
        ("view", lambda r: r["body_slice"]["levels"][1].update(existing_view_sha256="0" * 64), "not the existing view"),
    ):
        bad = json.loads(json.dumps(draw))
        change(bad)
        p = tmp_path / f"bad_{name}.json"
        p.write_text(json.dumps(bad), encoding="utf-8")
        got = STG.compare([p, reports[1]])
        assert any(want in g for g in got), (name, got)
    assert any("need at least one" in g for g in STG.compare([reports[1]]))
