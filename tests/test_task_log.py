"""Unit tests for scripts/task_log_template.py."""

import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock


REPO_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_PATH = REPO_ROOT / "scripts" / "task_log_template.py"


class TaskLogTemplateTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self._tmp.name).resolve()
        self.handoff_dir = self.workspace / "tmp" / "handoff"
        self.handoff_dir.mkdir(parents=True, exist_ok=True)
        self.script = self.handoff_dir / "task_log.py"
        shutil.copyfile(TEMPLATE_PATH, self.script)

    def tearDown(self):
        self._tmp.cleanup()

    def run_cli(self, *args: str) -> tuple[int, dict, str]:
        proc = subprocess.run(
            [sys.executable, "-B", str(self.script), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        payload = json.loads(proc.stdout) if proc.stdout.strip() else {}
        return proc.returncode, payload, proc.stderr

    def test_probe_succeeds_with_version_and_integrity_metadata(self):
        code, data, _ = self.run_cli("001", "INIT", "probe")
        self.assertEqual(code, 0)
        self.assertTrue(data["ok"])
        self.assertTrue(data["writable"])
        self.assertTrue(data["log_ok"])
        self.assertEqual(data["project"], "001")
        self.assertEqual(data["event_count"], 0)
        self.assertEqual(data["active_jobs"], [])
        self.assertEqual(data["protocol_version"], 1)
        self.assertEqual(data["script_version"], "1.4.2")
        self.assertIsNone(data["thread_id"])
        self.assertEqual(data["open_jobs"], [])
        self.assertEqual(data["pending_review_jobs"], [])
        self.assertTrue(data["can_dispatch"])
        self.assertEqual(Path(data["folder"]), self.handoff_dir)

    def test_full_happy_path_and_handoff_preserves_original_criteria(self):
        code, data, _ = self.run_cli(
            "001",
            "JOB-01",
            "requested",
            "Implement feature A",
            "--checks",
            "All 12 unit tests pass; no unrelated edits",
            "--files",
            "src/a.py",
            "--risks",
            "Do not touch config files",
        )
        self.assertEqual(code, 0)
        self.assertTrue(data["ok"])
        self.assertEqual(data["stage"], "requested")

        # HANDOFF.md must already include original acceptance criteria, scope, and constraints.
        handoff_md = (self.handoff_dir / "HANDOFF.md").read_text(encoding="utf-8")
        self.assertIn("## 原始需求", handoff_md)
        self.assertIn("Implement feature A", handoff_md)
        self.assertIn("## 原始验收标准", handoff_md)
        self.assertIn("All 12 unit tests pass; no unrelated edits", handoff_md)
        self.assertIn("## 约定范围 / 涉及文件", handoff_md)
        self.assertIn("src/a.py", handoff_md)
        self.assertIn("## 约束与注意事项", handoff_md)
        self.assertIn("Do not touch config files", handoff_md)

        # probe should report the active job while it is still open.
        code, pdata, _ = self.run_cli("001", "INIT", "probe")
        self.assertEqual(code, 0)
        self.assertEqual(pdata["active_jobs"], [{"job": "JOB-01", "stage": "requested"}])

        code, data, _ = self.run_cli("001", "JOB-01", "received", "Accepted task")
        self.assertEqual(code, 0)
        self.assertEqual(data["stage"], "received")

        code, data, _ = self.run_cli("001", "JOB-01", "running", "Editing module")
        self.assertEqual(code, 0)
        self.assertEqual(data["stage"], "running")

        code, data, _ = self.run_cli(
            "001",
            "JOB-01",
            "done",
            "Feature A implemented",
            "--files",
            "src/a.py",
            "--checks",
            "12 passed",
            "--risks",
            "None",
        )
        self.assertEqual(code, 0)
        self.assertEqual(data["stage"], "done")

        code, wait_data, _ = self.run_cli("001", "JOB-01", "wait", "--timeout", "1", "--ack-timeout", "1")
        self.assertEqual(code, 0)
        self.assertTrue(wait_data["ok"])
        self.assertEqual(wait_data["stage"], "done")

        code, data, _ = self.run_cli("001", "JOB-01", "accepted", "Verified independently", "--checks", "12 passed")
        self.assertEqual(code, 0)
        self.assertEqual(data["stage"], "accepted")

        code, st, _ = self.run_cli("001", "JOB-01", "status")
        self.assertEqual(code, 0)
        self.assertTrue(st["ok"])
        self.assertEqual(st["stage"], "accepted")
        self.assertEqual(st["delivery"]["stage"], "done")

        handoff_md = (self.handoff_dir / "HANDOFF.md").read_text(encoding="utf-8")
        self.assertIn("# 001 · JOB-01", handoff_md)
        self.assertIn("All 12 unit tests pass; no unrelated edits", handoff_md)
        self.assertIn("Feature A implemented", handoff_md)
        self.assertIn("Verified independently", handoff_md)

    def test_guards_single_active_job_and_done_checks(self):
        code, _, _ = self.run_cli("001", "JOB-A", "requested", "Task A")
        self.assertEqual(code, 0)

        code, err, _ = self.run_cli("001", "JOB-B", "requested", "Task B")
        self.assertEqual(code, 3)
        self.assertFalse(err["ok"])
        self.assertEqual(err["error_code"], "ACTIVE_JOB_EXISTS")
        self.assertFalse(err["retryable"])

        code, err, _ = self.run_cli("001", "JOB-A", "done", "Skipped received", "--checks", "none")
        self.assertEqual(code, 3)
        self.assertFalse(err["ok"])
        self.assertEqual(err["error_code"], "INVALID_TRANSITION")

        code, _, _ = self.run_cli("001", "JOB-A", "received", "Started")
        self.assertEqual(code, 0)

        code, err, _ = self.run_cli("001", "JOB-A", "done", "Missing checks")
        self.assertEqual(code, 3)
        self.assertFalse(err["ok"])
        self.assertEqual(err["error_code"], "MISSING_CHECKS")

        # accepted without --checks must ALSO fail.
        code, _, _ = self.run_cli("001", "JOB-A", "done", "Has checks", "--checks", "ok")
        self.assertEqual(code, 0)
        code, err, _ = self.run_cli("001", "JOB-A", "accepted", "Forgot checks")
        self.assertEqual(code, 3)
        self.assertFalse(err["ok"])
        self.assertEqual(err["error_code"], "MISSING_CHECKS")

    def test_ack_timeout_triggers_only_when_requested(self):
        code, _, _ = self.run_cli("001", "JOB-ACK", "requested", "Waiting for Codex")
        self.assertEqual(code, 0)

        code, data, _ = self.run_cli("001", "JOB-ACK", "wait", "--ack-timeout", "0.1", "--timeout", "5")
        self.assertEqual(code, 4)
        self.assertFalse(data["ok"])
        self.assertEqual(data["error_code"], "ACK_TIMEOUT")
        self.assertTrue(data["retryable"])
        self.assertTrue(data["ack_timed_out"])
        self.assertEqual(data["stage"], "requested")

        code, _, _ = self.run_cli("001", "JOB-ACK", "received", "Picked up")
        self.assertEqual(code, 0)

        code, data, _ = self.run_cli("001", "JOB-ACK", "wait", "--ack-timeout", "0.05", "--timeout", "0.2")
        self.assertEqual(code, 2)
        self.assertFalse(data["ok"])
        self.assertEqual(data["error_code"], "WAIT_TIMEOUT")
        self.assertTrue(data["retryable"])
        self.assertTrue(data["timed_out"])
        self.assertNotIn("ack_timed_out", data)

    def test_failed_cancelled_and_rebuild(self):
        code, _, _ = self.run_cli("001", "JOB-FAIL", "requested", "Task to fail")
        self.assertEqual(code, 0)
        code, _, _ = self.run_cli("001", "JOB-FAIL", "failed", "Build failed")
        self.assertEqual(code, 0)

        code, data, _ = self.run_cli("001", "JOB-FAIL", "wait", "--timeout", "1")
        self.assertEqual(code, 1)
        self.assertFalse(data["ok"])
        self.assertEqual(data["error_code"], "TASK_FAILED")
        self.assertFalse(data["retryable"])
        self.assertEqual(data["stage"], "failed")

        code, _, _ = self.run_cli("001", "JOB-CANCEL", "requested", "Task to cancel")
        self.assertEqual(code, 0)
        code, _, _ = self.run_cli("001", "JOB-CANCEL", "cancelled", "Cancelled by user")
        self.assertEqual(code, 0)
        code, data, _ = self.run_cli("001", "JOB-CANCEL", "wait", "--timeout", "1")
        self.assertEqual(code, 1)
        self.assertFalse(data["ok"])
        self.assertEqual(data["error_code"], "TASK_CANCELLED")

        handoff_path = self.handoff_dir / "HANDOFF.md"
        handoff_path.unlink()
        self.assertFalse(handoff_path.exists())

        code, data, _ = self.run_cli("001", "JOB-CANCEL", "rebuild")
        self.assertEqual(code, 0)
        self.assertTrue(data["ok"])
        self.assertTrue(handoff_path.exists())

    def test_project_mismatch_returns_exit_3_structured_json(self):
        code, data, stderr = self.run_cli("002", "JOB-X", "probe")
        self.assertEqual(code, 3)
        self.assertEqual(stderr, "")
        self.assertFalse(data["ok"])
        self.assertEqual(data["error_code"], "PROJECT_MISMATCH")
        self.assertEqual(data["expected"], "001")
        self.assertEqual(data["actual"], "002")
        self.assertFalse(data["retryable"])

    def test_invalid_cli_args_return_exit_3_not_2(self):
        code, data, _ = self.run_cli("not-a-number", "JOB-X", "probe")
        self.assertEqual(code, 3)
        self.assertFalse(data["ok"])
        self.assertEqual(data["error_code"], "INVALID_ARGUMENT")
        self.assertFalse(data["retryable"])

    def test_wait_on_missing_job_fails_fast_with_exit_3(self):
        code, data, _ = self.run_cli("001", "NO-SUCH-JOB", "wait", "--timeout", "30", "--ack-timeout", "5")
        self.assertEqual(code, 3)
        self.assertFalse(data["ok"])
        self.assertEqual(data["error_code"], "JOB_NOT_FOUND")
        self.assertFalse(data["retryable"])
        self.assertEqual(data["stage"], "missing")

    def test_corrupted_trailing_line_fails_probe_and_wait_with_exit_3(self):
        code, _, _ = self.run_cli("001", "JOB-CORRUPT", "requested", "Valid first line")
        self.assertEqual(code, 0)

        log_file = self.handoff_dir / "progress.jsonl"
        with log_file.open("ab") as f:
            f.write(b'{"project":"001","job":"JOB-CORRUPT","seq":2,"stage":"recei')

        code, pdata, _ = self.run_cli("001", "INIT", "probe")
        self.assertEqual(code, 3)
        self.assertFalse(pdata["ok"])
        self.assertEqual(pdata["error_code"], "LOG_CORRUPTED")
        self.assertFalse(pdata["retryable"])

        code, wdata, _ = self.run_cli("001", "JOB-CORRUPT", "wait", "--ack-timeout", "0.2", "--timeout", "5")
        self.assertEqual(code, 3)
        self.assertFalse(wdata["ok"])
        self.assertEqual(wdata["error_code"], "LOG_CORRUPTED")
        self.assertFalse(wdata["retryable"])

        with log_file.open("ab") as f:
            f.write(b"\n")
        code, sdata, _ = self.run_cli("001", "JOB-CORRUPT", "status")
        self.assertEqual(code, 3)
        self.assertFalse(sdata["ok"])
        self.assertEqual(sdata["error_code"], "LOG_CORRUPTED")

    def test_synthetic_accepted_without_requested_rejected_as_log_corrupted(self):
        log_file = self.handoff_dir / "progress.jsonl"
        bad_row = {
            "project": "001",
            "job": "JOB-SYN",
            "seq": 1,
            "at": "2026-12-31T10:00:00+08:00",
            "stage": "accepted",
            "text": "Jumped straight to accepted",
        }
        log_file.write_text(json.dumps(bad_row, ensure_ascii=False) + "\n", encoding="utf-8")

        for args in (
            ("001", "INIT", "probe"),
            ("001", "JOB-SYN", "status"),
            ("001", "JOB-SYN", "wait", "--timeout", "1"),
        ):
            code, data, _ = self.run_cli(*args)
            self.assertEqual(code, 3)
            self.assertFalse(data["ok"])
            self.assertEqual(data["error_code"], "LOG_CORRUPTED")

    def test_missing_required_fields_rejected_without_dirty_append(self):
        log_file = self.handoff_dir / "progress.jsonl"
        bad_row = {
            "project": "001",
            "job": "JOB-MISSING",
            "seq": 1,
            "stage": "requested",
            # Missing both 'at' and 'text'
        }
        original = json.dumps(bad_row, ensure_ascii=False) + "\n"
        log_file.write_text(original, encoding="utf-8")

        code, pdata, _ = self.run_cli("001", "INIT", "probe")
        self.assertEqual(code, 3)
        self.assertEqual(pdata["error_code"], "LOG_CORRUPTED")

        # Attempting to append received must fail BEFORE writing anything to disk.
        code, rdata, _ = self.run_cli("001", "JOB-MISSING", "received", "Should not write")
        self.assertEqual(code, 3)
        self.assertEqual(rdata["error_code"], "LOG_CORRUPTED")
        self.assertEqual(log_file.read_text(encoding="utf-8"), original)

    def test_done_without_checks_and_illegal_transition_rejected_as_log_corrupted(self):
        log_file = self.handoff_dir / "progress.jsonl"
        # Case A: done without checks
        rows_a = [
            {"project": "001", "job": "JOB-D", "seq": 1, "at": "2026-12-31T10:00:00+08:00", "stage": "requested", "text": "Do X"},
            {"project": "001", "job": "JOB-D", "seq": 2, "at": "2026-12-31T10:00:10+08:00", "stage": "received", "text": "Got X"},
            {"project": "001", "job": "JOB-D", "seq": 3, "at": "2026-12-31T10:01:00+08:00", "stage": "done", "text": "Done X"},
        ]
        log_file.write_text("\n".join(json.dumps(r) for r in rows_a) + "\n", encoding="utf-8")
        code, data, _ = self.run_cli("001", "INIT", "probe")
        self.assertEqual(code, 3)
        self.assertEqual(data["error_code"], "LOG_CORRUPTED")

        # Case B: requested -> done skipping received
        rows_b = [
            {"project": "001", "job": "JOB-E", "seq": 1, "at": "2026-12-31T10:00:00+08:00", "stage": "requested", "text": "Do Y"},
            {"project": "001", "job": "JOB-E", "seq": 2, "at": "2026-12-31T10:01:00+08:00", "stage": "done", "text": "Done Y", "checks": "ok"},
        ]
        log_file.write_text("\n".join(json.dumps(r) for r in rows_b) + "\n", encoding="utf-8")
        code, data, _ = self.run_cli("001", "INIT", "probe")
        self.assertEqual(code, 3)
        self.assertEqual(data["error_code"], "LOG_CORRUPTED")

        # Case C: two overlapping active jobs
        rows_c = [
            {"project": "001", "job": "JOB-1", "seq": 1, "at": "2026-12-31T10:00:00+08:00", "stage": "requested", "text": "Job 1"},
            {"project": "001", "job": "JOB-2", "seq": 2, "at": "2026-12-31T10:00:05+08:00", "stage": "requested", "text": "Job 2"},
        ]
        log_file.write_text("\n".join(json.dumps(r) for r in rows_c) + "\n", encoding="utf-8")
        code, data, _ = self.run_cli("001", "INIT", "probe")
        self.assertEqual(code, 3)
        self.assertEqual(data["error_code"], "LOG_CORRUPTED")

    def test_resume_command_across_lifecycle_and_rework_count(self):
        # Empty log -> dispatch_next, can_dispatch=True
        code, data, _ = self.run_cli("001", "AUTO", "resume")
        self.assertEqual(code, 0)
        self.assertTrue(data["ok"])
        self.assertIsNone(data["job"])
        self.assertEqual(data["stage"], "empty")
        self.assertEqual(data["next_action"], "dispatch_next")
        self.assertTrue(data["can_dispatch"])

        # requested -> wait_or_wake, can_dispatch=False
        self.run_cli("001", "FEAT-1", "requested", "Build feature", "--checks", "All tests green")
        code, data, _ = self.run_cli("001", "AUTO", "resume")
        self.assertEqual(code, 0)
        self.assertEqual(data["job"], "FEAT-1")
        self.assertEqual(data["stage"], "requested")
        self.assertEqual(data["next_action"], "wait_or_wake")
        self.assertFalse(data["can_dispatch"])
        self.assertEqual(data["original_checks"], "All tests green")

        # received -> wait
        self.run_cli("001", "FEAT-1", "received", "Started")
        code, data, _ = self.run_cli("001", "AUTO", "resume")
        self.assertEqual(data["next_action"], "wait")
        self.assertFalse(data["can_dispatch"])

        # done -> review (unified can_dispatch=False across probe, resume, and requested!)
        self.run_cli("001", "FEAT-1", "done", "Done feature", "--checks", "10 passed", "--files", "a.py")
        code, data, _ = self.run_cli("001", "AUTO", "resume")
        self.assertEqual(data["stage"], "done")
        self.assertEqual(data["root_job"], "FEAT-1")
        self.assertEqual(data["next_action"], "review")
        self.assertFalse(data["can_dispatch"])
        self.assertEqual(data["summary"], "Done feature")
        self.assertEqual(data["delivery_checks"], "10 passed")
        self.assertEqual(data["review_checks"], "")
        self.assertEqual(data["failure_count"], 0)
        self.assertEqual(data["rework_attempts"], 0)

        # probe and requested MUST agree with resume while FEAT-1 is still awaiting review (done).
        code, pdata, _ = self.run_cli("001", "INIT", "probe")
        self.assertEqual(code, 0)
        self.assertFalse(pdata["can_dispatch"])
        self.assertEqual(pdata["pending_review_jobs"], [{"job": "FEAT-1", "stage": "done"}])

        code, blocked, _ = self.run_cli("001", "FEAT-2", "requested", "Try skipping review of FEAT-1")
        self.assertEqual(code, 3)
        self.assertEqual(blocked["error_code"], "ACTIVE_JOB_EXISTS")

        # Original job FEAT-1 fails review -> failure_count=1, rework_attempts=0, allow 1st rework FEAT-1-FIX1
        self.run_cli("001", "FEAT-1", "changes", "Fix edge case", "--checks", "Edge test failed")
        code, data, _ = self.run_cli("001", "AUTO", "resume")
        self.assertEqual(data["stage"], "changes")
        self.assertEqual(data["next_action"], "rework")
        self.assertEqual(data["failure_count"], 1)
        self.assertEqual(data["rework_attempts"], 0)
        self.assertTrue(data["auto_rework_allowed"])
        self.assertEqual(data["suggested_rework_job"], "FEAT-1-FIX1")
        self.assertEqual(data["delivery_checks"], "10 passed")
        self.assertEqual(data["review_checks"], "Edge test failed")
        self.assertTrue(data["can_dispatch"])

        # 1st rework FEAT-1-FIX1 fails -> failure_count=2, rework_attempts=1, allow 2nd rework FEAT-1-FIX2
        self.run_cli("001", "FEAT-1-FIX1", "requested", "Fix edge case 1", "--checks", "11 passed")
        self.run_cli("001", "FEAT-1-FIX1", "received", "Fixing 1")
        self.run_cli("001", "FEAT-1-FIX1", "done", "Fixed 1", "--checks", "11 passed")
        self.run_cli("001", "FEAT-1-FIX1", "changes", "Still failing")
        code, data, _ = self.run_cli("001", "AUTO", "resume")
        self.assertEqual(data["failure_count"], 2)
        self.assertEqual(data["rework_attempts"], 1)
        self.assertTrue(data["auto_rework_allowed"])
        self.assertEqual(data["next_action"], "rework")
        self.assertEqual(data["suggested_rework_job"], "FEAT-1-FIX2")

        # 2nd rework (even with nested suffix FEAT-1-FIX1-FIX1) fails -> rework_attempts=2 -> pause_for_user!
        self.run_cli("001", "FEAT-1-FIX1-FIX1", "requested", "Fix edge case 2", "--checks", "11 passed")
        self.run_cli("001", "FEAT-1-FIX1-FIX1", "received", "Fixing 2")
        self.run_cli("001", "FEAT-1-FIX1-FIX1", "done", "Fixed 2", "--checks", "11 passed")
        self.run_cli("001", "FEAT-1-FIX1-FIX1", "changes", "Third failure")
        code, data, _ = self.run_cli("001", "AUTO", "resume")
        self.assertEqual(data["root_job"], "FEAT-1")
        self.assertEqual(data["failure_count"], 3)
        self.assertEqual(data["rework_attempts"], 2)
        self.assertFalse(data["auto_rework_allowed"])
        self.assertFalse(data["auto_dispatch_allowed"])
        self.assertEqual(data["next_action"], "pause_for_user")
        self.assertNotIn("suggested_rework_job", data)

        # Verify explicit escape hatch: done -> cancelled allows moving on cleanly.
        self.run_cli("001", "FEAT-1-FIX3", "requested", "Final attempt", "--checks", "11 passed")
        self.run_cli("001", "FEAT-1-FIX3", "received", "Working")
        self.run_cli("001", "FEAT-1-FIX3", "done", "Delivered", "--checks", "11 passed")
        code, cdata, _ = self.run_cli("001", "FEAT-1-FIX3", "cancelled", "User skipped review")
        self.assertEqual(code, 0)
        self.assertEqual(cdata["stage"], "cancelled")
        code, data, _ = self.run_cli("001", "AUTO", "resume")
        self.assertEqual(data["stage"], "cancelled")
        self.assertEqual(data["next_action"], "stopped")
        self.assertTrue(data["can_dispatch"])

    def test_stage_non_string_returns_log_corrupted_and_long_rework_id_fits_64_chars(self):
        # Non-string stage (list) must raise LOG_CORRUPTED, not INTERNAL_ERROR (unhashable TypeError).
        log_file = self.handoff_dir / "progress.jsonl"
        bad_row = {
            "project": "001",
            "job": "JOB-TYPE",
            "seq": 1,
            "at": "2026-12-31T10:00:00+08:00",
            "stage": ["requested"],
            "text": "Bad stage type",
        }
        log_file.write_text(json.dumps(bad_row) + "\n", encoding="utf-8")
        code, data, _ = self.run_cli("001", "INIT", "probe")
        self.assertEqual(code, 3)
        self.assertEqual(data["error_code"], "LOG_CORRUPTED")

        # 60-char job ID rework suggestion must stay <= 64 chars and be accepted by requested.
        log_file.unlink()
        long_job = "J" * 60
        self.run_cli("001", long_job, "requested", "Long job", "--checks", "ok")
        self.run_cli("001", long_job, "received", "Got it")
        self.run_cli("001", long_job, "done", "Done", "--checks", "ok")
        self.run_cli("001", long_job, "changes", "Fix")
        code, rdata, _ = self.run_cli("001", "AUTO", "resume")
        self.assertEqual(code, 0)
        rework_id = rdata["suggested_rework_job"]
        self.assertLessEqual(len(rework_id), 64)
        self.assertTrue(rework_id.endswith("-FIX1"))
        code, req, _ = self.run_cli("001", rework_id, "requested", "Rework long job", "--checks", "ok")
        self.assertEqual(code, 0)
        self.assertTrue(req["ok"])
        self.run_cli("001", rework_id, "received", "Got rework")
        self.run_cli("001", rework_id, "done", "Done rework", "--checks", "ok")
        self.run_cli("001", rework_id, "changes", "Still failing")
        code, rdata2, _ = self.run_cli("001", "AUTO", "resume")
        self.assertEqual(code, 0)
        self.assertEqual(rdata2["root_job"], long_job)
        self.assertEqual(rdata2["failure_count"], 2)
        self.assertEqual(rdata2["rework_attempts"], 1)

    def test_optional_archive_task_flag_and_legacy_done_overlap_replay(self):
        # Missing current_task.md with --archive-task must fail fast with TASK_FILE_NOT_FOUND (no dirty requested).
        code, err, _ = self.run_cli("001", "JOB-MISS", "requested", "Missing brief", "--checks", "ok", "--archive-task")
        self.assertEqual(code, 3)
        self.assertEqual(err["error_code"], "TASK_FILE_NOT_FOUND")
        self.assertFalse((self.handoff_dir / "progress.jsonl").exists())

        # Without --archive-task, archive/ directory is NOT created.
        task_md = self.workspace / "tmp" / "current_task.md"
        task_md.write_text("# Task Brief\nFull spec details here.\n", encoding="utf-8")
        code, data, _ = self.run_cli("001", "JOB-NOARCH", "requested", "No archive", "--checks", "ok")
        self.assertEqual(code, 0)
        self.assertNotIn("task_archive", data)
        self.assertFalse((self.handoff_dir / "archive").exists())
        self.run_cli("001", "JOB-NOARCH", "cancelled", "Done testing")

        # With --archive-task, seq-prefixed archive prevents Windows case-collision overwrite (Demo vs demo).
        task_md.write_text("first brief", encoding="utf-8")
        code, d1, _ = self.run_cli("001", "Demo", "requested", "With archive 1", "--checks", "ok", "--archive-task")
        self.assertEqual(code, 0)
        self.assertTrue(d1["task_archive"].startswith("archive/"))
        self.run_cli("001", "Demo", "cancelled", "Stop 1")

        task_md.write_text("second brief", encoding="utf-8")
        code, d2, _ = self.run_cli("001", "demo", "requested", "With archive 2", "--checks", "ok", "--archive-task")
        self.assertEqual(code, 0)
        self.assertNotEqual(d1["task_archive"], d2["task_archive"])
        self.assertEqual((self.handoff_dir / d1["task_archive"]).read_text(encoding="utf-8"), "first brief")
        self.assertEqual((self.handoff_dir / d2["task_archive"]).read_text(encoding="utf-8"), "second brief")

        # Legacy log where A=done and B=running prioritizes active B while listing A as pending_review.
        legacy_rows = [
            {"project": "001", "job": "OLD-A", "seq": 1, "at": "2026-12-31T10:00:00+08:00", "stage": "requested", "text": "A"},
            {"project": "001", "job": "OLD-A", "seq": 2, "at": "2026-12-31T10:01:00+08:00", "stage": "received", "text": "A"},
            {"project": "001", "job": "OLD-A", "seq": 3, "at": "2026-12-31T10:02:00+08:00", "stage": "done", "text": "A", "checks": "ok"},
            {"project": "001", "job": "OLD-B", "seq": 4, "at": "2026-12-31T10:03:00+08:00", "stage": "requested", "text": "B"},
            {"project": "001", "job": "OLD-B", "seq": 5, "at": "2026-12-31T10:04:00+08:00", "stage": "received", "text": "B"},
            {"project": "001", "job": "OLD-B", "seq": 6, "at": "2026-12-31T10:05:00+08:00", "stage": "running", "text": "B"},
        ]
        (self.handoff_dir / "progress.jsonl").write_text("\n".join(json.dumps(r) for r in legacy_rows) + "\n", encoding="utf-8")
        code, rdata, _ = self.run_cli("001", "AUTO", "resume")
        self.assertEqual(code, 0)
        self.assertEqual(rdata["job"], "OLD-B")
        self.assertEqual(rdata["next_action"], "wait")
        self.assertEqual(rdata["pending_review_jobs"], [{"job": "OLD-A", "stage": "done"}])

    def test_shared_long_prefix_literal_fix_and_archive_rollback(self):
        # 1) Literal '-FIX' primary job keeps itself as root_job with rework_attempts=0.
        self.run_cli("001", "UI-FIX", "requested", "Fix UI", "--checks", "ok")
        self.run_cli("001", "UI-FIX", "received", "Got it")
        self.run_cli("001", "UI-FIX", "done", "Done", "--checks", "ok")
        self.run_cli("001", "UI-FIX", "changes", "Need polish")
        code, r, _ = self.run_cli("001", "AUTO", "resume")
        self.assertEqual(code, 0)
        self.assertEqual((r["root_job"], r["rework_attempts"]), ("UI-FIX", 0))

        # 2) Two 60-char jobs sharing a 59-char prefix do not collide on rework IDs.
        prefix = "J" * 59
        for suffix in ("A", "B"):
            j = prefix + suffix
            self.run_cli("001", j, "requested", "Long", "--checks", "ok")
            self.run_cli("001", j, "received", "Start")
            self.run_cli("001", j, "done", "Done", "--checks", "ok")
            self.run_cli("001", j, "changes", "Fix")
            rw = self.run_cli("001", "AUTO", "resume")[1]["suggested_rework_job"]
            if suffix == "A":
                first_rw = rw
            else:
                self.assertNotEqual(rw, first_rw)
            self.run_cli("001", rw, "requested", "Rework", "--checks", "ok")
            self.run_cli("001", rw, "received", "Start")
            self.run_cli("001", rw, "done", "Done", "--checks", "ok")
            self.run_cli("001", rw, "accepted", "OK", "--checks", "ok")
        self.assertEqual(self.run_cli("001", "AUTO", "resume")[1]["root_job"], prefix + "B")

    def test_default_thread_binding_returned_by_probe_and_resume(self):
        bound_uuid = "019a0000-0000-7000-8000-000000000042"
        src = self.script.read_text(encoding="utf-8")
        self.script.write_text(
            src.replace('DEFAULT_THREAD = ""', f'DEFAULT_THREAD = "{bound_uuid}"', 1),
            encoding="utf-8",
        )
        code, pdata, _ = self.run_cli("001", "INIT", "probe")
        self.assertEqual(code, 0)
        self.assertEqual(pdata["thread_id"], bound_uuid)

        code, rdata, _ = self.run_cli("001", "AUTO", "resume")
        self.assertEqual(code, 0)
        self.assertEqual(rdata["thread_id"], bound_uuid)

    def test_archive_kept_if_fsync_fails_after_log_persisted(self):
        spec = importlib.util.spec_from_file_location("task_log_fsync_test", self.script)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        (self.workspace / "tmp" / "current_task.md").write_text("important brief", encoding="utf-8")

        with mock.patch.object(mod.os, "fsync", side_effect=OSError("simulated fsync error")):
            with self.assertRaises(OSError):
                mod.record(
                    self.handoff_dir,
                    "JOB-FSYNC",
                    "requested",
                    "Persisted before fsync",
                    project="001",
                    archive_task=True,
                )

        # Log row was persisted, so the referenced archive file MUST NOT be deleted.
        rows = mod.events(self.handoff_dir, project="001")
        self.assertEqual(len(rows), 1)
        arch = self.handoff_dir / rows[0]["task_archive"]
        self.assertTrue(arch.exists())
        self.assertEqual(arch.read_text(encoding="utf-8"), "important brief")

    def test_blocked_stage_wakes_wait_immediately_and_resumes_cleanly(self):
        self.run_cli("001", "JOB-BLK", "requested", "Run check", "--checks", "check passes")
        self.run_cli("001", "JOB-BLK", "received", "Inspecting")
        code, bdata, _ = self.run_cli("001", "JOB-BLK", "blocked", "Spec conflict: option 1 vs option 2")
        self.assertEqual(code, 0)
        self.assertEqual(bdata["stage"], "blocked")

        # wait must wake immediately with exit code 5 (TASK_BLOCKED), NOT wait until timeout.
        code, wdata, _ = self.run_cli("001", "JOB-BLK", "wait", "--timeout", "30", "--ack-timeout", "5")
        self.assertEqual(code, 5)
        self.assertFalse(wdata["ok"])
        self.assertEqual(wdata["error_code"], "TASK_BLOCKED")
        self.assertTrue(wdata["blocked"])
        self.assertTrue(wdata["retryable"])

        # resume reports next_action=unblock and blocks new dispatches.
        code, rdata, _ = self.run_cli("001", "AUTO", "resume")
        self.assertEqual(code, 0)
        self.assertEqual(rdata["stage"], "blocked")
        self.assertEqual(rdata["next_action"], "unblock")
        self.assertFalse(rdata["can_dispatch"])
        self.assertFalse(rdata["auto_dispatch_allowed"])

        # After user resolves conflict, Codex resumes directly via blocked -> running -> done.
        code, _, _ = self.run_cli("001", "JOB-BLK", "running", "User chose option 2, continuing")
        self.assertEqual(code, 0)
        code, _, _ = self.run_cli("001", "JOB-BLK", "done", "Finished with option 2", "--checks", "all green")
        self.assertEqual(code, 0)
        code, wdone, _ = self.run_cli("001", "JOB-BLK", "wait", "--timeout", "1")
        self.assertEqual(code, 0)
        self.assertEqual(wdone["stage"], "done")

    def test_wait_skips_reparsing_when_file_stat_unchanged_and_wakes_on_update(self):
        self.run_cli("001", "JOB-CACHE", "requested", "Check wait cache")
        self.run_cli("001", "JOB-CACHE", "received", "Working")

        spec = importlib.util.spec_from_file_location("task_log_under_test", self.script)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        call_count = 0
        orig_events = mod.events

        def counting_events(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            return orig_events(*args, **kwargs)

        # Case 1: Multiple polls while file does not change -> events() called ONLY once.
        with mock.patch.object(mod, "events", side_effect=counting_events):
            res, code = mod.wait(self.handoff_dir, "JOB-CACHE", "001", timeout=0.25, interval=0.04, ack_timeout=1)
        self.assertEqual(code, 2)
        self.assertEqual(res["error_code"], "WAIT_TIMEOUT")
        self.assertEqual(call_count, 1)

        # Case 2: File updated mid-wait -> fingerprint changes, re-parses and returns exit 0.
        call_count = 0

        def mark_done_soon():
            time.sleep(0.12)
            self.run_cli("001", "JOB-CACHE", "done", "Finished", "--checks", "ok")

        t = threading.Thread(target=mark_done_soon, daemon=True)
        t.start()
        with mock.patch.object(mod, "events", side_effect=counting_events):
            res, code = mod.wait(self.handoff_dir, "JOB-CACHE", "001", timeout=2.0, interval=0.03, ack_timeout=1)
        t.join(timeout=2)
        self.assertEqual(code, 0)
        self.assertEqual(res["stage"], "done")
        # Only initial parse + post-update parse (2 calls instead of ~5+ polls).
        self.assertLessEqual(call_count, 3)


if __name__ == "__main__":
    unittest.main()
