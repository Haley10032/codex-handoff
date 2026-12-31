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

    [switch]$ResolveOnly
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

if ([string]::IsNullOrWhiteSpace($Thread)) {
    throw "Parameter -Thread is required unless -ResolveOnly is specified."
}

if ([string]::IsNullOrWhiteSpace($Message)) {
    $wsClean = [System.IO.Path]::GetFullPath($Workspace).TrimEnd('\', '/')
    $taskFile = Join-Path $wsClean "tmp\current_task.md"
    if (-not (Test-Path -LiteralPath $taskFile -PathType Leaf)) {
        throw "Task brief not found: $taskFile (write tmp\current_task.md before queuing, or pass -Message explicitly)."
    }
    $Message = "请读取 $taskFile 并按其中指定的任务号与 task_log.py 流程执行，完成后回报 done。"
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
