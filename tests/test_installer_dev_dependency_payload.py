"""Installer report guard R3: developer-only Python packages never reach the installer payload.

R2 made PyYAML a dev dependency (the CI report-guard test reads the workflow YAML). The Windows installer job builds from an
environment with `pip install -e .[dev]`, and numba.core.config / numpy.__config__ import yaml when it is installed, so PyInstaller
bundled it: an independent comparison of the R1 and R2 installer file lists showed one new binary, `_internal/yaml/_yaml.cp312-win_amd64.pyd`
(plus the yaml modules frozen into the EXE). The earlier assertions only read the build script text, so they could not see it.

R3: build/build_windows.ps1 (both PyInstaller builds) and the CI M2 build exclude yaml/_yaml explicitly, and
tools/audit_release_payload.py (run by the build and twice by the installer CI, before the installer is compiled) refuses any
developer-only package, as a file/folder or as a frozen module."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

from tools import audit_release_payload as au

ROOT = Path(__file__).resolve().parents[1]
PS1 = (ROOT / "build" / "build_windows.ps1").read_text(encoding="utf-8")
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
INSTALLER_CI = (ROOT / ".github" / "workflows" / "installer-foundation.yml").read_text(encoding="utf-8")


@pytest.fixture()
def payload(tmp_path):
    p = tmp_path / "payload"
    (p / "_internal").mkdir(parents=True)
    (p / "EarthtoSpace.exe").write_bytes(b"MZ clean program " * 50)
    (p / "_internal" / "data.json").write_text('{"ok": 1}', encoding="utf-8")
    return p


def _audit(p):
    return au.audit(p, p.parent / "checkout", inspect=False)


def _put(p: Path, rel: str) -> None:
    f = p / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"x")


# ------------------------------------------------------------------ the audit refuses the exact R2 regression and its relatives


@pytest.mark.parametrize("rel", [
    "_internal/yaml/_yaml.cp312-win_amd64.pyd",  # the file the R1/R2 Windows installer comparison found
    "_internal/yaml/_yaml.cpython-312-x86_64-linux-gnu.so",  # what the same build gives on Linux (reproduced here)
    "_internal/yaml/__init__.pyc",
    "_internal/_yaml.cp312-win_amd64.pyd",  # the C extension at the top of _internal (older PyYAML layout)
    "_internal/PyYAML-6.0.5.dist-info/METADATA",
    "_internal/pyyaml-6.0.5.dist-info/RECORD",
    "_internal/pytest/__init__.pyc",
    "_internal/_pytest/python.pyc",
    "_internal/pytest_benchmark-5.1.0.dist-info/METADATA",
    "_internal/pyshp-2.3.1.dist-info/METADATA",
    "yaml/representer.pyc",  # also outside _internal
])
def test_a_developer_only_package_file_is_refused(payload, rel):
    _put(payload, rel)
    rep = _audit(payload)
    assert not rep["ok"]
    hit = [f for f in rep["forbidden"] if f["path"] == rel]
    assert len(hit) == 1 and "developer-only" in hit[0]["why"]


@pytest.mark.parametrize("rel", [
    "_internal/yamlish/a.pyc",  # a different package whose name only starts with yaml
    "_internal/numpy/yaml_helper.pyc",  # a nested file of an allowed package
    "_internal/data/my.yaml",  # a data file with a .yaml suffix is not the PyYAML package
    "_internal/numpy-2.2.6.dist-info/METADATA",
    "_internal/pytest_like.txt",
])
def test_lookalikes_of_a_developer_only_package_are_not_refused(payload, rel):
    _put(payload, rel)
    rep = _audit(payload)
    assert rep["ok"] and rep["forbidden"] == []


def test_frozen_developer_only_modules_in_the_exe_are_refused(payload, monkeypatch):
    names = ["numba", "numba.core.config", "yaml", "yaml.cyaml", "yaml.loader", "game.core.engine", "_pytest.python"]
    monkeypatch.setattr(au, "inspect_pyz", lambda *_a, **_k: {"status": "inspected", "modules": len(names), "hits": {}, "by_module": {}, "names": names})
    rep = au.audit(payload, payload.parent / "checkout", inspect=True)
    frozen = sorted(f["path"] for f in rep["forbidden"])
    assert not rep["ok"] and frozen == ["(frozen module) _pytest", "(frozen module) yaml"]
    assert "3 frozen module(s)" in next(f["why"] for f in rep["forbidden"] if f["path"].endswith("yaml"))


def test_frozen_runtime_modules_alone_pass(payload, monkeypatch):
    names = ["numba", "numba.core.config", "numpy.__config__", "PySide6.QtCore", "msgpack", "zstandard", "game.core.engine", "build.m2_app"]
    monkeypatch.setattr(au, "inspect_pyz", lambda *_a, **_k: {"status": "inspected", "modules": len(names), "hits": {}, "by_module": {}, "names": names})
    assert au.audit(payload, payload.parent / "checkout", inspect=True)["ok"]


def test_the_refusal_list_covers_every_dev_extra_of_pyproject():
    """A new dev dependency must be added to the refusal list too, otherwise it could slip into the payload the same way PyYAML did."""
    meta = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    dev = {re.split(r"[<>=!~\[; ]", d, maxsplit=1)[0].lower().replace("-", "_") for d in meta["project"]["optional-dependencies"]["dev"]}
    assert dev == {d.replace("-", "_") for d in au.DEV_ONLY_DISTS}
    assert {"yaml", "_yaml", "pytest", "_pytest", "pytest_benchmark", "shapefile"} == set(au.DEV_ONLY_MODULES)
    runtime = {re.split(r"[<>=!~\[; ]", d, maxsplit=1)[0].lower().replace("-", "_") for d in meta["project"]["dependencies"]}
    assert not runtime & dev  # a runtime dependency is never refused


def test_the_game_and_the_build_entry_points_never_import_a_developer_only_package():
    pat = re.compile(r"^\s*(?:import|from)\s+(yaml|_yaml|pytest|_pytest|pytest_benchmark|shapefile)\b", re.M)
    offenders = [p.relative_to(ROOT).as_posix() for d in ("game", "build") for p in (ROOT / d).rglob("*.py") if pat.search(p.read_text(encoding="utf-8"))]
    assert offenders == []


# ------------------------------------------------------------------ the builds exclude PyYAML explicitly


def _pyinstaller_blocks(text: str) -> list[str]:
    out = []
    for m in re.finditer(r"-m PyInstaller", text):
        ends = [i for i in (text.find('"$EntryScript"', m.start()), text.find("m2_app.py", m.start())) if i != -1]
        out.append(text[m.start():min(ends)])
    return out


def _excludes(block: str) -> list[str]:
    return sorted(re.findall(r'--exclude-module\s+"?([\w.]+)"?', block))


def test_both_pyinstaller_builds_and_the_ci_m2_build_exclude_yaml_and_its_c_extension():
    blocks = _pyinstaller_blocks(PS1)
    assert len(blocks) == 2  # the stable candidate and the m1/m2 build
    for b in blocks + _pyinstaller_blocks(CI):
        assert _excludes(b) == ["_yaml", "yaml"]
        assert not re.search(r"--hidden-import\s+\"?_?yaml", b)


def test_the_installer_ci_builds_with_the_script_that_excludes_it_and_refuses_it_twice_before_compiling():
    assert "build/build_windows.ps1 -Target stable" in INSTALLER_CI
    assert INSTALLER_CI.count("tools/audit_release_payload.py --payload dist/stable_app") == 2  # pre-compile audit and final audit
    assert 'throw "payload audit refused the package"' in INSTALLER_CI and 'throw "final payload audit refused the package"' in INSTALLER_CI
    assert "--payload-list reports/payload-files.sha256" in INSTALLER_CI  # the installed folder must equal the audited list exactly
    assert "tests/test_installer_dev_dependency_payload.py" in INSTALLER_CI
