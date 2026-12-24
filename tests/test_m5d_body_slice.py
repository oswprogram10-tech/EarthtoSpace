"""TEST-ONLY installed body slice R2/R3 (build/body_slice_selftest.py, tools/body_slice_fixture.py, tools/stage_body_slice_test.py).

A synthetic Ceres at the canonical installed paths of a disposable copy: exact pinned files, isolated mode, the registry's
own checks while drawing, fixed and automatic levels drawn natively, and the game's own model path untouched."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import game.core  # noqa: F401  (import order: game.core before build.*, as the other installer tests)
from build import body_slice_selftest as S
from build import installer_selftest as ST
from game.body_assets import contract as C
from tools import body_glb_release_allowlist as AL
from tools import body_slice_fixture as F
from tools import ci_celestial_acceptance as CA
from tools import stage_body_slice_test as T

ROOT = Path(__file__).resolve().parents[1]
EXE = "EarthtoSpace.exe" if os.name == "nt" else "EarthtoSpace"
STAGED = ("assets/bodies/body_asset_ids.json",)
COMMIT = "a" * 40


class Rep:
    def __init__(self):
        self.checks = []

    def add(self, name, ok, detail=""):
        self.checks.append({"name": name, "ok": bool(ok), "detail": str(detail)})
        return bool(ok)

    @property
    def passed(self):
        return bool(self.checks) and all(c["ok"] for c in self.checks)


def _dist(tmp_path: Path) -> Path:
    """A minimal one-folder build: EXE bytes, _internal with the staged body-id table, a valid STAGE_MANIFEST.json."""
    d = tmp_path / "dist"
    files = []
    for rel in STAGED:
        p = d / "_internal" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes((ROOT / rel).read_bytes())
        files.append({"path": rel, "sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "bytes": p.stat().st_size})
    (d / EXE).write_bytes(b"the EXE bytes")
    m = {"source_commit": COMMIT, "source_tree": "b" * 40, "tree_sha256": ST.manifest_tree_hash(files),
         "totals": {"files": len(files)}, "files": files}
    (d / ST.STAGE_MANIFEST_NAME).write_text(json.dumps(m), encoding="utf-8")
    return d


@pytest.fixture()
def copy(tmp_path):
    c = tmp_path / "copy"
    T.stage(_dist(tmp_path), c, "nonce-1", COMMIT)
    return c


def _env(copy: Path, tmp_path: Path, mode="draw", **kw) -> dict:
    env = {S.ENV_MODE: mode, S.ENV_BUILD: COMMIT, "EARTHTOSPACE_SELFTEST_NONCE": "nonce-1",
           "EARTHTOSPACE_USER_DATA": str(tmp_path / "ud")}
    if mode != "off":
        env.update({S.ENV_RENDER: "1", S.ENV_SLICE: S.SLICE_ID})
    env.update(kw)
    return {k: v for k, v in env.items() if v is not None}


def _check(copy: Path) -> list[str]:
    return S.check(copy, copy / "_internal", set(STAGED))


# ---------------------------------------------------------------------------------------------- the files
def test_the_generator_writes_exactly_the_pinned_bytes_twice(tmp_path):
    a, b = F.files(), F.files()
    assert a == b and sorted(a) == sorted(S.FILES)
    assert {k: (len(v), hashlib.sha256(v).hexdigest()) for k, v in a.items()} == S.FILES
    assert F.write(tmp_path / "w") == {k: v[1] for k, v in S.FILES.items()}
    with pytest.raises(SystemExit):
        F.write(tmp_path / "w")  # never over existing files


def test_the_three_glbs_are_the_r1_synthetic_bytes_and_original():
    """Same geometry as R1 (only the paths changed); generated here: no third-party data, only plain colours."""
    r1 = ("bda227b41696ab5f66ed16741fa51597c26bd85bba59dc5797c9b914cb8e5d48", "3647f3a342d6c780cd14f584c1a9cd024459ea71f9e581394e05911cfc4acbe6",
          "f7631467e4388beec05b43aed5899f67ae6a245a5af054185d8880ff1ac480dd")
    assert tuple(S.FILES[S.LOD_REL[k]][1] for k in (0, 1, 2)) == r1
    src = (ROOT / "tools" / "body_slice_fixture.py").read_text(encoding="utf-8")
    assert "open(" not in src.replace("write_bytes", "") and "urllib" not in src and "requests" not in src
    sizes = [S.FILES[S.LOD_REL[k]][0] for k in (0, 1, 2)]
    assert sizes[0] > sizes[1] > sizes[2]  # LOD0 is the finest
    assert len({max(range(3), key=lambda i: S.LOD_RGB[k][i]) for k in (0, 1, 2)}) == 3


def test_the_paths_are_the_canonical_release_paths_and_every_release_row_stays_pending():
    doc = json.loads(AL.MANIFEST_PATH.read_text(encoding="utf-8"))
    ceres = {e["lod"]: e["payload_path"] for e in doc["entries"] if e["body_id"] == S.BODY}
    assert ceres == {k: f"{S.GLB_ROOT}/{S.LOD_REL[k]}" for k in (0, 1, 2)}
    assert len(doc["entries"]) == 126 and {e["rights_status"] for e in doc["entries"]} == {"PENDING"}
    assert all(e["sha256"] is None and e["bytes"] is None and e["reuse_confirmed"] is False for e in doc["entries"])
    assert AL.allowlist(doc) == []
    assert AL.main(["generate", "--check"]) == 0  # the committed manifest is exactly the generated one


def test_constants_agree_with_the_game_and_the_selftest():
    assert [S.glb_lod(k) for k in range(3)] == [C.glb_lod(k) for k in range(3)]
    assert S.ENV_MODE == ST.ENV_BODY_SLICE and S.MANIFEST_REL.endswith(C.MANIFEST_NAME)
    assert C.body_table()[S.BODY].known == {}  # no real Ceres file is pinned by the project: the synthetic one is not "outdated"


def test_nothing_of_the_slice_is_committed_or_in_the_release_policy():
    tracked = subprocess.run(["git", "-C", str(ROOT), "ls-files"], capture_output=True, text=True, check=True).stdout.split()
    assert not [t for t in tracked if t.lower().endswith((".glb", ".gltf"))]
    assert not [t for t in tracked if "ets-synthetic-slice" in t]
    policy = (ROOT / "build" / "release_assets_policy.json").read_text(encoding="utf-8")
    assert "*.glb" in policy and "ets-synthetic-slice" not in policy


# ---------------------------------------------------------------------------------------------- the game is untouched
def test_the_game_never_reaches_the_slice():
    for p in (ROOT / "game").rglob("*.py"):
        t = p.read_text(encoding="utf-8")
        assert "body_slice" not in t and S.ENV_SLICE not in t and S.ENV_MODE not in t, p
    assert not (ROOT / "game" / "engine1" / "adapters" / "body_slice.py").exists()


def test_the_games_own_model_path_ignores_the_gate(copy, tmp_path):
    env = {**_env(copy, tmp_path), "ETS_M5D_BODY_RENDER": "1"}
    info = S.game_path_ignores_slice(env)
    assert info["source"] == "ModelSource" and info["ceres_levels"] == [False, False, False] and "OFF" in info["why"]
    assert S.game_path_ignores_slice({}) == {"source": None, "why": None, "release": None, "ceres_levels": [False] * 3}


def test_the_selftest_hands_over_only_in_its_own_branch():
    src = (ROOT / "build" / "installer_selftest.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    top = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    assert not any("body_slice" in ast.unparse(n) for n in top)  # imported only inside the dispatch branch
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "run_selftest")
    body = ast.unparse(fn)
    assert body.index("ENV_ALLOW_REAL") < body.index("ENV_BODY_SLICE") < body.index("_step_paths")
    assert "early_layout_refusal" not in body  # the R4 layout gate runs before, in build/m2_app.py


def test_outside_a_packaged_copy_the_slice_mode_refuses(tmp_path):
    rep = Rep()
    assert S.run({S.ENV_MODE: "draw"}, rep, {}) == 2 and rep.checks[-1]["ok"] is False


# ---------------------------------------------------------------------------------------------- staging
def test_staging_copies_the_build_unchanged_and_adds_only_the_slice_and_marker(tmp_path):
    dist = _dist(tmp_path)
    before = T.tree(dist)
    m = T.stage(dist, tmp_path / "c", "n", COMMIT)
    assert T.tree(dist) == before
    after = T.tree(tmp_path / "c")
    added = sorted(set(after) - set(before))
    assert added == sorted([S.MARKER] + [f"{T.GLB}/{r}" for r in S.FILES])
    assert all(after[k] == v for k, v in before.items())
    assert m["build_commit"] == COMMIT and m["files"] == S.slice_rels() and m["test_only"] is True and m["not_a_release"] is True
    assert sorted(m) == sorted(S.MARKER_KEYS)


def test_staging_refuses_bad_places_and_inputs(tmp_path):
    dist = _dist(tmp_path)
    with pytest.raises(SystemExit):
        T.stage(dist, ROOT / "tmp-slice-copy", "n")  # inside the repository
    with pytest.raises(SystemExit):
        T.stage(dist, dist / "x", "n")
    (tmp_path / "full").mkdir()
    (tmp_path / "full" / "f").write_text("x")
    with pytest.raises(SystemExit):
        T.stage(dist, tmp_path / "full", "n")
    with pytest.raises(SystemExit):
        T.stage(dist, tmp_path / "c1", "")
    with pytest.raises(SystemExit):
        T.stage(dist, tmp_path / "c2", "n", "f" * 40)  # not the build's commit
    (dist / "_internal" / "x.glb").write_bytes(b"glTF")
    with pytest.raises(SystemExit):
        T.stage(dist, tmp_path / "c3", "n")
    assert not (ROOT / "tmp-slice-copy").exists()


# ---------------------------------------------------------------------------------------------- exact file set
def test_the_staged_copy_is_exact(copy):
    assert _check(copy) == []


@pytest.mark.parametrize("kind", T.DAMAGES)
def test_every_damage_is_refused_and_the_copy_restores_exactly(copy, kind):
    pristine = T.tree(copy)
    expect = T.damage(copy, kind)
    if not expect:
        pytest.skip(f"this host cannot make {kind} (Windows-only or case-insensitive)")
    problems = _check(copy)
    assert sorted(problems) == sorted(expect), problems  # R3: exactly the expected problems, nothing more or less
    assert T.restore(copy, pristine) == [] and _check(copy) == []


def test_the_manifest_and_file_damage_is_the_same_bytes_on_every_os(copy):
    """Found by the exact R3 comparison on the Windows runner: text mode wrote CRLF, so the rewritten manifest changed size
    (a different refusal). The damage keeps the pinned size; only the pinned hash refuses it."""
    T.damage(copy, "manifest-and-file")
    m = (copy / T.GLB / S.MANIFEST_REL).read_bytes()
    assert b"\r" not in m and len(m) == S.FILES[S.MANIFEST_REL][0]


@pytest.mark.parametrize("rel,why", [
    ("_internal/assets/bodies/glb/ceres/lod0.glb.", "alias-like name"),
    ("_internal/assets/bodies/glb/ceres/lod0.glb ", "alias-like name"),
    ("_internal/assets/bodies/glb/ceres/notes.txt", "unexpected file"),
    ("_internal/assets/bodies/glb/body_assets_manifest.json", "unexpected file"),
    ("_internal/assets/bodies/other/model.gltf", "unexpected folder"),
    ("_internal/assets/sky/ceres.glb", "second copy or model file outside the canonical place"),
    ("_internal/data/SYNTHETIC_TEST_ONLY.md", "second copy or model file outside the canonical place"),
    ("assets/bodies/glb/ets-synthetic-slice/body_assets_manifest.json", "second copy or model file outside the canonical place"),
    ("_internal/body_slice_test_build.json", "second copy or model file outside the canonical place"),
])
def test_extra_files_aliases_and_twins_are_refused(copy, rel, why):
    if os.name == "nt" and rel.endswith((".", " ")):
        pytest.skip("Windows strips a trailing dot or space from a file name")
    p = copy / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x")
    assert any(why in x for x in _check(copy)), _check(copy)


@pytest.mark.skipif(os.name == "nt", reason="file symlinks need a privilege on Windows; the junction row covers links there")
def test_a_linked_file_is_refused(copy, tmp_path):
    p = copy / T.GLB / S.LOD_REL[1]
    outside = tmp_path / "outside.glb"
    outside.write_bytes(p.read_bytes())
    p.unlink()
    p.symlink_to(outside)
    assert any("link, junction or reparse point" in x for x in _check(copy))


def test_a_linked_bodies_folder_is_refused(copy, tmp_path):
    g = copy / "_internal" / "assets" / "bodies"
    moved = tmp_path / "bodies-outside"
    shutil.move(str(g), moved)
    if T._link_dir(g, moved):
        pytest.skip("this host cannot make a directory link")
    assert any("link, junction or reparse point: assets/bodies" in x for x in _check(copy))


@pytest.mark.skipif(os.name != "nt", reason="alternate data streams are NTFS only")
def test_an_alternate_data_stream_is_listed_on_windows(copy):
    p = copy / T.GLB / S.LOD_REL[0]
    assert S.extra_streams(p) == []
    with open(f"{p}:hidden", "wb") as f:
        f.write(b"x")
    assert S.extra_streams(p) == [":hidden:$DATA"]


# ---------------------------------------------------------------------------------------------- registry behind the pins
def _edit_manifest(copy: Path, monkeypatch, change) -> None:
    """Rewrite the slice manifest and pin the new bytes (as if the pins had been forged too): the registry must still refuse."""
    m = copy / T.GLB / S.MANIFEST_REL
    doc = json.loads(m.read_text(encoding="utf-8"))
    change(doc)
    data = (json.dumps(doc, indent=1, sort_keys=True) + "\n").encode()
    m.write_bytes(data)
    monkeypatch.setitem(S.FILES, S.MANIFEST_REL, (len(data), hashlib.sha256(data).hexdigest()))
    assert _check(copy) == []


def _lod(doc, k):
    return doc["models"][0]["lods"][k]


MANIFEST_EDITS = {
    "absolute": (lambda d: _lod(d, 0).update(file="/ceres/lod0.glb"), "PATH_UNSAFE"),
    "drive": (lambda d: _lod(d, 0).update(file="C:/ceres/lod0.glb"), "PATH_UNSAFE"),
    "unc": (lambda d: _lod(d, 0).update(file="\\\\server\\share\\ceres\\lod0.glb"), "PATH_UNSAFE"),
    "ads": (lambda d: _lod(d, 0).update(file="ceres/lod0.glb:stream"), "PATH_UNSAFE"),
    "dotdot": (lambda d: _lod(d, 0).update(file="../glb/ceres/lod0.glb"), "PATH_UNSAFE"),
    "lod-swap": (lambda d: (_lod(d, 0).update(file="ceres/lod2.glb", bytes=S.FILES[S.LOD_REL[2]][0], sha256=S.FILES[S.LOD_REL[2]][1]),
                            _lod(d, 2).update(file="ceres/lod0.glb", bytes=S.FILES[S.LOD_REL[0]][0], sha256=S.FILES[S.LOD_REL[0]][1])), "LOD_MISMATCH"),
    "duplicate-file": (lambda d: _lod(d, 1).update(file="ceres/lod0.glb"), "FILE_DUPLICATE"),
    "malformed-size": (lambda d: _lod(d, 1).update(bytes="12972"), "SIZE_UNCONFIRMED"),
    "expired": (lambda d: d["rights"]["M"].update(valid_until="2020-01-01"), "RIGHTS_EXPIRED"),
    "revoked": (lambda d: d["rights"]["M"].update(status="REVOKED"), "RIGHTS_UNCONFIRMED"),
    "on-hold": (lambda d: d["rights"]["M"].update(hold=True), "RIGHTS_UNCONFIRMED"),
    "notice-digest": (lambda d: d["rights"]["M"]["third_party_doc"].update(sha256="0" * 64), "RIGHTS_DOC_MISMATCH"),
    "approved-claim": (lambda d: d["rights"]["M"].update(redistribution="APPROVED"), "not the synthetic test record"),
    "approval-claim": (lambda d: d["rights"]["M"].update(approval="APPROVED by someone"), "not the synthetic test record"),
    "second-pack": (lambda d: d["rights"].update(P=dict(d["rights"]["M"])), "more than the synthetic body"),
}


@pytest.mark.parametrize("case", sorted(MANIFEST_EDITS))
def test_the_registry_still_refuses_what_forged_pins_would_let_through(copy, monkeypatch, case):
    change, code = MANIFEST_EDITS[case]
    _edit_manifest(copy, monkeypatch, change)
    ms, why = S.supplier(copy / "_internal")
    assert ms is None and code in why, why


def test_the_supplier_opens_the_exact_copy_with_the_synthetic_credit(copy):
    ms, why = S.supplier(copy / "_internal")
    assert why == "" and ms.release is False and ms.registry.available(S.BODY) == (True, True, True)
    assert ms.registry.model(S.BODY, 2).credit == S.CREDIT
    assert [ms.resolve(S.BODY, k).lod for k in range(3)] == [2, 1, 0]
    assert ms.resolve("eris", 2) is None and ms.resolve("earth", 2) is None


def _clocked(copy):
    t = [0.0]
    ms, why = S.supplier(copy / "_internal", clock=lambda: t[0])
    assert ms is not None, why
    return ms, t


def test_cold_then_warm_reads_each_file_once(copy):
    ms, t = _clocked(copy)
    for k in (0, 1, 2, 2, 1, 0):
        ref = ms.resolve(S.BODY, k)
        assert ref is not None and ms.get(ref) is not None
        t[0] += 0.1
    assert ms.reads == 3 and len(ms.live_keys()) == 3


@pytest.mark.parametrize("what", ["manifest", "notice", "expired", "revoked"])
def test_a_change_while_drawing_drops_the_body_at_the_next_recheck(copy, what):
    ms, t = _clocked(copy)
    assert ms.resolve(S.BODY, 2) is not None
    g = copy / T.GLB
    if what == "manifest":
        (g / S.MANIFEST_REL).write_bytes((g / S.MANIFEST_REL).read_bytes() + b" ")
        code = "MANIFEST_CHANGED"
    elif what == "notice":
        (g / S.NOTICE_REL).write_bytes((g / S.NOTICE_REL).read_bytes() + b" ")
        code = "RIGHTS_DOC_MISMATCH"
    elif what == "expired":
        import datetime

        ms.registry._rep.today = lambda: datetime.date(2100, 1, 1)
        code = "RIGHTS_EXPIRED"
    else:
        ms.registry._rep.rights["M"]["status"] = "REVOKED"
        code = "RIGHTS_UNCONFIRMED"
    assert ms.resolve(S.BODY, 2) is not None  # inside the throttle window nothing is re-read
    t[0] += 5.0
    assert ms.resolve(S.BODY, 2) is None and ms.live_keys() == frozenset()
    assert any(code in w for w in ms.registry.why(S.BODY)) and ms.status(S.BODY).startswith("기존 그림")


def test_a_file_damaged_before_its_first_read_steps_down_a_level(copy):
    ms, _t = _clocked(copy)
    p = copy / T.GLB / S.LOD_REL[0]
    T._flip(p)
    ref = ms.resolve(S.BODY, 2)  # LOD0 refused at read (hash), the next coarser level drawn instead
    assert ref is not None and ref.lod == 1
    assert any("HASH_MISMATCH" in w for w in ms.registry.why(S.BODY))


def test_a_receipt_of_another_supplier_is_never_drawn(copy):
    a, _ = _clocked(copy)
    b, _ = _clocked(copy)
    ref = a.resolve(S.BODY, 2)
    assert a.get(ref) is not None and b.get(ref) is None and a.token != b.token


# ---------------------------------------------------------------------------------------------- isolated mode
GATE_CASES = {
    "mode-unknown": ({S.ENV_MODE: "draww"}, "must be one of"),
    "gate-lower": ({S.ENV_SLICE: S.SLICE_ID.lower()}, f"{S.ENV_SLICE} must be exactly"),
    "gate-space": ({S.ENV_SLICE: S.SLICE_ID + " "}, f"{S.ENV_SLICE} must be exactly"),
    "gate-other": ({S.ENV_SLICE: "ETS-M5D-BODY-SLICE-SYNTH-02"}, f"{S.ENV_SLICE} must be exactly"),
    "render-yes": ({S.ENV_RENDER: "yes"}, f"{S.ENV_RENDER} must be exactly 1"),
    "expect-in-draw": ({S.ENV_EXPECT: "x"}, "exactly for case fallback"),
    "expect-empty-in-draw": ({S.ENV_EXPECT: ""}, "exactly for case fallback"),
    # R3 (independent review 2): only the exact mode values; nothing is stripped or case-folded
    **{f"mode-{n}": ({S.ENV_MODE: v}, "must be one of") for n, v in (
        ("spaces-both", " draw "), ("space-after", "draw "), ("space-before", " draw"), ("tab", "\tdraw"),
        ("newline", "draw\n"), ("upper", "Draw"), ("empty", ""), ("off-spaces", " off "), ("fallback-spaces", " fallback "))},
    "no-user-data": ({"EARTHTOSPACE_USER_DATA": None}, "isolated user-data folder"),
    **{f"mixed-{k}": ({k: "1"}, "mixed settings") for k in (
        "ETS_M5D_BODY_ASSETS", "EARTHTOSPACE_BODY_ASSET_DIR", "EARTHTOSPACE_BODY_ASSET_MANIFEST", "EARTHTOSPACE_SELFTEST_SKY_CASE",
        "EARTHTOSPACE_SKY_KERNEL_DIR", "EARTHTOSPACE_SKY_SATELLITE_DIR", "EARTHTOSPACE_SKY_SATELLITES", "EARTHTOSPACE_SELFTEST_ALLOW_REAL")},
}


@pytest.mark.parametrize("case", sorted(GATE_CASES))
def test_the_isolated_mode_is_exact(copy, tmp_path, case):
    change, why = GATE_CASES[case]
    env = _env(copy, tmp_path, **change)
    assert any(why in p for p in S.gate_problems(env, env.get(S.ENV_MODE, ""), copy))
    assert S.gate_problems(_env(copy, tmp_path), "draw", copy) == []


def test_off_needs_both_switches_unset_and_fallback_needs_its_reason(copy, tmp_path):
    assert S.gate_problems(_env(copy, tmp_path, "off"), "off", copy) == []
    assert S.gate_problems(_env(copy, tmp_path, "off", **{S.ENV_RENDER: "1"}), "off", copy)
    assert S.gate_problems(_env(copy, tmp_path, "fallback"), "fallback", copy)
    ok = json.dumps(["missing file: assets/bodies/glb/ceres/lod1.glb"])
    assert S.gate_problems(_env(copy, tmp_path, "fallback", **{S.ENV_EXPECT: ok}), "fallback", copy) == []


@pytest.mark.parametrize("raw", ["modified", "", "[]", "{}", '{"a": 1}', '["x", "x"]', '[" x"]', '["x "]', '[""]', "[1]",
                                 '"x"', '[["x"]]', '["x", {"a": 1}]'])
def test_the_fallback_expectation_is_an_exact_list(copy, tmp_path, raw):
    probs = S.gate_problems(_env(copy, tmp_path, "fallback", **{S.ENV_EXPECT: raw}), "fallback", copy)
    assert any(S.ENV_EXPECT in x for x in probs), probs


def test_user_data_and_package_must_be_apart(copy, tmp_path):
    assert S.gate_problems(_env(copy, tmp_path, EARTHTOSPACE_USER_DATA=str(copy / "ud")), "draw", copy)
    assert S.gate_problems(_env(copy, tmp_path, EARTHTOSPACE_USER_DATA=str(tmp_path)), "draw", copy)


def _marker_problems(copy, env):
    return S.marker_problems(copy, env, hashlib.sha256((copy / EXE).read_bytes()).hexdigest(), copy / ST.STAGE_MANIFEST_NAME)


@pytest.mark.parametrize("key,value,why", [
    ("nonce", "other", "nonce"), ("build_commit", "c" * 40, "build_commit"), ("exe_sha256", "0" * 64, "exe_sha256"),
    ("stage_manifest_sha256", "0" * 64, "stage_manifest_sha256"), ("files", {}, "files"), ("test_only", 1, "test_only"),
    ("not_a_release", "true", "not_a_release"), ("slice_id", "x", "slice_id"), ("schema", "x", "schema"), ("body", "eris", "body"),
])
def test_the_marker_must_name_this_run_build_exe_and_files(copy, tmp_path, key, value, why):
    env = _env(copy, tmp_path)
    assert _marker_problems(copy, env) == []
    m = json.loads((copy / S.MARKER).read_text())
    m[key] = value
    (copy / S.MARKER).write_text(json.dumps(m))
    assert any(why in p for p in _marker_problems(copy, env))


def test_the_marker_refuses_wrong_env_extra_keys_duplicates_and_absence(copy, tmp_path):
    assert _marker_problems(copy, _env(copy, tmp_path, EARTHTOSPACE_SELFTEST_NONCE="nonce-2"))
    assert _marker_problems(copy, _env(copy, tmp_path, EARTHTOSPACE_SELFTEST_NONCE=""))
    assert _marker_problems(copy, _env(copy, tmp_path, **{S.ENV_BUILD: "f" * 40}))
    text = (copy / S.MARKER).read_text()
    (copy / S.MARKER).write_text(text.replace('"body": "ceres"', '"body": "ceres", "body": "ceres"'))
    assert "cannot be read" in _marker_problems(copy, _env(copy, tmp_path))[0]
    m = json.loads(text)
    m["approved"] = True
    (copy / S.MARKER).write_text(json.dumps(m))
    assert "exactly the keys" in _marker_problems(copy, _env(copy, tmp_path))[0]
    (copy / S.MARKER).unlink()
    assert "missing" in _marker_problems(copy, _env(copy, tmp_path))[0]


# ---------------------------------------------------------------------------------------------- catalogue vs dated sky
def test_ceres_is_a_catalogue_body_without_a_dated_position():
    """The slice draws ceres as one of the 42 catalogue bodies (inspection at 1 AU). The dated sky places 10 bodies (base)
    or 29 (base + 19 satellites); ceres is in neither, so the acceptance cases 0 / 10 / 29 / 25 are unaffected."""
    from game.engine1.adapters import dated_sky as D
    from game.sky import provider as P

    assert len(C.body_table()) == 42 and S.BODY in C.body_table()
    assert len(P.BODIES) == ST.BASE_BODIES == 10 and S.BODY not in P.BODIES
    assert len(D.SATELLITES) == 19 and S.BODY not in D.SATELLITES


# ---------------------------------------------------------------------------------------------- release refusals
def test_the_release_audit_and_the_glb_allowlist_refuse_exactly_the_three_synthetic_glbs(copy):
    row = T.release_refusals(copy)
    assert row["verdict"] == "PASS", row
    assert row["forbidden"] == row["refused"] == sorted(f"{T.GLB}/{S.LOD_REL[k]}" for k in (0, 1, 2))


# ---------------------------------------------------------------------------------------------- the layout gate first
_GATE = r"""
import os, runpy, sys
sys.frozen = True  # what PyInstaller sets in the packaged program
sys.executable = sys.argv[1]
sys.argv = [sys.argv[1]]
runpy.run_path(os.environ["ETS_M2_APP"], run_name="__main__")
"""


@pytest.mark.parametrize("plant", ["move", "copy"])
def test_the_r4_layout_gate_refuses_a_slice_copy_before_anything_is_loaded(copy, tmp_path, plant):
    """M3 (STAGE_MANIFEST only under _internal) and a twin, with the slice gate fully set: build/m2_app.py as a packaged program
    stops at the layout (exactly the bundle and early-stop checks), nothing written anywhere, no Numba cache file."""
    src, dst = copy / ST.STAGE_MANIFEST_NAME, copy / "_internal" / ST.STAGE_MANIFEST_NAME
    shutil.copy2(src, dst) if plant == "copy" else src.replace(dst)
    box = CA.sandbox(tmp_path, plant)
    before = CA.snapshot(box, copy)
    out = tmp_path / "out" / "report.json"
    env = CA.clean_env({**_env(copy, tmp_path), "EARTHTOSPACE_SELFTEST": "1", "EARTHTOSPACE_SELFTEST_OUT": str(out),
                        "SOLARIS_NO_ERROR_DIALOG": "1", "EARTHTOSPACE_USER_DATA": str(box["ud"]), "LOCALAPPDATA": str(box["lad"]),
                        "HOME": str(box["home"]), "XDG_CACHE_HOME": str(box["xdg"]), "TMP": str(box["tmp"]), "TEMP": str(box["tmp"]),
                        "TMPDIR": str(box["tmp"]), "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(ROOT),
                        "PYTHONDONTWRITEBYTECODE": "1", "ETS_M2_APP": str(ROOT / "build" / "m2_app.py")})
    r = subprocess.run([sys.executable, "-c", _GATE, str(copy / EXE)], cwd=str(box["cwd"]), env=env, capture_output=True,
                       text=True, timeout=300)
    assert r.returncode == 1, r.stderr[-1500:]
    rep = json.loads(out.read_text(encoding="utf-8"))
    assert [c["name"] for c in rep["checks"]] == [ST.BUNDLE_CHECK, ST.EARLY_STOP_CHECK]
    assert rep["checks"][1] == {"name": ST.EARLY_STOP_CHECK, "ok": True, "detail": "loaded before the refusal: nothing"}
    assert CA.left_behind(before, CA.snapshot(box, copy), CA.SANDBOX + ("package",)) == []


# ---------------------------------------------------------------------------------------------- native draw
@pytest.fixture(scope="module")
def gl():
    ctx, why = S.gl_context()
    if ctx is None:
        pytest.skip(f"no OpenGL 3.3 context on this host (native draw NOT_RUN): {why}")
    ctx.release()


def _run(copy, tmp_path, mode, name, **kw):
    rep, result = Rep(), {}
    env = _env(copy, tmp_path, mode, EARTHTOSPACE_USER_DATA=str(tmp_path / f"ud-{name}"), **kw)
    code = S.run(env, rep, result, install_dir=copy, app_root=copy / "_internal", exe=copy / EXE)
    # what installer_selftest.run_selftest adds around S.run in the packaged EXE
    result.update({"nonce": env.get("EARTHTOSPACE_SELFTEST_NONCE", ""), "build": {"stage_manifest": {"source_commit": COMMIT}},
                   "passed": code == 0, "exit_code": code, "checks": rep.checks})
    p = tmp_path / "reports" / f"{name}.json"
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps(result), encoding="utf-8")
    return code, result, p


def test_draw_off_and_fallback_through_the_selftest(gl, copy, tmp_path):
    code, draw, p1 = _run(copy, tmp_path, "draw", "draw")
    assert code == 0, [c for c in draw["checks"] if not c["ok"]]
    nat = draw["native"]
    assert [r["lod"] for r in nat["fixed"]] == [2, 1, 0] and all("not automatic" in r["selector"] for r in nat["fixed"])
    assert [r["level"] for r in nat["automatic"]] == [w for _d, w in S.AUTO_PATH]
    assert all(r["selector"].startswith("automatic") for r in nat["automatic"]) and nat["automatic_changes"] == 4
    assert nat["reads"] == 3 and nat["expiry"]["same_as_existing_view"] is True
    assert draw["credits"] == {S.BODY: S.CREDIT} and draw["slice_problems"] == []
    code, off, p2 = _run(copy, tmp_path, "off", "off")
    assert code == 0, [c for c in off["checks"] if not c["ok"]]
    pristine = T.tree(copy)
    expect = T.damage(copy, "lod-swap")
    code, fb, p3 = _run(copy, tmp_path, "fallback", "fallback", **{S.ENV_EXPECT: json.dumps(list(expect))})
    assert code == 0, [c for c in fb["checks"] if not c["ok"]]
    assert T.restore(copy, pristine) == []
    assert off["game"] == draw["game"] == fb["game"]
    assert fb["expected_problems"] == list(expect) and sorted(fb["slice_problems"]) == sorted(expect)
    assert T.compare([p1, p2, p3], nonce="nonce-1", commit=COMMIT) == []
    bad = json.loads(p3.read_text())
    bad["native"]["fixed"][0]["image_sha256"] = "0" * 64
    p3.write_text(json.dumps(bad))
    assert any("not the existing view" in x for x in T.compare([p1, p2, p3], nonce="nonce-1", commit=COMMIT))
    assert any("exactly one draw and one off" in x for x in T.compare([p1], nonce="nonce-1", commit=COMMIT))


def test_a_copy_next_to_the_exe_is_a_fallback_with_the_release_files_intact(gl, copy, tmp_path):
    expect = T.damage(copy, "twin-top")
    code, res, _p = _run(copy, tmp_path, "fallback", "twin", **{S.ENV_EXPECT: json.dumps(list(expect))})
    assert code == 0, [c for c in res["checks"] if not c["ok"]]
    assert any(f.startswith("second copy outside the application folder: assets/") for f in res["bundle_findings"])


def test_only_the_gl_drivers_own_cache_may_be_left_by_a_native_draw():
    left = ["xdg/mesa_shader_cache/09/0ac9 added", "xdg/other added", "cwd/x added", "xdg/mesa_shader_cache/1f/aa changed"]
    assert T.split_driver_cache(left, True) == (left[1:], left[:1])
    assert T.split_driver_cache(left, False) == (left, [])


def test_a_refused_mode_reads_nothing_and_writes_no_user_data(copy, tmp_path):
    code, res, _p = _run(copy, tmp_path, "draw", "mixed", ETS_M5D_BODY_ASSETS="1")
    assert code == 2 and "mixed settings" in res["checks"][-1]["detail"]
    assert "native" not in res and "game" not in res and not (tmp_path / "ud-mixed").exists()


def test_the_selftest_fails_when_expectations_are_wrong(gl, copy, tmp_path):
    code, res, _p = _run(copy, tmp_path, "fallback", "wrongfb", **{S.ENV_EXPECT: json.dumps(["modified: x"])})
    assert code == 1  # the copy is intact: nothing to refuse
    T._flip(copy / T.GLB / S.LOD_REL[0])
    code, res, _p = _run(copy, tmp_path, "draw", "damaged-draw")
    assert code == 1 and res["native"]["status"] == "NOT_RUN"


def test_no_gl_context_is_not_run_never_a_pass(copy, tmp_path, monkeypatch):
    monkeypatch.setattr(S, "gl_context", lambda: (None, "no OpenGL here"))
    code, res, p = _run(copy, tmp_path, "draw", "nogl")
    assert code == S.EXIT_NOT_RUN and res["passed"] is False and res["native"] == {"status": "NOT_RUN", "why": "no OpenGL here"}
    code, _res, p2 = _run(copy, tmp_path, "off", "nogl-off")
    assert code == S.EXIT_NOT_RUN
    assert T.compare([p, p2], nonce="nonce-1", commit=COMMIT)
    assert T.compare([p, p2], allow_not_run=True, nonce="nonce-1", commit=COMMIT) == []


def test_the_ci_runs_the_matrix_on_the_windows_package_and_keeps_it_unchanged():
    ci = (ROOT / ".github" / "workflows" / "installer-foundation.yml").read_text(encoding="utf-8")
    assert ci.count("tests/test_m5d_body_slice.py") == 2
    step = ci[ci.index("TEST-ONLY synthetic body slice"):ci.index("Locate Inno Setup")]
    assert "stage_body_slice_test.py matrix" in step and "--allow-native-not-run" in step
    assert "release package unchanged by the synthetic copy" in step and "GLB',len(g)" in step
    assert ci.index("ci_celestial_acceptance.py --dist dist/stable_app") < ci.index("TEST-ONLY synthetic body slice")


def test_the_matrix_cli_refuses_unknown_damage_rows(tmp_path, capsys):
    with pytest.raises(SystemExit):
        T.main(["matrix", "--dist", str(tmp_path), "--work", str(tmp_path / "w"), "--commit", COMMIT, "--damages", "nope"])
    if os.name != "nt":
        assert T.main(["damage", "--copy", str(tmp_path), "--kind", "ads"]) == 3  # NOT_RUN: no NTFS streams here
        assert "NOT_RUN" in capsys.readouterr().out


# ---------------------------------------------------------------------------------------------- R3: judging (independent review)
def test_a_second_problem_beside_the_expected_damage_fails_the_fallback_row(copy, tmp_path):
    """Review finding 1: LOD1 missing AND an unexpected file was a passed fallback row. Only the one expected state passes."""
    expect = T.damage(copy, "missing-lod1")
    extra = copy / T.GLB / S.BODY / "notes.txt"
    extra.write_bytes(b"x")
    code, res, _p = _run(copy, tmp_path, "fallback", "compound", **{S.ENV_EXPECT: json.dumps(list(expect))})
    chk = {c["name"]: c for c in res["checks"]}
    assert code == 1 and chk[S.CHECK_EXPECTED]["ok"] is False, res["checks"]
    assert sorted(res["slice_problems"]) == sorted([*expect, "unexpected file: assets/bodies/glb/ceres/notes.txt"])
    assert res["native"]["status"] == "NOT_RUN"
    extra.unlink()  # the single expected state again: the same expectation now matches exactly
    code, res, _p = _run(copy, tmp_path, "fallback", "single", **{S.ENV_EXPECT: json.dumps(list(expect))})
    assert {c["name"]: c["ok"] for c in res["checks"]}[S.CHECK_EXPECTED] is True


@pytest.mark.parametrize("second", ["byte-lod0", "notice-edit", "extra-body", "alias-name", "twin-top", "size-lod2"])
def test_two_damages_at_once_never_match_either_expectation(copy, second):
    a, b = T.damage(copy, "missing-lod1"), T.damage(copy, second)
    problems = _check(copy)
    assert sorted(problems) == sorted(a + b)
    assert sorted(problems) != sorted(a) and sorted(problems) != sorted(b)


def test_a_subset_of_the_expected_problems_fails_too(copy, tmp_path):
    expect = T.damage(copy, "lod-swap")  # two problems; expecting only one of them is not the exact state
    code, res, _p = _run(copy, tmp_path, "fallback", "subset", **{S.ENV_EXPECT: json.dumps([expect[0]])})
    assert code == 1 and {c["name"]: c["ok"] for c in res["checks"]}[S.CHECK_EXPECTED] is False


@pytest.mark.parametrize("mode", [" draw ", "draw ", " off", "Fallback", "DRAW"])
def test_a_padded_or_cased_mode_is_refused_before_anything_is_read(copy, tmp_path, mode):
    """Review finding 2: ' draw ' ran as draw. Exact mode values only; the refusal reads nothing and writes no user data."""
    code, res, _p = _run(copy, tmp_path, "draw", "padded", **{S.ENV_MODE: mode})
    assert code == 2 and "must be one of" in res["checks"][-1]["detail"]
    assert res["case"] == mode and "native" not in res and "game" not in res and not (tmp_path / "ud-padded").exists()


# A complete, valid report set built by hand (no GL needed): the independent compare must accept it, and each single defect
# the review found (and the neighbouring ones) must be refused.
NONCE, H = "nonce-r3", ("e" * 64, "f" * 64, "1" * 64, "2" * 64)


def _sha_of(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _native(case: str) -> dict:
    draw = case == "draw"
    ex = [_sha_of(f"existing-{i}") for i in range(3 + len(S.AUTO_PATH))]
    near = _sha_of("near")
    fixed = [{"level": k, "selector": "forced (model_view.FORCE): fixed level, not automatic", "lod": S.glb_lod(k) if draw else None,
              "drawn": draw, "image_sha256": _sha_of(f"lod{k}") if draw else ex[k], "existing_view_sha256": ex[k]} for k in range(3)]
    auto = [{"step": i, "distance_radii": d, "level": w, "selector": "automatic (frame.BODY_LOD_PX with hysteresis)",
             "lod": S.glb_lod(w) if draw else None, "drawn": draw,
             "image_sha256": (near if w == 2 else _sha_of(f"auto{i}")) if draw else ex[3 + i], "existing_view_sha256": ex[3 + i]}
            for i, (d, w) in enumerate(S.AUTO_PATH)]
    nat = {"status": "RUN", "fixed": fixed, "automatic": auto, "automatic_changes": 4}
    if draw:
        nat.update({"reads": 3, "expiry": {"drawn": False, "model": False, "same_as_existing_view": True, "live_keys": 0}})
    return nat


def _report(case: str, expected=None) -> dict:
    need, nf, na = S.required_checks(case, True)
    names = sorted(need) + [f"{S.CHECK_FIXED}{k}: x" for k in range(nf)] + [f"{S.CHECK_AUTO}{i} (x)" for i in range(na)]
    r = {"selftest": S.SCHEMA, "case": case, "slice_id": S.SLICE_ID, "body": S.BODY, "frozen": True, "position": "catalogue",
         "executable_sha256": H[0], "stage_manifest_sha256": H[1], "marker_sha256": H[2], "nonce": NONCE,
         "build": {"stage_manifest": {"source_commit": COMMIT}}, "paths": {}, "game_path": {"ceres_levels": [False] * 3},
         "game": {"state_hash": "s", "save_sha256": H[3], "week": 3}, "native": _native(case), "passed": True, "exit_code": 0,
         "checks": [{"name": n, "ok": True, "detail": ""} for n in names],
         "bundle_findings": sorted(S.bundle_lines(S.slice_rels())), "slice_problems": []}
    if case == "draw":
        r["credits"] = {S.BODY: S.CREDIT}
    if case == "fallback":
        r.update({"expected_problems": list(expected), "slice_problems": list(expected), "bundle_findings": ["x assets/bodies/"]})
    return r


def _write(tmp_path: Path, reps: dict) -> list[Path]:
    out = []
    for name, r in reps.items():
        p = tmp_path / f"{name}.json"
        p.write_text(json.dumps(r), encoding="utf-8")
        out.append(p)
    return out


def _good():
    return {"D1-draw": _report("draw"), "O1-off": _report("off"),
            "F-missing-lod1": _report("fallback", ["missing file: assets/bodies/glb/ceres/lod1.glb"])}


def test_compare_accepts_a_complete_valid_report_set(tmp_path):
    assert T.compare(_write(tmp_path, _good()), nonce=NONCE, commit=COMMIT) == []


def _drop_auto_step(r):
    del r["native"]["automatic"][3]


def _drop_auto_picture(r):
    del r["native"]["automatic"][2]["image_sha256"]


COMPARE_DEFECTS = {
    # review finding 3a: a failed detailed check under a report that says passed
    "detail-check-failed": ("D1-draw", lambda r: r["checks"][0].update(ok=False), "detailed checks failed"),
    "detail-check-failed-fallback": ("F-missing-lod1", lambda r: r["checks"][-1].update(ok=False), "detailed checks failed"),
    "detail-ok-not-bool": ("O1-off", lambda r: r["checks"][0].update(ok=1), "checks missing or malformed"),
    "required-check-missing": ("D1-draw", lambda r: r.update(checks=[c for c in r["checks"] if c["name"] != S.CHECK_EXPIRY]),
                               "required checks missing"),
    "check-twice": ("O1-off", lambda r: r["checks"].append(dict(r["checks"][0])), "listed twice"),
    # review finding 3b: nonce mismatch
    "nonce-other": ("O1-off", lambda r: r.update(nonce="other"), "nonce"),
    "nonce-empty": ("D1-draw", lambda r: r.update(nonce=""), "nonce"),
    "commit-other": ("F-missing-lod1", lambda r: r["build"]["stage_manifest"].update(source_commit="b" * 40), "build commit"),
    # review finding 3c: automatic render records missing
    "auto-step-missing": ("D1-draw", _drop_auto_step, "automatic record is incomplete"),
    "auto-all-missing": ("D1-draw", lambda r: r["native"].update(automatic=[]), "automatic record is incomplete"),
    "auto-key-missing": ("D1-draw", lambda r: r["native"].pop("automatic"), "records missing"),
    "auto-picture-missing": ("D1-draw", _drop_auto_picture, "lacks its pictures"),
    "auto-off-missing": ("O1-off", lambda r: r["native"].update(automatic=r["native"]["automatic"][:-1]), "incomplete"),
    "auto-fallback-missing": ("F-missing-lod1", lambda r: r["native"].pop("automatic"), "records missing"),
    "auto-check-missing": ("D1-draw", lambda r: r.update(checks=[c for c in r["checks"] if not c["name"].startswith(S.CHECK_AUTO + "6")]),
                           "automatic-step checks"),
    "auto-not-drawn": ("D1-draw", lambda r: r["native"]["automatic"][5].update(drawn=False), "expected LOD at every step"),
    "reentry-other-picture": ("D1-draw", lambda r: r["native"]["automatic"][6].update(image_sha256="3" * 64), "re-entry"),
    "reads-missing": ("D1-draw", lambda r: r["native"].pop("reads"), "reads"),
    "expiry-missing": ("D1-draw", lambda r: r["native"].pop("expiry"), "expiry"),
    "fixed-missing": ("D1-draw", lambda r: r["native"].update(fixed=r["native"]["fixed"][:2]), "fixed levels"),
    # neighbours: exact fields, exact expected problems, the same identity everywhere
    "field-missing": ("O1-off", lambda r: r.pop("marker_sha256"), "required fields missing"),
    "credits-missing": ("D1-draw", lambda r: r.pop("credits"), "required fields missing"),
    "expected-missing": ("F-missing-lod1", lambda r: r.pop("expected_problems"), "required fields missing"),
    "fallback-extra-problem": ("F-missing-lod1", lambda r: r["slice_problems"].append("unexpected file: x"), "exactly the expected"),
    "draw-slice-problem": ("D1-draw", lambda r: r["slice_problems"].append("x"), "not exactly the staged release set"),
    "exe-differs": ("O1-off", lambda r: r.update(executable_sha256="4" * 64), "executable_sha256 differs"),
    "save-differs": ("F-missing-lod1", lambda r: r["game"].update(save_sha256="4" * 64), "game differs"),
    "passed-exit-mismatch": ("O1-off", lambda r: r.update(exit_code=1), "not a passed"),
    "game-path-ceres": ("O1-off", lambda r: r["game_path"].update(ceres_levels=[True, False, False]), "ceres level"),
    "schema-old": ("D1-draw", lambda r: r.update(selftest="ets-body-slice-selftest/2"), "not a ets-body-slice-selftest/3"),
    "case-padded": ("D1-draw", lambda r: r.update(case=" draw "), "not a ets-body-slice-selftest/3"),
}


@pytest.mark.parametrize("name", sorted(COMPARE_DEFECTS))
def test_compare_refuses_each_single_defect(tmp_path, name):
    row, change, why = COMPARE_DEFECTS[name]
    reps = _good()
    change(reps[row])
    problems = T.compare(_write(tmp_path, reps), nonce=NONCE, commit=COMMIT)
    assert any(why in x for x in problems), problems


def test_compare_needs_exactly_one_draw_and_one_off_and_this_runs_nonce(tmp_path):
    good = _good()
    two = {**good, "D2-draw": _report("draw")}
    assert any("exactly one draw" in x for x in T.compare(_write(tmp_path, two), nonce=NONCE, commit=COMMIT))
    paths = _write(tmp_path, good)
    assert any("nonce" in x for x in T.compare(paths, nonce="another-run", commit=COMMIT))
    assert T.compare(paths, nonce="", commit=COMMIT) and T.compare(paths, nonce=NONCE, commit="abc")


def test_compare_with_native_not_run_still_checks_every_detail(tmp_path):
    reps = _good()
    for r in reps.values():
        need, _f, _a = S.required_checks(r["case"], False)
        r.update(native={"status": "NOT_RUN", "why": "no GL"}, passed=False, exit_code=S.EXIT_NOT_RUN,
                 checks=[{"name": n, "ok": True, "detail": ""} for n in sorted(need)])
    paths = _write(tmp_path, reps)
    assert T.compare(paths, allow_not_run=True, nonce=NONCE, commit=COMMIT) == []
    assert any("no draw report" in x for x in T.compare(paths, nonce=NONCE, commit=COMMIT))
    reps["O1-off"]["checks"][0]["ok"] = False
    reps["D1-draw"]["nonce"] = "x"
    problems = T.compare(_write(tmp_path, reps), allow_not_run=True, nonce=NONCE, commit=COMMIT)
    assert any("detailed checks failed" in x for x in problems) and any("nonce" in x for x in problems)


def test_the_compare_cli_needs_the_nonce_and_the_commit(tmp_path, capsys):
    paths = [str(p) for p in _write(tmp_path, _good())]
    with pytest.raises(SystemExit):
        T.main(["compare", *paths])
    assert T.main(["compare", "--nonce", NONCE, "--commit", COMMIT, *paths]) == 0
    assert T.main(["compare", "--nonce", "x", "--commit", COMMIT, *paths]) == 1
