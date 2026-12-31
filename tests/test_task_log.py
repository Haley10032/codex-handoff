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

    def test_probe_succeeds_in_workspace(self):
        code, data, _ = self.run_cli("001", "INIT", "probe")
        self.assertEqual(code, 0)
        self.assertTrue(data["writable"])
        self.assertEqual(data["project"], "001")
        self.assertEqual(Path(data["folder"]), self.handoff_dir)

    def test_full_happy_path_and_handoff_rendering(self):
        code, data, _ = self.run_cli("001", "JOB-01", "requested", "Implement feature A", "--checks", "pytest passes")
        self.assertEqual(code, 0)
        self.assertEqual(data["stage"], "requested")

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
        self.assertEqual(wait_data["stage"], "done")

        code, data, _ = self.run_cli("001", "JOB-01", "accepted", "Verified independently", "--checks", "12 passed")
        self.assertEqual(code, 0)
        self.assertEqual(data["stage"], "accepted")

        code, st, _ = self.run_cli("001", "JOB-01", "status")
        self.assertEqual(code, 0)
        self.assertEqual(st["stage"], "accepted")
        self.assertEqual(st["delivery"]["stage"], "done")

        handoff_md = (self.handoff_dir / "HANDOFF.md").read_text(encoding="utf-8")
        self.assertIn("# 001 · JOB-01", handoff_md)
        self.assertIn("Feature A implemented", handoff_md)
        self.assertIn("Verified independently", handoff_md)

    def test_guards_single_active_job_and_done_checks(self):
        code, _, _ = self.run_cli("001", "JOB-A", "requested", "Task A")
        self.assertEqual(code, 0)

        # Second active job in the same project must be blocked.
        code, err, _ = self.run_cli("001", "JOB-B", "requested", "Task B")
        self.assertEqual(code, 3)
        self.assertIn("error", err)

        # Transitioning directly from requested -> done must fail.
        code, err, _ = self.run_cli("001", "JOB-A", "done", "Skipped received", "--checks", "none")
        self.assertEqual(code, 3)
        self.assertIn("error", err)

        code, _, _ = self.run_cli("001", "JOB-A", "received", "Started")
        self.assertEqual(code, 0)

        # done without --checks must fail.
        code, err, _ = self.run_cli("001", "JOB-A", "done", "Missing checks")
        self.assertEqual(code, 3)
        self.assertIn("--checks", err["error"])

    def test_ack_timeout_triggers_only_when_requested(self):
        code, _, _ = self.run_cli("001", "JOB-ACK", "requested", "Waiting for Codex")
        self.assertEqual(code, 0)

        # Still requested -> exit code 4 with ack_timed_out=True.
        code, data, _ = self.run_cli("001", "JOB-ACK", "wait", "--ack-timeout", "0.1", "--timeout", "5")
        self.assertEqual(code, 4)
        self.assertTrue(data["ack_timed_out"])
        self.assertEqual(data["stage"], "requested")

        # Once received -> ack-timeout must NOT fire; overall timeout exits with code 2.
        code, _, _ = self.run_cli("001", "JOB-ACK", "received", "Picked up")
        self.assertEqual(code, 0)

        code, data, _ = self.run_cli("001", "JOB-ACK", "wait", "--ack-timeout", "0.05", "--timeout", "0.2")
        self.assertEqual(code, 2)
        self.assertTrue(data["timed_out"])
        self.assertNotIn("ack_timed_out", data)

    def test_failed_and_changes_exit_code_1_and_rebuild(self):
        code, _, _ = self.run_cli("001", "JOB-FAIL", "requested", "Task to fail")
        self.assertEqual(code, 0)
        code, _, _ = self.run_cli("001", "JOB-FAIL", "failed", "Build failed")
        self.assertEqual(code, 0)

        code, data, _ = self.run_cli("001", "JOB-FAIL", "wait", "--timeout", "1")
        self.assertEqual(code, 1)
        self.assertEqual(data["stage"], "failed")

        # Delete HANDOFF.md and verify rebuild restores it.
        handoff_path = self.handoff_dir / "HANDOFF.md"
        handoff_path.unlink()
        self.assertFalse(handoff_path.exists())

        code, data, _ = self.run_cli("001", "JOB-FAIL", "rebuild")
        self.assertEqual(code, 0)
        self.assertTrue(handoff_path.exists())

    def test_project_mismatch_rejected(self):
        code, _, stderr = self.run_cli("002", "JOB-X", "probe")
        self.assertNotEqual(code, 0)
        self.assertIn("001", stderr)


if __name__ == "__main__":
    unittest.main()
