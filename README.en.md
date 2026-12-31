# `codex-handoff` (Beta) — Antigravity × Codex Desktop Collaboration Skill

[English](./README.en.md) · [中文](./README.md) · [Changelog](./CHANGELOG.md)

[![Status: Beta](https://img.shields.io/badge/Status-Beta-orange.svg)](./CHANGELOG.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](https://www.python.org/)
[![Platform: Windows Verified | macOS & Linux CLI](https://img.shields.io/badge/Platform-Windows%20Verified%20%7C%20macOS%20%26%20Linux%20CLI-lightgrey.svg)](#quick-install-1-minute)

> **Can't make sense of what Codex is saying? Let Antigravity explain it clearly — and independently double-check all of Codex's work for you!**

- ✓ **Reuse existing Codex Desktop conversations** — dispatch via `codex queue --resume` with zero Active Writer lock conflicts
- ✓ **No persistent MCP server required** — pure stdlib Python + PowerShell, 1-minute `git clone` install
- ✓ **Local, persistent task history** — workspace-local `progress.jsonl` + auto-rendered `HANDOFF.md`
- ✓ **Independent verification and bounded rework** — both `done` and `accepted` require `--checks`, with automatic pause after 2 rework attempts
- ✓ **Resume supervision across sessions** — one-command `resume` restores project state and bound `thread_id`
- ✓ **No model calls while the local waiter is idle** — zero-token background `wait` with `stat()` change caching

Let **Antigravity** handle planning, task specs, plain-language explanations, and independent code/test verification while **Codex Desktop** edits code and runs self-tests — all while you **watch Codex work live in Codex Desktop**.

---

## Workflow Overview

```mermaid
flowchart TD
    A[Antigravity plans & writes tmp/current_task.md] --> B[task_log.py records requested]
    B --> C[codex_queue.ps1 runs codex queue --resume]
    C --> D[Background task_log.py wait --ack-timeout 45]
    D -->|No ack in 45s: exit 4 / ACK_TIMEOUT| E[Run -WakeOnly to open codex://threads/UUID]
    E --> D
    D -->|Codex logs received → done: exit 0| F[Antigravity wakes up, reviews code & runs tests]
    F -->|Pass| G[task_log.py records accepted --checks & advances]
    F -->|Needs fixes| H[task_log.py records changes & dispatches -FIX1]
```

---

## Core Features

- **One-Sentence Setup (`-ListThreads` + `DEFAULT_THREAD`)**: No need to manually dig up a Thread UUID, workspace path, Python path, or project ID. `codex_queue.ps1 -ListThreads` queries the official `codex app-server` `thread/list` index (`useStateDbOnly: true` — reads thread titles and short first-message snippets, never full history; pass `-NoPreview` to omit previews), lets you pick your thread interactively, and saves it to `DEFAULT_THREAD` inside your workspace's `task_log.py` (zero extra config files, defaults to project `001`; dispatch verifies `-Thread` matches `DEFAULT_THREAD` unless `-ForceThread` is passed).
- **No Conversation Lock Conflicts**: Enqueues tasks via `codex queue --thread <UUID>` instead of `codex exec resume`, avoiding the Windows Active Writer lock conflict (`code -32600`) so you can keep Codex Desktop open the whole time.
- **3-Layer Wakeup Without Stealing Focus**:
  1. **Silent daemon resume (default)**: `scripts/codex_queue.ps1` passes `--resume` by default so the local daemon wakes the thread in the background without popping windows or stealing keyboard focus.
  2. **45s ack watchdog**: `task_log.py wait --ack-timeout 45` returns exit code `4` (`ACK_TIMEOUT`) if the job stays in `requested` past 45 seconds.
  3. **Wake without re-queuing**: On exit `4`, Antigravity runs `codex_queue.ps1 -WakeOnly -Thread <UUID>` (opens `codex://threads/<UUID>` without queuing a duplicate message) and resumes waiting.
- **Privilege-Isolated Diagnostics (`doctor.ps1`)**: Check Codex CLI discovery, `codex queue --resume`, `codex://` protocol registration, Python 3.10+, bound `DEFAULT_THREAD` UUID, workspace script version drift, log integrity, and open/unreviewed tasks. Supports `-Scope codex` (outside sandbox, strictly refuses `-Workspace`) and `-Scope workspace` (inside standard sandbox).
- **Unambiguous Exit Codes & Strict Log Validation**: Every success and error outputs structured JSON (`ok`, `error_code`, `retryable`, `script_version`, `protocol_version`). `done` and `accepted` both require non-empty `--checks`; `resume` reports `delivery_checks`, `review_checks`, `failure_count`, `rework_attempts` (auto-pauses after 2 failed rework attempts via `pause_for_user`), `can_dispatch`, and `auto_dispatch_allowed`.
- **Zero-Token Background Wait with `stat()` Cache**: Pure Python stdlib (`task_log_template.py`, zero third-party packages). `wait` caches `(st_size, st_mtime_ns, st_ino)` so unchanged logs skip disk reads and JSON re-parsing completely.
- **Optional Task Brief Archiving (`--archive-task`)**: Opt-in flag on `requested` copies `tmp/current_task.md` to `tmp/handoff/archive/<seq>-<JOB_ID>.md` using exclusive file creation (safe on case-insensitive Windows filesystems, auto-rolled back if log append fails).

---

## Quick Install (1 Minute)

### Prerequisites & Platform Support
- **Antigravity** and **Codex Desktop / CLI** with `codex queue` support;
- **Python 3.10+** (on Windows, can automatically reuse Codex's bundled runtime Python — zero third-party packages required);
- **Platform notes**: `scripts/codex_queue.ps1` (auto version discovery, `-ListThreads`) and `scripts/doctor.ps1` are verified on **Windows 10/11 + PowerShell 5.1**. **macOS / Linux** users run the direct `codex queue` and `python3 task_log.py` commands documented in `SKILL.md`.

### Option 1: Global Install via `git clone` (Recommended — Works in All Projects)

**Windows (PowerShell):**
```powershell
git clone https://github.com/Haley10032/codex-handoff.git "$env:USERPROFILE\.gemini\config\skills\codex-handoff"
```

**macOS / Linux:**
```bash
git clone https://github.com/Haley10032/codex-handoff.git ~/.gemini/config/skills/codex-handoff
```

### Option 2: Project-Local Install

Clone or copy this repository into `<YOUR_PROJECT_ROOT>/.agents/skills/codex-handoff/`.

> After installation, **open a new Antigravity chat** and it will automatically discover the `codex-handoff` skill.

---

## Quick Start (One Sentence)

> **Important: Same Project Workspace (Sandbox Root)**
> Make sure your **Antigravity workspace** and your **Codex Desktop conversation** are both opened in the **exact same project directory** (same sandbox root). Otherwise, one agent's sandbox will not have write access to `<WORKSPACE>/tmp/handoff/`, causing permission errors or failed handoffs.

1. Open your project's conversation in **Codex Desktop** (leave it open, pointed at the same folder as your Antigravity workspace).
2. In a **new Antigravity chat**, simply say:

```text
Bind Codex for this project and supervise our work together. Goal: <describe your feature or review criteria>
```

3. Antigravity runs `codex_queue.ps1 -ListThreads` to list candidate threads in your current workspace, asks you to pick and confirm one, initializes `tmp/handoff/task_log.py` with project `001` and `DEFAULT_THREAD`, and starts supervising.
4. Optionally click **Always Allow** on the first `codex_queue.ps1` dispatch (or approve each dispatch individually if you prefer). On future days or new chats, just say **"Resume yesterday's work"** — a single `resume` command recovers both the latest milestone state and your bound `thread_id`.

### Useful Commands (Windows PowerShell)

```powershell
# List unarchived Codex Desktop threads for a workspace (official codex app-server read-only index)
powershell -NoProfile -ExecutionPolicy Bypass -File "$env:USERPROFILE\.gemini\config\skills\codex-handoff\scripts\codex_queue.ps1" -ListThreads -Workspace "D:\my-project"

# Verify resolved Codex CLI path (no dispatch)
powershell -NoProfile -ExecutionPolicy Bypass -File "$env:USERPROFILE\.gemini\config\skills\codex-handoff\scripts\codex_queue.ps1" -ResolveOnly

# Full environment & workspace diagnostics (human terminal)
powershell -NoProfile -ExecutionPolicy Bypass -File "$env:USERPROFILE\.gemini\config\skills\codex-handoff\scripts\doctor.ps1" -Workspace "D:\my-project"

# Privilege-isolated diagnostics (recommended for sandboxed agents)
powershell -NoProfile -ExecutionPolicy Bypass -File "$env:USERPROFILE\.gemini\config\skills\codex-handoff\scripts\doctor.ps1" -Scope codex
powershell -NoProfile -ExecutionPolicy Bypass -File "$env:USERPROFILE\.gemini\config\skills\codex-handoff\scripts\doctor.ps1" -Scope workspace -Workspace "D:\my-project"

# One-command resume snapshot (returns job, stage, next_action, thread_id, checks)
python "D:\my-project\tmp\handoff\task_log.py" 001 AUTO resume
```

---

## State Machine & Exit Codes

- **Valid transitions**: `None → requested → received → running (optional) ⇄ blocked (optional) → done → accepted | changes | cancelled` (active states may also transition to `failed` / `cancelled`; `done → cancelled` lets the user explicitly skip review).
- **Exit codes & recovery**:

| Exit Code | `stage` / `error_code` | Meaning | Recommended Action |
|---|---|---|---|
| `0` | `stage: done` (`ok: true`) | Delivered by Codex | Start independent code review & tests, then record `accepted` or `changes` |
| `0` | `stage: accepted` (`ok: true`) | Already accepted (recovery) | Do **not** re-verify or re-write `accepted`; proceed to next approved milestone |
| `1` | `CHANGES_REQUESTED` / `TASK_CANCELLED` / `TASK_FAILED` | Terminal non-success state | Handle rework (`suggested_rework_job` / `pause_for_user`), stay stopped, or report failure |
| `2` | `WAIT_TIMEOUT` | Overall `--timeout` exceeded after ack | Inspect Codex progress before deciding whether to keep waiting |
| `3` | `PROJECT_MISMATCH` / `JOB_NOT_FOUND` / `LOG_CORRUPTED` / `PERMISSION_DENIED` / `INVALID_ARGUMENT` / `INVALID_TRANSITION` / `ACTIVE_JOB_EXISTS` / `MISSING_CHECKS` / `TASK_FILE_NOT_FOUND` | Validation, lock, integrity, or state-machine error | Inspect exact `error_code`; never confuse with timeouts |
| `4` | `ACK_TIMEOUT` | Still `requested` after `--ack-timeout` | Run `codex_queue.ps1 -WakeOnly -Thread <UUID>` once — never re-queue |
| `5` | `TASK_BLOCKED` (`blocked`) | Codex paused on a spec conflict or user decision | Immediately relay the question to the user; resume `wait` once unblocked |

---

## Repository Layout & Testing

```text
codex-handoff/
├── CHANGELOG.md                 # Release changelog
├── LICENSE                      # MIT License
├── README.md                    # Chinese documentation
├── README.en.md                 # English documentation
├── SKILL.md                     # Antigravity skill instructions
├── scripts/
│   ├── codex_queue.ps1          # Windows version-proof Codex resolver, -ListThreads & queue wrapper (UTF-8 BOM)
│   ├── doctor.ps1               # Windows privilege-isolated environment & workspace diagnostics (UTF-8 BOM)
│   └── task_log_template.py     # Pure-stdlib workspace handoff journal (v1.4.2, protocol v1)
└── tests/
    └── test_task_log.py         # Offline regression unit test suite
```

Run the unit test suite (zero dependencies):

```bash
python -m unittest discover -s tests -v
```

> **Note**: Each supervised project stores its runtime files under `<WORKSPACE>/tmp/handoff/` (`progress.jsonl`, `HANDOFF.md`, optional `archive/`). Make sure `tmp/` is in your project's `.gitignore`.

---

## License

Released under the [MIT License](./LICENSE).
