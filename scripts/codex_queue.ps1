[CmdletBinding()]
param(
    [Parameter(Mandatory = $false)]
    [string]$Thread,

    [Parameter(Mandatory = $false)]
    [string]$Workspace = ".",

    [Parameter(Mandatory = $false)]
    [string]$Message,

    [switch]$NoResume,

    [switch]$OpenThread,

    [switch]$WakeOnly,

    [switch]$ResolveOnly,

    [switch]$ListThreads,

    [switch]$NoPreview,

    [switch]$ForceThread,

    [int]$Limit = 10,

    [switch]$Json
)

$ErrorActionPreference = "Stop"
try { [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false) } catch {}

function Resolve-CodexExe {
    $candidates = @()

    try {
        $pkgs = Get-AppxPackage -Name "OpenAI.Codex" -ErrorAction SilentlyContinue |
            Sort-Object { try { [version]$_.Version } catch { [version]"0.0.0.0" } } -Descending
        foreach ($pkg in $pkgs) {
            if ($pkg.InstallLocation) {
                $exe = Join-Path $pkg.InstallLocation "app\resources\codex.exe"
                if (Test-Path -LiteralPath $exe) {
                    $candidates += $exe
                }
            }
        }
    } catch {}

    if ($candidates.Count -eq 0) {
        try {
            $glob = Get-ChildItem -Path "C:\Program Files\WindowsApps\OpenAI.Codex_*\app\resources\codex.exe" -ErrorAction SilentlyContinue |
                Sort-Object FullName -Descending
            foreach ($item in $glob) {
                $candidates += $item.FullName
            }
        } catch {}
    }

    if ($candidates.Count -eq 0) {
        $selfPath = $PSCommandPath
        foreach ($name in @("codex.exe", "codex.cmd", "codex")) {
            $cmd = Get-Command $name -ErrorAction SilentlyContinue |
                Where-Object { $_.Source -and $_.Source -ne $selfPath -and $_.Source -notlike "*.ps1" } |
                Select-Object -First 1
            if ($cmd -and $cmd.Source) {
                $candidates += $cmd.Source
                break
            }
        }
    }

    if ($candidates.Count -eq 0) {
        throw "Could not locate Codex CLI (codex.exe / codex.cmd) via Get-AppxPackage, WindowsApps glob, or PATH."
    }
    return $candidates[0]
}

function Format-RelativeTime {
    param([long]$EpochSeconds)
    if ($EpochSeconds -le 0) { return "" }
    $dt = [DateTimeOffset]::FromUnixTimeSeconds($EpochSeconds).ToLocalTime()
    $diff = [DateTimeOffset]::Now - $dt
    if ($diff.TotalSeconds -lt 60) { return "刚刚" }
    if ($diff.TotalMinutes -lt 60) { return ("{0} 分钟前" -f [int][Math]::Floor($diff.TotalMinutes)) }
    if ($diff.TotalHours -lt 24) { return ("{0} 小时前" -f [int][Math]::Floor($diff.TotalHours)) }
    if ($diff.TotalDays -lt 30) { return ("{0} 天前" -f [int][Math]::Floor($diff.TotalDays)) }
    return $dt.ToString("yyyy-MM-dd")
}

function Read-LineWithTimeout {
    param($Reader, [int]$TimeoutMs = 8000)
    $task = $Reader.ReadLineAsync()
    if (-not $task.Wait($TimeoutMs)) { return $null }
    return $task.Result
}

function Read-BoundThread {
    param([string]$WsClean)
    $wsTaskLog = Join-Path $WsClean "tmp\handoff\task_log.py"
    if (-not (Test-Path -LiteralPath $wsTaskLog -PathType Leaf)) { return $null }
    $content = [System.IO.File]::ReadAllText($wsTaskLog, [System.Text.Encoding]::UTF8)
    $m = [regex]::Match($content, "(?m)^DEFAULT_THREAD\s*=\s*['""]([^'""\r\n]+)['""]")
    if ($m.Success) { return $m.Groups[1].Value.Trim() }
    return $null
}

function Read-PendingJobId {
    param([string]$WsClean)
    $logFile = Join-Path $WsClean "tmp\handoff\progress.jsonl"
    if (-not (Test-Path -LiteralPath $logFile -PathType Leaf)) { return $null }
    try {
        $lines = [System.IO.File]::ReadAllLines($logFile, [System.Text.Encoding]::UTF8)
        for ($idx = $lines.Length - 1; $idx -ge 0; $idx--) {
            if (-not [string]::IsNullOrWhiteSpace($lines[$idx])) {
                $last = $lines[$idx] | ConvertFrom-Json
                if ($last -and $last.stage -eq "requested" -and $last.job) {
                    return [string]$last.job
                }
                break
            }
        }
    } catch {}
    return $null
}

