#!/usr/bin/env python3
"""Release check: is the prior-work search fresh, what changed between two versions of a Lean package, and
does a fresh clone verify.

  release_check.py prior-work research/prior_work/N.json [--problem N] [--max-age-days 3] [--allow-stale REASON] [--allow-partial REASON]
  release_check.py decls --old v1.2.0 --new HEAD [--repo .] [--lean-root .] [--path MyPackage] (--prior-work FILE | --allow-stale REASON)
  release_check.py clone https://github.com/OWNER/REPO [--ref v1.3.0] [--verify './verify.sh'] (--prior-work FILE | --allow-stale REASON)

prior-work: refuses (exit 1) a saved search (tools/prior_work.py --save, or a recheck saved with --save) that is
       older than --max-age-days (default: swarm.json prior_work.max_age_days, else 3), dated in the future,
       not a saved search, for another problem than --problem N, or one in which no source answered. A search
       that is incomplete is also a refusal, unless --allow-partial REASON records why a partial search is
       enough: a source that failed (an ERROR row) or was skipped (--skip) was not asked, and a search run with
       --since saw only part of each source. The optional web-search hook may be "not checked".
       --allow-stale REASON turns the age refusal into a recorded override. decls and clone run this check
       first, so a release check cannot pass on a stale or failed search without a reason on the command line.
       The saved file is a record of a search, not proof that one ran: anyone can write such a file by hand.
       It keeps an honest team from forgetting the search; it does not stop a dishonest one.

decls: checks out both refs into temporary worktrees, builds each with lake (in --lean-root, the folder of the
       lakefile), and reads every declaration of the package's own modules from the built environment with
       tools/lean/DeclsDump.lean (the modules are loaded as data; nothing in them runs). It reports REMOVED,
       CHANGED and ADDED. For theorems the elaborated statement is compared (proofs may change). For
       definitions, instances, structures, inductive types and every other kind the type and the elaborated
       value are compared, because changing a definition changes what every theorem using it means. As the
       statements are elaborated, `variable`, `include`, `open`, notation, macros and imports are already
       applied: changing any of them in a way that changes a statement is a change. Names that Lean generates
       are left out. Without lake the check fails ("not checked"). A text comparison of the sources (--path)
       is printed afterwards as a reviewer aid; it is never the verdict.
       Exit 1 if any published declaration was removed or changed, or if a ref did not build.
clone: clones the public repo into a temp folder, checks out --ref, runs the verify command, reports
       PASS/FAIL with the log tail, and deletes the folder. This is the "verify the public clone" step.
"""
import argparse, datetime as dt, json, os, re, shutil, subprocess, sys, tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from leanlex import blank, top_level_split  # noqa: E402  (shared with lean_gate.py)
import swarmcfg  # noqa: E402
import lean_gate  # noqa: E402  (finds lake and the toolchain)

DUMP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lean", "DeclsDump.lean")


class NotChecked(Exception):
    pass

MODS = r"(?:(?:private|protected|public|noncomputable|partial|nonrec|meta|unsafe)\s+)*"
KINDS = r"theorem|lemma|def|abbrev|structure|class|instance|inductive|opaque|axiom"
ATTR = r"@\[(?:[^\[\]]|\[[^\[\]]*\])*\]\s*"          # attributes, one level of nested brackets: @[simp [foo]]
IN_PREFIX = r"(?:(?:open|set_option|namespace|section|universe|variable|include|omit)\b[^\n]*?\bin\s+)*"  # `open X in` etc.
DECL = re.compile(r"^[ \t]*" + IN_PREFIX + r"(?:" + ATTR + r")*" + MODS + r"(" + KINDS + r")\s+([^\s:({\[]+)", re.M)
# commands that end the previous declaration's text
STOP = re.compile(r"^[ \t]*(?:namespace|section|end|open|variable|include|omit|universe|set_option|attribute|#\w+|"
                  r"noncomputable[ \t]+section|(?:" + ATTR + r")*" + MODS + r"(?:" + KINDS + r"|example)\b)", re.M)
SCOPE = re.compile(r"^[ \t]*(?:noncomputable[ \t]+)?(namespace|section|end)\b[ \t]*([^\s]*)([^\n]*)", re.M)
VARCMD = re.compile(r"^[ \t]*(variable|include|omit)\b", re.M)
OPAQUE_STATEMENT = re.compile(r"\b(?:let|have|match)\b")


