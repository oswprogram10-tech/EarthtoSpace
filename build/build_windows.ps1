param(
    [ValidateSet("nuitka", "pyinstaller")]
    [string]$Tool = "nuitka",
    [ValidateSet("m2", "m1", "stable")]
    [string]$Target = "m2",
    [switch]$SkipInstaller,
    # Skip the full pytest run of step 1 (CI runs its own tests). Default: tests run, as before.
    [switch]$SkipTests,
    # Full path of ISCC.exe. Without it: ISCC_EXE, PATH, the usual per-user and system install folders, the registry.
    # Nothing is ever installed by this script.
    [string]$IsccPath = ""
)

$ErrorActionPreference = "Stop"

. (Join-Path $PSScriptRoot "find_iscc.ps1")

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$DataDir = Join-Path $ProjectRoot "data"
$AssetsDir = Join-Path $ProjectRoot "assets"  # earth map for the globe and the 1836 scenario
$NumbaCacheDir = Join-Path $ProjectRoot ".numba_cache"

if ($Target -eq "m2") {
    $AppName = "SolarisM2"
    $DistDir = Join-Path $ProjectRoot "dist\m2_app"
    $EntryScript = Join-Path $ProjectRoot "build\m2_app.py"
    $IssFile = Join-Path $PSScriptRoot "installer_m2.iss"
    $SetupBase = "SolarisM2_Setup.exe"
} elseif ($Target -eq "stable") {
    # Stable 1.0 CANDIDATE installer foundation (not a release). PyInstaller is the official CI path and the only tool here.
    $AppName = "EarthtoSpace"
    $DistDir = Join-Path $ProjectRoot "dist\stable_app"
    $EntryScript = Join-Path $ProjectRoot "build\m2_app.py"
    $IssFile = Join-Path $PSScriptRoot "installer_stable1.iss"
    $SetupBase = "EarthtoSpace_Setup_1.0.0-candidate.0.exe"
    $StageDir = Join-Path $ProjectRoot "dist\_stage\stable"
    if (-not $PSBoundParameters.ContainsKey("Tool")) { $Tool = "pyinstaller" }
    if ($Tool -ne "pyinstaller") {
        throw "-Target stable is built with PyInstaller only (the official CI path); -Tool nuitka is not supported for it."
    }
} else {
    $AppName = "SolarisM1"
    $DistDir = Join-Path $ProjectRoot "dist\m1_app"
    $EntryScript = Join-Path $ProjectRoot "build\m1_app.py"
    $IssFile = Join-Path $PSScriptRoot "installer.iss"
    $SetupBase = "SolarisM1_Setup.exe"
}

if (-not (Test-Path $PythonExe)) {
    throw "Virtual environment Python not found at $PythonExe"
}

if ($SkipTests) {
    Write-Host "[1/4] Skipping the pytest verification suite (-SkipTests)."
} else {
    Write-Host "[1/4] Running pytest verification suite..."
    & $PythonExe -m pytest -v (Join-Path $ProjectRoot "tests")
    if ($LASTEXITCODE -ne 0) {
        throw "pytest failed. Aborting Windows build."
    }
}

Write-Host "[2/4] Warming up Numba JIT cache..."
$env:NUMBA_CACHE_DIR = $NumbaCacheDir
& $PythonExe -c "from build.numba_cache import warmup_numba_kernels; p = warmup_numba_kernels(); print('Numba cache:', p)"
if ($LASTEXITCODE -ne 0) {
    throw "Numba warmup failed."
}

if ($Target -eq "stable") {
    # Only approved, tracked assets (build\release_assets_policy.json), read from the git commit, never the working folder.
    Write-Host "[2b/4] Staging approved tracked assets..."
    & $PythonExe (Join-Path $ProjectRoot "tools\stage_release_assets.py") --out $StageDir --strict
    if ($LASTEXITCODE -ne 0) {
        throw "Asset staging failed. See build\release_assets_policy.json (nothing outside it is packaged)."
    }
}

