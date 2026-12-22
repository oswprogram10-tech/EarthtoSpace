# Executes build\find_iscc.ps1 against temporary folders. Nothing is installed; only %TEMP% is touched.
# Exit code = number of failed checks. Run by the Windows CI job of .github/workflows/installer-foundation.yml.

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "find_iscc.ps1")

$script:failures = 0
function Assert-That {
    param([bool]$Condition, [string]$Name)
    if ($Condition) {
        Write-Host "PASS $Name"
    } else {
        Write-Host "FAIL $Name"
        $script:failures++
    }
}

function Test-SamePath {
    # Temp paths on Windows runners may be 8.3 short names; compare normalized, case-insensitive.
    param([string]$A, [string]$B)
    if (-not $A -or -not $B) { return $false }
    return ([System.IO.Path]::GetFullPath($A) -ieq [System.IO.Path]::GetFullPath($B))
}

function New-FakeIscc {
    param([string]$Folder)
    New-Item -ItemType Directory -Force -Path $Folder | Out-Null
    $file = Join-Path $Folder "ISCC.exe"
    New-Item -ItemType File -Force -Path $file | Out-Null
    return (Resolve-Path -LiteralPath $file).Path
}

$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("ets find iscc " + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path $tmp | Out-Null

$saved = @{
    LOCALAPPDATA = $env:LOCALAPPDATA
    ProgramFilesX86 = ${env:ProgramFiles(x86)}
    ProgramFiles = $env:ProgramFiles
    PATH = $env:PATH
    ISCC_EXE = $env:ISCC_EXE
}

try {
    # Isolate: no real PATH entry, no real Program Files, no real ISCC_EXE can answer.
    $emptyBin = Join-Path $tmp "emptybin"
    New-Item -ItemType Directory -Force -Path $emptyBin | Out-Null
    $env:PATH = $emptyBin
    $env:ISCC_EXE = $null
    $env:LOCALAPPDATA = Join-Path $tmp "local"
    ${env:ProgramFiles(x86)} = Join-Path $tmp "pf86"
    $env:ProgramFiles = Join-Path $tmp "pf"

    # 1. an explicit path that exists is used as given
    $explicit = New-FakeIscc (Join-Path $tmp "explicit")
    $r = Find-Iscc -Explicit $explicit
    Assert-That (Test-SamePath $r.Path $explicit) "explicit existing path is used"

    # 2. an explicit path that does not exist is NOT replaced by another Inno Setup, even when one is installed per-user
    $perUser = New-FakeIscc (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6")
    $missing = Join-Path $tmp "nowhere\ISCC.exe"
    $r = Find-Iscc -Explicit $missing
    Assert-That ($null -eq $r.Path) "explicit missing path gives no fallback"
    Assert-That ($r.Searched -contains $missing -and $r.Searched.Count -eq 1) "explicit missing path is the only place reported"

    # 3. the per-user install folder is found (no explicit path, empty PATH)
    $r = Find-Iscc
    Assert-That (Test-SamePath $r.Path $perUser) "per-user install folder (LOCALAPPDATA\Programs\Inno Setup 6) is found"

    # 4. per-user wins over Program Files (x86)
    $pf86 = New-FakeIscc (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6")
    $r = Find-Iscc
    Assert-That (Test-SamePath $r.Path $perUser) "per-user install is preferred to Program Files (x86)"

    # 5. Program Files (x86) is found when there is no per-user install
    Remove-Item -Recurse -Force (Join-Path $env:LOCALAPPDATA "Programs")
    $r = Find-Iscc
    Assert-That (Test-SamePath $r.Path $pf86) "Program Files (x86) install is found"

    # 6. the ISCC_EXE variable acts like an explicit path (and is also never silently replaced)
    $viaEnv = New-FakeIscc (Join-Path $tmp "viaenv")
    $env:ISCC_EXE = $viaEnv
    $r = Find-Iscc
    Assert-That (Test-SamePath $r.Path $viaEnv) "ISCC_EXE is used"
    $env:ISCC_EXE = Join-Path $tmp "gone\ISCC.exe"
    $r = Find-Iscc
    Assert-That ($null -eq $r.Path) "a wrong ISCC_EXE gives no fallback"
    $env:ISCC_EXE = $null

    # 7. iscc.exe on PATH wins over the install folders
    $binDir = Join-Path $tmp "bin"
    New-Item -ItemType Directory -Force -Path $binDir | Out-Null
    $onPath = Join-Path $binDir "iscc.exe"
    New-Item -ItemType File -Force -Path $onPath | Out-Null
    New-FakeIscc (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6") | Out-Null
    $env:PATH = $binDir
    $r = Find-Iscc
    Assert-That (Test-SamePath $r.Path $onPath) "iscc.exe on PATH is preferred to the install folders"
    $env:PATH = $emptyBin

    # 8. nothing found: no path, and every place that was looked at is listed in the order of the documented search
    Remove-Item -Recurse -Force (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6")
    $r = Find-Iscc
    $listed = ($r.Searched -join "|")
    if ($null -eq $r.Path) {
        Assert-That ($listed -like "*iscc.exe on PATH*" -and $listed -like "*Programs\Inno Setup 6\ISCC.exe*" -and $listed -like "*pf86*" -and $listed -like "*pf\Inno Setup 6*") "not found: the searched places are listed"
    } else {
        Write-Host "NOTE a registry entry on this machine points to a real Inno Setup: $($r.Path)"
    }

    # 9. the helper functions only build paths; they create nothing
    $before = (Get-ChildItem -Recurse -Force $tmp | Measure-Object).Count
    $null = Get-IsccCandidates
    $null = Get-IsccRegistryCandidates
    $after = (Get-ChildItem -Recurse -Force $tmp | Measure-Object).Count
    Assert-That ($before -eq $after) "candidate lookup creates no files"
}
finally {
    $env:LOCALAPPDATA = $saved.LOCALAPPDATA
    ${env:ProgramFiles(x86)} = $saved.ProgramFilesX86
    $env:ProgramFiles = $saved.ProgramFiles
    $env:PATH = $saved.PATH
    $env:ISCC_EXE = $saved.ISCC_EXE
    Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}

Write-Host "find_iscc checks failed: $script:failures"
exit $script:failures
