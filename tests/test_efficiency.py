import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.join(REPO, "tools", "efficiency.py")
ATTEMPTS_TOOL = os.path.join(REPO, "tools", "attempts.py")
TICK_TOOL = os.path.join(REPO, "tools", "tick.py")
TEMPLATE_TSV = os.path.join(REPO, "templates", "research", "attempts.tsv")


def run_cli(*args):
    return subprocess.run(
        [sys.executable, TOOL] + list(args),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


class EfficiencyTests(unittest.TestCase):
    def test_self_test_cli_and_json(self):
        p = run_cli("--self-test")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("PASS", p.stdout)

        pj = run_cli("--self-test", "--json")
        self.assertEqual(pj.returncode, 0, pj.stdout + pj.stderr)
        data = json.loads(pj.stdout)
        self.assertEqual(data["result"], "PASS")
        self.assertGreaterEqual(data["cases"], 8)

    def test_runs_cleanly_on_template_attempts_tsv_and_seats_only(self):
        p = run_cli("--attempts", TEMPLATE_TSV, "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        data = json.loads(p.stdout)
        self.assertEqual(data["portfolio"]["total_attempts"], 0)
        self.assertIsNone(data["portfolio"]["premature_lean_ratio"])
        self.assertIn("not_checked", data)

        # Seats-only mode without --attempts works cleanly
        with tempfile.TemporaryDirectory() as tmp:
            sdir = os.path.join(tmp, "runs")
            os.makedirs(os.path.join(sdir, "s1"))
            with open(os.path.join(sdir, "s1", "meta.json"), "w", encoding="utf-8") as fh:
                json.dump({"name": "s1", "family": "openai", "started": "2026-02-01T10:00:00Z", "seat_seconds": 3600}, fh)
            ps = run_cli("--seats-dir", sdir, "--json")
            self.assertEqual(ps.returncode, 0, ps.stdout + ps.stderr)
            out = json.loads(ps.stdout)
            self.assertEqual(out["portfolio"]["total_seats"], 1)
            self.assertEqual(out["portfolio"]["estimated_hours"], 1.0)
            self.assertEqual(out["by_family"]["openai"]["estimated_hours"], 1.0)

    def test_canonical_attempts_add_with_optional_columns_and_tick_compatibility(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "research"), exist_ok=True)
            tsv = os.path.join(tmp, "research", "attempts.tsv")
            # Write row 1 (9-col), then row 2 with --stage/--route/--outcome/--duration-sec (auto-upgrades header!)
            r1 = subprocess.run([
                sys.executable, ATTEMPTS_TOOL, "add", "--file", tsv,
                "--date", "2026-01-10", "--problem", "T1", "--seat", "p1", "--family", "openai",
                "--hypothesis", "draft", "--ran", "prover", "--result", "open", "--kept", "no",
            ], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            r2 = subprocess.run([
                sys.executable, ATTEMPTS_TOOL, "add", "--file", tsv,
                "--date", "2026-01-11", "--problem", "T1", "--seat", "rev1", "--family", "google",
                "--hypothesis", "blind review", "--ran", "review", "--result", "no objection", "--kept", "yes",
                "--stage", "review", "--route", "R1", "--outcome", "no-objection", "--duration-sec", "900",
            ], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            r3 = subprocess.run([
                sys.executable, ATTEMPTS_TOOL, "add", "--file", tsv,
                "--date", "2026-01-12", "--problem", "T1", "--seat", "lean1", "--family", "openai",
                "--hypothesis", "lean bridge", "--ran", "lean_gate", "--result", "RESULT: PASS", "--kept", "yes",
                "--stage", "lean", "--route", "R1", "--outcome", "pass", "--duration-sec", "600",
            ], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)

            # attempts.py check and tick.py must BOTH pass on the upgraded 13-col file!
            chk = subprocess.run([sys.executable, ATTEMPTS_TOOL, "check", "--file", tsv], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)
            tk = subprocess.run([sys.executable, TICK_TOOL, "--root", tmp], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.assertEqual(tk.returncode, 0, tk.stdout + tk.stderr)

            # efficiency.py computes exact post-freeze Lean KPI (0% premature Lean!)
            eff = run_cli("--attempts", tsv, "--json")
            self.assertEqual(eff.returncode, 0, eff.stdout + eff.stderr)
            out = json.loads(eff.stdout)
            self.assertEqual(out["portfolio"]["lean_attempts"], 1)
            self.assertEqual(out["portfolio"]["premature_lean_attempts"], 0)
            self.assertEqual(out["portfolio"]["premature_lean_ratio"], 0.0)
            self.assertEqual(out["portfolio"]["verified_results"], 1)

    def test_no_false_premature_lean_on_9col_demo_style_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            tsv = os.path.join(tmp, "attempts.tsv")
            with open(tsv, "w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh, delimiter="\t", lineterminator="\n")
                w.writerow(["date", "problem", "seat", "family", "hypothesis", "what_was_run", "result", "kept", "evidence"])
                w.writerow(["2026-01-10", "toy", "seat-1", "mock-a", "prover-sorry", "seat.py + lean_gate.py", "gate FAIL", "no", ""])
                w.writerow(["2026-01-10", "toy", "seat-3", "mock-a", "prover-good", "seat.py + lean_gate.py", "gate PASS", "yes", ""])
            p = run_cli("--attempts", tsv, "--json")
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            out = json.loads(p.stdout)
            self.assertIsNone(out["portfolio"]["premature_lean_ratio"])
            self.assertIsNone(out["portfolio"]["review_rework_rounds_per_verified"])
            self.assertEqual(out["portfolio"]["kept"], 1)
            self.assertEqual(out["portfolio"]["discarded"], 1)

    def test_dedup_hours_production_8col_and_split_semantics(self):
        with tempfile.TemporaryDirectory() as tmp:
            tsv = os.path.join(tmp, "attempts.tsv")
            cols = ["date", "problem", "seat", "family", "hypothesis", "what_was_run", "result", "kept", "evidence", "stage", "route", "outcome", "duration_sec"]
            rows = [
                ["2026-01-05", "T1", "s1", "openai", "route 1", "prover", "open", "no", "r1.md", "proving", "R1", "", "3600"],
                ["2026-01-05", "T1", "s2", "openai", "lean early", "lake build", "partial", "no", "l1.lean", "lean", "R1", "fail", "1800"],
                ["2026-01-06", "T1", "r1", "zhipu", "blind review", "review", "wrong constant", "yes", "rv1.md", "review", "R1", "objection", "1800"],
                ["2026-01-06", "T1", "r-dead", "zhipu", "blind review", "review", "timed out", "no", "rv0.md", "review", "R1", "inconclusive", "600"],
                ["2026-01-07", "T1", "r3", "google", "blind review 2", "review", "No objection. No errors found.", "yes", "rv3.md", "review", "R1", "no-objection", "900"],
                ["2026-01-07", "T1", "s3", "openai", "lean final", "lean_gate", "RESULT: PASS", "yes", "l2.lean", "lean", "R1", "pass", "900"],
                ["2026-02-05", "T2", "s4", "google", "direct bridge", "packet_gate", "draft", "yes", "p2.md", "proving", "R1", "", "1800"],
                ["2026-02-05", "T2", "r4", "openai", "blind review", "review", "no objection", "yes", "rv4.md", "review", "R1", "no-objection", "900"],
                ["2026-02-06", "T2", "s5", "openai", "lean final", "lean_gate", "RESULT: PASS", "yes", "l3.lean", "lean", "R1", "pass", "900"],
            ]
            with open(tsv, "w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh, delimiter="\t", lineterminator="\n")
                w.writerow(cols)
                w.writerows(rows)

            p = run_cli("--attempts", tsv, "--compare-split", "2026-02-01", "--json")
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            out = json.loads(p.stdout)
            self.assertEqual(out["portfolio"]["review_rework_rounds"], 1)
            self.assertEqual(out["by_family"]["zhipu"]["review_catches"], 1)
            self.assertEqual(out["portfolio"]["premature_lean_attempts"], 1)
            self.assertEqual(out["comparison"]["deltas"]["estimated_hours"]["direction"], "n/a")
            self.assertEqual(out["comparison"]["deltas"]["premature_lean_ratio"]["direction"], "improved")
            self.assertEqual(out["comparison"]["deltas"]["review_rework_rounds_per_verified"]["direction"], "improved")

    def test_invalid_inputs_and_lenient_mode(self):
        self.assertEqual(run_cli("--attempts", TEMPLATE_TSV, "--since", "2026-13-01").returncode, 2)
        self.assertEqual(run_cli("--attempts", TEMPLATE_TSV, "--since", "2026-03-01", "--until", "2026-02-01").returncode, 2)
        self.assertEqual(run_cli("--attempts", TEMPLATE_TSV, "--problem", "#").returncode, 2)
        self.assertEqual(run_cli("--attempts", "/nonexistent/attempts.tsv").returncode, 1)

        with tempfile.TemporaryDirectory() as tmp:
            tsv = os.path.join(tmp, "noisy.tsv")
            with open(tsv, "w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh, delimiter="\t", lineterminator="\n")
                w.writerow(["date", "lane", "problem", "hypothesis", "what_was_run", "result", "kept_or_reverted", "commit"])
                w.writerow(["2026-02-10T01:00Z", "a", "10", "h", "r", "ok", "kept", "c1"])
                w.writerow(["not-a-date", "a", "10", "h2", "r", "bad", "reverted", "c2"])
            self.assertEqual(run_cli("--attempts", tsv).returncode, 1)
            pl = run_cli("--attempts", tsv, "--lenient", "--json")
            self.assertEqual(pl.returncode, 0, pl.stdout + pl.stderr)
            jl = json.loads(pl.stdout)
            self.assertEqual(jl["rows_skipped"], 1)
            self.assertEqual(jl["portfolio"]["total_attempts"], 1)

    def test_round2_attempts_validation_mode_preservation_and_unknown_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            # R2-14: attempts.py header upgrade preserves file mode (0o644) and check validates stage/outcome/duration_sec
            tsv = os.path.join(tmp, "attempts.tsv")
            with open(tsv, "w", encoding="utf-8") as fh:
                fh.write("date\tproblem\tseat\tfamily\thypothesis\twhat_was_run\tresult\tkept\tevidence\n")
                fh.write("2026-01-01\tP1\ts0\topenai\th0\tr0\tok\tyes\te0\n")
            os.chmod(tsv, 0o644)
            r = subprocess.run([
                sys.executable, ATTEMPTS_TOOL, "add", "--file", tsv,
                "--date", "2026-01-02", "--problem", "P1", "--seat", "s1", "--family", "google",
                "--hypothesis", "rev", "--ran", "review", "--result", "clean", "--kept", "yes",
                "--stage", "review", "--route", "R1", "--outcome", "no-objection", "--duration-sec", "120",
            ], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(os.stat(tsv).st_mode & 0o777, 0o644)
            self.assertEqual(subprocess.run([sys.executable, ATTEMPTS_TOOL, "check", "--file", tsv], stdout=subprocess.PIPE, text=True).returncode, 0)

            # Corrupt stage/outcome/duration_sec must fail `attempts.py check`
            with open(tsv, "a", encoding="utf-8") as fh:
                fh.write("2026-01-03\tP1\ts2\topenai\th\tr\tok\tyes\te\tbanana\tR1\twhatever\tnotanumber\n")
            chk = subprocess.run([sys.executable, ATTEMPTS_TOOL, "check", "--file", tsv], stdout=subprocess.PIPE, text=True)
            self.assertEqual(chk.returncode, 1)
            self.assertIn("stage 'banana'", chk.stdout)
            self.assertIn("outcome 'whatever'", chk.stdout)
            self.assertIn("duration_sec 'notanumber'", chk.stdout)

            # R2-2 & R2-13: unknown production kept_or_reverted excluded with caveat; canonical lenient skips `maybe`
            prod = os.path.join(tmp, "prod.tsv")
            with open(prod, "w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh, delimiter="\t", lineterminator="\n")
                w.writerow(["date", "lane", "problem", "hypothesis", "what_was_run", "result", "kept_or_reverted", "commit"])
                w.writerow(["2026-02-10", "l1", "10", "h1", "r", "ok", "keep private", "c1"])
                w.writerow(["2026-02-10", "l1", "10", "h2", "r", "ok", "reverted", "c2"])
                w.writerow(["2026-02-10", "l2", "10", "h3", "r", "ok", "proof draft", "c3"])
            pp = run_cli("--attempts", prod, "--json")
            self.assertEqual(pp.returncode, 0, pp.stdout + pp.stderr)
            outp = json.loads(pp.stdout)
            self.assertEqual(outp["portfolio"]["kept"], 1)
            self.assertEqual(outp["portfolio"]["discarded"], 1)
            self.assertEqual(outp["portfolio"]["unknown_kept"], 1)
            self.assertEqual(outp["portfolio"]["kept_rate"], 0.5)
            self.assertEqual(outp["portfolio"]["seat_label"], "lanes")
            self.assertTrue(any("unrecognized kept_or_reverted" in c for c in outp["caveats"]))

            # N3-5: review with blank outcome -> premature_lean_ratio is None (n/a), not misleading 100.0%
            uncl = os.path.join(tmp, "uncl.tsv")
            with open(uncl, "w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh, delimiter="\t", lineterminator="\n")
                w.writerow(["date", "problem", "seat", "family", "hypothesis", "what_was_run", "result", "kept", "evidence", "stage", "route", "outcome"])
                w.writerow(["2026-02-10", "P1", "r1", "google", "rev", "review", "looks good", "yes", "r.md", "review", "R1", ""])
                w.writerow(["2026-02-11", "P1", "l1", "openai", "lean", "lean_gate", "PASS", "yes", "l.lean", "lean", "R1", "pass"])
            pu = run_cli("--attempts", uncl, "--json")
            self.assertEqual(pu.returncode, 0, pu.stdout + pu.stderr)
            outu = json.loads(pu.stdout)
            self.assertEqual(outu["portfolio"]["unclassified_reviews"], 1)
            self.assertIsNone(outu["portfolio"]["premature_lean_ratio"])
            pt = run_cli("--attempts", uncl)
            self.assertIn("n/a (unclassified reviews", pt.stdout)


if __name__ == "__main__":
    unittest.main()
