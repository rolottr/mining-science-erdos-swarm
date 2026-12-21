"""Unit tests for tools/palomar_check.py (offline, standard library only)."""
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.join(REPO, "tools", "palomar_check.py")
sys.path.insert(0, os.path.join(REPO, "tools"))
import palomar_check  # noqa: E402


def run_tool(*args):
    p = subprocess.run(
        [sys.executable, TOOL] + list(args),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=60,
    )
    return p.returncode, p.stdout


def write_tree(root, files):
    for rel, content in files.items():
        full = os.path.join(root, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8", newline="") as fh:
            fh.write(content)


def valid_repo_files():
    return {
        "comparator.json": json.dumps({
            "challenge_module": "Challenge",
            "solution_module": "Solution",
            "theorem_names": ["Pkg.Sub.bound", "Pkg.extra"],
            "permitted_axioms": ["propext", "Quot.sound", "Classical.choice"],
        }, indent=2) + "\n",
        "formalization.yaml": (
            "version: \"v0.4\"\n"
            "project:\n"
            "  name: \"Sample Package\"\n"
            "\n"
            "  authors:\n"
            "    - \"Jane Doe <jane@example.org>\"\n"
            "  license: \"Apache-2.0\"\n"
            "sources:\n"
            "  - title: \"Original proof\"\n"
            "    type: \"original-proof\"\n"
            "    relationship: \"other\"\n"
            "    notes: \"ref <https://example.org/paper>\"  # <inline comment>\n"
            "classification:\n"
            "  arxiv: [\"math.NT\"]\n"
            "status:\n"
            "  scope: \"Sample\"\n"
            "automation:\n"
            "  methods:\n"
            "    - method: \"agent\"\n"
            "fidelity:\n"
            "  divergences: \"none\"\n"
            "review:\n"
            "  status: \"reviewed\"\n"
            "alignment:\n"
            "  namespace: \"Pkg\"\n"
        ),
        "Pkg/Core.lean": (
            "-- Leading line comment is allowed before module\n"
            "module\n\n"
            "-- Mentioning /-! in a line comment before imports is harmless\n"
            "public import Mathlib.Data.Nat.Basic\n\n"
            "/-! Module docstring after imports is valid. -/\n\n"
            "@[expose] public section\n\n"
            "namespace Pkg.Sub\n"
            "open Nat\n\n"
            "def pred (n : Nat) : Prop := n = n\n\n"
            "omit [] in\n"
            "/-- Multi-line docstring\n"
            "    describing bound. -/\n"
            "theorem bound_thm\n"
            "    (n : Nat)\n"
            "    (h : n = n) : let m := n; pred m := by\n"
            "  let y := m\n"
            "  rfl\n\n"
            "end Pkg.Sub\n\n"
            "namespace Pkg\n"
            "theorem extra_thm : 1 = 1 := by\n"
            "  rfl\n"
            "end Pkg\n"
        ),
        "Challenge.lean": (
            "module\n\n"
            "public import Mathlib.Data.Nat.Basic\n\n"
            "@[expose] public section\n\n"
            "namespace Pkg.Sub\n"
            "open Nat\n\n"
            "def pred (n : Nat) : Prop := n = n\n\n"
            "omit [] in\n"
            "/-- Challenge doc. -/\n"
            "theorem bound (n : Nat) (h : n = n) : let m := n; pred m := by\n"
            "  sorry\n\n"
            "end Pkg.Sub\n\n"
            "namespace Pkg\n"
            "theorem extra : 1 = 1 := by\n"
            "  sorry\n"
            "end Pkg\n"
        ),
        "Solution.lean": (
            "module\n\n"
            "public import Pkg.Core\n\n"
            "@[expose] public section\n\n"
            "namespace Pkg.Sub\n"
            "open Nat\n\n"
            "omit [] in\n"
            "theorem bound (n : Nat) (h : n = n) : let m := n; pred m :=\n"
            "  bound_thm n h\n\n"
            "end Pkg.Sub\n\n"
            "namespace Pkg\n"
            "theorem extra : 1 = 1 :=\n"
            "  extra_thm\n"
            "end Pkg\n"
        ),
        "scripts/Audit.lean": (
            "module\n"
            "import Lean\n"
            "public unsafe def main (_ : List String) : IO UInt32 := pure 0\n"
        ),
    }


class PalomarCheckTests(unittest.TestCase):
    def test_builtin_self_test_passes(self):
        rc, out = run_tool("check", "--self-test")
        self.assertEqual(rc, 0, out)
        self.assertIn("PASS", out)

    def test_valid_package_with_email_url_and_honest_footer(self):
        with tempfile.TemporaryDirectory() as d:
            write_tree(d, valid_repo_files())
            rc, out = run_tool("check", "--root", d)
            self.assertEqual(rc, 0, out)
            self.assertIn("2 compared theorem(s), 2 backing check(s)", out)
            self.assertIn("not checked:", out)

            rc_j, out_j = run_tool("check", "--root", d, "--json")
            self.assertEqual(rc_j, 0, out_j)
            data = json.loads(out_j)
            self.assertTrue(data["ok"])
            self.assertEqual(data["compared_theorems"], 2)
            self.assertEqual(data["backing_checked"], 2)

    def test_N1_empty_excluded_or_double_in_prefix_never_false_pass(self):
        with tempfile.TemporaryDirectory() as d:
            # 1. Empty Challenge.lean -> FAIL, 0 compared
            files = valid_repo_files()
            files["Challenge.lean"] = "module\npublic import Mathlib.Data.Nat.Basic\n"
            write_tree(d, files)
            rc, out = run_tool("check", "--root", d)
            self.assertEqual(rc, 1, out)
            self.assertIn("Challenge missing compared theorem", out)
            self.assertIn("0 compared theorem(s)", out)

            # 2. Empty Solution.lean -> FAIL, 0 compared
            files = valid_repo_files()
            files["Solution.lean"] = "module\npublic import Pkg.Core\n"
            write_tree(d, files)
            rc, out = run_tool("check", "--root", d)
            self.assertEqual(rc, 1, out)
            self.assertIn("Solution missing compared theorem", out)
            self.assertIn("0 compared theorem(s)", out)

            # 3. --exclude Solution.lean -> FAIL
            files = valid_repo_files()
            write_tree(d, files)
            rc, out = run_tool("check", "--root", d, "--exclude", "Solution.lean")
            self.assertEqual(rc, 1, out)
            self.assertIn("excluded or unreadable", out)

            # 4. Double same-line `... in` prefixes with statement drift -> FAIL
            files = valid_repo_files()
            files["Challenge.lean"] = (
                "module\npublic import Mathlib.Data.Nat.Basic\n@[expose] public section\n"
                "namespace Pkg\nopen Nat in set_option maxHeartbeats 0 in theorem extra : 1 = 1 := by sorry\nend Pkg\n"
            )
            files["Solution.lean"] = (
                "module\npublic import Pkg.Core\n@[expose] public section\n"
                "namespace Pkg\nopen Nat in set_option maxHeartbeats 0 in theorem extra : 1 = 2 := rfl\nend Pkg\n"
            )
            files["comparator.json"] = json.dumps({
                "challenge_module": "Challenge",
                "solution_module": "Solution",
                "theorem_names": ["Pkg.extra"],
                "permitted_axioms": ["propext", "Quot.sound", "Classical.choice"],
            })
            write_tree(d, files)
            rc, out = run_tool("check", "--root", d)
            self.assertEqual(rc, 1, out)
            self.assertIn("statement mismatch", out)

    def test_N3_pipe_lines_in_match_and_abs_value_statements(self):
        with tempfile.TemporaryDirectory() as d:
            # Repro 1: `match n with\n| 0 => True\n| _ + 1 => n > 0` vs `=> True`
            files = valid_repo_files()
            files["comparator.json"] = json.dumps({
                "challenge_module": "Challenge",
                "solution_module": "Solution",
                "theorem_names": ["Pkg.extra"],
                "permitted_axioms": ["propext", "Quot.sound", "Classical.choice"],
            })
            files["Challenge.lean"] = (
                "module\npublic import Mathlib.Data.Nat.Basic\n@[expose] public section\n"
                "namespace Pkg\ntheorem extra (n : Nat) : match n with\n| 0 => True\n| _ + 1 => n > 0 := by\n  sorry\nend Pkg\n"
            )
            files["Solution.lean"] = (
                "module\npublic import Pkg.Core\n@[expose] public section\n"
                "namespace Pkg\ntheorem extra (n : Nat) : match n with\n| 0 => True\n| _ + 1 => True := by\n  cases n <;> trivial\nend Pkg\n"
            )
            write_tree(d, files)
            rc, out = run_tool("check", "--root", d)
            self.assertEqual(rc, 1, out)
            self.assertIn("statement mismatch", out)

            # Repro 2: `theorem extra (f : Int → Int) :\n|f 0| ≤ 1 → (fun z => z) 0 = 0` vs `≤ 2 ... = 1`
            files["Challenge.lean"] = (
                "module\npublic import Mathlib.Data.Nat.Basic\n@[expose] public section\n"
                "namespace Pkg\ntheorem extra (f : Int → Int) :\n|f 0| ≤ 1 → (fun z => z) 0 = 0 := by\n  sorry\nend Pkg\n"
            )
            files["Solution.lean"] = (
                "module\npublic import Pkg.Core\n@[expose] public section\n"
                "namespace Pkg\ntheorem extra (f : Int → Int) :\n|f 0| ≤ 2 → (fun z => z) 0 = 1 := by\n  rfl\nend Pkg\n"
            )
            write_tree(d, files)
            rc, out = run_tool("check", "--root", d)
            self.assertEqual(rc, 1, out)
            self.assertIn("statement mismatch", out)

    def test_N4_restated_defs_commands_attrs_default_classical_and_warning_only(self):
        with tempfile.TemporaryDirectory() as d:
            files = valid_repo_files()
            # Project def carries @[reducible] noncomputable and is followed by scoped notation / deriving / default / classical
            files["Pkg/Core.lean"] = files["Pkg/Core.lean"].replace(
                "def pred (n : Nat) : Prop := n = n",
                "@[reducible] noncomputable def pred (n : Nat) : Prop := n = n\n"
                "scoped notation \"P\" => pred\n"
                "instance : Inhabited Nat where\n  default := 0\n"
            )
            files["Challenge.lean"] = files["Challenge.lean"].replace(
                "def pred (n : Nat) : Prop := n = n",
                "def pred (n : Nat) : Prop := n = n\n"
                "instance : Inhabited Nat where\n  default := 1\n"
            ).replace("  sorry\n\nend Pkg.Sub", "  classical\n  sorry\n\nend Pkg.Sub")
            write_tree(d, files)
            rc, out = run_tool("check", "--root", d, "--json")
            self.assertEqual(rc, 0, out)
            data = json.loads(out)
            self.assertTrue(data["ok"])
            self.assertFalse(any("restated definition" in w for w in data["warnings"]), data["warnings"])

            # Real restated-def difference is a warning (not a hard error)
            files["Challenge.lean"] = files["Challenge.lean"].replace("n = n", "True", 1)
            write_tree(d, files)
            rc, out = run_tool("check", "--root", d, "--json")
            self.assertEqual(rc, 0, out)
            data = json.loads(out)
            self.assertTrue(any("restated definition 'Pkg.Sub.pred' in Challenge differs" in w for w in data["warnings"]))

    def test_M1_and_n8_placeholders_and_ordinary_text_comparisons(self):
        with tempfile.TemporaryDirectory() as d:
            # Ordinary math text (`k<n` + `>-`, `m<n ->`, `s<n ∧ t>0`) and emails must NOT false-fail
            files = valid_repo_files()
            files["formalization.yaml"] += (
                'extra_note: "holds for all k<n and"\n'
                'more: >-\n'
                '  if m<n then f m -> f n and s<n ∧ t>0.\n'
            )
            write_tree(d, files)
            rc, out = run_tool("check", "--root", d)
            self.assertEqual(rc, 0, out)

            for bad_val in (
                "Problem #<N>",
                "<A very long placeholder exceeding sixty characters explaining the theorem scope>",
                "<Multi-line\n    placeholder spanning lines>",
            ):
                files = valid_repo_files()
                files["formalization.yaml"] = files["formalization.yaml"].replace("Sample Package", bad_val)
                write_tree(d, files)
                rc, out = run_tool("check", "--root", d)
                self.assertEqual(rc, 1, out)
                self.assertIn("unfilled template placeholder", out)
                rc_ok, out_ok = run_tool("check", "--root", d, "--allow-placeholders")
                self.assertEqual(rc_ok, 0, out_ok)

    def test_M2_statement_split_letI_haveI_strings_chars_univ_and_root(self):
        with tempfile.TemporaryDirectory() as d:
            for kw in ("letI", "haveI", "let_fun"):
                files = valid_repo_files()
                files["Challenge.lean"] = files["Challenge.lean"].replace(
                    "theorem extra : 1 = 1", f"theorem extra : {kw} h := rfl; 1 = 1"
                )
                files["Solution.lean"] = files["Solution.lean"].replace(
                    "theorem extra : 1 = 1", f"theorem extra : {kw} h := rfl; 1 = 2"
                )
                write_tree(d, files)
                rc, out = run_tool("check", "--root", d)
                self.assertEqual(rc, 1, out)
                self.assertIn("statement mismatch", out)

            files = valid_repo_files()
            files["Pkg/Core.lean"] = files["Pkg/Core.lean"].replace(
                "theorem extra_thm : 1 = 1", 'theorem extra_thm : "a := b".length = 6 ∧ \'(\'.toNat = 40'
            )
            files["Challenge.lean"] = files["Challenge.lean"].replace(
                "theorem extra : 1 = 1", 'theorem extra : "a := b".length = 6 ∧ \'(\'.toNat = 40'
            )
            files["Solution.lean"] = files["Solution.lean"].replace(
                "theorem extra : 1 = 1", 'theorem extra : "a := b".length = 7 ∧ \'(\'.toNat = 40'
            )
            write_tree(d, files)
            rc, out = run_tool("check", "--root", d)
            self.assertEqual(rc, 1, out)
            self.assertIn("statement mismatch", out)

            files = valid_repo_files()
            files["Pkg/Core.lean"] = (
                "module\npublic import Mathlib.Data.Nat.Basic\n@[expose] public section\n"
                "namespace Pkg\ntheorem u_thm.{u} (α : Type u) : α = α := rfl\nend Pkg\n"
            )
            files["Challenge.lean"] = (
                "module\npublic import Mathlib.Data.Nat.Basic\n@[expose] public section\n"
                "namespace Other\ntheorem _root_.Pkg.u.{u} (α : Type u) : α = α := by\n  sorry\nend Other\n"
            )
            files["Solution.lean"] = (
                "module\npublic import Pkg.Core\n@[expose] public section\n"
                "namespace Other\ntheorem _root_.Pkg.u.{u} (α : Type u) : α = α\n"
                "  | _ => by\n    obtain h := rfl\n    exact u_thm α\nend Other\n"
            )
            files["comparator.json"] = json.dumps({
                "challenge_module": "Challenge",
                "solution_module": "Solution",
                "theorem_names": ["Pkg.u"],
                "permitted_axioms": ["propext", "Quot.sound", "Classical.choice"],
            })
            write_tree(d, files)
            rc, out = run_tool("check", "--root", d)
            self.assertEqual(rc, 0, out)

    def test_M3_M4_scopes_mutual_meta_section_and_warnings(self):
        with tempfile.TemporaryDirectory() as d:
            files = valid_repo_files()
            mut = "mutual\ndef ev : Nat → Bool\n  | 0 => true\n  | n+1 => od n\ndef od : Nat → Bool\n  | 0 => false\n  | n+1 => ev n\nend\n"
            files["Pkg/Core.lean"] = files["Pkg/Core.lean"].replace(
                "theorem extra_thm : 1 = 1", mut + "public meta section\ndef mhelper : Nat := 1\nend\ntheorem extra_thm : (1 : Nat) = 1"
            )
            files["Challenge.lean"] = files["Challenge.lean"].replace(
                "open Nat\n", "open Nat Finset\n"
            ).replace("theorem extra : 1 = 1", mut + "public meta section\ndef mhelper : Nat := 1\nend\ntheorem extra : 1 = 1")
            files["Solution.lean"] = files["Solution.lean"].replace(
                "open Nat\n", "open Nat\nopen Finset\n"
            )
            write_tree(d, files)
            rc, out = run_tool("check", "--root", d, "--json")
            self.assertEqual(rc, 0, out)
            data = json.loads(out)
            self.assertTrue(data["ok"])
            self.assertFalse(any("open-namespace context differs" in w for w in data["warnings"]), data["warnings"])
            self.assertTrue(any("backing theorem Pkg.extra_thm" in w for w in data["warnings"]), data["warnings"])

            files["Pkg/Core.lean"] = files["Pkg/Core.lean"].replace("extra_thm", "renamed_internal")
            files["Solution.lean"] = files["Solution.lean"].replace("extra_thm", "renamed_internal")
            write_tree(d, files)
            rc, out = run_tool("check", "--root", d, "--json")
            self.assertEqual(rc, 0, out)
            data = json.loads(out)
            self.assertTrue(any("no backing declaration found for compared theorem 'Pkg.extra'" in w for w in data["warnings"]))

    def test_n5_n6_n9_n11_and_m1_to_m6_hardening(self):
        with tempfile.TemporaryDirectory() as d:
            files = valid_repo_files()
            # m1 + n5: def main in public section/namespace, struct field `admit : Nat`, name literal `` `sorryAx ``
            files["scripts/PubMain.lean"] = "module\nimport Lean\n@[expose] public section\ndef main : IO Unit := pure ()\n"
            files["Pkg/Core.lean"] = files["Pkg/Core.lean"].replace(
                "theorem extra_thm",
                "structure Rec where\n  admit : Nat\ndef tag := `sorryAx\ndef main : Nat := 1\npublic def main.aux : Nat := 2\ntheorem extra_thm",
            )
            # n9: root lakefile.lean and root upstream/ skipped and reported; nested Pkg/upstream/ IS scanned
            files["lakefile.lean"] = "import Lake\nopen Lake DSL\npackage demo\n"
            files["upstream/Up/Problem.lean"] = "import Mathlib\ntheorem up : True := trivial\n"
            files["Pkg/upstream/Nested.lean"] = "module\ndef nested_ok : Nat := 1\n"
            write_tree(d, files)
            rc, out = run_tool("check", "--root", d)
            self.assertEqual(rc, 0, out)
            self.assertIn("skipped: 2 path(s)", out)
            self.assertIn("lakefile.lean", out)
            self.assertIn("upstream/", out)

            # n5: def main inside a proof module does NOT exempt sorry
            files["Pkg/Core.lean"] = files["Pkg/Core.lean"].replace("  rfl\nend Pkg", "  sorry\nend Pkg")
            write_tree(d, files)
            rc, out = run_tool("check", "--root", d)
            self.assertEqual(rc, 1, out)
            self.assertIn("banned construct 'sorry'", out)

            # n6: UTF-8 BOM, open in after doc, omit in after doc + blank line
            files = valid_repo_files()
            files["Pkg/Core.lean"] = "\ufeff" + files["Pkg/Core.lean"].replace(
                "omit [] in\n/-- Multi-line docstring\n    describing bound. -/",
                "/-- Multi-line docstring\n    describing bound. -/\n\nopen Nat in",
            )
            write_tree(d, files)
            rc, out = run_tool("check", "--root", d)
            self.assertEqual(rc, 1, out)
            self.assertIn("UTF-8 BOM", out)
            self.assertIn("`open ... in` must appear before the doc comment", out)

            # n11: sorry in Challenge helper theorem and example; flow-map project missing authors/license
            files = valid_repo_files()
            files["Challenge.lean"] = files["Challenge.lean"].replace(
                "end Pkg\n",
                "theorem helper : True := by sorry\nexample : True := by sorry\nend Pkg\n",
            )
            files["formalization.yaml"] = files["formalization.yaml"].replace(
                'project:\n  name: "Sample Package"\n\n  authors:\n    - "Jane Doe <jane@example.org>"\n  license: "Apache-2.0"',
                'project: {name: "Sample Package"}',
            )
            write_tree(d, files)
            rc, out = run_tool("check", "--root", d)
            self.assertEqual(rc, 1, out)
            self.assertIn("Pkg.helper (not in theorem_names) contains `sorry`", out)
            self.assertIn("_anon_example_1 (not in theorem_names) contains `sorry`", out)
            self.assertIn("project.authors missing", out)
            self.assertIn("project.license missing", out)

            # m5: --allow-import-prefix Foo.Bar allows Foo.Bar.Baz, local Std/Evil.lean rejected
            files = valid_repo_files()
            files["Challenge.lean"] = files["Challenge.lean"].replace(
                "public import Mathlib.Data.Nat.Basic",
                "public import Mathlib.Data.Nat.Basic\npublic import Foo.Bar.Baz",
            )
            write_tree(d, files)
            rc, out = run_tool("check", "--root", d, "--allow-import-prefix", "Foo.Bar")
            self.assertEqual(rc, 0, out)

            files["Std/Evil.lean"] = "module\n@[expose] public section\ndef evil := 1\n"
            files["Challenge.lean"] = files["Challenge.lean"].replace("Foo.Bar.Baz", "Std.Evil")
            write_tree(d, files)
            rc, out = run_tool("check", "--root", d)
            self.assertEqual(rc, 1, out)
            self.assertIn("untrusted import 'Std.Evil'", out)

    def test_m5_cli_exit_2_unreadable_and_no_redos(self):
        rc, out = run_tool("check", "--root", "/nonexistent/path/xyz")
        self.assertEqual(rc, 2, out)
        rc, out = run_tool("rename", "--root", "/nonexistent/path/xyz", "--from", "a", "--to", "b")
        self.assertEqual(rc, 2, out)

        with tempfile.TemporaryDirectory() as d:
            write_tree(d, valid_repo_files())
            os.symlink(os.path.join(d, "missing_target.lean"), os.path.join(d, "Dangling.lean"))
            with open(os.path.join(d, "BadUtf8.lean"), "wb") as fh:
                fh.write(b"\xff\xfe\x00invalid")
            rc, out = run_tool("check", "--root", d)
            self.assertEqual(rc, 1, out)
            self.assertNotIn("Traceback", out)
            self.assertIn("dangling symlink", out)
            self.assertIn("cannot read as UTF-8", out)

        evil = "module\n" + ("open in " * 2000) + "x\n"
        t0 = time.monotonic()
        palomar_check.parse_declarations(evil)
        self.assertLess(time.monotonic() - t0, 0.2)

    def test_M5_and_n7_rename_modes_crlf_symlinks_collisions_namespace_and_invalid_to(self):
        with tempfile.TemporaryDirectory() as d:
            files = valid_repo_files()
            core_crlf = (
                "module\r\n"
                "/-- Proves `extra` without touching extra in prose. -/\r\n"
                "theorem extra : Nat := 1 -- comment about extra\r\n"
                "def s : String := \"extra\"\r\n"
                "def q := extra?\r\n"
                "def mine := Pkg.extra\r\n"
                "def other := Other.extra\r\n"
                "theorem use_it : Nat := extra\r\n"
            )
            files["Pkg/Core.lean"] = core_crlf
            write_tree(d, files)
            core_path = os.path.join(d, "Pkg", "Core.lean")
            os.chmod(core_path, 0o755)
            os.symlink(core_path, os.path.join(d, "Link.lean"))

            # Invalid --to exits 2
            rc, out = run_tool("rename", "--root", d, "--from", "extra", "--to", "bad name)")
            self.assertEqual(rc, 2, out)
            self.assertIn("not a valid Lean identifier", out)

            # Zero match exits 1
            rc, out = run_tool("rename", "--root", d, "--from", "no_such_ident", "--to", "new_ident")
            self.assertEqual(rc, 1, out)

            # --namespace Pkg renames unqualified `extra` AND `Pkg.extra`, while reporting skipped `Other.extra`
            rc, out = run_tool("rename", "--root", d, "--from", "extra", "--to", "extra_thm", "--namespace", "Pkg", "--apply")
            self.assertEqual(rc, 0, out)
            self.assertIn("updated Pkg/Core.lean (3 replacement(s))", out)
            self.assertIn("skipped 1 qualified occurrence(s)", out)
            self.assertIn("Other.extra", out)
            self.assertNotIn("Challenge.lean", out)
            self.assertNotIn("Solution.lean", out)
            self.assertTrue(os.path.islink(os.path.join(d, "Link.lean")))
            self.assertEqual(stat.S_IMODE(os.stat(core_path).st_mode), 0o755)
            with open(core_path, "rb") as fh:
                raw = fh.read()
            self.assertIn(b"\r\n", raw)
            text = raw.decode("utf-8")
            self.assertIn("theorem extra_thm : Nat := 1", text)
            self.assertIn("def mine := Pkg.extra_thm", text)
            self.assertIn("theorem use_it : Nat := extra_thm", text)
            self.assertIn("def q := extra?", text)
            self.assertIn("def other := Other.extra", text)
            self.assertIn('"extra"', text)

            # Collision refused without --force
            rc, out = run_tool("rename", "--root", d, "--from", "use_it", "--to", "extra_thm", "--apply")
            self.assertEqual(rc, 1, out)
            self.assertIn("refusing collision", out)

    def test_backing_map_explicit_mapping(self):
        with tempfile.TemporaryDirectory() as d:
            files = valid_repo_files()
            files["Pkg/Core.lean"] = files["Pkg/Core.lean"].replace("theorem extra_thm", "theorem extra_internal")
            files["Solution.lean"] = files["Solution.lean"].replace("extra_thm", "extra_internal")
            bmap = os.path.join(d, "bmap.json")
            with open(bmap, "w", encoding="utf-8") as fh:
                json.dump({"Pkg.extra": "Pkg.extra_internal"}, fh)
            write_tree(d, files)
            rc, out = run_tool("check", "--root", d, "--backing-map", bmap)
            self.assertEqual(rc, 0, out)
            self.assertIn("2 backing check(s)", out)

    def test_template_result_repo_passes_with_allow_placeholders(self):
        rc, out = run_tool("check", "--root", os.path.join(REPO, "templates", "result-repo"), "--allow-placeholders")
        self.assertEqual(rc, 0, out)

    def test_r1_every_single_template_yaml_placeholder_detected_individually(self):
        import re
        tpl_path = os.path.join(REPO, "templates", "result-repo", "formalization.yaml")
        with open(tpl_path, encoding="utf-8") as fh:
            tpl_text = fh.read()
        placeholders = palomar_check._find_yaml_placeholders(tpl_text)
        # Verify all 26 placeholders in templates/result-repo/formalization.yaml are found
        self.assertEqual(len(placeholders), 26, placeholders)
        # Fill every placeholder EXCEPT index i; each one alone must fail check_formalization_yaml
        raw_matches = list(re.finditer(r"(?<![A-Za-z0-9_])<([A-Za-z][^<>]*)>", palomar_check._strip_yaml_inline_comments(tpl_text)))
        self.assertEqual(len(raw_matches), 26)
        with tempfile.TemporaryDirectory() as d:
            for idx in range(len(raw_matches)):
                parts = []
                pos = 0
                cleaned = palomar_check._strip_yaml_inline_comments(tpl_text)
                for j, m in enumerate(raw_matches):
                    parts.append(cleaned[pos:m.start()])
                    parts.append(m.group(0) if j == idx else "FILLED_VALUE")
                    pos = m.end()
                parts.append(cleaned[pos:])
                with open(os.path.join(d, "formalization.yaml"), "w", encoding="utf-8") as fh:
                    fh.write("".join(parts))
                errs, _ = palomar_check.check_formalization_yaml(d, allow_placeholders=False)
                self.assertTrue(
                    any("unfilled template placeholder" in e for e in errs),
                    f"placeholder #{idx} ({raw_matches[idx].group(0)!r}) was not caught: {errs}",
                )

    def test_r2_r3_r4_r5_r6_residuals(self):
        with tempfile.TemporaryDirectory() as d:
            # r2: sorry in local instance, scoped instance, notation, and variable in Challenge
            for snippet in (
                "local instance : Inhabited Nat := ⟨sorry⟩\n",
                "scoped instance : Inhabited Nat := ⟨sorry⟩\n",
                'notation "zz" => (sorry : Nat)\n',
                "variable (h : (sorry : Prop))\n",
            ):
                files = valid_repo_files()
                files["Challenge.lean"] = files["Challenge.lean"].replace("namespace Pkg\n", "namespace Pkg\n" + snippet)
                write_tree(d, files)
                rc, out = run_tool("check", "--root", d)
                self.assertEqual(rc, 1, f"missed snippet {snippet!r}: {out}")
                self.assertIn("sorry", out)

            # r3: multi-line attribute block closing on declaration line
            files = valid_repo_files()
            files["Challenge.lean"] = files["Challenge.lean"].replace(
                "theorem extra : 1 = 1", "@[simp,\n  norm_cast] theorem extra : 1 = 1"
            )
            files["Solution.lean"] = files["Solution.lean"].replace(
                "theorem extra : 1 = 1", "@[simp,\n  norm_cast] theorem extra : 1 = 1"
            )
            write_tree(d, files)
            rc, out = run_tool("check", "--root", d)
            self.assertEqual(rc, 0, out)
            self.assertIn("2 compared theorem(s)", out)

            # r4: Lean.ofReduceBool and decide +native caught; backtick `Lean.ofReduceBool allowed
            files = valid_repo_files()
            files["Pkg/Core.lean"] = files["Pkg/Core.lean"].replace("def pred", "def tag2 := `Lean.ofReduceBool\ndef pred")
            write_tree(d, files)
            rc, out = run_tool("check", "--root", d)
            self.assertEqual(rc, 0, out)

            for bad_body in ("Lean.ofReduceBool", "by decide +native"):
                files = valid_repo_files()
                files["Pkg/Core.lean"] = files["Pkg/Core.lean"].replace("  rfl\nend Pkg", f"  {bad_body}\nend Pkg")
                write_tree(d, files)
                rc, out = run_tool("check", "--root", d)
                self.assertEqual(rc, 1, f"missed {bad_body}: {out}")
                self.assertIn("banned construct", out)

            # r5: `≠` before a pipe line with depth-0 `=>` must NOT truncate statement
            files = valid_repo_files()
            files["comparator.json"] = json.dumps({
                "challenge_module": "Challenge",
                "solution_module": "Solution",
                "theorem_names": ["Pkg.extra"],
                "permitted_axioms": ["propext", "Quot.sound", "Classical.choice"],
            })
            files["Challenge.lean"] = (
                "module\npublic import Mathlib.Data.Nat.Basic\n@[expose] public section\n"
                "namespace Pkg\ntheorem extra (a : Nat) : a ≠\n| 0 => 1 := by\n  sorry\nend Pkg\n"
            )
            files["Solution.lean"] = (
                "module\npublic import Pkg.Core\n@[expose] public section\n"
                "namespace Pkg\ntheorem extra (a : Nat) : a ≠\n| 0 => 2 := by\n  rfl\nend Pkg\n"
            )
            write_tree(d, files)
            rc, out = run_tool("check", "--root", d)
            self.assertEqual(rc, 1, out)
            self.assertIn("statement mismatch", out)

            # r6: Unicode `--to αthm` accepted, and long dotted token rename stays linear-time (< 0.2s)
            files = valid_repo_files()
            write_tree(d, files)
            rc, out = run_tool("rename", "--root", d, "--from", "extra_thm", "--to", "αthm")
            self.assertEqual(rc, 0, out)
            long_tok = "a." * 20000 + "foo"
            t0 = time.monotonic()
            palomar_check.comment_aware_rename(long_tok, "foo", "foo_thm")
            self.assertLess(time.monotonic() - t0, 0.2)


if __name__ == "__main__":
    unittest.main()
