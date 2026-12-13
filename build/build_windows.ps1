param(
    [ValidateSet("nuitka", "pyinstaller")]
    [string]$Tool = "nuitka",
    [ValidateSet("m2", "m1")]
    [string]$Target = "m2",
    [switch]$SkipInstaller
)

$ErrorActionPreference = "Stop"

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

Write-Host "[1/4] Running pytest verification suite..."
& $PythonExe -m pytest -v (Join-Path $ProjectRoot "tests")
if ($LASTEXITCODE -ne 0) {
    throw "pytest failed. Aborting Windows build."
}

Write-Host "[2/4] Warming up Numba JIT cache..."
$env:NUMBA_CACHE_DIR = $NumbaCacheDir
& $PythonExe -c "from build.numba_cache import warmup_numba_kernels; p = warmup_numba_kernels(); print('Numba cache:', p)"
if ($LASTEXITCODE -ne 0) {
    throw "Numba warmup failed."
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

if (Test-Path $NumbaCacheDir) {
    $TargetCache = Join-Path $DistDir "numba_cache"
    New-Item -ItemType Directory -Force -Path $TargetCache | Out-Null
    Copy-Item -Path "$NumbaCacheDir\*" -Destination $TargetCache -Recurse -Force
}

if (-not $SkipInstaller) {
    Write-Host "[4/4] Building Windows setup.exe via Inno Setup..."
    $Iscc = Get-Command "iscc.exe" -ErrorAction SilentlyContinue
    if (-not $Iscc) {
        $DefaultIscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
        if (Test-Path $DefaultIscc) {
            $Iscc = Get-Item $DefaultIscc
        } else {
            throw "Inno Setup compiler (ISCC.exe) not found. Install Inno Setup 6 or run with -SkipInstaller."
        }
    }
    & $Iscc $IssFile
    if ($LASTEXITCODE -ne 0) {
        throw "Inno Setup compilation failed."
    }
    Write-Host "Installer created successfully in $ProjectRoot\dist\$SetupBase"
} else {
    Write-Host "[4/4] Skipping Inno Setup (-SkipInstaller)."
}