function Invoke-ListThreads {
    param([string]$CodexPath, [string]$CwdFilter, [int]$MaxItems, [bool]$AsJson, [bool]$SkipPreview)

    $psi = [System.Diagnostics.ProcessStartInfo]::new()
    $psi.FileName = $CodexPath
    $psi.Arguments = "app-server --listen stdio://"
    $psi.UseShellExecute = $false
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8
    $psi.CreateNoWindow = $true

    $proc = [System.Diagnostics.Process]::Start($psi)
    $utf8In = $null
    $items = @()
    try {
        # Use explicit UTF-8 (no BOM) writer so non-ASCII / Chinese paths never get mangled by OEM/GBK codepages.
        $utf8In = [System.IO.StreamWriter]::new($proc.StandardInput.BaseStream, [System.Text.UTF8Encoding]::new($false))
        $utf8In.AutoFlush = $true

        $initReq = @{
            jsonrpc = "2.0"
            id      = 1
            method  = "initialize"
            params  = @{ clientInfo = @{ name = "codex-handoff"; version = "1.4.2" } }
        } | ConvertTo-Json -Depth 5 -Compress

        $initedNote = '{"jsonrpc":"2.0","method":"initialized"}'

        $listParams = [ordered]@{
            limit          = [Math]::Max(1, [Math]::Min(50, $MaxItems))
            archived       = $false
            sortKey        = "updated_at"
            sortDirection  = "desc"
            useStateDbOnly = $true
        }
        if (-not [string]::IsNullOrWhiteSpace($CwdFilter)) {
            $listParams["cwd"] = $CwdFilter
        }
        $listReq = @{
            jsonrpc = "2.0"
            id      = 2
            method  = "thread/list"
            params  = $listParams
        } | ConvertTo-Json -Depth 5 -Compress

        $utf8In.WriteLine($initReq)
        $r1 = Read-LineWithTimeout -Reader $proc.StandardOutput -TimeoutMs 8000
        if ($null -eq $r1) { throw "Timed out waiting for codex app-server initialize response." }

        $utf8In.WriteLine($initedNote)
        $utf8In.WriteLine($listReq)

        $deadline = [DateTime]::UtcNow.AddSeconds(10)
        $resp = $null
        while ([DateTime]::UtcNow -lt $deadline) {
            $remMs = [int][Math]::Max(500, ($deadline - [DateTime]::UtcNow).TotalMilliseconds)
            $line = Read-LineWithTimeout -Reader $proc.StandardOutput -TimeoutMs $remMs
            if ($null -eq $line) { break }
            $parsed = $null
            try { $parsed = $line | ConvertFrom-Json } catch { continue }
            if ($parsed -and ($parsed.PSObject.Properties.Name -contains "id") -and ($parsed.id -eq 2)) {
                $resp = $parsed
                break
            }
        }
        if ($null -eq $resp) { throw "Timed out waiting for codex app-server thread/list response." }
        if ($resp.error) { throw ("codex app-server error: " + ($resp.error | ConvertTo-Json -Compress)) }
        if (-not $resp.result -or ((-not ($resp.result.PSObject.Properties.Name -contains "data")) -and (-not ($resp.result.PSObject.Properties.Name -contains "threads")))) {
            throw "Unexpected codex app-server thread/list response: missing data/threads field."
        }

        $rawList = if ($resp.result.PSObject.Properties.Name -contains "data" -and $null -ne $resp.result.data) { @($resp.result.data) }
                   elseif ($resp.result.PSObject.Properties.Name -contains "threads" -and $null -ne $resp.result.threads) { @($resp.result.threads) }
                   else { @() }

        $idx = 0
        foreach ($t in $rawList) {
            $idx++
            $tid = [string]$t.id
            $shortId = if ($tid.Length -gt 8) { $tid.Substring($tid.Length - 8) } else { $tid }
            $rawTitle = ""
            if ($t.PSObject.Properties.Name -contains "name" -and -not [string]::IsNullOrWhiteSpace([string]$t.name)) {
                $rawTitle = [string]$t.name
            } elseif ($t.PSObject.Properties.Name -contains "title" -and -not [string]::IsNullOrWhiteSpace([string]$t.title)) {
                $rawTitle = [string]$t.title
            } elseif ((-not $SkipPreview) -and ($t.PSObject.Properties.Name -contains "preview") -and -not [string]::IsNullOrWhiteSpace([string]$t.preview)) {
                $rawTitle = [string]$t.preview
            }
            $cleanTitle = ($rawTitle -replace '[\r\n\t]+', ' ').Trim()
            if ($cleanTitle.Length -gt 40) { $cleanTitle = $cleanTitle.Substring(0, 40) + "..." }
            if ([string]::IsNullOrWhiteSpace($cleanTitle)) { $cleanTitle = "未命名对话 · $shortId" }

            $epoch = 0L
            if ($t.PSObject.Properties.Name -contains "updatedAt" -and $t.updatedAt) {
                $epoch = [long]$t.updatedAt
            } elseif ($t.PSObject.Properties.Name -contains "updated_at" -and $t.updated_at) {
                $epoch = [long]$t.updated_at
            }
            $isoAt = if ($epoch -gt 0) { [DateTimeOffset]::FromUnixTimeSeconds($epoch).ToLocalTime().ToString("yyyy-MM-dd HH:mm") } else { "" }
            $rel = Format-RelativeTime -EpochSeconds $epoch

            $items += [ordered]@{
                index         = $idx
                id            = $tid
                short_id      = "..." + $shortId
                title         = $cleanTitle
                cwd           = [string]$t.cwd
                updated_at    = $isoAt
                relative_time = $rel
            }
        }
    } finally {
        if ($utf8In) { try { $utf8In.Close() } catch {} }
        try { $proc.StandardInput.Close() } catch {}
        if (-not $proc.WaitForExit(2000)) { try { $proc.Kill() } catch {} }
    }

    if ($AsJson) {
        $out = [ordered]@{
            ok      = $true
            cwd     = if ($CwdFilter) { $CwdFilter } else { $null }
            count   = $items.Count
            threads = $items
        }
        Write-Output ($out | ConvertTo-Json -Depth 5)
    } else {
        $scopeLabel = if ($CwdFilter) { "工作区: $CwdFilter" } else { "全部工作区" }
        Write-Output ""
        Write-Output "Codex 候选对话（$scopeLabel，共 $($items.Count) 条）"
        Write-Output ""
        if ($items.Count -eq 0) {
            Write-Output "未找到匹配的未归档对话。可在 Codex 桌面端新建该目录的对话，或手动提供 UUID。"
        } else {
            foreach ($it in $items) {
                $timeStr = if ($it.relative_time) { "  ($($it.relative_time))" } else { "" }
                Write-Output ("  {0}. [{1}] {2}{3}" -f $it.index, $it.short_id, $it.title, $timeStr)
                Write-Output ("     UUID: {0}" -f $it.id)
            }
        }
    }
    exit 0
}

