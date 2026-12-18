<#
OpenCode 워커 관리 스크립트 (Windows PowerShell 5.1 이상)

  .\tools\workers\worker.ps1 new    -Name m4-geo            # 작업 폴더·브랜치 만들기
  .\tools\workers\worker.ps1 run    -Name m4-geo -Task card.md   # 작업 지시로 워커 실행(뒤에서)
  .\tools\workers\worker.ps1 status                         # 모든 워커 상태
  .\tools\workers\worker.ps1 log    -Name m4-geo            # 마지막 실행 기록
  .\tools\workers\worker.ps1 remove -Name m4-geo            # 작업 폴더 정리(브랜치는 남김)

자세한 설명: docs/opencode_workers.md
#>
param(
    [Parameter(Position = 0, Mandatory = $true)]
    [ValidateSet('new', 'run', 'status', 'log', 'remove')]
    [string]$Command,
    [string]$Name,
    [string]$Task,
    [string]$Base = 'main',
    [string]$Model = 'omni/gpt-6.1-sol',
    [int]$MaxParallel = 3,   # TODO(balance): Omni 계정 실측 기준 (2026-12-18, 5개 동시 시 한도 초과 재시도 다수)
    [int]$Lines = 40,
    [switch]$DeleteBranch
)

# git 이 안내 문구를 stderr 로 내보내므로 'Stop' 을 쓰면 PowerShell 5.1 이 정상 출력을 오류로 보고 멈춘다.
# 대신 git 종료 코드를 직접 확인한다.
$ErrorActionPreference = 'Continue'
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$Python = Join-Path $RepoRoot '.venv\Scripts\python.exe'
$WorkRoot = Join-Path (Split-Path $RepoRoot -Qualifier) '\e2s-workers'
$WtRoot = Join-Path $WorkRoot 'wt'
$LogRoot = Join-Path $WorkRoot 'logs'
$StateRoot = Join-Path $WorkRoot 'state'
$RulesFile = Join-Path $PSScriptRoot 'WORKER_RULES.md'
$OpenCode = Join-Path $env:APPDATA 'npm\node_modules\@opencode\cli\bin\opencode.exe'

function Fail([string]$msg) { Write-Host "오류: $msg" -ForegroundColor Red; exit 1 }
function Git-Do { & git.exe -C $RepoRoot @args 2>&1 | ForEach-Object { Write-Host "$_" }; if ($LASTEXITCODE -ne 0) { Fail "git $($args -join ' ') 실패" } }

function Need-Name {
    if (-not $Name) { Fail '-Name 이 필요합니다.' }
    if ($Name -notmatch '^[a-z0-9][a-z0-9-]{0,39}$') { Fail '이름은 영어 소문자·숫자·하이픈만, 40자 이내로 씁니다. 예: m4-geo' }
}
function Wt-Path { Join-Path $WtRoot $Name }
function Branch-Name { "worker/$Name" }
function State-File([string]$n) { Join-Path $StateRoot "$n.json" }

function Read-State([string]$n) {
    $f = State-File $n
    if (Test-Path $f) { return Get-Content $f -Raw -Encoding UTF8 | ConvertFrom-Json }
    return $null
}

function Is-Running($state) {
    if (-not $state -or -not $state.pid) { return $false }
    $p = Get-Process -Id $state.pid -ErrorAction SilentlyContinue
    return ($p -and $p.ProcessName -eq 'opencode' -and $p.StartTime.ToString('o') -eq $state.proc_start)
}

function Count-ModelRuns {
    # 이 스크립트 밖에서 띄운 것까지 포함해, 같은 공급자로 도는 opencode run 수를 센다.
    $provider = ($Model -split '/')[0]
    $procs = Get-CimInstance Win32_Process -Filter "Name='opencode.exe'" -ErrorAction SilentlyContinue
    return @($procs | Where-Object { $_.CommandLine -match '\srun\s' -and $_.CommandLine -match "\s$provider/" }).Count
}

