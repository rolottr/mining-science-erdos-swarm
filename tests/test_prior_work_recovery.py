"""Synthetic and offline: one bounded retry with Retry-After, the per-source UTC-day cache, what never uses it,
and the error class of a failed web hook. No test here opens a socket."""
import contextlib
import io
import json
import os
import shutil
import socket
import sys
import tempfile
import unittest
import urllib.error
from unittest.mock import call, patch

TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")
sys.path.insert(0, TOOLS)
import prior_work as pw  # noqa: E402

QUERY = {"catalogue": "erdos", "problem": 99999}


def http_error(code, retry_after=None):
    return urllib.error.HTTPError("https://export.arxiv.org/api/query", code, "Too Many Requests",
                                  {"Retry-After": retry_after} if retry_after else {}, None)


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.addCleanup(shutil.rmtree, self.d, True)
        cfg = dict(pw.CFG, cache_dir=self.d, cache_ttl_hours=12, retry_pause_seconds=5, retry_budget_seconds=60,
                   statement_repos=[], extra_github_repos=[], extra_pr_repos=[], audit_dirs={}, web_search_cmd=None)
        stack.enter_context(patch.multiple(pw, CFG=cfg, FIXTURES=None, REFRESH=False))
        self.sleeps = stack.enter_context(patch.object(pw, "_sleep"))
        self.catalogue, self.seen = {}, []
        stack.enter_context(patch.dict(pw.CATALOGUES, {"erdos": lambda q, c: dict(self.catalogue)}))

    def source(self, name, *answers):
        """A source whose successive answers are these (raised when exceptions, returned otherwise; the last repeats)."""
        n = [0]

        def run():
            answer = answers[min(n[0], len(answers) - 1)]
            n[0] += 1
            self.seen.append(name)
            if isinstance(answer, Exception):
                raise answer
            return answer
        run.count = lambda: n[0]
        self.catalogue[name] = (lambda: pw._with_retry("GET", name, run)) if isinstance(self, Retry) else run
        return run

    def search(self, q=None):
        return pw.search(q or QUERY)

    @staticmethod
    def hits(rec, name):
        return [r["hit"] for r in rec["rows"] if r["source"] == name]

    def day_files(self):
        p = os.path.join(self.d, "sources")
        return sorted(os.listdir(p)) if os.path.isdir(p) else []


class Retry(Base):
    def test_transient_failure_is_retried_once_after_retry_after(self):
        s = self.source("arxiv", http_error(429, "7"), [("paper", "2000-01-01", "https://arxiv.org/abs/1")])
        rec = self.search()
        self.assertEqual((rec["sources"], s.count()), ({"arxiv": "ok"}, 2))
        self.assertEqual(self.sleeps.call_args_list, [call(7.0)])
        self.assertEqual(self.hits(rec, "arxiv"), ["paper"])

    def test_default_pause_when_the_source_names_none(self):
        self.source("arxiv", http_error(503), [("paper", "", "u")])
        self.assertEqual(self.search()["sources"], {"arxiv": "ok"})
        self.assertEqual(self.sleeps.call_args_list, [call(5.0)])

    def test_second_failure_is_one_error_row_with_both_classes(self):
        s = self.source("arxiv", http_error(429, "2"), http_error(503))
        rec = self.search()
        self.assertEqual((rec["sources"], s.count()), ({"arxiv": "error"}, 2))  # exactly one retry
        hit, = self.hits(rec, "arxiv")
        self.assertTrue(hit.startswith("ERROR: HTTP 429"), hit)
        self.assertIn("retried once after 2s: HTTP 503", hit)

    def test_safe_hold_when_retry_after_exceeds_the_budget(self):
        s = self.source("arxiv", http_error(429, "300"))
        rec = self.search()
        self.assertEqual((s.count(), self.sleeps.call_args_list), (1, []))
        hit, = self.hits(rec, "arxiv")
        self.assertIn("held, not retried", hit)
        self.assertIn("300", hit)

    def test_final_failures_are_not_retried(self):
        for e in (http_error(404), http_error(403), RuntimeError("no fixture for GET x (abc)"), ValueError("unexpected response")):
            self.source("arxiv", e)
            self.assertEqual(self.search()["sources"], {"arxiv": "error"})
        self.assertEqual(self.sleeps.call_args_list, [])
        self.assertEqual(len(self.seen), 4)

    def test_one_budget_bounds_every_pause_of_a_search(self):
        self.source("a", http_error(429, "40"), [("x", "", "")])
        self.source("b", http_error(429, "40"), [("y", "", "")])
        rec = self.search()
        self.assertEqual([c.args[0] for c in self.sleeps.call_args_list], [40.0])
        held, = [s for s, v in rec["sources"].items() if v == "error"]
        self.assertIn("held, not retried", self.hits(rec, held)[0])

    def test_budget_zero_disables_retries(self):
        self.source("arxiv", http_error(503))
        with patch.dict(pw.CFG, retry_budget_seconds=0):
            self.assertEqual(self.search()["sources"], {"arxiv": "error"})
        self.assertEqual((self.sleeps.call_args_list, len(self.seen)), ([], 1))

    def test_classes(self):
        self.assertEqual(pw.transient(socket.timeout("timed out")), ("timeout", 0.0))
        self.assertEqual(pw.transient(urllib.error.URLError(socket.timeout("t"))), ("timeout", 0.0))
        self.assertEqual(pw.transient(RuntimeError("gh: rate limit exceeded. Try again in 3 minutes. (HTTP 403)")), ("GitHub HTTP 403", 180.0))
        self.assertIsNone(pw.transient(RuntimeError("gh: Bad credentials (HTTP 401)")))
        self.assertEqual((pw.transient(http_error(429, "120")), pw.retry_after("120")), (("HTTP 429 (Too Many Requests)", 120.0), 120.0))