if ($WakeOnly) {
    if ([string]::IsNullOrWhiteSpace($Thread)) {
        throw "Parameter -Thread is required with -WakeOnly."
    }
    if ($Thread -notmatch '^[A-Za-z0-9-]+$') {
        throw "Refusing to open codex:// deep link for unexpected thread id format."
    }
    Start-Process "codex://threads/$Thread"
    Write-Output "Opened codex://threads/$Thread (no message queued)."
    exit 0
}

$codexExe = Resolve-CodexExe

if ($ResolveOnly) {
    Write-Output $codexExe
    exit 0
}

if ($ListThreads) {
    $cwdFilter = ""
    if ($PSBoundParameters.ContainsKey("Workspace") -and -not [string]::IsNullOrWhiteSpace($Workspace)) {
        $cwdFilter = [System.IO.Path]::GetFullPath($Workspace).TrimEnd('\', '/')
    }
    Invoke-ListThreads -CodexPath $codexExe -CwdFilter $cwdFilter -MaxItems $Limit -AsJson ([bool]$Json) -SkipPreview ([bool]$NoPreview)
}

if ([string]::IsNullOrWhiteSpace($Thread)) {
    throw "Parameter -Thread is required unless -ResolveOnly or -ListThreads is specified."
}

$wsClean = [System.IO.Path]::GetFullPath($Workspace).TrimEnd('\', '/')

if (-not $ForceThread) {
    $bound = Read-BoundThread -WsClean $wsClean
    if (-not [string]::IsNullOrWhiteSpace($bound) -and ($bound -ne $Thread)) {
        throw "Refusing to dispatch: -Thread '$Thread' does not match bound DEFAULT_THREAD '$bound' in $wsClean\tmp\handoff\task_log.py. Pass -ForceThread to override intentionally."
    }
}

if ([string]::IsNullOrWhiteSpace($Message)) {
    $taskFile = Join-Path $wsClean "tmp\current_task.md"
    if (-not (Test-Path -LiteralPath $taskFile -PathType Leaf)) {
        throw "Task brief not found: $taskFile (write tmp\current_task.md before queuing, or pass -Message explicitly)."
    }
    $pendingJob = Read-PendingJobId -WsClean $wsClean
    if ($pendingJob) {
        $Message = "请执行任务 $pendingJob（读取 $taskFile 并按其中 task_log.py 流程执行，完成后回报 done；如遇需求冲突或需人工决策请先回报 blocked）。如果当前任务书中的任务号不是 $pendingJob，或该任务已取消/完成，请立即停止不要执行。"
    } else {
        $Message = "请读取 $taskFile 并按其中指定的任务号与 task_log.py 流程执行，完成后回报 done（如遇需求冲突或需人工决策请先回报 blocked）。"
    }
}

$queueArgs = @("queue", "--thread", $Thread, "--message", $Message)
if (-not $NoResume) {
    $queueArgs += "--resume"
}
& $codexExe @queueArgs
$queueExit = $LASTEXITCODE
if ($queueExit -eq 0 -and $OpenThread) {
    if ($Thread -notmatch '^[A-Za-z0-9-]+$') {
        throw "Refusing to open codex:// deep link for unexpected thread id format."
    }
    try {
        Start-Process "codex://threads/$Thread"
    } catch {
        Write-Warning "Queued successfully, but failed to open codex://threads/$Thread : $_"
    }
}
exit $queueExit
