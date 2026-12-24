"""Installer celestial metadata R1: the S32 catalogue and external manifest ship with exact bytes; kernels stay external;
the 42 x 3 GLB release allowlist is prepared but empty.

Kernel tests (19 satellites on the real files) run only with EARTHTOSPACE_SKY_KERNEL_DIR (DE440 set) and
ETS_TEST_SKY_SATELLITE_DIR (the five NAIF satellite kernels); the kernels are never in the repository."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import game.core  # noqa: F401 - import order (game.core before game.space/sky users)
from build import installer_selftest as st
from game.engine1.adapters import dated_sky as D
from game.sky import ext_manifest as M
from game.sky import source_catalog as SC
from game.sky.provider import ENV_KERNEL_DIR
from tools import audit_release_payload as au
from tools import body_glb_release_allowlist as gl
from tools import sky_satellite_offline_check as oc
from tools import stage_release_assets as sra

ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / "build" / "release_assets_policy.json"
CAT, MAN = "assets/sky/s32_source_catalog.json", "assets/sky/s32_ext_manifest.json"
CAT_SHA, MAN_SHA = "640ad727568d716d6a3af7ed80bde1d04c95b33b09b971db8bd4f1d72ff37fdf", "300c8e1f809cb7177f20e63ba89d9c5fcfd9beeb7e26a94470db7c89ee2db61d"
CAT_BYTES, MAN_BYTES = 107753, 12486
KDIR, SDIR = os.environ.get(ENV_KERNEL_DIR, ""), os.environ.get("ETS_TEST_SKY_SATELLITE_DIR", "")
needs_kernels = pytest.mark.skipif(not (KDIR and SDIR), reason="official kernels are external: set EARTHTOSPACE_SKY_KERNEL_DIR and ETS_TEST_SKY_SATELLITE_DIR")


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _repo(tmp_path: Path, files: dict[str, bytes]) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "core.autocrlf", "false")
    for rel, data in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "x")
    return repo


GOOD = {"data/scenario.json": b'{"a":1}', "game/themes/builtin/antique/theme.json": b'{"theme_id":"builtin.antique"}',
        "assets/maps/earth/earth_geo.json": b'{"geo":1}', "assets/THIRD_PARTY_ASSETS.md": b"credits"}


# ------------------------------------------------------------------ exact files, exact bytes, schema, no private data


def test_the_two_files_are_the_exact_current_bytes_and_the_manifest_pins_the_catalogue():
    cat, man = (ROOT / CAT).read_bytes(), (ROOT / MAN).read_bytes()
    assert (len(cat), hashlib.sha256(cat).hexdigest()) == (CAT_BYTES, CAT_SHA)
    assert (len(man), hashlib.sha256(man).hexdigest()) == (MAN_BYTES, MAN_SHA)
    m = json.loads(man)
    assert m["catalogue"]["path"] == CAT and m["catalogue"]["sha256"] == CAT_SHA
    assert M.checked(M.load(), SC.loads(cat), cat) is not None  # the game's own strict validators
    assert SC.loads(cat)["schema"] == "ets.sky.source_catalog/1" and m["schema"] == "ets.sky.s32_ext_manifest/1"
    # the files keep saying the kernels and papers they list are not redistributed (the validators require it)
    assert json.loads(cat)["redistribution"] == "NOT_APPROVED" and m["redistribution"] == "NOT_APPROVED"


def test_the_policy_stages_both_as_exact_pinned_files_and_still_refuses_every_kernel_and_model():
    p = json.loads(POLICY.read_text(encoding="utf-8"))
    g = {x["id"]: x for x in p["groups"]}
    assert (g["s32-source-catalog"]["prefix"], g["s32-source-catalog"]["sha256"]) == (CAT, CAT_SHA)
    assert (g["s32-ext-manifest"]["prefix"], g["s32-ext-manifest"]["sha256"]) == (MAN, MAN_SHA)
    assert all(g[k]["status"] == "STAGED_APPROVED_TRACKED" and g[k]["evidence"] for k in ("s32-source-catalog", "s32-ext-manifest"))
    never = {r["id"]: r for r in p["never"]}
    assert set(never) == {"glb", "kernels"}  # only the two S32 rules left 'never'
    assert {"*.bsp", "*.tpc", "*.bpc", "*/kernels/*"} <= set(never["kernels"]["patterns"])
    assert {"*.glb", "*.gltf"} <= set(never["glb"]["patterns"])
    assert p["release_rights_signoff"] == "NOT_GIVEN"  # staging is not a public-release decision


def test_the_two_files_pass_the_content_gate_and_hold_no_private_identifier():
    pol = sra.load_policy(POLICY)
    for rel in (CAT, MAN):
        data = (ROOT / rel).read_bytes()
        assert sra.content_gate(rel, data, pol) == []
        text = data.decode("utf-8")
        for bad in ("claude.ai", "session_", "/home/", "/root/", "C:\\", "D:\\", "localhost", "file://", "http://"):
            assert bad not in text, (rel, bad)
        assert re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}", text) == []  # no e-mail ("801@8" is Horizons' body@centre)
        hosts = {u.split("/")[2] for u in re.findall(r"https://[^\"\s]+", text)}
        assert hosts <= {"arxiv.org", "astro.troja.mff.cuni.cz", "data.darts.isas.jaxa.jp", "doi.org", "echo.jpl.nasa.gov",
                         "naif.jpl.nasa.gov", "par.nsf.gov", "sbnarchive.psi.edu", "ssd.jpl.nasa.gov", "www.eso.org"}


# ------------------------------------------------------------------ staging


def test_real_tree_stages_both_with_the_pinned_hashes(tmp_path):
    m = sra.stage(tmp_path / "s", "HEAD", POLICY, True, cwd=ROOT)
    files = {f["path"]: f for f in m["files"]}
    assert (files[CAT]["sha256"], files[CAT]["bytes"], files[CAT]["group"]) == (CAT_SHA, CAT_BYTES, "s32-source-catalog")
    assert (files[MAN]["sha256"], files[MAN]["bytes"], files[MAN]["group"]) == (MAN_SHA, MAN_BYTES, "s32-ext-manifest")
    assert (tmp_path / "s" / CAT).read_bytes() == (ROOT / CAT).read_bytes()
    assert not any(f.endswith((".bsp", ".tpc", ".bpc", ".glb", ".gltf")) for f in files)


def test_staging_the_exact_bytes_in_a_fresh_repository_is_deterministic(tmp_path):
    repo = _repo(tmp_path, {**GOOD, CAT: (ROOT / CAT).read_bytes(), MAN: (ROOT / MAN).read_bytes()})
    a = sra.stage(tmp_path / "a", "HEAD", POLICY, True, cwd=repo)
    b = sra.stage(tmp_path / "b", "HEAD", POLICY, True, cwd=repo)
    assert a["tree_sha256"] == b["tree_sha256"] and (tmp_path / "a" / sra.MANIFEST_NAME).read_bytes() == (tmp_path / "b" / sra.MANIFEST_NAME).read_bytes()
    assert {f["path"]: f["sha256"] for f in a["files"] if f["path"].startswith("assets/sky/")} == {CAT: CAT_SHA, MAN: MAN_SHA}


@pytest.mark.parametrize("which", [CAT, MAN])
def test_one_changed_byte_stops_staging(tmp_path, which):
    files = {**GOOD, CAT: (ROOT / CAT).read_bytes(), MAN: (ROOT / MAN).read_bytes()}
    files[which] = files[which].replace(b"NOT_APPROVED", b"NOT_APPROVEd", 1)
    repo = _repo(tmp_path, files)
    with pytest.raises(sra.StageError, match="pinned in the policy"):
        sra.stage(tmp_path / "s", "HEAD", POLICY, False, cwd=repo)
    assert not (tmp_path / "s").exists()


def test_a_pin_needs_an_exact_file_and_a_full_hash(tmp_path):
    pol = sra.load_policy(POLICY)
    bad = json.loads(json.dumps(pol))
    next(g for g in bad["groups"] if g["id"] == "earth-map")["sha256"] = CAT_SHA  # a folder prefix cannot be pinned
    with pytest.raises(sra.StageError, match="exact file prefix"):
        sra.check_pins([], {}, bad)
    bad2 = json.loads(json.dumps(pol))
    next(g for g in bad2["groups"] if g["id"] == "s32-ext-manifest")["sha256"] = MAN_SHA[:40]
    with pytest.raises(sra.StageError, match="64-hex"):
        sra.check_pins([], {}, bad2)


# ------------------------------------------------------------------ payload audit and packaged self-test


def _payload(tmp_path: Path, cat: bytes | None, man: bytes | None) -> Path:
    p = tmp_path / "payload"
    sky = p / "_internal" / "assets" / "sky"
    sky.mkdir(parents=True)
    (p / "EarthtoSpace.exe").write_bytes(b"MZ clean " * 40)
    if cat is not None:
        (sky / "s32_source_catalog.json").write_bytes(cat)
    if man is not None:
        (sky / "s32_ext_manifest.json").write_bytes(man)
    return p


def test_audit_accepts_the_consistent_pair_and_refuses_every_broken_one(tmp_path):
    cat, man = (ROOT / CAT).read_bytes(), (ROOT / MAN).read_bytes()
    cases = {"ok": (cat, man, None), "catalogue alone": (cat, None, "without its external manifest"),
             "manifest alone": (None, man, "without the catalogue"), "catalogue changed": (cat + b" ", man, "differ from the SHA-256"),
             "manifest unreadable": (cat, b"{not json", "unreadable")}
    for i, (name, (c, m, why)) in enumerate(cases.items()):
        rep = au.audit(_payload(tmp_path / str(i), c, m), tmp_path / "checkout", inspect=False)
        if why is None:
            assert rep["ok"] and rep["forbidden"] == [], name
        else:
            assert not rep["ok"] and any(why in f["why"] for f in rep["forbidden"]), name


def test_the_packaged_self_test_finds_both_through_the_game_loaders():
    rep = st._Report()
    info = st._step_sky_metadata(rep)
    assert rep.checks[-1]["ok"], rep.checks[-1]
    assert info == {"catalogue_sha256": CAT_SHA, "manifest_sha256": MAN_SHA, "catalogue_bodies": 32, "manifest_files": 8}


def test_the_self_test_reports_a_missing_or_corrupt_metadata_file_as_a_failed_check(tmp_path, monkeypatch):
    monkeypatch.setattr(SC, "CATALOG_PATH", tmp_path / "missing.json")
    rep = st._Report()
    assert st._step_sky_metadata(rep) == {} and not rep.checks[-1]["ok"]
    monkeypatch.setattr(SC, "CATALOG_PATH", ROOT / CAT)
    bad = tmp_path / "m.json"
    bad.write_text(json.dumps({**json.loads((ROOT / MAN).read_text(encoding="utf-8")), "catalogue": {"path": CAT, "commit": "x", "sha256": "0" * 64}}), encoding="utf-8")
    monkeypatch.setattr(M, "MANIFEST_PATH", bad)
    rep = st._Report()
    st._step_sky_metadata(rep)
    assert not rep.checks[-1]["ok"] and "ManifestError" in rep.checks[-1]["detail"]


def test_the_bundle_check_accepts_both_files_when_they_are_staged(tmp_path):
    app = tmp_path / "app"
    for rel in (CAT, MAN):
        (app / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, app / rel)
    manifest = tmp_path / "STAGE_MANIFEST.json"
    files = [{"path": r, "bytes": (ROOT / r).stat().st_size, "sha256": hashlib.sha256((ROOT / r).read_bytes()).hexdigest()} for r in (CAT, MAN)]
    # acceptance R2: a manifest must also carry its totals and tree hash (st.manifest_problems)
    manifest.write_text(json.dumps({"files": files, "totals": {"files": 2}, "tree_sha256": st.manifest_tree_hash(files)}), encoding="utf-8")
    assert st.verify_bundle(app, manifest) == []
    (app / CAT).write_bytes((ROOT / CAT).read_bytes() + b"\n")
    assert st.verify_bundle(app, manifest) == [f"changed: {CAT}"]


# ------------------------------------------------------------------ satellites: external, opt-in, honest when absent


def test_satellites_stay_off_by_default_and_report_why_without_kernels(monkeypatch):
    monkeypatch.delenv(D.ENV_SATELLITES, raising=False)
    assert D.SATELLITES_DEFAULT_ON is False and D.open_satellites(object()).state == D.SAT_OFF
    assert D.open_satellites(None, on=True).state == D.SAT_NO_BASE
    assert D.open_satellites(object(), on=True, folder=" ").state == D.SAT_NO_DIR


class _Base:
    class spk:  # noqa: N801 - mimics SkyProvider.spk
        @staticmethod
        def covers(*_a):
            return True

    kernel_dir = "."


def test_missing_or_corrupt_shipped_metadata_draws_no_moon_and_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(SC, "CATALOG_PATH", tmp_path / "missing.json")
    s = D.open_satellites(_Base(), on=True, folder=tmp_path)
    assert s.state == D.SAT_FAILED and s.sky is None and "위성 자료 목록" in s.reason()
    monkeypatch.setattr(SC, "CATALOG_PATH", ROOT / CAT)
    bad = tmp_path / "bad_manifest.json"
    bad.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(M, "MANIFEST_PATH", bad)
    s = D.open_satellites(_Base(), on=True, folder=tmp_path)
    assert s.state == D.SAT_FAILED and s.sky is None


def test_the_satellite_self_test_step_is_not_run_without_kernels_and_fails_loudly_on_wrong_folders(tmp_path):
    rep = st._Report()
    assert st._step_sky_satellites(rep, {})["status"] == "NOT_RUN" and rep.checks == []
    info = st._step_sky_satellites(rep, {ENV_KERNEL_DIR: str(tmp_path), D.ENV_SATELLITE_DIR: str(tmp_path)})
    assert info["status"] == "RUN" and not rep.checks[-1]["ok"]  # asked for, but no verified base set: a failed check
    assert str(tmp_path) not in json.dumps(info)  # no folder path in the report


def test_no_new_code_downloads_or_bundles_anything():
    for rel in ("build/installer_selftest.py", "tools/sky_satellite_offline_check.py", "tools/body_glb_release_allowlist.py"):
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert not any(w in src for w in ("urllib", "requests", "socket", "http.client", "urlopen")), rel


def test_offline_instructions_list_the_five_files_with_exact_size_and_md5(tmp_path):
    files = oc.needed_files()
    m = json.loads((ROOT / MAN).read_text(encoding="utf-8"))["files"]
    assert [f["file"] for f in files] == sorted(D.SATELLITE_FILES)
    assert sum(len(f["moons"]) for f in files) == 19 and sorted(b for f in files for b in f["moons"]) == sorted(D.SATELLITES)
    for f in files:
        assert (f["bytes"], f["md5"], f["url"]) == (m[f["file"]]["bytes"], m[f["file"]]["md5"], m[f["file"]]["url"])
        assert f["url"].startswith("https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/satellites/")
    (tmp_path / "jup365.bsp").write_bytes(b"\0" * 10)  # truncated download
    rows = {r["file"]: r["state"] for r in oc.check_folder(tmp_path, files)}
    assert rows["jup365.bsp"] == "wrong_size" and rows["mar099.bsp"] == "missing"


@needs_kernels
def test_the_19_satellites_have_positions_on_four_dates_from_the_real_kernels():
    rep = st._Report()
    info = st._step_sky_satellites(rep, {ENV_KERNEL_DIR: KDIR, D.ENV_SATELLITE_DIR: SDIR})
    assert rep.checks[-1]["ok"], rep.checks[-1]
    assert info["satellite_state"] == D.SAT_OPEN and set(info["files"].values()) == {"ok"}
    assert [r["positions"] for r in info["dates"]] == [19, 19, 19, 19]
    assert all("observed" not in r["evidence"] and "none" not in r["evidence"] for r in info["dates"])  # honest words only
    assert info == st._step_sky_satellites(st._Report(), {ENV_KERNEL_DIR: KDIR, D.ENV_SATELLITE_DIR: SDIR})  # deterministic
    rows = oc.check_folder(Path(SDIR), oc.needed_files())
    assert {r["state"] for r in rows} == {"ok"}


# ------------------------------------------------------------------ 42 x 3 GLB release allowlist (no model ships)


def _ids():
    return json.loads((ROOT / "assets/bodies/body_asset_ids.json").read_text(encoding="utf-8"))


def test_the_glb_release_manifest_is_the_generated_bytes_126_pending_entries_and_an_empty_allowlist():
    doc = json.loads(gl.MANIFEST_PATH.read_text(encoding="utf-8"))
    assert gl.MANIFEST_PATH.read_bytes() == gl.dumps(gl.generate(_ids()))  # deterministic, byte for byte
    assert gl.problems(doc, _ids()) == []
    assert len(doc["entries"]) == 126 and {e["rights_status"] for e in doc["entries"]} == {"PENDING"}
    assert all(e["sha256"] is None and e["bytes"] is None and e["evidence"] is None and e["reuse_confirmed"] is False for e in doc["entries"])
    assert gl.allowlist(doc) == []
    assert not gl.MANIFEST_PATH.relative_to(ROOT).as_posix().startswith(tuple(json.loads(POLICY.read_text(encoding="utf-8"))["roots"]))  # never staged


# P0 (schema /2): an approved record must also link its required notice(s); one synthetic notice, made here, never shipped
NOTICE_BYTES = b"Synthetic test notice (P0): not a real licence; approves nothing.\n"
NOTICE = {"notice_id": "pack-t/license", "role": "license", "file_name": "LICENSE.txt",
          "path": "assets/bodies/glb/notices/pack-t/LICENSE.txt", "bytes": len(NOTICE_BYTES),
          "sha256": hashlib.sha256(NOTICE_BYTES).hexdigest()}


def _with_notice(base):
    f = base / NOTICE["path"]
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(NOTICE_BYTES)


def _approved(e, **kw):
    return {**e, "rights_status": "APPROVED", "evidence": "decision record X", "bytes": 10, "sha256": "a" * 64, "reuse_confirmed": True,
            "source": "private pack v1", "notices": [dict(NOTICE)], **kw}


def test_only_a_fully_recorded_real_entry_is_releasable_and_synthetic_or_fixture_files_never_are():
    doc = gl.generate(_ids())
    e0 = doc["entries"][0]
    assert gl.releasable(_approved(e0))
    for kw in ({"evidence": ""}, {"sha256": None, "bytes": None}, {"reuse_confirmed": False}, {"synthetic": True},
               {"source": "tests/body_asset_fixtures.py"}, {"source": "synthetic sphere"}, {"bytes": True}, {"sha256": "A" * 64},
               {"notices": []}, {"notices": [{**NOTICE, "sha256": "A" * 64}]}):  # P0: no notice / a malformed notice
        assert not gl.releasable(_approved(e0, **kw)), kw
        bad = json.loads(json.dumps(doc))
        bad["entries"][0] = _approved(e0, **kw)
        assert gl.problems(bad, _ids()), kw  # an APPROVED entry that is not complete is a manifest error


def test_the_manifest_must_cover_exactly_the_42_ids_in_order_and_three_lods():
    doc = gl.generate(_ids())
    for mutate in (lambda d: d["entries"].pop(), lambda d: d["entries"].reverse(),
                   lambda d: d["entries"][3].update(payload_path="assets/bodies/glb/x/lod0.glb"),
                   lambda d: d["entries"][0].update(extra=1), lambda d: d.update(lod_order="0_is_coarsest")):
        bad = json.loads(json.dumps(doc))
        mutate(bad)
        assert gl.problems(bad, _ids())


def test_check_payload_refuses_any_glb_not_on_the_allowlist_and_accepts_only_exact_allowlisted_bytes(tmp_path):
    doc = gl.generate(_ids())
    pay = tmp_path / "p"
    f = pay / "_internal" / "assets" / "bodies" / "glb" / "sun" / "lod0.glb"
    f.parent.mkdir(parents=True)
    f.write_bytes(b"glTF" + b"\0" * 6)
    assert gl.check_payload(pay, doc) == ["_internal/assets/bodies/glb/sun/lod0.glb: not on the GLB release allowlist"]
    _with_notice(pay / "_internal")  # P0: the approved model's required notice is in the payload too
    data = f.read_bytes()
    doc["entries"][0] = _approved(doc["entries"][0], bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
    assert gl.check_payload(pay, doc) == []
    f.write_bytes(data + b"x")
    assert gl.check_payload(pay, doc) == ["_internal/assets/bodies/glb/sun/lod0.glb: bytes differ from the allowlisted size/SHA-256"]
    assert au.audit(pay, tmp_path / "c", inspect=False)["ok"] is False  # the payload audit still refuses every GLB today


def test_the_installer_ci_checks_the_pinned_metadata_and_the_glb_allowlist_in_the_real_payload():
    ci = (ROOT / ".github/workflows/installer-foundation.yml").read_text(encoding="utf-8")
    assert "tools/body_glb_release_allowlist.py check-payload dist/stable_app" in ci
    assert f"'dist\\stable_app\\_internal\\assets\\sky\\s32_source_catalog.json' = '{CAT_SHA}'" in ci
    assert f"'dist\\stable_app\\_internal\\assets\\sky\\s32_ext_manifest.json' = '{MAN_SHA}'" in ci
    assert ci.count("tests/test_installer_celestial_metadata.py") == 2  # Linux and Windows test lists


def test_the_glb_release_manifest_is_never_line_converted_on_checkout():
    # A Windows checkout with core.autocrlf would otherwise hold CRLF bytes and fail the byte-for-byte comparison.
    attrs = (ROOT / ".gitattributes").read_text(encoding="utf-8").splitlines()
    assert "build/body_glb_release_manifest.json -text" in attrs
    assert b"\r" not in gl.MANIFEST_PATH.read_bytes()