class DayCache(Base):
    def test_success_is_reused_the_same_day_for_the_same_scope_only(self):
        s = self.source("arxiv", [("paper", "", "u")])
        first = self.search()
        self.assertEqual(len(self.day_files()), 1)
        second = self.search()
        self.assertEqual((s.count(), second["rows"], second["sources"]), (1, first["rows"], {"arxiv": "ok"}))
        self.assertEqual(second["reused"], {"arxiv": first["checked_at"]})
        self.search(dict(QUERY, title="other scope"))
        self.assertEqual(s.count(), 2)

    def test_date_rollover_asks_again(self):
        s = self.source("arxiv", [("paper", "", "u")])
        with patch.object(pw, "_utc_day", lambda: "2000-01-01"):
            self.search()
        with patch.object(pw, "_utc_day", lambda: "2000-01-02"):
            self.assertEqual(self.search()["reused"], {})
        self.assertEqual((s.count(), len(self.day_files())), (2, 2))

    def test_failures_are_never_stored_or_served(self):
        s = self.source("arxiv", [("ERROR: code search q: HTTP 503", "", "")], [("paper", "", "u")])
        self.assertEqual(self.search()["sources"], {"arxiv": "error"})
        self.assertEqual(self.day_files(), [])  # an ERROR row is not a success
        self.assertEqual(self.search()["sources"], {"arxiv": "ok"})  # the next run recovers
        self.assertEqual(s.count(), 2)
        p = pw._day_file("arxiv", QUERY, pw.CFG)
        with open(p, "w") as f:
            json.dump({"source": "arxiv", "checked_at": "x", "rows": [["ERROR: planted", "", ""]]}, f)
        self.assertIsNone(pw._day_get("arxiv", QUERY, pw.CFG))  # a planted failure is not trusted
        with open(p, "w") as f:
            f.write('{"rows": [["pa')
        self.assertIsNone(pw._day_get("arxiv", QUERY, pw.CFG))  # nor a partial file

    def test_a_recovered_run_reuses_what_had_succeeded(self):
        self.source("a", [("x", "", "")])
        self.source("b", http_error(429, "300"), [("y", "", "")])
        self.assertEqual(self.search()["sources"], {"a": "ok", "b": "error"})
        rec = self.search()
        self.assertEqual((rec["sources"], sorted(rec["reused"])), ({"a": "ok", "b": "ok"}, ["a"]))

    def test_cache_writes_are_atomic_and_private(self):
        p = os.path.join(self.d, "c", "k.txt")
        os.makedirs(os.path.dirname(p))
        pw._atomic(p, "a" * 1000)
        with open(p) as f:
            self.assertEqual(f.read(), "a" * 1000)
        self.assertEqual((os.listdir(os.path.dirname(p)), os.stat(p).st_mode & 0o077), (["k.txt"], 0))
        with patch.object(pw.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                pw._atomic(p, "b")
        self.assertEqual(os.listdir(os.path.dirname(p)), ["k.txt"])  # no temporary file left, the old file intact


class Protected(Base):
    def test_forced_refresh_watch_and_saved_search_never_reuse(self):
        s = self.source("arxiv", [("paper", "", "u")])
        self.search()
        with patch.object(pw, "REFRESH", True):
            self.assertEqual(self.search()["reused"], {})
        target, saved = os.path.join(self.d, "t.txt"), os.path.join(self.d, "s.json")
        with open(target, "w") as f:
            f.write("99999 | | |\n")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(pw.main(["--watch", target, "--report-dir", self.d]), 0)
            self.assertEqual(pw.main(["99999", "--save", saved]), 0)
        self.assertEqual(s.count(), 4)
        with open(saved) as f:
            self.assertEqual(json.load(f)["reused"], {})

    def test_fixture_replay_uses_no_cache_and_is_never_retried(self):
        fx = os.path.join(self.d, "fx")
        os.makedirs(fx)
        self.catalogue["problem page"] = lambda: pw.src_site(99999)
        with patch.object(pw, "FIXTURES", fx):
            rec = self.search()
            self.assertTrue(self.hits(rec, "problem page")[0].startswith("ERROR: no fixture"), rec["rows"])
            with open(os.path.join(fx, pw._key("GET", "https://www.erdosproblems.com/99999") + ".txt"), "w") as f:
                f.write("<html><body>OPEN</body></html>")
            self.assertEqual(self.search()["sources"], {"problem page": "ok"})
        self.assertEqual((self.sleeps.call_args_list, os.listdir(self.d)), ([], ["fx"]))  # nothing cached anywhere


class WebHook(Base):
    def hook(self, body):
        return [sys.executable, "-c", body, "{query}"]

    def test_error_class_reaches_the_row_and_is_retried_once(self):
        self.catalogue["web search"] = lambda: pw.src_web(99999, None, self.hook(
            "import sys; sys.stderr.write('web search failed: rate_limited: HTTP 429 SECRET_ARG (retry after 2 s)\\n'); sys.exit(3)"))
        rec = self.search()
        hit, = self.hits(rec, "web search")
        self.assertIn("rate_limited (ref=", hit)
        self.assertIn("retried once after 2s: web search command failed (exit 3): rate_limited", hit)
        self.assertNotIn("SECRET_ARG", json.dumps(rec))
        self.assertEqual(self.sleeps.call_args_list, [call(2.0)])

    def test_a_challenge_is_final_and_stderr_and_args_never_leak(self):
        cmd = self.hook("import sys; sys.stderr.write('web search failed: challenge: search challenge RAW_ERR_SECRET\\n'); sys.exit(1)")
        cmd.insert(3, "SECRET-TOKEN-123")
        self.catalogue["web search"] = lambda: pw.src_web(99999, None, cmd)
        with patch.object(pw.subprocess, "run", wraps=pw.subprocess.run) as run:
            rec = self.search()
        hit, = self.hits(rec, "web search")
        self.assertIn("challenge (ref=", hit)
        self.assertNotIn("SECRET-TOKEN-123", json.dumps(rec))
        self.assertNotIn("RAW_ERR_SECRET", json.dumps(rec))
        self.assertEqual((run.call_count, self.sleeps.call_args_list), (1, []))

    def test_unrecognized_stderr_never_leaks_to_report(self):
        cmd = self.hook("import sys; sys.stderr.write('bad command args: PRIVATE_FIXTURE\\n'); sys.exit(1)")
        self.catalogue["web search"] = lambda: pw.src_web(99999, None, cmd)
        rec = self.search()
        hit, = self.hits(rec, "web search")
        self.assertIn("unknown_error (ref=", hit)
        self.assertNotIn("PRIVATE_FIXTURE", json.dumps(rec))

    def test_a_failed_hook_is_not_no_results_and_a_recovered_one_is_kept_for_the_day(self):
        body = "import json,sys; print(json.dumps({'title': 'hit', 'url': 'https://e.org'}))"
        self.catalogue["web search"] = lambda: pw.src_web(99999, None, self.hook(body))
        first = self.search()
        self.assertEqual(self.hits(first, "web search"), ["hit"])
        with patch.object(pw.subprocess, "run", side_effect=AssertionError("asked again")):
            self.assertEqual(self.search()["rows"], first["rows"])


if __name__ == "__main__":
    unittest.main()
