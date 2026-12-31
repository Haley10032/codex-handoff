---
name: codex-handoff
description: >-
  Supervise and collaborate with Codex Desktop using `codex queue`, a
  workspace-local `tmp/handoff/task_log.py` journal, and zero-token background
  `wait` wakeups. Use whenever the user asks Antigravity to supervise Codex,
  dispatch/queue tasks to an existing Codex Desktop conversation UUID, run a
  multi-phase build-and-verify loop with Codex, or set up Antigravity-Codex
  handoff for a project.
---

# Antigravity × Codex Desktop Collaboration (`codex-handoff`)

Use this workflow to coordinate with a Codex Desktop conversation that the user
keeps open to watch in real time. Antigravity owns planning, task specs,
dispatching, independent code review, and full test verification; Codex Desktop
owns the conversation lock, code edits, self-tests, and final Git actions when
authorized.

## Core Rules (Never Violate)

1. **Always use `codex queue --resume` (via `codex_queue.ps1`), NEVER `codex exec resume`.**
   An open Codex Desktop tab holds the Active Writer lock (especially on Windows,
   causing `codex exec resume` to fail with `code -32600: thread ... already has
   an active writer`). `codex queue --resume` safely enqueues the message and
   attempts a silent local-daemon resume without stealing window focus (and
   succeeds with a harmless warning if Desktop already holds the thread).
2. **Keep handoff files INSIDE the project workspace (`<WORKSPACE>/tmp/handoff/`).**
   Putting `.writer.lock` or `progress.jsonl` outside `<WORKSPACE>` causes
   sandbox permission errors for one or both agents.
3. **Use a fixed dispatch command + overwritten `<WORKSPACE>/tmp/current_task.md`.**
   Put all round-specific details in `<WORKSPACE>/tmp/current_task.md` and run
   the exact same wrapper command every round so the user's "Always Allow"
   approval persists even after Codex Desktop auto-updates.
4. **Minimize `BypassSandbox: true` (strict privilege boundary).**
   Only Codex-host operations (`codex_queue.ps1` and `doctor.ps1 -Scope codex`)
   need `BypassSandbox: true`. **NEVER pass `-Workspace` to `doctor.ps1` while
   running with `BypassSandbox: true`** — workspace executables (`.venv\python.exe`
   and `tmp\handoff\task_log.py`) MUST always run inside the standard sandbox
   (`BypassSandbox: false`) via `doctor.ps1 -Scope workspace -Workspace "<WORKSPACE>"`.
   Never chain dispatch with other commands.
5. **Never poll while waiting.**
   Launch `task_log.py ... wait --ack-timeout 45 --timeout 1800` as a background
   command (`WaitMsBeforeAsync: 500`, `NotificationTimeoutSeconds: 1810`),
   report brief status to the user, and end your turn. The system wakes you
   automatically when Codex writes `done`.
6. **Never trust a `done` receipt blindly.**
   Always inspect key changed files and independently run the test suite before
   recording `accepted`.
7. **Never delete `.writer.lock` or double-dispatch.**
   If a command fails, inspect the structured JSON `error_code` and run `status`
   or `probe` first before taking action.

## Auto-Discovering Tool Paths (Check Before Asking User)

Discover tool paths automatically on the local machine before asking the user:

### Windows (PowerShell 5.1)
- **Two-Step Privilege-Isolated Diagnostics (`doctor.ps1`)**:
  [doctor.ps1](./scripts/doctor.ps1) supports `-Scope codex | workspace | all`
  (plus `-Json` returning `environment_ready`, `log_integrity`, and `can_dispatch`).
  When invoked by an agent, ALWAYS split into two commands so workspace binaries
  never run outside the sandbox:
  1. **Codex host check (`BypassSandbox: true`, never pass `-Workspace`)**:
     ```powershell
     powershell -NoProfile -ExecutionPolicy Bypass -File "<SKILL_DIR>\scripts\doctor.ps1" -Scope codex
     ```
  2. **Workspace check (`BypassSandbox: false`, inside standard sandbox)**:
     ```powershell
     powershell -NoProfile -ExecutionPolicy Bypass -File "<SKILL_DIR>\scripts\doctor.ps1" -Scope workspace -Workspace "<WORKSPACE>" -Thread <THREAD_UUID>
     ```
  *(End users running manually in their own PowerShell terminal may use the default `-Scope all`.)*
- **Version-Proof Codex Dispatch Wrapper (Recommended)**:
  [codex_queue.ps1](./scripts/codex_queue.ps1) resolves the latest installed
  `OpenAI.Codex` package via `Get-AppxPackage` (semantic version sort), falling
  back to `WindowsApps` glob and `PATH` (`codex.exe` / `codex.cmd` / `codex`),
  normalizes `-Workspace` to an absolute path, verifies `tmp\current_task.md`
  exists, and dispatches via `codex queue --resume`.
  *(Test resolution outside sandbox anytime with `-ResolveOnly`.)*
