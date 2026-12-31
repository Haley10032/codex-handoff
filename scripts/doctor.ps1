[CmdletBinding()]
param(
    [Parameter(Mandatory = $false)]
    [string]$Workspace,

    [Parameter(Mandatory = $false)]
    [string]$Thread,

    [Parameter(Mandatory = $false)]
    [string]$Project,

    [switch]$Json
)

$ErrorActionPreference = "Stop"
try { [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false) } catch {}

$checks = [System.Collections.Generic.List[object]]::new()

function Add-Check {
    param(
        [string]$Id,
        [ValidateSet("pass", "warn", "fail")]
        [string]$Status,
        [string]$Message,
        [string]$Detail = ""
    )
    $checks.Add([ordered]@{
        id      = $Id
        status  = $Status
        message = $Message
        detail  = $Detail
    })
}

function Parse-PyConst {
    param([string]$FilePath, [string]$ConstName)
    if (-not (Test-Path -LiteralPath $FilePath -PathType Leaf)) { return $null }
    $content = [System.IO.File]::ReadAllText($FilePath, [System.Text.Encoding]::UTF8)
    $m = [regex]::Match($content, "(?m)^$ConstName\s*=\s*['""]?([^'""#\r\n]+)['""]?")
    if ($m.Success) { return $m.Groups[1].Value.Trim() }
    return $null
}

function Find-Python {
    param([string]$WsRoot)
    $candidates = [System.Collections.Generic.List[string]]::new()

    if ($WsRoot) {
        $venvPy = Join-Path $WsRoot ".venv\Scripts\python.exe"
        if (Test-Path -LiteralPath $venvPy -PathType Leaf) { $candidates.Add($venvPy) }
    }

    try {
        $rtPys = Get-ChildItem "C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.*\dependencies\python\python.exe" -ErrorAction SilentlyContinue |
            Sort-Object FullName -Descending
        foreach ($item in $rtPys) { $candidates.Add($item.FullName) }
    } catch {}

    $cachePy = Join-Path $env:USERPROFILE ".cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
    if (Test-Path -LiteralPath $cachePy -PathType Leaf) { $candidates.Add($cachePy) }

    foreach ($cmdName in @("python.exe", "python")) {
        $cmd = Get-Command $cmdName -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($cmd -and $cmd.Source -and ($cmd.Source -notlike "*\Microsoft\WindowsApps\python.exe")) {
            if (-not $candidates.Contains($cmd.Source)) { $candidates.Add($cmd.Source) }
        }
    }

    foreach ($py in $candidates) {
        $prevEap = $ErrorActionPreference
        try {
            $ErrorActionPreference = "Continue"
            $verOut = (& $py -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}')" 2>$null)
            if ($LASTEXITCODE -eq 0 -and $verOut) {
                $verText = ($verOut | Select-Object -First 1).ToString().Trim()
                $parts = $verText.Split('.')
                if ($parts.Length -ge 2 -and ([int]$parts[0] -gt 3 -or ([int]$parts[0] -eq 3 -and [int]$parts[1] -ge 10))) {
                    return @{ path = $py; version = $verText }
                }
            }
        } catch {} finally {
            $ErrorActionPreference = $prevEap
        }
    }
    return $null
}

# 1. Codex CLI discovery
$codexExe = $null
$queueScript = Join-Path $PSScriptRoot "codex_queue.ps1"
if (-not (Test-Path -LiteralPath $queueScript -PathType Leaf)) {
    Add-Check -Id "codex_cli" -Status "fail" -Message "缺少 scripts/codex_queue.ps1" -Detail $queueScript
} else {
    try {
        $resolved = (& $queueScript -ResolveOnly 2>&1)
        if ($LASTEXITCODE -eq 0 -and $resolved) {
            $codexExe = ($resolved | Select-Object -Last 1).ToString().Trim()
            Add-Check -Id "codex_cli" -Status "pass" -Message "Codex CLI 已找到" -Detail $codexExe
        } else {
            Add-Check -Id "codex_cli" -Status "fail" -Message "未找到 Codex CLI" -Detail (($resolved -join " ").Trim())
        }
    } catch {
        Add-Check -Id "codex_cli" -Status "fail" -Message "未找到 Codex CLI" -Detail $_.Exception.Message
    }
}

