"""Offline replay of the web command, cache and watch using a synthetic problem."""
import contextlib
import io
import json
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import prior_work as pw
import web_search

PERSONAL = b"""<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fnotes.example.org%2F&amp;rut=xyz">What's <b>new</b></a>"""
NEW = b'<a class="result__a" href="https://example.org/note">Partial &amp; preliminary</a>'


class WebSearch(unittest.TestCase):
    def test_request(self):
        with patch.object(web_search, "build_opener") as build, patch.object(web_search.time, "sleep"):
            request = build.return_value.open
            response = request.return_value.__enter__.return_value
            response.status = 200
            response.headers.get_content_type.return_value = "text/html"
            response.read.return_value = PERSONAL
            self.assertEqual(web_search.fetch("Euler & x=1"), PERSONAL)
            self.assertEqual(request.call_args.args[0].full_url,
                             "https://html.duckduckgo.com/html/?q=Euler+%26+x%3D1")
            self.assertEqual(request.call_args.kwargs["timeout"], 10)
            response.read.assert_called_once_with(web_search.LIMIT + 1)
            response.status = 202
            with self.assertRaises(ValueError):
                web_search.fetch("Euler")

    def test_parser(self):
        rows = web_search.parse(PERSONAL + PERSONAL + NEW)
        self.assertEqual(rows, [
            {"title": "What's new", "url": "https://notes.example.org/", "date": ""},
            {"title": "Partial & preliminary", "url": "https://example.org/note", "date": ""}])
        self.assertEqual(web_search.parse(b'<div class="no-results">No results</div>'), [])
        for bad in (b"", b"blocked", PERSONAL + b"anomaly.js", NEW[:-4],
                    NEW.replace(b"https://", b"javascript:"), b"x" * (web_search.LIMIT + 1)):
            with self.assertRaises(ValueError):
                web_search.parse(bad)

    def test_search_watch(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.ExitStack() as stack:
            root = Path(directory)
            page = root / "input.html"
            page.write_bytes(PERSONAL)
            target = root / "targets.txt"
            target.write_text("99999 | | | notes.example.org # synthetic note\n")
            cmd = [sys.executable, str(TOOLS / "web_search.py"), "--replay", str(page), "{query}"]
            cfg = dict(pw.CFG, cache_dir=directory, cache_ttl_hours=1, web_search_cmd=cmd)
            stack.enter_context(patch.multiple(pw, CFG=cfg, FIXTURES=None, REFRESH=False))
            stack.enter_context(patch.dict(pw.CATALOGUES, {
                "erdos": lambda q, c: {"web search": pw.erdos_sources(q, c)["web search"]}}))
            query, = pw.parse_targets(target)
            rec = pw.search(query)
            self.assertEqual(rec["sources"], {"web search": "ok"})
            self.assertEqual(rec["rows"][0]["link"], "https://notes.example.org/")
            key = pw._key("WEB", " ".join(cmd[:-1] + ["site:notes.example.org Erdos 99999"]))
            self.assertTrue((root / (key + ".txt")).exists())
            with patch.object(pw.subprocess, "run", side_effect=AssertionError("cache miss")):
                self.assertEqual(pw.search(query)["rows"], rec["rows"])

            def watch(code, expected):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = pw.main(["--watch", str(target), "--report-dir", directory])
                self.assertEqual(rc, code, buf.getvalue())
                self.assertIn(expected, (root / "summary.md").read_text())
                return (root / "99999-latest.md").read_text()

            self.assertIn("notes.example.org", watch(0, "baseline saved"))
            base = (root / "99999.json").read_bytes()
            self.assertEqual(json.loads(base)["rows"], rec["rows"])
            watch(0, "nothing new")
            page.write_bytes(PERSONAL + NEW)
            self.assertIn("Partial & preliminary", watch(3, "1 new or changed"))
            page.write_bytes(b'<form id="challenge-form">')
            self.assertIn("Sources not checked", watch(1, "no sources checked; not checked: web search"))
            self.assertEqual((root / "99999.json").read_bytes(), base)


def run_main(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        with patch.object(web_search.sys, "argv", ["web_search.py", *argv]):
            try:
                web_search.main()
            except SystemExit as exc:
                return exc.code, out.getvalue(), err.getvalue()
    return 0, out.getvalue(), err.getvalue()



class WebSearchErrors(unittest.TestCase):
    """A failure names its class, exits non-zero, prints no result line and never reads as "no results"."""

    def test_failure_classes(self):
        url = "https://html.duckduckgo.com/html/?q=x"
        cases = ((urllib.error.HTTPError(url, 429, "Too Many Requests", {"Retry-After": "30"}, None), "rate_limited", 30.0, True),
                 (urllib.error.HTTPError(url, 503, "Service Unavailable", {}, None), "server_error", 0.0, True),
                 (urllib.error.HTTPError(url, 403, "Forbidden", {}, None), "forbidden", 0.0, False),
                 (urllib.error.HTTPError(url, 302, "Found", {}, None), "redirect", 0.0, False),
                 (urllib.error.URLError(socket.timeout("slow")), "timeout", 0.0, True),
                 (urllib.error.URLError(OSError("refused")), "connection", 0.0, True))
        with patch.object(web_search, "build_opener") as build, patch.object(web_search.time, "sleep"):
            for exc, kind, wait, transient in cases:
                build.return_value.open.side_effect = exc
                with self.assertRaises(web_search.Failure) as raised:
                    web_search.fetch("x")
                self.assertEqual((raised.exception.kind, raised.exception.retry_after, raised.exception.transient),
                                 (kind, wait, transient))
            build.return_value.open.side_effect = None
            response = build.return_value.open.return_value.__enter__.return_value
            response.status, response.headers.get_content_type.return_value = 202, "text/html"
            with self.assertRaises(web_search.Failure) as raised:
                web_search.fetch("x")
            self.assertEqual((raised.exception.kind, raised.exception.transient), ("unexpected_response", False))
            self.assertEqual(web_search.time.sleep.call_count, 7)  # one pause per attempt, nothing else

    def test_exit_codes_and_no_result_lines_on_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            page = Path(directory) / "page.html"
            for content, code, text in ((b'<form id="challenge-form">', 1, "challenge: search challenge"),
                                        (b"blocked", 1, "unexpected_response:"), (b"", 1, "unexpected_response:"),
                                        (b'<div class="no-results">No results</div>', 0, ""),
                                        (PERSONAL + b"anomaly.js", 1, "challenge: search challenge")):
                page.write_bytes(content)
                rc, out, err = run_main("--replay", str(page), "Euler")
                self.assertEqual((rc, out), (code, ""), err)
                self.assertEqual("web search failed: " + text in err, bool(code), err)
            rc, out, err = run_main("--replay", str(Path(directory) / "missing.html"), "Euler")
            self.assertEqual((rc, out), (1, ""))
            self.assertIn("web search failed: io:", err)
        with patch.object(web_search, "fetch", side_effect=web_search.Failure("rate_limited", "HTTP 429", 30)):
            rc, out, err = run_main("Euler")
        self.assertEqual((rc, out), (3, ""))
        self.assertEqual(err.strip(), "web search failed: rate_limited: HTTP 429 (retry after 30 s)")
        with patch.object(web_search, "fetch", side_effect=KeyError("bug")):
            rc, out, err = run_main("Euler")
        self.assertEqual((rc, out), (1, ""))
        self.assertIn("invalid_response: KeyError", err)


if __name__ == "__main__":
    unittest.main()
