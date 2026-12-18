#!/usr/bin/env python3
"""Scan the repository for secrets and personal data before a commit or a push.

  sanitize_scan.py [PATH ...]              scan files (default: every file git tracks or would add)
  sanitize_scan.py --git-history           also scan every commit message and every blob in history
  sanitize_scan.py --require-extra         fail if no personal deny-list is found (use in your own hooks)
  sanitize_scan.py --extra FILE            personal deny-list (default $SANITIZE_EXTRA or .sanitize-extra.txt)

Two kinds of pattern:
  * committed generic shapes (below): email addresses, absolute home paths, IP literals, orchestrator ids,
    UUIDs, key and token formats, ssh targets, and orchestrator state paths;
  * a personal deny-list that is never committed: one literal string per line (your email local parts,
    employer domain, host names, real name if you publish under a handle). Lines starting with # are
    comments. Matching is case-insensitive.

Literal names below are written with a bracket (`b[o]x`) so the pattern text never matches itself.
A line can opt out of one finding with the marker `sanitize: allow` (use it for documented placeholders).
Exit 0 clean, 1 findings, 2 usage error (for example --require-extra without a deny-list).
"""
import argparse, os, re, subprocess, sys

ALLOWED_EMAILS = {"85008132+rolottr@users.noreply.github.com", "noreply@github.com"}
ALLOWED_SNIPPETS = {"<your email>", "user@host", "you@example.org"}

PATTERNS = [
    ("email address", r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"),
    ("home path", r"/(?:Users|home)/[A-Za-z0-9._-]+(?:/|\b)"),
    ("windows home path", r"[A-Za-z]:\\Users\\[A-Za-z0-9._-]+"),
    ("IPv4 literal", r"\b(?:25[0-5]|2[0-4]\d|1?\d?\d)(?:\.(?:25[0-5]|2[0-4]\d|1?\d?\d)){3}\b"),
    ("orchestrator id", r"\b(?:ctx|msg|task|disp)_[0-9a-f]{10,}\b"),
    ("orchestrator session", r"orca_sessio[n]_id:"),
    ("UUID", r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"),
    ("AWS key", r"\bAKIA[0-9A-Z]{16}\b"),
    ("GitHub token", r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b|\bgithub_pat_[A-Za-z0-9_]{30,}"),
    ("API key", r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}"),
    ("Slack token", r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    ("private key", r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    ("bearer token", r"\b[Bb]earer\s+[A-Za-z0-9._~+/-]{24,}"),
    # user at host, but not GitHub Action refs (owner/action at v4) or other path-at-version forms
    ("ssh target", r"(?<![\w/.@-])[a-z_][a-z0-9_-]*@(?!v?\d)[a-z][a-z0-9-]*(?![\w.@-])"),
    ("orchestrator path", r"Application Support/orc[a]|\.orca/bot[s]"),
]
COMPILED = [(n, re.compile(p)) for n, p in PATTERNS]
SKIP_DIRS = {".git", ".lake", "__pycache__", "lake-packages", "runs", ".jobs"}
BINARY = re.compile(rb"\x00")


def load_extra(path):
    if not path or not os.path.isfile(path):
        return None
    out = []
    for line in open(path, encoding="utf-8"):
        s = line.strip()
        if s and not s.startswith("#"):
            out.append(s.lower())
    return out


def findings(text, where, extra):
    res = []
    for i, line in enumerate(text.splitlines(), 1):
        if "sanitize: allow" in line:
            continue
        for name, rx in COMPILED:
            for m in rx.finditer(line):
                hit = m.group(0)
                if name == "email address" and (hit in ALLOWED_EMAILS or hit.lower().endswith("@example.org")):
                    continue
                if hit in ALLOWED_SNIPPETS:
                    continue
                res.append("%s:%d: %s: %s" % (where, i, name, hit[:60]))
        low = line.lower()
        for s in extra or []:
            if s in low:
                res.append("%s:%d: personal deny-list entry (%d chars)" % (where, i, len(s)))
    return res


def tracked_files(root):
    try:
        out = subprocess.run(["git", "-C", root, "ls-files", "-co", "--exclude-standard"], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True, check=True).stdout.split("\n")
        return [os.path.join(root, f) for f in out if f]
    except (OSError, subprocess.CalledProcessError):
        files = []
        for dp, dn, fn in os.walk(root):
            dn[:] = [d for d in dn if d not in SKIP_DIRS]
            files += [os.path.join(dp, f) for f in fn]
        return files


def scan_paths(paths, extra, root):
    res = []
    for p in paths:
        if os.path.isdir(p):
            res += scan_paths(tracked_files(p), extra, root)
            continue
        if not os.path.isfile(p) or os.path.basename(p) == ".sanitize-extra.txt":
            continue
        try:
            data = open(p, "rb").read()
        except OSError:
            continue
        if BINARY.search(data[:8000]):
            continue
        res += findings(data.decode("utf-8", "replace"), os.path.relpath(p, root), extra)
    return res


def scan_history(root, extra):
    res = []
    log = subprocess.run(["git", "-C", root, "log", "--all", "--format=%H%n%an <%ae>%n%cn <%ce>%n%B%n=====END"],
                         stdout=subprocess.PIPE, text=True).stdout
    res += [r.replace("<history>", "commit messages", 1) for r in findings(log, "<history>", extra)]
    blobs = subprocess.run(["git", "-C", root, "rev-list", "--all", "--objects"], stdout=subprocess.PIPE, text=True).stdout
    seen = set()
    for line in blobs.splitlines():
        parts = line.split(" ", 1)
        if len(parts) < 2 or parts[0] in seen:
            continue
        seen.add(parts[0])
        kind = subprocess.run(["git", "-C", root, "cat-file", "-t", parts[0]], stdout=subprocess.PIPE, text=True).stdout.strip()
        if kind != "blob" or parts[1].endswith(".sanitize-extra.txt"):
            continue
        data = subprocess.run(["git", "-C", root, "cat-file", "-p", parts[0]], stdout=subprocess.PIPE).stdout
        if BINARY.search(data[:8000]):
            continue
        res += findings(data.decode("utf-8", "replace"), "history:%s@%s" % (parts[1], parts[0][:8]), extra)
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="*")
    ap.add_argument("--extra", default=os.environ.get("SANITIZE_EXTRA", ".sanitize-extra.txt"))
    ap.add_argument("--require-extra", action="store_true")
    ap.add_argument("--git-history", action="store_true")
    ap.add_argument("--root", default=".")
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    extra_path = a.extra if os.path.isabs(a.extra) else os.path.join(root, a.extra)
    extra = load_extra(extra_path)
    if a.require_extra and extra is None:
        print("sanitize_scan: --require-extra given but no deny-list at %s (set SANITIZE_EXTRA)" % a.extra)
        return 2
    res = scan_paths([os.path.abspath(p) for p in a.paths] or [root], extra, root)
    if a.git_history:
        res += scan_history(root, extra)
    res = sorted(set(res))
    for r in res:
        print(r)
    print("sanitize_scan: %d finding(s); personal deny-list %s; history %s"
          % (len(res), "%d entries" % len(extra) if extra is not None else "not used", "scanned" if a.git_history else "not scanned"))
    return 1 if res else 0


if __name__ == "__main__":
    sys.exit(main())
