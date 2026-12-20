"""Small Windows subprocesses. No release code, native executable or design runs."""
from contextlib import chdir
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import release_workers


WORKER = """
from pathlib import Path
import os, subprocess, sys, time
name = sys.argv[1]
Path(name).write_text(str(os.getpid()))
if os.environ["CASE"] == "delivery":
    if name == "delivery":
        for n in range(200):
            if all(Path(k).is_file() and Path(k).stat().st_size for k in ("grandchild","features","history")):
                print("delivery failed", flush=True)
                raise SystemExit(23)
            time.sleep(.01)
        raise SystemExit(19)
    if name == "primary":
        child = subprocess.Popen([sys.executable, "-B", "-c",
            "import os,time,pathlib;pathlib.Path('grandchild').write_text(str(os.getpid()));time.sleep(8)"])
        Path("grandchild-launcher").write_text(str(child.pid))
    time.sleep(8)
elif name == "primary":
    Path("run/results/project68/cold").mkdir(parents=True)
"""


@unittest.skipUnless(os.name == "nt", "Windows Job Objects")
class ReleaseWorkers(unittest.TestCase):
    def setUp(self):
        with patch.dict(sys.modules, verify_047=SimpleNamespace()):
            import pipeline_047 as pipeline
        self.pipeline = pipeline
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        loc = chdir(tmp.name)
        loc.__enter__()
        self.addCleanup(loc.__exit__, None, None, None)
        self.runner = Path("experiments/release_058.py")
        self.runner.parent.mkdir()
        self.runner.write_text(WORKER, encoding="utf-8")
        self.gate = Mock()

    def probe(self, scenario):
        with patch.object(self.pipeline, "EXE", self.runner), patch.dict(os.environ, CASE=scenario):
            self.pipeline.run(Path("run"), "0.68.0", self.runner.name, self.gate, groups=([0], [1]))

    def test_delivery_stops_its_lanes_only(self):
        import psutil
        with subprocess.Popen([sys.executable, "-B", "-c", "input()"], stdin=subprocess.PIPE) as witness:
            try:
                started = time.perf_counter()
                with self.assertRaisesRegex(RuntimeError, "aborted at delivery"):
                    self.probe("delivery")
                elapsed = time.perf_counter() - started
                failed = json.loads(Path("run/release_failure.json").read_bytes())
                self.assertEqual((failed["failed"], failed["exit_code"]), ("delivery", 23))
                self.assertIn("delivery failed", Path("run/delivery.log").read_text())
                self.assertFalse(Path("run/results/release_schedule.json").exists())
                for n in ("precision", "matrices", "peers", "ports"):
                    self.assertFalse(Path(n).exists() or Path("run", n+".log").exists())
                self.gate.assert_not_called()
                self.assertLess(elapsed, 6)
                self.assertEqual(set(failed["owners"]), {"features", "history", "primary", "delivery"})
                for task, item in failed["owners"].items():
                    self.assertEqual(item["worker"], int(Path(task).read_text()))
                    if os.getenv("EXPECT_REDIRECTOR") == "1":
                        self.assertNotEqual(item["worker"], item["launcher"])
                    self.assertFalse(psutil.pid_exists(item["launcher"]))
                for name in ("features", "history", "primary", "grandchild", "grandchild-launcher"):
                    pid = int(Path(name).read_text())
                    for _ in range(100):
                        if not psutil.pid_exists(pid):
                            break
                        time.sleep(0.01)
                    self.assertFalse(psutil.pid_exists(pid), name)
                self.assertIsNone(witness.poll())
            finally:
                witness.communicate(b"done\n", timeout=3)

    def test_rejected_worker_has_released_its_log_before_return(self):
        # A venv launcher owns a second process that keeps the log open.
        # Simulate a handshake error while that process is waiting for EOF.
        helper = Path("delayed_exit.py")
        helper.write_text(
            "from pathlib import Path\n"
            "import sys, time\n"
            "print('invalid response', flush=True)\n"
            "if sys.stdin.buffer.read() == b'':\n"
            "    time.sleep(0.15)\n"
            "    Path('closed').write_text('no permission')\n",
            encoding="utf8",
        )
        batch = release_workers.Batch(Path("."), "probe", time.perf_counter())
        self.addCleanup(batch.close)
        output = Path("handshake.log")
        with patch.object(release_workers, "__file__", str(helper)), output.open("wb") as log:
            with self.assertRaisesRegex(RuntimeError, "missing worker identity"):
                batch.worker("probe", log, dict(os.environ))
        self.assertTrue(Path("closed").is_file())
        output.unlink()
        self.assertFalse(batch.owners)

    def test_hung_handshake_falls_back_to_the_original_process_handle(self):
        from io import BytesIO
        child = Mock(stdin=BytesIO())
        child.wait.side_effect = [subprocess.TimeoutExpired("probe", 2), 1]
        batch = release_workers.Batch(Path("."), "probe", time.perf_counter())
        self.addCleanup(batch.close)
        with patch.object(subprocess, "Popen", return_value=child), \
                patch.object(release_workers, "_wait_line", return_value=b"invalid"), \
                Path("rejected.log").open("wb") as log:
            with self.assertRaisesRegex(RuntimeError, "missing worker identity"):
                batch.worker("probe", log, {})
        self.assertTrue(child.stdin.closed)
        child.kill.assert_called_once_with()
        self.assertEqual(child.wait.call_count, 2)
        self.assertFalse(batch.owners)

    def test_success_and_legacy(self):
        self.probe("ok")
        self.gate.assert_called_once_with("0.68.0")
        self.assertFalse(Path("run/release_failure.json").exists())
        schedule = json.loads(Path("run/results/release_schedule.json").read_bytes())
        self.assertEqual([r["task"] for r in schedule["rows"]],
                         "history features delivery matrices precision ports legacy_field peers primary".split())
        with release_workers.supervise(None, "0.66.0", self.runner.name, "", None) as job:
            self.assertIsNone(job)

    def test_missing_job_precedes_execution(self):
        api = Mock()
        api.CreateJobObjectW.return_value = 1
        with patch.object(release_workers.C, "WinDLL", return_value=api):
            with self.assertRaisesRegex(RuntimeError, "release aborted"):
                self.probe("ok")
        self.assertFalse(any(Path(n).exists() for n in ("primary", "delivery", "features", "history")))
        self.gate.assert_not_called()

    def test_parent_rejects_nonmember_before_permission(self):
        with patch.object(release_workers, "_member", return_value=False), \
                self.assertRaisesRegex(RuntimeError, "release aborted"):
            self.probe("ok")
        self.assertFalse(any(Path(n).exists() for n in ("primary", "delivery", "features", "history")))
        self.gate.assert_not_called()


if __name__ == "__main__":
    unittest.main()