def strip_comments(s):
    """Comments removed by the shared lexer; string literals kept, since changing one changes a definition."""
    return blank(s, keep_strings=True)


def git(repo, *args):
    p = subprocess.run(["git", "-C", repo] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if p.returncode:
        raise SystemExit("release_check: git %s failed: %s" % (" ".join(args), p.stderr.strip().splitlines()[-1] if p.stderr.strip() else p.returncode))
    return p.stdout


def statement_of(kind, chunk):
    """The part of a declaration that must not change: for theorem and lemma the signature up to the first
    top-level `:=` (a `:=` inside a binder default such as `(n : Nat := 0)` is not the proof), or up to an
    equation `|` or `where` line; for every other kind the whole declaration. If the part before the cut
    contains let, have or match, the cut may be inside the statement (`let x := 1; ...`, a `| 0 => ...` arm),
    so the whole declaration is compared."""
    if kind not in ("theorem", "lemma"):
        return chunk
    cut = top_level_split(chunk, ":=")
    # an equation arm is a line `| pattern => ...`; a line that merely starts with `|` (|x| ≤ 1, || b) is not
    alt = re.search(r"^[ \t]*(?:\|(?!\|)(?=[^\n]*=>)|where\b)", chunk, re.M)
    if alt and (cut < 0 or alt.start() < cut):
        cut = alt.start()
    if cut < 0 or OPAQUE_STATEMENT.search(chunk[:cut]):
        return chunk
    return chunk[:cut]


def scopes_of(src):
    """List of (position, path) after each scope command: path is a tuple of unique scope ids. `namespace A.B`
    opens one scope per segment; `end A.B` closes them; a bare `end` closes the innermost scope. Returns also
    id -> (kind, name)."""
    events, stack, info = [], [], {}
    for m in SCOPE.finditer(src):
        kw, arg, rest = m.group(1), m.group(2), m.group(3)
        if re.match(r"\s+in\b", rest) or (arg == "in"):
            continue  # `namespace X in ...` / `section in` scope only the next command
        if kw in ("namespace", "section"):
            for seg in (arg.split(".") if kw == "namespace" and arg else [arg]):
                info[len(info)] = (kw, seg)
                stack.append(len(info) - 1)
        elif stack:
            if arg:  # `end X.Y`: close Y, then X, each up to the scope with that name
                for seg in reversed(arg.split(".")):
                    while stack and info[stack[-1]][1] != seg:
                        stack.pop()
                    if stack:
                        stack.pop()
            else:
                stack.pop()
        events.append((m.start(), tuple(stack)))
    return events, info


def path_at(events, pos):
    path = ()
    for p, st in events:
        if p >= pos:
            break
        path = st
    return path


def decls_in(src):
    """Map name -> (statement text, kind) for one blanked file, with namespaces applied. `section` scopes
    (named or not) do not add to names. The statement text is preceded by the variable, include and omit
    commands in force in the declaration's scope."""
    marks = list(DECL.finditer(src))
    starts = {m.start() for m in marks}
    events, info = scopes_of(src)
    varcmds = []  # (position, scope path, text) of commands that are not an `... in` prefix of a declaration
    for v in VARCMD.finditer(src):
        if v.start() in starts:
            continue
        nxt = STOP.search(src, v.end())
        varcmds.append((v.start(), path_at(events, v.start()), src[v.start():nxt.start() if nxt else len(src)]))
    out = {}
    for m in marks:
        nxt = STOP.search(src, m.end())
        chunk = src[m.start():nxt.start() if nxt else len(src)]
        path = path_at(events, m.start())
        prefix = [info[i][1] for i in path if info[i][0] == "namespace" and info[i][1]]
        name = ".".join(prefix + [m.group(2)])
        ctx = [t for pos, vp, t in varcmds if pos < m.start() and path[:len(vp)] == vp]
        text = " ".join(ctx + [statement_of(m.group(1), chunk)])
        out[name] = (re.sub(r"\s+", " ", text).strip(), m.group(1))
    return out


def decls_at(repo, ref, path):
    """Map (file, name) -> (statement, file, kind) for every .lean file under path at ref."""
    files = [f for f in git(repo, "ls-tree", "-r", "--name-only", ref, "--", path).split() if f.endswith(".lean")]
    out = {}
    for f in files:
        for name, (stmt, kind) in decls_in(strip_comments(git(repo, "show", "%s:%s" % (ref, f)))).items():
            out[(f, name)] = (stmt, f, kind)
    return out


def olean_modules(build_lib):
    out = []
    for dp, _, fs in os.walk(build_lib):
        for f in fs:
            if f.endswith(".olean") and not f.endswith((".server.olean", ".private.olean")):
                out.append(os.path.relpath(os.path.join(dp, f), build_lib)[:-6].replace(os.sep, "."))
    return sorted(out)


def lean_decls_at(repo, ref, lean_root, timeout):
    """name -> (kind, module, type, value) read from the built environment of ref. Raises NotChecked."""
    lake = lean_gate.find_lake()
    if not lake:
        raise NotChecked("lake not found (PATH, LEAN_GATE_LAKE, ELAN_HOME, ~/.elan)")
    tmp = tempfile.mkdtemp(prefix="release-decls-")
    wt = os.path.join(tmp, "wt")
    try:
        git(repo, "worktree", "add", "--detach", "--quiet", wt, ref)
        proj = os.path.join(wt, lean_root)
        man = os.path.join(proj, "lake-manifest.json")
        if os.path.isfile(man) and "mathlib" in open(man, encoding="utf-8").read().lower():
            lean_gate.run([lake, "exe", "cache", "get"], proj, timeout)
        rc, log = lean_gate.run([lake, "build"], proj, timeout)
        if rc:
            raise NotChecked("lake build failed at %s: %s" % (ref, " | ".join(lean_gate.lean_errors(log)[:3]) or log.strip()[-300:]))
        mods = olean_modules(os.path.join(proj, ".lake", "build", "lib", "lean"))
        if not mods:
            raise NotChecked("no built modules at %s" % ref)
        tc = lean_gate.Toolchain(lake, proj, 600)
        if not tc.ok:
            raise NotChecked(tc.why)
        rc, out = lean_gate.run([tc.lean, "--run", DUMP, "--path", tc.env.get("LEAN_PATH", ""), "--modules", ",".join(mods)],
                                proj, timeout, env=tc.plain_env())
        if rc:
            raise NotChecked("declaration dump failed at %s: %s" % (ref, out.strip()[-300:]))
        decls = {}
        for line in out.splitlines():
            f = line.split("\t")
            if f[0] == "DECL" and len(f) == 6:
                decls[f[1]] = tuple(f[2:])
        return decls
    finally:
        subprocess.run(["git", "-C", repo, "worktree", "remove", "--force", wt], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        shutil.rmtree(tmp, ignore_errors=True)
        subprocess.run(["git", "-C", repo, "worktree", "prune"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def text_compare(repo, old_ref, new_ref, path):
    """(removed, changed, added, old, new) from the text comparison of the sources: the reviewer aid."""
    old, new = decls_at(repo, old_ref, path), decls_at(repo, new_ref, path)
    return (sorted(set(old) - set(new)), sorted(n for n in set(old) & set(new) if old[n][0] != new[n][0]),
            sorted(set(new) - set(old)), old, new)


def text_aid(a):
    try:
        removed, changed, _, _, _ = text_compare(a.repo, a.old, a.new, a.path)
    except SystemExit as e:
        print("AID  text comparison not available: %s" % e); return
    print("AID  text comparison of the sources (reviewer aid, not the verdict): %d changed, %d removed%s" % (
        len(changed), len(removed), ": " + ", ".join("%s (%s)" % (k[1], k[0]) for k in (changed + removed)[:30]) if changed or removed else ""))


def cmd_decls(a):
    try:
        old, new = lean_decls_at(a.repo, a.old, a.lean_root, a.timeout), lean_decls_at(a.repo, a.new, a.lean_root, a.timeout)
    except NotChecked as e:
        print("FAIL declarations not checked: %s" % e)
        text_aid(a)
        print("RESULT: FAIL (not checked)")
        return 1
    stmt = lambda d: (d[0], d[2]) if d[0] == "theorem" else d  # noqa: E731  (a theorem's proof may change)
    removed = sorted(set(old) - set(new))
    changed = sorted(n for n in set(old) & set(new) if stmt(old[n]) != stmt(new[n]))
    added = sorted(set(new) - set(old))
    label = lambda n, d: "%s (%s)" % (n, d[n][1])  # noqa: E731
    print("old %s: %d declarations; new %s: %d (elaborated, read from the built environment)" % (a.old, len(old), a.new, len(new)))
    print("REMOVED (%d): %s" % (len(removed), ", ".join(label(n, old) for n in removed) or "none"))
    print("CHANGED (%d): %s" % (len(changed), ", ".join(label(n, new) for n in changed) or "none"))
    for n in changed[:20]:
        o, w = old[n], new[n]
        what = "statement" if o[2] != w[2] else ("kind" if o[0] != w[0] else "definition (value)")
        print("  %s: %s changed\n    old: %s\n    new: %s" % (n, what, o[2][:400], w[2][:400]))
    thms = [n for n in added if new[n][0] == "theorem"]
    print("ADDED (%d theorems, %d total): %s" % (len(thms), len(added), ", ".join(thms[:60]) or "none"))
    text_aid(a)
    bad = removed + changed
    print("RESULT:", "FAIL (published declarations removed or changed)" if bad else "PASS")
    return 1 if bad else 0


def cmd_clone(a):
    tmp = tempfile.mkdtemp(prefix="release-check-")
    try:
        p = subprocess.run(["git", "clone", "--quiet", a.url, tmp], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if p.returncode:
            print("FAIL clone:", p.stdout); return 2
        if a.ref:
            git(tmp, "checkout", "--quiet", a.ref)
        head = git(tmp, "rev-parse", "HEAD").strip()
        try:
            p = subprocess.run(a.verify, shell=True, cwd=tmp, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=a.timeout)
        except subprocess.TimeoutExpired as e:
            out = (e.stdout or b"").decode("utf-8", "replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
            tail = "\n".join(out.splitlines()[-a.n:])
            print("FAIL verify of %s at %s: timed out after %ds. Log tail:\n%s" % (a.url, head[:12], a.timeout, tail))
            if a.log:
                open(a.log, "w").write(out)
            return 1
        tail = "\n".join(p.stdout.splitlines()[-a.n:])
        print("%s verify of %s at %s (exit %d). Log tail:\n%s" % ("PASS" if p.returncode == 0 else "FAIL", a.url, head[:12], p.returncode, tail))
        if a.log:
            open(a.log, "w").write(p.stdout)
        return 0 if p.returncode == 0 else 1
    finally:
        if not a.keep:
            shutil.rmtree(tmp, ignore_errors=True)


def expected_sources(rec):
    """The fixed sources of the saved search's catalogue (configured extra repositories are not required)."""
    try:
        import prior_work
        q = rec.get("query") or {}
        make = prior_work.CATALOGUES.get(q.get("catalogue", "erdos"))
        if not make or "problem" not in q:
            return []
        return [s for s in make(q, dict(prior_work.CFG, statement_repos=[], extra_github_repos=[])) if s != "web search"]
    except Exception:  # noqa: BLE001 - a record this version cannot interpret is judged on what it contains
        return []


def check_prior_work(files, max_age_days, allow_stale, at=None, allow_partial=None, problem=None):
    """Return 0 if every saved search is fresh and complete (or the gap is overridden with a reason), else 1."""
    at = at or dt.datetime.now(dt.timezone.utc)
    configured = float(swarmcfg.load()["prior_work"].get("max_age_days", 3))
    raised = max_age_days is not None and max_age_days > configured
    if max_age_days is None:
        max_age_days = configured
    rc = 0
    for f in files:
        try:
            with open(f, encoding="utf-8") as fh:
                rec = json.load(fh)
            if rec.get("tool") != "prior_work":
                raise ValueError("not a saved prior_work search")
            checked = dt.datetime.strptime(rec["checked_at"], "%Y-%m-%dT%H:%MZ").replace(tzinfo=dt.timezone.utc)
        except (OSError, ValueError, KeyError) as e:
            print("FAIL prior work: %s: %s (make one with tools/prior_work.py N --save FILE)" % (f, e)); rc = 1; continue
        age = (at - checked).total_seconds() / 86400
        sources = rec.get("sources", {})
        failed = sorted("%s (%s)" % (s, "failed" if v == "error" else v) for s, v in sources.items()
                        if v not in ("ok", "not checked") or (v == "not checked" and s != "web search"))
        failed += ["%s (missing from the record)" % s for s in expected_sources(rec) if s not in sources]
        unchecked = sorted(s for s, v in sources.items() if v == "not checked")
        if (rec.get("query") or {}).get("since"):
            failed.append("every source (search limited to --since %s)" % rec["query"]["since"])
        asked = str((rec.get("query") or {}).get("problem", ""))
        if problem is not None and asked != str(problem):
            print("FAIL prior work: %s is a search for problem %s, not %s" % (f, asked or "(none)", problem))
            rc = 1; continue
        if age < -0.05:
            print("FAIL prior work: %s is dated in the future (%s); a saved search cannot be newer than now" % (f, rec["checked_at"]))
            rc = 1; continue
        if not any(v == "ok" for v in sources.values()):
            print("FAIL prior work: %s: no source answered (%s); this is not a search" % (f, ", ".join(
                "%s %s" % kv for kv in sorted(sources.items())) or "no sources"))
            rc = 1; continue
        if failed and allow_partial:
            print("OVERRIDDEN prior work: %s: incomplete search, not checked: %s; reason given: %s" % (
                f, ", ".join(failed), allow_partial))
        elif failed:
            print("FAIL prior work: %s: incomplete search, not checked: %s. Rerun the search in full (--recheck, "
                  "without --skip or --since), or give --allow-partial REASON" % (f, ", ".join(failed)))
            rc = 1
        note = "; not checked: %s" % ", ".join(unchecked) if unchecked else ""
        if age <= max_age_days and raised and age > configured:
            print("OVERRIDDEN prior work: %s is %.1f days old: limit raised from %g to %g on the command line%s" % (
                f, age, configured, max_age_days, note))
        elif age <= max_age_days:
            print("PASS prior work: %s checked %s (%.1f days ago, limit %g%s)" % (f, rec["checked_at"], age, max_age_days, note))
        elif allow_stale:
            print("OVERRIDDEN prior work: %s is %.1f days old (limit %g); reason given: %s" % (f, age, max_age_days, allow_stale))
        else:
            print("FAIL prior work: %s is %.1f days old (limit %g). Run: tools/prior_work.py --recheck %s, read what is new, "
                  "then save it with --save %s" % (f, age, max_age_days, f, f))
            rc = 1
    return rc


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    pw = sp.add_parser("prior-work"); pw.add_argument("files", nargs="+")
    d = sp.add_parser("decls"); d.add_argument("--old", required=True); d.add_argument("--new", default="HEAD")
    d.add_argument("--repo", default="."); d.add_argument("--path", default=".", help="sources for the text aid")
    d.add_argument("--lean-root", default=".", help="folder of the lakefile, relative to the repository")
    d.add_argument("--timeout", type=int, default=7200)
    c = sp.add_parser("clone"); c.add_argument("url"); c.add_argument("--ref"); c.add_argument("--verify", default="./verify.sh")
    c.add_argument("--timeout", type=int, default=7200); c.add_argument("-n", type=int, default=25); c.add_argument("--log")
    c.add_argument("--keep", action="store_true")
    for p in (d, c):
        p.add_argument("--prior-work", action="append", default=[], metavar="FILE", help="saved prior-work search to check first")
    for p in (pw, d, c):
        p.add_argument("--max-age-days", type=float); p.add_argument("--allow-stale", metavar="REASON")
        p.add_argument("--allow-partial", metavar="REASON", help="accept a search in which some sources failed, were "
                       "skipped, or that was limited with --since")
        p.add_argument("--problem", help="the problem being released: the saved search must be for it")
    a = ap.parse_args(argv)
    if a.cmd == "prior-work":
        return check_prior_work(a.files, a.max_age_days, a.allow_stale, allow_partial=a.allow_partial, problem=a.problem)
    if not a.prior_work and not a.allow_stale:
        ap.error("%s needs --prior-work FILE (a saved prior_work.py search) or --allow-stale REASON" % a.cmd)
    if a.prior_work and check_prior_work(a.prior_work, a.max_age_days, a.allow_stale, allow_partial=a.allow_partial,
                                         problem=a.problem):
        print("RESULT: FAIL (prior-work search is not fresh; nothing else was checked)")
        return 1
    return cmd_decls(a) if a.cmd == "decls" else cmd_clone(a)


if __name__ == "__main__":
    sys.exit(main())