function Ensure-Guards {
    # 1) 워커 작업 폴더의 설정·지시 파일이 git에 잡히지 않게 한다 (모든 작업 폴더가 공유하는 info/exclude).
    $common = (& git.exe -C $RepoRoot rev-parse --git-common-dir).Trim()
    if (-not [IO.Path]::IsPathRooted($common)) { $common = Join-Path $RepoRoot $common }
    $exclude = Join-Path $common 'info\exclude'
    New-Item -ItemType Directory -Force (Split-Path $exclude) | Out-Null
    $cur = if (Test-Path $exclude) { [IO.File]::ReadAllText($exclude) } else { '' }
    foreach ($line in '/opencode.json', '/.worker/') {
        if ($cur -notmatch [regex]::Escape($line)) { [IO.File]::AppendAllText($exclude, "`n$line", $Utf8NoBom); $cur += "`n$line" }
    }
    # 2) 워커 작업 폴더에서의 git push 를 막는 pre-push hook (이 PC에만 있음).
    $hook = Join-Path $common 'hooks\pre-push'
    $marker = 'e2s-worker-guard'
    if ((Test-Path $hook) -and -not ((Get-Content $hook -Raw) -match $marker)) {
        Fail "이미 다른 pre-push hook 이 있습니다: $hook . 내용을 확인한 뒤 직접 합쳐 주세요."
    }
    $hookText = "#!/bin/sh`n# $marker : OpenCode 워커 작업 폴더에서는 push 를 거부한다. (tools/workers/worker.ps1 이 설치)`ntop=`$(git rev-parse --show-toplevel)`ncase `"`$top`" in`n  */e2s-workers/wt/*) echo `"push 차단: 워커 작업 폴더(`$top)에서는 push 할 수 없습니다.`" >&2; exit 1;;`nesac`nexit 0`n"
    [IO.File]::WriteAllText($hook, $hookText, $Utf8NoBom)
}

function Write-WorkerConfig([string]$wt) {
    # 워커 폴더 전용 OpenCode 설정: 위험한 git 명령과 설치 명령을 거부한다.
    $deny = @(
        'git push*', 'git merge*', 'git rebase*', 'git pull*', 'git fetch*',
        'git checkout*', 'git switch*', 'git reset --hard*', 'git branch -D*', 'git branch -d*',
        'git worktree*', 'git remote*', 'git config*', 'git -C*',
        'pip install*', '*pip install*', '*python* -m venv*', '*git push*', '*--no-verify*'
    )
    # Windows 에서는 명령 도구 이름이 'shell', 다른 환경에서는 'bash' 라서 둘 다 막는다.
    $rules = @(foreach ($act in 'shell', 'bash') { foreach ($r in $deny) { [ordered]@{ action = $act; resource = $r; effect = 'deny' } } })
    $cfg = [ordered]@{ '$schema' = 'https://opencode.ai/config.json'; permissions = $rules }
    [IO.File]::WriteAllText((Join-Path $wt 'opencode.json'), ($cfg | ConvertTo-Json -Depth 5), $Utf8NoBom)
}

switch ($Command) {

    'new' {
        Need-Name
        $wt = Wt-Path; $br = Branch-Name
        if (Test-Path $wt) { Fail "이미 있는 작업 폴더입니다: $wt" }
        & git.exe -C $RepoRoot show-ref --verify --quiet "refs/heads/$br"
        if ($LASTEXITCODE -eq 0) { Fail "브랜치 $br 이(가) 이미 있습니다. 다른 이름을 쓰거나 먼저 정리하세요." }
        New-Item -ItemType Directory -Force $WtRoot, $LogRoot, $StateRoot | Out-Null
        Ensure-Guards
        Git-Do worktree add --quiet -b $br $wt $Base
        Write-WorkerConfig $wt
        New-Item -ItemType Directory -Force (Join-Path $wt '.worker') | Out-Null
        Write-Host "만듦: 작업 폴더 $wt , 브랜치 $br (기준 $Base)" -ForegroundColor Green
    }

    'run' {
        Need-Name
        $wt = Wt-Path; $br = Branch-Name
        if (-not (Test-Path $wt)) { Fail "작업 폴더가 없습니다. 먼저: worker.ps1 new -Name $Name" }
        if (-not $Task -or -not (Test-Path $Task)) { Fail '-Task 로 작업 지시 파일(.md)을 주세요.' }
        if (-not (Test-Path $OpenCode)) { Fail "opencode.exe 를 찾지 못했습니다: $OpenCode" }
        if (-not (Test-Path $Python)) { Fail "본 저장소 가상환경이 없습니다: $Python" }
        if (Is-Running (Read-State $Name)) { Fail "워커 $Name 이(가) 이미 실행 중입니다." }
        $running = Count-ModelRuns
        if ($running -ge $MaxParallel) { Fail "이미 $running 개가 실행 중입니다(한도 $MaxParallel). 하나가 끝난 뒤 다시 실행하세요." }

        # 공통 규칙 + 작업 지시를 하나로 합쳐 워커 폴더 안 .worker/prompt.md 에 둔다.
        $rules = [IO.File]::ReadAllText($RulesFile, [Text.Encoding]::UTF8)
        $rules = $rules.Replace('{{WORKTREE}}', $wt).Replace('{{BRANCH}}', $br).Replace('{{REPO}}', $RepoRoot).Replace('{{PYTHON}}', $Python)
        $taskText = [IO.File]::ReadAllText((Resolve-Path $Task).Path, [Text.Encoding]::UTF8)
        $prompt = "$rules`n`n---`n`n# 작업 지시`n`n$taskText`n"
        $promptFile = Join-Path $wt '.worker\prompt.md'
        New-Item -ItemType Directory -Force (Split-Path $promptFile) | Out-Null
        [IO.File]::WriteAllText($promptFile, $prompt, $Utf8NoBom)

        $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
        $out = Join-Path $LogRoot "$Name-$stamp.log"
        $err = Join-Path $LogRoot "$Name-$stamp.err.log"
        Copy-Item $promptFile (Join-Path $LogRoot "$Name-$stamp.prompt.md")
        $msg = '작업 지시는 .worker/prompt.md 에 있다. 먼저 그 파일을 끝까지 읽고, 그 안의 규칙과 작업 지시를 그대로 따르라.'
        # --title 을 주면 OpenCode 가 제목 생성용 요청을 따로 보내지 않는다(동시 한도 절약).
        $argLine = "run -m $Model --title worker-$Name `"$msg`""
        $p = Start-Process -FilePath $OpenCode -ArgumentList $argLine -WorkingDirectory $wt `
            -RedirectStandardOutput $out -RedirectStandardError $err -WindowStyle Hidden -PassThru
        $state = [ordered]@{
            name = $Name; branch = $br; worktree = $wt; model = $Model; pid = $p.Id
            proc_start = $p.StartTime.ToString('o'); started = (Get-Date).ToString('s')
            task = (Resolve-Path $Task).Path; log = $out; err = $err
        }
        [IO.File]::WriteAllText((State-File $Name), ($state | ConvertTo-Json), $Utf8NoBom)
        Write-Host "실행: 워커 $Name (pid $($p.Id), 모델 $Model). 동시 실행 $($running + 1)/$MaxParallel" -ForegroundColor Green
        Write-Host "기록: $out"
    }

    'status' {
        $porcelain = & git.exe -C $RepoRoot worktree list --porcelain
        $paths = @($porcelain | Where-Object { $_ -like 'worktree *' } | ForEach-Object { $_.Substring(9) })
        $rootNorm = ($WtRoot -replace '\\', '/').TrimEnd('/') + '/'
        $mine = @($paths | Where-Object { ($_ -replace '\\', '/').StartsWith($rootNorm, [StringComparison]::OrdinalIgnoreCase) })
        Write-Host "같은 공급자로 실행 중인 opencode: $(Count-ModelRuns)/$MaxParallel"
        if ($mine.Count -eq 0) { Write-Host '워커 작업 폴더가 없습니다.'; break }
        $rows = foreach ($wt in $mine) {
            $n = Split-Path $wt -Leaf
            $st = Read-State $n
            $ahead = (& git.exe -C $RepoRoot rev-list --count "$Base..worker/$n" 2>$null)
            $dirty = @(& git.exe -C $wt status --porcelain 2>$null).Count
            [pscustomobject]@{
                이름 = $n
                상태 = if (Is-Running $st) { '실행 중' } elseif ($st) { '멈춤' } else { '대기' }
                새커밋 = $ahead
                수정중파일 = $dirty
                마지막실행 = if ($st) { $st.started } else { '-' }
            }
        }
        $rows | Format-Table -AutoSize
    }

    'log' {
        Need-Name
        $st = Read-State $Name
        if (-not $st) { Fail "워커 $Name 의 실행 기록이 없습니다." }
        Write-Host "== $($st.log)  (실행 중: $(Is-Running $st))"
        if (Test-Path $st.err) { Get-Content $st.err -Encoding UTF8 -Tail $Lines }
        Write-Host '== 마지막 답변(stdout)'
        if (Test-Path $st.log) { Get-Content $st.log -Encoding UTF8 -Tail $Lines }
    }

    'remove' {
        Need-Name
        $wt = Wt-Path; $br = Branch-Name
        if (Is-Running (Read-State $Name)) { Fail "워커 $Name 이(가) 실행 중입니다. 끝난 뒤 정리하세요." }
        if (Test-Path $wt) {
            $dirty = @(& git.exe -C $wt status --porcelain).Count
            if ($dirty -gt 0) { Fail "커밋 안 된 변경이 $dirty 개 있습니다. 확인 후 커밋하거나 직접 지우세요: $wt" }
            Remove-Item -Recurse -Force (Join-Path $wt '.worker'), (Join-Path $wt 'opencode.json') -ErrorAction SilentlyContinue
            Git-Do worktree remove $wt
            Write-Host "작업 폴더 정리: $wt" -ForegroundColor Green
        }
        if ($DeleteBranch) {
            # -d 는 병합된 브랜치만 지운다. 병합 안 된 작업은 지우지 않는다.
            & git.exe -C $RepoRoot branch -d $br
            if ($LASTEXITCODE -ne 0) { Fail "브랜치 $br 은(는) 아직 병합되지 않아 남겨 두었습니다." }
        } else {
            Write-Host "브랜치 $br 은(는) 남겨 두었습니다. (병합 후 지우려면 -DeleteBranch)"
        }
        Remove-Item (State-File $Name) -ErrorAction SilentlyContinue
    }
}
