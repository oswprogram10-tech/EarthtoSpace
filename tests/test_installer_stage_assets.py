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
    assert pl["excluded"] == []  # a tracked GLB, kernel or personal file would be listed here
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