# 2. codex queue & --resume support
if ($codexExe) {
    $prevEap = $ErrorActionPreference
    try {
        $ErrorActionPreference = "Continue"
        $helpOut = (& $codexExe queue --help 2>&1 | Out-String)
        $helpExit = $LASTEXITCODE
        if ($helpExit -eq 0) {
            if ($helpOut -match "--resume") {
                Add-Check -Id "codex_queue" -Status "pass" -Message "支持 codex queue 与 --resume 静默唤醒"
            } else {
                Add-Check -Id "codex_queue" -Status "warn" -Message "支持 codex queue，但未检测到 --resume 参数" -Detail "派单时请传 -NoResume 或升级 Codex"
            }
        } else {
            Add-Check -Id "codex_queue" -Status "fail" -Message "当前 Codex CLI 不支持 codex queue" -Detail "请升级 Codex Desktop / CLI"
        }
    } catch {
        Add-Check -Id "codex_queue" -Status "fail" -Message "检查 codex queue 失败" -Detail $_.Exception.Message
    } finally {
        $ErrorActionPreference = $prevEap
    }
}

# 3. codex:// deep-link protocol
$hasProtocol = (Test-Path "Registry::HKEY_CURRENT_USER\Software\Classes\codex") -or (Test-Path "Registry::HKEY_CLASSES_ROOT\codex")
if ($hasProtocol) {
    Add-Check -Id "codex_protocol" -Status "pass" -Message "codex:// 桌面端唤醒协议已注册"
} else {
    Add-Check -Id "codex_protocol" -Status "warn" -Message "未检测到 codex:// 协议注册" -Detail "静默 --resume 仍可用，但 -WakeOnly 兜底无法拉起窗口"
}

