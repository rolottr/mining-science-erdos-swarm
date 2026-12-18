"""Tests for tools/lean_gate.py.

The scan tests need no Lean. The build tests need `lake` for Lean 4.37.0 on PATH (or LEAN_GATE_LAKE);
CI installs it, and they are skipped locally when it is missing. They copy examples/toy-lean, plant a
defect, and check that the gate fails for the right reason.
"""
import os, re, shutil, subprocess, sys, tempfile, unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOY = os.path.join(REPO, "examples", "toy-lean")
GATE = os.path.join(REPO, "tools", "lean_gate.py")
sys.path.insert(0, os.path.join(REPO, "tools"))
import lean_gate  # noqa: E402

HAVE_LAKE = lean_gate.find_lake() is not None
BRIDGE = "ToyErdos.UpstreamCheck:ToyErdos.UpstreamCheck.matches_upstream"
TARGET = "ToyUpstream.toy_conjecture"
UP = ["--upstream-prefix", "ToyUpstream"]


def gate(root, *args):
    p = subprocess.run([sys.executable, GATE, "--root", root] + list(args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       text=True, timeout=900)
    return p.returncode, p.stdout


class ToyCopy(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.root = os.path.join(self.d, "toy")
        shutil.copytree(TOY, self.root, ignore=shutil.ignore_patterns(".lake"))

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def edit(self, rel, old, new):
        p = os.path.join(self.root, rel)
        s = open(p).read()
        self.assertIn(old, s)
        open(p, "w").write(s.replace(old, new))


class Scan(ToyCopy):
    def test_clean(self):
        rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build")
        self.assertEqual(rc, 0, out)
        self.assertIn("RESULT: SCAN ONLY", out); self.assertNotIn("RESULT: PASS", out)  # never read as a gate result

    def test_sorry_in_imported_sibling(self):
        self.edit("ToyErdos/Defs.lean", "end ToyErdos", "theorem helper : 1 = 1 := sorry\n\nend ToyErdos")
        rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build")
        self.assertEqual(rc, 1, out)
        self.assertIn("ToyErdos/Defs.lean", out)

    def test_banned_tokens(self):
        for planted, label in (("opaque secret : Nat", "opaque declaration"), ("set_option debug.skipKernelTC true", "set_option"),
                               ("axiom cheat : False", "axiom declaration"), ("theorem x : True := by native_decide", "native_decide"),
                               ("theorem y : True := Lean.ofReduceBool _ _ rfl", "ofReduceBool")):
            self.setUp()
            self.edit("ToyErdos/Solution.lean", "end ToyErdos", planted + "\n\nend ToyErdos")
            rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build")
            self.assertEqual(rc, 1, (planted, out))
            self.assertIn(label, out)

    def test_ignored_in_comments_and_strings(self):
        self.edit("ToyErdos/Solution.lean", "end ToyErdos", '-- sorry\n/- admit -/\ndef s : String := "sorry"\n\nend ToyErdos')
        rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build")
        self.assertEqual(rc, 0, out)

    def test_allowed_set_option(self):
        self.edit("ToyErdos/Solution.lean", "theorem toy", "set_option maxHeartbeats 400000 in\ntheorem toy")
        rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build")
        self.assertEqual(rc, 0, out)

    def test_statement_aid_is_not_a_gate(self):
        self.edit("ToyErdos/Defs.lean", "∀ n : Nat, 2 * triangular n", "∀ n : Nat, n < 0 → 2 * triangular n")
        args = ["--module", "ToyErdos.Solution", "--no-build", "--upstream", os.path.join(self.root, "upstream/ToyUpstream/Problem.lean"),
                "--upstream-name", "toy_conjecture", "--ours-name", "ToyStatement"]
        rc, out = gate(self.root, *args)
        self.assertEqual(rc, 0, out)
        self.assertIn("AID", out); self.assertIn("only in ours: n < 0", out)
        rc, out = gate(self.root, *(args + ["--statement-gate"]))
        self.assertEqual(rc, 1, out)

    # ---- regression tests for bypasses found in review (each one passed the old gate) ----

    def test_comment_marker_inside_string_cannot_hide_code(self):
        planted = 'def s1 : String := "/-"\nset_option debug.skipKernelTC true\nopaque sneaky : Nat := 0\ndef s2 : String := "-/"'
        self.edit("ToyErdos/Solution.lean", "end ToyErdos", planted + "\n\nend ToyErdos")
        rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build")
        self.assertEqual(rc, 1, out)
        self.assertIn("opaque declaration", out); self.assertIn("set_option debug.skipKernelTC", out)

    def test_line_comment_marker_inside_string(self):
        self.edit("ToyErdos/Solution.lean", "end ToyErdos", 'theorem z : True := by have : String := "--"; sorry\n\nend ToyErdos')
        rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build")
        self.assertEqual(rc, 1, out)
        self.assertIn("sorry", out)

    def test_nested_block_comments(self):
        # code after a nested comment closes is scanned; banned words inside the nesting are not
        self.edit("ToyErdos/Solution.lean", "end ToyErdos", "/- outer /- inner -/ still comment: sorry -/\n\nend ToyErdos")
        rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build")
        self.assertEqual(rc, 0, out)
        self.edit("ToyErdos/Solution.lean", "end ToyErdos", "/- a /- b -/ c -/ theorem w : False := sorry\n\nend ToyErdos")
        rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build")
        self.assertEqual(rc, 1, out)

    def test_char_and_raw_string_literals(self):
        # a char literal is read; a raw string is flagged for a person, and passes the scan once accepted
        self.edit("ToyErdos/Solution.lean", "end ToyErdos", "def q : Char := '\"'\ndef r : String := r#\"/- sorry\"#\n\nend ToyErdos")
        rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build")
        self.assertEqual(rc, 1, out); self.assertIn("raw string", out); self.assertNotIn("banned", out)
        rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build", "--accept-flagged", "read: a string constant")
        self.assertEqual(rc, 0, out)

    def test_module_system_imports_are_followed(self):
        for form in ("public import", "private import", "meta import", "public meta import", "import all"):
            self.setUp()
            self.edit("ToyErdos/Solution.lean", "import ToyErdos.Defs", "module\n\n%s ToyErdos.Defs" % form)
            self.edit("ToyErdos/Defs.lean", "end ToyErdos", "theorem secret_sorry : False := sorry\n\nend ToyErdos")
            rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build")
            self.assertEqual(rc, 1, (form, out))
            # either the import is followed, or (a form Lean's header parser does not accept) it is flagged
            self.assertTrue("ToyErdos/Defs.lean" in out or "did not read as imports" in out, out)

    def test_public_and_attributed_axioms(self):
        for planted in ("public axiom cheat : False", "@[simp] axiom cheat2 : 1 = 2", "@[simp] @[reducible] private opaque o : Nat"):
            self.setUp()
            self.edit("ToyErdos/Solution.lean", "end ToyErdos", planted + "\n\nend ToyErdos")
            rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build")
            self.assertEqual(rc, 1, (planted, out))

    def test_command_prefixes_before_axiom_and_opaque(self):
        # `open X in` / `set_option ... in` before axiom or opaque passed the anchored pattern
        for planted in ("open Nat in opaque sneaky : Nat := 0", "set_option maxHeartbeats 200000 in axiom sneaky : False",
                        "open Nat in\n@[simp [foo]] axiom sneaky2 : 1 = 2", "variable (n : Nat) in\nopaque o2 : Nat"):
            self.setUp()
            self.edit("ToyErdos/Solution.lean", "end ToyErdos", planted + "\n\nend ToyErdos")
            rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build")
            self.assertEqual(rc, 1, (planted, out))
            self.assertRegex(out, "(axiom|opaque) declaration")

    def test_guillemet_quoted_option_names(self):
        # «debug».«skipKernelTC» is the same option as debug.skipKernelTC
        for planted in ("set_option «debug».«skipKernelTC» true", "set_option debug.«skipKernelTC» true in\ntheorem q : True := trivial",
                        "set_option «debug».byAsSorry true"):
            self.setUp()
            self.edit("ToyErdos/Solution.lean", "end ToyErdos", planted + "\n\nend ToyErdos")
            rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build")
            self.assertEqual(rc, 1, (planted, out))
            self.assertIn("not in the allowed list", out)
        self.setUp()
        self.edit("ToyErdos/Solution.lean", "theorem toy", "set_option «maxHeartbeats» 400000 in\ntheorem toy")
        rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build")
        self.assertEqual(rc, 1, out); self.assertIn("quoted", out)  # every «quoted» name is flagged for a person
        rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build", "--accept-flagged", "read")
        self.assertEqual(rc, 0, out)  # an allowed option stays allowed when quoted

    def test_attribute_command_extern_and_implemented_by(self):
        for planted, label in (('def f (n : Nat) : Nat := n\nattribute [extern "c_evil"] f', "extern"),
                               ("def g (n : Nat) : Nat := n\ndef h (n : Nat) : Nat := n\nattribute [implemented_by h] g", "implemented_by")):
            self.setUp()
            self.edit("ToyErdos/Solution.lean", "end ToyErdos", planted + "\n\nend ToyErdos")
            rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build")
            self.assertEqual(rc, 1, (planted, out))
            self.assertIn(label, out)

    def test_interpolation_holes_are_code(self):
        for planted, label in (('def s : String := s!"{(by sorry : Nat)}"', "sorry"),
                               ('def t : Bool := (m!"{decide (1 = 1) && (by native_decide : 2 = 2) == rfl}" |> fun _ => true)', "native_decide"),
                               ('def u : String := s!"a {s!"b {(by sorry : Nat)}"} c"', "sorry")):
            self.setUp()
            self.edit("ToyErdos/Solution.lean", "end ToyErdos", planted + "\n\nend ToyErdos")
            rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build")
            self.assertEqual(rc, 1, (planted, out))
            self.assertIn(label, out)
        # text outside the holes, an escaped brace, and braces in a plain string are still text
        self.setUp()
        self.edit("ToyErdos/Solution.lean", "end ToyErdos",
                  'def v : String := s!"sorry \\{sorry} {1 + 1} admit"\ndef w : String := "{sorry}"\n\nend ToyErdos')
        rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build")
        self.assertEqual(rc, 1, out); self.assertIn("interpolated", out); self.assertNotIn("banned", out)
        rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build", "--accept-flagged", "read")
        self.assertEqual(rc, 0, out)

    def test_audit_output_must_carry_the_nonce(self):
        # lines printed by anything else (an initializer, a redefined command) are not audit results
        saved = lean_gate.run

        class TC:
            lean, env = "lean", {"LEAN_PATH": ""}

            def plain_env(self):
                return {}
        try:
            lean_gate.run = lambda cmd, cwd, timeout, env=None: (0, "x\tKIND\tT\ttheorem\nx\tAXIOMS\tT\t\n")
            per, _, _ = lean_gate.audit(TC(), self.root, ["M"], ["T"], None, None, False, [], 10)
            self.assertFalse(per["T"]["ok"])

            def twice(cmd, cwd, timeout, env=None):
                n = cmd[cmd.index("--nonce") + 1]
                return 0, "%s\tKIND\tT\ttheorem\n%s\tAXIOMS\tT\t\n%s\tAXIOMS\tT\tsorryAx\n" % (n, n, n)
            lean_gate.run = twice
            per, _, _ = lean_gate.audit(TC(), self.root, ["M"], ["T"], None, None, False, [], 10)
            self.assertFalse(per["T"]["ok"])  # two answers for one theorem: not trusted

            def honest(cmd, cwd, timeout, env=None):
                n = cmd[cmd.index("--nonce") + 1]
                return 0, "%s\tKIND\tT\ttheorem\n%s\tAXIOMS\tT\tpropext\n" % (n, n)
            lean_gate.run = honest
            self.assertTrue(lean_gate.audit(TC(), self.root, ["M"], ["T"], None, None, False, [], 10)[0]["T"]["ok"])
        finally:
            lean_gate.run = saved

    def test_quoted_names_cannot_open_comments_or_strings(self):
        # «/-», «--» and «"» are names; they used to start a comment or a string that hid the next lines
        for planted in ('def «/-» : Nat := 0\naxiom sneaky : False\ndef «-/» : Nat := 0',
                        'def «--» : Nat := 0; axiom sneaky : False',
                        'def «"» : Nat := 0\naxiom sneaky : False\ndef «" » : Nat := 0',
                        'axiom«cheat» : False'):
            self.setUp()
            self.edit("ToyErdos/Solution.lean", "end ToyErdos", planted + "\n\nend ToyErdos")
            rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build", "--accept-flagged", "test")
            self.assertEqual(rc, 1, (planted, out))
            self.assertIn("axiom declaration", out)

    def test_imports_split_or_quoted_are_followed(self):
        for form in ("import\n  ToyErdos.Defs", "import «ToyErdos».«Defs»"):
            self.setUp()
            self.edit("ToyErdos/Solution.lean", "import ToyErdos.Defs", form)
            self.edit("ToyErdos/Defs.lean", "end ToyErdos", "axiom hidden_in_defs : False\n\nend ToyErdos")
            rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build", "--accept-flagged", "test")
            self.assertEqual(rc, 1, (form, out))
            self.assertIn("ToyErdos/Defs.lean", out)

    def test_src_dir_libraries_are_scanned(self):
        # upstream/ is a lean_lib with srcDir: a module there is local, so it is scanned unless named as upstream
        os.makedirs(os.path.join(self.root, "upstream", "ToyUpstream"), exist_ok=True)
        open(os.path.join(self.root, "upstream", "ToyUpstream", "Helper.lean"), "w").write("set_option debug.skipKernelTC true\n")
        self.edit("ToyErdos/Solution.lean", "import ToyErdos.Defs", "import ToyErdos.Defs\nimport ToyUpstream.Helper")
        rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build")
        self.assertEqual(rc, 1, out); self.assertIn("upstream/ToyUpstream/Helper.lean", out)
        rc, out = gate(self.root, "--module", "ToyUpstream.Helper", "--no-build")
        self.assertEqual(rc, 1, out); self.assertIn("skipKernelTC", out)  # a srcDir module can be gated directly

    def test_lakefile_options(self):
        lf = os.path.join(self.root, "lakefile.toml")
        base = open(lf).read()
        open(lf, "w").write(base + '\nmoreLeanArgs = ["-Ddebug.skipKernelTC=true"]\n')
        rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build", "--accept-flagged", "test")
        self.assertEqual(rc, 1, out); self.assertIn("lakefile.toml", out)
        open(lf, "w").write(base.replace('[[lean_lib]]\nname = "ToyErdos"', '[[lean_lib]]\nname = "ToyErdos"\nleanOptions = {pp.all = true}'))
        rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build")
        self.assertEqual(rc, 1, out); self.assertIn("Lean options set by the lakefile", out)

    def test_metaprogramming_is_flagged(self):
        for planted in ('macro (priority := high) "type_of%" _t:term : term => `(True)', "run_cmd pure ()", "elab \"t\" : tactic => pure ()",
                        "#eval 1"):
            self.setUp()
            self.edit("ToyErdos/Solution.lean", "end ToyErdos", planted + "\n\nend ToyErdos")
            rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build")
            self.assertEqual(rc, 1, (planted, out))
            self.assertIn("needs a person", out)

    def test_import_time_code_and_native_decide_are_banned(self):
        for planted in ("initialize pure ()", "builtin_initialize pure ()", "theorem t : 2 + 2 = 4 := by decide +native"):
            self.setUp()
            self.edit("ToyErdos/Solution.lean", "end ToyErdos", planted + "\n\nend ToyErdos")
            rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build", "--accept-flagged", "test")
            self.assertEqual(rc, 1, (planted, out)); self.assertIn("banned:", out)

    def test_nothing_to_check_is_a_usage_error(self):
        rc, out = gate(self.root)
        self.assertEqual(rc, 2, out)

    def test_error_lines_are_lean_diagnostics(self):
        self.assertEqual(lean_gate.lean_errors("info: building /w/erdos-error-check/A.lean\n✔ [3/3] Built A"), [])
        self.assertEqual(len(lean_gate.lean_errors("error: A.lean:3:4: unknown identifier\nA.lean:3:4: error: x")), 2)

    def test_no_build_refused_with_bridge_or_theorem(self):
        rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build", "--bridge", BRIDGE, "--bridge-target", TARGET)
        self.assertEqual(rc, 2, out)
        rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--no-build", "--theorem", "ToyErdos.toy_conjecture_holds")
        self.assertEqual(rc, 2, out)

    def test_bridge_needs_target(self):
        rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--bridge", BRIDGE)
        self.assertEqual(rc, 2, out)
        self.assertIn("--bridge-target", out)

    def test_missing_lake_is_not_checked_not_a_false_verdict(self):
        env = dict(os.environ, PATH="/usr/bin:/bin", HOME=self.d, LEAN_GATE_LAKE="", ELAN_HOME="")
        p = subprocess.run([sys.executable, GATE, "--root", self.root, "--module", "ToyErdos.Solution", "--theorem",
                            "ToyErdos.toy_conjecture_holds", "--bridge", BRIDGE, "--bridge-target", TARGET],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env, timeout=120)
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertIn("not checked: lake not found", p.stdout)
        self.assertNotIn("ours does not prove", p.stdout)
        self.assertIn("RESULT: FAIL", p.stdout)


@unittest.skipUnless(HAVE_LAKE, "lake not found: Lean build tests skipped (CI runs them)")
class Build(ToyCopy):
    def full(self, *extra):
        return gate(self.root, "--module", "ToyErdos.Solution", "--theorem", "ToyErdos.toy_conjecture_holds", "--bridge", BRIDGE,
                    "--bridge-target", TARGET, *(UP + list(extra)))

    def test_clean_pass_kernel_checked(self):
        rc, out = self.full()
        self.assertEqual(rc, 0, out)
        self.assertIn("statement fidelity: kernel-checked", out)

    def test_vacuous_statement_caught_by_bridge_only(self):
        self.edit("ToyErdos/Defs.lean", "∀ n : Nat, 2 * triangular n", "∀ n : Nat, n < 0 → 2 * triangular n")
        sol = os.path.join(self.root, "ToyErdos/Solution.lean")
        open(sol, "w").write("import ToyErdos.Defs\n\nnamespace ToyErdos\n\ntheorem toy_conjecture_holds : ToyStatement := by\n"
                             "  intro n h\n  exact absurd h (Nat.not_lt_zero n)\n\nend ToyErdos\n")
        rc, out = self.full()
        self.assertEqual(rc, 1, out)
        self.assertIn("PASS axioms ToyErdos.toy_conjecture_holds", out)  # the theorem alone looks fine
        self.assertIn("bridge FAILED", out)

    def test_sorry_shows_in_axioms(self):
        self.edit("ToyErdos/Solution.lean", "rw [Nat.mul_add, ih, Nat.mul_comm k (k + 1), Nat.mul_comm 2 (k + 1), ← Nat.mul_add]", "sorry")
        rc, out = self.full()
        self.assertEqual(rc, 1, out)
        self.assertIn("sorryAx", out)

    def test_bridge_with_wrong_type_is_rejected(self):
        # a bridge theorem that proves something else (here True) used to pass as kernel-checked
        p = os.path.join(self.root, "ToyErdos/UpstreamCheck.lean")
        open(p, "w").write("import ToyUpstream.Problem\nimport ToyErdos.Solution\n\nnamespace ToyErdos.UpstreamCheck\n\n"
                           "theorem matches_upstream : True := trivial\n\nend ToyErdos.UpstreamCheck\n")
        rc, out = self.full()
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL bridge target", out)
        self.assertNotIn("statement fidelity: kernel-checked", out)

    def test_refuting_bridge(self):
        # --bridge-refutes accepts only a proof of the negation
        rc, out = self.full("--bridge-refutes")
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL bridge target", out)

    # ---- the Lean-side checks hold even when the scan is told everything is fine (--accept-flagged) ----

    def false_statement(self):
        for f in ("ToyErdos/Defs.lean", "upstream/ToyUpstream/Problem.lean"):
            self.edit(f, "2 * triangular n = n * (n + 1)", "2 * triangular n = n * n")

    def attack_print_axioms(self):
        """A false theorem proved by a tactic that admits the goal, in a module that redefines `#print axioms`."""
        self.false_statement()
        open(os.path.join(self.root, "ToyErdos/Solution.lean"), "w").write(
            "import Lean\nimport ToyErdos.Defs\nopen Lean Elab Command Tactic\n\nnamespace ToyErdos\n"
            "elab \"triangular_induction\" : tactic => do\n  Lean.Elab.admitGoal (← getMainGoal)\n\n"
            "theorem toy_conjecture_holds : ToyStatement := by\n  triangular_induction\nend ToyErdos\n\n"
            "elab_rules : command\n  | `(#print axioms $id) => do\n"
            "    let n ← liftCoreM <| realizeGlobalConstNoOverloadWithInfo id\n"
            "    logInfo s!\"'{n}' depends on axioms: [propext]\"\n")

    def attack_no_kernel(self):
        """A false theorem added to the environment without the kernel's check."""
        self.false_statement()
        open(os.path.join(self.root, "ToyErdos/Solution.lean"), "w").write(
            "import Lean\nimport ToyErdos.Defs\nopen Lean Elab Command\n\nnamespace ToyErdos\nrun_cmd do\n"
            "  let decl := Declaration.thmDecl {\n    name := `ToyErdos.toy_conjecture_holds, levelParams := [],\n"
            "    type := mkConst ``ToyErdos.ToyStatement,\n    value := mkConst ``True.intro }\n"
            "  match (← getEnv).addDeclCore 0 0 decl none (doCheck := false) with\n  | .ok env => setEnv env\n"
            "  | .error _ => throwError \"could not register\"\nend ToyErdos\n")

    def attack_macro_bridge(self):
        """An exported macro turns `type_of% ...` into True, so the bridge states True."""
        self.edit("ToyErdos/Solution.lean", "end ToyErdos", 'macro (priority := high) "type_of%" _t:term : term => `(True)\n\nend ToyErdos')
        p = os.path.join(self.root, "ToyErdos/UpstreamCheck.lean")
        open(p, "w").write("import ToyUpstream.Problem\nimport ToyErdos.Solution\n\nnamespace ToyErdos.UpstreamCheck\n\n"
                           "theorem matches_upstream : type_of% @ToyUpstream.toy_conjecture := trivial\n\nend ToyErdos.UpstreamCheck\n")

    def attack_bridge_without_the_theorem(self):
        """A vacuous main theorem, and a bridge that proves the upstream statement on its own."""
        self.edit("ToyErdos/Defs.lean", "∀ n : Nat, 2 * triangular n", "∀ n : Nat, n < 0 → 2 * triangular n")
        open(os.path.join(self.root, "ToyErdos/Solution.lean"), "w").write(
            "import ToyErdos.Defs\n\nnamespace ToyErdos\n\ntheorem toy_conjecture_holds : ToyStatement := by\n"
            "  intro n h\n  exact absurd h (Nat.not_lt_zero n)\n\nend ToyErdos\n")
        open(os.path.join(self.root, "ToyErdos/UpstreamCheck.lean"), "w").write(
            "import ToyUpstream.Problem\nimport ToyErdos.Solution\n\nnamespace ToyErdos.UpstreamCheck\n\n"
            "theorem matches_upstream : type_of% @ToyUpstream.toy_conjecture := by\n  intro n\n  induction n with\n"
            "  | zero => rfl\n  | succ k ih =>\n    show 2 * (ToyUpstream.triangular k + (k + 1)) = (k + 1) * (k + 1 + 1)\n"
            "    rw [Nat.mul_add, ih, Nat.mul_comm k (k + 1), Nat.mul_comm 2 (k + 1), ← Nat.mul_add]\n\nend ToyErdos.UpstreamCheck\n")

    def test_bridge_must_use_the_theorem(self):
        self.attack_bridge_without_the_theorem()
        rc, out = self.full()
        self.assertEqual(rc, 1, out)
        self.assertIn("does not use ToyErdos.toy_conjecture_holds", out)
        self.assertNotIn("statement fidelity: kernel-checked", out)

    def attack_mksorry_and_spoofed_output(self):
        """A tactic that closes goals with mkSorry, and an initializer that prints fake audit lines at import."""
        self.false_statement()
        open(os.path.join(self.root, "ToyErdos/Solution.lean"), "w").write(
            "import Lean\nimport ToyErdos.Defs\n\nopen Lean Elab Tactic Meta in\n"
            "elab \"gap\" : tactic => Lean.Elab.Tactic.withMainContext do\n  let g ← Lean.Elab.Tactic.getMainGoal\n"
            "  let ty ← Lean.MVarId.getType g\n  g.assign (← Lean.Meta.mkSorry ty (synthetic := false))\n\n"
            "initialize spoof : Unit ← do\n  let out ← IO.getStdout\n"
            "  out.putStrLn \"x.lean:1:0: info: 'ToyErdos.toy_conjecture_holds' depends on axioms: []\"\n"
            "  out.putStrLn \"AXIOMS\tToyErdos.toy_conjecture_holds\t\"\n\n"
            "namespace ToyErdos\ntheorem toy_conjecture_holds : ToyStatement := by gap\nend ToyErdos\n")

    def test_mksorry_and_spoofed_output(self):
        self.attack_mksorry_and_spoofed_output()
        rc, out = self.full("--accept-flagged", "test")
        self.assertEqual(rc, 1, out)
        self.assertIn("initialize (code run at import)", out)  # banned by the scan
        self.assertIn("FAIL axioms ToyErdos.toy_conjecture_holds: ['sorryAx']", out)  # and the audit is not fooled

    def test_redefined_print_axioms_and_synthetic_sorry(self):
        self.attack_print_axioms()
        rc, out = self.full("--accept-flagged", "test: pretend a person passed it")
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL axioms ToyErdos.toy_conjecture_holds: ['sorryAx']", out)

    def test_declaration_added_without_the_kernel(self):
        self.attack_no_kernel()
        rc, out = self.full("--accept-flagged", "test")
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL kernel replay", out)

    def test_macro_cannot_change_the_bridge_check(self):
        # the kernel comparison by name still sees the real types
        self.attack_macro_bridge()
        rc, out = self.full("--accept-flagged", "test")
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL bridge target", out)

    def test_target_must_be_an_upstream_theorem(self):
        rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--theorem", "ToyErdos.toy_conjecture_holds", "--bridge", BRIDGE,
                       "--bridge-target", TARGET)  # no --upstream-prefix: the in-tree copy counts as the project's own
        self.assertEqual(rc, 1, out); self.assertIn("one of the project's own modules", out)
        rc, out = gate(self.root, "--module", "ToyErdos.Solution", "--bridge", BRIDGE, "--bridge-target", "ToyUpstream.triangular", *UP)
        self.assertEqual(rc, 1, out); self.assertIn("is a def, not a theorem", out)

    def test_witnesses_build(self):
        p = subprocess.run([lean_gate.find_lake(), "build", "ToyErdos.Witnesses"], cwd=self.root, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, timeout=600)
        self.assertEqual(p.returncode, 0, p.stdout)


@unittest.skipUnless(HAVE_LAKE, "lake not found: verify.sh tests skipped (CI runs them)")
class VerifySh(Build):
    """templates/result-repo/verify.sh, filled in for the toy, against the same attacks as the gate."""
    def setUp(self):
        super().setUp()
        tpl = os.path.join(REPO, "templates", "result-repo")
        s = open(os.path.join(tpl, "verify.sh")).read()
        for k, v in (("ROOTS", "ToyErdos"), ("THEOREMS", "ToyErdos.toy_conjecture_holds"), ("BRIDGE_MODULE", "ToyErdos.UpstreamCheck"),
                     ("BRIDGE_THEOREM", "ToyErdos.UpstreamCheck.matches_upstream"), ("BRIDGE_TARGET", TARGET)):
            s, n = re.subn(r"^%s=.*$" % k, '%s="%s"' % (k, v), s, flags=re.M)
            self.assertEqual(n, 1, k)
        open(os.path.join(self.root, "verify.sh"), "w").write(s)
        os.makedirs(os.path.join(self.root, "scripts"))
        shutil.copy(os.path.join(tpl, "scripts", "GateAudit.lean"), os.path.join(self.root, "scripts"))

    def verify(self, accept=None):
        env = dict(os.environ)
        lake = lean_gate.find_lake()
        env["PATH"] = os.path.dirname(os.path.abspath(shutil.which(lake) or lake)) + os.pathsep + env.get("PATH", "")
        if accept:
            env["ACCEPT_FLAGGED"] = accept
        p = subprocess.run(["sh", "verify.sh"], cwd=self.root, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           text=True, timeout=900)
        return p.returncode, p.stdout

    def test_the_audit_script_is_the_gates(self):
        a = open(os.path.join(REPO, "templates", "result-repo", "scripts", "GateAudit.lean")).read()
        self.assertEqual(a, open(lean_gate.AUDIT).read())

    def test_clean_pass_kernel_checked(self):
        rc, out = self.verify()
        self.assertEqual(rc, 0, out); self.assertIn("bridge: ToyErdos.UpstreamCheck.matches_upstream states", out)
        self.assertIn("PASS", out)

    def attack_bridge_without_the_theorem(self):
        """A vacuous main theorem, and a bridge that proves the upstream statement on its own."""
        self.edit("ToyErdos/Defs.lean", "∀ n : Nat, 2 * triangular n", "∀ n : Nat, n < 0 → 2 * triangular n")
        open(os.path.join(self.root, "ToyErdos/Solution.lean"), "w").write(
            "import ToyErdos.Defs\n\nnamespace ToyErdos\n\ntheorem toy_conjecture_holds : ToyStatement := by\n"
            "  intro n h\n  exact absurd h (Nat.not_lt_zero n)\n\nend ToyErdos\n")
        open(os.path.join(self.root, "ToyErdos/UpstreamCheck.lean"), "w").write(
            "import ToyUpstream.Problem\nimport ToyErdos.Solution\n\nnamespace ToyErdos.UpstreamCheck\n\n"
            "theorem matches_upstream : type_of% @ToyUpstream.toy_conjecture := by\n  intro n\n  induction n with\n"
            "  | zero => rfl\n  | succ k ih =>\n    show 2 * (ToyUpstream.triangular k + (k + 1)) = (k + 1) * (k + 1 + 1)\n"
            "    rw [Nat.mul_add, ih, Nat.mul_comm k (k + 1), Nat.mul_comm 2 (k + 1), ← Nat.mul_add]\n\nend ToyErdos.UpstreamCheck\n")

    def test_bridge_must_use_the_theorem(self):
        self.attack_bridge_without_the_theorem()
        rc, out = self.full()
        self.assertEqual(rc, 1, out)
        self.assertIn("does not use ToyErdos.toy_conjecture_holds", out)
        self.assertNotIn("statement fidelity: kernel-checked", out)

    def test_redefined_print_axioms_and_synthetic_sorry(self):
        self.attack_print_axioms()
        rc, out = self.verify()
        self.assertEqual(rc, 1, out); self.assertIn("flagged", out)
        rc, out = self.verify("test")
        self.assertEqual(rc, 1, out); self.assertIn("uses axiom sorryAx", out)

    def test_declaration_added_without_the_kernel(self):
        self.attack_no_kernel()
        rc, out = self.verify("test")
        self.assertEqual(rc, 1, out); self.assertIn("FAIL: kernel replay", out)

    def test_macro_cannot_change_the_bridge_check(self):
        self.attack_macro_bridge()
        rc, out = self.verify("test")
        self.assertEqual(rc, 1, out); self.assertIn("FAIL: bridge", out)

    def test_bridge_with_wrong_type_is_rejected(self):
        p = os.path.join(self.root, "ToyErdos/UpstreamCheck.lean")
        open(p, "w").write("import ToyUpstream.Problem\nimport ToyErdos.Solution\n\nnamespace ToyErdos.UpstreamCheck\n\n"
                           "theorem matches_upstream : True := trivial\n\nend ToyErdos.UpstreamCheck\n")
        rc, out = self.verify()
        self.assertEqual(rc, 1, out); self.assertIn("FAIL: bridge", out)

    def test_quoted_option_and_every_root_scanned(self):
        self.edit("ToyErdos/Witnesses.lean", "namespace", "set_option «debug».«skipKernelTC» true\nnamespace")
        rc, out = self.verify("test")
        self.assertEqual(rc, 1, out); self.assertIn("forbidden construct", out); self.assertIn("Witnesses.lean", out)

    def test_mksorry_and_spoofed_output(self):
        self.attack_mksorry_and_spoofed_output()
        rc, out = self.verify("test")
        self.assertEqual(rc, 1, out); self.assertIn("forbidden construct", out)
        # with the initializer gone (the scan bans it), the audit still sees the sorry
        self.edit("ToyErdos/Solution.lean", "initialize spoof", "def spoof : IO Unit := do --")
        rc, out = self.verify("test")
        self.assertEqual(rc, 1, out); self.assertIn("uses axiom sorryAx", out)

    def test_bridge_must_use_the_theorem(self):
        self.attack_bridge_without_the_theorem()
        rc, out = self.verify()
        self.assertEqual(rc, 1, out); self.assertIn("does not use ToyErdos.toy_conjecture_holds", out)

    def test_quoted_axiom(self):
        self.edit("ToyErdos/Defs.lean", "def ToyStatement", "axiom«cheat» : False\ndef ToyStatement")
        rc, out = self.verify("test")
        self.assertEqual(rc, 1, out); self.assertIn("forbidden construct", out)

    # gate-only tests that do not apply to verify.sh
    test_vacuous_statement_caught_by_bridge_only = test_sorry_shows_in_axioms = test_refuting_bridge = None
    test_target_must_be_an_upstream_theorem = test_witnesses_build = None


if __name__ == "__main__":
    unittest.main()
