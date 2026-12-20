"""Unit and integration tests for bounded jobs, CPU-block guards, flock cancellation, and watch validation."""
import fcntl
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import job_limits


class JobLimitsUnit(unittest.TestCase):
    def test_memory_parsing(self):
        self.assertEqual(job_limits.memory("128M"), 128 * 1024**2)
        self.assertEqual(job_limits.memory("2G"), 2 * 1024**3)
        self.assertEqual(job_limits.memory("1024"), 1024)
        with self.assertRaises(Exception):
            job_limits.memory("0M")
        with self.assertRaises(Exception):
            job_limits.memory("abc")

    def test_allowed_cpus_partitioning_cannot_be_widened(self):
        class Args:
            def __init__(self, cpus=None, allowed_cpus=None, mem=None, wall=None):
                self.cpus = cpus
                self.allowed_cpus = allowed_cpus
                self.mem = mem
                self.wall = wall

        a = Args(cpus=None, mem=128 * 1024**2, wall=10)
        self.assertTrue(job_limits.validate(a, allowed_cpus="0-3"))
        self.assertEqual(a.cpus, "0-3")

        # Narrowing inside configured block is permitted
        b = Args(cpus="1-2", allowed_cpus="0-2", mem=128 * 1024**2, wall=10)
        self.assertTrue(job_limits.validate(b, allowed_cpus="0-3"))

        # Widening via CLI --allowed-cpus beyond configured block must fail
        c = Args(cpus="5", allowed_cpus="4-6", mem=128 * 1024**2, wall=10)
        with self.assertRaises(SystemExit):
            job_limits.validate(c, allowed_cpus="0-3")

        d = Args(cpus="4-9", mem=128 * 1024**2, wall=10)
        with self.assertRaises(SystemExit):
            job_limits.validate(d, allowed_cpus="0-3")


class BoundedJobsIntegration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.runner = TOOLS / "jobs.py"

    def run_jobs(self, action, name, *args, expected=0):
        res = subprocess.run(
            [sys.executable, str(self.runner), "--host", "", "--root", str(self.root), action, name, *args],
            capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(res.returncode, expected, res.stdout + res.stderr)
        return res.stdout

    def test_wall_limit(self):
        start = time.monotonic()
        self.run_jobs("submit", "walltest", "--wall", "2", "--", "sleep", "30")
        out = self.run_jobs("wait", "walltest", "--every", ".2", "--timeout", "10", expected=1)
        self.assertIn("reason=killed:wall", out)
        self.assertGreaterEqual(time.monotonic() - start, 1.8)
        self.assertEqual((self.root / "walltest/reason").read_text().strip(), "killed:wall")

    def test_kill_detached_tree(self):
        script = (
            "import subprocess, sys, time\n"
            "p = subprocess.Popen([sys.executable, '-c', "
            "'import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); time.sleep(20)'], start_new_session=True)\n"
            "print(p.pid, flush=True)\n"
            "time.sleep(20)\n"
        )
        self.run_jobs("submit", "killtest", "--wall", "15", "--", sys.executable, "-c", script)
        log = self.root / "killtest/log"
        deadline = time.monotonic() + 5
        while (not log.exists() or not log.read_text().strip()) and time.monotonic() < deadline:
            time.sleep(0.05)
        pid = int(log.read_text().splitlines()[0])
        os.kill(pid, 0)
        self.assertIn("killed:user", self.run_jobs("kill", "killtest"))
        self.assertIn("reason=killed:user", self.run_jobs("status", "killtest"))
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_exit_codes_and_reasons(self):
        for code, reason in ((0, "ok"), (7, "exit:7")):
            name = "exit%d" % code
            self.run_jobs("submit", name, "--mem", "128M", "--wall", "10", "--", "exit %d" % code)
            out = self.run_jobs("wait", name, "--every", ".2", "--timeout", "10", expected=int(bool(code)))
            self.assertIn("reason=" + reason, out)
            self.assertIn("reason=" + reason, self.run_jobs("status", name))

    def test_lock_serializes_concurrent_jobs_across_workdirs(self):
        lockfile = self.root / "build.lock"
        trace = self.root / "trace.log"
        d1, d2 = self.root / "wt1", self.root / "wt2"
        d1.mkdir(); d2.mkdir()
        cmd = (
            "import time, pathlib; p = pathlib.Path(%r); "
            "p.open('a').write('START ' + %r + '\\n'); time.sleep(0.6); "
            "p.open('a').write('END ' + %r + '\\n')"
        )
        self.run_jobs("submit", "lk1", "--dir", str(d1), "--wall", "10", "--lock", str(lockfile), "--",
                      sys.executable, "-c", cmd % (str(trace), "A", "A"))
        self.run_jobs("submit", "lk2", "--dir", str(d2), "--wall", "10", "--lock", str(lockfile), "--",
                      sys.executable, "-c", cmd % (str(trace), "B", "B"))
        self.run_jobs("wait", "lk1", "--every", ".1", "--timeout", "10")
        self.run_jobs("wait", "lk2", "--every", ".1", "--timeout", "10")
        lines = trace.read_text().splitlines()
        self.assertEqual(len(lines), 4, lines)
        self.assertEqual(lines[0].split()[1], lines[1].split()[1], lines)
        self.assertEqual(lines[2].split()[1], lines[3].split()[1], lines)

    def test_stopped_or_expired_queued_lock_never_dispatches(self):
        lockfile = self.root / "busy.lock"
        marker = self.root / "should-not-exist"
        with open(lockfile, "w") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            # Case 1: stopped while waiting on lock
            self.run_jobs("submit", "late-stop", "--wall", "10", "--lock", str(lockfile), "--",
                          "touch", str(marker))
            time.sleep(0.3)
            self.run_jobs("kill", "late-stop")
            # Case 2: wall timeout expires while waiting on lock
            self.run_jobs("submit", "late-wall", "--wall", "1", "--lock", str(lockfile), "--",
                          "touch", str(marker))
            out_wall = self.run_jobs("wait", "late-wall", "--every", ".1", "--timeout", "6", expected=1)
            self.assertIn("reason=killed:wall", out_wall)
        out_stop = self.run_jobs("wait", "late-stop", "--every", ".1", "--timeout", "5", expected=1)
        self.assertIn("reason=killed:user", out_stop)
        self.assertFalse(marker.exists(), "stopped or expired queued job must never execute")

    def test_watch_rejects_invalid_job_name_synchronously(self):
        res = subprocess.run(
            [sys.executable, str(self.runner), "--host", "", "--root", str(self.root),
             "watch", "bad name", "--then", "true"],
            capture_output=True, text=True, timeout=10,
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertFalse(list(self.root.glob("watch-*")))


if __name__ == "__main__":
    unittest.main()
