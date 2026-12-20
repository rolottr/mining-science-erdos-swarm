#!/usr/bin/env python3
"""Opt-in prior_work.web_search_cmd. Read a single DuckDuckGo HTML results page.

On failure nothing is printed on stdout, one line `web search failed: CLASS: detail` goes to stderr, and the exit
code is 3 for a failure that may clear by itself (rate_limited, server_error, timeout, connection) or 1 for any
other. A challenge is never answered or bypassed. A failure is never reported as "no results"."""
import argparse
from html.parser import HTMLParser
import json
import socket
import sys
import time
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import urllib.error


LIMIT = 1024 * 1024
TRANSIENT = ("rate_limited", "server_error", "timeout", "connection")


class Failure(ValueError):
    """A failure with an error class; retry_after is what the server asked for, in seconds."""

    def __init__(self, kind, detail, retry_after=0.0):
        super().__init__("%s: %s%s" % (kind, detail, " (retry after %g s)" % retry_after if retry_after else ""))
        self.kind, self.retry_after = kind, retry_after

    @property
    def transient(self):
        return self.kind in TRANSIENT


def retry_after(value):
    """Seconds a Retry-After header asks for (a delay or an HTTP date), at most one day; 0 when absent or unreadable."""
    try:
        if value and str(value).strip().isdigit():
            return min(float(value), 86400)
        if value:
            import datetime as dt
            import email.utils
            at = email.utils.parsedate_to_datetime(str(value))
            if at.tzinfo is None:
                at = at.replace(tzinfo=dt.timezone.utc)
            return min(max((at - dt.datetime.now(dt.timezone.utc)).total_seconds(), 0.0), 86400)
    except (TypeError, ValueError, IndexError):
        pass
    return 0.0


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def result_url(href):
    parsed = urlsplit(href)
    if parsed.hostname in ("duckduckgo.com", "html.duckduckgo.com", None) and parsed.path == "/l/":
        href = parse_qs(parsed.query).get("uddg", [""])[0]
        parsed = urlsplit(href)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None
            or any(c.isspace() or ord(c) < 32 for c in href) or len(href) > 4096):
        raise ValueError("invalid result link")
    return href


class Results(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = {}
        self.href = None
        self.empty = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        if "no-results" in classes:
            self.empty = True
        if tag == "a" and "result__a" in classes:
            if self.href is not None:
                raise ValueError("unfinished result")
            self.href = result_url(attrs.get("href") or "")
            self.parts = []

    def handle_data(self, data):
        if self.href is not None:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.href is not None:
            title = " ".join("".join(self.parts).split())
            if not title:
                raise ValueError("missing result title")
            self.rows.setdefault(self.href, {"title": title[:300], "url": self.href, "date": ""})
            self.href = None


def parse(raw):
    if len(raw) > LIMIT:
        raise Failure("too_large", "response too large")
    page = raw.decode("utf-8")
    if "anomaly.js" in page or "challenge-form" in page:
        raise Failure("challenge", "search challenge")
    parser = Results()
    try:
        parser.feed(page)
        parser.close()
    except ValueError as exc:
        raise Failure("unexpected_response", "invalid result: %s" % exc)
    if parser.href is not None or bool(parser.rows) == parser.empty:
        raise Failure("unexpected_response", "unrecognized or incomplete search response")
    return list(parser.rows.values())[:20]


def fetch(query):
    if not query.strip() or len(query) > 300:
        raise Failure("bad_query", "expected 1 to 300 query characters")
    url = "https://html.duckduckgo.com/html/?" + urlencode({"q": query})
    time.sleep(1)
    try:
        with build_opener(NoRedirect).open(Request(url, headers={"User-Agent": "PriorWork/1.0"}), timeout=10) as response:
            if response.status != 200 or response.headers.get_content_type() != "text/html":
                raise Failure("unexpected_response", "HTTP %s, content type %s" % (
                    response.status, response.headers.get_content_type()))
            return response.read(LIMIT + 1)
    except urllib.error.HTTPError as exc:
        wait = retry_after(exc.headers.get("Retry-After") if exc.headers else None)
        if exc.code == 429:
            raise Failure("rate_limited", "HTTP 429", wait)
        if exc.code >= 500:
            raise Failure("server_error", "HTTP %d" % exc.code, wait)
        raise Failure("forbidden" if exc.code == 403 else "redirect" if 300 <= exc.code < 400 else "http_error", "HTTP %d" % exc.code)
    except (TimeoutError, socket.timeout):
        raise Failure("timeout", "no answer within 10 s")
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, (TimeoutError, socket.timeout)):
            raise Failure("timeout", "no answer within 10 s")
        raise Failure("connection", "could not reach the search host (%s)" % str(exc.reason)[:80])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("query")
    ap.add_argument("--replay", help="read saved HTML instead of using the network")
    args = ap.parse_args()
    try:
        if args.replay:
            with open(args.replay, "rb") as f:
                raw = f.read(LIMIT + 1)
        else:
            raw = fetch(args.query)
        rows = parse(raw)
    except Failure as exc:
        sys.stderr.write("web search failed: %s\n" % str(exc)[:200])
        sys.exit(3 if exc.transient else 1)
    except OSError as exc:
        sys.stderr.write("web search failed: io: %s\n" % str(exc)[:160])
        sys.exit(1)
    except Exception as exc:  # noqa: BLE001 - anything else is a failure with a class, never an empty result
        sys.stderr.write("web search failed: invalid_response: %s: %s\n" % (type(exc).__name__, str(exc)[:140]))
        sys.exit(1)
    for row in rows:
        print(json.dumps(row))


if __name__ == "__main__":
    main()
