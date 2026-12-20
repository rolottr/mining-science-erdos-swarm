#!/usr/bin/env python3
"""Scan the repository for secrets and personal data before a commit or a push.

  sanitize_scan.py [PATH ...]              scan workspace files (default: git tracked/untracked files)
  sanitize_scan.py --staged                scan staged Git index blobs and filenames
  sanitize_scan.py --git-history           also scan every commit message, author, and blob in Git history
  sanitize_scan.py --require-extra         fail if personal deny-list is missing or has 0 entries
  sanitize_scan.py --extra FILE            personal deny-list (default $SANITIZE_EXTRA or .sanitize-extra.txt)

Two kinds of pattern:
  * committed generic shapes (below): email addresses, absolute home paths, IP literals, orchestrator ids,
    internal item/event references, private host labels, UUIDs, key/token formats, ssh targets, and
    orchestrator state paths;
  * a personal deny-list that is never committed: one literal string per line (your email local parts,
    employer domain, host names, real name if you publish under a handle). Lines starting with # are
    comments. Matching is case-insensitive.

Literal names below use character classes (`b[o]x`) so the pattern text never matches itself.
A line may opt out of ONE reviewed non-secret placeholder by naming the exact literal:
`sanitize: allow(EXACT_MATCH)`. Bare `sanitize: allow` is ignored, secrets and personal deny-list hits
cannot be suppressed, and unrelated matches on the same line are still reported.
Secret values are redacted in diagnostics.
Exit 0 clean, 1 findings, 2 usage or Git failure.
"""
import argparse, os, re, subprocess, sys

ALLOWED_EMAILS = {"85008132+rolottr@users.noreply.github.com", "noreply@github.com"}
ALLOWED_SNIPPETS = {"<your email>", "user@host", "you@example.org"}
SECRET_KINDS = frozenset({"AWS key", "GitHub token", "API key", "Slack token", "private key", "bearer token"})
ALLOW_EXACT_RE = re.compile(r"sanitize:\s*allow\(([^()\r\n]+)\)")

