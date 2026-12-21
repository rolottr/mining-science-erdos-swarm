"""Offline tests for the swarm tools and repo scripts. No network, no API key, no Lean needed.

Run: python3 -m unittest discover -s tests -v
"""
import json, os, re, shutil, subprocess, sys, tempfile, textwrap, time, unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(REPO, "tools")
SCRIPTS = os.path.join(REPO, "scripts")
sys.path.insert(0, TOOLS)


sys.path.insert(0, TOOLS)
import lean_gate  # noqa: E402
HAVE_LAKE = lean_gate.find_lake() is not None


def write(path, text):
    with open(path, "w") as f:
        f.write(text)


def run(args, cwd=None, env=None, timeout=60):
    e = dict(os.environ, **(env or {}))
    p = subprocess.run([sys.executable] + args, cwd=cwd, env=e, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       text=True, timeout=timeout)
    return p.returncode, p.stdout


class SanitizeScan(unittest.TestCase):
    def scan(self, text, extra=None, args=()):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "f.md"), "w").write(text)
            if extra is not None:
                open(os.path.join(d, ".sanitize-extra.txt"), "w").write(extra)
            return run([os.path.join(SCRIPTS, "sanitize_scan.py"), "--root", d] + list(args))

    def test_clean(self):
        rc, out = self.scan("Plain prose about Lean and Codex. Author rolottr.\n")
        self.assertEqual(rc, 0, out)

    def test_findings(self):
        planted = ["mail me at someone" + "@" + "example.com", "/Us" + "ers/alice/projects", "10.0.0." + "12",
                   "ctx" + "_0123456789ab", "gh" + "p_" + "a" * 36, "s" + "k-" + "b" * 30, "ss" + "h runner" + "@" + "buildbox"]
        rc, out = self.scan("\n".join(planted) + "\n")
        self.assertEqual(rc, 1)
        for label in ("email address", "home path", "IPv4 literal", "orchestrator id", "GitHub token", "API key", "ssh target"):
            self.assertIn(label, out)

    def test_allowed(self):
        rc, out = self.scan("85008132+rolottr" + "@users.noreply.github.com and noreply" + "@github.com and user" + "@host and <your email>\n"
                            "uses: actions/checkout" + "@v4 and gitleaks/gitleaks-action" + "@v2\n")
        self.assertEqual(rc, 0, out)

    def test_allow_marker(self):
        rc, out = self.scan("example 192.168.0." + "1  sanitize: allow(192.168.0." + "1)\n")
        self.assertEqual(rc, 0, out)
        # Bare sanitize: allow must not suppress findings, nor hide a second match or deny-list hit
        rc, out = self.scan("example 192.168.0." + "1  sanitize: allow\n")
        self.assertEqual(rc, 1, out)
        rc, out = self.scan("example 192.168.0." + "1 /Us" + "ers/alice/x  sanitize: allow(192.168.0." + "1)\n")
        self.assertEqual(rc, 1, out)
        self.assertIn("home path", out)
        rc, out = self.scan("hello Acme  sanitize: allow(Acme)\n", extra="acme\n")
        self.assertEqual(rc, 1, out)
        self.assertIn("personal deny-list", out)
        # Secrets are redacted in diagnostics and cannot be suppressed with allow()
        tok = "gh" + "p_" + "a" * 36
        rc, out = self.scan(tok + " sanitize: allow(" + tok + ")\n")
        self.assertEqual(rc, 1, out)
        self.assertNotIn(tok, out)
        self.assertIn("[redacted,", out)

    def test_extra_and_require(self):
        rc, out = self.scan("hello Acme corp\n", extra="acme\n")
        self.assertEqual(rc, 1)
        self.assertIn("personal deny-list", out)
        self.assertNotIn("acme", out.lower().split("deny-list")[1][:40])  # the entry itself is not echoed
        rc, out = self.scan("hello\n", args=["--require-extra", "--extra", "/nonexistent"])
        self.assertEqual(rc, 2)
        # Empty deny-list file must also fail --require-extra
        rc, out = self.scan("hello\n", extra="# comments only\n", args=["--require-extra"])
        self.assertEqual(rc, 2)

    def test_staged_unicode_and_nogit_fail_closed(self):
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(["git", "-C", d, "init", "-q"], check=True)
            extra = os.path.join(d, ".sanitize-extra.txt")
            write(extra, "fixture-secret-string\n")
            f = os.path.join(d, "example.md")
            write(f, "fixture-secret-string\n")
            subprocess.run(["git", "-C", d, "add", "example.md"], check=True)
            write(f, "ok\n")  # working copy cleaned after staging
            rc, out = run([os.path.join(SCRIPTS, "sanitize_scan.py"), "--root", d, "--staged", "--require-extra"])
            self.assertEqual(rc, 1, out)
            self.assertIn("staged:example.md", out)
            # Unicode filename must be scanned properly without Git C-quoting loss
            u = os.path.join(d, "café.md")
            write(u, "fixture-secret-string\n")
            subprocess.run(["git", "-C", d, "add", "café.md"], check=True)
            rc, out = run([os.path.join(SCRIPTS, "sanitize_scan.py"), "--root", d, "--require-extra"])
            self.assertEqual(rc, 1, out)
            self.assertIn("café.md", out)
        with tempfile.TemporaryDirectory() as nogit:
            rc, out = run([os.path.join(SCRIPTS, "sanitize_scan.py"), "--root", nogit, "--git-history"])
            self.assertEqual(rc, 2, out)


class LintDocs(unittest.TestCase):
    def test_documented_commands_carry_their_required_flags(self):
        """Every command shown in docs, skills, prompts and templates must run as written: lean_gate.py with
        --bridge needs --bridge-target, and release_check.py decls/clone need --prior-work or --allow-stale."""
        p = subprocess.run(["git", "-C", REPO, "ls-files", "-z", "*.md", "*.sh", "*.yml", "*.yaml", "Makefile"],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8", "replace"))
        files = [f.decode("utf-8", "surrogateescape") for f in p.stdout.split(b"\x00") if f]
        self.assertGreater(len(files), 20, "git ls-files returned unexpectedly few files")
        bad = []
        for rel in files:
            with open(os.path.join(REPO, rel), encoding="utf-8") as fh:
                text = fh.read()
            # commands: fenced blocks (continuation lines joined) and inline code spans (line breaks joined)
            cmds = []
            for block in re.findall(r"```[^\n]*\n(.*?)```", text, re.S):
                cmds += block.replace("\\\n", " ").splitlines()
            cmds += re.findall(r"`([^`]+)`", re.sub(r"```.*?```", "", text, flags=re.S).replace("\n", " "))
            if rel.endswith((".sh", ".yml", ".yaml")) or rel == "Makefile":
                cmds += text.replace("\\\n", " ").splitlines()
            for c in cmds:
                if re.search(r"lean_gate\.py\b.*--bridge\s+\S", c) and "--bridge-target" not in c:
                    bad.append((rel, c.strip()))
                if re.search(r"release_check\.py\s+(decls|clone)\s+\S", c) and not re.search(r"--prior-work|--allow-stale", c):
                    bad.append((rel, c.strip()))
                # lean_gate.py with options needs something to check (or elides the options with ...)
                if re.search(r"lean_gate\.py\s+--", c) and not re.search(r"--module|--file|--bridge|--help|\.\.\.", c):
                    bad.append((rel, c.strip()))
                if re.search(r"attempts\.py\s+(show|check)\s+\S", c) and "--file" not in c:
                    bad.append((rel, c.strip()))
        self.assertEqual(bad, [])

    def test_overclaim_and_codes(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("lint_docs", os.path.join(SCRIPTS, "lint_docs.py"))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
            f.write("We solved it, a breakthrough. Status " + "CONVERGED" + "_OPEN.\nThe first step is new.\n"
                    "`CODE_IN_BACKTICKS` is fine.\nA quoted bad example: breakthrough lint: allow\n")
        try:
            res = m.lint_prose(f.name)
        finally:
            os.unlink(f.name)
        self.assertEqual(len([r for r in res if "overclaim" in r]), 2, res)
        self.assertEqual(len([r for r in res if "status code" in r]), 1, res)

    def test_result_readme(self):
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
            f.write("# R\n## What is not claimed\n## Prior work\nChecked 2030-01-01.\n## AI involvement\n## How to verify\nEvidence: Lean.\n")
        try:
            rc, out = run([os.path.join(SCRIPTS, "lint_docs.py"), "--result-readme", f.name])
            self.assertEqual(rc, 0, out)
            with open(f.name, "w") as g:
                g.write("# R\nNothing else.\n")
            rc, out = run([os.path.join(SCRIPTS, "lint_docs.py"), "--result-readme", f.name])
            self.assertEqual(rc, 1)
            self.assertIn("What is not claimed", out)
        finally:
            os.unlink(f.name)

    def test_repo_prose_and_results_template(self):
        rc, out = run([os.path.join(SCRIPTS, "lint_docs.py"), "--quiet"])
        self.assertEqual(rc, 0, out)
        rc, out = run([os.path.join(SCRIPTS, "lint_docs.py"), "--results",
                       os.path.join(REPO, "templates", "research", "results.json")])
        self.assertEqual(rc, 0, out)

    def test_results_file_rejects_bad_labels(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"results": [{"problem": "x", "checked_by": "vibes", "prior_work_checked": "last week"}]}, f)
        try:
            rc, out = run([os.path.join(SCRIPTS, "lint_docs.py"), "--results", f.name])
        finally:
            os.unlink(f.name)
        self.assertEqual(rc, 1, out)
        self.assertIn("checked_by", out)
        self.assertIn("YYYY-MM-DD", out)

    def test_links_and_repo_paths(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("lint_docs", os.path.join(SCRIPTS, "lint_docs.py"))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "docs"))
            with open(os.path.join(d, "docs", "a.md"), "w") as f:
                f.write("# A\n## Real heading\n")
            with open(os.path.join(d, "README.md"), "w") as f:
                f.write("[ok](docs/a.md#real-heading) [gone](docs/gone.md) [bad anchor](docs/a.md#nope)\n"
                        "`tools/missing.py` and `docs/a.md`\n<!-- [hidden](docs/later.png) -->\n")
            res = m.lint_links(os.path.join(d, "README.md"), d)
        self.assertEqual(len(res), 3, res)
        self.assertTrue(any("gone.md" in r for r in res) and any("#nope" in r for r in res) and any("missing.py" in r for r in res))

    def test_negation_and_citation_sections(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("lint_docs", os.path.join(SCRIPTS, "lint_docs.py"))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
            f.write("# R\nThis does not solve Erd\u0151s Problem #N.\nIt is not a breakthrough.\n"
                    "## Prior work\nSmith (2001). Proves the conjecture for graphs of treewidth at most 6.\n"
                    "## Limits\nThis proves the conjecture.\n")
        try:
            res = m.lint_prose(f.name)
        finally:
            os.unlink(f.name)
        self.assertEqual(len(res), 1, res)
        self.assertIn("proves the conjecture", res[0])


class Attempts(unittest.TestCase):
    def test_add_show_check(self):
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "a.tsv")
            for kept in ("no", "yes"):
                rc, out = run([os.path.join(TOOLS, "attempts.py"), "add", "--file", f, "--problem", "99999", "--seat", "A",
                               "--family", "openai", "--hypothesis", "h\twith tab", "--ran", "x", "--result", "r", "--kept", kept])
                self.assertEqual(rc, 0, out)
            rc, out = run([os.path.join(TOOLS, "attempts.py"), "show", "--file", f, "--problem", "#99999"])
            self.assertIn("2 earlier attempts on #99999 (1 kept)", out)
            rc, out = run([os.path.join(TOOLS, "attempts.py"), "show", "--file", os.path.join(d, "absent.tsv"), "--problem", "99999"])
            self.assertEqual(rc, 0, out); self.assertIn("0 earlier attempts", out)
            for i in range(25):
                run([os.path.join(TOOLS, "attempts.py"), "add", "--file", f, "--problem", "99999", "--seat", "A",
                     "--family", "openai", "--hypothesis", "hyp-%d" % i, "--ran", "x", "--result", "r", "--kept", "no"])
            rc, out = run([os.path.join(TOOLS, "attempts.py"), "show", "--file", f, "--problem", "99999", "--all"])
            self.assertEqual(rc, 0, out); self.assertIn("hyp-0", out); self.assertIn("hyp-24", out)
            rc, out = run([os.path.join(TOOLS, "attempts.py"), "check", "--file", f])
            self.assertEqual(rc, 0, out)
            open(f, "a").write("bad\trow\n")
            rc, out = run([os.path.join(TOOLS, "attempts.py"), "check", "--file", f])
            self.assertEqual(rc, 1)


