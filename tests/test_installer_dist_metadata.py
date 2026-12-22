"""Package-metadata hygiene: a developer/build path in direct_url.json must not ship; everything else must stay byte-identical."""

from __future__ import annotations

import hashlib
import json
import shutil
import site
from pathlib import Path

import pytest

from build import dist_metadata as dm


def _mk(dist: Path, name: str, direct: str | None, license_text="MIT License\n", record_extra=()):
    d = dist / "_internal" / f"{name}-1.2.3.dist-info"
    d.mkdir(parents=True)
    (d / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.2.3\nLicense: MIT\n", encoding="utf-8")
    (d / "LICENSE").write_text(license_text, encoding="utf-8")
    (d / "WHEEL").write_text("Wheel-Version: 1.0\n", encoding="utf-8")
    (d / "INSTALLER").write_text("pip\n", encoding="utf-8")
    (d / "entry_points.txt").write_text("[console_scripts]\nx = y:z\n", encoding="utf-8")
    lines = [f"{d.name}/METADATA,sha256=aa,10", f"{d.name}/LICENSE,sha256=bb,11", *record_extra]
    if direct is not None:
        (d / "direct_url.json").write_text(direct, encoding="utf-8")
        lines.insert(1, f"{d.name}/direct_url.json,sha256=cc,99")
    (d / "RECORD").write_bytes(("\r\n".join(lines) + "\r\n").encode())
    return d


EDITABLE = json.dumps({"url": "file:///C:/Users/SomeDeveloper/Projects/EarthtoSpace", "dir_info": {"editable": True}})
LEAKS = {
    "file-url-posix": json.dumps({"url": "file:///home/dev/work/EarthtoSpace", "dir_info": {}}),
    "file-url-windows": EDITABLE,
    "windows-path-in-other-key": json.dumps({"url": "https://example.org/x", "note": "C:\\\\Users\\\\dev\\\\build"}),
    "unix-home": json.dumps({"url": "https://example.org/x", "origin": "/home/dev/build/x"}),
    "credentials": json.dumps({"url": "https://user:pw@example.org/x.whl", "archive_info": {}}),
    "unparseable": "not json at all",
}
KEEP = json.dumps({"url": "https://files.pythonhosted.org/packages/ab/cd/x-1.2.3-py3-none-any.whl", "archive_info": {"hashes": {"sha256": "aa"}}})


@pytest.mark.parametrize("kind", sorted(LEAKS))
def test_each_kind_of_local_path_is_detected_and_removed(tmp_path, kind):
    _mk(tmp_path, "pkg", LEAKS[kind])
    assert dm.find_leaks(tmp_path) == ["_internal/pkg-1.2.3.dist-info/direct_url.json"]
    rep = dm.apply(tmp_path)
    assert rep["ok"] and rep["after"]["direct_url_leaks"] == 0
    assert not (tmp_path / "_internal" / "pkg-1.2.3.dist-info" / "direct_url.json").exists()
    assert dm.find_leaks(tmp_path) == []


def test_other_files_are_byte_identical_and_record_line_is_the_only_edit(tmp_path):
    d = _mk(tmp_path, "pkg", EDITABLE, license_text="Apache License 2.0\nCopyright (c) Someone\n")
    before = {p.name: p.read_bytes() for p in d.iterdir()}
    rep = dm.apply(tmp_path)
    after = {p.name: p.read_bytes() for p in d.iterdir()}
    assert set(before) - set(after) == {"direct_url.json"}
    for n in after:
        if n != "RECORD":
            assert after[n] == before[n], n  # METADATA (version, license), LICENSE, WHEEL, INSTALLER, entry_points untouched
    assert b"direct_url.json" not in after["RECORD"] and after["RECORD"].count(b"\r\n") == before["RECORD"].count(b"\r\n") - 1
    assert rep["removed"][0]["record_line_removed"] and rep["other_files_changed"] == [] and rep["files_added"] == []
    assert "SomeDeveloper" not in json.dumps(rep)  # the report never repeats the path


def test_a_plain_https_direct_url_and_clean_packages_are_kept(tmp_path):
    _mk(tmp_path, "kept", KEEP)
    _mk(tmp_path, "plain", None)
    before = dm._tree(tmp_path)
    rep = dm.apply(tmp_path)
    assert rep["removed"] == [] and dm._tree(tmp_path) == before and rep["ok"]
    assert dm.main(["check", str(tmp_path)]) == 0


def test_check_fails_while_a_leak_is_present_and_apply_fixes_it(tmp_path):
    _mk(tmp_path, "a", EDITABLE)
    _mk(tmp_path, "b", KEEP)
    assert dm.main(["check", str(tmp_path)]) == 1
    assert dm.main(["apply", str(tmp_path), "--report", str(tmp_path / "r" / "x.json")]) == 0
    assert dm.main(["check", str(tmp_path)]) == 0
    rep = json.loads((tmp_path / "r" / "x.json").read_text(encoding="utf-8"))
    assert rep["files_before"] - rep["files_after"] == 1 and rep["ok"]


def test_apply_is_idempotent(tmp_path):
    _mk(tmp_path, "a", EDITABLE)
    dm.apply(tmp_path)
    snap = dm._tree(tmp_path)
    rep = dm.apply(tmp_path)
    assert rep["removed"] == [] and dm._tree(tmp_path) == snap and rep["ok"]


def test_third_party_text_that_looks_like_a_path_is_reported_not_edited(tmp_path):
    d = _mk(tmp_path, "doc", None, license_text="See C:\\Users\\Example\\notes for the story\n")
    before = (d / "LICENSE").read_bytes()
    rep = dm.apply(tmp_path)
    assert (d / "LICENSE").read_bytes() == before and rep["ok"]
    assert [h["path"] for h in rep["after"]["advisory_hits"]] == ["_internal/doc-1.2.3.dist-info/LICENSE"]


def test_other_folders_and_files_of_the_package_are_not_touched(tmp_path):
    _mk(tmp_path, "a", EDITABLE)
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "direct_url.json").write_text(EDITABLE, encoding="utf-8")  # not inside a dist-info: not package metadata
    keep = (tmp_path / "data" / "direct_url.json").read_bytes()
    dm.apply(tmp_path)
    assert (tmp_path / "data" / "direct_url.json").read_bytes() == keep


