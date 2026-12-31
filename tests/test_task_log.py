"""Unit tests for scripts/task_log_template.py."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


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
        self.assertEqual(data["script_version"], "1.2.0")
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


if __name__ == "__main__":
    unittest.main()
