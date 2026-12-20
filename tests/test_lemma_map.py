"""Offline unit tests for tools/lemma_map.py (schema, cycles, derived status, tied ranges, deep chains)."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import lemma_map as lm


def write_map(path, rows):
    lines = ["\t".join(lm.HEADER)] + ["\t".join(r) for r in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class LemmaMapTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tsv = self.root / "toy_map.tsv"

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = lm.main(list(argv))
        return rc, out.getvalue(), err.getvalue()

    def test_init_and_empty_status(self):
        rc, out, _ = self.run_cli("init", str(self.tsv))
        self.assertEqual(rc, 0)
        self.assertIn("initialized", out)
        rc, out, _ = self.run_cli("validate", str(self.tsv))
        self.assertEqual(rc, 0)
        rc, out, _ = self.run_cli("status", str(self.tsv))
        self.assertEqual(rc, 0)
        self.assertIn("empty", out)

    def test_derived_status_blocked_routes_and_premise_gating(self):
        write_map(self.tsv, [
            ["L1", "For all n >= 1, f(n) >= 1", "lean", "-", "route-a", "row-1", "2000-01-15T09:00Z"],
            ["L2", "For all n >= 2, g(n) <= 2*f(n)", "reviewed", "L1", "route-a", "row-2", "2000-01-15T09:10Z"],
            ["L3", "Boundary estimate holds for n <= 20", "checked:n<=20", "L2", "route-a", "row-3", "2000-01-15T09:20Z"],
            ["L4", "Transfer step to all n", "unchecked", "L3", "route-a", "row-4", "2000-01-15T09:30Z"],
            ["T", "Target inequality holds for all n", "checked:n<=20", "L4", "route-a", "row-5", "2000-01-15T09:40Z"],
            ["R1", "Naive greedy bound", "failed:n=7", "-", "route-b", "row-6", "2000-01-15T09:05Z"],
            ["TB", "Reviewed step resting on R1", "reviewed", "R1", "route-b", "row-7", "2000-01-15T09:06Z"],
            ["R2", "Retired auxiliary step", "retired", "R1", "route-c", "row-8", "2000-01-15T09:07Z"],
        ])
        rc, out, err = self.run_cli("validate", str(self.tsv))
        self.assertEqual(rc, 0, err)

        rc, out, err = self.run_cli("status", str(self.tsv), "--json")
        self.assertEqual(rc, 0, err)
        data = json.loads(out)
        by_id = {c["id"]: c for c in data["claims"]}
        self.assertEqual(by_id["L2"]["derived_status"], "reviewed")
        self.assertEqual(by_id["L3"]["derived_status"], "checked:n<=20")
        self.assertEqual(by_id["T"]["derived_status"], "unchecked")
        self.assertIn("rests on unchecked L4", by_id["T"]["summary"])
        self.assertEqual(data["routes"]["route-a"]["state"], "viable")
        self.assertEqual(data["routes"]["route-a"]["remaining_below_reviewed"], 3)
        self.assertEqual(data["routes"]["route-b"]["state"], "blocked")
        self.assertEqual(data["routes"]["route-b"]["remaining_below_reviewed"], 0)
        self.assertEqual(data["routes"]["route-c"]["state"], "retired")
        self.assertEqual(data["gap"], ["L3", "L4", "T"])

        rc, out, err = self.run_cli("check-premises", str(self.tsv), "L1", "L2", "L3")
        self.assertEqual(rc, 0, err)
        self.assertIn("finite-exploration", out)
        # --require-reviewed rejects finite-checked L3
        rc, _, err = self.run_cli("check-premises", str(self.tsv), "L1", "L3", "--require-reviewed")
        self.assertEqual(rc, 1)
        for bad in ("L4", "T", "R1", "TB", "R2", "NOPE"):
            rc, _, err = self.run_cli("check-premises", str(self.tsv), "L1", bad)
            self.assertEqual(rc, 1, bad)
            self.assertIn("REFUSE", err)

    def test_tied_limiting_checked_ranges_are_preserved(self):
        write_map(self.tsv, [
            ["A", "Small base bound", "checked:n<=2", "-", "r1", "row-1", "2000-01-15T09:00Z"],
            ["B", "Wider checked step depending on A", "checked:n<=100", "A", "r1", "row-2", "2000-01-15T09:05Z"],
        ])
        rc, out, err = self.run_cli("status", str(self.tsv), "--json")
        self.assertEqual(rc, 0, err)
        data = json.loads(out)
        by_id = {c["id"]: c for c in data["claims"]}
        self.assertEqual(by_id["B"]["derived_status"], "checked:n<=2")
        self.assertEqual(by_id["B"]["limiting_premises"], [{"id": "A", "status": "checked:n<=2"}])
        self.assertIn("checked:n<=2 A", by_id["B"]["summary"])

    def test_rejects_bad_depends_separators_bad_dates_and_cycles(self):
        write_map(self.tsv, [
            ["A", "Claim A", "reviewed", "B", "r1", "s1", "not-a-date"],
            ["B", "Claim B", "reviewed", "A", "r1", "s2", "2000-01-15T09:00Z"],
            ["C", "Claim C", "lean", ",", "r1", "s3", "2000-01-15T09:00Z"],
        ])
        rc, _, err = self.run_cli("validate", str(self.tsv))
        self.assertEqual(rc, 1)
        self.assertIn("cycle", err)
        self.assertIn("invalid changed timestamp", err)
        self.assertIn("malformed depends_on", err)

    def test_deep_chain_no_recursion_error(self):
        rows = [
            [f"N{i}", f"Claim {i}", "lean", f"N{i - 1}" if i > 0 else "-", "r1", f"s{i}", "2000-01-15T09:00Z"]
            for i in range(1250)
        ]
        write_map(self.tsv, rows)
        rc, out, err = self.run_cli("validate", str(self.tsv))
        self.assertEqual(rc, 0, err)
        rc, out, err = self.run_cli("status", str(self.tsv), "--json")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(json.loads(out)["claims"]), 1250)


if __name__ == "__main__":
    unittest.main()
