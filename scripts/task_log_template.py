"""Workspace-local handoff journal for Antigravity x Codex collaboration.

Copy this file to <WORKSPACE>/tmp/handoff/task_log.py and set LOCAL_PROJECT to
the 3-digit project ID (e.g. '003'). No background server or model calls needed.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import time

SCRIPT_VERSION = "1.4.2"
PROTOCOL_VERSION = 1
MAX_REWORK_ATTEMPTS = 2

LOCAL_PROJECT = "001"  # 3-digit project ID (default '001' works out of the box).
DEFAULT_THREAD = ""    # Optional bound Codex Desktop thread UUID (set during first-time setup).
JOB_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
FIX_SUFFIX_RE = re.compile(r"(?:-FIX\d*)+$", re.IGNORECASE)
LABEL = {
    "requested": "待接单",
    "received": "已接单",
    "running": "进行中",
    "blocked": "已阻塞，待确认",
    "done": "已交付，待复核",
    "failed": "执行失败",
    "cancelled": "已取消",
    "accepted": "复核通过",
    "changes": "需修改",
}
ACTIVE = {"requested", "received", "running", "blocked"}
OPEN = {"requested", "received", "running", "blocked", "done"}
NEXT = {
    None: {"requested"},
    "requested": {"received", "cancelled", "failed"},
    "received": {"running", "blocked", "done", "failed", "cancelled"},
    "running": {"running", "blocked", "done", "failed", "cancelled"},
    "blocked": {"running", "blocked", "done", "failed", "cancelled"},
    "done": {"accepted", "changes", "cancelled"},
}
TERMINAL_ERROR_CODE = {
    "failed": "TASK_FAILED",
    "cancelled": "TASK_CANCELLED",
    "changes": "CHANGES_REQUESTED",
}
RESUME_NEXT_ACTION = {
    "requested": "wait_or_wake",
    "received": "wait",
    "running": "wait",
    "blocked": "unblock",
    "done": "review",
    "accepted": "dispatch_next",
    "changes": "rework",
    "failed": "report_failure",
    "cancelled": "stopped",
}


class HandoffError(Exception):
    def __init__(
        self,
        error_code: str,
        message: str,
        *,
        retryable: bool = False,
        exit_code: int = 3,
        **extra,
    ):
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.retryable = retryable
        self.exit_code = exit_code
        self.extra = extra


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str):
        raise HandoffError("INVALID_ARGUMENT", message, retryable=False, exit_code=3)


def with_meta(payload: dict, *, ok: bool = True) -> dict:
    return {
        "ok": ok,
        "script_version": SCRIPT_VERSION,
        "protocol_version": PROTOCOL_VERSION,
        **payload,
    }


def checked_path(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if (
        stat.S_ISLNK(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        or (stat.S_ISREG(info.st_mode) and info.st_nlink != 1)
    ):
        raise HandoffError("INVALID_PATH", f"交接路径包含链接，请核对 {path}", path=str(path))
    return True


def workspace_folder(workspace: Path) -> Path:
    root = Path(workspace)
    if (
        not root.is_absolute()
        or root.as_posix().startswith("//")
        or not root.is_dir()
        or root.resolve() != root
    ):
        raise HandoffError("INVALID_PATH", "请指定未重定向的本机项目绝对目录", path=str(root))
    folder = root
    for segment in ("tmp", "handoff"):
        folder = folder / segment
        checked_path(folder)
    for name in ("progress.jsonl", "HANDOFF.md", ".writer.lock", "task_log.py"):
        checked_path(folder / name)
    return folder


def locate(base: Path) -> Path:
    if len(base.parents) < 2 or workspace_folder(base.parents[1]) != base:
        raise HandoffError("INVALID_PATH", "请将 task_log.py 放在 <WORKSPACE>/tmp/handoff/ 目录下", path=str(base))
    return base


@contextmanager
def writer(folder: Path):
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".writer.lock").open("a+b") as f:
        if os.name == "nt":
            import msvcrt

            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(f, fcntl.LOCK_EX)
        yield


def _valid_iso_timestamp(value) -> bool:
    if not isinstance(value, str) or len(value.strip()) < 19:
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def events(folder: Path, project: str | None = None):
    file = folder / "progress.jsonl"
    if not file.exists():
        return []
    data = file.read_bytes()
    if data and not data.endswith(b"\n"):
        raise HandoffError(
            "LOG_CORRUPTED",
            "日志末行不完整，已停止操作。请保留原文件并核查。",
            detail="missing_trailing_newline",
            file=str(file),
        )
    rows = []
    latest: dict[str, str] = {}
    expected_project = project or LOCAL_PROJECT
    for index, line in enumerate(data.splitlines(), 1):
        try:
            row = json.loads(line)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HandoffError(
                "LOG_CORRUPTED",
                f"日志第 {index} 行 JSON 损坏：{exc}",
                line=index,
                file=str(file),
            ) from exc
        if not isinstance(row, dict):
            raise HandoffError(
                "LOG_CORRUPTED",
                f"日志第 {index} 行必须是 JSON 对象",
                line=index,
                file=str(file),
            )
        job = row.get("job")
        stage = row.get("stage")
        text = row.get("text")
        at = row.get("at")
        if (
            row.get("project") != expected_project
            or row.get("seq") != index
            or not isinstance(stage, str)
            or stage not in LABEL
            or not isinstance(job, str)
            or not JOB_RE.fullmatch(job)
        ):
            raise HandoffError(
                "LOG_CORRUPTED",
                f"日志第 {index} 行项目、序号、任务号或状态异常",
                line=index,
                file=str(file),
            )
        if not _valid_iso_timestamp(at) or not isinstance(text, str) or not text.strip():
            raise HandoffError(
                "LOG_CORRUPTED",
                f"日志第 {index} 行缺少有效时间 (at) 或摘要 (text)",
                line=index,
                job=job,
                file=str(file),
            )
        for opt_field in ("files", "checks", "risks", "root_job", "task_archive"):
            if opt_field in row and row[opt_field] is not None and not isinstance(row[opt_field], str):
                raise HandoffError(
                    "LOG_CORRUPTED",
                    f"日志第 {index} 行字段 {opt_field} 必须是字符串",
                    line=index,
                    job=job,
                    file=str(file),
                )
        if stage == "done" and not (row.get("checks") or "").strip():
            raise HandoffError(
                "LOG_CORRUPTED",
                f"日志第 {index} 行 done 记录缺少非空 checks",
                line=index,
                job=job,
                file=str(file),
            )
        prev_stage = latest.get(job)
        if stage not in NEXT.get(prev_stage, set()):
            raise HandoffError(
                "LOG_CORRUPTED",
                f"日志第 {index} 行状态流转非法：{job} 不能从 {prev_stage or '未登记'} 转为 {stage}",
                line=index,
                job=job,
                current_stage=prev_stage or "missing",
                found_stage=stage,
                file=str(file),
            )
        if stage == "requested" and any(s in ACTIVE for s in latest.values()):
            raise HandoffError(
                "LOG_CORRUPTED",
                f"日志第 {index} 行在已有未结束任务时新开了任务 {job}",
                line=index,
                job=job,
                file=str(file),
            )
        latest[job] = stage
        rows.append(row)
    return rows


def events_with_grace(folder: Path, project: str, grace_seconds: float = 0.6):
    deadline = time.monotonic() + grace_seconds
    while True:
        try:
            return events(folder, project=project)
        except HandoffError as exc:
            if exc.error_code == "LOG_CORRUPTED" and exc.extra.get("detail") == "missing_trailing_newline":
                if time.monotonic() < deadline:
                    time.sleep(0.15)
                    continue
            raise


def active_jobs_from(rows) -> list[dict]:
    latest = {e["job"]: e["stage"] for e in rows}
    return [{"job": job, "stage": stage} for job, stage in latest.items() if stage in ACTIVE]


def pending_review_jobs_from(rows) -> list[dict]:
    latest = {e["job"]: e["stage"] for e in rows}
    return [{"job": job, "stage": stage} for job, stage in latest.items() if stage == "done"]


def open_jobs_from(rows) -> list[dict]:
    latest = {e["job"]: e["stage"] for e in rows}
    active = [{"job": job, "stage": stage} for job, stage in latest.items() if stage in ACTIVE]
    pending = [{"job": job, "stage": stage} for job, stage in latest.items() if stage == "done"]
    return active + pending


def probe(folder: Path):
    with writer(folder):
        with tempfile.TemporaryFile(dir=folder) as f:
            f.write(b"ok")
        log_file = folder / "progress.jsonl"
        if log_file.exists():
            with log_file.open("ab"):
                pass
        rows = events(folder, project=LOCAL_PROJECT)
    active = active_jobs_from(rows)
    pending_review = pending_review_jobs_from(rows)
    open_jobs = open_jobs_from(rows)
    return with_meta(
        dict(
            folder=str(folder),
            project=LOCAL_PROJECT,
            thread_id=(DEFAULT_THREAD or None),
            writable=True,
            log_ok=True,
            event_count=len(rows),
            active_jobs=active,
            pending_review_jobs=pending_review,
            open_jobs=open_jobs,
            can_dispatch=(len(open_jobs) == 0),
        )
    )


def render(folder: Path, rows):
    if not rows:
        raise HandoffError("EMPTY_LOG", "没有可生成的任务记录")
    open_jobs = open_jobs_from(rows)
    if open_jobs:
        current = open_jobs[0]["job"]
    else:
        current = next((e["job"] for e in reversed(rows) if e["stage"] == "requested"), None)
    if current is None:
        raise HandoffError("LOG_CORRUPTED", "日志缺少 requested 起始记录")
    task = [e for e in rows if e["job"] == current]
    last = task[-1]
    lines = [
        f"# {last['project']} · {current}",
        "",
        f"**{LABEL[last['stage']]}** · {last['at']}",
        "",
        "## 原始需求",
        "",
        task[0]["text"],
        "",
    ]
    for key, heading in (
        ("checks", "## 原始验收标准"),
        ("files", "## 约定范围 / 涉及文件"),
        ("risks", "## 约束与注意事项"),
    ):
        if task[0].get(key):
            lines += [heading, "", task[0][key], ""]
    lines += ["## 进度与交接", ""]
    for e in task[1:]:
        lines += [f"### {e['at'][11:19]} · {LABEL[e['stage']]}", "", e["text"], ""]
        for key, label in (("files", "涉及文件"), ("checks", "验证结果"), ("risks", "风险与待办")):
            if e.get(key):
                lines += [f"**{label}**", "", e[key], ""]
    if len(task) == 1:
        lines += ["尚未收到接单回执。", ""]
    lines += ["---", "", f"由 progress.jsonl 自动生成，已同步至第 {len(rows)} 条。完整历史保留在日志中。", ""]
    fd, tmp = tempfile.mkstemp(dir=folder, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lines))
        os.replace(tmp, folder / "HANDOFF.md")
    finally:
        Path(tmp).unlink(missing_ok=True)


def record(folder: Path, job: str, stage: str, text: str, *, project: str, archive_task: bool = False, **details):
    if not JOB_RE.fullmatch(job):
        raise HandoffError("INVALID_JOB_ID", "任务编号只用字母、数字、短横线和下划线，最多 64 字符", job=job)
    if not text.strip() or stage not in LABEL:
        raise HandoffError("INVALID_ARGUMENT", "请填写状态与摘要")
    if stage in ("done", "accepted") and not (details.get("checks") or "").strip():
        raise HandoffError("MISSING_CHECKS", f"{stage} 时请填写 --checks（文档或人工任务请写明复核项）", job=job)
    with writer(folder):
        rows = events(folder, project=project)
        latest = {e["job"]: e["stage"] for e in rows}
        current_stage = latest.get(job)
        if stage not in NEXT.get(current_stage, set()):
            raise HandoffError(
                "INVALID_TRANSITION",
                f"{job} 当前为 {current_stage or '未登记'}，不能追加 {stage}",
                job=job,
                current_stage=current_stage or "missing",
                requested_stage=stage,
            )
        open_jobs = open_jobs_from(rows)
        if stage == "requested" and open_jobs:
            raise HandoffError(
                "ACTIVE_JOB_EXISTS",
                "本项目还有未结束或待复核的任务，请先完成验收/处理（或用 cancelled 显式结束原任务）",
                active_jobs=active_jobs_from(rows),
                pending_review_jobs=pending_review_jobs_from(rows),
                open_jobs=open_jobs,
            )
        archived_rel = None
        archived_path = None
        if stage == "requested" and archive_task:
            src_task = folder.parents[1] / "tmp" / "current_task.md"
            if not src_task.is_file():
                raise HandoffError(
                    "TASK_FILE_NOT_FOUND",
                    f"已启用 --archive-task，但未找到任务书：{src_task}",
                    file=str(src_task),
                )
            checked_path(src_task)
            arch_dir = folder / "archive"
            checked_path(arch_dir)
            arch_dir.mkdir(exist_ok=True)
            seq_num = len(rows) + 1
            archive_name = f"{seq_num:04d}-{job}.md"
            dst_task = arch_dir / archive_name
            checked_path(dst_task)
            raw_task = src_task.read_bytes()
            fd = os.open(dst_task, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
            try:
                with os.fdopen(fd, "wb") as af:
                    af.write(raw_task)
            except Exception:
                dst_task.unlink(missing_ok=True)
                raise
            archived_path = dst_task
            archived_rel = f"archive/{archive_name}"
        resolved_root = None
        if stage == "requested":
            resolved_root = _resolve_root_for_new_job(job, rows)
        e = dict(
            project=project,
            job=job,
            seq=len(rows) + 1,
            at=datetime.now().astimezone().isoformat(timespec="seconds"),
            stage=stage,
            text=text.strip(),
            **{k: v for k, v in details.items() if v},
            **({"root_job": resolved_root} if resolved_root and resolved_root != _base_job_id(job) else {}),
            **({"task_archive": archived_rel} if archived_rel else {}),
        )
        try:
            with (folder / "progress.jsonl").open("ab") as f:
                f.write((json.dumps(e, ensure_ascii=False) + "\n").encode("utf-8"))
                f.flush()
                os.fsync(f.fileno())
        except Exception:
            if archived_path is not None:
                persisted = False
                try:
                    persisted = any(
                        r.get("seq") == e["seq"] and r.get("job") == job
                        for r in events(folder, project=project)
                    )
                except Exception:
                    persisted = False
                if not persisted:
                    archived_path.unlink(missing_ok=True)
            raise
        try:
            render(folder, rows + [e])
        except OSError:
            e["warning"] = "日志已写入，文档更新失败。关闭占用后用 rebuild 重建，勿重复派单。"
        return with_meta(e)


def status(folder: Path, job: str, project: str):
    rows = [e for e in events_with_grace(folder, project=project) if e["job"] == job]
    if not rows:
        return with_meta(dict(project=project, job=job, stage="missing"))
    last = dict(rows[-1])
    if last["stage"] in ("accepted", "changes"):
        if len(rows) < 2 or rows[-2]["stage"] != "done":
            raise HandoffError(
                "LOG_CORRUPTED",
                f"任务 {job} 的 {last['stage']} 记录缺少前置 done 交付记录",
                job=job,
            )
        last["delivery"] = rows[-2]
    return with_meta(last)


def _base_job_id(job: str) -> str:
    return FIX_SUFFIX_RE.sub("", job)


def _make_rework_job_id(root_job: str, attempt_num: int, used_jobs: set[str] | None = None) -> str:
    suffix = f"-FIX{attempt_num}"
    max_root_len = 64 - len(suffix)
    trimmed = root_job[:max_root_len].rstrip("-_") or root_job[:max_root_len]
    cand = f"{trimmed}{suffix}"
    if used_jobs and cand in used_jobs:
        tag = hashlib.sha1(root_job.encode("utf-8")).hexdigest()[:6]
        hashed_suffix = f"-{tag}{suffix}"
        max_h_len = 64 - len(hashed_suffix)
        trimmed_h = root_job[:max_h_len].rstrip("-_") or root_job[:max_h_len]
        cand = f"{trimmed_h}{hashed_suffix}"
    return cand


def _rework_candidates(root_job: str, attempt_num: int) -> tuple[str, str]:
    plain = _make_rework_job_id(root_job, attempt_num)
    hashed = _make_rework_job_id(root_job, attempt_num, used_jobs={plain})
    return plain, hashed


def _job_roots_from(rows) -> dict[str, str]:
    roots: dict[str, str] = {}
    for e in rows:
        j = e["job"]
        if j not in roots:
            roots[j] = e.get("root_job") or _base_job_id(j)
    return roots


def _resolve_root_for_new_job(job: str, rows) -> str:
    base = _base_job_id(job)
    if base == job:
        return job
    roots = _job_roots_from(rows)
    for e in reversed(rows):
        if e["stage"] in ("changes", "failed"):
            cand_root = roots.get(e["job"], _base_job_id(e["job"]))
            if cand_root == base or any(job in _rework_candidates(cand_root, k) for k in range(1, 32)):
                return cand_root
    return job


def resume(folder: Path, project: str):
    rows = events_with_grace(folder, project=project)
    if not rows:
        return with_meta(
            dict(
                project=project,
                thread_id=(DEFAULT_THREAD or None),
                job=None,
                root_job=None,
                stage="empty",
                next_action="dispatch_next",
                failure_count=0,
                rework_attempts=0,
                max_rework_attempts=MAX_REWORK_ATTEMPTS,
                auto_rework_allowed=True,
                can_dispatch=True,
                auto_dispatch_allowed=True,
                pending_review_jobs=[],
                event_count=0,
                summary="尚无历史任务记录，可直接规划并派发首个任务。",
                checks="",
                delivery_checks="",
                review_checks="",
                folder=str(folder),
            )
        )
    open_jobs = open_jobs_from(rows)
    pending_review = pending_review_jobs_from(rows)
    target_job = open_jobs[0]["job"] if open_jobs else rows[-1]["job"]
    task_rows = [e for e in rows if e["job"] == target_job]
    last = task_rows[-1]
    stage = last["stage"]
    job_roots = _job_roots_from(rows)
    root_job = job_roots.get(target_job, _base_job_id(target_job))
    latest_by_job = {e["job"]: e["stage"] for e in rows}
    failed_family = [
        j for j, st in latest_by_job.items()
        if job_roots.get(j, _base_job_id(j)) == root_job and st in ("changes", "failed")
    ]
    failure_count = len(failed_family)
    rework_attempts = sum(1 for j in failed_family if j != root_job)
    auto_rework_allowed = rework_attempts < MAX_REWORK_ATTEMPTS

    done_row = next((e for e in reversed(task_rows) if e["stage"] == "done"), None)
    delivery_checks = done_row.get("checks", "") if done_row else ""
    review_checks = last.get("checks", "") if stage in ("accepted", "changes") else ""
    checks = review_checks or delivery_checks or last.get("checks", "")
    files = last.get("files") or (done_row.get("files", "") if done_row else "")
    risks = last.get("risks") or (done_row.get("risks", "") if done_row else "")

    next_action = RESUME_NEXT_ACTION[stage]
    if stage == "changes" and not auto_rework_allowed:
        next_action = "pause_for_user"
    can_dispatch = (len(open_jobs) == 0)
    auto_dispatch_allowed = can_dispatch and (next_action not in ("pause_for_user", "report_failure", "stopped"))

    payload = dict(
        project=project,
        thread_id=(DEFAULT_THREAD or None),
        job=target_job,
        root_job=root_job,
        stage=stage,
        next_action=next_action,
        failure_count=failure_count,
        rework_attempts=rework_attempts,
        max_rework_attempts=MAX_REWORK_ATTEMPTS,
        auto_rework_allowed=auto_rework_allowed,
        can_dispatch=can_dispatch,
        auto_dispatch_allowed=auto_dispatch_allowed,
        pending_review_jobs=pending_review,
        event_count=len(rows),
        at=last["at"],
        summary=last["text"],
        checks=checks,
        delivery_checks=delivery_checks,
        review_checks=review_checks,
        files=files,
        risks=risks,
        original_request=task_rows[0]["text"],
        original_checks=task_rows[0].get("checks", ""),
        folder=str(folder),
    )
    if stage == "changes" and auto_rework_allowed:
        payload["suggested_rework_job"] = _make_rework_job_id(
            root_job, rework_attempts + 1, used_jobs=set(latest_by_job.keys())
        )
    return with_meta(payload)


def _file_fingerprint(path: Path):
    try:
        st = path.stat()
    except FileNotFoundError:
        return None
    return (st.st_size, st.st_mtime_ns, st.st_ino)


def wait(folder: Path, job: str, project: str, timeout: float = 1800, interval: float = 2, ack_timeout: float = 45):
    if not math.isfinite(timeout) or timeout < 0:
        raise HandoffError("INVALID_ARGUMENT", "等待时间无效")
    if not math.isfinite(ack_timeout) or ack_timeout < 0:
        raise HandoffError("INVALID_ARGUMENT", "接单超时时间无效")
    start = time.monotonic()
    end = start + timeout
    ack_end = (start + ack_timeout) if ack_timeout > 0 else None
    last_fp = object()
    result = None
    while True:
        target = locate(folder)
        fp = _file_fingerprint(target / "progress.jsonl")
        if result is None or fp != last_fp:
            result = status(target, job, project)
            last_fp = fp
        stage = result["stage"]
        if stage == "missing":
            raise HandoffError(
                "JOB_NOT_FOUND",
                f"任务 {job} 尚未登记，停止等待。请确认任务编号或先执行 requested。",
                project=project,
                job=job,
                stage="missing",
            )
        if stage in ("done", "accepted"):
            return result, 0
        if stage == "blocked":
            return (
                dict(
                    result,
                    ok=False,
                    error_code="TASK_BLOCKED",
                    retryable=True,
                    blocked=True,
                ),
                5,
            )
        if stage in TERMINAL_ERROR_CODE:
            return (
                dict(
                    result,
                    ok=False,
                    error_code=TERMINAL_ERROR_CODE[stage],
                    retryable=False,
                ),
                1,
            )
        now = time.monotonic()
        if stage == "requested" and ack_end is not None and now >= ack_end:
            return (
                dict(
                    result,
                    ok=False,
                    error_code="ACK_TIMEOUT",
                    retryable=True,
                    ack_timed_out=True,
                    hint=(
                        f"任务已登记但超过 {int(ack_timeout)} 秒未收到 Codex 接单回执 (received)。"
                        "请点开或切回 Codex 桌面端对应对话（或打开 codex://threads/<UUID>）触发消费，切勿重复派单。"
                    ),
                ),
                4,
            )
        remaining = end - now
        if remaining <= 0:
            return (
                dict(
                    result,
                    ok=False,
                    error_code="WAIT_TIMEOUT",
                    retryable=True,
                    timed_out=True,
                ),
                2,
            )
        sleep_for = min(interval, remaining)
        if stage == "requested" and ack_end is not None:
            sleep_for = min(sleep_for, max(0.05, ack_end - now))
        time.sleep(sleep_for)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    p = JsonArgumentParser(description=__doc__)
    p.add_argument("project", type=int)
    p.add_argument("job")
    p.add_argument("action", choices=[*LABEL, "status", "wait", "rebuild", "probe", "resume"])
    p.add_argument("text", nargs="?", default="")
    for field in ("files", "checks", "risks"):
        p.add_argument("--" + field)
    p.add_argument("--timeout", type=float, default=1800)
    p.add_argument("--ack-timeout", type=float, default=45)
    p.add_argument("--archive-task", action="store_true")

    base = Path(__file__).resolve().parent
    code = 0
    job_arg = ""
    try:
        a = p.parse_args()
        job_arg = a.job
        if a.project < 1:
            raise HandoffError("INVALID_ARGUMENT", "项目编号必须为正整数")
        project = f"{a.project:03d}"
        if project != LOCAL_PROJECT:
            raise HandoffError(
                "PROJECT_MISMATCH",
                f"独立脚本已绑定项目 {LOCAL_PROJECT}，收到 {project}",
                expected=LOCAL_PROJECT,
                actual=project,
            )
        folder = locate(base)
        if a.action == "wait":
            result, code = wait(folder, a.job, project, a.timeout, ack_timeout=a.ack_timeout)
        elif a.action == "probe":
            result = probe(folder)
        elif a.action == "status":
            result = dict(status(folder, a.job, project), folder=str(folder))
        elif a.action == "resume":
            result = resume(folder, project)
        elif a.action == "rebuild":
            with writer(folder):
                render(folder, events(folder, project=project))
            result = with_meta(dict(file=str(folder / "HANDOFF.md")))
        else:
            result = record(
                folder,
                a.job,
                a.action,
                a.text,
                project=project,
                archive_task=a.archive_task,
                files=a.files,
                checks=a.checks,
                risks=a.risks,
            )
    except HandoffError as exc:
        result = with_meta(
            dict(
                error_code=exc.error_code,
                error=exc.message,
                retryable=exc.retryable,
                **exc.extra,
            ),
            ok=False,
        )
        code = exc.exit_code
    except PermissionError as exc:
        result = with_meta(
            dict(
                error_code="PERMISSION_DENIED",
                error="交接目录权限不足或文件正被占用，请在目标对话执行 probe。不要删除锁或重复派单。",
                retryable=True,
                path=str(exc.filename or base),
                job=job_arg,
            ),
            ok=False,
        )
        code = 3
    except (OSError, ValueError, KeyError, TypeError) as exc:
        result = with_meta(
            dict(
                error_code="INTERNAL_ERROR",
                error=str(exc),
                retryable=False,
            ),
            ok=False,
        )
        code = 3
    print(json.dumps(result, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