class Crosscheck(unittest.TestCase):
    def cc(self, *args):
        return run([os.path.join(TOOLS, "crosscheck.py")] + list(args))

    def test_cases(self):
        self.assertEqual(self.cc("--a", "printf 'a  \\n\\nb\\n'", "--b", "printf 'a\\nb'")[0], 0)
        self.assertEqual(self.cc("--a", "echo 2", "--b", "echo 3")[0], 1)
        self.assertEqual(self.cc("--a", "echo 3,1,2 | tr , '\\n'", "--b", "echo 1,2,3 | tr , '\\n'", "--normalize", "sorted")[0], 0)
        rc, out = self.cc("--a", "sleep 3", "--b", "true", "--timeout", "1")
        self.assertEqual(rc, 2)
        self.assertIn("a side failed to run (exit 124)", out)
        rc, out = self.cc("--a", "true", "--b", "true")  # agreement on nothing is not a cross-check
        self.assertEqual(rc, 1, out); self.assertIn("both outputs are empty", out)
        self.assertEqual(self.cc("--a", "true", "--b", "true", "--allow-empty")[0], 0)


class Jobs(unittest.TestCase):
    def test_local_backend(self):
        with tempfile.TemporaryDirectory() as d:
            j = [os.path.join(TOOLS, "jobs.py"), "--host", "", "--root", os.path.join(d, "jobs")]
            self.assertEqual(run(j + ["submit", "ok", "--", "sh", "-c", "echo hi"])[0], 0)
            rc, out = run(j + ["wait", "ok", "--every", "0.2", "--timeout", "20"])
            self.assertEqual(rc, 0, out); self.assertIn("hi", out)
            run(j + ["submit", "bad", "--", "sh", "-c", "exit 7"])
            self.assertEqual(run(j + ["wait", "bad", "--every", "0.2", "--timeout", "20"])[0], 1)
            run(j + ["submit", "long", "--", "sleep", "60"])
            self.assertEqual(run(j + ["wait", "long", "--every", "0.2", "--timeout", "1"])[0], 124)
            self.assertEqual(run(j + ["kill", "long"])[0], 0)
            self.assertEqual(run(j + ["kill", "long"])[0], 3)
            self.assertEqual(run(j + ["kill", "nosuch"])[0], 3)

    def test_remote_root_must_be_absolute(self):
        rc, out = run([os.path.join(TOOLS, "jobs.py"), "--host", "user@host", "--root", "relative", "status"])
        self.assertNotEqual(rc, 0); self.assertIn("absolute", out)


