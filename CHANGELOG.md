# Changelog

All notable changes to `codex-handoff` are documented in this file.

## [v1.4.2-beta] - 2027-01-01

### Added
- **`blocked` stage & instant wakeup (exit code `5` / `TASK_BLOCKED`)**: When Codex pauses due to a spec conflict or missing user decision, it can log `blocked "<reason>"` so `wait` wakes Antigravity immediately (instead of waiting until `--timeout`) and `resume` reports `next_action: "unblock"` with `can_dispatch: false`. Once unblocked, Codex transitions directly back via `blocked → running | done`.

### Fixed
- **Stale queue guard in `codex_queue.ps1`**: Automatically embeds the current `requested` job ID into the default queued message (without changing the fixed command line shape) so delayed messages from cancelled jobs do not execute a newer `current_task.md`.
- **`doctor.ps1` vs dispatch consistency**: Fail explicitly when `-Thread` is passed and disagrees with the workspace's bound `DEFAULT_THREAD`.
- **`-ListThreads` response validation**: Raise an error instead of silently returning 0 threads when `codex app-server` returns a malformed `thread/list` payload lacking `data`/`threads`.

---

## [v1.4.1-beta] - 2027-01-01

### Fixed
- **Chinese workspace path timeout in `-ListThreads`**: Write JSON-RPC requests to `codex app-server` stdin via explicit UTF-8 (no BOM) `StreamWriter` instead of the default Windows OEM/GBK codepage.
- **Protocol & response parsing hardening**: Send `initialized` notification matching the local Codex App Server protocol, and parse JSON before checking top-level `id == 2` instead of regex matching.
- **`DEFAULT_THREAD` dispatch guard**: `codex_queue.ps1` now checks bound `DEFAULT_THREAD` in `tmp/handoff/task_log.py` before queuing and refuses mismatched `-Thread` values unless `-ForceThread` is explicitly passed.
- **Safe archive rollback on `fsync` errors**: Only remove a newly archived task brief if the corresponding `progress.jsonl` record was not already persisted on disk.

### Added
- Optional `-NoPreview` switch on `codex_queue.ps1 -ListThreads` to omit first-message snippets for stricter privacy.
- Explicit `(Beta)` title, `Status: Beta` badge, platform verification notes, and this `CHANGELOG.md`.

---

## [v1.4.0-beta] - 2027-01-01

### Added
- **One-sentence onboarding (`-ListThreads`)**: Query official `codex app-server` `thread/list` (`useStateDbOnly: true`, unarchived, sorted by `updated_at`) to list candidate Codex Desktop conversations for the active workspace without acquiring the Active Writer lock.
- **Zero-extra-file thread binding (`DEFAULT_THREAD`)**: Store the bound Codex thread UUID directly alongside `LOCAL_PROJECT` in `<WORKSPACE>/tmp/handoff/task_log.py`; automatically returned by `probe` and `resume`, and validated by `doctor.ps1`.
- Full English documentation in [`README.en.md`](./README.en.md) with bilingual language switcher.

---

## [v1.3.3] - 2026-12-31

### Fixed
- **Archive uniqueness & safety**: Prefix archived task briefs with sequence numbers (`archive/<seq>-<JOB_ID>.md`) and create exclusively (`O_CREAT | O_EXCL`) to prevent case-insensitive overwrites on Windows; fail fast with `TASK_FILE_NOT_FOUND` if `--archive-task` is passed when `tmp/current_task.md` is missing; roll back newly created archives if log append fails.
- **Long job IDs & literal `-FIX` job names**: Persist `root_job` for reworked jobs, disambiguate colliding truncated prefixes with a short SHA-1 tag, and keep brand-new primary jobs named `*-FIX` (without a prior parent job) at `rework_attempts = 0`.
- **Legacy overlap alignment**: Prioritize active jobs ahead of `done` jobs in both `resume()` and `render()` so `HANDOFF.md` matches `resume()` consistently.
- **Strict boolean `can_dispatch` in `doctor.ps1`**: Only treat literal JSON boolean `true` from probe as dispatch-ready; return `null` for missing, `null`, or non-boolean values.
- Added `auto_dispatch_allowed` and `pending_review_jobs` to `resume()`.

---

## [v1.3.2] - 2026-12-31

### Added
- Optional `--archive-task` flag on `requested` to archive `tmp/current_task.md` under `tmp/handoff/archive/`.
- Separate `delivery_checks` and `review_checks` fields in `resume()`.

### Fixed
- Split `failure_count` and `rework_attempts` so `max_rework_attempts = 2` allows two full rework rounds (`-FIX1`, `-FIX2`) before returning `next_action: "pause_for_user"`.
- Require non-empty `--checks` on `accepted` as well as `done`.
- Handle non-string `stage` values in corrupted logs as `LOG_CORRUPTED` instead of `INTERNAL_ERROR`.
- Preserve read-only replay compatibility for legacy logs with historical `done` overlaps while keeping strict guards on new `requested` writes.
- Make `doctor.ps1` `can_dispatch` tri-state (`true` / `false` / `null`).

---

## [v1.3.0 / v1.3.1] - 2026-12-31

### Added
- One-command `resume` snapshot (`task_log.py <PROJECT_ID> AUTO resume`) returning latest `job`, `stage`, `next_action`, `can_dispatch`, and rework state.
- `wait()` file-fingerprint cache (`(st_size, st_mtime_ns, st_ino)`) to skip redundant disk reads and JSON re-parsing when `progress.jsonl` has not changed.
- `done → cancelled` transition as an explicit user escape hatch to skip review.

### Fixed
- Unified `can_dispatch` across `probe`, `doctor`, `resume`, and `requested` so unreviewed `done` tasks block new dispatches consistently.
- Fixed nested `-FIX1-FIX1` rework counting regex (`(?:-FIX\d*)+$`).

---

## [v1.1.0 / v1.2.0] - 2026-12-31

### Added
- Unambiguous exit codes (`0/1/2/3/4`) and structured JSON error responses (`ok`, `error_code`, `retryable`, `script_version`, `protocol_version`).
- `scripts/doctor.ps1` with `-Scope codex | workspace | all` privilege isolation and `environment_ready` / `log_integrity` / `can_dispatch` JSON output.
- Full schema and state-machine replay validation in `events()` plus integrity verification inside `probe`.
- Render original `requested --checks` (acceptance criteria), `--files`, and `--risks` in `HANDOFF.md`.
- Explicit restart/compaction recovery rules in `SKILL.md` distinguishing `done` vs `accepted`.

---

## [v1.0.0] - 2026-12-31

### Added
- Initial release of the `codex-handoff` Antigravity skill (`SKILL.md`, `README.md`, MIT `LICENSE`).
- `scripts/codex_queue.ps1` with semantic-version Windows `OpenAI.Codex` discovery, silent `--resume` daemon wakeup, and `-WakeOnly` `codex://threads/<UUID>` fallback.
- Pure-stdlib `scripts/task_log_template.py` workspace-local JSONL journal with OS file locking, atomic `HANDOFF.md` rendering, and `--ack-timeout 45` background `wait`.
- Offline `unittest` regression suite (`tests/test_task_log.py`).