def test_the_real_editable_install_metadata_of_this_checkout_is_a_leak_and_is_cleaned(tmp_path):
    """The kind of file that reached a local dist: copy this environment's own dist-info and clean it."""
    found = [p for sp in site.getsitepackages() for p in Path(sp).glob("*.dist-info") if (p / "direct_url.json").is_file()]
    if not found:
        pytest.skip("this environment has no editable/local install")
    src = found[0]
    dst = tmp_path / "_internal" / src.name
    shutil.copytree(src, dst)
    before_meta = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in dst.iterdir() if p.name not in ("direct_url.json", "RECORD")}
    text = (dst / "direct_url.json").read_text(encoding="utf-8")
    leaked = dm.direct_url_leak(text)
    rep = dm.apply(tmp_path)
    if leaked is None:
        pytest.skip("local install here is not a path install")
    assert rep["ok"] and len(rep["removed"]) == 1
    after_meta = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in dst.iterdir() if p.name != "RECORD"}
    assert after_meta == before_meta  # version / license / entry points kept


def test_scanning_a_missing_folder_is_an_error_code(tmp_path):
    assert dm.main(["scan", str(tmp_path / "nope")]) == 2


def test_importlib_metadata_still_reports_version_and_license_after_cleaning(tmp_path):
    from importlib.metadata import PathDistribution

    d = _mk(tmp_path, "pkg", EDITABLE)
    assert PathDistribution(d).read_text("direct_url.json") is not None
    dm.apply(tmp_path)
    dist = PathDistribution(d)
    assert dist.version == "1.2.3" and dist.metadata["License"] == "MIT" and dist.read_text("direct_url.json") is None
    assert [e.name for e in dist.entry_points] == ["x"]
