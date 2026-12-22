"""Installer foundation: static contracts of build_windows.ps1, find_iscc.ps1 and the installer scripts.

PowerShell and Inno Setup are not run here (not available on Linux); the Windows CI job parses and executes them. These
tests pin what must not drift: the official PyInstaller path, the existing M1/M2 installer identities, and the promises of
the new stable candidate installer (own AppId, clear candidate version, no deletion of player data, nothing installed)."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
PS1 = (BUILD / "build_windows.ps1").read_text(encoding="utf-8")
FIND = (BUILD / "find_iscc.ps1").read_text(encoding="utf-8")
STABLE = (BUILD / "installer_stable1.iss").read_text(encoding="utf-8")
M2 = (BUILD / "installer_m2.iss").read_text(encoding="utf-8")
M1 = (BUILD / "installer.iss").read_text(encoding="utf-8")
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

M1_APPID = "{{8E92D6B4-5C13-4E58-9B42-2E74B45E12A1}"
M2_APPID = "{{9A31F7D5-6D24-4F69-8C53-3F85C56F23B2}"


def _iss(text: str, key: str) -> str:
    m = re.search(rf"^{key}=(.*)$", text, re.M)
    assert m, key
    return m.group(1).strip()


def _sections(text: str) -> set[str]:
    return set(re.findall(r"^\[(\w+)\]", text, re.M))


def _pyinstaller_blocks(text: str) -> list[str]:
    blocks = []
    for m in re.finditer(r"-m PyInstaller", text):
        ends = [i for i in (text.find('"$EntryScript"', m.start()), text.find("m2_app.py", m.start())) if i != -1]  # ps1 / ci.yml spelling
        blocks.append(text[m.start():min(ends)])
    return blocks


def _flags(block: str) -> dict:
    return {
        "plain": sorted(set(re.findall(r"--(noconfirm|clean|windowed)\b", block))),
        "hidden": sorted(re.findall(r'--hidden-import\s+"?([\w.]+)"?', block)),
        "add_data_dest": [d.replace("\\", "/") for d in re.findall(r'--add-data\s+"[^"]*;([^"]*)"', block)],
    }


# ------------------------------------------------------------------ the official PyInstaller path is preserved


def test_defaults_of_the_existing_targets_are_unchanged():
    assert re.search(r'\[string\]\$Tool = "nuitka"', PS1) and re.search(r'\[string\]\$Target = "m2"', PS1)
    assert '[ValidateSet("m2", "m1", "stable")]' in PS1
    assert "SolarisM2" in PS1 and 'installer_m2.iss' in PS1 and "SolarisM1_Setup.exe" in PS1  # m1/m2 branches still there
    assert "pytest -v" in PS1 and "[1/4] Running pytest verification suite" in PS1  # tests still run unless -SkipTests is given


def test_legacy_pyinstaller_block_matches_the_official_ci_options():
    blocks = _pyinstaller_blocks(PS1)
    legacy = blocks[-1]  # the final else-branch (m1/m2); the stable branch comes before it
    ci_block = _pyinstaller_blocks(CI)[0]
    assert _flags(legacy) == _flags(ci_block)
    assert _flags(legacy)["add_data_dest"] == ["data", "assets"]
    assert {"numba", "llvmlite", "numpy", "PySide6", "moderngl", "glcontext", "msgpack", "zstandard"} == set(_flags(legacy)["hidden"])
    assert '--add-data "$DataDir;data"' in legacy and '--add-data "$AssetsDir;assets"' in legacy  # whole-folder bundling stays m1/m2 behaviour


def test_stable_target_is_pyinstaller_only_and_packages_the_staged_set_only():
    blocks = _pyinstaller_blocks(PS1)
    assert len(blocks) == 2
    stable = next(b for b in blocks if "$StageDir" in b)
    f, legacy = _flags(stable), _flags(blocks[-1])
    assert f["hidden"] == legacy["hidden"] and f["plain"] == legacy["plain"]  # same runtime imports and window mode as the official path
    assert f["add_data_dest"] == ["data", "assets", "game/themes/builtin"]  # built-in theme is packaged next to game/themes
    assert "$DataDir" not in stable and "$AssetsDir" not in stable  # never the working folders
    assert '--name "$AppName"' in stable and '$AppName = "EarthtoSpace"' in PS1
    assert "stage_release_assets.py" in PS1 and "--strict" in PS1
    assert "STAGE_MANIFEST.json" in PS1  # the manifest travels with the package
    assert 'throw "-Target stable is built with PyInstaller only' in PS1
    assert 'if (-not $PSBoundParameters.ContainsKey("Tool")) { $Tool = "pyinstaller" }' in PS1  # PyInstaller is the stable default


# ------------------------------------------------------------------ Inno Setup discovery, and nothing is installed


def test_iscc_discovery_supports_explicit_path_env_path_user_and_system_folders_and_registry():
    assert '[string]$IsccPath = ""' in PS1 and "Find-Iscc -Explicit $IsccPath" in PS1 and '. (Join-Path $PSScriptRoot "find_iscc.ps1")' in PS1
    for needle in ("Programs\\Inno Setup 6\\ISCC.exe", "${env:ProgramFiles(x86)}", "$env:ProgramFiles", "$env:LOCALAPPDATA", "ISCC_EXE",
                   "HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\Inno Setup 6_is1", "HKLM:\\Software\\WOW6432Node", 'Get-Command "iscc.exe"'):
        assert needle in FIND, needle
    body = FIND[FIND.index("function Find-Iscc"):]
    order = [body.index(x) for x in ("$Explicit", 'Get-Command "iscc.exe"', "(Get-IsccCandidates)", "(Get-IsccRegistryCandidates)")]
    assert order == sorted(order)  # explicit, then PATH, then folders, then registry
    # an explicit path that is not there is returned as 'not found' with no fallback to another Inno Setup
    explicit = FIND[FIND.index("if ($given) {"):FIND.index('$searched.Add("iscc.exe on PATH")')]
    assert "Path = $null" in explicit and "return" in explicit and "Get-Command" not in explicit


def test_build_script_reports_what_it_searched_and_installs_nothing():
    assert "Nothing was installed" in PS1 and "-IsccPath" in PS1 and "-SkipInstaller" in PS1
    for text in (PS1, FIND):
        code = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
        for forbidden in ("choco", "winget", "scoop", "Install-Package", "Install-Module", "msiexec", "Invoke-WebRequest", "Invoke-RestMethod",
                          "DownloadFile", "pip install", "apt-get", "Start-BitsTransfer", "curl "):
            assert forbidden not in code, forbidden


# ------------------------------------------------------------------ existing installers keep their identity


def test_m1_and_m2_installers_keep_their_appids_and_names():
    assert _iss(M1, "AppId") == M1_APPID and _iss(M2, "AppId") == M2_APPID
    assert _iss(M2, "OutputBaseFilename") == "SolarisM2_Setup" and _iss(M2, "DefaultDirName") == r"{autopf}\SolarisGrandStrategyM2"
    assert _iss(M1, "OutputBaseFilename") == "SolarisM1_Setup" and _iss(M1, "DefaultDirName") == r"{autopf}\SolarisGrandStrategyM1"
    assert 'MyAppVersion "0.2.0-m2"' in M2 and 'MyAppExeName "SolarisM2.exe"' in M2
    assert r"..\dist\m2_app\*" in M2 and "scenario_2035.json" in M2


# ------------------------------------------------------------------ the new stable candidate installer


def test_stable_candidate_identity_is_new_and_clearly_a_candidate():
    appid = _iss(STABLE, "AppId")
    assert re.fullmatch(r"\{\{[0-9A-F]{8}(-[0-9A-F]{4}){3}-[0-9A-F]{12}\}", appid) and appid not in (M1_APPID, M2_APPID)  # side by side, never an overwrite
    assert re.search(r'#define MyAppName "EarthtoSpace"$', STABLE, re.M) and _iss(STABLE, "AppName") == "{#MyAppName}"
    ver = re.search(r'#define MyAppVersion "([^"]+)"', STABLE).group(1)
    assert "candidate" in ver and ver.startswith("1.0.0")
    assert "candidate" in _iss(STABLE, "OutputBaseFilename") + _iss(STABLE, "AppVersion") + _iss(STABLE, "VersionInfoDescription") + ver
    assert "not a release" in _iss(STABLE, "VersionInfoDescription").lower()
    assert _iss(STABLE, "DefaultDirName") == r"{autopf}\EarthtoSpace" and _iss(STABLE, "UsePreviousAppDir") == "yes"
    assert _iss(STABLE, "OutputBaseFilename") == "EarthtoSpace_Setup_{#MyAppVersion}"
    assert 'EarthtoSpace_Setup_1.0.0-candidate.0.exe' in PS1 and ver == "1.0.0-candidate.0"  # script and installer agree on the file name
    assert _iss(STABLE, "PrivilegesRequiredOverridesAllowed") == "dialog commandline"  # the probe installs per-user without elevation


def test_stable_installer_never_deletes_player_data():
    assert not ({"InstallDelete", "UninstallDelete", "UninstallRun"} & _sections(STABLE))
    code = "\n".join(ln for ln in STABLE.splitlines() if not ln.lstrip().startswith(";"))
    for token in ("{userappdata}", "{localappdata}", "{userdocs}", "{commonappdata}", "{userprofile}", "AppData", "saves", "themes", "mods"):
        assert token not in code, token
    assert "Type: filesandordirs" not in code and "deletevalue" not in code.lower()


def test_stable_installer_ships_only_the_staged_package():
    files = [ln for ln in STABLE.splitlines() if ln.startswith("Source:")]
    assert files == ['Source: "..\\dist\\stable_app\\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "*.nbc,*.nbi"']  # r3: build-time Numba cache is never packed
    assert {"Setup", "Languages", "Tasks", "Files", "Icons", "Run"} == _sections(STABLE)
    assert "{app}\\{#MyAppExeName}" in STABLE and 'MyAppExeName "EarthtoSpace.exe"' in STABLE
    assert "release" not in _iss(STABLE, "AppVersion").lower()  # a candidate must not read like a release


def test_stable_build_cleans_package_metadata_before_the_manifest_is_hashed_and_keeps_the_proof():
    text = (ROOT / "build" / "build_windows.ps1").read_text(encoding="utf-8")
    stable = text[text.index('} elseif ($Target -eq "stable") {\n    # Stable candidate: data'):]
    stable = stable[:stable.index("} else {")]
    assert stable.index("build.dist_metadata scan") < stable.index("build.dist_metadata apply") < stable.index("build.dist_metadata check")
    assert "metadata-hygiene.json" in stable and "throw" in stable[stable.index("build.dist_metadata apply"):]
    legacy = text[text.index("} else {\n    # Keep PyInstaller's work/spec"):]
    assert "dist_metadata" not in legacy  # the legacy M2 path is untouched