PATTERNS = [
    ("email address", r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"),
    ("home path", r"/(?:Users|home)/[A-Za-z0-9._-]+(?:/|\b)"),
    ("windows home path", r"[A-Za-z]:\\Users\\[A-Za-z0-9._-]+"),
    ("IPv4 literal", r"\b(?:25[0-5]|2[0-4]\d|1?\d?\d)(?:\.(?:25[0-5]|2[0-4]\d|1?\d?\d)){3}\b"),
    ("orchestrator id", r"\b(?:ctx|msg|task|disp)_[0-9a-f]{10,}\b"),
    ("orchestrator session", r"orca_sessio[n]_id:"),
    ("internal item ref", r"\b(?:i[t]em\s+\d{3,}|e\d{5,})\b"),
    ("private host", r"\b(?:b[o]tfarm|Mac\s+(?:[S]tudio|[m]ini))\b"),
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
COMPILED = [(n, re.compile(p, re.I if n in ("internal item ref", "private host") else 0)) for n, p in PATTERNS]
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


def _display_hit(name, hit):
    if name in SECRET_KINDS:
        return "[redacted, %d chars]" % len(hit)
    return hit[:60]


def findings(text, where, extra):
    res = []
    for i, line in enumerate(text.splitlines(), 1):
        allowed_exact = {m.group(1).strip() for m in ALLOW_EXACT_RE.finditer(line)}
        # Strip allow(...) annotations when matching so the annotation itself does not double-match.
        scan_line = ALLOW_EXACT_RE.sub("", line)
        for name, rx in COMPILED:
            for m in rx.finditer(scan_line):
                hit = m.group(0)
                if name == "email address" and (hit in ALLOWED_EMAILS or hit.lower().endswith("@example.org")):
                    continue
                if hit in ALLOWED_SNIPPETS:
                    continue
                if name not in SECRET_KINDS and hit in allowed_exact:
                    continue
                res.append("%s:%d: %s: %s" % (where, i, name, _display_hit(name, hit)))
        low = line.lower()
        for s in extra or []:
            if s in low:
                res.append("%s:%d: personal deny-list entry (%d chars)" % (where, i, len(s)))
    return res


def _git(root, args, text=True):
    p = subprocess.run(["git", "-C", root] + args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=text)
    if p.returncode != 0:
        err = p.stderr.decode("utf-8", "replace") if isinstance(p.stderr, bytes) else p.stderr
        raise RuntimeError("git %s failed: %s" % (" ".join(args), err.strip()))
    return p.stdout


def tracked_files(root):
    try:
        raw = _git(root, ["ls-files", "-z", "-co", "--exclude-standard"], text=False)
        return [os.path.join(root, p.decode("utf-8", "surrogateescape")) for p in raw.split(b"\x00") if p]
    except (OSError, RuntimeError):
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
        rel = os.path.relpath(p, root)
        res += findings(rel, "filename:" + rel, extra)
        try:
            data = open(p, "rb").read()
        except OSError as exc:
            raise RuntimeError("cannot read %s: %s" % (p, exc)) from exc
        if BINARY.search(data[:8000]):
            continue
        res += findings(data.decode("utf-8", "replace"), rel, extra)
    return res


def scan_staged(root, extra):
    """Scan staged Git index blobs and filenames (never tricked by working-tree edits after git add)."""
    raw = _git(root, ["diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"], text=False)
    res = []
    for item in raw.split(b"\x00"):
        if not item:
            continue
        rel = item.decode("utf-8", "surrogateescape")
        if os.path.basename(rel) == ".sanitize-extra.txt":
            res.append("staged:%s:1: personal deny-list file staged for commit" % rel)
            continue
        res += findings(rel, "staged-filename:" + rel, extra)
        data = _git(root, ["show", ":" + rel], text=False)
        if BINARY.search(data[:8000]):
            continue
        res += findings(data.decode("utf-8", "replace"), "staged:" + rel, extra)
    return res


def scan_history(root, extra):
    res = []
    log = _git(root, ["log", "--all", "--format=%H%n%an <%ae>%n%cn <%ce>%n%B%n=====END"], text=True)
    res += [r.replace("<history>", "commit messages", 1) for r in findings(log, "<history>", extra)]
    blobs = _git(root, ["rev-list", "--all", "--objects"], text=True)
    objs, seen = [], set()
    for line in blobs.splitlines():
        parts = line.split(" ", 1)
        if len(parts) < 2 or parts[0] in seen:
            continue
        seen.add(parts[0])
        objs.append((parts[0], parts[1]))
    if not objs:
        return res
    p = subprocess.run(
        ["git", "-C", root, "cat-file", "--batch"],
        input=("\n".join(oid for oid, _ in objs) + "\n").encode("ascii"),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if p.returncode != 0:
        raise RuntimeError("git cat-file --batch failed: %s" % p.stderr.decode("utf-8", "replace").strip())
    buf, pos = p.stdout, 0
    for oid, obj_path in objs:
        nl = buf.find(b"\n", pos)
        if nl == -1:
            raise RuntimeError("truncated git cat-file --batch output")
        hdr = buf[pos:nl].decode("utf-8", "replace").split()
        pos = nl + 1
        if len(hdr) < 3 or hdr[1] == "missing":
            raise RuntimeError("unexpected git object header for %s: %r" % (oid, hdr))
        kind, size = hdr[1], int(hdr[2])
        data = buf[pos:pos + size]
        pos += size + 1
        if kind != "blob" or obj_path.endswith(".sanitize-extra.txt"):
            continue
        res += findings(obj_path, "history-filename:%s@%s" % (obj_path, oid[:8]), extra)
        if BINARY.search(data[:8000]):
            continue
        res += findings(data.decode("utf-8", "replace"), "history:%s@%s" % (obj_path, oid[:8]), extra)
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="*")
    ap.add_argument("--extra", default=os.environ.get("SANITIZE_EXTRA", ".sanitize-extra.txt"))
    ap.add_argument("--require-extra", action="store_true")
    ap.add_argument("--staged", action="store_true")
    ap.add_argument("--git-history", action="store_true")
    ap.add_argument("--root", default=".")
    a = ap.parse_args(argv)
    root = os.path.abspath(a.root)
    extra_path = a.extra if os.path.isabs(a.extra) else os.path.join(root, a.extra)
    extra = load_extra(extra_path)
    if a.require_extra and (extra is None or len(extra) == 0):
        print("sanitize_scan: --require-extra requires a non-empty deny-list at %s (set SANITIZE_EXTRA)" % a.extra, file=sys.stderr)
        return 2
    try:
        res = []
        if a.staged:
            res += scan_staged(root, extra)
        if a.paths or not a.staged:
            res += scan_paths([os.path.abspath(p) for p in a.paths] or [root], extra, root)
        if a.git_history:
            res += scan_history(root, extra)
    except (OSError, RuntimeError) as exc:
        print("sanitize_scan: error: %s" % exc, file=sys.stderr)
        return 2
    res = sorted(set(res))
    for r in res:
        print(r)
    print("sanitize_scan: %d finding(s); personal deny-list %s; staged %s; history %s"
          % (len(res), "%d entries" % len(extra) if extra is not None else "not used",
             "scanned" if a.staged else "not scanned", "scanned" if a.git_history else "not scanned"))
    return 1 if res else 0


if __name__ == "__main__":
    sys.exit(main())
