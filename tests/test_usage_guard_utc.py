"""Offline UTC parsing, seat accounting, hook-integrity checks, and malformed-config tests."""
import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import usage_guard as guard


class GuardUTCAndHooks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.rd = self.root / "runs"
        self.rd.mkdir()
        self.cfg = {"runs_dir": str(self.rd), "_config_dir": str(self.root),
                    "providers": {"fixture": {"max_runs_per_hour": 1}},
                    "usage": {"prices_usd_per_seat_hour": {"fixture": 4}, "hook_check": []},
                    "banned_models": ["forbidden"]}
        self.now = guard.ts("2000-01-15T10:00:00.123456Z")

    def seat(self, name, **fields):
        folder = self.rd / name
        folder.mkdir(exist_ok=True)
        path = folder / "meta.json"
        path.write_text(json.dumps(dict(provider="fixture", tier=2, **fields)))
        return path

    def cli(self, *args):
        config = self.root / "swarm.json"
        config.write_text(json.dumps(self.cfg))
        return subprocess.run([sys.executable, "-B", str(TOOLS / "usage_guard.py"), *args],
                              env=dict(os.environ, SWARM_CONFIG=str(config)), cwd=self.root,
                              text=True, capture_output=True, timeout=5)

    def test_strict_precision(self):
        self.assertIsNone(guard.ts(None))
        for digits in ("", "1", "02", "498", "0012", "12345", "999999"):
            value = "2000-02-29T23:59:59" + ("." + digits if digits else "") + "Z"
            expected = dt.datetime(2000, 2, 29, 23, 59, 59, int(digits.ljust(6, "0")), dt.timezone.utc)
            self.assertEqual(guard.ts(value), expected)

    def test_invalid_is_never_missing(self):
        stem = "2000-01-15T09:20:00"
        for value in (False, True, 0, 1, 0.0, 1.5, [], {}, "", "garbage",
                      "2001-02-29T09:20:00Z", "0000-01-01T00:00:00Z",
                      "2000-01-15T24:00:00Z", "2000-01-15T09:20:60Z",
                      "2000-1-15T09:20:00Z", "2000-01-15T9:20:00Z",
                      "2000-01-15 09:20:00Z",
                      stem, stem + "z", stem + "Z\n", stem + ".Z", stem + ".1234567Z",
                      stem + ",1Z", stem + ".4+00:00", stem + "+00:00"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                guard.ts(value)

    def test_fractional_and_open_seats(self):
        self.seat("s1", started="2000-01-15T09:00:00Z", ended="2000-01-15T09:10:00.5Z")
        self.seat("open", started="2000-01-15T10:00:00.1Z", ended=None)
        self.seat("reserved", reserved="2000-01-15T09:00:00Z")
        self.seat("pending", started=None)
        records = guard.runs(self.rd)
        self.assertEqual(len(records), 4)
        hours = sorted(guard.seat_hours(m, self.now - dt.timedelta(days=1), self.now) for m in records)
        self.assertEqual(hours, [0, 0, .023456 / 3600, 600.5 / 3600])

    def test_reconciled_queue_without_a_start(self):
        end = "2000-01-15T08:01:00Z"
        fields = dict(queued="2000-01-15T08:00:00Z", ended=end,
                      recovery=dict(state="stale queue closed at reconciliation", recorded=end))
        self.seat("queue", **fields)
        row, = guard.runs(self.rd)
        self.assertIsNone(row["_start"])
        self.assertEqual(guard.seat_hours(row, self.now - dt.timedelta(days=1), self.now), 0)
        self.assertEqual(guard.evaluate(self.cfg, self.rd, at=self.now)[0], 0)
        for changes in (dict(recovery=None), dict(queued=None), dict(queued="broken"),
                        dict(queued="2000-01-15T09:00:00Z"), dict(actual_start=end),
                        dict(exit=0), dict(seat_seconds=1), dict(recovery=dict(fields["recovery"], recorded=None))):
            with self.subTest(changes=changes):
                self.seat("queue", **dict(fields, **changes))
                self.assertEqual(guard.evaluate(self.cfg, self.rd, at=self.now)[0], 2)

    def test_malformed_record_stops_evaluation(self):
        for field in ("started", "ended"):
            for value in (False, 0, 2.5, "", "bad", "2000-11-31T12:00:00Z"):
                self.seat("bad", **{field: value})
                level, message = guard.evaluate(self.cfg, self.rd, at=self.now)
                self.assertEqual(level, 2)
                self.assertIn("bad/meta.json", message)
                self.assertIn(field, message)
        path = self.seat("bad", started="2000-01-15T09:00:00.1Z", ended="2000-01-15T09:00:00Z")
        self.assertEqual(guard.evaluate(self.cfg, self.rd)[0], 2)
        path.write_text("{")
        self.assertEqual(guard.evaluate(self.cfg, self.rd)[0], 2)

    def test_hook_integrity_check_and_malformed_entry_fails_closed(self):
        hooks = self.root / "hooks.json"
        # Malformed entry missing 'contains' must fail closed (level 2)
        self.cfg["usage"]["hook_check"] = [{"path": "hooks.json"}]
        level, msg = guard.evaluate(self.cfg, self.rd, at=self.now)
        self.assertEqual(level, 2, msg)
        self.assertIn("invalid hook_check", msg)

        # Relative path resolves against _config_dir
        self.cfg["usage"]["hook_check"] = [
            {"path": "hooks.json", "contains": "block-models.py", "label": "model-block hook"}
        ]
        level, msg = guard.evaluate(self.cfg, self.rd, at=self.now)
        self.assertEqual(level, 1)
        self.assertIn("model-block hook missing", msg)
        hooks.write_text("{}")
        level, msg = guard.evaluate(self.cfg, self.rd, at=self.now)
        self.assertEqual(level, 1)
        self.assertIn("missing marker", msg)
        hooks.write_text('{"preRun": ["python3", "block-models.py"]}')
        level, msg = guard.evaluate(self.cfg, self.rd, at=self.now)
        self.assertEqual(level, 0, msg)


if __name__ == "__main__":
    unittest.main()
