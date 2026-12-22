"""Installer r3: the audit of the exact payload, run right before the installer is compiled."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools import audit_release_payload as au

DEV = "devperson_qx"


@pytest.fixture()
def box(tmp_path, monkeypatch):
    root = tmp_path / "checkouts" / "EarthtoSpace_work"
    root.mkdir(parents=True)
    home = tmp_path / "home" / DEV
    home.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr("getpass.getuser", lambda: DEV)
    payload = tmp_path / "payload"
    (payload / "_internal").mkdir(parents=True)
    (payload / "EarthtoSpace.exe").write_bytes(b"MZ clean program " * 50)
    (payload / "_internal" / "data.json").write_text('{"ok": 1}', encoding="utf-8")
    return payload, root, home


def _audit(payload, root, **kw):
    return au.audit(payload, root, inspect=False, **kw)


def test_a_clean_payload_passes_and_lists_every_file(box):
    payload, root, _ = box
    rep = _audit(payload, root)
    assert rep["ok"] and rep["payload_files"] == 2 and rep["forbidden"] == [] and rep["machine_path_hits"] == []
    lines = rep["_listing"].splitlines()
    assert [ln.split("  ", 2)[2] for ln in lines] == ["EarthtoSpace.exe", "_internal/data.json"]  # sorted, relative, forward slashes
    assert rep["list_sha256"] == _audit(payload, root)["list_sha256"]  # deterministic


@pytest.mark.parametrize("name", ["_internal/numba_cache/a.nbc", "x/b.nbi", "c.NBI", "m.glb", "k.bsp", "x.tls", "assets/sky/s32_source_catalog.json", "assets/sky/s32_ext_manifest.json"])
def test_build_cache_models_kernels_and_the_unapproved_catalog_are_refused(box, name):
    payload, root, _ = box
    f = payload / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"data")
    rep = _audit(payload, root)
    assert not rep["ok"] and any(x["path"].lower() == name.lower() for x in rep["forbidden"])


def test_an_empty_numba_cache_folder_is_refused_too(box):
    payload, root, _ = box
    (payload / "numba_cache").mkdir()
    rep = _audit(payload, root)
    assert not rep["ok"] and rep["forbidden"][0]["path"] == "numba_cache/"


@pytest.mark.parametrize("form", ["plain", "forward", "doubled", "upper", "utf16", "inside-binary"])
def test_the_checkout_path_is_found_in_every_form(box, form):
    payload, root, _ = box
    t = str(root)
    data = {"plain": t.replace("/", "\\"), "forward": t.replace("\\", "/"), "doubled": t.replace("/", "\\").replace("\\", "\\\\"),
            "upper": t.upper(), "utf16": None, "inside-binary": None}[form]
    blob = (("X=" + t).encode("utf-16-le") if form == "utf16" else b"\x00\x01binary" + t.encode() + b"\xff\xfe" if form == "inside-binary" else data.encode())
    (payload / "_internal" / "leak.bin").write_bytes(blob)
    rep = _audit(payload, root)
    assert not rep["ok"] and rep["machine_path_hits"] == [{"path": "_internal/leak.bin", "kind": "project-checkout", "count": rep["machine_path_hits"][0]["count"]}]


def test_the_user_profile_and_user_name_are_found_but_the_report_never_repeats_them(box):
    payload, root, home = box
    (payload / "_internal" / "a.txt").write_text(f"cache at {home}/x", encoding="utf-8")
    (payload / "_internal" / "b.txt").write_text(f"C:\\Users\\{DEV}\\AppData", encoding="utf-8")
    rep = _audit(payload, root)
    kinds = {(h["path"], h["kind"]) for h in rep["machine_path_hits"]}
    assert ("_internal/a.txt", "user-profile") in kinds and ("_internal/b.txt", "user-name") in kinds
    text = json.dumps({k: v for k, v in rep.items() if k != "_listing"}) + rep["_listing"]
    assert DEV not in text and str(root) not in text and "EarthtoSpace_work" not in text


def test_a_match_split_across_two_read_blocks_is_found_once(box, monkeypatch):
    payload, root, _ = box
    monkeypatch.setattr(au, "CHUNK", 64)
    pad = b"." * 50
    (payload / "_internal" / "split.bin").write_bytes(pad + str(root).encode() + pad)
    rep = _audit(payload, root)
    assert [h["count"] for h in rep["machine_path_hits"]] == [1]


def test_generic_short_locations_are_not_treated_as_this_machines_paths(box, monkeypatch):
    payload, root, _ = box
    monkeypatch.setattr("sys.prefix", "/usr/local")
    monkeypatch.setattr("sys.base_prefix", "/usr/local")
    (payload / "_internal" / "doc.txt").write_text("installed under /usr/local and C:\\Python312 by default", encoding="utf-8")
    assert _audit(payload, root)["ok"]


def test_a_specific_python_install_path_is_found(box, monkeypatch):
    payload, root, _ = box
    monkeypatch.setattr("sys.base_prefix", "/opt/toolcache/python/3.12.4/x64")
    (payload / "_internal" / "p.txt").write_text("/opt/toolcache/python/3.12.4/x64/lib", encoding="utf-8")
    rep = _audit(payload, root)
    assert not rep["ok"] and rep["machine_path_hits"][0]["kind"] == "python-install"


def test_other_peoples_paths_in_third_party_files_are_only_counted(box):
    payload, root, _ = box
    (payload / "_internal" / "lib.txt").write_text("build at C:\\Users\\someoneelse\\proj\\x and /home/builder/y/z", encoding="utf-8")
    rep = _audit(payload, root)
    assert rep["ok"] and rep["advisory_third_party_paths"]["files"] == 1 and rep["advisory_third_party_paths"]["total"] == 2


def test_extra_tokens_can_be_added_and_short_ones_are_ignored(box):
    payload, root, _ = box
    (payload / "_internal" / "e.txt").write_text("secret-host-name-77 abc", encoding="utf-8")
    assert not _audit(payload, root, extra=["Secret-Host-Name-77"])["ok"]
    assert _audit(payload, root, extra=["abc"])["ok"]  # 3 characters: far too short to mean anything


def test_cli_exit_codes_report_and_list_files(box, tmp_path, capsys):
    payload, root, _ = box
    rep, lst = tmp_path / "r" / "audit.json", tmp_path / "r" / "files.sha256"
    assert au.main(["--payload", str(payload), "--root", str(root), "--no-pyz", "--report", str(rep), "--list", str(lst)]) == 0
    assert json.loads(rep.read_text(encoding="utf-8"))["ok"] and len(lst.read_text(encoding="utf-8").splitlines()) == 2
    (payload / "a.nbi").write_bytes(b"x")
    assert au.main(["--payload", str(payload), "--root", str(root), "--no-pyz"]) == 1
    assert "REFUSED" in capsys.readouterr().out
    assert au.main(["--payload", str(tmp_path / "missing")]) == 2


def test_the_frozen_module_inspector_degrades_to_not_inspected_without_pyinstaller(box):
    payload, root, _ = box
    rep = au.audit(payload, root, inspect=True)
    assert rep["frozen_modules"]["status"].startswith(("not inspected", "inspected", "partly inspected"))


def test_the_listing_matches_what_the_install_comparison_expects(box):
    from tools import ci_installer_probe as probe

    payload, root, _ = box
    rep = _audit(payload, root)
    listed = probe.parse_payload_list(rep["_listing"])
    assert listed == probe.tree_hashes(payload)  # same keys, same SHA-256 strings


# ------------------------------------------------------------ a public build service's own profile name (found by CI on a GitHub-hosted runner)


@pytest.fixture()
def ci_runner(tmp_path, monkeypatch):
    """A machine whose profile is the public GitHub-hosted runner's: the build's own tokens equal a third-party wheel's record."""
    home = tmp_path / "Users" / "runneradmin"
    home.mkdir(parents=True)
    root = tmp_path / "work" / "EarthtoSpace_ci"
    root.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr("getpass.getuser", lambda: "runneradmin")
    payload = tmp_path / "payload"
    (payload / "_internal" / "numpy-2.2.6.dist-info").mkdir(parents=True)
    (payload / "EarthtoSpace.exe").write_bytes(b"MZ")
    return payload, root, home


