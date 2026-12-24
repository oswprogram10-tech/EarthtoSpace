"""M5-D P0 (1.0 release technical fixes): required notices linked to approved GLB entries, and area- vs volume-equivalent radii.

(1) tools/body_glb_release_allowlist.py schema /2: every approved body/LOD/SHA-256 lists its required notices (id, role, file
    name, canonical path, size, SHA-256). check-payload and the stager refuse a copy whose model is identical but a notice is
    missing, duplicated, changed, misplaced, unrequired or inconsistent with the allowlist. Synthetic bytes only, written in
    tmp folders; nothing is approved in the committed manifest and the synthetic Ceres slice is still refused exactly as before.
(2) The asteroid index rows (Bennu, Ryugu, Vesta, Psyche, Apophis) are volume-equivalent radii: recomputed here directly from
    the committed mesh triangles. Their numbers and source files are unchanged; area-equivalent catalogue rows stay.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from game.body_assets import contract as C
from tools import body_asset_check as T
from tools import body_glb_release_allowlist as gl
from tools import stage_release_assets as sa

ROOT = Path(__file__).resolve().parents[1]


def _ids():
    return json.loads((ROOT / "assets/bodies/body_asset_ids.json").read_text(encoding="utf-8"))


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# ------------------------------------------------------------------ synthetic fixture (test bytes made here, never shipped)
MODEL = {k: b"glTF" + bytes([k]) * (12 + k) for k in (0, 1, 2)}
LICENSE = b"Synthetic test licence text. Not a real licence; approves nothing.\n"
CREDIT = b"Synthetic test attribution. Not a real credit.\n"
OTHER = b"Some other pack's licence (wrong notice).\n"


def _notice(nid, role, name, data):
    return {"notice_id": nid, "role": role, "file_name": name, "path": gl.notice_path(nid, name), "bytes": len(data),
            "sha256": _sha(data)}


NOTICES = [_notice("pack-x/license", "license", "LICENSE.txt", LICENSE),
           _notice("pack-x/credits", "attribution", "CREDITS.md", CREDIT)]


def _approved(e, data, notices=None):
    return {**e, "rights_status": "APPROVED", "evidence": "decision record X", "source": "private pack v1", "bytes": len(data),
            "sha256": _sha(data), "reuse_confirmed": True, "notices": copy.deepcopy(NOTICES if notices is None else notices)}


def _doc(bodies=("ceres",), lods=(0, 1, 2), notices=None):
    """The generated manifest with ``bodies`` x ``lods`` approved, each with ``notices`` (default: licence + credits)."""
    doc = gl.generate(_ids())
    for i, e in enumerate(doc["entries"]):
        if e["body_id"] in bodies and e["lod"] in lods:
            doc["entries"][i] = _approved(e, MODEL[e["lod"]], notices)
    assert gl.problems(doc, _ids()) == []
    return doc


def _payload(tmp_path, doc, internal=True, skip=(), extra=None):
    """A package folder holding every allowlisted model and every required notice at its canonical place."""
    pay = tmp_path / "pay"
    base = pay / "_internal" if internal else pay
    base.mkdir(parents=True)
    for e in doc["entries"]:
        if gl.releasable(e):
            f = base / e["payload_path"]
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(MODEL[e["lod"]])
    data = {n["path"]: b for n, b in zip(NOTICES, (LICENSE, CREDIT))}
    for path, row in gl.notice_allowlist(doc)[0].items():
        if path in skip:
            continue
        f = base / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data[path])
    for rel, b in (extra or {}).items():
        (pay / rel).parent.mkdir(parents=True, exist_ok=True)
        (pay / rel).write_bytes(b)
    return pay


LIC, CRE = (f"_internal/{n['path']}" for n in NOTICES)


# ------------------------------------------------------------------ positive
@pytest.mark.parametrize("internal", [True, False])
def test_positive_exact_models_and_every_required_notice_pass(tmp_path, internal):
    doc = _doc()
    assert len(gl.allowlist(doc)) == 3 and sorted(gl.notice_allowlist(doc)[0]) == sorted(n["path"] for n in NOTICES)
    assert gl.check_payload(_payload(tmp_path, doc, internal=internal), doc) == []


def test_one_notice_file_shared_by_many_entries_is_one_file(tmp_path):
    doc = _doc(bodies=("ceres", "vesta"))
    rows = gl.notice_allowlist(doc)[0]
    assert len(gl.allowlist(doc)) == 6 and len(rows) == 2
    assert all(len(r["required_by"]) == 6 for r in rows.values())
    assert gl.check_payload(_payload(tmp_path, doc), doc) == []


# ------------------------------------------------------------------ the #76 gap: same model, one of several notices missing
@pytest.mark.parametrize("missing", [0, 1])
def test_identical_models_with_one_of_two_required_notices_missing_is_refused(tmp_path, missing):
    doc = _doc()
    gone = NOTICES[missing]
    pay = _payload(tmp_path, doc, skip=(gone["path"],))
    out = gl.check_payload(pay, doc)
    assert out == [f"_internal/{gone['path']}: required notice {gone['notice_id']} ({gone['role']}) of "
                   + ", ".join(f"ceres lod{k} sha256 {_sha(MODEL[k])[:12]}" for k in (0, 1, 2))
                   + " found 0 times in the payload (exactly once required)"]
    assert not any(r.endswith(".glb") or ".glb:" in r for r in out)  # the models themselves are fine


def test_the_cli_refuses_the_same_copy_with_exit_1(tmp_path, monkeypatch):
    doc = _doc()
    pay = _payload(tmp_path, doc, skip=(NOTICES[1]["path"],))
    mpath = tmp_path / "m.json"
    mpath.write_bytes(gl.dumps(doc))
    monkeypatch.setattr(gl, "MANIFEST_PATH", mpath)
    assert gl.main(["check-payload", str(pay)]) == 1
    (pay / "_internal" / NOTICES[1]["path"]).write_bytes(CREDIT)
    assert gl.main(["check-payload", str(pay)]) == 0
    assert gl.main(["validate"]) == 0


# ------------------------------------------------------------------ negative: payload
def test_changed_notice_bytes_are_refused(tmp_path):
    doc = _doc()
    pay = _payload(tmp_path, doc)
    (pay / LIC).write_bytes(LICENSE + b" ")
    assert gl.check_payload(pay, doc) == [f"{LIC}: bytes differ from the recorded size/SHA-256 of notice pack-x/license (license)"]
    (pay / LIC).write_bytes(OTHER)  # a wrong notice (another pack's licence) under the right name
    assert gl.check_payload(pay, doc) == [f"{LIC}: bytes differ from the recorded size/SHA-256 of notice pack-x/license (license)"]


def test_a_second_copy_of_a_notice_elsewhere_is_refused(tmp_path):
    doc = _doc()
    top = NOTICES[0]["path"]  # the same notice next to _internal (a duplicate)
    pay = _payload(tmp_path, doc, extra={top: LICENSE})
    assert gl.check_payload(pay, doc) == [f"{top}: notice pack-x/license not at its canonical place {LIC}"]
    deep = f"_internal/x/{top}"
    pay2 = _payload(tmp_path / "b", doc, extra={deep: LICENSE})
    assert gl.check_payload(pay2, doc) == [f"{deep}: notice pack-x/license not at its canonical place {LIC}"]


def test_a_notice_only_at_the_wrong_place_is_refused_twice(tmp_path):
    doc = _doc()
    wrong = "_internal/assets/bodies/glb/ceres/LICENSE.txt"  # next to the model instead of under notices/
    pay = _payload(tmp_path, doc, skip=(NOTICES[0]["path"],), extra={wrong: LICENSE})
    out = gl.check_payload(pay, doc)
    assert len(out) == 1 and out[0].startswith(f"{LIC}: required notice pack-x/license (license)") and "found 0 times" in out[0]
    moved = "_internal/assets/bodies/glb/notices/pack-y/LICENSE.txt"  # under notices/, in another group
    pay2 = _payload(tmp_path / "b", doc, skip=(NOTICES[0]["path"],), extra={moved: LICENSE})
    out2 = gl.check_payload(pay2, doc)
    assert out2[0] == f"{moved}: under {gl.NOTICE_ROOT}/ but not a notice that an allowlisted model requires"
    assert len(out2) == 2 and "found 0 times" in out2[1]


@pytest.mark.parametrize("rel", ["_internal/assets/bodies/glb/notices/pack-x/EXTRA.txt",
                                 "_internal/assets/bodies/glb/notices/other/LICENSE.txt",
                                 "_internal/Assets/Bodies/GLB/Notices/pack-x/LICENSE.TXT",
                                 "assets/bodies/glb/notices/pack-x/CREDITS.md.bak"])
def test_an_unrequired_file_under_the_notice_folder_is_refused(tmp_path, rel):
    doc = _doc()
    pay = _payload(tmp_path, doc, extra={rel: b"stray"})
    if (pay / LIC).read_bytes() == b"stray":
        # a case-insensitive file system (Windows): the other spelling IS the canonical file, now with other bytes
        assert rel.casefold() == LIC.casefold()
        assert gl.check_payload(pay, doc) == [f"{LIC}: bytes differ from the recorded size/SHA-256 of notice pack-x/license (license)"]
    else:
        assert gl.check_payload(pay, doc) == [f"{rel}: under {gl.NOTICE_ROOT}/ but not a notice that an allowlisted model requires"]


def test_with_nothing_approved_any_notice_file_is_refused_and_an_empty_payload_passes(tmp_path):
    committed = json.loads(gl.MANIFEST_PATH.read_text(encoding="utf-8"))
    pay = tmp_path / "pay"
    (pay / "_internal").mkdir(parents=True)
    assert gl.check_payload(pay, committed) == []
    f = pay / "_internal" / NOTICES[0]["path"]
    f.parent.mkdir(parents=True)
    f.write_bytes(LICENSE)
    assert gl.check_payload(pay, committed) == [f"{LIC}: under {gl.NOTICE_ROOT}/ but not a notice that an allowlisted model requires"]


def test_notices_of_an_entry_that_is_not_releasable_are_not_allowlisted(tmp_path):
    doc = _doc()
    doc["entries"][[e["body_id"] for e in doc["entries"]].index("ceres")]["reuse_confirmed"] = False  # lod0 no longer releasable
    assert len(gl.allowlist(doc)) == 2
    rows = gl.notice_allowlist(doc)[0]
    assert all(len(r["required_by"]) == 2 and not any("lod0" in w for w in r["required_by"]) for r in rows.values())


# ------------------------------------------------------------------ negative: manifest records
def _first_ceres(doc):
    return [e["body_id"] for e in doc["entries"]].index("ceres")


BAD_NOTICE = [
    ("no notice", lambda ns: ns.clear()),
    ("key missing", lambda ns: ns[0].pop("role")),
    ("extra key", lambda ns: ns[0].update(url="x")),
    ("role unknown", lambda ns: ns[0].update(role="licence")),
    ("role not text", lambda ns: ns[0].update(role=["license"])),
    ("id no group", lambda ns: ns[0].update(notice_id="license")),
    ("id upper", lambda ns: ns[0].update(notice_id="Pack-X/license")),
    ("id traversal", lambda ns: ns[0].update(notice_id="../license")),
    ("file name with folder", lambda ns: ns[0].update(file_name="x/LICENSE.txt")),
    ("file name model", lambda ns: ns[0].update(file_name="LICENSE.glb")),
    ("file name hidden", lambda ns: ns[0].update(file_name=".LICENSE.txt")),
    ("path wrong group", lambda ns: ns[0].update(path="assets/bodies/glb/notices/pack-y/LICENSE.txt")),
    ("path next to model", lambda ns: ns[0].update(path="assets/bodies/glb/ceres/LICENSE.txt")),
    ("path other name", lambda ns: ns[0].update(path="assets/bodies/glb/notices/pack-x/LICENCE.txt")),
    ("path backslash", lambda ns: ns[0].update(path="assets\\bodies\\glb\\notices\\pack-x\\LICENSE.txt")),
    ("bytes zero", lambda ns: ns[0].update(bytes=0)),
    ("bytes bool", lambda ns: ns[0].update(bytes=True)),
    ("bytes null", lambda ns: ns[0].update(bytes=None)),
    ("sha upper", lambda ns: ns[0].update(sha256=ns[0]["sha256"].upper())),
    ("sha newline", lambda ns: ns[0].update(sha256=ns[0]["sha256"] + "\n")),
    ("sha null", lambda ns: ns[0].update(sha256=None)),
    ("duplicate record", lambda ns: ns.append(dict(ns[0]))),
    ("duplicate id", lambda ns: ns[1].update(notice_id=ns[0]["notice_id"], path=gl.notice_path(ns[0]["notice_id"], ns[1]["file_name"]))),
    ("duplicate path by case", lambda ns: ns[1].update(notice_id="pack-x/credits", file_name="license.txt",
                                                       path=gl.notice_path("pack-x/credits", "license.txt"))),
    ("duplicate sha", lambda ns: ns[1].update(sha256=ns[0]["sha256"])),
    ("not a list", lambda ns: None),
]


@pytest.mark.parametrize("name,mutate", BAD_NOTICE, ids=[b[0] for b in BAD_NOTICE])
def test_an_approved_entry_with_a_bad_notice_record_is_not_releasable_and_the_manifest_is_invalid(tmp_path, name, mutate):
    doc = _doc()
    i = _first_ceres(doc)
    if name == "not a list":
        doc["entries"][i]["notices"] = {"pack-x/license": NOTICES[0]}
    else:
        mutate(doc["entries"][i]["notices"])
    assert not gl.releasable(doc["entries"][i]), name
    assert gl.problems(doc, _ids()), name
    assert len(gl.allowlist(doc)) == 2  # ceres lod0 dropped: its model is no longer allowlisted
    pay = _payload(tmp_path, _doc())  # the complete copy: lod0 and its notices are now refused/unrequired or still fine
    assert "_internal/assets/bodies/glb/ceres/lod0.glb: not on the GLB release allowlist" in gl.check_payload(pay, doc)


def test_two_entries_disagreeing_about_one_notice_are_a_manifest_error_and_a_payload_refusal(tmp_path):
    doc = _doc()
    i = _first_ceres(doc)
    doc["entries"][i + 1]["notices"][0]["sha256"] = _sha(OTHER)  # lod1 says the licence is other bytes
    doc["entries"][i + 1]["notices"][0]["bytes"] = len(OTHER)
    assert gl.releasable(doc["entries"][i + 1])  # the entry alone looks complete ...
    probs = gl.problems(doc, _ids())
    assert probs == ["notice pack-x/license is recorded with different role/file/path/size/SHA-256 in two entries"]
    out = gl.check_payload(_payload(tmp_path, _doc()), doc)  # ... but the allowlist is inconsistent: refused
    assert "notice pack-x/license is recorded with different role/file/path/size/SHA-256 in two entries" in out
    with pytest.raises(gl.ReleaseManifestError):
        gl.checked(doc, _ids())


def test_two_notice_ids_claiming_one_path_are_refused():
    doc = _doc()
    i = _first_ceres(doc)
    doc["entries"][i + 2]["notices"][0]["notice_id"] = "pack-x/license2"  # same path, other id
    probs = gl.problems(doc, _ids())
    assert probs == [f"{NOTICES[0]['path']}: one path is claimed by two notices (pack-x/license, pack-x/license2)"]


def test_a_pending_entry_may_record_notices_but_they_must_be_well_formed():
    doc = gl.generate(_ids())
    doc["entries"][0]["notices"] = copy.deepcopy(NOTICES)
    assert gl.problems(doc, _ids()) == [] and gl.allowlist(doc) == [] and gl.notice_allowlist(doc)[0] == {}
    doc["entries"][0]["notices"][0]["role"] = "maybe"
    assert gl.problems(doc, _ids())


# ------------------------------------------------------------------ explicit schema compatibility
def _legacy(doc):
    old = copy.deepcopy(doc)
    old["schema"] = gl.LEGACY_SCHEMA
    for e in old["entries"]:
        e.pop("notices")
    return old


def test_the_committed_manifest_is_schema_2_generated_all_pending_with_no_notices():
    committed = json.loads(gl.MANIFEST_PATH.read_text(encoding="utf-8"))
    assert committed["schema"] == gl.SCHEMA == "ets.body_glb_release/2"
    assert gl.MANIFEST_PATH.read_bytes() == gl.dumps(gl.generate(_ids()))
    assert {e["rights_status"] for e in committed["entries"]} == {"PENDING"} and len(committed["entries"]) == 126
    assert all(e["notices"] == [] for e in committed["entries"]) and gl.allowlist(committed) == []
    assert gl.problems(committed, _ids()) == []


def test_a_schema_1_manifest_that_approves_nothing_is_still_read_with_the_same_empty_result(tmp_path):
    old = _legacy(gl.generate(_ids()))
    assert set(old["entries"][0]) == gl.ENTRY_KEYS_V1
    assert gl.problems(old, _ids()) == [] and gl.allowlist(old) == [] and gl.notice_allowlist(old) == ({}, [])
    pay = tmp_path / "p"
    (pay / "_internal").mkdir(parents=True)
    assert gl.check_payload(pay, old) == []


MAIN76_PURPOSE = ("Installer allowlist preparation for the 42 main bodies x 3 GLB LODs. No model file is in git or in the package. "
                  "An entry may be packaged only after its exact bytes and SHA-256, a rights decision with evidence and the reuse "
                  "of those bytes are recorded; synthetic or test files never qualify. Generated by tools/body_glb_release_allowlist.py.")
MAIN76_MANIFEST_SHA256 = "cb64a572a8d71b91a5f07520427f27c990d865473a44d3c1a9b5e8e67c3d3c4a"  # build/body_glb_release_manifest.json at 3e2bf09


def test_main_76_committed_manifest_bytes_are_a_valid_schema_1_document():
    """The exact bytes of main #76's manifest (schema /1, rebuilt here and pinned by SHA-256) still validate, approve nothing
    and give the same empty allowlist."""
    old = _legacy(gl.generate(_ids()))
    old["purpose"] = MAIN76_PURPOSE
    assert _sha(gl.dumps(old)) == MAIN76_MANIFEST_SHA256
    assert gl.problems(old, _ids()) == [] and gl.allowlist(old) == []


def test_schema_1_cannot_approve_anything_because_it_cannot_link_notices():
    old = _legacy(_doc())
    i = _first_ceres(old)
    assert not gl.releasable(old["entries"][i])
    assert any("no notices are recorded" in d for d in gl.approval_defects(old["entries"][i]))
    probs = gl.problems(old, _ids())
    assert any("needs schema ets.body_glb_release/2" in p for p in probs)
    assert gl.allowlist(old) == []


@pytest.mark.parametrize("case", ["v2 without notices", "v1 with notices", "unknown schema", "v3"])
def test_no_silent_upgrade_or_downgrade(case):
    doc = gl.generate(_ids())
    if case == "v2 without notices":
        doc["entries"][4].pop("notices")
    elif case == "v1 with notices":
        doc["schema"] = gl.LEGACY_SCHEMA
    elif case == "unknown schema":
        doc["schema"] = "ets.body_glb_release"
    else:
        doc["schema"] = "ets.body_glb_release/3"
    assert gl.problems(doc, _ids())


# ------------------------------------------------------------------ installer staging (tools/stage_release_assets.py)
def test_staging_refuses_any_notice_or_model_that_is_not_allowlisted():
    doc = gl.generate(_ids())
    ok = [("assets/bodies/body_asset_ids.json", b"{}"), ("data/x.json", b"{}")]
    assert gl.check_files(ok, doc) == [] and gl.check_files(ok, None) == []
    bad = ok + [(NOTICES[0]["path"], LICENSE)]
    assert gl.check_files(bad, doc) == [f"{NOTICES[0]['path']}: under {gl.NOTICE_ROOT}/ but not a notice that an allowlisted model requires"]


def test_staging_needs_every_allowlisted_model_and_notice_with_its_bytes():
    doc = _doc()
    files = sorted([(e["payload_path"], MODEL[e["lod"]]) for e in doc["entries"] if gl.releasable(e)]
                   + [(NOTICES[0]["path"], LICENSE), (NOTICES[1]["path"], CREDIT)])
    listing = [(p, (lambda d=d: d)) for p, d in files]
    assert gl.check_files(listing, doc) == []
    short = [x for x in listing if x[0] != NOTICES[1]["path"]]
    assert [r.split(":")[0] for r in gl.check_files(short, doc)] == [NOTICES[1]["path"]]
    changed = [(p, (lambda: OTHER) if p == NOTICES[0]["path"] else r) for p, r in listing]
    assert gl.check_files(changed, doc) == [f"{NOTICES[0]['path']}: bytes differ from the recorded size/SHA-256 of notice pack-x/license (license)"]


def _git(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout


def _repo(tmp_path, files: dict[str, bytes]):
    repo = tmp_path / "repo"
    for rel, data in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_bytes(data)
    _git(repo.parent, "init", "-q", str(repo))
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "t")
    return repo, _git(repo, "rev-parse", "HEAD").strip()


IDS_BYTES = (ROOT / "assets/bodies/body_asset_ids.json").read_bytes()


def test_the_stager_reads_the_release_manifest_of_the_staged_commit(tmp_path):
    staged = [("assets/bodies/body_asset_ids.json", IDS_BYTES), (NOTICES[0]["path"], LICENSE)]
    repo, c = _repo(tmp_path, {"assets/bodies/body_asset_ids.json": IDS_BYTES, sa.GLB_RELEASE_MANIFEST: gl.dumps(gl.generate(_ids()))})
    out = sa.glb_release_refusals(c, staged, repo)
    assert out == [f"{NOTICES[0]['path']}: under {gl.NOTICE_ROOT}/ but not a notice that an allowlisted model requires"]
    assert sa.glb_release_refusals(c, staged[:1], repo) == []


def test_the_stager_refuses_a_release_manifest_that_does_not_validate(tmp_path):
    bad = gl.generate(_ids())
    bad["entries"][0]["notices"] = "pack-x/license"
    repo, c = _repo(tmp_path, {"assets/bodies/body_asset_ids.json": IDS_BYTES, sa.GLB_RELEASE_MANIFEST: gl.dumps(bad)})
    out = sa.glb_release_refusals(c, [], repo)
    assert out and all(o.startswith(sa.GLB_RELEASE_MANIFEST + ":") for o in out) and "notices must be a list" in out[0]


def test_the_stager_without_a_release_manifest_is_an_empty_allowlist(tmp_path):
    repo, c = _repo(tmp_path, {"data/a.json": b"{}"})
    assert sa.glb_release_refusals(c, [("data/a.json", b"{}")], repo) == []
    assert sa.glb_release_refusals(c, [(NOTICES[0]["path"], LICENSE)], repo) != []


def test_staging_this_commit_passes_the_allowlist_check(tmp_path):
    """The real stage of HEAD (as CI and the build script run it) goes through the new check."""
    out = tmp_path / "stage"
    r = subprocess.run([sys.executable, "tools/stage_release_assets.py", "--out", str(out), "--strict"], cwd=ROOT,
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert not [p for p in out.rglob("*") if gl.NOTICE_ROOT in p.as_posix() or p.suffix.lower() in (".glb", ".gltf")]


# ------------------------------------------------------------------ the original synthetic Ceres slice is unchanged
def test_the_synthetic_ceres_slice_is_still_refused_exactly_as_before(tmp_path):
    from build import body_slice_selftest as S
    from tools import body_slice_fixture as F

    pay = tmp_path / "copy"
    for rel, data in F.files().items():
        f = pay / "_internal" / S.GLB_ROOT / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
    committed = json.loads(gl.MANIFEST_PATH.read_text(encoding="utf-8"))
    out = gl.check_payload(pay, committed)
    assert out == [f"_internal/{S.GLB_ROOT}/{S.LOD_REL[k]}: not on the GLB release allowlist" for k in (0, 1, 2)]
    assert not S.NOTICE_REL.startswith("notices/")  # its own test notice is not a release notice


# ------------------------------------------------------------------ (2) area- vs volume-equivalent radii
ASTEROIDS = ("bennu", "ryugu", "vesta", "psyche", "apophis")
CATALOGUE_AREA = ("phobos", "deimos", "ceres", "pallas", "hygiea")
# The independent Windows review: registered radius = volume-equivalent within 0.001 m; area-equivalent would be these
AREA_EQ_REVIEW_M = {"bennu": 258.287, "ryugu": 471.883, "psyche": 113581.118}
REGISTERED_M = {"bennu": 244.615, "ryugu": 449.065, "vesta": 261459.409, "psyche": 111212.276, "apophis": 167.899}


@pytest.fixture(scope="module")
def radii():
    out = {}
    for b in ASTEROIDS:
        out[b] = T.mesh_equivalent_radii_m(ROOT / f"assets/maps/asteroids/{b}/surface_provinces.npz", "triangles")
    for b in CATALOGUE_AREA:
        z = next((ROOT / f"assets/maps/provinces/{b}").glob("*.npz"))
        out[b] = T.mesh_equivalent_radii_m(z, "faces")
    return out


@pytest.mark.parametrize("b", ASTEROIDS)
def test_asteroid_rows_are_the_volume_equivalent_radius_of_their_mesh(radii, b):
    area_m, vol_m = radii[b]
    ref = C.body_table()[b]
    assert ref.radius_m == REGISTERED_M[b]  # the number did not change
    assert abs(ref.radius_m - vol_m) <= 0.001 and abs(ref.radius_m - area_m) > 1.0
    assert ref.radius_kind == "volume_equivalent" and ref.radius_basis == C.RADIUS_KINDS["volume_equivalent"]
    if b in AREA_EQ_REVIEW_M:
        assert round(area_m, 3) == AREA_EQ_REVIEW_M[b]


@pytest.mark.parametrize("b", CATALOGUE_AREA)
def test_area_equivalent_catalogue_rows_stay_area_equivalent(radii, b):
    area_m, vol_m = radii[b]
    ref = C.body_table()[b]
    assert abs(ref.radius_m - area_m) <= 0.001 and abs(ref.radius_m - vol_m) > 1.0
    assert ref.radius_kind == "area_equivalent"


def test_the_source_files_are_unchanged_and_say_volume_equivalent_where_they_say_anything():
    for b in ASTEROIDS:
        m = json.loads((ROOT / f"assets/maps/asteroids/{b}/surface_runtime_manifest.json").read_text(encoding="utf-8"))
        assert round(m["radius_km"] * 1000.0, 3) == REGISTERED_M[b]
    hub = (ROOT / "game/surface_hub/dialog.py").read_text(encoding="utf-8")
    assert "체적 등가 반경" in hub  # the surface view already called the asteroid radius volume-equivalent


def test_only_the_five_asteroid_kinds_changed_every_other_row_is_as_main_76():
    kinds = {b: r.radius_kind for b, r in C.body_table().items()}
    assert {b for b, k in kinds.items() if k == "area_equivalent"} == set(CATALOGUE_AREA)
    assert {b for b, k in kinds.items() if k == "volume_equivalent"} == set(ASTEROIDS) | {"haumea"}
    assert sorted(set(kinds.values())) == sorted(C.RADIUS_KINDS)
    counts = {k: sum(v == k for v in kinds.values()) for k in C.RADIUS_KINDS}
    assert counts["area_equivalent"] == 5 and counts["volume_equivalent"] == 6 and sum(counts.values()) == 42


def test_the_id_tool_classifies_by_the_mesh_and_refuses_without_evidence():
    assert T.equivalent_kind("x", 100.0, 100.0005, 90.0) == "area_equivalent"
    assert T.equivalent_kind("x", 90.0, 100.0, 90.0009) == "volume_equivalent"
    with pytest.raises(ValueError, match="neither"):
        T.equivalent_kind("x", 95.0, 100.0, 90.0)
    with pytest.raises(ValueError, match="both"):
        T.equivalent_kind("x", 100.0, 100.0, 100.0005)
    with pytest.raises(ValueError, match="neither"):
        T.equivalent_kind("x", 90.002, 100.0, 90.0)  # 2 mm off: not within the 0.001 m tolerance
    doc = json.loads((ROOT / C.TABLE_PATH).read_text(encoding="utf-8"))
    assert T.build_ids({b["body_id"]: b for b in doc["bodies"]}) == doc
    assert "area_equivalent / volume_equivalent" in doc["note"]


@pytest.mark.parametrize("kind", ["area", "volume", "equivalent", "", None, "Area_Equivalent", "volume-equivalent"])
def test_the_table_refuses_an_unknown_radius_kind(kind):
    doc = json.loads((ROOT / C.TABLE_PATH).read_text(encoding="utf-8"))
    doc["bodies"][-1]["radius_kind"] = kind
    with pytest.raises(ValueError, match="radius_kind"):
        C.parse_table(doc)


def test_the_irregular_checks_are_exactly_as_before():
    """Volume-equivalent asteroid rows are still judged as irregular bodies; Haumea (volume-equivalent ellipsoid) is not."""
    import importlib

    from game.engine1.adapters import model_view as MV

    V = importlib.import_module("game.body_assets.validate")  # the package exports a function of the same name

    t = C.body_table()
    for b in ASTEROIDS + CATALOGUE_AREA:
        assert t[b].irregular_shape, b
        assert V._extent(t[b]) == V.IRREGULAR_EXTENT
    assert not t["haumea"].irregular_shape and t["haumea"].radius_kind == "volume_equivalent"
    assert sum(r.irregular_shape for r in t.values()) == 10

    class _P:
        def __init__(self, v):
            self.kind, self.vertices = "body", v

    class _Mesh:
        def __init__(self, r):
            g = np.random.default_rng(0).normal(size=(400, 3))
            self.parts = [_P(g / np.linalg.norm(g, axis=1)[:, None] * r * np.array([1.6, 1.0, 0.6]))]
            self.body_radius = float(np.mean(np.linalg.norm(self.parts[0].vertices, axis=1)))

        def extent(self, kind):
            return np.abs(self.parts[0].vertices).max(0)

    ref = t["bennu"]
    sc = MV.scale_check(_Mesh(ref.mean_radius_m * 1.2), 1.0, ref)
    assert sc["ok"] and sc["main_radius_kind"] == "volume_equivalent" and "same volume" in sc["main_radius_basis"]
    lo, hi = MV.IRREGULAR_SCALE
    assert lo <= sc["ratio"] <= hi and not (MV.ROUND_SCALE[0] <= sc["ratio"] <= MV.ROUND_SCALE[1])


def test_area_and_volume_definitions_are_distinct_words():
    a, v = C.RADIUS_KINDS["area_equivalent"], C.RADIUS_KINDS["volume_equivalent"]
    assert "surface area" in a and "volume" not in a and "volume" in v and "area" not in v
    assert math.isclose(C.body_table()["bennu"].mean_radius_m, 244.615)


def test_both_installer_ci_jobs_run_this_file():
    ci = (ROOT / ".github" / "workflows" / "installer-foundation.yml").read_text(encoding="utf-8")
    assert ci.count("tests/test_m5d_body_notice_radius_p0.py") == 2