# 4. Python 3.10+ runtime
$wsClean = $null
if (-not [string]::IsNullOrWhiteSpace($Workspace)) {
    $wsClean = [System.IO.Path]::GetFullPath($Workspace).TrimEnd('\', '/')
}
$pyInfo = Find-Python -WsRoot $wsClean
if ($pyInfo) {
    Add-Check -Id "python_runtime" -Status "pass" -Message ("Python 版本符合要求 (v" + $pyInfo.version + ")") -Detail $pyInfo.path
} else {
    Add-Check -Id "python_runtime" -Status "fail" -Message "未找到可用的 Python 3.10+ 运行时" -Detail "请安装 Python 3.10+ 或确认 Codex runtime 可访问"
}

# 5. Optional Thread UUID format check
if (-not [string]::IsNullOrWhiteSpace($Thread)) {
    if ($Thread -match '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$') {
        Add-Check -Id "thread_uuid" -Status "pass" -Message "Codex UUID 格式有效" -Detail $Thread
    } elseif ($Thread -match '^[A-Za-z0-9-]+$') {
        Add-Check -Id "thread_uuid" -Status "warn" -Message "Thread ID 非标准 UUID 格式" -Detail $Thread
    } else {
        Add-Check -Id "thread_uuid" -Status "fail" -Message "Thread ID 包含非法字符" -Detail $Thread
    }
}

# 6. Optional Workspace checks
if ($wsClean) {
    if (-not (Test-Path -LiteralPath $wsClean -PathType Container)) {
        Add-Check -Id "workspace" -Status "fail" -Message "工作区目录不存在" -Detail $wsClean
    } else {
        Add-Check -Id "workspace" -Status "pass" -Message "工作区目录存在" -Detail $wsClean
        $templatePath = Join-Path $PSScriptRoot "task_log_template.py"
        $wsTaskLog = Join-Path $wsClean "tmp\handoff\task_log.py"
        $tplScriptVer = Parse-PyConst -FilePath $templatePath -ConstName "SCRIPT_VERSION"
        $tplProtoVer = Parse-PyConst -FilePath $templatePath -ConstName "PROTOCOL_VERSION"

        if (-not (Test-Path -LiteralPath $wsTaskLog -PathType Leaf)) {
            Add-Check -Id "workspace_script" -Status "warn" -Message "工作区尚未初始化 tmp\handoff\task_log.py" -Detail "首次协作时按 SKILL.md Step 0 复制 task_log_template.py 即可"
        } else {
            $wsScriptVer = Parse-PyConst -FilePath $wsTaskLog -ConstName "SCRIPT_VERSION"
            $wsProtoVer = Parse-PyConst -FilePath $wsTaskLog -ConstName "PROTOCOL_VERSION"
            $wsProject = Parse-PyConst -FilePath $wsTaskLog -ConstName "LOCAL_PROJECT"

            if ($wsScriptVer -eq $tplScriptVer -and $wsProtoVer -eq $tplProtoVer) {
                Add-Check -Id "script_version" -Status "pass" -Message ("工作区脚本版本匹配 (v" + $wsScriptVer + ", protocol v" + $wsProtoVer + ")")
            } else {
                $curVerText = if ($wsScriptVer) { "v$wsScriptVer (protocol v$wsProtoVer)" } else { "旧版 (无版本标记)" }
                Add-Check -Id "script_version" -Status "warn" -Message "工作区 task_log.py 版本与模板不一致" -Detail ("工作区: " + $curVerText + " / 模板: v" + $tplScriptVer + " (protocol v" + $tplProtoVer + ")；建议覆盖更新并保留 LOCAL_PROJECT = '" + $wsProject + "'")
            }

            $projToUse = if (-not [string]::IsNullOrWhiteSpace($Project)) { $Project } else { $wsProject }
            if ($pyInfo -and $projToUse) {
                $prevEap = $ErrorActionPreference
                try {
                    $ErrorActionPreference = "Continue"
                    $probeRaw = (& $pyInfo.path -B $wsTaskLog $projToUse DOCTOR probe 2>&1 | Out-String).Trim()
                    $probeExit = $LASTEXITCODE
                } finally {
                    $ErrorActionPreference = $prevEap
                }
                $probeObj = $null
                try { $probeObj = $probeRaw | ConvertFrom-Json } catch {}

                if ($probeExit -eq 0 -and $probeObj -and $probeObj.writable) {
                    Add-Check -Id "handoff_writable" -Status "pass" -Message "交接目录可写" -Detail $probeObj.folder
                    if ($probeObj.PSObject.Properties.Name -contains "log_ok") {
                        Add-Check -Id "log_integrity" -Status "pass" -Message ("日志完整性正常 (共 " + $probeObj.event_count + " 条事件)")
                        $activeCount = if ($probeObj.active_jobs) { @($probeObj.active_jobs).Count } else { 0 }
                        if ($activeCount -eq 0) {
                            Add-Check -Id "active_jobs" -Status "pass" -Message "当前无未结束任务"
                        } else {
                            $desc = (@($probeObj.active_jobs) | ForEach-Object { "$($_.job)($($_.stage))" }) -join ", "
                            Add-Check -Id "active_jobs" -Status "warn" -Message ("当前存在 " + $activeCount + " 个未结束任务") -Detail $desc
                        }
                    } else {
                        Add-Check -Id "log_integrity" -Status "warn" -Message "旧版脚本未返回日志完整性字段" -Detail "升级 task_log.py 到 v$tplScriptVer 后可自动校验"
                    }
                } else {
                    $errCode = if ($probeObj -and $probeObj.error_code) { $probeObj.error_code } else { "PROBE_FAILED" }
                    $errMsg = if ($probeObj -and $probeObj.error) { $probeObj.error } else { $probeRaw }
                    Add-Check -Id "handoff_probe" -Status "fail" -Message ("交接自检失败 (" + $errCode + ")") -Detail $errMsg
                }
            } elseif (-not $projToUse) {
                Add-Check -Id "project_id" -Status "fail" -Message "无法从 task_log.py 解析 LOCAL_PROJECT" -Detail "请传 -Project <编号> 或检查 task_log.py"
            }
        }
    }
}

$passed = @($checks | Where-Object { $_.status -eq "pass" }).Count
$warned = @($checks | Where-Object { $_.status -eq "warn" }).Count
$failed = @($checks | Where-Object { $_.status -eq "fail" }).Count
$overallOk = ($failed -eq 0)

if ($Json) {
    $out = [ordered]@{
        ok      = $overallOk
        status  = if ($overallOk) { if ($warned -gt 0) { "ready_with_warnings" } else { "ready" } } else { "failed" }
        summary = [ordered]@{
            passed = $passed
            warned = $warned
            failed = $failed
        }
        checks  = $checks
    }
    Write-Output ($out | ConvertTo-Json -Depth 5)
} else {
    Write-Output ""
    Write-Output "Codex Handoff · 环境诊断"
    Write-Output ""
    foreach ($c in $checks) {
        $icon = switch ($c.status) {
            "pass" { "✓" }
            "warn" { "!" }
            "fail" { "✗" }
        }
        $line = "$icon $($c.message)"
        if ($c.detail) { $line += "  [$($c.detail)]" }
        Write-Output $line
    }
    Write-Output ""
    if ($overallOk) {
        if ($warned -gt 0) {
            Write-Output "准备就绪（通过 $passed / 提示 $warned / 失败 0）"
        } else {
            Write-Output "准备就绪（全部 $passed 项通过）"
        }
    } else {
        Write-Output "诊断未通过（通过 $passed / 提示 $warned / 失败 $failed），请先修复标记 ✗ 的项目。"
    }
}

if ($overallOk) { exit 0 } else { exit 1 }
