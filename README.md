# `codex-handoff` — Antigravity × Codex Desktop Collaboration Skill

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](https://www.python.org/)
[![Platform: Windows | macOS | Linux](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey.svg)](#快速安装-1-分钟)

让 **Antigravity** 负责总体规划、拆单派发与独立验收，**Codex 桌面端** 负责实际写码与自测，同时你可以在 Codex 桌面端**全程实时围观**——不抢对话锁、自动适配 Codex 版本升级、默认后台静默唤醒不抢窗口焦点、等待阶段零 Token 消耗。

> **English TL;DR:** An [Antigravity](https://antigravity.google/) skill for supervising an open **Codex Desktop** conversation UUID using `codex queue --resume`, a workspace-local `tmp/handoff/` JSONL + Markdown journal, automatic Windows Codex CLI version discovery (`scripts/codex_queue.ps1`), and zero-token background `wait` wakeups (`--ack-timeout 45` with automatic `codex://threads/<UUID>` fallback). Install directly via `git clone` into `~/.gemini/config/skills/codex-handoff`.

---

## 工作流总览

```mermaid
flowchart TD
    A[Antigravity 规划并覆写 tmp/current_task.md] --> B[task_log.py 登记 requested]
    B --> C[codex_queue.ps1 执行 codex queue --resume]
    C --> D[后台运行 task_log.py wait --ack-timeout 45]
    D -->|45秒内未接单 exit 4| E[仅调用 -WakeOnly 拉起 codex://threads/UUID]
    E --> D
    D -->|Codex 写入 received → done exit 0| F[Antigravity 醒来独立审码 + 跑测试]
    F -->|通过| G[task_log.py 写入 accepted 并推进下一阶段]
    F -->|有缺陷| H[task_log.py 写入 changes 并派修复单]
```

---

## 核心特点

- **不抢对话锁**：使用 `codex queue --thread <UUID>` 投递消息，避开 Windows 下 `codex exec resume` 的 Active Writer 锁冲突（`code -32600`），Codex 桌面端保持打开即可自动接单。
- **三层防卡死 + 默认不抢焦点**：
  1. **静默后台唤醒（默认）**：`scripts/codex_queue.ps1` 默认带 `--resume`，优先通过本地 daemon 后台拉起目标线程，**不弹出窗口、不打断当前打字**；
  2. **45 秒接单兜底监测**：`task_log.py wait --ack-timeout 45` 若 45 秒内仍停在 `requested`，会以退出码 `4` 提前唤醒 Antigravity；
  3. **仅唤醒不重派**：Antigravity 收到退出码 `4` 后，自动执行 `codex_queue.ps1 -WakeOnly -Thread <UUID>`（仅打开 `codex://threads/<UUID>`，绝不重复投递消息）并继续等待。
- **自动适配 Codex 升级 + 免反复弹窗**：Windows 下内置 `scripts/codex_queue.ps1` 包装脚本，自动按语义版本号查找最新 `OpenAI.Codex` AppX 包（并支持 `WindowsApps` 目录与 `PATH` 回退），同时预检 `tmp\current_task.md` 存在后再投递。命令路径固定，首次点一次 **Always Allow** 后，即便 Codex Desktop 自动升级也无需重新授权。
- **零权限冲突**：交接目录 `<WORKSPACE>/tmp/handoff/` 位于当前项目工作区内，双方沙箱均可直接读写；使用操作系统级文件锁（Windows `msvcrt` / POSIX `fcntl`）保护追加日志并原子更新 `HANDOFF.md`。
- **零 Token 后台等待**：`task_log.py wait` 为纯 Python 标准库脚本（零第三方依赖），挂机等待期间完全不消耗模型额度，收到 `done` 后自动唤醒 Antigravity 独立验收。

---

## 快速安装（1 分钟）

### 前提条件
- 已安装 **Antigravity**；
- 已安装支持 `codex queue` 的 **Codex Desktop / CLI**；
- 本机有 Python 3.10+（Windows 也可直接复用 Codex 自带运行时 Python，无需安装任何第三方包）。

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

## 快速上手

1. 在 **Codex 桌面端** 打开对应项目的对话，获取该对话的 **Thread UUID**。
2. 在 **Antigravity 新对话** 中发送类似指令：

```text
请使用 codex-handoff 技能协作监督本项目：
- 项目编号：001
- Codex 对话 UUID：<填入你的对话 UUID>
- 目标：<描述你想推进的多阶段任务或验收要求>
```

3. 第一次执行派单脚本 `codex_queue.ps1` 时点一次 **Always Allow**；之后 Antigravity 会自动按 `写任务单 → 登记 requested → 队列派单 → 后台 wait 唤醒 → 独立审码与跑测试 → 写 accepted` 闭环推进。

### 包装脚本常用参数（Windows）

```powershell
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

## 状态机与退出码速查

- **合法状态流转**：`None → requested → received → running (可选) → done → accepted | changes`（活跃状态均可转 `failed` / `cancelled`）。
- **强约束**：同一项目内存在 `requested` / `received` / `running` 未结束任务时，自动拒绝新登记 `requested`；写入 `done` 时必须提供非空 `--checks`。
- **`task_log.py wait` 退出码**：

| 退出码 | 含义 | 推荐动作 |
|---|---|---|
| `0` | 任务已 `done` 或 `accepted` | 开始独立代码审查与测试验收 |
| `1` | 任务已 `failed` / `cancelled` / `changes` | 排查失败原因或派修复单 |
| `2` | 达到总超时 `--timeout` | 检查 Codex 进度，勿盲目重派 |
| `3` | 锁/权限/参数校验错误 | 先执行 `probe` 与 `status` 排查 |
| `4` | 超过 `--ack-timeout` 仍停在 `requested` | 执行 `-WakeOnly` 唤醒线程，切勿重复派单 |

---

## 目录结构与测试

```text
codex-handoff/
├── LICENSE                      # MIT 开源许可
├── README.md                    # 安装与使用说明
├── SKILL.md                     # Antigravity 自动加载的技能指令
├── scripts/
│   ├── codex_queue.ps1          # Windows 自动探测最新 codex.exe 并安全投递的包装脚本（UTF-8 BOM）
│   └── task_log_template.py     # 纯标准库项目交接日志脚本模板（初始化时复制到项目 tmp/handoff/）
└── tests/
    └── test_task_log.py         # task_log_template.py 完整单元测试
```

运行本地单元测试（无需任何第三方依赖）：

```bash
python -m unittest discover -s tests -v
```

> **提示**：初始化后每个业务项目会在 `<WORKSPACE>/tmp/handoff/` 下生成 `progress.jsonl`（追加式事实日志）与 `HANDOFF.md`（自动渲染的当前交接单）。请务必将 `tmp/` 加入业务项目的 `.gitignore`，不要提交进业务源码仓库。

---

## License

本项目采用 [MIT License](./LICENSE) 开源。