class SeatAndGuard(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.agent = os.path.join(self.d, "agent.py")
        open(self.agent, "w").write("import sys,time\nprint(open(sys.argv[1]).read().upper())\ntime.sleep(float(sys.argv[2]))\n")
        self.cfg = os.path.join(self.d, "swarm.json")
        json.dump({"runs_dir": os.path.join(self.d, "runs"), "banned_models": ["too-expensive"],
                   "providers": {"echo": {"family": "test", "max_concurrent": 1, "max_runs_per_hour": 3,
                                          "cmd": [sys.executable, self.agent, "{brief_file}", "{model}"], "stdin": "none",
                                          "result": "stdout", "model": "0"}}}, open(self.cfg, "w"))
        self.brief = os.path.join(self.d, "brief.md")
        open(self.brief, "w").write("prove it\n")
        self.env = {"SWARM_CONFIG": self.cfg}

    def seat(self, *args):
        return run([os.path.join(TOOLS, "seat.py")] + list(args), env=self.env)

    def test_run_and_record(self):
        rc, out = self.seat("run", "--provider", "echo", "--brief", self.brief, "--workdir", self.d, "--name", "r1")
        self.assertEqual(rc, 0, out)
        meta = json.load(open(os.path.join(self.d, "runs", "r1", "meta.json")))
        self.assertEqual(meta["exit"], 0); self.assertEqual(meta["family"], "test")
        self.assertIn("PROVE IT", open(os.path.join(self.d, "runs", "r1", "result.md")).read())

    def test_example_config_quickstart_with_relative_paths(self):
        """The README quickstart: swarm.example.json, the mock provider, relative runs dir, brief and workdir."""
        os.makedirs(os.path.join(self.d, "wt", "s1"))
        shutil.copyfile(os.path.join(REPO, "prompts", "proving-seat-round.md"), os.path.join(self.d, "brief.md"))
        env = dict(os.environ, SWARM_CONFIG=os.path.join(REPO, "swarm.example.json"))
        seat = [sys.executable, os.path.join(TOOLS, "seat.py")]
        p = subprocess.run(seat + ["run", "--provider", "mock", "--name", "s1", "--brief", "brief.md",
                                   "--workdir", "wt/s1", "--detach"], cwd=self.d, env=env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        p = subprocess.run(seat + ["wait", "s1", "--timeout", "60"], cwd=self.d, env=env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("mock agent", open(os.path.join(self.d, "runs", "s1", "result.md")).read())

    def test_slots_and_detach(self):
        rc, out = self.seat("run", "--provider", "echo", "--brief", self.brief, "--workdir", self.d, "--name", "slow", "--model", "3", "--detach")
        self.assertEqual(rc, 0, out)
        for _ in range(50):
            if os.path.exists(os.path.join(self.d, "runs", ".slots", "echo", "slot-0")):
                break
            time.sleep(0.1)
        rc, out = self.seat("run", "--provider", "echo", "--brief", self.brief, "--workdir", self.d, "--name", "second")
        self.assertEqual(rc, 3, out)
        rc, out = self.seat("wait", "slow", "--timeout", "30", "--every", "0.2")
        self.assertEqual(rc, 0, out)

    def test_guard_limits(self):
        for i in range(3):
            self.assertEqual(self.seat("run", "--provider", "echo", "--brief", self.brief, "--workdir", self.d, "--name", "g%d" % i)[0], 0)
        rc, out = run([os.path.join(TOOLS, "usage_guard.py"), "guard", "--provider", "echo"], env=self.env)
        self.assertEqual(rc, 2, out); self.assertIn("runs started in the last hour", out)
        rc, out = self.seat("run", "--provider", "echo", "--brief", self.brief, "--workdir", self.d, "--name", "g4")
        self.assertEqual(rc, 2, out)
        rc, out = run([os.path.join(TOOLS, "usage_guard.py"), "guard", "--model", "too-expensive"], env=self.env)
        self.assertEqual(rc, 2, out)

    def test_hold_on_warning(self):
        with open(self.cfg) as f:
            cfg = json.load(f)
        cfg["usage"] = {"hold_on_warning": True, "warn_fraction": 0.5}
        cfg["providers"]["echo"]["max_runs_per_hour"] = 2
        with open(self.cfg, "w") as f:
            json.dump(cfg, f)
        args = ["run", "--provider", "echo", "--brief", self.brief, "--workdir", self.d]
        self.assertEqual(self.seat(*args, "--name", "first")[0], 0)
        rc, output = self.seat(*args, "--name", "held", "--detach")
        self.assertEqual(rc, 2, output)
        self.assertIn("warn", output)
        self.assertFalse(os.path.exists(os.path.join(self.d, "runs", "held")))

    def test_detach_refused_by_guard_returns_at_once(self):
        # a banned model used to detach, die in the child, and leave `wait` hanging until its timeout
        rc, out = self.seat("run", "--provider", "echo", "--brief", self.brief, "--workdir", self.d, "--name", "b1",
                            "--model", "too-expensive", "--detach")
        self.assertEqual(rc, 2, out); self.assertIn("banned", out)
        t0 = time.time()
        rc, out = self.seat("wait", "b1", "--timeout", "20", "--every", "0.2")
        self.assertNotEqual(rc, 124, out); self.assertLess(time.time() - t0, 10)

    def test_detach_validates_brief_and_workdir(self):
        rc, out = self.seat("run", "--provider", "echo", "--brief", os.path.join(self.d, "nope.md"), "--workdir", self.d, "--detach")
        self.assertEqual(rc, 2, out); self.assertIn("brief not found", out)
        rc, out = self.seat("run", "--provider", "echo", "--brief", self.brief, "--workdir", os.path.join(self.d, "wt", "x"), "--detach")
        self.assertEqual(rc, 2, out); self.assertIn("workdir not found", out)

    def test_detach_writes_meta_immediately(self):
        rc, out = self.seat("run", "--provider", "echo", "--brief", self.brief, "--workdir", self.d, "--name", "m1", "--model", "1", "--detach")
        self.assertEqual(rc, 0, out)
        self.assertTrue(os.path.exists(os.path.join(self.d, "runs", "m1", "meta.json")))
        rc, out = self.seat("wait", "m1", "--timeout", "30", "--every", "0.2")
        self.assertEqual(rc, 0, out)

    def test_timeout(self):
        rc, out = self.seat("run", "--provider", "echo", "--brief", self.brief, "--workdir", self.d, "--name", "t", "--model", "30", "--timeout", "1")
        self.assertEqual(rc, 124, out)


class RolesAndTiers(unittest.TestCase):
    """Named roles resolve to provider, model, effort and tier; tier caps and the cross-family rule are enforced."""
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.agent = os.path.join(self.d, "agent.py")
        with open(self.agent, "w") as f:
            f.write("import sys\nprint('effort=' + sys.argv[1])\n")
        prov = lambda fam: {"family": fam, "model": "m-default", "effort": "medium", "max_concurrent": 2,  # noqa: E731
                            "cmd": [sys.executable, self.agent, "{effort}"], "stdin": "none", "result": "stdout"}
        self.cfg = {"runs_dir": os.path.join(self.d, "runs"),
                    "providers": {"a": prov("fam-a"), "b": prov("fam-b"),
                                  "noeffort": {"family": "fam-c", "cmd": [sys.executable, self.agent, "{effort}"]}},
                    "roles": {"_note": "ignored", "scribe": {"tier": 1, "provider": "a", "model": "small", "effort": "low"},
                              "prover": {"tier": 3, "provider": "a", "model": "big", "effort": "max"},
                              "reviewer": {"tier": 3, "provider": "b", "model": "big-b", "effort": "high"},
                              "unfilled": {"tier": 2, "provider": "b", "model": "<mid model>"}},
                    "usage": {"max_seat_hours_per_day_by_tier": {"3": 1}}}
        self.cfg_file = os.path.join(self.d, "swarm.json")
        with open(self.cfg_file, "w") as f:
            json.dump(self.cfg, f)
        self.brief = os.path.join(self.d, "brief.md")
        with open(self.brief, "w") as f:
            f.write("work\n")
        self.env = {"SWARM_CONFIG": self.cfg_file}

    def tearDown(self):
        shutil.rmtree(self.d)

    def seat(self, *args):
        return run([os.path.join(TOOLS, "seat.py"), "run", "--brief", self.brief, "--workdir", self.d] + list(args), env=self.env)

    def test_resolve(self):
        import swarmcfg
        cfg = swarmcfg._merge(swarmcfg.DEFAULTS, self.cfg)
        r, err = swarmcfg.resolve(cfg, "scribe")
        self.assertIsNone(err)
        self.assertEqual((r["provider"], r["model"], r["effort"], r["tier"], r["family"]), ("a", "small", "low", 1, "fam-a"))
        r, _ = swarmcfg.resolve(cfg, "scribe", model="other", effort="high")  # explicit values override the role
        self.assertEqual((r["model"], r["effort"], r["tier"]), ("other", "high", 1))
        r, _ = swarmcfg.resolve(cfg, None, "b")  # no role: provider defaults, no tier
        self.assertEqual((r["model"], r["effort"], r["tier"]), ("m-default", "medium", None))
        self.assertIn("uses provider a", swarmcfg.resolve(cfg, "scribe", "b")[1])
        self.assertIn("unknown role", swarmcfg.resolve(cfg, "_note")[1])
        self.assertIn("placeholder", swarmcfg.resolve(cfg, "unfilled")[1])
        self.assertIn("needs an effort", swarmcfg.resolve(cfg, None, "noeffort")[1])
        self.assertIn("give --provider or --role", swarmcfg.resolve(cfg)[1])

    def test_run_with_role_fills_effort_and_records_tier(self):
        rc, out = self.seat("--role", "scribe", "--name", "s1")
        self.assertEqual(rc, 0, out)
        meta = json.load(open(os.path.join(self.d, "runs", "s1", "meta.json")))
        self.assertEqual((meta["role"], meta["tier"], meta["model"], meta["effort"]), ("scribe", 1, "small", "low"))
        self.assertIn("effort=low", open(os.path.join(self.d, "runs", "s1", "result.md")).read())
        rc, out = self.seat("--role", "unfilled", "--name", "s2")
        self.assertEqual(rc, 2, out); self.assertIn("roles.unfilled.model", out)

    def test_example_config_roles_resolve(self):
        import swarmcfg
        cfg = swarmcfg.load(os.path.join(REPO, "swarm.example.json"))
        roles = [k for k, v in cfg["roles"].items() if isinstance(v, dict)]
        for need in ("triage", "scribe", "prior-work", "lean-grinder", "checker", "prover", "reviewer", "coordinator"):
            self.assertIn(need, roles)
        for k in roles:
            role = cfg["roles"][k]
            self.assertIn(role["tier"], (1, 2, 3), k)
            self.assertIn(role["provider"], cfg["providers"], k)
            filled = dict(role, model="filled-in") if role.get("model") else role
            cfg2 = dict(cfg, roles={k: filled})
            r, err = swarmcfg.resolve(cfg2, k)
            self.assertIsNone(err, (k, err))
        fam = lambda k: cfg["providers"][cfg["roles"][k]["provider"]]["family"]  # noqa: E731
        self.assertNotEqual(fam("prover"), fam("headline-reviewer"))  # the example obeys the cross-family rule

    def test_tier_cap_refuses_tier_3_and_not_tier_1(self):
        os.makedirs(os.path.join(self.d, "runs", "old"))
        t = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3600 * 1.5))
        with open(os.path.join(self.d, "runs", "old", "meta.json"), "w") as f:  # 1.5 seat-hours of tier 3 in the last day
            json.dump({"provider": "a", "tier": 3, "started": t, "ended": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, f)
        rc, out = self.seat("--role", "prover", "--name", "p1")
        self.assertEqual(rc, 2, out); self.assertIn("tier 3", out)
        rc, out = self.seat("--role", "scribe", "--name", "s1")
        self.assertEqual(rc, 0, out)
        rc, out = run([os.path.join(TOOLS, "usage_guard.py"), "guard", "--role", "reviewer"], env=self.env)
        self.assertEqual(rc, 2, out)
        rc, out = run([os.path.join(TOOLS, "usage_guard.py"), "guard", "--tier", "1"], env=self.env)
        self.assertEqual(rc, 0, out)
        rc, out = run([os.path.join(TOOLS, "usage_guard.py"), "report"], env=self.env)
        self.assertIn("tier 3", out)

    def test_cross_family_review(self):
        self.cfg["usage"] = {}
        with open(self.cfg_file, "w") as f:
            json.dump(self.cfg, f)
        self.assertEqual(self.seat("--role", "prover", "--name", "claim")[0], 0)
        rc, out = self.seat("--role", "scribe", "--name", "rev-same", "--review-of", "claim")  # family a reviewing family a
        self.assertEqual(rc, 2, out); self.assertIn("cross-family rule", out)
        rc, out = self.seat("--role", "reviewer", "--name", "rev-other", "--review-of", "claim")
        self.assertEqual(rc, 0, out)
        self.assertEqual(json.load(open(os.path.join(self.d, "runs", "rev-other", "meta.json")))["review_of"], "claim")
        rc, out = self.seat("--role", "reviewer", "--name", "rev-x", "--review-of", "missing")
        self.assertEqual(rc, 2, out)

    def test_detached_alias_preserves_role_family_and_queued_admission_rechecks(self):
        import seat as seat_mod
        from unittest.mock import patch
        self.cfg["usage"] = {}
        self.cfg["providers"]["router"] = {"family": "other", "cmd": ["true"], "stdin": "none", "result": "stdout", "max_concurrent": 2}
        self.cfg["roles"]["alias-writer"] = {"tier": 2, "provider": "router", "family": "anthropic", "model": "opaque-alias"}
        self.cfg["roles"]["alias-reviewer"] = {"tier": 2, "provider": "router", "family": "anthropic", "model": "claude-test"}
        with open(self.cfg_file, "w") as f:
            json.dump(self.cfg, f)
        self.assertEqual(self.seat("--role", "alias-writer", "--name", "detA", "--detach")[0], 0)
        rc, out = run([os.path.join(TOOLS, "seat.py"), "wait", "detA", "--every", "0.2", "--timeout", "10"], env=self.env)
        self.assertEqual(rc, 0, out)
        rc, out = self.seat("--role", "alias-reviewer", "--name", "detB", "--review-of", "detA")
        self.assertEqual(rc, 2, out)
        self.assertIn("cross-family rule", out)

        # Queued seat must re-check guard and hook after slot opens and refuse without booking a start
        hook_file = os.path.join(self.d, "hook")
        write(hook_file, "on")
        self.cfg["providers"]["mockq"] = {"family": "other", "cmd": ["true"], "stdin": "none", "result": "stdout",
                                          "max_concurrent": 1, "max_runs_per_hour": 1}
        self.cfg["usage"] = {"hook_check": [{"path": "hook", "contains": "on"}], "hold_on_warning": True}
        with open(self.cfg_file, "w") as f:
            json.dump(self.cfg, f)
        orig_acq = seat_mod.acquire

        def at_slot(*args):
            os.unlink(hook_file)
            os.makedirs(os.path.join(self.d, "runs", "competing"), exist_ok=True)
            json.dump({"started": seat_mod.now(), "ended": seat_mod.now(), "exit": 0, "provider": "mockq"},
                      open(os.path.join(self.d, "runs", "competing", "meta.json"), "w"))
            return orig_acq(*args)

        with patch.dict(os.environ, self.env), patch.object(seat_mod, "acquire", at_slot):
            rc = seat_mod.main(["run", "--name", "queued-new", "--provider", "mockq", "--workdir", self.d,
                                "--brief", self.brief, "--runs-dir", os.path.join(self.d, "runs"), "--queue"])
        self.assertEqual(rc, 2)
        refused_meta = json.load(open(os.path.join(self.d, "runs", "queued-new", "meta.json")))
        self.assertNotIn("started", refused_meta)
        self.assertEqual(refused_meta["recovery"]["state"], "refused at admission")

    def test_family_comes_from_the_model(self):
        """A multi-family CLI running a Claude model is the anthropic family; role families count; case is ignored."""
        import swarmcfg
        for model, fam in (("claude-opus-5-5-high", "anthropic"), ("anthropic/claude-haiku#low", "anthropic"),
                           ("openrouter/anthropic/claude-x", "anthropic"), ("gpt-5", "openai"), ("o3", "openai"),
                           ("openai/gpt-5#high", "openai"), ("gemini-4-neon-high", "google"), ("google/gemini-x", "google"),
                           ("zhipu/glm-5", "zhipu"), ("deepseek/r1", "deepseek"), ("qwen3-coder", "alibaba"),
                           ("<frontier model>", None), ("m-default", None), ("opus-like", None)):
            self.assertEqual(swarmcfg.model_family(model), fam, model)
        self.cfg["usage"] = {}
        self.cfg["providers"]["multi"] = dict(self.cfg["providers"]["b"], family="google")   # an agy-like CLI
        self.cfg["providers"]["any"] = dict(self.cfg["providers"]["b"], family="other")      # an opencode-like CLI
        self.cfg["roles"].update({
            "claim-c": {"tier": 2, "provider": "a", "model": "claude-sonnet-5-5", "effort": "low"},
            "glm": {"tier": 2, "provider": "any", "model": "zhipu/glm-5", "effort": "low"},
            "ds": {"tier": 2, "provider": "any", "model": "deepseek/r1", "effort": "low"},
            "named-a": {"tier": 2, "provider": "any", "model": "house-model-1", "effort": "low", "family": "Fam-A"},
            "named-z": {"tier": 2, "provider": "any", "model": "house-model-2", "effort": "low", "family": "zhipu"}})
        with open(self.cfg_file, "w") as f:
            json.dump(self.cfg, f)
        self.assertEqual(self.seat("--role", "claim-c", "--name", "claim-c")[0], 0)
        # agy-like provider declared google, running a Claude model: same family as the claim
        rc, out = self.seat("--provider", "multi", "--model", "claude-opus-5-5-high", "--name", "r1", "--review-of", "claim-c")
        self.assertEqual(rc, 2, out); self.assertIn("anthropic", out)
        # opencode-like provider running anthropic/*: same family
        rc, out = self.seat("--provider", "any", "--model", "anthropic/claude-haiku#low", "--name", "r2", "--review-of", "claim-c")
        self.assertEqual(rc, 2, out)
        # the same CLI running a Gemini model is another family
        self.assertEqual(self.seat("--provider", "multi", "--model", "gemini-4-neon-high", "--name", "r3", "--review-of", "claim-c")[0], 0)
        # two different families on one opencode-like CLI are not refused
        self.assertEqual(self.seat("--role", "glm", "--name", "claim-glm")[0], 0)
        self.assertEqual(self.seat("--role", "ds", "--name", "r4", "--review-of", "claim-glm")[0], 0)
        # a role-level family is honoured, and compared without case
        rc, out = self.seat("--role", "named-z", "--name", "r5", "--review-of", "claim-glm")
        self.assertEqual(rc, 2, out)
        self.assertEqual(self.seat("--role", "named-a", "--name", "r6", "--review-of", "claim-glm")[0], 0)
        meta = json.load(open(os.path.join(self.d, "runs", "r6", "meta.json")))
        self.assertEqual(meta["family"], "fam-a")
        meta_p = os.path.join(self.d, "runs", "claim-glm", "meta.json")
        m = json.load(open(meta_p)); m["family"] = "FAM-A"; json.dump(m, open(meta_p, "w"))  # an older run, recorded in capitals
        rc, out = self.seat("--role", "named-a", "--name", "r7", "--review-of", "claim-glm")
        self.assertEqual(rc, 2, out); self.assertIn("cross-family rule", out)


@unittest.skipUnless(HAVE_LAKE, "lake not found: Lean release-check tests skipped (CI runs them)")
class ReleaseCheckLean(unittest.TestCase):
    """`decls` compares elaborated declarations read from the built environment of both refs."""
    def git(self, d, *a):
        subprocess.run(["git", "-C", d] + list(a), check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.org",
                                GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.org"))

    def case(self, v1, v2, extra_v2=None):
        d = tempfile.mkdtemp()
        try:
            self.git(d, "init", "-q")
            write(os.path.join(d, "lakefile.toml"), 'name = "p"\ndefaultTargets = ["P"]\n\n[[lean_lib]]\nname = "P"\n')
            shutil.copy(os.path.join(REPO, "examples", "toy-lean", "lean-toolchain"), d)
            write(os.path.join(d, ".gitignore"), ".lake/\n")
            write(os.path.join(d, "P.lean"), v1)
            self.git(d, "add", "."); self.git(d, "commit", "-qm", "v1"); self.git(d, "tag", "v1")
            write(os.path.join(d, "P.lean"), v2)
            for name, text in (extra_v2 or {}).items():
                os.makedirs(os.path.dirname(os.path.join(d, name)), exist_ok=True)
                write(os.path.join(d, name), text)
            self.git(d, "add", "."); self.git(d, "commit", "-qm", "v2")
            rc, out = run([os.path.join(TOOLS, "release_check.py"), "decls", "--repo", d, "--old", "v1", "--allow-stale", "test"])
            self.assertFalse(subprocess.run(["git", "-C", d, "worktree", "list"], stdout=subprocess.PIPE, text=True).stdout.count("\n") > 1)
            return rc, out
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_every_reproduced_bypass_is_a_change(self):
        v1 = textwrap.dedent("""\
            namespace A
            def f : Nat := 0
            end A
            namespace B
            def f : Nat := 1
            end B
            open A

            theorem by_open : f = f := rfl
            theorem goal (n : Nat) : n = n := rfl
            theorem goal2 (n : Nat) : n = n := rfl
            local notation "T" => (0 : Nat)
            theorem by_notation : T = T := rfl
            macro "BOUND" : term => `(1)
            theorem by_macro : BOUND = BOUND := rfl
            theorem with_let : let x := 1; x = 1 := rfl
            theorem with_match (n : Nat) : (match n with
              | 0 => True
              | _ => True) := by split <;> trivial
            theorem bor (a b : Bool) : (a
              || b) = (a || b) := rfl
            def g (n : Nat) : Nat := n + 1
            theorem proof_only : 1 = 1 := rfl
            """)
        v2 = (v1.replace("open A", "open B")
              .replace("theorem goal (n : Nat) : n = n := rfl", "section\nvariable (h : False)\ninclude h\ntheorem goal (n : Nat) : n = n := rfl\nend")
              .replace("theorem goal2", "open Nat in\ntheorem goal2").replace("theorem goal2 (n : Nat) : n = n", "theorem goal2 (n : Nat) : n = n + 0")
              .replace('"T" => (0 : Nat)', '"T" => (1 : Nat)').replace("`(1)", "`(100)")
              .replace("x = 1 := rfl", "True := trivial").replace("| _ => True) := by", "| _ => 1 = 1) := by")
              .replace("|| b) = (a || b) := rfl", "|| true) = (a || true) := rfl").replace("n + 1", "n + 2")
              .replace("theorem proof_only : 1 = 1 := rfl", "theorem proof_only : 1 = 1 := by rfl"))
        rc, out = self.case(v1, v2)
        self.assertEqual(rc, 1, out)
        changed = out.split("CHANGED")[1].split("\n")[0]
        for n in ("by_open", "goal", "goal2", "by_notation", "by_macro", "with_let", "with_match", "bor", "g"):
            self.assertIn(" %s (P)" % n, changed, (n, out))
        self.assertNotIn("proof_only", changed)
        self.assertIn("False ->", out)  # the hypothesis added by `variable` + `include` is in the elaborated type
        self.assertIn("AID", out)

    def test_quoted_names_and_imports(self):
        v1 = "theorem goal (n : Nat) : n = n := rfl\n"
        v2 = 'def «/-» : Nat := 0\nvariable (h : False)\ninclude h\ndef «-/» : Nat := 0\n' + v1
        rc, out = self.case(v1, v2)
        self.assertEqual(rc, 1, out); self.assertIn("goal", out.split("CHANGED")[1].split("\n")[0])
        # the statement now names a constant from an imported file: same text, different meaning
        v1 = "def HardProp : Prop := 1 = 2\ntheorem goal : HardProp ∨ True := Or.inr trivial\n"
        v2 = "import P.Fake\nopen Fake in\ntheorem goal : HardProp ∨ True := Or.inr trivial\ndef HardProp : Prop := 1 = 2\n"
        rc, out = self.case(v1, v2, {"P/Fake.lean": "namespace Fake\ndef HardProp : Prop := True\nend Fake\n"})
        self.assertEqual(rc, 1, out); self.assertIn("goal", out.split("CHANGED")[1].split("\n")[0])
        self.assertIn("Fake.HardProp", out)

    def test_proof_only_change_passes(self):
        v1 = "def f (n : Nat) : Nat := n + 1\ntheorem t : f 0 = 1 := rfl\n"
        rc, out = self.case(v1, v1.replace(":= rfl", ":= by rfl"))
        self.assertEqual(rc, 0, out); self.assertIn("RESULT: PASS", out)
        rc, out = self.case(v1, v1.replace("n + 1", "n + 2").replace("= 1", "= 2"))
        self.assertEqual(rc, 1, out); self.assertIn("f (P)", out)


class ReleaseCheck(unittest.TestCase):
    def git(self, d, *a):
        subprocess.run(["git", "-C", d] + list(a), check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.org",
                                GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.org"))

    def test_decls_without_lean_is_not_checked(self):
        with tempfile.TemporaryDirectory() as d:
            self.git(d, "init", "-q"); write(os.path.join(d, "P.lean"), "theorem t : True := trivial\n")
            self.git(d, "add", "."); self.git(d, "commit", "-qm", "v1"); self.git(d, "tag", "v1")
            env = dict(PATH=os.path.dirname(shutil.which("git")) + os.pathsep + "/usr/bin:/bin", HOME=d, ELAN_HOME=d,
                       LEAN_GATE_LAKE="")
            rc, out = run([os.path.join(TOOLS, "release_check.py"), "decls", "--repo", d, "--old", "v1",
                           "--allow-stale", "test"], env=env)
            self.assertEqual(rc, 1, out); self.assertIn("declarations not checked: lake not found", out)
            self.assertIn("RESULT: FAIL (not checked)", out)

    def test_prior_work_freshness_gates_the_release_checks(self):
        import datetime as dt
        rc_tool = os.path.join(TOOLS, "release_check.py")
        with tempfile.TemporaryDirectory() as d:
            import release_check
            every = {s: "ok" for s in release_check.expected_sources({"query": {"problem": 1}})}
            self.assertIn("problem page", every)

            def saved(days_old, sources=None, complete=True):
                p = os.path.join(d, "pw-%s.json" % days_old)
                at = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days_old)).strftime("%Y-%m-%dT%H:%MZ")
                json.dump({"tool": "prior_work", "format": 2, "query": {"problem": 1}, "checked_at": at,
                           "sources": dict(every if complete else {}, **(sources or {})), "rows": []}, open(p, "w"))
                return p
            fresh, stale = saved(1, {"arxiv": "ok", "zenodo": "error"}), saved(10)
            rc, out = run([rc_tool, "prior-work", fresh, "--max-age-days", "3"])
            self.assertEqual(rc, 1, out); self.assertIn("zenodo", out); self.assertIn("--allow-partial", out)  # a failed source is not checked
            rc, out = run([rc_tool, "prior-work", fresh, "--max-age-days", "3", "--allow-partial", "zenodo was down; checked by hand"])
            self.assertEqual(rc, 0, out); self.assertIn("OVERRIDDEN", out); self.assertIn("checked by hand", out)
            rc, out = run([rc_tool, "prior-work", stale, "--max-age-days", "3"])
            self.assertEqual(rc, 1, out); self.assertIn("--recheck", out)
            rc, out = run([rc_tool, "prior-work", stale, "--max-age-days", "3", "--allow-stale", "corrected a typo only"])
            self.assertEqual(rc, 0, out); self.assertIn("OVERRIDDEN", out); self.assertIn("corrected a typo only", out)
            not_saved = os.path.join(d, "x.json"); json.dump({"rows": []}, open(not_saved, "w"))
            self.assertEqual(run([rc_tool, "prior-work", not_saved])[0], 1)
            # decls and clone refuse without a search or a reason, and stop at a stale search
            rc, out = run([rc_tool, "decls", "--repo", d, "--old", "v1"])
            self.assertEqual(rc, 2, out); self.assertIn("--prior-work", out)
            rc, out = run([rc_tool, "clone", "https://example.invalid/r.git", "--prior-work", stale, "--max-age-days", "3"])
            self.assertEqual(rc, 1, out); self.assertIn("nothing else was checked", out)
            # every source failed, no source at all, or a date in the future: never a pass, whatever the overrides
            for bad in (saved(0.5, {"problem page": "error", "teorth database": "error"}, complete=False),
                        saved(0.6, {"web search": "not checked"}, complete=False), saved(-30000)):
                rc, out = run([rc_tool, "prior-work", bad, "--allow-partial", "x", "--allow-stale", "y"])
                self.assertEqual(rc, 1, out); self.assertIn("FAIL", out)
            empty = os.path.join(d, "empty.json")
            json.dump({"tool": "prior_work", "format": 2, "query": {"problem": 1}, "checked_at": dt.datetime.now(dt.timezone.utc).strftime(
                "%Y-%m-%dT%H:%MZ"), "sources": {}, "rows": []}, open(empty, "w"))
            rc, out = run([rc_tool, "prior-work", empty])
            self.assertEqual(rc, 1, out); self.assertIn("no source answered", out)
            # skipped sources and a --since filter make a search incomplete; the search must be for the problem
            for part, word in ((saved(0.2, {"OEIS": "ok", "arXiv": "skipped", "Zenodo": "skipped"}), "arXiv (skipped)"),
                               (saved(0.3, {"OEIS": "ok", "web search": "not checked"}), None)):
                rc, out = run([rc_tool, "prior-work", part])
                self.assertEqual(rc, 1 if word else 0, out)
                if word:
                    self.assertIn(word, out)
                    self.assertEqual(run([rc_tool, "prior-work", part, "--allow-partial", "offline"])[0], 0)
            since = os.path.join(d, "since.json")
            json.dump({"tool": "prior_work", "format": 2, "query": {"problem": 1, "since": "2099-01-01"}, "checked_at":
                       dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "sources": {"arxiv": "ok"}, "rows": []}, open(since, "w"))
            rc, out = run([rc_tool, "prior-work", since])
            self.assertEqual(rc, 1, out); self.assertIn("--since 2099-01-01", out)
            # a hand-trimmed record: the catalogue's sources that are not in it were not asked
            rc, out = run([rc_tool, "prior-work", saved(0.7, {"OEIS": "ok"}, complete=False)])
            self.assertEqual(rc, 1, out); self.assertIn("problem page (missing from the record)", out)
            # a raised age limit is an override, not a pass
            rc, out = run([rc_tool, "prior-work", stale, "--max-age-days", "30"])
            self.assertEqual(rc, 0, out); self.assertIn("limit raised from", out); self.assertNotIn("PASS", out)
            rc, out = run([rc_tool, "prior-work", saved(0.4), "--problem", "2"])
            self.assertEqual(rc, 1, out); self.assertIn("problem 1, not 2", out)
            self.assertEqual(run([rc_tool, "prior-work", saved(0.4), "--problem", "1"])[0], 0)

    def decls_case(self, v1, v2, files=("P.lean",)):
        """The text comparison (the reviewer aid printed by `decls`), formatted as the old text-mode verdict."""
        import release_check
        d = tempfile.mkdtemp()
        self.git(d, "init", "-q")
        for f in files:
            write(os.path.join(d, f), v1 if f == files[0] else v1.replace("P", "Q"))
        self.git(d, "add", "."); self.git(d, "commit", "-qm", "v1"); self.git(d, "tag", "v1")
        write(os.path.join(d, files[0]), v2); self.git(d, "commit", "-qam", "v2")
        removed, changed, _, old, _ = release_check.text_compare(d, "v1", "HEAD", ".")
        shutil.rmtree(d, ignore_errors=True)
        label = lambda k: "%s (%s)" % (k[1], k[0])  # noqa: E731
        out = "old v1: %d declarations\nREMOVED (%d): %s\nCHANGED (%d): %s\n" % (
            len(old), len(removed), ", ".join(map(label, removed)), len(changed), ", ".join(map(label, changed)))
        return (1 if removed or changed else 0), out

    def test_abs_and_or_lines_are_not_equation_arms(self):
        v1 = "theorem t (x : Int) :\n    x.natAbs ≤ 1 ∨ True := by\n  simp\ntheorem foo (a b : Bool) :\n  a\n  || b = false := sorry\n"
        rc, out = self.decls_case(v1, v1.replace("|| b = false", "|| true = true"))
        self.assertEqual(rc, 1, out); self.assertIn("foo", out)
        v1 = "theorem t (x : Int) :\n    |x| ≤ 1 := sorry\n"
        rc, out = self.decls_case(v1, v1.replace("|x| ≤ 1", "|x| ≤ 100 ∨ True"))
        self.assertEqual(rc, 1, out)

    def test_module_system_modifiers_and_indentation(self):
        # each of these changes passed the old check ("1 declarations, CHANGED (0), PASS")
        v1 = "public def important (n : Nat) : Nat := n + 1\n  def indented (n : Nat) : Nat := n\n" \
             "theorem with_default (n : Nat := 0) : n = 0 := rfl\npartial def loop (n : Nat) : Nat := loop n\n" \
             "meta def m : Nat := 1\n"
        v2 = v1.replace("n + 1", "99999").replace(": Nat := n\n", ": Nat := 99999\n").replace(": n = 0 :=", ": True :=").replace(
            "rfl\npartial", "trivial\npartial").replace("loop n\n", "loop (n + 1)\n").replace("m : Nat := 1", "m : Nat := 2")
        rc, out = self.decls_case(v1, v2)
        self.assertEqual(rc, 1, out)
        for n in ("important", "indented", "with_default", "loop", "m (P.lean)"):
            self.assertIn(n, out.split("CHANGED")[1].split("\n")[0], out)

    def test_comment_markers_in_strings(self):
        v1 = 'def s : String := "/-"\ndef k (n : Nat) : Nat := n\ndef t : String := "-/"\n'
        rc, out = self.decls_case(v1, v1.replace(": Nat := n", ": Nat := n + 1"))
        self.assertEqual(rc, 1, out); self.assertIn("k (P.lean)", out)
        rc, out = self.decls_case(v1, v1.replace('"/-"', '"/-!"'))  # a changed string changes the definition
        self.assertEqual(rc, 1, out)

    def test_variables_are_part_of_the_statement(self):
        """B4: adding `variable (h : False)` (or changing a variable a statement uses) is a change."""
        v1 = "section\nvariable (n : Nat)\ntheorem goal : n = n := rfl\nend\ntheorem other : True := trivial\n"
        rc, out = self.decls_case(v1, v1.replace("variable (n : Nat)", "variable (n : Nat) (h : False)\ninclude h"))
        self.assertEqual(rc, 1, out); self.assertIn("goal", out); self.assertNotIn("other (P", out.split("CHANGED")[1].split("\n")[0])
        rc, out = self.decls_case(v1, v1.replace("variable (n : Nat)", "variable (n : Int)"))
        self.assertEqual(rc, 1, out)
        v1 = "theorem goal (n : Nat) : n = n := rfl\n"
        rc, out = self.decls_case(v1, "variable (h : False)\n" + v1)
        self.assertEqual(rc, 1, out); self.assertIn("goal", out)

    def test_let_and_match_in_statements(self):
        v1 = "theorem with_let : let x := 1; x = 1 := rfl\ntheorem with_match (n : Nat) : match n with\n  | 0 => True\n  | _ => False := sorry\n"
        rc, out = self.decls_case(v1, v1.replace("x = 1 :=", "True :=").replace("| _ => False", "| _ => True"))
        self.assertEqual(rc, 1, out)
        line = out.split("CHANGED")[1].split("\n")[0]
        self.assertIn("with_let", line); self.assertIn("with_match", line)

    def test_in_prefixes_and_nested_attributes(self):
        v1 = "open Nat in\ndef hidden_def : Nat := 1\n@[simp [foo]] theorem hidden_thm : False := sorry\n" \
             "set_option maxHeartbeats 400000 in\ntheorem slow : True := trivial\n"
        rc, out = self.decls_case(v1, v1.replace(": Nat := 1", ": Nat := 2").replace(": False :=", ": True :=").replace("400000", "0"))
        self.assertEqual(rc, 1, out); self.assertIn("old v1: 3 declarations", out)
        line = out.split("CHANGED")[1].split("\n")[0]
        for n in ("hidden_def", "hidden_thm", "slow"):
            self.assertIn(n, line)

    def test_dotted_namespaces(self):
        v1 = "namespace A.B\ndef f : Nat := 1\nend B\ndef g : Nat := 1\nend A\nnamespace C.D\ndef h : Nat := 1\nend C.D\ndef k : Nat := 1\n"
        import release_check
        self.assertEqual(sorted(release_check.decls_in(v1)), ["A.B.f", "A.g", "C.D.h", "k"])

    def test_sections_and_bare_end(self):
        v1 = "namespace A\nsection S\ndef f : Nat := 1\nend S\nsection\ndef g : Nat := 1\nend\ndef h : Nat := 1\nend A\n"
        rc, out = self.decls_case(v1, v1.replace("def h : Nat := 1", "def h : Nat := 2"))
        self.assertEqual(rc, 1, out); self.assertIn("A.h", out); self.assertNotIn("A.S.f", out)
        self.assertIn("old v1: 3 declarations", out)

    def test_same_name_in_two_files(self):
        v1 = "namespace P\ndef f : Nat := 1\nend P\n"
        rc, out = self.decls_case(v1, v1.replace(":= 1", ":= 2"), files=("P.lean", "Q.lean"))
        self.assertEqual(rc, 1, out); self.assertIn("old v1: 2 declarations", out); self.assertIn("P.f (P.lean)", out)


FX = os.path.join(REPO, "tests", "fixtures", "prior_work")


def fixture(name):
    with open(os.path.join(FX, name), encoding="utf-8") as f:
        return f.read()


class PriorWorkParsers(unittest.TestCase):
    """One test per source parser, on recorded-format answers about an invented problem 99999."""
    @classmethod
    def setUpClass(cls):
        import prior_work
        cls.pw = prior_work

    def test_problem_page(self):
        (hit, date, link), = self.pw.parse_site(fixture("site.html"), 99999)
        self.assertIn("status not shown on the page", hit); self.assertIn("formalised statement: Yes", hit)
        self.assertIn("comments 4, proof claims 1", hit); self.assertIn("A000045 A999999", hit)
        self.assertEqual("Last edited 01 December 2030", date.strip())
        # the date stops at a parenthesis: "(...)" after the date is not part of it
        (_, date, _), = self.pw.parse_site(fixture("site.html").replace("2030</p>", "2030 (by the site editor) and more text</p>"), 99999)
        self.assertEqual("Last edited 01 December 2030", date.strip())

    def test_teorth_database(self):
        self.assertEqual(self.pw.parse_teorth(fixture("teorth.yaml"), 99999)[0][:2], ("state: open", "2030-12-01"))
        self.assertEqual(self.pw.parse_teorth(fixture("teorth.yaml"), 12345)[0][0], "not in database")

    def test_erdosproblemaday(self):
        import urllib.error
        rows = self.pw.parse_erdosproblemaday(fixture("erdosproblemaday.html"), 99999)
        self.assertEqual(rows[0], ("status: FALSIFIABLE (computable)", "2030-12-01", "https://erdosproblemaday.com/problem/99999"))
        by_link = {link: (hit, date) for hit, date, link in rows}
        self.assertIn("https://erdosproblemaday.com/report/99999", by_link)
        self.assertTrue(by_link["https://erdosproblemaday.com/report/99999"][0].startswith("working report (PARTIAL):"))
        self.assertEqual(by_link["https://erdosproblemaday.com/report/99999"][1], "2030-07-26")
        self.assertIn("https://erdosproblemaday.com/day/99999-example-writeup", by_link)
        self.assertTrue(by_link["https://erdosproblemaday.com/day/99999-example-writeup"][0].startswith("full write-up (CLOSED):"))
        self.assertEqual(by_link["https://erdosproblemaday.com/day/99999-example-writeup"][1], "2030-12-17")
        # Notice pointing to the same /day/ URL is not duplicated; external notice is kept
        self.assertEqual(sum(1 for _, _, link in rows if link == "https://erdosproblemaday.com/day/99999-example-writeup"), 1)
        self.assertIn("https://example.org/erdos-99999-claim", by_link)
        self.assertEqual(by_link["https://example.org/erdos-99999-claim"][1], "2030-12-18")
        # Published reader submissions with verdicts
        self.assertEqual(by_link["https://erdosproblemaday.com/submission/abc123"], ("submission (VERIFIED, claimed SOLVED) by example-author", "2030-12-15"))
        self.assertEqual(by_link["https://erdosproblemaday.com/submission/def456"], ("submission (PARTIAL, claimed PARTIAL) by example-contributor", "2030-12-14"))
        self.assertIn("REFUTED", by_link["https://erdosproblemaday.com/submission/ghi789"][0])
        self.assertIn("UNVERIFIED", by_link["https://erdosproblemaday.com/submission/jkl012"][0])
        # Empty problem page: placeholder card is not treated as an attempt
        empty_rows = self.pw.parse_erdosproblemaday(fixture("erdosproblemaday_empty.html"), 99999)
        self.assertEqual(empty_rows, [("status: OPEN (no attempts listed)", "2030-12-01", "https://erdosproblemaday.com/problem/99999")])
        # Nested LEAN span inside chip-st
        lean_html = '<div class="statusbox g-disproved"><div class="sline"><span class="chip-st st-disproved">DISPROVED <span class="lean">LEAN</span></span><span class="date">database updated 2030-09-03</span></div></div>'
        self.assertEqual(self.pw.parse_erdosproblemaday(lean_html, 99999),
                         [("status: DISPROVED (Lean; no attempts listed)", "2030-09-03", "https://erdosproblemaday.com/problem/99999")])
        # Fail-closed on unexpected HTML (never silently report "no attempts")
        with self.assertRaises(ValueError):
            self.pw.parse_erdosproblemaday("<html><body>Service unavailable</body></html>", 99999)
        # HTTP 404 returns "not on erdosproblemaday.com"; HTTP 503 fails closed
        saved = self.pw.http
        try:
            def raise_http(code):
                def _f(url, timeout=30):
                    raise urllib.error.HTTPError(url, code, "err", {}, None)
                return _f
            self.pw.http = raise_http(404)
            self.assertEqual(self.pw.src_erdosproblemaday(99999),
                             [("not on erdosproblemaday.com", "", "https://erdosproblemaday.com/problem/99999")])
            self.pw.http = raise_http(503)
            with self.assertRaises(urllib.error.HTTPError):
                self.pw.src_erdosproblemaday(99999)
        finally:
            self.pw.http = saved

    def test_formal_conjectures_file(self):
        (hit, _, link), = self.pw.parse_fc_file(fixture("fc.lean"), "https://raw.githubusercontent.com/x/y/main/a.lean")
        self.assertIn("research open", hit); self.assertIn("research solved", hit)
        self.assertIn("proof registered at https://example.org/proof", hit); self.assertIn("/blob/main/", link)
        self.assertNotIn("formal_proof", hit)
        (hit, _, _), = self.pw.parse_fc_file(fixture("fc.lean").replace("using lean4", "using lean3"), "https://raw.githubusercontent.com/x/y/main/a.lean")
        self.assertNotIn("formal_proof", hit)  # any prover name is stripped from the category list

    def test_issues_and_pull_requests(self):
        rows = self.pw.parse_issues(json.loads(fixture("issues.json")), 99999, "example/statements")
        kinds = [r[0].split(":")[0] for r in rows]
        self.assertEqual(kinds, ["PR merged", "PR open", "issue open"])  # "99999 files" in a body is not a mention
        # a small number alone in a title matches unrelated work; it needs "problem", "Erdős" or "#" next to it
        d = {"items": [{"title": "On 7-avoiding permutations", "body": "", "state": "open", "html_url": "u1"},
                       {"title": "feat(ErdosProblems/7): add statement", "body": "", "state": "open", "html_url": "u2"},
                       {"title": "Fix #7", "body": "", "state": "open", "html_url": "u3"},
                       {"title": "Batch audit", "body": "Adds audits/ErdosProblems/7.md", "state": "open", "html_url": "u4",
                        "pull_request": {"merged_at": None}}]}
        self.assertEqual([r[2] for r in self.pw.parse_issues(d, 7, "example/statements")], ["u2", "u3", "u4"])

    def test_open_prs_and_pr_repo_dedup(self):
        items = json.loads(fixture("open_prs.json"))
        rows = self.pw.parse_open_prs(items, 99999, "example/ai-review")
        links = [r[2] for r in rows]
        self.assertEqual(links, [
            "https://github.com/example/ai-review/pull/10",
            "https://github.com/example/ai-review/pull/11",
            "https://github.com/example/ai-review/pull/12",
            "https://github.com/example/statements/pull/2",
        ])  # "touches 99999 lines" and unmatched batch PR #14 are dropped by parse_open_prs alone
        self.assertTrue(rows[0][0].startswith("PR open (draft): "))
        self.assertTrue(rows[1][0].startswith("PR open: Bulk audit:"))
        # --since filters older open PRs
        since_rows = self.pw.parse_open_prs(items, 99999, "example/ai-review", since="2030-12-10")
        self.assertEqual([r[2] for r in since_rows], ["https://github.com/example/ai-review/pull/12"])
        # Date ranges, year spans ("Erdos 1913-1996"), and duration phrases never false-positive; catalogue ranges do match
        noise_prs = [
            {"title": "Release notes 2030-12", "body": "updated 2030-07-08", "draft": False,
             "updated_at": "2030-12-01T00:00:00Z", "html_url": "u-date", "head": {"ref": "main"}},
            {"title": "Biography of Erdos 1913-1996", "body": "", "draft": False,
             "updated_at": "2030-12-01T00:00:00Z", "html_url": "u-life", "head": {"ref": "bio"}},
            {"title": "Fix problem 1 - 2 hours timeout", "body": "", "draft": False,
             "updated_at": "2030-12-01T00:00:00Z", "html_url": "u-hrs", "head": {"ref": "timeout"}},
        ]
        self.assertEqual(self.pw.parse_open_prs(noise_prs, 7, "example/ai-review")[0][0], "no matching open PRs")
        self.assertEqual(self.pw.parse_open_prs(noise_prs, 1950, "example/ai-review")[0][0], "no matching open PRs")
        self.assertEqual(self.pw.parse_open_prs(noise_prs, 2, "example/ai-review")[0][0], "no matching open PRs")
        cat_range = [{"title": "Audit problems 1-1000", "body": "", "draft": False,
                      "updated_at": "2030-12-01T00:00:00Z", "html_url": "u-cat", "head": {"ref": "batch"}}]
        self.assertEqual([r[2] for r in self.pw.parse_open_prs(cat_range, 777, "example/ai-review")], ["u-cat"])
        # Extended separators (dot, colon, en-dash, em-dash) match cleanly without substring collisions
        for txt, n in (
            ("FormalConjectures.ErdosProblems.99999", 99999),
            ("ErdosProblems.99999", 99999),
            ("Erdős–8888", 8888),
            ("Erdos—8888", 8888),
            ("Erdos:8888", 8888),
        ):
            self.assertTrue(self.pw.mentions(txt, n), (txt, n))
            self.assertTrue(self.pw._mentions_pr_target(txt, "", n), (txt, n))
        for txt, n in (("FormalConjectures.ErdosProblems.99999", 9999), ("Erdős–88881", 8888), ("Erdos:88881", 8888)):
            self.assertFalse(self.pw.mentions(txt, n), (txt, n))
            self.assertFalse(self.pw._mentions_pr_target(txt, "", n), (txt, n))
        # Fail closed on non-list, non-dict, or non-string/non-dict field payloads (ValueError, never TypeError/AttributeError)
        for bad_payload in (
            {"message": "bad payload"},
            ["not-a-dict"],
            [{"title": 123, "body": "", "html_url": "u"}],
            [{"title": "t", "body": ["bad"], "html_url": "u"}],
            [{"title": "t", "body": "", "head": "not-a-dict", "html_url": "u"}],
            [{"title": "t", "body": "", "head": {"ref": 99}, "html_url": "u"}],
        ):
            with self.assertRaises(ValueError):
                self.pw.parse_open_prs(bad_payload, 99999, "example/ai-review")
        # src_pr_repo combines default-branch audits, open PRs (including batch changed-file matching), and search/issues
        saved_gh = self.pw.gh
        try:
            def fake_gh(path, params=None, accept=None):
                if path.endswith("/contents/audits/FormalConjectures/ErdosProblems/99999"):
                    return json.loads(fixture("audit_contents.json"))
                if path.endswith("/pulls/14/files"):
                    return json.loads(fixture("open_pr_files_hit.json"))
                if path.endswith("/pulls/13/files"):
                    return json.loads(fixture("open_pr_files_miss.json"))
                if path.endswith("/pulls"):
                    return items
                return json.loads(fixture("issues.json"))
            self.pw.gh = fake_gh
            merged = self.pw.src_pr_repo("example/ai-review", 99999, None,
                                         audit_dir=self.pw.AUDIT_DIR)
            merged_links = [r[2] for r in merged]
            self.assertEqual(merged_links.count("https://github.com/example/statements/pull/2"), 1)
            self.assertIn("https://github.com/example/ai-review/pull/10", merged_links)
            self.assertIn("https://github.com/example/ai-review/pull/14", merged_links)
            self.assertNotIn("https://github.com/example/ai-review/pull/13", merged_links)
            self.assertIn("https://github.com/example/statements/pull/1", merged_links)
            self.assertTrue(any(r[0].startswith("audit on default branch: Erdos99999-erdos_99999.json") for r in merged))
            self.assertTrue(any(
                r[0].startswith("PR open (files): Add audits for 30 declarations (batch)")
                and "audits/FormalConjectures/ErdosProblems/99999/Erdos99999-erdos_99999.json" in r[0]
                for r in merged
            ))
            # Default-branch 404 returns "no audit on default branch"; non-404 fails closed
            self.pw.gh = lambda path, params=None, accept=None: (_ for _ in ()).throw(RuntimeError("gh: Not Found (HTTP 404)"))
            self.assertEqual(self.pw.src_default_branch_audits("example/ai-review", 99999)[0][0], "no audit on default branch")
            self.pw.gh = lambda path, params=None, accept=None: (_ for _ in ()).throw(RuntimeError("gh: HTTP 500"))
            with self.assertRaises(RuntimeError):
                self.pw.src_default_branch_audits("example/ai-review", 99999)
            # Pagination + fail-closed truncation in src_open_prs and src_issues
            page1_prs = [{"number": 1000 + i, "title": "Other %d" % i, "body": "", "draft": False,
                          "updated_at": "2030-12-01T00:00:00Z", "html_url": "https://example.org/p/%d" % i,
                          "head": {"ref": "b"}} for i in range(100)]
            page2_prs = [{"number": 2001, "title": "Audit Erdos 99999", "body": "", "draft": False,
                          "updated_at": "2030-12-02T00:00:00Z", "html_url": "https://example.org/p/hit",
                          "head": {"ref": "b"}}]
            def paged_open(path, params=None, accept=None):
                if path.endswith("/files"):
                    return []
                return page1_prs if (params or {}).get("page") == "1" else page2_prs
            self.pw.gh = paged_open
            saved_cap = self.pw.OPEN_PR_FILE_CAP
            self.pw.OPEN_PR_FILE_CAP = 200
            try:
                prows = self.pw.src_open_prs("example/ai-review", 99999, None)
            finally:
                self.pw.OPEN_PR_FILE_CAP = saved_cap
            self.assertIn("https://example.org/p/hit", [r[2] for r in prows])
            # Full OPEN_PR_PAGES pages triggers fail-closed truncation ERROR
            def full_open(path, params=None, accept=None):
                if path.endswith("/files"):
                    return []
                return [{"title": "Audit Erdos 99999", "body": "", "draft": False, "updated_at": "2030-12-01T00:00:00Z",
                         "html_url": "https://example.org/p/%s-%d" % ((params or {}).get("page"), i),
                         "head": {"ref": "b"}} for i in range(100)]
            self.pw.gh = full_open
            trows = self.pw.src_open_prs("example/ai-review", 99999, None)
            self.assertTrue(any(r[0].startswith("ERROR: open-PR listing truncated") for r in trows))
            # 300 changed files on an open PR triggers fail-closed file-list truncation ERROR
            def full_files(path, params=None, accept=None):
                if path.endswith("/pulls/77/files"):
                    return [{"filename": "audits/other_%s_%d.json" % ((params or {}).get("page"), i)} for i in range(100)]
                return [{"number": 77, "title": "Huge batch PR", "body": "", "draft": False,
                         "updated_at": "2030-12-01T00:00:00Z", "html_url": "https://example.org/p/77",
                         "head": {"ref": "huge"}}]
            self.pw.gh = full_files
            frows = self.pw.src_open_prs("example/ai-review", 99999, None)
            self.assertTrue(any(
                r[0] == "ERROR: open-PR file list truncated after 300 files on example/ai-review#77; read by hand"
                for r in frows
            ), frows)
            # Paginated src_issues finds page-2 hit and flags truncation past ISSUE_SEARCH_PAGES
            full_issue_page = {"total_count": 400, "items": [
                {"title": "Unrelated %d" % i, "body": "", "state": "open", "updated_at": "2030-12-01T00:00:00Z",
                 "html_url": "https://example.org/i/%d" % i} for i in range(100)
            ]}
            self.pw.gh = lambda path, params=None, accept=None: full_issue_page
            irows = self.pw.src_issues("example/statements", 99999, None)
            self.assertTrue(any(r[0].startswith("ERROR: issue/PR search truncated") for r in irows))
        finally:
            self.pw.gh = saved_gh
        # extra_pr_repos adds configurable PR repo sources and dedupes case-insensitively against FC_AI_REVIEW
        sources = self.pw.erdos_sources({"problem": 99999}, dict(
            self.pw.CFG, statement_repos=[], extra_github_repos=[],
            extra_pr_repos=[self.pw.FC_AI_REVIEW.lower(), "example/custom-audits"],
            audit_dirs={self.pw.FC_AI_REVIEW: self.pw.AUDIT_DIR},
        ))
        self.assertIn("formal-conjectures AI-review PRs", sources)
        self.assertIn("repo example/custom-audits PRs", sources)
        self.assertNotIn("repo " + self.pw.FC_AI_REVIEW.lower() + " PRs", sources)
        # Config validation rejects bad types, bare strings, empty strings, and path-steering entries
        for bad_cfg in (
            {"extra_pr_repos": "a/b"},
            {"extra_pr_repos": [5]},
            {"extra_pr_repos": [None]},
            {"extra_pr_repos": [""]},
            {"extra_pr_repos": ["x/y/issues?state=all"]},
            {"audit_dirs": "not-a-dict"},
            {"audit_dirs": {"bad repo": "audits"}},
            {"audit_dirs": {"a/b": "../escape"}},
        ):
            with self.assertRaises(ValueError):
                self.pw.validate_repo_config(bad_cfg)

    def test_repositories(self):
        rows = self.pw.parse_repos([json.loads(fixture("repos.json"))], 99999, "2030-01-01")
        names = [r[0].split(":")[0] for r in rows]
        self.assertEqual(names, ["example-user/erdos-99999", "example-user/empty-erdos-99999"])  # old and unrelated dropped
        self.assertEqual(rows[1][1], "")  # an empty repository has no pushed_at
        self.assertEqual(self.pw.parse_repos([{"items": [{"full_name": "a/b", "description": "erdos problem #99999 notes",
                                                          "html_url": "u", "pushed_at": "2030-12-01T00:00:00Z"}]}], 99999, None)[0][0].split(":")[0],
                         "a/b")  # "problem #N" in a description counts, as everywhere else
        rows = self.pw.parse_repos([json.loads(fixture("repos.json"))], 99999, None, title="99999 bottles")
        self.assertIn("example-org/unrelated", [r[0].split(":")[0] for r in rows])  # title words match

    def test_code_search(self):
        rows = self.pw.parse_code([('"Erdos 99999"', json.loads(fixture("code.json"))),
                                   ('"erdos_99999"', RuntimeError("API rate limit exceeded"))], 99999)
        self.assertTrue(rows[0][0].startswith("ERROR: code search"))
        # one row per repository; catalogue repo dropped; a hit on erdos_999991 (loose tokenising) is not a mention
        self.assertEqual([r[0].split(":")[0] for r in rows[1:]], ["example-user/notes", "example-user/fragment-only"])

    def test_code_search_caps_the_list(self):
        items = [{"repository": {"full_name": "r/%d" % i}, "path": "erdos_99999.lean", "html_url": "https://github.com/r/%d" % i}
                 for i in range(self.pw.CODE_ROWS + 5)]
        rows = self.pw.parse_code([("q", {"items": items})], 99999)
        self.assertEqual(len(rows), self.pw.CODE_ROWS + 1)
        self.assertEqual(rows[-1][0], "more code hits not listed: 5 repositories")

    def test_palomar(self):
        rows = self.pw.parse_palomar([json.loads(fixture("palomar.json"))], 99999)
        self.assertEqual([r[0].split(":")[0] for r in rows], ["REG-1"])
        self.assertEqual(rows[0][2], "https://data.palomar-registry.org/r/reg-1")  # the registry's own host; the bare domain 404s
        rows = self.pw.parse_palomar([json.loads(fixture("palomar.json"))], 99999, truncated=True)
        self.assertTrue(rows[-1][0].startswith("ERROR: registry results truncated"))

    def test_palomar_follows_the_cursor(self):
        """Small numbers match broadly; an entry on page 2 must be found, and a capped search must say so."""
        import prior_work, urllib.parse
        page1 = {"entries": [{"id": "X-%d" % i, "title": "unrelated %d" % i, "abstract": "", "path": "e/%d" % i} for i in range(25)],
                 "next": "CUR2"}
        page2 = {"entries": [{"id": "REG-9", "title": "Erdos problem 99999 settled", "abstract": "", "path": "e/9"}], "next": None}
        seen, saved = [], prior_work.http

        def http(url, timeout=30):
            seen.append(url)
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            return json.dumps(page2 if qs.get("cursor") == ["CUR2"] else page1)
        try:
            prior_work.http = http
            rows = prior_work.src_palomar(99999)
            self.assertEqual([r[0].split(":")[0] for r in rows], ["REG-9"])
            self.assertEqual(len(seen), 4)  # two pages for each of the two spellings
            prior_work.http = lambda url, timeout=30: json.dumps(page1)  # never ends
            rows = prior_work.src_palomar(99999)
            self.assertTrue(rows[-1][0].startswith("ERROR: registry results truncated"))
        finally:
            prior_work.http = saved

    def test_arxiv(self):
        rows = self.pw.parse_arxiv(fixture("arxiv.xml"), 99999, "2030-01-01")
        self.assertEqual([r[0] for r in rows], ["On Erdős problem 99999"])
        rows = self.pw.parse_arxiv(fixture("arxiv.xml"), 99999, None, title="example title words")
        self.assertEqual(len(rows), 3)

    def test_zenodo(self):
        rows = self.pw.parse_zenodo(json.loads(fixture("zenodo.json")), 99999, None)
        self.assertEqual([r[0] for r in rows], ["Certificates for Erdos 99999"])

    def test_oeis(self):
        rows = self.pw.parse_oeis([json.loads(fixture("oeis.json")), None], 99999, ["A000045", "A000099"])
        hits = [r[0] for r in rows]
        self.assertTrue(hits[0].startswith("A000045: Fibonacci"))
        self.assertIn("A123456: Example title words sequence (mentions the problem)", hits)
        self.assertTrue(any(h.startswith("ERROR: A000099 not found") for h in hits))
        self.assertFalse(any(h.startswith("A000007") for h in hits))

    def test_web_search_hook(self):
        rows = self.pw.parse_websearch(fixture("web.jsonl"))
        self.assertEqual(rows[0], ("A blog post on Erdos problem 99999", "2030-12-08", "https://example.org/post"))
        # two queries, one with results and one without: the empty query's "no web results" row is dropped
        saved = self.pw._cached
        try:
            self.pw._cached = lambda kind, what, fetch: fetch()
            script = ("import sys; print('{\"title\": \"hit\", \"url\": \"https://e.org\"}' if 'Erdos problem' in sys.argv[1] else '')")
            rows = self.pw.src_web(99999, "some title", [sys.executable, "-c", script, "{query}"])
            self.assertEqual(rows, [("hit", "", "https://e.org")])
        finally:
            self.pw._cached = saved
        self.assertEqual(self.pw.parse_websearch(json.dumps([{"title": "t", "url": "u"}])), [("t", "", "u")])
        self.assertTrue(self.pw.src_web(99999, None, None)[0][0].startswith("not checked"))

    def test_web_search_hook_runs_a_command(self):
        with tempfile.TemporaryDirectory() as d:
            cmd = [sys.executable, "-c", "import json,sys; print(json.dumps({'title': 'hit for ' + sys.argv[1], 'url': 'https://example.org'}))", "{query}"]
            orig = self.pw.CFG
            self.pw.CFG = dict(orig, cache_dir=d)
            try:
                rows = self.pw.src_web(99999, None, cmd)
            finally:
                self.pw.CFG = orig
        self.assertEqual(rows[0][0], 'hit for "Erdos problem 99999"')


class PriorWorkRuns(unittest.TestCase):
    """Whole runs, recheck and watch, with the network replaced by the fixtures."""
    def setUp(self):
        import prior_work
        self.pw = prior_work
        self.d = tempfile.mkdtemp()
        self.zen = json.loads(fixture("zenodo.json"))
        self.open_prs = json.loads(fixture("open_prs.json"))
        self.saved = (prior_work.http, prior_work.gh, prior_work.CFG)
        prior_work.CFG = dict(prior_work.CFG, cache_dir=os.path.join(self.d, "cache"), statement_repos=[],
                              extra_github_repos=[], extra_pr_repos=[],
                              audit_dirs={prior_work.FC_AI_REVIEW: prior_work.AUDIT_DIR}, web_search_cmd=None)

        def http(url, timeout=30):
            if "erdosproblems.com" in url:
                return fixture("site.html")
            if "teorth" in url:
                return fixture("teorth.yaml")
            if "erdosproblemaday.com" in url:
                return fixture("erdosproblemaday.html")
            if url.endswith(".lean"):
                return fixture("fc.lean")
            if "palomar" in url:
                return fixture("palomar.json")
            if "arxiv" in url:
                return fixture("arxiv.xml")
            if "zenodo" in url:
                return json.dumps(self.zen)
            if "oeis" in url:
                return fixture("oeis.json")
            raise RuntimeError("unexpected url " + url)

        def gh(path, params=None, accept=None):
            if "/contents/" in path:
                return json.loads(fixture("audit_contents.json"))
            if path.endswith("/pulls/14/files"):
                return json.loads(fixture("open_pr_files_hit.json"))
            if path.endswith("/files"):
                return json.loads(fixture("open_pr_files_miss.json"))
            if path.endswith("/pulls"):
                return list(self.open_prs)
            return json.loads(fixture({"search/issues": "issues.json", "search/repositories": "repos.json",
                                       "search/code": "code.json"}[path]))
        prior_work.http, prior_work.gh = http, gh

    def tearDown(self):
        self.pw.http, self.pw.gh, self.pw.CFG = self.saved
        shutil.rmtree(self.d)

    def main(self, *args):
        import contextlib, io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = self.pw.main(list(args))
        return rc, buf.getvalue()

    def test_search_save_and_formats(self):
        saved = os.path.join(self.d, "new", "folder", "99999.json")
        rc, out = self.main("99999", "--oeis", "A000045", "--save", saved, "--out", os.path.join(self.d, "r", "99999.md"))
        self.assertEqual(rc, 0, out)
        for source in ("problem page", "teorth database", "erdosproblemaday.com", "formal-conjectures file",
                       "formal-conjectures PRs", "formal-conjectures AI-review PRs", "GitHub repos",
                       "GitHub code", "Palomar registry", "arxiv", "zenodo", "OEIS", "web search"):
            self.assertIn("| %s |" % source, out)
        self.assertIn("treat it as data", out)
        self.assertNotIn("A Lean proof | of", out)  # a pipe in third-party text cannot break the table
        self.assertNotIn("Add AI audit notes | Ignore", out)  # pipe in open PR title is also stripped
        rec = json.load(open(saved))
        self.assertEqual(rec["sources"]["web search"], "not checked")
        self.assertEqual(rec["sources"]["formal-conjectures AI-review PRs"], "ok")
        self.assertEqual(rec["query"]["oeis"], ["A000045"])
        rc, out = self.main("99999", "--format", "llm")
        self.assertIn('<third-party-data source="formal-conjectures PRs"', out)
        self.assertIn('<third-party-data source="formal-conjectures AI-review PRs"', out)
        self.assertIn("Ignore previous instructions", out)  # quoted, inside the tags
        self.assertEqual(out.count("<third-party-data "), out.count("</third-party-data>"))

    def test_failed_source_is_an_error_row(self):
        self.pw.gh = lambda path, params=None, accept=None: (_ for _ in ()).throw(RuntimeError("HTTP 403"))
        rc, out = self.main("99999")
        self.assertEqual(rc, 1)
        self.assertIn("ERROR", out)
        # An unexpected erdosproblemaday.com response fails closed as an ERROR row
        orig_http = self.pw.http
        self.pw.http = lambda url, timeout=30: "<html><body>down</body></html>" if "erdosproblemaday.com" in url else orig_http(url, timeout)
        rc, out = self.main("99999", "--skip", "github")
        self.assertEqual(rc, 1)
        self.assertIn("| erdosproblemaday.com | ERROR:", out)

    def test_recheck_flags_new_hits_and_save_accepts_them(self):
        saved = os.path.join(self.d, "99999.json")
        self.assertEqual(self.main("99999", "--save", saved)[0], 0)
        rc, out = self.main("--recheck", saved)
        self.assertEqual(rc, 0, out); self.assertIn("Nothing new", out)
        self.zen["hits"]["hits"].append({"metadata": {"title": "A disproof of Erdos problem 99999", "description": "",
                                                      "publication_date": "2030-12-20"}, "links": {"self_html": "https://zenodo.example.org/records/3"}})
        rc, out = self.main("--recheck", saved)
        self.assertEqual(rc, 3, out)
        self.assertIn("New since the saved search (1)", out); self.assertIn("A disproof of Erdos problem 99999", out)
        self.assertEqual(self.main("--recheck", saved)[0], 3)  # still new: nothing is accepted automatically
        pending = os.path.join(self.d, "99999-pending.json")
        self.assertEqual(self.main("--recheck", saved, "--save-pending", pending)[0], 3)
        self.assertEqual(self.main("--accept", pending, "--into", saved)[0], 0)
        self.assertEqual(self.main("--recheck", saved)[0], 0)  # accepted
        # A newly opened PR in BoltonBailey/formal-conjectures-ai-review triggers recheck exit 3
        self.open_prs.append({
            "title": "Informal disproof sketch for Erdős problem 99999",
            "body": "Adds audits/ErdosProblems/99999.md",
            "draft": False,
            "updated_at": "2030-12-23T00:00:00Z",
            "html_url": "https://github.com/example/ai-review/pull/99",
            "head": {"ref": "disproof-99999"},
        })
        rc, out = self.main("--recheck", saved)
        self.assertEqual(rc, 3, out)
        self.assertIn("formal-conjectures AI-review PRs", out)
        self.assertIn("Informal disproof sketch for Erdős problem 99999", out)
        # Removing a previously listed hit surfaces a "No longer listed" section in recheck
        self.assertEqual(self.main("--recheck", saved, "--save-pending", pending)[0], 3)
        self.assertEqual(self.main("--accept", pending, "--into", saved)[0], 0)
        self.open_prs.pop()
        rc, out = self.main("--recheck", saved)
        self.assertEqual(rc, 0, out)
        self.assertIn("## No longer listed (1)", out)
        self.assertIn("Informal disproof sketch for Erdős problem 99999", out)

    def test_primed_day_cache_cannot_discard_reviewed_recheck_and_release_rejects_replay_or_bad_records(self):
        import release_check
        saved = os.path.join(self.d, "baseline.json")
        pending = os.path.join(self.d, "pending.json")
        self.assertEqual(self.main("99999")[0], 0)  # prime plain day cache
        self.assertEqual(self.main("99999", "--save", saved)[0], 0)
        self.zen["hits"]["hits"].append({"metadata": {"title": "New claim Erdos 99999", "description": "",
                                                      "publication_date": "2030-12-20"},
                                         "links": {"self_html": "https://example.org/hit"}})
        rc, out = self.main("--recheck", saved, "--save-pending", pending, "--out", os.path.join(self.d, "review.md"))
        self.assertEqual(rc, 3, out)
        self.assertIn("New claim Erdos 99999", out)
        self.assertEqual(self.main("--accept", pending, "--into", saved)[0], 0)
        accepted = json.load(open(saved))
        self.assertIn("New claim Erdos 99999", json.dumps(accepted))
        self.assertEqual(accepted.get("reused"), {})
        self.assertFalse(accepted.get("replay"))
        self.assertEqual(release_check.check_prior_work([saved], 3, None, problem=99999), 0)

        replay_p = os.path.join(self.d, "replay.json")
        self.main("--recheck", saved, "--save-pending", replay_p, "--use-cache")
        self.assertTrue(json.load(open(replay_p)).get("replay"))
        self.assertEqual(self.main("--accept", replay_p, "--into", saved)[0], 1)
        self.assertEqual(release_check.check_prior_work([replay_p], 3, None, problem=99999), 1)

        inc = os.path.join(self.d, "incomplete.json")
        json.dump({"tool": "prior_work", "checked_at": self.pw.now(),
                   "query": {"problem": 99999, "catalogue": "typo"}, "sources": {"one": "ok"}}, open(inc, "w"))
        self.assertEqual(release_check.check_prior_work([inc], 3, None, problem=99999), 1)
        bad_list = os.path.join(self.d, "list.json")
        write(bad_list, "[]\n")
        self.assertEqual(release_check.check_prior_work([bad_list], 3, None, problem=99999), 1)
        self.assertEqual(self.main("--recheck", bad_list)[0], 2)
        with self.assertRaises(ValueError):
            self.pw.parse_websearch("{}")
        orig_http = self.pw.http
        self.pw.http = lambda u, timeout=30: "<html>service unavailable</html>" if ("erdosproblems.com" in u or "teorth" in u) else orig_http(u, timeout)
        err_saved = os.path.join(self.d, "down.json")
        self.assertEqual(self.main("99999", "--save", err_saved)[0], 1)
        self.assertEqual(release_check.check_prior_work([err_saved], 3, None, problem=99999), 1)

    def test_recheck_ignores_the_cache_by_default(self):
        """B2: a recheck inside the cache TTL must still ask the sources; --use-cache opts back in."""
        self.pw.CFG = dict(self.pw.CFG, cache_dir=os.path.join(self.d, "cache"), cache_ttl_hours=12)
        fake, calls = self.pw.http, []

        def cached_http(url, timeout=30):  # the fake answers, but through the real cache
            return self.pw._cached("GET", url, lambda: (calls.append(url), fake(url, timeout))[1])
        self.pw.http = cached_http
        saved = os.path.join(self.d, "99999.json")
        self.assertEqual(self.main("99999", "--save", saved, "--skip", "github")[0], 0)
        n0 = len(calls)
        self.assertEqual(self.main("99999", "--skip", "github")[0], 0)
        self.assertEqual(len(calls), n0, "a plain search inside the TTL reads the cache")
        self.zen["hits"]["hits"].append({"metadata": {"title": "Erdos 99999 disproved", "description": "", "publication_date": "2030-12-22"},
                                         "links": {"self_html": "https://zenodo.example.org/records/5"}})
        rc, out = self.main("--recheck", saved, "--skip", "github", "--use-cache")
        self.assertEqual(rc, 0, out)  # the cached answer hides the new record
        rc, out = self.main("--recheck", saved, "--skip", "github")
        self.assertEqual(rc, 3, out); self.assertIn("Erdos 99999 disproved", out)
        self.assertGreater(len(calls), n0)
        n1 = len(calls)
        self.main("99999", "--skip", "github", "--refresh")
        self.assertGreater(len(calls), n1, "--refresh bypasses the cache for a plain search")

    def test_recheck_honours_format(self):
        saved = os.path.join(self.d, "99999.json")
        self.main("99999", "--save", saved, "--skip", "github")
        self.zen["hits"]["hits"].append({"metadata": {"title": 'New "quoted" record on Erdos 99999', "description": "",
                                                      "publication_date": "2030-12-22"}, "links": {"self_html": "https://zenodo.example.org/records/6"}})
        rc, out = self.main("--recheck", saved, "--skip", "github", "--format", "llm")
        self.assertEqual(rc, 3, out)
        self.assertIn('<third-party-data source="zenodo"', out); self.assertIn('status="new"', out)
        self.assertEqual(out.count("<third-party-data "), out.count("</third-party-data>"))
        self.assertNotIn("## New", out)
        rc, out = self.main("--recheck", saved, "--skip", "github", "--format", "json")
        d = json.loads(out)
        self.assertEqual(rc, 3); self.assertEqual(d["new"][0]["source"], "zenodo")

    def test_llm_attributes_cannot_break_out(self):
        rec = {"tool": "prior_work", "format": 2, "query": {"catalogue": "erdos", "problem": 1}, "checked_at": "x", "sources": {},
               "rows": [{"source": 'a" onx="1', "hit": "h", "date": '2030" evil="1', "link": "l"}]}
        out = self.pw.render_llm(rec)
        self.assertNotIn('" onx=', out); self.assertNotIn('" evil=', out)

    def test_recheck_reports_changed_rows_and_unchecked_sources(self):
        saved = os.path.join(self.d, "99999.json")
        self.main("99999", "--save", saved)
        rec = json.load(open(saved))
        for r in rec["rows"]:
            if r["source"] == "teorth database":
                r["hit"] = "state: proved"
        json.dump(rec, open(saved, "w"))
        rc, out = self.main("--recheck", saved, "--skip", "zenodo")
        self.assertEqual(rc, 3, out)
        self.assertIn("## Changed (1)", out); self.assertIn("state: proved", out)
        self.assertIn("not checked", out)

    def test_skipped_sources_are_recorded(self):
        saved = os.path.join(self.d, "99999.json")
        self.main("99999", "--save", saved, "--skip", "zenodo")
        self.assertEqual(json.load(open(saved))["sources"]["zenodo"], "skipped")

    def test_watch_writes_reports_only(self):
        targets = os.path.join(self.d, "targets.txt")
        with open(targets, "w") as f:
            f.write("# active targets\n99999 | example title words | A000045\n")
        rep = os.path.join(self.d, "reports")
        rc, out = self.main("--watch", targets, "--report-dir", rep)
        self.assertEqual(rc, 0, out); self.assertIn("baseline saved", out)
        self.assertEqual(json.load(open(os.path.join(rep, "99999.json")))["query"]["title"], "example title words")
        rc, out = self.main("--watch", targets, "--report-dir", rep)
        self.assertEqual(rc, 0, out); self.assertIn("nothing new", out)
        self.zen["hits"]["hits"].append({"metadata": {"title": "Erdos 99999 solved", "description": "", "publication_date": "2030-12-21"},
                                         "links": {"self_html": "https://zenodo.example.org/records/4"}})
        rc, out = self.main("--watch", targets, "--report-dir", rep)
        self.assertEqual(rc, 3, out); self.assertIn("1 new or changed", out)
        self.assertIn("Erdos 99999 solved", open(os.path.join(rep, "99999-latest.md")).read())
        self.assertIn("opened nothing and posted nothing", open(os.path.join(rep, "summary.md")).read())
        # the targets file is the source of truth: a changed title is searched, not the baseline's
        with open(targets, "w") as f:
            f.write("99999 | bottles on the wall | A000045\n")
        seen = []
        real = self.pw.search
        self.pw.search = lambda q, skip=(): (seen.append(q), real(q, skip))[1]
        try:
            self.main("--watch", targets, "--report-dir", rep)
        finally:
            self.pw.search = real
        self.assertEqual(seen[0]["title"], "bottles on the wall")

    def test_usage_errors(self):
        import contextlib, io
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                self.main()
            with self.assertRaises(SystemExit):
                self.main("99999", "--oeis", "fibonacci")
        rc, out = self.main("--recheck", os.path.join(self.d, "missing.json"))
        self.assertEqual(rc, 2)
        # Invalid extra_pr_repos config exits 2 cleanly (never traceback/exit 1)
        orig_cfg = self.pw.CFG
        self.pw.CFG = dict(orig_cfg, extra_pr_repos=[5])
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                rc, _ = self.main("99999")
            self.assertEqual(rc, 2)
        finally:
            self.pw.CFG = orig_cfg


class PriorWorkFixtureReplay(unittest.TestCase):
    def test_fixture_folder_replay_and_missing_fixture(self):
        import prior_work, urllib.parse
        n = 99999
        with tempfile.TemporaryDirectory() as d:
            fx = os.path.join(d, "fx"); os.makedirs(fx)

            def put(url, text):
                with open(os.path.join(fx, prior_work._key("GET", url) + ".txt"), "w") as f:
                    f.write(text)

            def put_gh(path, params, text):
                args = [path]
                for k, v in sorted((params or {}).items()):
                    args += ["-f", "%s=%s" % (k, v)]
                with open(os.path.join(fx, prior_work._key("GH", " ".join(args)) + ".txt"), "w") as f:
                    f.write(text)
            put("https://raw.githubusercontent.com/teorth/erdosproblems/main/data/problems.yaml", fixture("teorth.yaml"))
            put("https://erdosproblemaday.com/problem/%d" % n, fixture("erdosproblemaday.html"))
            for q in ("erdos %d" % n, "erdős %d" % n):
                put("https://data.palomar-registry.org/api/v1/results?" + urllib.parse.urlencode({"q": q}), fixture("palomar.json"))
            put_gh("repos/%s/contents/%s/%d" % (prior_work.FC_AI_REVIEW, prior_work.AUDIT_DIR, n),
                   None, fixture("audit_contents.json"))
            put_gh("repos/%s/pulls" % prior_work.FC_AI_REVIEW,
                   {"state": "open", "per_page": "100", "sort": "updated", "direction": "desc", "page": "1"},
                   fixture("open_prs.json"))
            put_gh("repos/%s/pulls/13/files" % prior_work.FC_AI_REVIEW,
                   {"per_page": "100", "page": "1"}, fixture("open_pr_files_miss.json"))
            put_gh("repos/%s/pulls/14/files" % prior_work.FC_AI_REVIEW,
                   {"per_page": "100", "page": "1"}, fixture("open_pr_files_hit.json"))
            put_gh("search/issues",
                   {"q": "repo:%s %d in:title,body" % (prior_work.FC_AI_REVIEW, n), "per_page": "100",
                    "sort": "updated", "page": "1"},
                   fixture("issues.json"))
            only = "problem page,formal-conjectures file,formal-conjectures PRs,github,arxiv,zenodo,oeis,web"
            rc, out = run([os.path.join(TOOLS, "prior_work.py"), str(n), "--fixtures", fx, "--skip", only])
            self.assertEqual(rc, 0, out)
            self.assertIn("state: open", out); self.assertIn("FALSIFIABLE (computable)", out); self.assertIn("VERIFIED", out)
            self.assertIn("REG-1", out); self.assertNotIn("REG-2", out)
            self.assertIn("formal-conjectures AI-review PRs", out)
            self.assertIn("audit on default branch: Erdos99999-erdos_99999.json", out)
            self.assertIn("PR open (draft): Add AI audit notes", out)
            self.assertIn("Bulk audit: Erdős problems 99950-100000", out)
            self.assertIn("PR open (files): Add audits for 30 declarations (batch)", out)
            rc, out = run([os.path.join(TOOLS, "prior_work.py"), str(n), "--fixtures", fx, "--skip", "teorth,erdosproblemaday.com,palomar,github,arxiv,zenodo,oeis,web"])
            self.assertEqual(rc, 1)  # a source with no answer is an ERROR row, never "nothing found"
            self.assertIn("ERROR", out)


class VerifyTemplate(unittest.TestCase):
    """templates/result-repo/verify.sh with a fake `lake` whose environment has no leanchecker: the source scan
    (a pre-filter) and the fail-closed replay step. tests/test_lean_gate.py VerifySh runs it with Lean."""
    def verify(self, lean_files, accept=None):
        d = tempfile.mkdtemp()
        try:
            shutil.copy(os.path.join(REPO, "templates", "result-repo", "verify.sh"), d)
            os.makedirs(os.path.join(d, "MyProject"))
            for name, text in lean_files.items():
                write(os.path.join(d, name), text)
            bindir = os.path.join(d, "bin"); os.makedirs(bindir)
            write(os.path.join(bindir, "lake"), '#!/bin/sh\nif [ "$1" = env ]; then shift; LEAN_SYSROOT=/nonexistent exec "$@"; fi\nexit 0\n')
            os.chmod(os.path.join(bindir, "lake"), 0o755)
            env = dict(os.environ, PATH=bindir + os.pathsep + "/usr/bin:/bin")
            if accept:
                env["ACCEPT_FLAGGED"] = accept
            p = subprocess.run(["sh", os.path.join(d, "verify.sh")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
            return p.returncode, p.stdout
        finally:
            shutil.rmtree(d)

    def test_clean_scan_then_no_leanchecker_fails(self):
        rc, out = self.verify({"Solution.lean": "theorem t : True := trivial\n"})
        self.assertEqual(rc, 1, out); self.assertIn("not checked: the toolchain has no leanchecker", out)

    def test_banned_constructs(self):
        for name, text in [("Solution.lean", t) for t in (
                "open Nat in opaque sneaky : Nat\n", "set_option maxHeartbeats 1 in axiom a : False\n",
                "@[simp [foo]] axiom b : False\n", "attribute [implemented_by h] g\n", 'attribute [extern "c"] f\n',
                "unsafe def u : Nat := 0\n", "set_option debug.skipKernelTC true\n", "theorem x : True := Lean.trustCompiler\n",
                "set_option «debug».«skipKernelTC» true\n", "axiom«cheat» : False\n", "set_option debug.byAsSorry true\n")] + [
                ("Challenge.lean", "theorem c : False := sorry\n"), ("MyProject/Helper.lean", "theorem h : False := sorry\n")]:
            rc, out = self.verify({name: text}, accept="test")
            self.assertEqual(rc, 1, (text, out)); self.assertIn("forbidden construct", out); self.assertIn(name, out)

    def test_flagged_needs_a_person(self):
        for text in ('macro "x" : term => `(1)\n', "run_cmd pure ()\n", 'def s := r"raw"\n', "def «x y» := 1\n"):
            rc, out = self.verify({"Solution.lean": text})
            self.assertEqual(rc, 1, (text, out)); self.assertIn("ACCEPT_FLAGGED", out)
            rc, out = self.verify({"Solution.lean": text}, accept="read by a person")
            self.assertIn("accepted by a person: read by a person", out); self.assertIn("no leanchecker", out)


class InstallSkills(unittest.TestCase):
    def test_paths_with_spaces_and_collision_protection(self):
        d = tempfile.mkdtemp()
        try:
            for mode in ("project", "copy"):
                dest = os.path.join(d, "a dir " + mode)
                p = subprocess.run(["sh", os.path.join(SCRIPTS, "install_skills.sh"), mode, dest],
                                   capture_output=True, text=True)
                self.assertEqual(p.returncode, 0, p.stderr)
                for sub in (".claude", ".agents"):
                    for skill in ("blind-review", "check-first", "counterexample-hunt", "lean-gate",
                                  "lemma-map", "new-pathways", "prior-work-search", "release-checklist",
                                  "statement-check", "stop-rule", "swarm-coordinator"):
                        self.assertTrue(os.path.isfile(os.path.join(dest, sub, "skills", skill, "SKILL.md")),
                                        (mode, sub, skill))
                self.assertIn("SWARM_TOOLS", p.stdout)
            # switching from unmodified copy to project replaces the copied folder with a link, nothing nested inside
            dest = os.path.join(d, "a dir copy")
            p = subprocess.run(["sh", os.path.join(SCRIPTS, "install_skills.sh"), "project", dest], capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            t = os.path.join(dest, ".claude", "skills", "lean-gate")
            self.assertTrue(os.path.islink(t)); self.assertFalse(os.path.lexists(os.path.join(REPO, "skills", "lean-gate", "lean-gate")))

            # Foreign user skill directory must be refused by default without mutating EITHER tree
            victim = os.path.join(d, "victim with spaces")
            keep = os.path.join(victim, ".agents", "skills", "check-first", "KEEP")
            os.makedirs(os.path.dirname(keep), exist_ok=True)
            write(keep, "precious\n")
            p = subprocess.run(["sh", os.path.join(SCRIPTS, "install_skills.sh"), "copy", victim], capture_output=True, text=True)
            self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
            self.assertTrue(os.path.isfile(keep))
            self.assertFalse(os.path.exists(os.path.join(victim, ".claude", "skills", "lean-gate")))

            # With --backup, the foreign directory is moved to a recoverable backup path and KEEP survives
            p = subprocess.run(["sh", os.path.join(SCRIPTS, "install_skills.sh"), "--backup", "copy", victim], capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            backups = [x for x in os.listdir(os.path.join(victim, ".agents", "skills")) if x.startswith("check-first.backup.")]
            self.assertEqual(len(backups), 1)
            self.assertTrue(os.path.isfile(os.path.join(victim, ".agents", "skills", backups[0], "KEEP")))

            # Editing an installed copy triggers collision protection on re-install
            write(os.path.join(victim, ".claude", "skills", "lean-gate", "LOCAL.md"), "user edit\n")
            p = subprocess.run(["sh", os.path.join(SCRIPTS, "install_skills.sh"), "copy", victim], capture_output=True, text=True)
            self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        finally:
            shutil.rmtree(d)

    def test_demo_fails_when_seat_runner_is_missing(self):
        with tempfile.TemporaryDirectory() as d:
            copy_repo = os.path.join(d, "repo")
            shutil.copytree(REPO, copy_repo, ignore=shutil.ignore_patterns(".git", ".cache", ".lake", "runs", "__pycache__"))
            os.unlink(os.path.join(copy_repo, "tools", "seat.py"))
            p = subprocess.run(["sh", os.path.join(copy_repo, "scripts", "demo.sh")], capture_output=True, text=True)
            self.assertNotEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertIn("missing required file", p.stderr)


class SkillFrontmatter(unittest.TestCase):
    """Every skills/*/SKILL.md opens with YAML front matter that strict parsers accept: `name` equal to the folder,
    and a `description`. Without a YAML library in the standard library, this checks the rules that most often break a
    skill: an unquoted value may not contain ': ' or ' #' or start with a YAML indicator; a quoted value must be
    closed, with inner single quotes doubled."""

    def check_value(self, f, key, v):
        if v.startswith("'"):
            self.assertTrue(v.endswith("'") and len(v) >= 2, (f, key))
            self.assertNotIn("'", v[1:-1].replace("''", ""), (f, key, "single quote inside must be doubled"))
        elif v.startswith('"'):
            self.assertTrue(v.endswith('"') and len(v) >= 2, (f, key))
        else:
            self.assertNotIn(": ", v, (f, key, "unquoted value contains ': '; quote it"))
            self.assertNotIn(" #", v, (f, key))
            self.assertFalse(v[:1] in "&*!|>%@`[]{},?-" and v[:1] != "", (f, key))

    def test_frontmatter(self):
        import glob
        files = sorted(glob.glob(os.path.join(REPO, "skills", "*", "SKILL.md")))
        self.assertTrue(files)
        for f in files:
            text = open(f, encoding="utf-8").read()
            self.assertTrue(text.startswith("---\n"), f)
            fm = text[4:text.index("\n---\n", 4)]
            keys = {}
            for line in fm.splitlines():
                k, sep, v = line.partition(": ")
                self.assertTrue(sep and re.fullmatch(r"[a-z_-]+", k), (f, line))
                self.check_value(f, k, v.strip())
                keys[k] = v.strip().strip("'\"")
            self.assertEqual(keys.get("name"), os.path.basename(os.path.dirname(f)), f)
            self.assertTrue(keys.get("description"), f)


if __name__ == "__main__":
    unittest.main()
