"""Installer foundation: only approved, tracked assets are staged, with a deterministic manifest and hash."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from tools import stage_release_assets as sra

ROOT = Path(__file__).resolve().parents[1]
GIT = shutil.which("git")
pytestmark = pytest.mark.skipif(GIT is None, reason="git not available")
POLICY = ROOT / "build" / "release_assets_policy.json"


def _git(repo: Path, *args: str) -> str:
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, check=True, text=True, env=env).stdout


def _repo(tmp_path: Path, files: dict[str, bytes], name: str = "repo") -> Path:
    repo = tmp_path / name
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "core.autocrlf", "false")
    for rel, data in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "c")
    return repo


GOOD = {
    "data/scenario.json": b'{"a":1}',
    "game/themes/builtin/antique/theme.json": b'{"theme_id":"builtin.antique"}',
    "assets/maps/earth/earth_geo.json": b'{"geo":1}',
    "assets/THIRD_PARTY_ASSETS.md": b"credits",
}


def _stage(repo: Path, out: Path, strict: bool = True) -> dict:
    return sra.stage(out, "HEAD", POLICY, strict, cwd=repo)


def test_only_the_committed_blobs_are_staged(tmp_path):
    repo = _repo(tmp_path, GOOD)
    (repo / "data" / "scenario.json").write_bytes(b'{"EDITED-NOT-COMMITTED":1}')  # local edit
    (repo / "data" / "untracked_private.json").write_bytes(b"private")  # untracked
    (repo / "assets" / "maps" / "earth" / "my_copy.json").write_bytes(b"dev copy")  # untracked next to approved files
    m = _stage(repo, tmp_path / "out")
    assert (tmp_path / "out" / "data" / "scenario.json").read_bytes() == b'{"a":1}'
    assert sorted(f["path"] for f in m["files"]) == sorted(GOOD)
    assert not (tmp_path / "out" / "data" / "untracked_private.json").exists()
    assert sra.verify(tmp_path / "out") == []


def test_line_endings_of_the_working_tree_cannot_change_the_staged_bytes(tmp_path):
    repo = _repo(tmp_path, {**GOOD, "data/lf.json": b"a\nb\n"})
    (repo / "data" / "lf.json").write_bytes(b"a\r\nb\r\n")  # what a Windows checkout with autocrlf would hold
    _stage(repo, tmp_path / "out")
    assert (tmp_path / "out" / "data" / "lf.json").read_bytes() == b"a\nb\n"


@pytest.mark.parametrize("rel,reason", [
    ("assets/maps/earth/ship.glb", "NOT_APPROVED:glb"),
    ("assets/maps/earth/SHIP.GLTF", "NOT_APPROVED:glb"),
    ("assets/sky/de440.bsp", "NOT_APPROVED:kernels"),
    ("data/pck00011.tpc", "NOT_APPROVED:kernels"),
    ("data/naif0012.tls", "NOT_APPROVED:kernels"),
    ("assets/maps/earth/kernels/x.json", "NOT_APPROVED:kernels"),
])
def test_glb_and_kernels_are_never_staged_even_under_an_approved_prefix(tmp_path, rel, reason):
    repo = _repo(tmp_path, {**GOOD, rel: b"x"})
    m = _stage(repo, tmp_path / "out")
    assert {"path": rel, "reason": reason} in m["excluded"]
    assert rel not in {f["path"] for f in m["files"]} and not (tmp_path / "out" / rel).exists()


@pytest.mark.parametrize("rel,why", [
    ("data/local_data/notes.json", "local_data"),
    ("data/.env", ".env"),
    ("assets/maps/earth/key.pem", "*.pem"),
    ("data/my.sgs", "*.sgs"),
    ("assets/maps/earth/old.bak", "*.bak"),
    ("data/saves/a.json", "saves"),
])
def test_personal_and_development_files_are_never_staged(tmp_path, rel, why):
    repo = _repo(tmp_path, {**GOOD, rel: b"x"})
    m = _stage(repo, tmp_path / "out")
    assert any(e["path"] == rel and why in e["reason"] for e in m["excluded"]), m["excluded"]
    assert not (tmp_path / "out" / rel).exists()


def test_unclassified_tracked_file_is_reported_and_stops_strict_staging(tmp_path):
    repo = _repo(tmp_path, {**GOOD, "assets/newgroup/pack.json": b"x"})
    with pytest.raises(sra.StageError, match="not approved by the policy"):
        _stage(repo, tmp_path / "out_strict", strict=True)
    assert not (tmp_path / "out_strict").exists()  # nothing half-written
    m = _stage(repo, tmp_path / "out_lenient", strict=False)
    assert m["unclassified"] == ["assets/newgroup/pack.json"]
    assert not (tmp_path / "out_lenient" / "assets" / "newgroup").exists()


def test_missing_required_group_fails_and_missing_optional_group_is_recorded(tmp_path):
    no_theme = {k: v for k, v in GOOD.items() if "themes" not in k}
    with pytest.raises(sra.StageError, match="builtin-themes"):
        _stage(_repo(tmp_path, no_theme, "r1"), tmp_path / "o1")
    m = _stage(_repo(tmp_path, GOOD, "r2"), tmp_path / "o2")
    assert "map-moon" in m["missing_optional_groups"] and "data" in m["groups"]  # the game starts without optional packs


def test_manifest_and_tree_hash_are_deterministic(tmp_path):
    repo = _repo(tmp_path, GOOD)
    a = _stage(repo, tmp_path / "a")
    os.utime(repo / "data" / "scenario.json", (1, 1))  # a different checkout time must not matter
    b = _stage(repo, tmp_path / "b")
    assert (tmp_path / "a" / sra.MANIFEST_NAME).read_bytes() == (tmp_path / "b" / sra.MANIFEST_NAME).read_bytes()
    assert a["tree_sha256"] == b["tree_sha256"]
    assert {int(p.stat().st_mtime) for p in (tmp_path / "a").rglob("*") if p.is_file()} == {sra.FIXED_MTIME}
    text = (tmp_path / "a" / sra.MANIFEST_NAME).read_text(encoding="utf-8")
    assert str(tmp_path) not in text and "\r" not in text  # no absolute path, no CRLF
    assert a["release_rights_signoff"] == "NOT_GIVEN"
    # the manifest hash really covers the files: change one tracked byte and the hash changes
    (repo / "data" / "scenario.json").write_bytes(b'{"a":2}')
    _git(repo, "commit", "-qam", "edit")
    assert _stage(repo, tmp_path / "c")["tree_sha256"] != a["tree_sha256"]


def test_verify_finds_changed_extra_and_missing_files(tmp_path):
    repo = _repo(tmp_path, GOOD)
    out = tmp_path / "out"
    _stage(repo, out)
    assert sra.verify(out) == []
    (out / "data" / "scenario.json").write_bytes(b"tampered")
    (out / "data" / "extra.json").write_bytes(b"x")
    (out / "assets" / "THIRD_PARTY_ASSETS.md").unlink()
    problems = sra.verify(out)
    assert "changed: data/scenario.json" in problems and "not in the manifest: data/extra.json" in problems
    assert "missing: assets/THIRD_PARTY_ASSETS.md" in problems
    assert sra.verify(tmp_path / "nowhere")[0].startswith(sra.MANIFEST_NAME)


def test_out_folder_that_is_not_a_previous_stage_is_never_deleted(tmp_path):
    repo = _repo(tmp_path, GOOD)
    keep = tmp_path / "precious"
    keep.mkdir()
    (keep / "mine.txt").write_text("keep me", encoding="utf-8")
    with pytest.raises(sra.StageError, match="refusing to delete"):
        _stage(repo, keep)
    assert (keep / "mine.txt").read_text(encoding="utf-8") == "keep me"
    _stage(repo, tmp_path / "again")
    _stage(repo, tmp_path / "again")  # an earlier stage is replaced


@pytest.mark.skipif(not hasattr(os, "symlink") or os.name == "nt", reason="needs POSIX symlinks")
def test_symbolic_links_are_never_staged(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "data").mkdir()
    (repo / "data" / "scenario.json").write_bytes(b"{}")
    os.symlink("/etc/passwd", repo / "data" / "link.json")
    for rel in ("game/themes/builtin/a/theme.json", "assets/maps/earth/e.json", "assets/THIRD_PARTY_ASSETS.md"):
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_bytes(b"{}")
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "c")
    m = _stage(repo, tmp_path / "out")
    assert {"path": "data/link.json", "reason": "symlink"} in m["excluded"]
    assert not (tmp_path / "out" / "data" / "link.json").exists()


def test_cli_exit_codes(tmp_path, capsys):
    repo = _repo(tmp_path, {**GOOD, "assets/newgroup/pack.json": b"x"})
    assert sra.main(["--out", str(tmp_path / "s"), "--strict", "--repo", str(repo)]) == 1
    assert "not approved" in capsys.readouterr().err
    assert sra.main(["--out", str(tmp_path / "s"), "--repo", str(repo)]) == 0
    assert sra.main(["--verify", str(tmp_path / "s")]) == 0
    assert sra.main(["--out", str(tmp_path / "t"), "--commit", "no-such-ref", "--repo", str(repo)]) == 2


def test_unsafe_paths_are_refused():
    for bad in ("../x", "/abs", "a\\b", "C:/x", "a//b", ""):
        with pytest.raises(sra.StageError):
            sra._safe_path(bad)


# ------------------------------------------------------------ the real policy and the real tracked tree


def test_policy_file_is_complete_and_conservative():
    p = json.loads(POLICY.read_text(encoding="utf-8"))
    assert p["release_rights_signoff"] == "NOT_GIVEN"
    never = {r["id"]: r for r in p["never"]}
    assert {"glb", "kernels"} <= set(never) and all(r["status"] == "NOT_APPROVED" for r in never.values())
    assert {"*.glb", "*.gltf"} <= set(never["glb"]["patterns"]) and {"*.bsp", "*.tpc", "*.bpc"} <= set(never["kernels"]["patterns"])
    ids = [g["id"] for g in p["groups"]]
    assert len(ids) == len(set(ids)) and all(g["evidence"] and g["status"] == "STAGED_APPROVED_TRACKED" for g in p["groups"])
    assert all(any(g["prefix"].startswith(r) for r in p["roots"]) for g in p["groups"])
    kernels = json.loads((ROOT / "assets" / "sky" / "kernel_manifest.json").read_text(encoding="utf-8"))
    assert kernels["redistribution"] == "NOT_APPROVED"  # the policy and the sky manifest agree


def test_every_tracked_asset_of_this_commit_is_classified_and_nothing_forbidden_is_tracked():
    pl = sra.plan("HEAD", sra.load_policy(POLICY), ROOT)
    assert pl["unclassified"] == [] and pl["missing_required"] == []
    # a tracked GLB, kernel or personal file would be listed here. Celestial metadata R1: the two S32 metadata files, the only
    # entries before, are now staged with pinned bytes, so nothing tracked under the roots is excluded
    assert pl["excluded"] == []
    tracked = set(subprocess.run(["git", "ls-files", "--", "assets", "data", "game/themes/builtin"], cwd=ROOT, capture_output=True, text=True,
                                 check=True).stdout.split("\n")) - {""}
    staged = {p for p, _, _ in pl["staged"]}
    assert staged <= tracked  # only tracked files
    assert {p for p in tracked if p.endswith(".gitattributes")}.isdisjoint(staged)
    assert any(p.startswith("game/themes/builtin/") for p in staged) and "data/m1_scenario.json" in staged


def test_stage_layout_keeps_repository_relative_paths_so_the_builtin_theme_sits_next_to_game_themes():
    """The packaged game finds game/themes/builtin next to game/themes; a full copy is ~300 MB, so the layout is checked on the plan."""
    pl = sra.plan("HEAD", sra.load_policy(POLICY), ROOT)
    assert "game/themes/builtin/antique/theme.json" in {p for p, _, _ in pl["staged"]}
    from game.themes.loader import BUILTIN_DIR

    assert BUILTIN_DIR.relative_to(ROOT).as_posix() == "game/themes/builtin"


def test_a_package_without_the_builtin_theme_folder_still_gets_a_default_style(tmp_path):
    """Safe fallback: if the staged package ever lacks the theme data, the game draws with the default style and says why."""
    from game.themes.loader import ThemeRegistry
    from game.themes.style import DEFAULT_STYLE

    reg = ThemeRegistry(builtin_dir=tmp_path / "absent", user_dir=None)
    assert reg.available() == [] and reg.default_style() == DEFAULT_STYLE
    style, reason = reg.resolve("builtin.antique")
    assert style == DEFAULT_STYLE and "기본 테마" in reason


def test_cli_reminds_that_uncommitted_and_untracked_files_are_not_packaged(tmp_path, capsys):
    repo = _repo(tmp_path, GOOD)
    assert sra.main(["--out", str(tmp_path / "clean"), "--repo", str(repo)]) == 0
    assert "NOTE" not in capsys.readouterr().out
    (repo / "data" / "scenario.json").write_bytes(b'{"edited":1}')
    (repo / "assets" / "maps" / "earth" / "mine.json").write_bytes(b"{}")
    assert sra.main(["--out", str(tmp_path / "dirty"), "--repo", str(repo)]) == 0
    out = capsys.readouterr().out
    assert "NOTE: 2 path(s)" in out and "NOT packaged" in out and "data/scenario.json" in out
    assert json.loads((tmp_path / "dirty" / sra.MANIFEST_NAME).read_text(encoding="utf-8"))["tree_sha256"] == \
        json.loads((tmp_path / "clean" / sra.MANIFEST_NAME).read_text(encoding="utf-8"))["tree_sha256"]  # the note never changes the stage


# ------------------------------------------------------------ content gate (private data never ships, whatever approved the file)

DM = {"schema": "ets.m5d.detail_asset_registry/1", "status": "s", "eras": [1836], "state_uids": {}, "rules": [], "styles": [], "assets": [],
      "required_files": [], "pending_sources": [{"file": "External-Dev-Copy-01.zip", "why": "internal work note"}]}


@pytest.mark.parametrize("rule,text", [
    ("windows-abs-path", '{"p": "C:\\\\Users\\\\someone\\\\file.glb"}'),
    ("windows-abs-path", "see D:/work/EarthtoSpace/notes.txt"),
    ("unix-home-path", "built in /home/someone/EarthtoSpace"),
    ("unix-home-path", "/Users/someone/Desktop"),
    ("email", "contact someone@example.com"),
    ("secret-keyword", '{"api_key": "x"}'),
    ("secret-keyword", "-----BEGIN RSA PRIVATE KEY-----"),
    ("local-address", "http://localhost:8080/x"),
    ("local-address", "host 192.168.0.12"),
])
def test_content_gate_refuses_private_data_in_an_approved_group(tmp_path, rule, text):
    repo = _repo(tmp_path, {**GOOD, "assets/maps/earth/notes.json": text.encode("utf-8")})
    m = _stage(repo, tmp_path / "out", strict=False)
    assert {"path": "assets/maps/earth/notes.json", "reason": f"content-gate:{rule}"} in m["excluded"]
    assert not (tmp_path / "out" / "assets" / "maps" / "earth" / "notes.json").exists()
    with pytest.raises(sra.StageError, match="content gate refused"):
        _stage(repo, tmp_path / "out2", strict=True)
    assert not (tmp_path / "out2").exists()


@pytest.mark.parametrize("text", [
    "https://naif.jpl.nasa.gov/pub/naif/generic_kernels/pck/pck00011.tpc", "version 10.2.3 and 192 pixels", "a note about passwords policy in prose is fine: no",
    '{"url": "https://doi.org/10.3847/1538-3881/addab4"}', "ratio 3:4 and time 12:30", "path/like/relative/file.json"])
def test_content_gate_does_not_flag_ordinary_text(tmp_path, text):
    repo = _repo(tmp_path, {**GOOD, "assets/maps/earth/ok.json": text.encode("utf-8")})
    assert _stage(repo, tmp_path / "out", strict=True)["excluded"] == []


def test_content_gate_ignores_binary_files(tmp_path):
    repo = _repo(tmp_path, {**GOOD, "assets/maps/earth/blob.npz": b"someone@example.com C:\\x"})
    assert "assets/maps/earth/blob.npz" in {f["path"] for f in _stage(repo, tmp_path / "out", strict=True)["files"]}


# ------------------------------------------------------------ projection of the detail map registry


def test_detail_registry_is_staged_without_its_development_only_section(tmp_path):
    original = json.dumps(DM, ensure_ascii=False).encode("utf-8")
    repo = _repo(tmp_path, {**GOOD, "assets/manifest/detail_map_assets.json": original})
    m = _stage(repo, tmp_path / "out")
    staged = (tmp_path / "out" / "assets" / "manifest" / "detail_map_assets.json").read_bytes()
    assert b"pending_sources" not in staged and b"External-Dev-Copy" not in staged and json.loads(staged)["schema"] == DM["schema"]
    entry = next(f for f in m["files"] if f["path"].endswith("detail_map_assets.json"))
    assert entry["derived"]["dropped_keys"] == ["pending_sources"] and entry["derived"]["transform"] == "json-keep-keys/1"
    assert entry["derived"]["from_blob_sha256"] == __import__("hashlib").sha256(original).hexdigest() != entry["sha256"]  # both identities recorded
    assert (repo / "assets" / "manifest" / "detail_map_assets.json").read_bytes() == original  # the tracked file is never modified
    assert sra.verify(tmp_path / "out") == []
    assert _stage(repo, tmp_path / "again")["tree_sha256"] == m["tree_sha256"]  # deterministic


def test_projection_refuses_a_registry_that_lost_a_required_key(tmp_path):
    bad = {k: v for k, v in DM.items() if k != "styles"}
    repo = _repo(tmp_path, {**GOOD, "assets/manifest/detail_map_assets.json": json.dumps(bad).encode("utf-8")})
    with pytest.raises(sra.StageError, match="styles"):
        _stage(repo, tmp_path / "out")


# ------------------------------------------------------------ the two files native Windows review found unclassified


def test_body_id_table_is_allowed_by_exact_path_only(tmp_path):
    repo = _repo(tmp_path, {**GOOD, "assets/bodies/body_asset_ids.json": b'{"schema":"ets.body_assets.ids/1","bodies":[]}',
                            "assets/bodies/other.json": b"{}", "assets/bodies/jupiter_lod0.glb": b"glb", "assets/bodies/de440.bsp": b"k",
                            "assets/bodies/README.md": b"x"})
    m = _stage(repo, tmp_path / "out", strict=False)
    assert "assets/bodies/body_asset_ids.json" in {f["path"] for f in m["files"]}
    assert not {"assets/bodies/other.json", "assets/bodies/README.md"} & {f["path"] for f in m["files"]}
    assert m["unclassified"] == ["assets/bodies/README.md", "assets/bodies/other.json"]  # nothing else under assets/bodies/ is approved
    reasons = {e["path"]: e["reason"] for e in m["excluded"]}
    assert reasons["assets/bodies/jupiter_lod0.glb"] == "NOT_APPROVED:glb" and reasons["assets/bodies/de440.bsp"] == "NOT_APPROVED:kernels"
    with pytest.raises(sra.StageError, match="not approved by the policy"):
        _stage(repo, tmp_path / "strict", strict=True)


def test_a_source_catalog_with_other_bytes_than_pinned_stops_staging_and_a_renamed_copy_is_not_approved(tmp_path):
    # celestial metadata R1 (was: refused by name): only the exact pinned bytes may be staged; other bytes stop the whole run,
    # strict or not, and nothing is written
    repo = _repo(tmp_path, {**GOOD, "assets/sky/s32_source_catalog.json": b'{"redistribution":"NOT_APPROVED"}',
                            "assets/sky/kernel_manifest.json": b'{"redistribution":"NOT_APPROVED"}'})
    with pytest.raises(sra.StageError, match="pinned in the policy"):
        _stage(repo, tmp_path / "out", strict=False)
    assert not (tmp_path / "out").exists()
    (tmp_path / "b").mkdir()
    repo2 = _repo(tmp_path / "b", {**GOOD, "assets/sky/renamed_catalog.json": (ROOT / "assets/sky/s32_source_catalog.json").read_bytes(),
                                   "assets/sky/kernel_manifest.json": b'{"redistribution":"NOT_APPROVED"}'})
    m = _stage(repo2, tmp_path / "out2", strict=False)
    staged = {f["path"] for f in m["files"]}
    assert "assets/sky/renamed_catalog.json" not in staged  # the same bytes under another name are not approved
    assert "assets/sky/kernel_manifest.json" in staged and m["unclassified"] == ["assets/sky/renamed_catalog.json"]


def test_real_tree_stages_the_id_table_and_the_sky_metadata_and_not_the_development_notes():
    pl = sra.plan("HEAD", sra.load_policy(POLICY), ROOT)
    staged = {p for p, _, _ in pl["staged"]}
    assert "assets/bodies/body_asset_ids.json" in staged and "assets/manifest/detail_map_assets.json" in staged
    # celestial metadata R1 (was: the source catalog NOT staged): both S32 metadata files are staged, next to the kernel list
    assert {"assets/sky/s32_source_catalog.json", "assets/sky/s32_ext_manifest.json", "assets/sky/kernel_manifest.json"} <= staged
    assert pl["unclassified"] == []  # --strict passes on this commit


def test_real_id_table_holds_only_ids_radii_and_four_hashes():
    t = json.loads((ROOT / "assets" / "bodies" / "body_asset_ids.json").read_text(encoding="utf-8"))
    assert set(t) == {"schema", "assembly_id", "note", "bodies"} and len(t["bodies"]) == 42
    for b in t["bodies"]:
        assert set(b) == {"body_id", "name_ko", "source", "radius_m", "radius_kind", "flattening", "pack", "lods"}
        assert b["source"].startswith("assets/") and not any(x in json.dumps(b) for x in ("http", ".glb", ".bsp", ":\\", "@"))
        assert all(v is None or set(v) == {"bytes", "sha256"} for v in b["lods"].values())
    assert sum(v is not None for b in t["bodies"] for v in b["lods"].values()) == 4  # "size and SHA-256 of four files"
    text = (ROOT / "assets" / "THIRD_PARTY_ASSETS.md").read_text(encoding="utf-8")
    assert "No model, texture, link or" in text and "only main's own body IDs and radii" in text  # the project's own statement matches


def test_real_stage_of_the_detail_registry_drops_every_pending_source_and_still_validates(tmp_path):
    from game.renderer.detail_map import selection

    original = json.loads((ROOT / "assets" / "manifest" / "detail_map_assets.json").read_text(encoding="utf-8"))
    names = [p["file"] for p in original["pending_sources"]]
    assert len(names) >= 14  # the development-only list really is in the tracked file
    pol = sra.load_policy(POLICY)
    raw = (ROOT / "assets" / "manifest" / "detail_map_assets.json").read_bytes()
    staged, derived = sra.project_json("assets/manifest/detail_map_assets.json", raw, pol)
    text = staged.decode("utf-8")
    assert derived["dropped_keys"] == ["pending_sources"] and not any(n in text for n in names)
    assert "클라우드 Drive 연결기" not in text and "not_readable_in_cloud" not in text
    p = tmp_path / "detail_map_assets.json"
    p.write_bytes(staged)
    reg = selection.read_registry(p)
    assert reg["assets"] == selection.read_registry()["assets"] and set(reg) == set(original) - {"pending_sources"}
    assert sra.content_gate("assets/manifest/detail_map_assets.json", staged, pol) == []


def test_real_staged_text_has_no_private_data():
    """Every approved text file of this commit passes the content gate (so the stage tool's --strict build does not refuse anything)."""
    pol = sra.load_policy(POLICY)
    pl = sra.plan("HEAD", pol, ROOT)
    blobs = sra.read_blobs([sha for _, sha, _ in pl["staged"]], ROOT)
    refused = {p: sra.content_gate(p, sra.project_json(p, blobs[sha], pol)[0], pol) for p, sha, _ in pl["staged"]}
    assert {p: h for p, h in refused.items() if h} == {}


def test_a_crlf_checkout_of_the_policy_file_does_not_change_the_manifest(tmp_path):
    """Windows checkouts may convert build/release_assets_policy.json to CRLF; the manifest must stay byte-identical to Linux's."""
    repo = _repo(tmp_path, GOOD)
    crlf = tmp_path / "policy_crlf.json"
    crlf.write_bytes(POLICY.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    assert b"\r\n" in crlf.read_bytes()
    a = sra.stage(tmp_path / "lf", "HEAD", POLICY, True, cwd=repo)
    b = sra.stage(tmp_path / "crlf", "HEAD", crlf, True, cwd=repo)
    assert a["policy_sha256"] == b["policy_sha256"] and a["tree_sha256"] == b["tree_sha256"]
    ma = (tmp_path / "lf" / sra.MANIFEST_NAME).read_text(encoding="utf-8").replace(POLICY.name, "X")
    mb = (tmp_path / "crlf" / sra.MANIFEST_NAME).read_text(encoding="utf-8").replace(crlf.name, "X")
    assert ma == mb  # only the policy's file name differs between the two runs


def test_the_s32_external_kernel_list_with_other_bytes_stops_staging_and_a_renamed_copy_is_unclassified(tmp_path):
    # celestial metadata R1 (was: excluded by exact path): staged only with the exact pinned bytes
    ext = {"assets/sky/s32_ext_manifest.json": b'{"redistribution":"NOT_APPROVED","files":{}}'}
    repo = _repo(tmp_path, {**GOOD, **ext})
    out = tmp_path / "s"
    with pytest.raises(sra.StageError, match="pinned in the policy"):
        sra.stage(out, "HEAD", POLICY, True, cwd=repo)
    assert not out.exists()
    (tmp_path / "b").mkdir()
    repo2 = _repo(tmp_path / "b", {**GOOD, "assets/sky/s32_ext_manifest_copy.json": ext["assets/sky/s32_ext_manifest.json"]})
    with pytest.raises(sra.StageError):
        sra.stage(tmp_path / "s2", "HEAD", POLICY, True, cwd=repo2)  # not listed, so strict staging refuses


def test_real_tree_the_ext_manifest_is_tracked_here_and_still_says_its_kernels_are_not_redistributed():
    out = subprocess.run(["git", "ls-files", "assets/sky/s32_ext_manifest.json"], cwd=ROOT, capture_output=True, text=True).stdout.split()
    if not out:
        pytest.skip("this checkout does not track the S32 ext manifest")
    assert json.loads((ROOT / out[0]).read_text(encoding="utf-8"))["redistribution"] == "NOT_APPROVED"  # it says so itself
