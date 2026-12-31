"""Workspace-local handoff journal for Antigravity x Codex collaboration.

Copy this file to <WORKSPACE>/tmp/handoff/task_log.py and set LOCAL_PROJECT to
the 3-digit project ID (e.g. '003'). No background server or model calls needed.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import time

LOCAL_PROJECT = "001"  # Change to your 3-digit project ID when copying to a project.
LABEL = {
    "requested": "待接单",
    "received": "已接单",
    "running": "进行中",
    "done": "已交付，待复核",
    "failed": "执行失败",
    "cancelled": "已取消",
    "accepted": "复核通过",
    "changes": "需修改",
}
ACTIVE = {"requested", "received", "running"}
NEXT = {
    None: {"requested"},
    "requested": {"received", "cancelled", "failed"},
    "received": {"running", "done", "failed", "cancelled"},
    "running": {"running", "done", "failed", "cancelled"},
    "done": {"accepted", "changes"},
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
        raise ValueError(f"交接路径包含链接，请核对 {path}")
    return True


def workspace_folder(workspace: Path) -> Path:
    root = Path(workspace)
    if (
        not root.is_absolute()
        or root.as_posix().startswith("//")
        or not root.is_dir()
        or root.resolve() != root
    ):
        raise ValueError("请指定未重定向的本机项目绝对目录")
    folder = root
    for segment in ("tmp", "handoff"):
        folder = folder / segment
        checked_path(folder)
    for name in ("progress.jsonl", "HANDOFF.md", ".writer.lock", "task_log.py"):
        checked_path(folder / name)
    return folder


def locate(base: Path) -> Path:
    if workspace_folder(base.parents[1]) != base:
        raise ValueError("请将 task_log.py 放在 <WORKSPACE>/tmp/handoff/ 目录下")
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


def probe(folder: Path):
    with writer(folder):
        with tempfile.TemporaryFile(dir=folder) as f:
            f.write(b"ok")
        if (folder / "progress.jsonl").exists():
            with (folder / "progress.jsonl").open("ab"):
                pass
    return dict(folder=str(folder), project=LOCAL_PROJECT, writable=True)


def events(folder: Path, partial: bool = False, project: str | None = None):
    file = folder / "progress.jsonl"
    if not file.exists():
        return []
    data = file.read_bytes()
    if data and not data.endswith(b"\n"):
        if not partial:
            raise ValueError("日志末行不完整，已停止追加。请保留原文件并核查。")
        data = data[: data.rfind(b"\n") + 1]
    rows = []
    expected_project = project or LOCAL_PROJECT
    for index, line in enumerate(data.splitlines(), 1):
        row = json.loads(line)
        if (
            row["project"] != expected_project
            or row["seq"] != index
            or row["stage"] not in LABEL
            or not isinstance(row["job"], str)
        ):
            raise ValueError(f"日志第 {index} 行项目、序号或状态异常")
        rows.append(row)
    return rows


def render(folder: Path, rows):
    if not rows:
        raise ValueError("没有可生成的任务记录")
    current = next(e["job"] for e in reversed(rows) if e["stage"] == "requested")
    task = [e for e in rows if e["job"] == current]
    last = task[-1]
    lines = [
        f"# {last['project']} · {current}",
        "",
        f"**{LABEL[last['stage']]}** · {last['at']}",
        "",
        "## 本轮要求",
        "",
        task[0]["text"],
        "",
        "## 进度与交接",
        "",
    ]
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


def record(folder: Path, job: str, stage: str, text: str, *, project: str, **details):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", job):
        raise ValueError("任务编号只用字母、数字、短横线和下划线，最多 64 字符")
    if not text.strip() or stage not in LABEL:
        raise ValueError("请填写状态与摘要")
    if stage == "done" and not (details.get("checks") or "").strip():
        raise ValueError("交付时请填写 --checks，未测试时说明原因")
    with writer(folder):
        rows = events(folder, project=project)
        latest = {e["job"]: e["stage"] for e in rows}
        if stage not in NEXT.get(latest.get(job), set()):
            raise ValueError(f"{job} 当前为 {latest.get(job, '未登记')}，不能追加 {stage}")
        if stage == "requested" and any(s in ACTIVE for s in latest.values()):
            raise ValueError("本项目还有未结束的任务，请先核对原任务")
        e = dict(
            project=project,
            job=job,
            seq=len(rows) + 1,
            at=datetime.now().astimezone().isoformat(timespec="seconds"),
            stage=stage,
            text=text.strip(),
            **{k: v for k, v in details.items() if v},
        )
        with (folder / "progress.jsonl").open("ab") as f:
            f.write((json.dumps(e, ensure_ascii=False) + "\n").encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        try:
            render(folder, rows + [e])
        except OSError:
            e["warning"] = "日志已写入，文档更新失败。关闭占用后用 rebuild 重建，勿重复派单。"
        return e


def status(folder: Path, job: str, project: str):
    rows = [e for e in events(folder, partial=True, project=project) if e["job"] == job]
    if not rows:
        return dict(project=project, job=job, stage="missing")
    last = dict(rows[-1])
    if last["stage"] in ("accepted", "changes"):
        last["delivery"] = rows[-2]
    return last


def wait(folder: Path, job: str, project: str, timeout: float = 1800, interval: float = 2, ack_timeout: float = 45):
    if not math.isfinite(timeout) or timeout < 0:
        raise ValueError("等待时间无效")
    if not math.isfinite(ack_timeout) or ack_timeout < 0:
        raise ValueError("接单超时时间无效")
    start = time.monotonic()
    end = start + timeout
    ack_end = (start + ack_timeout) if ack_timeout > 0 else None
    while True:
        result = status(locate(folder), job, project)
        stage = result["stage"]
        if stage in ("done", "accepted"):
            return result, 0
        if stage in ("failed", "cancelled", "changes"):
            return result, 1
        now = time.monotonic()
        if stage == "requested" and ack_end is not None and now >= ack_end:
            return dict(
                result,
                ack_timed_out=True,
                hint=f"任务已登记但超过 {int(ack_timeout)} 秒未收到 Codex 接单回执 (received)。请点开或切回 Codex 桌面端对应对话（或打开 codex://threads/<UUID>）触发消费，切勿重复派单。",
            ), 4
        remaining = end - now
        if remaining <= 0:
            return dict(result, timed_out=True), 2
        sleep_for = min(interval, remaining)
        if stage == "requested" and ack_end is not None:
            sleep_for = min(sleep_for, max(0.05, ack_end - now))
        time.sleep(sleep_for)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("project", type=int)
    p.add_argument("job")
    p.add_argument("action", choices=[*LABEL, "status", "wait", "rebuild", "probe"])
    p.add_argument("text", nargs="?", default="")
    for field in ("files", "checks", "risks"):
        p.add_argument("--" + field)
    p.add_argument("--timeout", type=float, default=1800)
    p.add_argument("--ack-timeout", type=float, default=45)
    a = p.parse_args()
    if a.project < 1:
        p.error("项目编号必须为正整数")
    project = f"{a.project:03d}"
    if project != LOCAL_PROJECT:
        p.error(f"独立脚本已绑定项目 {LOCAL_PROJECT}，收到 {project}")
    base = Path(__file__).resolve().parent
    code = 0
    try:
        folder = locate(base)
        if a.action == "wait":
            result, code = wait(folder, a.job, project, a.timeout, ack_timeout=a.ack_timeout)
        elif a.action == "probe":
            result = probe(folder)
        elif a.action == "status":
            result = dict(status(folder, a.job, project), folder=str(folder))
        elif a.action == "rebuild":
            with writer(folder):
                render(folder, events(folder, project=project))
            result = dict(file=str(folder / "HANDOFF.md"))
        else:
            result = record(
                folder,
                a.job,
                a.action,
                a.text,
                project=project,
                files=a.files,
                checks=a.checks,
                risks=a.risks,
            )
    except PermissionError as exc:
        result, code = (
            dict(
                error="交接目录权限不足或文件正被占用，请在目标对话执行 probe。不要删除锁或重复派单。",
                path=str(exc.filename or base),
                job=a.job,
            ),
            3,
        )
    except (OSError, ValueError, KeyError, TypeError) as exc:
        result, code = {"error": str(exc)}, 3
    print(json.dumps(result, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
