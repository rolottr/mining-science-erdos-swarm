import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.join(REPO, "tools", "packet_gate.py")
EXAMPLE_PACKET = os.path.join(REPO, "examples", "gate0-packet")


def run_cli(*args):
    return subprocess.run(
        [sys.executable, TOOL] + list(args),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


GOOD_VERIFIER = """\
import sys
SCALE = 1000000

def need(ok, msg):
    if not ok:
        print("VIOLATION: " + msg, file=sys.stderr)
        raise SystemExit(10)

def verify_bound(limit):
    margin = 125000
    need(margin > limit, "margin too small")
    print(f"margin={margin / SCALE:.6f} > limit={limit / SCALE:.6f}")
    return margin

def test_planted_failure():
    try:
        verify_bound(200000)
    except SystemExit as exc:
        if exc.code != 10:
            raise SystemExit(1)
    else:
        raise SystemExit("planted failure did not fail")
    verify_bound(100000)
    print("CONTROL_OK")

def main():
    if "--self-test" in sys.argv:
        test_planted_failure()
    else:
        verify_bound(100000)

if __name__ == "__main__":
    main()
"""


class PacketGateTests(unittest.TestCase):
    def test_self_test_and_example_packet(self):
        p = run_cli("--self-test")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        pj = run_cli("--self-test", "--json")
        self.assertEqual(pj.returncode, 0, pj.stdout + pj.stderr)
        data = json.loads(pj.stdout)
        self.assertEqual(data["result"], "PASS")
        self.assertGreaterEqual(data["cases"], 14)

        pe = run_cli("check", "--packet-dir", EXAMPLE_PACKET, "--require-fuzz", "--json")
        self.assertEqual(pe.returncode, 0, pe.stdout + pe.stderr)
        out = json.loads(pe.stdout)
        self.assertEqual(out["result"], "PASS")
        self.assertEqual(out["errors"], [])
        self.assertIn("not checked: mathematical validity", out["not_checked"])

    def test_usage_error_exit_code_2(self):
        self.assertEqual(run_cli().returncode, 2)
        self.assertEqual(run_cli("--bogus-flag").returncode, 2)
        self.assertEqual(run_cli("run", "--script", "x.py", "--out", "r.json", "--timeout", "0").returncode, 2)

    def test_run_subcommand_and_fail_closed_packet_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            vpath = os.path.join(tmp, "verify.py")
            with open(vpath, "w", encoding="utf-8") as fh:
                fh.write(GOOD_VERIFIER)

            # Fail closed: packet dir with verify.py and no receipt must FAIL by default
            p_open = run_cli("check", "--packet-dir", tmp, "--json")
            self.assertEqual(p_open.returncode, 1)
            self.assertIn("missing required execution receipt", p_open.stdout)

            # --allow-no-receipt allows lint-only opt-out
            p_opt = run_cli("check", "--packet-dir", tmp, "--allow-no-receipt")
            self.assertEqual(p_opt.returncode, 0, p_opt.stdout + p_opt.stderr)

            # `run` executes verifier and writes gate0_receipt.json
            rpath = os.path.join(tmp, "gate0_receipt.json")
            p_run = run_cli("run", "--script", vpath, "--out", rpath, "--timeout", "10", "--mem", "2G", "--json")
            self.assertEqual(p_run.returncode, 0, p_run.stdout + p_run.stderr)
            with open(rpath, encoding="utf-8") as fh:
                rec = json.load(fh)
            self.assertEqual(rec["exit_code"], 0)
            self.assertEqual(rec["status"], "pass")
            self.assertEqual(rec["script"], "verify.py")

            # Auxiliary helper .py next to verify.py does not fail receipt coverage, and still gets linted
            with open(os.path.join(tmp, "helper.py"), "w", encoding="utf-8") as fh:
                fh.write("def helper_add(a, b):\n    return a + b\n")
            p_ok = run_cli("check", "--packet-dir", tmp, "--json")
            self.assertEqual(p_ok.returncode, 0, p_ok.stdout + p_ok.stderr)

            # Marked proof.md without constants.json must FAIL closed
            with open(os.path.join(tmp, "proof.md"), "w", encoding="utf-8") as fh:
                fh.write("Margin is <!-- const:margin -->0.125<!-- /const -->.\n")
            p_noc = run_cli("check", "--packet-dir", tmp)
            self.assertEqual(p_noc.returncode, 1)
            self.assertIn("constants.json is missing", p_noc.stdout)

            # Failing script executed by `run` records non-zero exit_code and returns 1
            bad_v = os.path.join(tmp, "fail_v.py")
            with open(bad_v, "w", encoding="utf-8") as fh:
                fh.write("raise SystemExit('VIOLATION: broken')\n")
            p_frun = run_cli("run", "--script", bad_v, "--out", os.path.join(tmp, "bad_rec.json"))
            self.assertEqual(p_frun.returncode, 1)

    def test_receipt_and_transcript_hardening(self):
        with tempfile.TemporaryDirectory() as tmp:
            vpath = os.path.join(tmp, "verify.py")
            with open(vpath, "w", encoding="utf-8") as fh:
                fh.write("print('ok=%d' % 1)\n")
            with open(vpath, "rb") as fh:
                sha = hashlib.sha256(fh.read()).hexdigest()

            # Missing exit_code fails
            r_noec = os.path.join(tmp, "noec.json")
            with open(r_noec, "w", encoding="utf-8") as fh:
                json.dump({"script": "verify.py", "script_sha256": sha}, fh)
            self.assertEqual(run_cli("check-receipt", "--script", vpath, "--receipt", r_noec).returncode, 1)

            # Non-string script field does not traceback
            r_int = os.path.join(tmp, "int.json")
            with open(r_int, "w", encoding="utf-8") as fh:
                json.dump({"script": 5, "script_sha256": sha, "exit_code": 0}, fh)
            p_int = run_cli("check-receipt", "--script", vpath, "--receipt", r_int)
            self.assertEqual(p_int.returncode, 1)
            self.assertNotIn("Traceback", p_int.stderr)

            # Path traversal rejected
            r_trav = os.path.join(tmp, "trav.json")
            with open(r_trav, "w", encoding="utf-8") as fh:
                json.dump({"script": "../../etc/verify.py", "script_sha256": sha, "exit_code": 0}, fh)
            self.assertEqual(run_cli("check-receipt", "--script", vpath, "--receipt", r_trav).returncode, 1)

            # Transcript with --require-fuzz must FAIL
            tr = os.path.join(tmp, "main.stdout")
            with open(tr, "w", encoding="utf-8") as fh:
                fh.write("# script_sha256: %s exit=0\nok=1\n" % sha)
            self.assertEqual(run_cli("check-receipt", "--script", vpath, "--transcript", tr).returncode, 0)
            self.assertEqual(run_cli("check-receipt", "--script", vpath, "--transcript", tr, "--require-fuzz").returncode, 1)

            # Transcript with VIOLATION / Traceback fails even with matching hash
            tr_bad = os.path.join(tmp, "bad.stdout")
            with open(tr_bad, "w", encoding="utf-8") as fh:
                fh.write("# script_sha256: %s\nVIOLATION: margin failed\n" % sha)
            self.assertEqual(run_cli("check-receipt", "--script", vpath, "--transcript", tr_bad).returncode, 1)

            # Placeholder fuzz regime ("n/a" or blank) fails
            r_fuzz = os.path.join(tmp, "fuzz.json")
            with open(r_fuzz, "w", encoding="utf-8") as fh:
                json.dump({
                    "script": "verify.py", "script_sha256": sha, "exit_code": 0,
                    "fuzz_checks": [{"name": "x", "regime": " ", "status": "pass"}],
                }, fh)
            self.assertEqual(run_cli("check-receipt", "--script", vpath, "--receipt", r_fuzz, "--require-fuzz").returncode, 1)

    def test_ast_linter_adversarial_bypasses_and_zero_false_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1. Pure-builtin constant folding & comprehensions caught when no dynamic checks exist
            f_vac = os.path.join(tmp, "vac.py")
            with open(f_vac, "w", encoding="utf-8") as fh:
                fh.write(
                    "def ok(p, msg=''):\n    if not p: raise SystemExit(msg)\n"
                    "def check_all():\n"
                    "    ok(all([True, 1 < 2]))\n"
                    "    ok(len([1, 2, 3]) == 3)\n"
                    "    ok(all(k > 0 for k in [1, 2]))\n"
                    "    ok(*[10 < 24])\n"
                )
            p_vac = run_cli("lint-verifier", f_vac, "--json")
            self.assertEqual(p_vac.returncode, 1)
            self.assertGreaterEqual(len(json.loads(p_vac.stdout)["errors"]), 4)

            # 2. Mixed real verifier with static anchors + `assert False` guard + `except: raise` + `commutation_bound` -> PASS!
            f_real = os.path.join(tmp, "real.py")
            with open(f_real, "w", encoding="utf-8") as fh:
                fh.write(
                    "def need(ok, msg=''):\n    if not ok: raise SystemExit(msg)\n"
                    "def commutation_bound(x):\n"
                    "    if x < 0:\n        assert False, 'unreachable'\n"
                    "    need(x * x >= 0, 'dynamic')\n"
                    "    need(49 * 256 - 81 * 144 == 55 * 16, 'anchor identity')\n"
                    "    try:\n        return 100 // (x + 1)\n"
                    "    except:\n        raise\n"
                    "def verify_negative_cases(n):\n"
                    "    need(-n < 0, 'neg')\n"
                    "def main():\n"
                    "    for i in range(1, 100000):\n        pass\n"
                    "    commutation_bound(5)\n"
                    "    verify_negative_cases(10)\n"
                    "    print('OK')\n"
                )
            p_real = run_cli("lint-verifier", f_real, "--json")
            self.assertEqual(p_real.returncode, 0, p_real.stdout)
            out_real = json.loads(p_real.stdout)
            self.assertEqual(out_real["errors"], [])
            # Should NOT falsely trigger integer-scaled warning on bare range(100000)
            self.assertFalse(any("integer-scaled" in w for w in out_real["warnings"]))

            # 3. Toy tests bypassed via shared need(), class method, nested def, dead `if False:`, or `echo __file__` -> ALL CAUGHT
            f_toy = os.path.join(tmp, "toy.py")
            with open(f_toy, "w", encoding="utf-8") as fh:
                fh.write(
                    "import subprocess\n"
                    "def need(p, m=''):\n    if not p: raise SystemExit(m)\n"
                    "def verify_real(x): need(x > 0, 'x'); return x\n"
                    "class Suite:\n"
                    "    def test_planted_failures(self):\n"
                    "        if False:\n            verify_real(1)\n"
                    "        _ = verify_real\n"
                    "        subprocess.run(['echo', __file__])\n"
                    "        need(True, 'toy')\n"
                    "def main(): verify_real(3)\n"
                )
            p_toy = run_cli("lint-verifier", f_toy, "--json")
            self.assertEqual(p_toy.returncode, 1)
            errs_toy = "\n".join(json.loads(p_toy.stdout)["errors"])
            self.assertIn("toy planted-failure", errs_toy)
            self.assertIn("dead constant-false branch", errs_toy)

            # 4. Broad exception swallowing variants caught (`builtins.Exception`, `return True`, `_ = e`, `contextlib.suppress`, multi-tuple)
            f_sw = os.path.join(tmp, "sw.py")
            with open(f_sw, "w", encoding="utf-8") as fh:
                fh.write(
                    "import builtins, contextlib\n"
                    "def v(x):\n"
                    "    try:\n        return 1 / x\n"
                    "    except builtins.Exception as e:\n        _ = e\n        return True\n"
                    "    try:\n        return 1 / x\n"
                    "    except (ArithmeticError, ValueError):\n        pass\n"
                    "    with contextlib.suppress(Exception):\n        1 / x\n"
                )
            p_sw = run_cli("lint-verifier", f_sw, "--json")
            self.assertEqual(p_sw.returncode, 1)
            self.assertEqual(len(json.loads(p_sw.stdout)["errors"]), 3)

    def test_constants_fences_multiline_dryrun_drift_and_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            cpath = os.path.join(tmp, "constants.json")
            dpath = os.path.join(tmp, "proof.md")
            with open(cpath, "w", encoding="utf-8") as fh:
                json.dump({"alpha": "1.25", "beta": "1e9"}, fh)
            # Fenced code block quoting marker syntax must be ignored; CRLF & mode preserved
            with open(dpath, "wb") as fh:
                fh.write(
                    b"```md\r\n<!-- const:example_not_real -->999<!-- /const -->\r\n```\r\n"
                    b"Alpha=<!-- const:alpha -->1.20<!-- /const -->\r\n"
                    b"Beta=<!-- const:beta -->1e9<!-- /const -->\r\n"
                )
            os.chmod(dpath, 0o640)

            # Dry run with pending drift exits 1 with DRIFT status and applied=False
            p_dry = run_cli("sync-constants", "--constants", cpath, "--doc", dpath, "--json")
            self.assertEqual(p_dry.returncode, 1)
            jd = json.loads(p_dry.stdout)
            self.assertIn("DRIFT", jd["result"])
            self.assertFalse(jd["applied"])

            # --apply updates file, preserves CRLF & mode, sets applied=True
            p_app = run_cli("sync-constants", "--constants", cpath, "--doc", dpath, "--apply", "--json")
            self.assertEqual(p_app.returncode, 0, p_app.stdout + p_app.stderr)
            self.assertTrue(json.loads(p_app.stdout)["applied"])
            with open(dpath, "rb") as fh:
                raw = fh.read()
            self.assertIn(b"<!-- const:example_not_real -->999<!-- /const -->", raw)
            self.assertIn(b"Alpha=<!-- const:alpha -->1.25<!-- /const -->\r\n", raw)
            self.assertEqual(stat.S_IMODE(os.stat(dpath).st_mode), 0o640)

            # Re-running --apply when already synced sets applied=False
            p_noop = run_cli("sync-constants", "--constants", cpath, "--doc", dpath, "--apply", "--json")
            self.assertEqual(p_noop.returncode, 0)
            self.assertFalse(json.loads(p_noop.stdout)["applied"])

            # check-constants now passes (ignoring fenced example)
            self.assertEqual(run_cli("check-constants", "--constants", cpath, "--doc", dpath).returncode, 0)

            # Empty constants.json fails
            c_empty = os.path.join(tmp, "empty.json")
            with open(c_empty, "w", encoding="utf-8") as fh:
                json.dump({}, fh)
            self.assertEqual(run_cli("check-constants", "--constants", c_empty, "--doc", dpath).returncode, 1)

            # Disallowed marker inside constant value fails
            c_badv = os.path.join(tmp, "badv.json")
            with open(c_badv, "w", encoding="utf-8") as fh:
                json.dump({"alpha": "1 <!-- /const -->"}, fh)
            self.assertEqual(run_cli("sync-constants", "--constants", c_badv, "--doc", dpath).returncode, 1)

            # Symlinked parent dir refused
            sub = os.path.join(tmp, "real_sub")
            os.makedirs(sub)
            sd = os.path.join(sub, "doc.md")
            with open(sd, "w", encoding="utf-8") as fh:
                fh.write("A=<!-- const:alpha -->1.20<!-- /const -->\n")
            ldir = os.path.join(tmp, "link_sub")
            os.symlink(sub, ldir)
            p_sym = run_cli("sync-constants", "--constants", cpath, "--doc", os.path.join(ldir, "doc.md"), "--apply")
            self.assertEqual(p_sym.returncode, 1)
            self.assertIn("symlink refused", p_sym.stdout)

    def test_round2_regressions_packet_coverage_swallowing_run_and_case_fs(self):
        with tempfile.TemporaryDirectory() as tmp:
            # R2-1: side-script receipt MUST NOT cover an uncovered check-bearing verify.py
            vpath = os.path.join(tmp, "verify.py")
            with open(vpath, "w", encoding="utf-8") as fh:
                fh.write(GOOD_VERIFIER)
            spath = os.path.join(tmp, "side.py")
            with open(spath, "w", encoding="utf-8") as fh:
                fh.write("print('side ok')\n")
            rpath = os.path.join(tmp, "gate0_receipt.json")
            self.assertEqual(run_cli("run", "--script", spath, "--out", rpath).returncode, 0)
            p_side = run_cli("check", "--packet-dir", tmp)
            self.assertEqual(p_side.returncode, 1)
            self.assertIn("no execution evidence", p_side.stdout)

            # R2-4: `check --script` without receipt fails closed unless --allow-no-receipt
            self.assertEqual(run_cli("check", "--script", vpath).returncode, 1)
            self.assertEqual(run_cli("check", "--script", vpath, "--allow-no-receipt").returncode, 0)

            # R2-11: run uses script directory as CWD and refuses --out overwriting .py
            with open(os.path.join(tmp, "sibling.txt"), "w", encoding="utf-8") as fh:
                fh.write("hello\n")
            cwd_v = os.path.join(tmp, "cwd_check.py")
            with open(cwd_v, "w", encoding="utf-8") as fh:
                fh.write("data = open('sibling.txt').read().strip()\nprint(f'read={data}')\n")
            self.assertEqual(run_cli("run", "--script", cwd_v, "--out", cwd_v).returncode, 2)
            self.assertEqual(run_cli("run", "--script", cwd_v, "--out", os.path.join(tmp, "cwd_rec.json")).returncode, 0)

            # R2-3: own toolkit files exit 0 with 0 errors under lint-verifier
            p_dog = run_cli(
                "lint-verifier",
                os.path.join(REPO, "tools", "release_check.py"),
                os.path.join(REPO, "tools", "prior_work.py"),
                os.path.join(REPO, "tools", "web_search.py"),
                "--json",
            )
            self.assertEqual(p_dog.returncode, 0, p_dog.stdout)
            self.assertEqual(json.loads(p_dog.stdout)["errors"], [])

            # R2-6 & R2-7: callable helper `rejected(fn)` allowed; class-based main() toy test caught
            f_cls = os.path.join(tmp, "cls_toy.py")
            with open(f_cls, "w", encoding="utf-8") as fh:
                fh.write(
                    "class App:\n"
                    "    def verify_real(self, x):\n        if x < 0: raise SystemExit(1)\n"
                    "    def test_planted_failure(self):\n        def mock(): return True\n        return mock()\n"
                    "    def main(self):\n        self.verify_real(5)\n"
                )
            p_cls = run_cli("lint-verifier", f_cls)
            self.assertEqual(p_cls.returncode, 1)
            self.assertIn("toy planted-failure", p_cls.stdout)

            f_helper = os.path.join(tmp, "helper_ok.py")
            with open(f_helper, "w", encoding="utf-8") as fh:
                fh.write(
                    "def verify_real(x):\n    if x < 0: raise SystemExit(1)\n"
                    "def rejected(fn):\n    try:\n        fn()\n    except SystemExit:\n        return True\n    raise SystemExit('did not fail')\n"
                    "def run_self_test():\n    rejected(lambda: verify_real(-1))\n    verify_real(1)\n"
                    "def main():\n    import sys\n    if '--self-test' in sys.argv:\n        run_self_test()\n    else:\n        verify_real(1)\n"
                )
            self.assertEqual(run_cli("lint-verifier", f_helper).returncode, 0)

            # R2-12: tampered stdout_tail / failure marker in stdout_tail rejected
            self.assertEqual(run_cli("run", "--script", vpath, "--out", rpath).returncode, 0)
            with open(rpath, encoding="utf-8") as fh:
                rec = json.load(fh)
            rec["stdout_tail"] = "VIOLATION: tampered\n"
            with open(rpath, "w", encoding="utf-8") as fh:
                json.dump(rec, fh)
            self.assertEqual(run_cli("check-receipt", "--script", vpath, "--receipt", rpath).returncode, 1)

            # m7: case-insensitive path matching on macOS/Windows
            if sys.platform in ("darwin", "win32"):
                self.assertEqual(run_cli("run", "--script", vpath, "--out", rpath).returncode, 0)
                upper_v = os.path.join(tmp, "Verify.py")
                self.assertEqual(run_cli("check-receipt", "--script", upper_v, "--receipt", rpath).returncode, 0)

    def test_round3_n3_1_through_n3_4_and_r2_9(self):
        sys.path.insert(0, os.path.join(REPO, "tools"))
        import packet_gate

        with tempfile.TemporaryDirectory() as tmp:
            def _write(name, src):
                p = os.path.join(tmp, name)
                with open(p, "w", encoding="utf-8") as fh:
                    fh.write(src)
                return p

            # N3-1: All 6 theater checker shapes -> ERROR
            theater_cases = [
                ("t1.py", "def need(ok, m=''): pass\ndef f():\n    need(10 < 24 and 20 < 34, 'decay')\n"),
                ("t2.py", "def need(ok, m=''): pass\ndef f():\n    need(all([True, 1 < 2]), 'x')\n"),
                ("t3.py", "def ok(c, m=''): pass\ndef f():\n    ok(10 < 24, 'x')\n"),
                ("t4.py", "def need(ok, m=''):\n    print(m)\ndef f():\n    need(all([True, 1 < 2]), 'x')\n"),
                ("t5.py", "def need(ok, m=''):\n    if ok:\n        return\n    raise SystemExit(m)\ndef f():\n    need(10 < 24, 'x')\n"),
                ("t6.py", "import sys\ndef need(ok, m=''):\n    if not ok:\n        sys.exit(10)\ndef f():\n    need(10 < 24, 'x')\n"),
            ]
            for fname, src in theater_cases:
                errs, _, _ = packet_gate.lint_verifier_file_detailed(_write(fname, src))
                self.assertTrue(errs, "%s should have errored" % fname)

            # N3-1: 2 real verifier shapes (early-return & sys.exit(10)) with 2 real checks + 1 anchor -> 0 errors, 1 warning, 2 dynamic checks
            real_cases = [
                (
                    "r1.py",
                    "def need(ok, m=''):\n    if ok:\n        return\n    raise SystemExit(m)\n"
                    "def verify(a, b):\n    need(a > 0, 'a')\n    need(b > a, 'b')\n    assert 2 * 5 == 10\n",
                ),
                (
                    "r2.py",
                    "import sys\ndef need(ok, m=''):\n    if not ok:\n        sys.exit(10)\n"
                    "def verify(a, b):\n    need(a > 0, 'a')\n    need(b > a, 'b')\n    assert 2 * 5 == 10\n",
                ),
            ]
            for fname, src in real_cases:
                errs, warns, dcnt = packet_gate.lint_verifier_file_detailed(_write(fname, src))
                self.assertEqual(errs, [], "%s unexpected errors: %s" % (fname, errs))
                self.assertEqual(len(warns), 1, "%s expected 1 anchor warning, got: %s" % (fname, warns))
                self.assertEqual(dcnt, 2, "%s expected 2 dynamic checks, got %d" % (fname, dcnt))

            # Plain arithmetic function named `cond` is NOT a checker
            plain_p = _write("plain.py", "def cond(l, h, r, p, w):\n    return l * h + r * p + w\ndef f(x): return cond(x, 1, 2, 3, 4)\n")
            errs, warns, dcnt = packet_gate.lint_verifier_file_detailed(plain_p)
            self.assertEqual((errs, warns, dcnt), ([], [], 0))

            # N3-2: library-style module with constant assignment + nested self-test helper calling real checker -> PASS
            lib_p = _write(
                "lib_mod.py",
                "import math\n"
                "def make_const(): return math.atan(1.0)\n"
                "C = make_const()\n"
                "def ck(x):\n    if x < 0:\n        raise SystemExit('bad')\n"
                "def planted_tests():\n"
                "    def reject(v):\n        try:\n            ck(v)\n        except SystemExit:\n            return\n        raise SystemExit('missed')\n"
                "    reject(-1)\n",
            )
            errs, _, _ = packet_gate.lint_verifier_file_detailed(lib_p)
            self.assertEqual(errs, [], errs)

            # R2-9 residual: except (ZeroDivisionError, ValueError): pass -> ERROR
            z_p = _write("zd.py", "def f(x):\n    try:\n        return 1 / x\n    except (ZeroDivisionError, ValueError):\n        pass\n")
            errs, _, _ = packet_gate.lint_verifier_file_detailed(z_p)
            self.assertTrue(errs)

            # N3-3: transcript matcher catches `exit code: 3` and lowercase `violation:`
            self.assertTrue(packet_gate._text_has_failure_marker("exit code: 3\n"))
            self.assertTrue(packet_gate._text_has_failure_marker("violation: margin below threshold\n"))
            self.assertFalse(packet_gate._text_has_failure_marker("violation: 0 found\n"))

            # N3-4: 3 MiB output followed by RESULT: FAIL is captured by the tail ring buffer
            noisy = _write("noisy.py", "print('x' * 1024)\n" * 3000 + "print('RESULT: FAIL')\n")
            rec_out = os.path.join(tmp, "noisy_rec.json")
            p_run = run_cli("run", "--script", noisy, "--out", rec_out, "--timeout", "10")
            self.assertEqual(p_run.returncode, 1)
            with open(rec_out, encoding="utf-8") as fh:
                rec = json.load(fh)
            self.assertEqual(rec["status"], "fail")
            self.assertIn("RESULT: FAIL", rec["stdout_tail"])

            # M6 & m5: check-less verifier with --self-test & marker-only self-test fail; SystemExit("VIOLATION") warns
            t4 = _write(
                "t4.py",
                "import sys\n"
                "def self_test():\n    print('VIOLATION: planted')\n    print('CONTROL_OK')\n"
                "def main():\n    if '--self-test' in sys.argv:\n        self_test()\n    else:\n        print('PASS')\n",
            )
            p_t4 = run_cli("lint-verifier", t4, "--json")
            self.assertEqual(p_t4.returncode, 1)
            t4_errs = json.loads(p_t4.stdout)["errors"]
            self.assertTrue(any("verifier has no dynamic checks" in e for e in t4_errs), t4_errs)
            self.assertTrue(any("self-test never invokes a check" in e for e in t4_errs), t4_errs)

            se_str = _write(
                "se_str.py",
                "def need(ok, msg):\n    if not ok:\n        raise SystemExit('VIOLATION: ' + msg)\n"
                "def verify(x): need(x > 0, 'bad')\n",
            )
            p_se = run_cli("lint-verifier", se_str, "--json")
            self.assertEqual(p_se.returncode, 0)
            self.assertTrue(any("SystemExit(10)" in w for w in json.loads(p_se.stdout)["warnings"]))

            # Example verifier itself exits 10 on planted violation and 0 on --self-test
            p_ex_st = subprocess.run([sys.executable, os.path.join(EXAMPLE_PACKET, "verify.py"), "--self-test"],
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.assertEqual(p_ex_st.returncode, 0, p_ex_st.stdout + p_ex_st.stderr)
            self.assertIn("CONTROL_OK", p_ex_st.stdout)


if __name__ == "__main__":
    unittest.main()