- **Discover `<PYTHON_EXE>`** (for `task_log.py` and `wait` inside the standard
  sandbox; never try to reach another workspace's `.venv`):
  1. `<WORKSPACE>\.venv\Scripts\python.exe` (if this workspace has a venv)
  2. Latest Codex runtime Python (works inside standard sandbox even before a
     project `.venv` exists):
     ```powershell
     Get-ChildItem "C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.*\dependencies\python\python.exe" -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
     ```
  3. `%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe`
  4. Real system Python via `py -3` (avoid the empty Microsoft Store stub
     `...\Microsoft\WindowsApps\python.exe`).
  *(Note: `task_log.py` only uses Python stdlib — it does not require project
  third-party packages.)*

### macOS / Linux
- **`<CODEX_EXE>`**: `command -v codex`
- **`<PYTHON_EXE>`**: `<WORKSPACE>/.venv/bin/python` if present, otherwise `python3`.

## Zero-Friction First-Time Setup (Interactive Thread Picker)

When the user asks to bind or supervise Codex for the current project without
providing a UUID or project ID (e.g. "帮我绑定 Codex，一起开发这个项目"):

1. **Check if already bound** (sandboxed): if `<WORKSPACE>/tmp/handoff/task_log.py`
   already exists, read `LOCAL_PROJECT` and `DEFAULT_THREAD` (or run
   `task_log.py <PROJECT_ID> AUTO resume`). If `thread_id` is already set, confirm
   and reuse it directly!
2. **Discover candidate Codex threads** (`BypassSandbox: true`, read-only metadata
   index via official `codex app-server` `thread/list` — reads thread titles / short
   first-message snippets, never full conversation history; pass `-NoPreview` to
   omit first-message snippets entirely):
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File "<SKILL_DIR>\scripts\codex_queue.ps1" -ListThreads -Workspace "<WORKSPACE>" -Json
   ```
3. **Ask the user to pick/confirm** (NEVER silently guess or auto-pick a thread):
   Present the candidate titles, short UUID suffixes, and relative times (plus a
   "Manually enter UUID" fallback) using an interactive choice prompt.
4. **Bootstrap `<WORKSPACE>/tmp/handoff/task_log.py`**:
   Copy [task_log_template.py](./scripts/task_log_template.py), keep default
   `LOCAL_PROJECT = "001"` (unless the user asked for another 3-digit ID), set
   `DEFAULT_THREAD = "<CHOSEN_UUID>"`, and verify with `probe` inside the sandbox.

## Resuming Supervision (New Chat / After Compaction)

Whenever the user asks to resume an existing project (e.g. "恢复昨天的开发工作，看看 Codex 做到哪里了"), run one read-only command inside the standard sandbox:
```powershell
& "<PYTHON_EXE>" -B "<WORKSPACE>\tmp\handoff\task_log.py" <PROJECT_ID> AUTO resume
```
This returns BOTH the latest `job` / `stage` / `next_action` AND the bound
`thread_id` (from `DEFAULT_THREAD`), so the user never has to paste the UUID again.
Act directly on the returned `next_action`:
- `"wait_or_wake"` (`requested`) → Run `wait --ack-timeout 45 --timeout 1800`; if exit `4`, wake once via `-WakeOnly` (never re-queue).
- `"wait"` (`received` / `running`) → Resume background `wait --timeout 1800` and end turn.
- `"unblock"` (`blocked`) → Codex paused on a conflict or decision; relay `summary` to the user immediately and wait for user decision (do NOT re-queue a new job; once resolved, Codex logs `running` / `done`).
- `"review"` (`done`) → Run independent verification (inspect changes + run tests), then record `accepted` or `changes` (or `cancelled` if the user explicitly asks to skip review).
- `"dispatch_next"` (`accepted` / `empty`) → Do **NOT** re-verify the accepted job; if all user-approved phases are complete, stop and report to the user (never invent extra unrequested milestones).
- `"rework"` (`changes`, `auto_rework_allowed: true`) → Dispatch the rework job using `suggested_rework_job` (e.g. `<ROOT_JOB>-FIX1`, `<ROOT_JOB>-FIX2` — never nest `-FIX1-FIX1`).
- `"pause_for_user"` (`changes`, `rework_attempts >= 2`) → Pause and report to the user before further rework.
- `"report_failure"` (`failed`) → Report failure summary/logs to the user.
- `"stopped"` (`cancelled`) → Stay stopped unless the user asks to restart.

## Required Per-Project Inputs

All technical paths and defaults are auto-discovered; only confirm what is missing:

- `<WORKSPACE>`: Auto-inferred from the active workspace root.
- `<PROJECT_ID>`: Defaults to `001` for new projects (or read `LOCAL_PROJECT` from `<WORKSPACE>/tmp/handoff/task_log.py` if already initialized).
- `<THREAD_UUID>`: Read `DEFAULT_THREAD` from `task_log.py` if already bound; otherwise list candidates with `codex_queue.ps1 -ListThreads -Workspace "<WORKSPACE>" -Json` and ask the user to select/confirm.

## Step 0: Bootstrap a New Project (Once per Workspace)

If `<WORKSPACE>/tmp/handoff/task_log.py` does not exist yet:

1. Copy [task_log_template.py](./scripts/task_log_template.py) to
   `<WORKSPACE>/tmp/handoff/task_log.py`.
2. Keep `LOCAL_PROJECT = "001"` (or set the user's preferred 3-digit ID) and set
   `DEFAULT_THREAD = "<THREAD_UUID>"` so future chats can resume without asking again.
3. Ensure `<WORKSPACE>/tmp/` is NOT committed into the project's Git repo.
4. Verify sandbox write access and log integrity without appending a record:
   ```powershell
   # Windows PowerShell
   & "<PYTHON_EXE>" -B "<WORKSPACE>\tmp\handoff\task_log.py" <PROJECT_ID> INIT probe
   ```
   ```bash
   # macOS / Linux
   "<PYTHON_EXE>" -B "<WORKSPACE>/tmp/handoff/task_log.py" <PROJECT_ID> INIT probe
   ```
   Expect `{"ok": true, "writable": true, "log_ok": true, "protocol_version": 1, ...}`.

## Standard 6-Step Delivery Loop

Repeat for each milestone `<JOB_ID>` (alphanumeric/`-`/`_`, max 64 chars, e.g.
`PROJ-P1A`):

### 1. Overwrite `<WORKSPACE>/tmp/current_task.md`
Include:
- Project ID, `<JOB_ID>`, repo path, and exact `task_log.py` commands Codex
  must run on start (`received`), if blocked (`blocked "<conflict or question>"`
  before prompting the user), and on finish (`done --files ... --checks ... --risks ...`);
- Clear scope, acceptance tests, and explicit Git discipline (default: **do not
  `git commit` or `git push`** during intermediate rounds; sync only after final
  acceptance);
- Explicit redlines (never touch secrets/personal configs/unrelated dirs).

### 2. Register `requested` (Sandboxed)
```powershell
& "<PYTHON_EXE>" -B "<WORKSPACE>\tmp\handoff\task_log.py" <PROJECT_ID> <JOB_ID> requested "<summary>" --checks "<acceptance criteria>"
```
*(Optional: add `--archive-task` to copy `<WORKSPACE>\tmp\current_task.md` into `<WORKSPACE>\tmp\handoff\archive\<JOB_ID>.md` for long-term per-round reference.)*
(`task_log.py` blocks registering a new job with `ACTIVE_JOB_EXISTS` if another
job in the same project is still `requested`, `received`, `running`, or `done`
awaiting review.)

### 3. Dispatch via Fixed Auto-Detect Wrapper (`BypassSandbox: true`, standalone command)
Keep this exact literal command shape across rounds (substitute the actual
installed `<SKILL_DIR>` path, `<THREAD_UUID>`, and `<WORKSPACE>`) so "Always
Allow" persists even after Codex Desktop auto-updates:
```powershell
# Windows (PowerShell)
powershell -NoProfile -ExecutionPolicy Bypass -File "<SKILL_DIR>\scripts\codex_queue.ps1" -Thread <THREAD_UUID> -Workspace "<WORKSPACE>"
```
*(By default on Windows, the wrapper validates `-Thread` against `DEFAULT_THREAD`
if bound in `tmp\handoff\task_log.py` (pass `-ForceThread` to override intentionally),
and runs `codex queue --thread <THREAD_UUID> --message ... --resume` silently without
stealing focus. Pass `-NoResume` to omit `--resume`, or `-OpenThread` to open
`codex://threads/<THREAD_UUID>` immediately.)*
```bash
# macOS / Linux
codex queue --thread <THREAD_UUID> --message "请读取 <WORKSPACE>/tmp/current_task.md 并按其中指定的任务号与 task_log.py 流程执行，完成后回报 done。" --resume
```

### 4. Start Background Zero-Token Wait (Sandboxed) and End Turn
Run with `WaitMsBeforeAsync: 500` and `NotificationTimeoutSeconds: 1810`:
```powershell
& "<PYTHON_EXE>" -B "<WORKSPACE>\tmp\handoff\task_log.py" <PROJECT_ID> <JOB_ID> wait --ack-timeout 45 --timeout 1800
```
Tell the user the task was queued and stop calling tools until the background
task notification arrives.

### 5. Independently Verify Upon Wakeup (and Recovery After Compaction/Restart)
Always inspect the exit code, `stage`, and structured JSON (`ok`, `error_code`, `retryable`):
- `0` with `stage: "done"` → **Start independent verification**: read key changed files, check for redline violations, run the full test suite yourself in the standard sandbox, then proceed to Step 6 (`accepted` or `changes`).
- `0` with `stage: "accepted"` → **Already accepted (recovery case)**: do **NOT** re-run the test suite or attempt to write `accepted` again (that would fail with `INVALID_TRANSITION`). Read the existing `delivery` and acceptance record, and proceed directly to the next milestone.
- `4` (`error_code: ACK_TIMEOUT`, `retryable: true`) → **DO NOT re-queue!** On Windows, automatically wake the thread in Codex Desktop once using:
  ```powershell
  powershell -NoProfile -ExecutionPolicy Bypass -File "<SKILL_DIR>\scripts\codex_queue.ps1" -WakeOnly -Thread <THREAD_UUID>
  ```
  (`BypassSandbox: true`, opens `codex://threads/<THREAD_UUID>` without queuing a duplicate message), then resume `task_log.py ... wait --ack-timeout 45 --timeout 1800` (if it still times out a second time, pause and notify the user).
- `5` (`error_code: TASK_BLOCKED`, `stage: "blocked"`) → Codex paused because of a spec conflict or missing user decision. Relay the `text` summary to the user immediately so they can answer Codex (or clarify the spec), then resume `wait` once unblocked.
- `1` with `stage: "changes"` (`CHANGES_REQUESTED`) → Check `status` / `progress.jsonl` to see whether a follow-up rework job (e.g. `<JOB_ID>-FIX1`) already exists before registering a new one.
- `1` with `stage: "cancelled"` (`TASK_CANCELLED`) → Stay stopped; do not auto-restart unless the user explicitly asks.
- `1` with `stage: "failed"` (`TASK_FAILED`) → Inspect failure summary/logs and report clearly to the user before deciding whether to retry.
- `2` (`WAIT_TIMEOUT`, `retryable: true`) → Codex accepted the job but exceeded overall `--timeout`; inspect progress before deciding whether to keep waiting.
- `3` (`PROJECT_MISMATCH`, `JOB_NOT_FOUND`, `LOG_CORRUPTED`, `PERMISSION_DENIED`, `INVALID_ARGUMENT`, `INVALID_TRANSITION`, `ACTIVE_JOB_EXISTS`, `MISSING_CHECKS`) → stop and handle the exact `error_code` directly (never confuse with timeout or ack-timeout).

### 6. Record Outcome & Advance (Sandboxed)
- **Pass** (`--checks` is required for `accepted` too):
  ```powershell
  & "<PYTHON_EXE>" -B "<WORKSPACE>\tmp\handoff\task_log.py" <PROJECT_ID> <JOB_ID> accepted "<review summary>" --checks "<independent test counts>"
  ```
  Proceed to the next user-approved phase (Step 1 → Step 4), or stop and report if all approved phases are complete.
- **Needs fixes**:
  ```powershell
  & "<PYTHON_EXE>" -B "<WORKSPACE>\tmp\handoff\task_log.py" <PROJECT_ID> <JOB_ID> changes "<exact defects to fix>"
  ```
  Use flat rework naming `<ROOT_JOB>-FIX1`, `<ROOT_JOB>-FIX2` (see `suggested_rework_job` from `resume`; never nest `-FIX1-FIX1`). After 2 failed rework attempts (`rework_attempts >= 2`, `next_action: "pause_for_user"`), pause and report to the user.
- **Cancelling an in-progress job**: Because `codex queue` cannot kill a running Codex turn, ask the user to click Stop in Codex Desktop first before recording `cancelled`.

- **Re-binding `DEFAULT_THREAD`**: Do not change `DEFAULT_THREAD` while an open job (`requested`/`received`/`running`/`blocked`/`done`) is still in progress.

## State Machine & Useful Commands

- Valid transitions: `None → requested → received → running (optional) ⇄ blocked (optional) → done → accepted | changes | cancelled` (active states may also transition to `failed` / `cancelled`; `done → cancelled` lets the user explicitly skip review).
- Both `done` and `accepted` require non-empty `--checks`.
- Inspect state: `task_log.py <PROJECT_ID> <JOB_ID> status`
- One-command resume snapshot: `task_log.py <PROJECT_ID> AUTO resume`
- Rebuild `HANDOFF.md` from `progress.jsonl`: `task_log.py <PROJECT_ID> <JOB_ID> rebuild`