if (Test-Path $DistDir) {
    Remove-Item -Recurse -Force $DistDir
}
New-Item -ItemType Directory -Force -Path $DistDir | Out-Null

Write-Host "[3/4] Packaging Windows binary ($Target) using $Tool..."
if ($Tool -eq "nuitka") {
    & $PythonExe -m nuitka `
        --standalone `
        --windows-console-mode=disable `
        --enable-plugin=pyside6 `
        --include-package=game `
        --include-package=build `
        --include-package=moderngl `
        --include-package=glcontext `
        --include-data-dir="$DataDir=data" `
        --include-data-dir="$AssetsDir=assets" `
        --output-dir="$ProjectRoot\dist" `
        --output-filename="$AppName.exe" `
        "$EntryScript"
    if ($LASTEXITCODE -ne 0) {
        throw "Nuitka build failed."
    }
    $NuitkaDist = Join-Path $ProjectRoot "dist\$($Target)_app.dist"
    if (Test-Path $NuitkaDist) {
        Move-Item -Path "$NuitkaDist\*" -Destination $DistDir -Force
        Remove-Item -Recurse -Force $NuitkaDist
    }
} elseif ($Target -eq "stable") {
    # Stable candidate: data, assets and the built-in theme come from the staged set, not from the working folders.
    # PyYAML is a developer-only test dependency (pyproject [dev]); numba.core.config and numpy.__config__ import it only when it is
    # installed, so a build from a developer environment bundled it (yaml + its C extension). The game never uses it, and a bundled
    # copy would let Numba read a .numba_config.yaml from the working folder: it is excluded explicitly in both PyInstaller builds,
    # and tools/audit_release_payload.py refuses it as a file or a frozen module (installer report guard R3).
    $PyWork = Join-Path $ProjectRoot "dist\_pyinstaller_work\$AppName"
    & $PythonExe -m PyInstaller `
        --noconfirm `
        --clean `
        --windowed `
        --name "$AppName" `
        --distpath "$ProjectRoot\dist" `
        --workpath "$PyWork" `
        --specpath "$PyWork" `
        --paths "$ProjectRoot" `
        --add-data "$StageDir\data;data" `
        --add-data "$StageDir\assets;assets" `
        --add-data "$StageDir\game\themes\builtin;game\themes\builtin" `
        --hidden-import "numba" `
        --hidden-import "llvmlite" `
        --hidden-import "numpy" `
        --hidden-import "PySide6" `
        --hidden-import "moderngl" `
        --hidden-import "glcontext" `
        --hidden-import "msgpack" `
        --hidden-import "zstandard" `
        --exclude-module "yaml" `
        --exclude-module "_yaml" `
        "$EntryScript"
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller build failed."
    }
    $PyDist = Join-Path $ProjectRoot "dist\$AppName"
    if (Test-Path $PyDist) {
        Move-Item -Path "$PyDist\*" -Destination $DistDir -Force
        Remove-Item -Recurse -Force $PyDist
    }
    Copy-Item -Path (Join-Path $StageDir "STAGE_MANIFEST.json") -Destination (Join-Path $DistDir "STAGE_MANIFEST.json") -Force
    # Package-metadata hygiene: pip writes the developer's checkout path into direct_url.json of a local install and PyInstaller
    # copies it. Remove only those files (and their RECORD line); METADATA, licenses and versions stay byte-identical. Proof is kept.
    $HygieneReport = Join-Path $ProjectRoot "dist\_reports\metadata-hygiene.json"
    Write-Host "Package metadata before cleaning:"
    & $PythonExe -m build.dist_metadata scan $DistDir
    & $PythonExe -m build.dist_metadata apply $DistDir --report $HygieneReport
    if ($LASTEXITCODE -ne 0) {
        throw "Package metadata hygiene failed: see the report $HygieneReport"
    }
    & $PythonExe -m build.dist_metadata check $DistDir
    if ($LASTEXITCODE -ne 0) {
        throw "A developer/build path is still present in the package metadata."
    }
} else {
    # Keep PyInstaller's work/spec files out of the source 'build' package (its default workpath is .\build).
    $PyWork = Join-Path $ProjectRoot "dist\_pyinstaller_work\$AppName"
    & $PythonExe -m PyInstaller `
        --noconfirm `
        --clean `
        --windowed `
        --name "$AppName" `
        --distpath "$ProjectRoot\dist" `
        --workpath "$PyWork" `
        --specpath "$PyWork" `
        --paths "$ProjectRoot" `
        --add-data "$DataDir;data" `
        --add-data "$AssetsDir;assets" `
        --hidden-import "numba" `
        --hidden-import "llvmlite" `
        --hidden-import "numpy" `
        --hidden-import "PySide6" `
        --hidden-import "moderngl" `
        --hidden-import "glcontext" `
        --hidden-import "msgpack" `
        --hidden-import "zstandard" `
        --exclude-module "yaml" `
        --exclude-module "_yaml" `
        "$EntryScript"
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller build failed."
    }
    $PyDist = Join-Path $ProjectRoot "dist\$AppName"
    if (Test-Path $PyDist) {
        Move-Item -Path "$PyDist\*" -Destination $DistDir -Force
        Remove-Item -Recurse -Force $PyDist
    }
}

if (($Target -ne "stable") -and (Test-Path $NumbaCacheDir)) {
    # Not for the stable candidate: those .nbc/.nbi files record the builder's absolute source paths, Numba never reuses them on
    # another machine, and the packaged program builds its own cache in the player's per-user cache folder (build/numba_cache.py).
    $TargetCache = Join-Path $DistDir "numba_cache"
    New-Item -ItemType Directory -Force -Path $TargetCache | Out-Null
    Copy-Item -Path "$NumbaCacheDir\*" -Destination $TargetCache -Recurse -Force
}

if ($Target -eq "stable") {
    # The audit of the exact payload, right before it can be packed: no build-time Numba cache, no model/kernel/unapproved file, and none of
    # THIS machine's paths or names (checkout, profile, user name, Python, venv) in any file's bytes. Refuses; deletes nothing.
    Write-Host "Auditing the payload the installer will pack..."
    $AuditReport = Join-Path $ProjectRoot "dist\_reports\payload-audit.json"
    $AuditList = Join-Path $ProjectRoot "dist\_reports\payload-files.sha256"
    & $PythonExe (Join-Path $ProjectRoot "tools\audit_release_payload.py") --payload $DistDir --root $ProjectRoot --report $AuditReport --list $AuditList
    if ($LASTEXITCODE -ne 0) {
        throw "Payload audit refused the package (see above and $AuditReport). Nothing was packed into an installer."
    }
}

if (-not $SkipInstaller) {
    Write-Host "[4/4] Building Windows setup.exe via Inno Setup..."
    $Found = Find-Iscc -Explicit $IsccPath
    if (-not $Found.Path) {
        $tried = ($Found.Searched | ForEach-Object { "  - $_" }) -join [Environment]::NewLine
        throw ("Inno Setup compiler (ISCC.exe) not found. Nothing was installed. Pass -IsccPath <full path to ISCC.exe>, " +
               "install Inno Setup 6 yourself (per-user or all-users), or run with -SkipInstaller. Searched:" +
               [Environment]::NewLine + $tried)
    }
    Write-Host "Using ISCC: $($Found.Path)"
    & $Found.Path $IssFile
    if ($LASTEXITCODE -ne 0) {
        throw "Inno Setup compilation failed."
    }
    Write-Host "Installer created successfully in $ProjectRoot\dist\$SetupBase"
} else {
    Write-Host "[4/4] Skipping Inno Setup (-SkipInstaller)."
}
