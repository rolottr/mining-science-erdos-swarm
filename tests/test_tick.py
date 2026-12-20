"""Offline unit tests for tools/tick.py (deterministic bookkeeping tick, relative hooks, corrupt meta)."""
import contextlib
import datetime as dt
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import attempts
import lemma_map
import tick


class TickTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "runs").mkdir()
        (self.root / "research" / "maps").mkdir(parents=True)
        (self.root / "swarm.json").write_text(json.dumps({
            "runs_dir": "runs",
            "providers": {"mock": {"max_runs_per_hour": 10}},
            "usage": {"prices_usd_per_seat_hour": {"mock": 0}},
        }))
        (self.root / "research" / "attempts.tsv").write_text("\t".join(attempts.COLS) + "\n")
        (self.root / "research" / "maps" / "1_map.tsv").write_text(
            "\t".join(lemma_map.HEADER) + "\n"
            + "\t".join(["L1", "Base lemma", "reviewed", "-", "r1", "row-1", "2000-01-15T09:00Z"]) + "\n"
        )
        self.now = dt.datetime(2000, 1, 15, 10, 0, 0, tzinfo=dt.timezone.utc)

    def seat(self, name, meta):
        d = self.root / "runs" / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "meta.json").write_text(json.dumps(meta))

    def test_clean_workspace_exits_zero(self):
        self.seat("s1", {"name": "s1", "provider": "mock", "started": "2000-01-15T09:00:00Z",
                         "ended": "2000-01-15T09:15:00Z", "exit": 0})
        report, code = tick.run_tick(str(self.root), now=self.now)
        self.assertEqual(code, 0, report)
        self.assertEqual(report["runs"]["done"], 1)
        self.assertEqual(report["flags"], [])

    def test_flags_stale_failed_and_corrupt_seats(self):
        self.seat("stuck", {"name": "stuck", "provider": "mock", "started": "2000-01-15T01:00:00Z"})
        self.seat("bad_queued", {"queued": "invalid"})
        self.seat("empty_obj", {})
        self.seat("bad_prov", {"provider": {"nested": "bad"}, "started": "2000-01-15T09:00:00Z"})
        self.seat("failed_run", {"provider": "mock", "started": "2000-01-15T09:00:00Z",
                                 "ended": "2000-01-15T09:05:00Z", "exit": 1})
        (self.root / "research" / "maps" / "2_map.tsv").write_text(
            "\t".join(lemma_map.HEADER) + "\n"
            + "\t".join(["L1", "Cyclic", "reviewed", "L1", "r1", "row-1", "2000-01-15T09:00Z"]) + "\n"
        )
        report, code = tick.run_tick(str(self.root), stale_hours=4.0, now=self.now)
        self.assertEqual(code, 1)
        self.assertIn("stuck", report["runs"]["stale"])
        joined = "\n".join(report["flags"])
        self.assertIn("stale open seat stuck", joined)
        self.assertIn("malformed seat bad_queued", joined)
        self.assertIn("malformed seat empty_obj", joined)
        self.assertIn("malformed seat bad_prov", joined)
        self.assertIn("failed seat failed_run", joined)
        self.assertIn("depends on itself", joined)

    def test_relative_hook_path_resolves_against_workspace_config(self):
        other_cwd = self.root / "other_cwd"
        other_cwd.mkdir()
        (other_cwd / "hook").write_text("on")
        (self.root / "swarm.json").write_text(json.dumps({
            "runs_dir": "runs",
            "providers": {"mock": {"max_runs_per_hour": 10}},
            "usage": {"hook_check": [{"path": "hook", "contains": "on"}]},
        }))
        # Missing workspace/hook must flag even when cwd/hook exists!
        old_cwd = Path.cwd()
        try:
            import os
            os.chdir(other_cwd)
            report, code = tick.run_tick(str(self.root), now=self.now)
            self.assertEqual(code, 1, report)
            self.assertTrue(any("missing" in f for f in report["flags"]))
            (self.root / "hook").write_text("on")
            report2, code2 = tick.run_tick(str(self.root), now=self.now)
            self.assertEqual(code2, 0, report2)
        finally:
            os.chdir(old_cwd)

    def test_cli_json_and_out_file_and_usage_error(self):
        out_file = self.root / "tick.json"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = tick.main(["--root", str(self.root), "--json", "--out", str(out_file)])
        self.assertEqual(rc, 0, buf.getvalue())
        self.assertEqual(json.loads(buf.getvalue()), json.loads(out_file.read_text()))
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            tick.main(["--root", str(self.root), "--stale-hours", "0"])
        self.assertEqual(raised.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
