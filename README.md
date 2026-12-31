# `codex-handoff` (Beta) — Antigravity × Codex Desktop Collaboration Skill

[中文](./README.md) · [English](./README.en.md) · [更新日志](./CHANGELOG.md)

[![Status: Beta](https://img.shields.io/badge/Status-Beta-orange.svg)](./CHANGELOG.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](https://www.python.org/)
[![Platform: Windows Verified | macOS & Linux CLI](https://img.shields.io/badge/Platform-Windows%20Verified%20%7C%20macOS%20%26%20Linux%20CLI-lightgrey.svg)](#快速安装-1-分钟)

> **防御龙说话看不懂？让哈基米帮你解释明白，哈基米还能帮你检查工作哦！**

- ✓ **直接复用已打开的 Codex 桌面对话** — 通过 `codex queue --resume` 投递，不抢 Active Writer 锁，全程实时围观
- ✓ **无需常驻 MCP 服务** — 纯 Python 标准库 + PowerShell，1 分钟 `git clone` 开箱即用
- ✓ **本地持久化任务历史** — 工作区内 `progress.jsonl` 事实日志 + 自动生成的 `HANDOFF.md` 交接单
- ✓ **独立验收与有界返工** — 交付与验收均须提供 `--checks` 证据，连续返工 2 次失败自动暂停汇报
- ✓ **跨会话一键恢复监督** — 新开对话一条 `resume` 同时找回最新进度与已绑定对话 UUID
- ✓ **后台等待零模型调用** — 本地挂机监测完成回执（带 `stat()` 文件指纹缓存），等待阶段不消耗额度

让 **Antigravity（哈基米）** 负责总体规划、拆单派发、把过程讲清楚并做独立验收，**Codex 桌面端** 负责实际写码与自测，同时你可以在 Codex 桌面端**全程实时围观**。

---

## 工作流总览

```mermaid
flowchart TD
    A[Antigravity 规划并覆写 tmp/current_task.md] --> B[task_log.py 登记 requested]
    B --> C[codex_queue.ps1 执行 codex queue --resume]
    C --> D[后台运行 task_log.py wait --ack-timeout 45]
    D -->|45秒内未接单 exit 4 / ACK_TIMEOUT| E[仅调用 -WakeOnly 拉起 codex://threads/UUID]
    E --> D
    D -->|Codex 写入 received → done exit 0| F[Antigravity 醒来独立审码 + 跑测试]
    F -->|通过| G[task_log.py 写入 accepted 并推进下一阶段]
    F -->|有缺陷| H[task_log.py 写入 changes 并派修复单]
```

---

## 核心特点

- **一句开箱绑定（`-ListThreads` + `DEFAULT_THREAD`）**：无需手查 UUID、工作区路径、Python 路径或项目编号——通过官方 `codex app-server` 的 `thread/list` 只读索引列出当前工作区下的 Codex 桌面对话供你点选确认（仅读标题/首句短摘要，不读完整历史；可加 `-NoPreview` 彻底关闭首句摘要），并把选定 UUID 记住在工作区 `task_log.py` 的 `DEFAULT_THREAD` 中（零额外配置文件，项目编号默认 `001`；派单时自动核对 `DEFAULT_THREAD` 防止误发到错误对话）。
- **不抢对话锁**：使用 `codex queue --thread <UUID>` 投递消息，避开 Windows 下 `codex exec resume` 的 Active Writer 锁冲突（`code -32600`），Codex 桌面端保持打开即可自动接单。
- **三层防卡死 + 默认不抢焦点**：
  1. **静默后台唤醒（默认）**：`scripts/codex_queue.ps1` 默认带 `--resume`，优先通过本地 daemon 后台拉起目标线程，**不弹出窗口、不打断当前打字**；
  2. **45 秒接单兜底监测**：`task_log.py wait --ack-timeout 45` 若 45 秒内仍停在 `requested`，会以退出码 `4`（`ACK_TIMEOUT`）提前唤醒 Antigravity；
  3. **仅唤醒不重派**：Antigravity 收到退出码 `4` 后，自动执行 `codex_queue.ps1 -WakeOnly -Thread <UUID>`（仅打开 `codex://threads/<UUID>`，绝不重复投递消息）并继续等待。
- **一键环境诊断（`doctor.ps1`）+ 版本漂移检测**：安装或升级 Skill 后，运行 `scripts/doctor.ps1` 即可一次性检查 Codex CLI、`codex queue --resume`、`codex://` 协议、Python 3.10+、UUID 格式、工作区 `task_log.py` 版本匹配（`SCRIPT_VERSION` / `PROTOCOL_VERSION`）、日志完整性与残留活跃任务。
- **无歧义退出码 + 结构化错误 JSON**：所有成功与异常均输出标准 JSON（含 `ok`、`error_code`、`retryable`、`script_version`、`protocol_version`），彻底区分项目不匹配、任务不存在、日志损坏、权限不足、接单超时与总超时。
- **自动适配 Codex 升级 + 免反复弹窗**：Windows 下 `scripts/codex_queue.ps1` 按语义版本号自动探测最新 `OpenAI.Codex` AppX 包（含 `WindowsApps` / `PATH` 回退），命令路径固定，首次点一次 **Always Allow** 后，即便 Codex Desktop 自动升级也无需重新授权。
- **一键恢复监督（`resume`）**：新开对话或上下文压缩重启后，执行 `task_log.py <PROJECT_ID> AUTO resume` 即可一次拿到最新任务号、`root_job`、状态、`next_action`、`can_dispatch`、返工统计（`rework_attempts` / `suggested_rework_job` / 连续 2 次返工失败自动返回 `pause_for_user`）以及分开记录的 `delivery_checks` / `review_checks`；登记任务时也支持可选 `--archive-task` 将本轮完整 `tmp/current_task.md` 归档到 `tmp/handoff/archive/<seq>-<JOB_ID>.md`。
- **项目内交接（减少跨工作区权限冲突）+ 零 Token 后台等待（`stat()` 指纹缓存）**：交接目录 `<WORKSPACE>/tmp/handoff/` 位于当前项目工作区内，纯 Python 标准库实现，挂机等待零模型额度消耗；`wait` 内置文件 `(size, mtime_ns, ino)` 指纹缓存，文件未变化时跳过重复读盘与 JSON 解析。

---

## 快速安装（1 分钟）

### 前提条件与平台支持
- 已安装 **Antigravity** 与支持 `codex queue` 的 **Codex Desktop / CLI**；
- 本机有 **Python 3.10+**（Windows 也可直接复用 Codex 自带运行时 Python，无需安装任何第三方包）；
- **平台说明**：`scripts/codex_queue.ps1`（自动版本探测、`-ListThreads`）与 `scripts/doctor.ps1` 已在 **Windows 10/11 + PowerShell 5.1** 实机验证；**macOS / Linux** 用户可直接按 `SKILL.md` 中的原生 `codex queue` 与 `python3 task_log.py` 命令使用。

### 方式一：直接 `git clone` 到全局 Skills 目录（推荐，所有项目生效）

**Windows (PowerShell)：**
```powershell
git clone https://github.com/Haley10032/codex-handoff.git "$env:USERPROFILE\.gemini\config\skills\codex-handoff"
```

**macOS / Linux：**
```bash
git clone https://github.com/Haley10032/codex-handoff.git ~/.gemini/config/skills/codex-handoff
```

### 方式二：单项目安装（仅当前项目生效）

将本仓库克隆或复制到 `<你的项目根目录>/.agents/skills/codex-handoff/`。

> 安装完成后，**新开一个 Antigravity 对话**即可自动发现 `codex-handoff` Skill。

---

## 一键环境自检（`doctor.ps1`）

安装完成后（或老项目升级 Skill 后），建议在 Windows PowerShell 运行一次环境诊断：

```powershell
# 个人终端一键全量检查（默认 -Scope all）
powershell -NoProfile -ExecutionPolicy Bypass -File "$env:USERPROFILE\.gemini\config\skills\codex-handoff\scripts\doctor.ps1" -Workspace "D:\my-project" -Thread <UUID>

# 权限隔离拆分检查（Agent / 沙箱协作推荐：避免在沙箱外执行工作区内脚本）
# 1) 仅检查 Codex CLI、codex queue --resume 与 codex:// 协议（禁止传 -Workspace）
powershell -NoProfile -ExecutionPolicy Bypass -File "$env:USERPROFILE\.gemini\config\skills\codex-handoff\scripts\doctor.ps1" -Scope codex
# 2) 在普通沙箱内检查 Python 3.10+、工作区脚本版本、目录可写、日志完整与活跃任务
powershell -NoProfile -ExecutionPolicy Bypass -File "$env:USERPROFILE\.gemini\config\skills\codex-handoff\scripts\doctor.ps1" -Scope workspace -Workspace "D:\my-project" -Thread <UUID>

# 机器可读 JSON 输出（顶层包含 environment_ready / log_integrity / can_dispatch）
... -Json
```

---

## 快速上手（一句话开箱）

> **重要前提：同一个项目工作区（沙箱目录）**
> **Antigravity 打开的项目文件夹** 与 **Codex 桌面端对话绑定的项目文件夹** 必须是**同一个目录**（即处于同一个工作区沙箱根目录下）。否则两边无法共同读写 `<WORKSPACE>/tmp/handoff/` 里的任务书与交接日志，会出现权限错误或接单失败。

1. 在 **Codex 桌面端** 打开对应项目的对话（保持打开，并确认其工作目录与 Antigravity 当前打开的文件夹一致）。
2. 在 **Antigravity 新对话** 中直接发送：

```text
帮我绑定 Codex，一起开发这个项目，目标是：<描述你的开发任务或验收要求>
```

3. Antigravity 会自动调用 `codex_queue.ps1 -ListThreads` 列出当前工作区下的 Codex 对话供你点选确认，并自动用默认项目编号 `001` 初始化并记录 `DEFAULT_THREAD`。
4. 首次执行派单脚本 `codex_queue.ps1` 时可按需点 **Always Allow**（也可选择每次手动确认）；以后换新对话直接说 **「继续昨天的开发工作」**，一条 `resume` 即可同时取回最新进度和已绑定的 Codex 对话 UUID。

### 跨天 / 新对话一键恢复监督

```powershell
# 一条命令获取当前项目最新状态、已绑定 thread_id 与推荐下一步动作（next_action）
python "<WORKSPACE>\tmp\handoff\task_log.py" 001 AUTO resume
```

示例返回：
```json
{
  "ok": true,
  "script_version": "1.4.2",
  "protocol_version": 1,
  "project": "001",
  "thread_id": "019a0000-0000-7000-8000-000000000001",
  "job": "PROJ-P1A",
  "root_job": "PROJ-P1A",
  "stage": "done",
  "next_action": "review",
  "failure_count": 0,
  "rework_attempts": 0,
  "max_rework_attempts": 2,
  "auto_rework_allowed": true,
  "can_dispatch": false,
  "auto_dispatch_allowed": false,
  "summary": "完成核心模块重构",
  "delivery_checks": "12 passed",
  "review_checks": ""
}
```

### 包装脚本常用参数（Windows）

```powershell
# 列出当前工作区下可选的 Codex 桌面对话（走官方 codex app-server 只读索引，不抢锁）
powershell -NoProfile -ExecutionPolicy Bypass -File "$env:USERPROFILE\.gemini\config\skills\codex-handoff\scripts\codex_queue.ps1" -ListThreads -Workspace "D:\my-project"

# 仅验证自动探测到的最新 codex.exe 路径（不派单）
powershell -NoProfile -ExecutionPolicy Bypass -File "$env:USERPROFILE\.gemini\config\skills\codex-handoff\scripts\codex_queue.ps1" -ResolveOnly

# 默认派单（自动加 --resume 后台静默唤醒，不抢焦点）
powershell -NoProfile -ExecutionPolicy Bypass -File "$env:USERPROFILE\.gemini\config\skills\codex-handoff\scripts\codex_queue.ps1" -Thread <UUID> -Workspace "<WORKSPACE>"

# 仅拉起对应 Codex 桌面端会话（不入队新消息，用于 ack 超时兜底）
powershell -NoProfile -ExecutionPolicy Bypass -File "$env:USERPROFILE\.gemini\config\skills\codex-handoff\scripts\codex_queue.ps1" -WakeOnly -Thread <UUID>

# 可选：跳过 --resume / 或派单后立即切到 Codex 桌面端窗口
... -NoResume
... -OpenThread
```

---

## 状态机、退出码与结构化错误码

- **合法状态流转**：`None → requested → received → running (可选) ⇄ blocked (可选) → done → accepted | changes | cancelled`（活跃状态均可转 `failed` / `cancelled`；`done → cancelled` 作为用户显式跳过验收的出口）。
- **强约束**：同一项目内存在活跃或待复核任务（`requested` / `received` / `running` / `blocked` / `done`）时，`probe`、`doctor`、`resume` 与 `requested` 统一判定 `can_dispatch: false` 并拒绝新登记（`ACTIVE_JOB_EXISTS`）；写入 `done` 与 `accepted` 均须提供非空 `--checks`（否则报 `MISSING_CHECKS`）；加载 `progress.jsonl` 时会全量校验必填字段类型、任务起始与状态机流转合法性及 `done` 校验字段，异常统一返回 `LOG_CORRUPTED`（退出码 `3`）；`HANDOFF.md` 同时保留 `requested` 阶段的原始需求与原始验收标准（`--checks`）。
- **结构化错误示例**：

```json
{
  "ok": false,
  "script_version": "1.4.2",
  "protocol_version": 1,
  "error_code": "PROJECT_MISMATCH",
  "error": "独立脚本已绑定项目 001，收到 002",
  "retryable": false,
  "expected": "001",
  "actual": "002"
}
```

- **退出码与状态恢复对照表**：

| 退出码 | `stage` / `error_code` | 含义 | 推荐动作 |
|---|---|---|---|
| `0` | `stage: done`（`ok: true`） | 任务已交付 | 开始独立代码审查与测试验收，完成后写 `accepted` 或 `changes` |
| `0` | `stage: accepted`（`ok: true`） | 任务已验收（重启/压缩恢复场景） | 直接读取已有验收结论并推进下一阶段，**切勿重复验收或重写 `accepted`** |
| `1` | `CHANGES_REQUESTED` (`changes`) | 之前已退回修改 | 先检查是否已建立返工单（如 `-FIX1`），再决定是否派新单 |
| `1` | `TASK_CANCELLED` (`cancelled`) | 任务已取消 | 保持停止，除非用户明确要求重启 |
| `1` | `TASK_FAILED` (`failed`) | 任务执行失败 | 汇报失败原因与日志，确认下一步 |
| `2` | `WAIT_TIMEOUT` | 仅表示已接单后达到 `--timeout` 总超时 | 检查 Codex 进度，勿盲目重派 |
| `3` | `PROJECT_MISMATCH` / `JOB_NOT_FOUND` / `LOG_CORRUPTED` / `PERMISSION_DENIED` / `INVALID_ARGUMENT` / `INVALID_TRANSITION` / `ACTIVE_JOB_EXISTS` / `MISSING_CHECKS` | 参数错误、项目不匹配、等待不存在任务、日志字段/状态流转损坏、权限不足或状态机冲突 | 按 `error_code` 精确排查，绝不与超时混淆 |
| `4` | `ACK_TIMEOUT` | 仅表示仍停在 `requested` 且超过 `--ack-timeout` | 执行 `-WakeOnly` 唤醒线程，切勿重复派单 |
| `5` | `TASK_BLOCKED` (`blocked`) | Codex 遇到冲突或需人工决策而主动暂停 | 立即把阻塞问题转告用户，解阻后继续 `wait`（无需重开任务） |

---

## 目录结构与测试

```text
codex-handoff/
├── CHANGELOG.md                 # 版本更新日志
├── LICENSE                      # MIT 开源许可
├── README.md                    # 中文安装、诊断与使用说明
├── README.en.md                 # English documentation
├── SKILL.md                     # Antigravity 自动加载的技能指令
├── scripts/
│   ├── codex_queue.ps1          # Windows 自动探测最新 codex.exe、列出候选对话与安全投递脚本（UTF-8 BOM）
│   ├── doctor.ps1               # Windows 一键/分域环境与工作区版本自检脚本（UTF-8 BOM）
│   └── task_log_template.py     # 纯标准库项目交接日志脚本模板（v1.4.2, protocol v1）
└── tests/
    └── test_task_log.py         # task_log_template.py 完整回归单元测试
```

运行本地单元测试（无需任何第三方依赖）：

```bash
python -m unittest discover -s tests -v
```

> **提示**：初始化后每个业务项目会在 `<WORKSPACE>/tmp/handoff/` 下生成 `progress.jsonl`（追加式事实日志）与 `HANDOFF.md`（自动渲染的当前交接单）。请务必将 `tmp/` 加入业务项目的 `.gitignore`，不要提交进业务源码仓库。

---

## License

本项目采用 [MIT License](./LICENSE) 开源。
