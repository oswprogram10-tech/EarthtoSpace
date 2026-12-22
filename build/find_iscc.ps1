# Locate the Inno Setup compiler (ISCC.exe) WITHOUT installing anything.
#
# Dot-source this file, then call Find-Iscc. It returns an object with
#   Path      full path of ISCC.exe, or $null when none was found
#   Searched  every place that was looked at, in order (for the error message)
#
# Order (the first hit wins):
#   1. -Explicit (the build script's -IsccPath), then the ISCC_EXE environment variable. An explicit path that does not
#      exist is an error for the caller: there is no silent fallback to some other Inno Setup.
#   2. iscc.exe on PATH
#   3. the usual install folders: per-user (%LOCALAPPDATA%\Programs\Inno Setup 6), then Program Files (x86), then Program Files
#   4. the install location Inno Setup records in the registry (per-user HKCU first, then HKLM, 32- and 64-bit views)

function Get-IsccCandidates {
    param(
        [string]$LocalAppData = $env:LOCALAPPDATA,
        [string]$ProgramFilesX86 = ${env:ProgramFiles(x86)},
        [string]$ProgramFiles = $env:ProgramFiles
    )
    $list = New-Object System.Collections.Generic.List[string]
    if ($LocalAppData) { $list.Add((Join-Path $LocalAppData "Programs\Inno Setup 6\ISCC.exe")) }
    if ($ProgramFilesX86) { $list.Add((Join-Path $ProgramFilesX86 "Inno Setup 6\ISCC.exe")) }
    if ($ProgramFiles) { $list.Add((Join-Path $ProgramFiles "Inno Setup 6\ISCC.exe")) }
    return $list.ToArray()
}

function Get-IsccRegistryCandidates {
    $keys = @(
        "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup 6_is1",
        "HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup 6_is1",
        "HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup 6_is1"
    )
    $list = New-Object System.Collections.Generic.List[string]
    foreach ($key in $keys) {
        $item = Get-ItemProperty -Path $key -ErrorAction SilentlyContinue
        if ($item -and $item.InstallLocation) {
            $list.Add((Join-Path ([string]$item.InstallLocation) "ISCC.exe"))
        }
    }
    return $list.ToArray()
}

function Find-Iscc {
    param([string]$Explicit = "")
    $searched = New-Object System.Collections.Generic.List[string]

    $given = $Explicit
    if (-not $given -and $env:ISCC_EXE) { $given = $env:ISCC_EXE }
    if ($given) {
        $searched.Add($given)
        if (Test-Path -LiteralPath $given -PathType Leaf) {
            return [pscustomobject]@{ Path = (Resolve-Path -LiteralPath $given).Path; Searched = $searched.ToArray() }
        }
        return [pscustomobject]@{ Path = $null; Searched = $searched.ToArray() }
    }

    $searched.Add("iscc.exe on PATH")
    $onPath = Get-Command "iscc.exe" -ErrorAction SilentlyContinue
    if ($onPath) {
        return [pscustomobject]@{ Path = $onPath.Source; Searched = $searched.ToArray() }
    }

    foreach ($candidate in ((Get-IsccCandidates) + (Get-IsccRegistryCandidates))) {
        $searched.Add($candidate)
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return [pscustomobject]@{ Path = $candidate; Searched = $searched.ToArray() }
        }
    }
    return [pscustomobject]@{ Path = $null; Searched = $searched.ToArray() }
}