def test_a_third_party_wheel_record_of_the_public_runner_profile_is_tolerated_and_named(ci_runner):
    payload, root, home = ci_runner
    (payload / "_internal" / "numpy-2.2.6.dist-info" / "DELVEWHEEL").write_text("Arguments: ['C:\\\\Users\\runneradmin\\\\AppData\\\\Temp\\\\x']", encoding="utf-8")
    rep = au.audit(payload, root, inspect=False)
    assert rep["ok"] and rep["machine_path_hits"] == []
    assert {h["path"] for h in rep["third_party_public_ci_records"]} == {"_internal/numpy-2.2.6.dist-info/DELVEWHEEL"}


@pytest.mark.parametrize("where", ["EarthtoSpace.exe", "_internal/data/scenario.json", "_internal/assets/x.json", "_internal/game/themes/builtin/t.json", "STAGE_MANIFEST.json"])
def test_the_same_text_in_our_own_files_is_still_refused(ci_runner, where):
    payload, root, home = ci_runner
    f = payload / where
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("path " + str(home), encoding="utf-8")
    rep = au.audit(payload, root, inspect=False)
    assert not rep["ok"] and any(h["path"] == where for h in rep["machine_path_hits"])


def test_a_real_person_name_is_never_tolerated_even_in_third_party_metadata(box):
    payload, root, home = box
    d = payload / "_internal" / "somepkg-1.0.dist-info"
    d.mkdir(parents=True)
    (d / "RECORD").write_text(f"{home}/x", encoding="utf-8")
    assert not _audit(payload, root)["ok"]


def test_frozen_module_hits_are_named_by_module_and_split_by_first_party(monkeypatch, box):
    payload, root, home = box
    fake = {"status": "inspected", "modules": 3, "hits": {"user-name": 2},
            "by_module": {"game.core.x": {"user-name": 1}, "numpy.lib.y": {"user-name": 1}, "numpy.lib.z": {"user-name-public-ci": 1}}}
    monkeypatch.setattr(au, "inspect_pyz", lambda *a, **k: fake)
    rep = au.audit(payload, root, inspect=True)
    assert {h["path"] for h in rep["machine_path_hits"]} == {"(frozen module) game.core.x", "(frozen module) numpy.lib.y"}
    assert [h["path"] for h in rep["third_party_public_ci_records"]] == ["(frozen module) numpy.lib.z"]
    fake["by_module"] = {"game.core.x": {"user-name-public-ci": 1}}
    assert not au.audit(payload, root, inspect=True)["ok"]  # our own module is never excused
