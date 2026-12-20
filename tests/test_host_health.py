"""Offline unit tests for tools/host_health.py (OOM classification, PSI, sliding swap window)."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import host_health as hh


def sample(**overrides):
    base = {
        "some": 0.0,
        "full": 0.0,
        "load": 2.0,
        "available": 32 * hh.GIB,
        "out": 100,
        "used": 0,
        "count": 0,
        "boot": "boot-alpha",
    }
    base.update(overrides)
    return base


class OOMClassification(unittest.TestCase):
    def test_confined_cgroup_oom_does_not_halt_host(self):
        entries = [
            {"__CURSOR": "c1", "MESSAGE": "oom-kill:constraint=CONSTRAINT_MEMCG,nodemask=(null),cpuset=/,mems_allowed=0,oom_memcg=/user.slice/job-1.service,task_memcg=/user.slice/job-1.service,task=python3,pid=4242,uid=1000"},
            {"__CURSOR": "c2", "MESSAGE": "Memory cgroup out of memory: Killed process 4242 (python3) total-vm:2048kB"},
        ]
        events, waiting = hh.reconcile_oom(entries, before_count=0, now_count=1, bounded=True, unit_cgroup="/user.slice/other.service")
        self.assertEqual(events, [("c1", "/user.slice/job-1.service")])
        self.assertEqual(waiting, {})

    def test_confined_oom_of_own_unit_reports_killed_memory(self):
        entries = [
            {"__CURSOR": "c1", "MESSAGE": "oom-kill:constraint=CONSTRAINT_MEMCG,oom_memcg=/user.slice/job-1.service,pid=4242"},
            {"__CURSOR": "c2", "MESSAGE": "Memory cgroup out of memory: Killed process 4242 (python3)"},
        ]
        with self.assertRaises(hh.HostStop) as raised:
            hh.reconcile_oom(entries, before_count=0, now_count=1, bounded=True, unit_cgroup="/user.slice/job-1.service")
        self.assertEqual(str(raised.exception), "killed:memory")

    def test_machine_wide_oom_halts_host(self):
        entries = [
            {"__CURSOR": "c1", "MESSAGE": "oom-kill:constraint=CONSTRAINT_NONE,oom_memcg=/,pid=4242"},
            {"__CURSOR": "c2", "MESSAGE": "Out of memory: Killed process 4242 (lean)"},
        ]
        with self.assertRaises(hh.HostStop) as raised:
            hh.reconcile_oom(entries, before_count=0, now_count=1, bounded=True)
        self.assertIn("machine-wide OOM", str(raised.exception))

    def test_oom_during_uncapped_work_halts_host(self):
        entries = [
            {"__CURSOR": "c1", "MESSAGE": "oom-kill:constraint=CONSTRAINT_MEMCG,oom_memcg=/user.slice/job-1.service,pid=4242"},
            {"__CURSOR": "c2", "MESSAGE": "Memory cgroup out of memory: Killed process 4242 (python3)"},
        ]
        with self.assertRaises(hh.HostStop) as raised:
            hh.reconcile_oom(entries, before_count=0, now_count=1, bounded=False)
        self.assertIn("uncapped", str(raised.exception))

    def test_panic_and_counter_mismatch_halt_host(self):
        with self.assertRaises(hh.HostStop):
            hh.reconcile_oom([{"__CURSOR": "c1", "MESSAGE": "Kernel panic - not syncing"}], 0, 0, bounded=True)
        with self.assertRaises(hh.HostStop):
            hh.reconcile_oom([], before_count=0, now_count=1, bounded=True)

    def test_cli_classify_oom_and_invalid_json_type(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "journal.jsonl"
            p.write_text("\n".join([
                json.dumps({"__CURSOR": "c1", "MESSAGE": "oom-kill:constraint=CONSTRAINT_MEMCG,oom_memcg=/user.slice/j.service,pid=101"}),
                json.dumps({"__CURSOR": "c2", "MESSAGE": "Memory cgroup out of memory: Killed process 101 (lean)"}),
            ]) + "\n")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = hh.main(["classify-oom", "--bounded", "--before", "0", "--now", "1", str(p)])
            self.assertEqual(rc, 0)
            self.assertIn("1 confined cgroup OOM", buf.getvalue())

            bad = Path(td) / "bad.json"
            bad.write_text("[]\n")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = hh.main(["classify-oom", str(bad)])
            self.assertEqual(rc, 2)
            self.assertIn("JSON object", err.getvalue())


class SustainedThresholds(unittest.TestCase):
    def test_tiny_psi_on_capped_job_does_not_stop(self):
        mon = hh.HostHealthMonitor(sample(), hh.HealthPolicy(immediate_psi=5.0, sustained_psi=1.0, sustained_psi_intervals=6))
        for i in range(10):
            st = mon.check(10 * (i + 1), sample(some=0.18, full=0.03))
            self.assertEqual(st["psi_streak"], 0)

    def test_sustained_psi_above_threshold_stops_on_sixth_interval(self):
        mon = hh.HostHealthMonitor(sample(), hh.HealthPolicy(immediate_psi=5.0, sustained_psi=1.0, sustained_psi_intervals=6))
        for i in range(5):
            st = mon.check(10 * (i + 1), sample(some=1.5))
            self.assertEqual(st["psi_streak"], i + 1)
        with self.assertRaises(hh.HostStop) as raised:
            mon.check(60, sample(some=1.5))
        self.assertIn("sustained memory PSI", str(raised.exception))

    def test_immediate_psi_and_low_mem_stop(self):
        mon = hh.HostHealthMonitor(sample())
        with self.assertRaises(hh.HostStop):
            mon.check(10, sample(some=5.0))
        with self.assertRaises(hh.HostStop):
            mon.check(10, sample(available=11 * hh.GIB))

    def test_six_consecutive_swap_rises_stop_on_sixth(self):
        mon = hh.HostHealthMonitor(sample(), hh.HealthPolicy(max_swap_growth_bytes=64 * hh.MIB, sustained_swap_intervals=6))
        for i in range(1, 6):
            st = mon.check(i * 10, sample(used=i * hh.MIB))
            self.assertEqual(st["swap_streak"], i)
        with self.assertRaises(hh.HostStop) as raised:
            mon.check(60, sample(used=6 * hh.MIB))
        self.assertIn("sustained swap growth", str(raised.exception))

    def test_sliding_window_catches_cross_boundary_swap_spike(self):
        mon = hh.HostHealthMonitor(sample(), hh.HealthPolicy(max_swap_growth_bytes=64 * hh.MIB, sustained_swap_intervals=6, swap_window_seconds=60.0))
        # [1, 1, 1, 1, 1, 40, 40, 80] MiB gains 79 MiB within 60 s and must stop at 80 MiB
        for i, used in enumerate([1, 1, 1, 1, 1, 40, 40], 1):
            mon.check(i * 10, sample(used=used * hh.MIB))
        with self.assertRaises(hh.HostStop) as raised:
            mon.check(80, sample(used=80 * hh.MIB))
        self.assertIn("swap growth", str(raised.exception))

    def test_isolated_tick_clears_and_heavy_mode_stops_immediately(self):
        mon = hh.HostHealthMonitor(sample(), hh.HealthPolicy(max_swap_growth_bytes=64 * hh.MIB, sustained_swap_intervals=6))
        st = mon.check(10, sample(out=101, used=4096))
        self.assertEqual(st["swap_streak"], 1)
        for i in range(7):
            st = mon.check(20 + 10 * i, sample(out=101, used=4096))
        self.assertEqual(st["swap_streak"], 0)
        self.assertFalse(st["swap_watching"])

        mon_heavy = hh.HostHealthMonitor(sample(), hh.HealthPolicy(heavy_stop_on_any_swap=True))
        with self.assertRaises(hh.HostStop):
            mon_heavy.check(10, sample(out=101))


if __name__ == "__main__":
    unittest.main()
