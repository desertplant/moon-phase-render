"""Exercise live output, silent modes, quiet periods and child cleanup."""

import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

from moon_phase_render import api, progress


class ProgressTests(unittest.TestCase):
    def test_instant_transfer_reports_completion_without_rate_or_eta(self):
        log = io.StringIO()
        with patch.object(progress.time, "monotonic", return_value=42):
            with progress.Activity(log, "Downloading map") as activity:
                activity.advance(128, 128, transfer=True)
        self.assertIn("[####################] 100.0%", log.getvalue())
        self.assertIn("Done: Downloading map", log.getvalue())
        self.assertNotIn("MiB/s", log.getvalue())
        self.assertNotIn("ETA", log.getvalue())

    def test_idle_operation_reports_elapsed_time_and_stops_on_exit(self):
        heartbeat = threading.Event()

        class Log(io.StringIO):
            def write(self, text):
                if "Still working:" in text:
                    heartbeat.set()
                return super().write(text)

        log = Log()
        with patch.object(progress, "HEARTBEAT_SECONDS", .02):
            with progress.Activity(log, "Waiting for map server") as activity:
                self.assertTrue(heartbeat.wait(2), "no heartbeat while operation was blocked")
            self.assertFalse(activity._thread.is_alive())
        self.assertIn("Waiting for map server", log.getvalue())
        self.assertIn("since last update", log.getvalue())

    def test_failure_and_interruption_stop_heartbeat_without_success_message(self):
        for error, expected in ((RuntimeError("failure"), "Failed:"), (KeyboardInterrupt(), "Interrupted:")):
            log = io.StringIO()
            with self.subTest(error=type(error)), self.assertRaises(type(error)):
                with progress.Activity(log, "Reading map") as activity:
                    raise error
            self.assertFalse(activity._thread.is_alive())
            self.assertIn(expected, log.getvalue())
            self.assertNotIn("Done:", log.getvalue())

    def test_child_output_reaches_text_stream_before_child_finishes(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "received-output"

            class LiveLog(io.StringIO):
                def write(self, text):
                    if text == "first stage":
                        marker.touch()
                    return super().write(text)

            script = ("import pathlib, sys, time\n"
                      "marker = pathlib.Path(sys.argv[1])\n"
                      "print('first stage', flush=True)\n"
                      "deadline = time.monotonic() + 2\n"
                      "while not marker.exists() and time.monotonic() < deadline:\n"
                      "    time.sleep(.01)\n"
                      "print('second stage', file=sys.stderr, flush=True)\n"
                      "sys.exit(0 if marker.exists() else 1)\n")
            log = LiveLog()
            api._run_blender([sys.executable, "-c", script, str(marker)], log=log, env=os.environ.copy())
            self.assertIn("first stage", log.getvalue())
            self.assertIn("second stage", log.getvalue())

    def test_silent_child_still_emits_heartbeat(self):
        log = io.StringIO()
        with patch.object(progress, "HEARTBEAT_SECONDS", .02):
            api._run_blender([sys.executable, "-c", "import time; time.sleep(.15)"],
                             log=log, env=os.environ.copy())
        self.assertIn("Still working: Blender", log.getvalue())

    def test_quiet_child_failure_retains_bounded_diagnostic_tail(self):
        script = "import sys; print('x' * 6000, flush=True); print('useful diagnostic', file=sys.stderr); sys.exit(7)"
        with self.assertRaises(subprocess.CalledProcessError) as caught:
            api._run_blender([sys.executable, "-c", script], log=None, env=os.environ.copy())
        self.assertEqual(caught.exception.returncode, 7)
        self.assertIn("useful diagnostic", caught.exception.stdout)
        self.assertLessEqual(len(caught.exception.stdout), 3000)

    def test_interruption_terminates_then_kills_unresponsive_child(self):
        class InterruptedOutput(io.StringIO):
            def __next__(self):
                raise KeyboardInterrupt

        child = MagicMock()
        child.stdout = InterruptedOutput()
        child.poll.return_value = None
        child.wait.side_effect = [subprocess.TimeoutExpired("blender", 5), -9]
        with patch.object(api.subprocess, "Popen", return_value=child):
            with self.assertRaises(KeyboardInterrupt):
                api._run_blender(["blender"], log=None, env={})
        child.terminate.assert_called_once()
        child.kill.assert_called_once()
        self.assertTrue(child.stdout.closed)


if __name__ == "__main__":
    unittest.main()
