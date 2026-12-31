[CmdletBinding()]
param(
    [Parameter(Mandatory = $false)]
    [ValidateSet("all", "codex", "workspace")]
    [string]$Scope = "all",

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

# Privilege boundary guard: -Scope codex MUST NOT execute workspace scripts or venv Python.
if ($Scope -eq "codex" -and -not [string]::IsNullOrWhiteSpace($Workspace)) {
    Add-Check -Id "scope_boundary" -Status "fail" -Message "安全边界限制：-Scope codex 禁止传入 -Workspace" -Detail "请在沙箱外仅运行 -Scope codex，在普通沙箱内单独运行 -Scope workspace -Workspace <目录>"
    $out = [ordered]@{
        ok                = $false
        scope             = $Scope
        status            = "failed"
        environment_ready = $false
        log_integrity     = $null
        can_dispatch      = $false
        summary           = [ordered]@{ passed = 0; warned = 0; failed = 1 }
        checks            = $checks
    }
    if ($Json) {
        Write-Output ($out | ConvertTo-Json -Depth 5)
    } else {
        Write-Output ""
        Write-Output "Codex Handoff · 环境诊断 ($Scope)"
        Write-Output ""
        Write-Output "✗ $($checks[0].message)  [$($checks[0].detail)]"
        Write-Output ""
        Write-Output "诊断未通过（通过 0 / 提示 0 / 失败 1）。"
    }
    exit 1
}

$runCodex = ($Scope -eq "all" -or $Scope -eq "codex")
$runWorkspace = ($Scope -eq "all" -or $Scope -eq "workspace")

$logIntegrity = $null
$probeAllowsDispatch = $false
$hasActiveJobs = $false
$workspaceChecked = $false
$workspaceInitialized = $true

# === CODEX HOST CHECKS (codex / all) ===
if ($runCodex) {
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
}

# Pure string validation: safe in any scope
if (-not [string]::IsNullOrWhiteSpace($Thread)) {
    if ($Thread -match '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$') {
        Add-Check -Id "thread_uuid" -Status "pass" -Message "Codex UUID 格式有效" -Detail $Thread
    } elseif ($Thread -match '^[A-Za-z0-9-]+$') {
        Add-Check -Id "thread_uuid" -Status "warn" -Message "Thread ID 非标准 UUID 格式" -Detail $Thread
    } else {
        Add-Check -Id "thread_uuid" -Status "fail" -Message "Thread ID 包含非法字符" -Detail $Thread
    }
}

# === WORKSPACE & SANDBOX CHECKS (workspace / all) ===
if ($runWorkspace) {
    $wsClean = $null
    if (-not [string]::IsNullOrWhiteSpace($Workspace)) {
        $wsClean = [System.IO.Path]::GetFullPath($Workspace).TrimEnd('\', '/')
    }

    # 4. Python 3.10+ runtime
    $pyInfo = Find-Python -WsRoot $wsClean
    if ($pyInfo) {
        Add-Check -Id "python_runtime" -Status "pass" -Message ("Python 版本符合要求 (v" + $pyInfo.version + ")") -Detail $pyInfo.path
    } else {
        Add-Check -Id "python_runtime" -Status "fail" -Message "未找到可用的 Python 3.10+ 运行时" -Detail "请安装 Python 3.10+ 或确认 Codex runtime 可访问"
    }

    # 5. Workspace handoff checks
    if ($wsClean) {
        $workspaceChecked = $true
        if (-not (Test-Path -LiteralPath $wsClean -PathType Container)) {
            $workspaceInitialized = $false
            Add-Check -Id "workspace" -Status "fail" -Message "工作区目录不存在" -Detail $wsClean
        } else {
            Add-Check -Id "workspace" -Status "pass" -Message "工作区目录存在" -Detail $wsClean
            $templatePath = Join-Path $PSScriptRoot "task_log_template.py"
            $wsTaskLog = Join-Path $wsClean "tmp\handoff\task_log.py"
            $tplScriptVer = Parse-PyConst -FilePath $templatePath -ConstName "SCRIPT_VERSION"
            $tplProtoVer = Parse-PyConst -FilePath $templatePath -ConstName "PROTOCOL_VERSION"

            if (-not (Test-Path -LiteralPath $wsTaskLog -PathType Leaf)) {
                $workspaceInitialized = $false
                Add-Check -Id "workspace_script" -Status "warn" -Message "工作区尚未初始化 tmp\handoff\task_log.py" -Detail "首次协作时按 SKILL.md Step 0 复制 task_log_template.py 即可"
            } else {
                $wsScriptVer = Parse-PyConst -FilePath $wsTaskLog -ConstName "SCRIPT_VERSION"
                $wsProtoVer = Parse-PyConst -FilePath $wsTaskLog -ConstName "PROTOCOL_VERSION"
                $wsProject = Parse-PyConst -FilePath $wsTaskLog -ConstName "LOCAL_PROJECT"
                $wsThread = Parse-PyConst -FilePath $wsTaskLog -ConstName "DEFAULT_THREAD"

                if (-not [string]::IsNullOrWhiteSpace($wsThread)) {
                    if ([string]::IsNullOrWhiteSpace($Thread)) {
                        if ($wsThread -match '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$') {
                            Add-Check -Id "bound_thread" -Status "pass" -Message "工作区已绑定 Codex UUID" -Detail $wsThread
                        } else {
                            Add-Check -Id "bound_thread" -Status "warn" -Message "工作区 DEFAULT_THREAD 非标准 UUID 格式" -Detail $wsThread
                        }
                    } elseif ($Thread -ne $wsThread) {
                        Add-Check -Id "bound_thread" -Status "fail" -Message "传入的 -Thread 与工作区已绑定的 DEFAULT_THREAD 不一致" -Detail ("传入: " + $Thread + " / 已绑定: " + $wsThread)
                    } else {
                        Add-Check -Id "bound_thread" -Status "pass" -Message "传入的 -Thread 与工作区绑定一致" -Detail $wsThread
                    }
                }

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

                    $hasOkField = ($probeObj -and ($probeObj.PSObject.Properties.Name -contains "ok"))
                    $probeOk = ($probeExit -eq 0 -and $probeObj -and ($probeObj.writable -eq $true) -and (-not $hasOkField -or $probeObj.ok -eq $true))

                    if ($probeOk) {
                        Add-Check -Id "handoff_writable" -Status "pass" -Message "交接目录可写" -Detail $probeObj.folder
                        if ($probeObj.PSObject.Properties.Name -contains "log_ok") {
                            if ($probeObj.log_ok -eq $true) {
                                $logIntegrity = $true
                                Add-Check -Id "log_integrity" -Status "pass" -Message ("日志完整性正常 (共 " + $probeObj.event_count + " 条事件)")
                            } else {
                                $logIntegrity = $false
                                $logErr = if ($probeObj.error) { $probeObj.error } else { "probe 返回 log_ok=false" }
                                Add-Check -Id "log_integrity" -Status "fail" -Message "日志完整性校验失败" -Detail $logErr
                            }
                        } else {
                            Add-Check -Id "log_integrity" -Status "warn" -Message "旧版脚本未返回日志完整性字段" -Detail "升级 task_log.py 到 v$tplScriptVer 后可自动校验"
                        }

                        $openJobsList = @()
                        if ($probeObj.PSObject.Properties.Name -contains "open_jobs") {
                            $openJobsList = @($probeObj.open_jobs | Where-Object { $_ -ne $null })
                        } else {
                            if ($probeObj.active_jobs) { $openJobsList += @($probeObj.active_jobs) }
                            if ($probeObj.PSObject.Properties.Name -contains "pending_review_jobs" -and $probeObj.pending_review_jobs) {
                                $openJobsList += @($probeObj.pending_review_jobs)
                            }
                        }
                        $probeHasCanDispatch = ($probeObj.PSObject.Properties.Name -contains "can_dispatch")
                        $probeAllowsDispatch = ($probeHasCanDispatch -and ($probeObj.can_dispatch -is [bool]) -and ($probeObj.can_dispatch -eq $true))
                        $probeBlocksDispatch = ($probeHasCanDispatch -and ($probeObj.can_dispatch -is [bool]) -and ($probeObj.can_dispatch -eq $false))

                        if ($openJobsList.Count -eq 0 -and -not $probeBlocksDispatch) {
                            $hasActiveJobs = $false
                            Add-Check -Id "active_jobs" -Status "pass" -Message "当前无未结束或待复核任务"
                        } else {
                            $hasActiveJobs = $true
                            $desc = ($openJobsList | ForEach-Object { "$($_.job)($($_.stage))" }) -join ", "
                            Add-Check -Id "active_jobs" -Status "warn" -Message ("当前存在 " + $openJobsList.Count + " 个未结束/待复核任务（暂不可派发新任务）") -Detail $desc
                        }
                    } else {
                        $logIntegrity = $false
                        $errCode = if ($probeObj -and $probeObj.error_code) { $probeObj.error_code } else { "PROBE_FAILED" }
                        $errMsg = if ($probeObj -and $probeObj.error) { $probeObj.error } else { $probeRaw }
                        Add-Check -Id "handoff_probe" -Status "fail" -Message ("交接自检失败 (" + $errCode + ")") -Detail $errMsg
                    }
                } elseif (-not $projToUse) {
                    $logIntegrity = $false
                    Add-Check -Id "project_id" -Status "fail" -Message "无法从 task_log.py 解析 LOCAL_PROJECT" -Detail "请传 -Project <编号> 或检查 task_log.py"
                }
            }
        }
    }
}

$passed = @($checks | Where-Object { $_.status -eq "pass" }).Count
$warned = @($checks | Where-Object { $_.status -eq "warn" }).Count
$failed = @($checks | Where-Object { $_.status -eq "fail" }).Count

$environmentReady = ($failed -eq 0)
if (-not $environmentReady -or ($logIntegrity -eq $false) -or $hasActiveJobs -or ($workspaceChecked -and -not $workspaceInitialized)) {
    $canDispatch = $false
} elseif ($workspaceChecked -and ($logIntegrity -eq $true) -and $probeAllowsDispatch) {
    $canDispatch = $true
} else {
    $canDispatch = $null
}

if ($Json) {
    $out = [ordered]@{
        ok                = $environmentReady
        scope             = $Scope
        status            = if ($environmentReady) { if ($warned -gt 0) { "ready_with_warnings" } else { "ready" } } else { "failed" }
        environment_ready = $environmentReady
        log_integrity     = $logIntegrity
        can_dispatch      = $canDispatch
        summary           = [ordered]@{
            passed = $passed
            warned = $warned
            failed = $failed
        }
        checks            = $checks
    }
    Write-Output ($out | ConvertTo-Json -Depth 5)
} else {
    Write-Output ""
    Write-Output ("Codex Handoff · 环境诊断 (scope: " + $Scope + ")")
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
    if ($environmentReady) {
        if ($null -eq $canDispatch) {
            Write-Output "环境正常，尚未完成工作区或日志完整性校验（通过 $passed / 提示 $warned / 失败 0；can_dispatch=null）"
        } elseif (-not $canDispatch) {
            Write-Output "环境正常，但当前不可派发新任务（通过 $passed / 提示 $warned / 失败 0；can_dispatch=false）"
        } elseif ($warned -gt 0) {
            Write-Output "准备就绪（通过 $passed / 提示 $warned / 失败 0；can_dispatch=true）"
        } else {
            Write-Output "准备就绪（全部 $passed 项通过；can_dispatch=true）"
        }
    } else {
        Write-Output "诊断未通过（通过 $passed / 提示 $warned / 失败 $failed），请先修复标记 ✗ 的项目。"
    }
}

if ($environmentReady) { exit 0 } else { exit 1 }
