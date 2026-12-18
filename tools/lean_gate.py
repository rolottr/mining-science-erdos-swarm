#!/usr/bin/env python3
"""Lean gate: the mechanical checks a Lean result passes before anyone reviews it.

  lean_gate.py --root PROJECT --module Pkg.Main --theorem Pkg.main_theorem [--theorem ...]
               [--bridge Pkg.UpstreamCheck:Pkg.UpstreamCheck.matches_upstream --bridge-target Upstream.decl]
               [--upstream-prefix Upstream] [--accept-flagged REASON] [--allow-set-option NAME ...]
               [--upstream FILE --upstream-name NAME --ours-name NAME] [--statement-gate] [--no-build] [--json]

The checks that decide run inside Lean, on the built environment, outside the audited modules' control:

  1. build: `lake build` of every --module and the bridge module.
  2. kernel replay: the toolchain's `leanchecker` re-checks, in the kernel, every declaration of every local
     module that was built (the audited modules, their local imports and the bridge). A declaration added
     without a kernel check (debug.skipKernelTC, addDecl with doCheck := false, ...) fails here. If
     leanchecker is not in the toolchain, the gate fails and says so.
  3. axiom audit: tools/lean/GateAudit.lean, run with the toolchain's own `lean` and no project directory on
     its import path, loads the built modules as data (their macros, elaborators, commands and initializers
     do not run), walks everything each --theorem and the bridge theorem use, and requires the axioms it
     reaches to be among propext, Classical.choice and Quot.sound (any subset, including none). It does not
     read `#print axioms` output.
  4. bridge (recommended): in the same audit, the kernel checks that the bridge theorem's type is
     definitionally equal to the type of the upstream theorem named by --bridge-target (or its negation with
     --bridge-refutes), and that the target is a theorem declared outside the project's own modules (an
     in-tree copy of upstream must be named with --upstream-prefix), and that the bridge proof reaches every
     --theorem (a bridge that proves the upstream statement on its own says nothing about the project's
     theorem). Then statement fidelity is kernel-checked.
  5. pinned packages: every git package in lake-manifest.json must be at its pinned revision with no local
     edits.

Before those, a source scan acts as a heuristic pre-filter. It reads the audited modules and every local module
they import (imports resolved by Lean's own header parser and lake's source directories) and:
  * fails on banned constructs: sorry, admit, native_decide, ofReduceBool, trustCompiler, axiom and opaque
    declarations, unsafe, implemented_by, extern, debug.skipKernelTC, set_option outside the allowed list
    (maxHeartbeats, maxRecDepth, synthInstance.maxHeartbeats by default);
  * flags for a person what it cannot read with confidence: metaprogramming (elab, macro, syntax, run_cmd,
    initialize, #eval, addDecl, setEnv, admitGoal, mkSorry, import of Lean's own API ...), «quoted» names, raw
    and interpolated strings, imports it cannot resolve, and lakefile options that change how Lean runs. A
    flagged item fails the gate unless --accept-flagged REASON records that a person has read it.
The scan is text matching and can be fooled; steps 2 to 4 are what the PASS rests on.

What a PASS means: with this toolchain, lake and lakefile trusted, the named theorems are theorems whose proofs
the kernel accepted and which use no axioms beyond the standard three, and (with --bridge) the bridge theorem
proves exactly the named upstream theorem's statement and its proof reaches every --theorem. What it does
not mean: that the upstream statement
says what the informal problem says, that the lakefile or toolchain are honest, that an in-tree copy of
upstream matches the pinned source, or that packages under .lake (Mathlib, the pinned upstream) were
replayed (they are trusted by their pin; run `leanchecker --fresh MODULE` for a full replay). Those need a
person, or a fresh-clone check (tools/release_check.py clone).

Reviewer aid (never part of the gate unless --statement-gate): a text diff of the upstream declaration
against ours, split at top-level `,` `:` `→`. It is a regex comparison that cannot show that ours implies
upstream; use it to point a reviewer at differences.

--no-build runs the source scan only (it cannot be combined with --theorem or --bridge) and is never a gate
result. Finds lake on PATH, then $LEAN_GATE_LAKE, then $ELAN_HOME/bin, then ~/.elan/bin. Without lake, every
Lean step reports "not checked" and the result is FAIL.
"""
import argparse, collections, json, os, re, secrets, shutil, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from leanlex import blank  # noqa: E402  (shared with release_check.py)

HERE = os.path.dirname(os.path.abspath(__file__))
AUDIT = os.path.join(HERE, "lean", "GateAudit.lean")
STD_AXIOMS = {"propext", "Classical.choice", "Quot.sound"}
DEFAULT_SET_OPTIONS = ["maxHeartbeats", "maxRecDepth", "synthInstance.maxHeartbeats"]
MODS = r"(?:(?:private|protected|public|noncomputable|partial|nonrec|meta)\s+)*"
BANNED = [
    (r"\bsorry\b", "sorry"), (r"\badmit\b", "admit"), (r"\bnative_decide\b", "native_decide"),
    (r"\bofReduceBool\b", "ofReduceBool"), (r"\btrustCompiler\b", "trustCompiler"), (r"\bsorryAx\b", "sorryAx"),
    # axiom and opaque are keywords: banned wherever they appear in code, after any command prefix
    (r"(?<![\w.'])axiom(?![\w'])", "axiom declaration"),
    (r"(?<![\w.'])opaque(?![\w'])", "opaque declaration"),
    (r"\bunsafe\b", "unsafe"),
    (r"\bimplemented_by\b", "implemented_by"), (r"(?<![\w.'])extern\b", "extern"),
    (r"debug\.skipKernelTC", "debug.skipKernelTC"), (r"debug\.byAsSorry", "debug.byAsSorry"),
    (r"\bdecide\s*\+\s*native\b", "decide +native"),
    # code that runs when a module is imported: a proof file never needs it
    (r"(?<![\w.'])(initialize|builtin_initialize)(?![\w'])", "initialize (code run at import)"),
]
# what the scan cannot judge: a person reads it (or the gate fails)
FLAGGED = [
    (r"(?<![\w.'])(elab|elab_rules|macro|macro_rules|syntax|declare_syntax_cat|"
     r"run_cmd|run_elab|run_meta|simproc|dsimproc|builtin_simproc)(?![\w'])", "metaprogramming command"),
    (r"#eval\b|#exit\b", "command that runs code"),
    (r"\b(addDecl|addDeclCore|addAndCompile|setEnv|modifyEnv|admitGoal|mkSorry|unsafeCast|evalConst|ofReduceNat)\b",
     "metaprogramming call"),
]
LAKEFILE_OPTIONS = re.compile(r"leanOptions|moreLeanArgs|weakLeanArgs|moreServerArgs|moreServerOptions|"
                              r"moreGlobalServerArgs|(?<![\w])-D\s*\w", re.I)
LAKEFILE_BANNED = re.compile(r"skipKernelTC|byAsSorry|trustCompiler|maxRecDepth\s*=\s*0", re.I)
# packages whose modules come from the toolchain or a lake package, never from the project
TOOLCHAIN_ROOTS = {"Init", "Std", "Lean", "Lake"}


def strip_comments(s):
    """Comments blanked and literals emptied by the shared single-pass lexer (nested block comments,
    strings that contain comment markers, raw strings, char literals, «quoted» names); newlines are kept."""
    return blank(s)


def find_lake():
    if shutil.which("lake"):
        return "lake"
    cands = [os.environ.get("LEAN_GATE_LAKE")]
    for home in (os.environ.get("ELAN_HOME"), os.path.expanduser("~/.elan")):
        if home:
            cands.append(os.path.join(home, "bin", "lake"))
    return next((c for c in cands if c and os.access(c, os.X_OK)), None)


def unquote(name):
    """«A».«B» -> A.B"""
    return re.sub(r"«([^»]*)»", r"\1", name)


def run(cmd, cwd, timeout, env=None):
    try:
        p = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=timeout, env=env)
        return p.returncode, p.stdout
    except subprocess.TimeoutExpired:
        return 124, "timed out after %ds" % timeout
    except OSError as e:
        return 127, str(e)


def lean_errors(log):
    """Lean and lake error lines: `file:line:col: error...` or a line starting with `error:`."""
    return [l for l in log.splitlines() if re.search(r":\d+:\d+:\s*error\b|^\s*error\b|^✖", l)]


class Toolchain:
    """What `lake env` reports for the project: the toolchain's root, the import path and the source path."""

    def __init__(self, lake, root, timeout):
        self.ok, self.why, self.env = False, "", {}
        rc, out = run([lake, "env", "env"], root, timeout)
        if rc:
            self.why = "lake env failed: " + out.strip()[-300:]
            return
        for line in out.splitlines():
            k, _, v = line.partition("=")
            if k in ("LEAN_SYSROOT", "LEAN_PATH", "LEAN_SRC_PATH"):
                self.env[k] = v
        self.sysroot = self.env.get("LEAN_SYSROOT", "")
        self.lean = os.path.join(self.sysroot, "bin", "lean")
        self.leanchecker = os.path.join(self.sysroot, "bin", "leanchecker")
        self.ok = os.access(self.lean, os.X_OK)
        self.why = "" if self.ok else "no lean binary under LEAN_SYSROOT (%s)" % self.sysroot

    def plain_env(self):
        """Environment for the toolchain's own lean: no project directory on LEAN_PATH."""
        e = {k: v for k, v in os.environ.items() if k not in ("LEAN_PATH", "LEAN_SRC_PATH")}
        e["LEAN_SYSROOT"] = self.sysroot
        return e


def source_dirs(root, tc):
    """Local source directories: lake's LEAN_SRC_PATH entries inside root (not under .lake), else the srcDir
    entries of lakefile.toml / lakefile.lean, plus root itself."""
    dirs = []
    if tc and tc.ok:
        for d in tc.env.get("LEAN_SRC_PATH", "").split(os.pathsep):
            d = os.path.realpath(d) if d else ""
            if d and (d + os.sep).startswith(os.path.realpath(root) + os.sep) or d == os.path.realpath(root):
                if ".lake" not in os.path.relpath(d, os.path.realpath(root)).split(os.sep):
                    dirs.append(d)
    else:
        for lf in ("lakefile.toml", "lakefile.lean"):
            p = os.path.join(root, lf)
            if os.path.isfile(p):
                for m in re.finditer(r"srcDir\s*:?=\s*\"([^\"]+)\"", open(p, encoding="utf-8").read()):
                    dirs.append(os.path.realpath(os.path.join(root, m.group(1))))
    dirs.append(os.path.realpath(root))
    return list(dict.fromkeys(dirs))


def external_roots(root, tc):
    """First components of module names provided by the toolchain or by packages under .lake."""
    roots = set(TOOLCHAIN_ROOTS)
    dirs = []
    if tc and tc.ok:
        dirs = [d for d in tc.env.get("LEAN_SRC_PATH", "").split(os.pathsep) if d and ".lake" in d.split(os.sep)]
    pk = os.path.join(root, ".lake", "packages")
    if os.path.isdir(pk):
        for p in os.listdir(pk):
            dirs.append(os.path.join(pk, p))
    for d in dirs:
        if os.path.isdir(d):
            for x in os.listdir(d):
                if x.endswith(".lean"):
                    roots.add(x[:-5])
                elif os.path.isdir(os.path.join(d, x)) and x[:1].isupper():
                    roots.add(x)
    return roots


def module_file(dirs, mod):
    for d in dirs:
        f = os.path.join(d, *unquote(mod).split(".")) + ".lean"
        if os.path.isfile(f):
            return f
    return None


def module_files(dirs, mod):
    """`A.B` names A/B.lean and, if present, the folder A/B/ of submodules."""
    out = []
    f = module_file(dirs, mod)
    if f:
        out.append(f)
    for d in dirs:
        sub = os.path.join(d, *unquote(mod).split("."))
        if os.path.isdir(sub):
            out += sorted(os.path.join(dp, x) for dp, _, fs in os.walk(sub) for x in fs if x.endswith(".lean"))
    return list(dict.fromkeys(out))


def module_name(dirs, f):
    for d in dirs:
        rel = os.path.relpath(os.path.realpath(f), d)
        if not rel.startswith(".."):
            return rel[:-5].replace(os.sep, ".")
    return None


def imports_of(f, tc):
    """(modules, problems) of one file's header. With a toolchain, Lean's own parser (`lean --deps-json`);
    without one, a token reading of Lean's header grammar `module? prelude? (public? meta? import all? ident)*`."""
    if tc and tc.ok:
        rc, out = run([tc.lean, "--deps-json", f], os.path.dirname(f), 120, env=tc.plain_env())
        try:
            d = json.loads(out.strip().splitlines()[-1])["imports"][0]
        except (ValueError, KeyError, IndexError):
            return [], ["header not read by Lean (%s)" % out.strip()[-200:]]
        if d.get("errors"):
            return [], ["header: %s" % e for e in d["errors"]]
        return [i["module"] for i in d["result"]["imports"] if i["module"] != "Init"], []
    toks = [t.group(0) for t in re.finditer(r"(?:«[^»\n]*»|[\w'])(?:«[^»\n]*»|[\w'.])*|\S", strip_comments(open(f, encoding="utf-8").read()))]
    i, mods = 0, []
    while i < len(toks) and toks[i] in ("module", "prelude"):
        i += 1
    while i < len(toks):
        j = i
        while j < len(toks) and toks[j] in ("public", "private", "meta"):
            j += 1
        if j >= len(toks) or toks[j] != "import":
            break
        j += 1
        if j < len(toks) and toks[j] == "all":
            j += 1
        if j >= len(toks):
            break
        mods.append(unquote(toks[j])); i = j + 1
    return mods, []


def local_closure(root, start, dirs, tc, upstream_prefixes):
    """Every local module imported (transitively) by the start files. Returns (files to scan, upstream files
    not scanned, problems): an import that is neither local nor from the toolchain or a lake package is a
    problem, because the scan cannot see it."""
    ext = external_roots(root, tc)
    seen, upstream, problems, todo = [], [], [], list(start)
    while todo:
        f = todo.pop()
        if f in seen:
            continue
        seen.append(f)
        mods, probs = imports_of(f, tc)
        lines = len(re.findall(r"(?m)^[ \t]*(?:(?:public|private|meta)\s+)*import\b", strip_comments(open(f, encoding="utf-8").read())))
        if lines > len(mods):
            probs = probs + ["%d import line(s) that the header parser did not read as imports" % (lines - len(mods))]
        problems += ["%s: %s" % (os.path.relpath(f, root), p) for p in probs]
        for mod in mods:
            g = module_file(dirs, mod)
            if g:
                if any(mod == p or mod.startswith(p + ".") for p in upstream_prefixes):
                    if g not in upstream:
                        upstream.append(g)
                elif g not in seen:
                    todo.append(g)
            elif mod.split(".")[0] not in ext:
                problems.append("%s: import %s resolves to no local file and no known package" % (os.path.relpath(f, root), mod))
    return sorted(seen), sorted(upstream), problems


def normalise_quoted(code):
    """«x» -> x, with a space if a letter would otherwise run into it (axiom«x» must stay two words)."""
    return re.sub(r"(?<=[\w'])«([^»\n]*)»|«([^»\n]*)»", lambda m: " " + m.group(1) if m.group(1) is not None else m.group(2), code)


def scan(files, allowed_options, root="."):
    """(banned, flagged) lists of 'file:line: what' strings."""
    bad, flags = [], []
    for f in files:
        rel = os.path.relpath(f, root)
        try:
            src = open(f, encoding="utf-8").read()
        except OSError as e:
            bad.append("%s: cannot read (%s)" % (rel, e)); continue
        code, kept = blank(src), blank(src, keep_strings=True)
        line = lambda pos, text=code: text[:pos].count("\n") + 1  # noqa: E731
        for m in re.finditer(r"«", code):
            flags.append("%s:%d: «quoted» name (the scan cannot read these reliably)" % (rel, line(m.start())))
            break
        for m in re.finditer(r"(?<![\w'])r#*\"", kept):
            flags.append("%s:%d: raw string literal" % (rel, line(m.start(), kept))); break
        for m in re.finditer(r"!\s*\"|\b(?:throwError\w*|log(?:Info|Warning|Error)\w*|dbg_trace|trace\[)", kept):
            flags.append("%s:%d: interpolated or message string (code can hide in its {holes})" % (rel, line(m.start(), kept))); break
        norm = normalise_quoted(code)
        for pat, label in BANNED:
            for m in re.finditer(pat, norm, re.M):
                bad.append("%s:%d: %s" % (rel, line(m.start(), norm), label))
        for pat, label in FLAGGED:
            for m in re.finditer(pat, norm, re.M):
                flags.append("%s:%d: %s: %s" % (rel, line(m.start(), norm), label, m.group(0)))
        for m in re.finditer(r"\bset_option\s+([^\s]+)", norm):
            if m.group(1) not in allowed_options:
                bad.append("%s:%d: set_option %s (not in the allowed list)" % (rel, line(m.start(), norm), m.group(1)))
    return sorted(set(bad)), sorted(set(flags))


def scan_lakefiles(root):
    """(banned, flagged) for lakefile.toml / lakefile.lean: options that change how Lean runs."""
    bad, flags = [], []
    for lf in ("lakefile.toml", "lakefile.lean"):
        p = os.path.join(root, lf)
        if not os.path.isfile(p):
            continue
        text = open(p, encoding="utf-8").read()
        text = blank(text, keep_strings=True) if lf.endswith(".lean") else re.sub(r"(?m)#.*$", "", text)
        for i, l in enumerate(text.splitlines(), 1):
            if LAKEFILE_BANNED.search(l):
                bad.append("%s:%d: %s" % (lf, i, l.strip()[:120]))
            elif LAKEFILE_OPTIONS.search(l):
                flags.append("%s:%d: Lean options set by the lakefile: %s" % (lf, i, l.strip()[:120]))
    return bad, flags


def check_pins(root):
    """Problems with packages in lake-manifest.json: not at the pinned revision, or edited locally."""
    p = os.path.join(root, "lake-manifest.json")
    if not os.path.isfile(p):
        return []
    try:
        man = json.load(open(p, encoding="utf-8"))
    except ValueError as e:
        return ["lake-manifest.json: %s" % e]
    probs = []
    for pkg in man.get("packages", []):
        if pkg.get("type") != "git":
            continue
        d = os.path.join(root, man.get("packagesDir", ".lake/packages"), pkg.get("name", ""))
        if not os.path.isdir(os.path.join(d, ".git")) and not os.path.isfile(os.path.join(d, ".git")):
            probs.append("%s: not fetched (no git checkout at %s)" % (pkg.get("name"), os.path.relpath(d, root)))
            continue
        rc, head = run(["git", "-C", d, "rev-parse", "HEAD"], root, 60)
        if rc or head.strip() != pkg.get("rev"):
            probs.append("%s: at %s, pinned %s" % (pkg.get("name"), head.strip()[:12], str(pkg.get("rev"))[:12]))
        rc, st = run(["git", "-C", d, "status", "--porcelain", "--untracked-files=no"], root, 60)
        if rc or st.strip():
            probs.append("%s: local edits: %s" % (pkg.get("name"), st.strip().splitlines()[0][:100] if st.strip() else "git status failed"))
    return probs


def audit(tc, root, modules, theorems, bridge, target, refutes, local_mods, timeout, uses=()):
    """Run tools/lean/GateAudit.lean out of band. Returns (per-theorem dict, bridge dict or None, error)."""
    nonce = secrets.token_hex(8)
    cmd = [tc.lean, "--run", AUDIT, "--nonce", nonce, "--path", tc.env.get("LEAN_PATH", ""), "--modules", ",".join(modules),
           "--theorems", ",".join(theorems), "--local", ",".join(local_mods)]
    if bridge:
        cmd += ["--bridge", bridge, "--target", target] + (["--refutes"] if refutes else [])
        if uses:
            cmd += ["--uses", ",".join(uses)]
    rc, out = run(cmd, root, timeout, env=tc.plain_env())
    lines = [l.split("\t")[1:] for l in out.splitlines() if l.startswith(nonce + "\t")]
    per = {}
    for th in theorems:
        kinds = [l[2] for l in lines if l[0] == "KIND" and l[1] == th]
        axs = [l[2] for l in lines if l[0] == "AXIOMS" and l[1] == th]
        if len(kinds) != 1 or len(axs) != 1:
            why = "unknown constant" if any(l[:2] == ["UNKNOWN", th] for l in lines) else "no audit result (%s)" % out.strip()[-300:]
            per[th] = {"ok": False, "axioms": None, "why": why}
            continue
        ax = sorted(x for x in axs[0].split(",") if x)
        bad = [x for x in ax if x not in STD_AXIOMS]
        why = ("is a %s, not a theorem" % kinds[0]) if kinds[0] != "theorem" else ("non-standard axioms: %s" % ", ".join(bad) if bad else "")
        per[th] = {"ok": not why, "axioms": ax, "why": why}
    br = None
    if bridge:
        bl = [l for l in lines if l[0] in ("BRIDGE OK", "BRIDGE FAIL")]
        if len(bl) != 1:
            br = {"ok": False, "why": "no bridge result (%s)" % out.strip()[-300:]}
        elif bl[0][0] == "BRIDGE OK":
            br = {"ok": True, "target": target, "module": bl[0][3], "refutes": refutes}
        else:
            br = {"ok": False, "why": bl[0][1], "target": target, "refutes": refutes}
        got = {l[1]: l[2] for l in lines if l[0] == "USES" and len(l) >= 3}
        br["uses"] = {u: got.get(u) == "yes" for u in uses}
        unused = [u for u in uses if got.get(u) != "yes"]
        if unused and br["ok"]:
            br.update(ok=False, why="the bridge proof does not use %s: a bridge that proves the upstream statement on its "
                      "own is not evidence for the project's theorem" % ", ".join(unused))
    return per, br, (None if rc in (0, 1) else "audit exited %d: %s" % (rc, out.strip()[-300:]))


# ---- reviewer aid: textual statement diff -------------------------------------------------------------

def statement(path, name):
    src = strip_comments(open(path, encoding="utf-8").read())
    names = sorted({x for x in (name, name.split(".")[-1]) if x}, key=len, reverse=True)
    m = re.search(MODS + r"(theorem|lemma|def|abbrev)\s+(?:%s)(?![\w.])" % "|".join(re.escape(x) for x in names), src)
    if not m:
        return None
    rest = src[m.end():]
    end = re.search(r":=|\bwhere\b", rest)
    return re.sub(r"\s+", " ", rest[:end.start()] if end else rest).strip().lstrip(":").strip()


def prop_body(path, name):
    src = strip_comments(open(path, encoding="utf-8").read())
    m = re.search(MODS + r"def\s+%s(?![\w.])" % re.escape(name), src)
    eq = re.search(r":=", src[m.end():]) if m else None
    if not eq:
        return None
    sig = src[m.end():m.end() + eq.start()].strip()
    if sig and not re.fullmatch(r":\s*Prop", sig):
        return None
    b = src[m.end() + eq.end():]
    end = re.search(r"^(?:@\[|" + MODS + r"(?:theorem|lemma|def|abbrev|instance|structure|inductive|class|namespace|end|section|example)\b)", b, re.M)
    return re.sub(r"\s+", " ", b[:end.start()] if end else b).strip()


def resolve(text, files, depth=4):
    chain, seen = [], set()
    while depth > 0 and re.fullmatch(r"[\w.]+", text or ""):
        short = text.split(".")[-1]
        if short in seen:
            break
        nxt = next((b for b in (prop_body(f, short) for f in files) if b), None)
        if not nxt:
            break
        seen.add(short); chain.append(short)
        text, depth = nxt, depth - 1
    return text, chain


def parts(text):
    t = re.sub(r"\bforall\b", "∀", re.sub(r"\bexists\b", "∃", text.replace("->", "→")))
    items, stack, cur = [], [], ""
    close = {"(": ")", "[": "]", "{": "}", "⟨": "⟩"}
    for c in t:
        top = not stack
        if c in close:
            stack.append(c)
        elif stack and close[stack[-1]] == c:
            stack.pop(); top = not stack
        if top:
            if c in ",:→":
                if cur.strip():
                    items.append(cur.strip())
                cur = ""; items.append(c); continue
            if c in close and cur.strip() and (cur.strip() in ("∀", "∃") or cur.strip()[0] in "([{⟨"):
                items.append(cur.strip()); cur = ""
        cur += c
    if cur.strip():
        items.append(cur.strip())
    last = max([i for i, x in enumerate(items) if x in (",", ":", "→")], default=-1)
    head, concl = items[:last], (items[-1] if last >= 0 else "")
    hyps, i = [], 0
    while i < len(head):
        s = head[i]
        if s in (",", ":", "→"):
            i += 1; continue
        s = re.sub(r"^[∀∃]\s*", "", s).strip()
        named = s and s[0] not in "([{⟨" and i + 1 < len(head) and head[i + 1] == ":"
        if s and not named and s[0] in "([{⟨":
            inner = s[1:-1]
            hyps.append(re.sub(r"^[\w.'⟨⟩_]+\s*:\s*", "", inner) if re.match(r"^[\w.'⟨⟩_]+\s*:", inner) else inner)
        elif s and not named:
            hyps.append(s)
        i += 1
    clean = lambda x: re.sub(r"\s+", " ", x).strip()
    return [clean(x) for x in hyps if clean(x)], clean(concl)


def compare(up, us):
    hu, hs = parts(up), parts(us)
    cu, cs = collections.Counter(hu[0]), collections.Counter(hs[0])
    same = cu == cs and hu[1] == hs[1]
    return {"same_text": same, "only_upstream": sorted((cu - cs).elements()), "only_ours": sorted((cs - cu).elements()),
            "upstream_conclusion": hu[1], "ours_conclusion": hs[1]}


def statement_aid(res, a, files, dirs):
    """The reviewer aid; returns False only when --statement-gate makes it part of the gate and it differs."""
    if not a.upstream:
        return True
    search = files + [f for m in a.module for f in [module_file(dirs, m)] if f]
    up = statement(a.upstream, a.upstream_name or "") if os.path.isfile(a.upstream) else None
    hit = next(((f, s) for f in search for s in [statement(f, a.ours_name or "")] if s is not None), None)
    if up is None or hit is None:
        res["statement_aid"] = {"same_text": False, "why": "declaration not found (upstream %s, ours %s)" % (up is not None, hit is not None)}
    else:
        us, chain = resolve(hit[1], search)
        if us.strip() == "Prop" and a.ours_name:
            us, chain = resolve(a.ours_name, search)
        res["statement_aid"] = dict(compare(up, us), resolved_via=chain)
    return res["statement_aid"]["same_text"] or not a.statement_gate


# ---- the gate -----------------------------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=".")
    ap.add_argument("--module", action="append", default=[])
    ap.add_argument("--theorem", action="append", default=[])
    ap.add_argument("--file", action="append", default=[], help="extra Lean files to scan")
    ap.add_argument("--bridge", help="MODULE:THEOREM of the kernel-checked upstream bridge (needs --bridge-target)")
    ap.add_argument("--bridge-target", help="the upstream theorem the bridge theorem must prove, e.g. Upstream.erdos_N; "
                    "compared by kernel definitional equality of the two types")
    ap.add_argument("--bridge-refutes", action="store_true", help="the bridge proves the negation of the target")
    ap.add_argument("--upstream-prefix", action="append", default=[], metavar="MODULE_PREFIX",
                    help="local modules that are a copy of the pinned upstream (not scanned; the target may come from them)")
    ap.add_argument("--accept-flagged", metavar="REASON", help="a person has read every flagged item; record why it is fine")
    ap.add_argument("--allow-set-option", action="append", default=None)
    ap.add_argument("--upstream"); ap.add_argument("--upstream-name"); ap.add_argument("--ours-name")
    ap.add_argument("--statement-gate", action="store_true", help="make the textual statement diff part of the gate")
    ap.add_argument("--no-build", action="store_true", help="source scan only: a pre-filter, never a gate result")
    ap.add_argument("--timeout", type=int, default=3600)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    root = os.path.realpath(a.root)
    allowed = set(a.allow_set_option if a.allow_set_option is not None else DEFAULT_SET_OPTIONS)
    res, ok = {}, True

    bridge_mod = bridge_thm = None
    if a.bridge:
        if ":" not in a.bridge:
            ap.error("--bridge takes MODULE:THEOREM")
        bridge_mod, bridge_thm = a.bridge.split(":", 1)
        if not a.bridge_target:
            ap.error("--bridge needs --bridge-target UPSTREAM_DECL: without it nothing checks that the bridge "
                     "theorem states the upstream declaration")
    if a.no_build and (a.bridge or a.theorem):
        ap.error("--no-build checks sources only; it cannot be combined with --theorem or --bridge")
    if not (a.module or a.file or a.bridge):
        ap.error("nothing to check: give --module (and --theorem), --bridge or --file")
    if a.theorem and not a.module:
        ap.error("--theorem needs the --module that declares it")
    modules = list(dict.fromkeys(a.module + ([bridge_mod] if bridge_mod else [])))

    lake = find_lake()
    NO_LAKE = "not checked: lake not found (PATH, LEAN_GATE_LAKE, ELAN_HOME, ~/.elan)"
    tc = Toolchain(lake, root, min(a.timeout, 600)) if lake else None

    # 0. heuristic source scan
    dirs = source_dirs(root, tc)
    start = list(dict.fromkeys([os.path.abspath(f) for f in a.file] + [f for m in modules for f in module_files(dirs, m)]))
    missing = [m for m in modules if not module_files(dirs, m)]
    files, upstream_files, import_problems = local_closure(root, start, dirs, tc, a.upstream_prefix)
    banned, flagged = scan(files, allowed, root)
    lb, lf = scan_lakefiles(root)
    banned += lb + ["no Lean file found for module %s" % m for m in missing]
    flagged += lf + import_problems
    res["source_scan"] = {"files": [os.path.relpath(f, root) for f in files], "upstream_not_scanned": [os.path.relpath(f, root) for f in upstream_files],
                          "banned": banned, "flagged": flagged, "accepted": a.accept_flagged}
    ok &= not banned and (not flagged or bool(a.accept_flagged))

    ok &= statement_aid(res, a, files, dirs)
    if a.no_build:
        res["ok"] = bool(ok)
        return report(res, a, ok, bridge_thm)

    # 1. build
    local_mods = sorted({n for n in (module_name(dirs, f) for f in files + upstream_files) if n} | set(modules))
    if not tc or not tc.ok:
        why = NO_LAKE if not lake else "not checked: %s" % tc.why
        res["build"] = {"ok": False, "errors": [why], "modules": modules}
        ok = False
    else:
        # the project's modules first, then the bridge, so that a broken bridge still lets the theorems be audited
        for key, mods in (("build", a.module), ("bridge_build", [bridge_mod] if bridge_mod and bridge_mod not in a.module else [])):
            if not mods:
                continue
            rc, log = run([lake, "build"] + mods, root, a.timeout)
            errs = lean_errors(log)
            res[key] = {"ok": rc == 0 and not errs, "errors": errs[:30] or ([log[-800:]] if rc else []), "modules": mods}
            ok &= res[key]["ok"]
    if "build" not in res:
        res["build"] = {"ok": True, "errors": [], "modules": []}

    built = res["build"]["ok"]
    bridge_built = built and res.get("bridge_build", {"ok": True})["ok"]
    # 2. pinned packages
    if built:
        probs = check_pins(root)
        res["pins"] = {"ok": not probs, "problems": probs}
        ok &= not probs
    # 3. kernel replay
    if built:
        if not os.access(tc.leanchecker, os.X_OK):
            res["replay"] = {"ok": False, "modules": local_mods, "errors": ["not checked: no leanchecker in the toolchain (%s); "
                                                                         "the gate cannot replay the kernel and fails" % tc.sysroot]}
        else:
            env = dict(tc.plain_env(), LEAN_PATH=tc.env.get("LEAN_PATH", ""))
            have = [m for m in local_mods if any(os.path.isfile(os.path.join(d, *m.split(".")) + ".olean")
                                                 for d in tc.env.get("LEAN_PATH", "").split(os.pathsep) if d)]
            rc, log = run([tc.leanchecker] + have, root, a.timeout, env=env) if have else (1, "no built module to replay")
            res["replay"] = {"ok": rc == 0, "modules": have, "errors": [] if rc == 0 else log.strip().splitlines()[-12:]}
        ok &= res["replay"]["ok"]
    # 4. out-of-band axiom audit and bridge
    thms = list(dict.fromkeys(a.theorem + ([bridge_thm] if bridge_thm else [])))
    if thms or bridge_thm:
        if not built:
            res["axioms"] = {th: {"ok": False, "axioms": None, "why": "not checked: build failed or lake missing"} for th in thms}
            if bridge_thm:
                res["bridge_target"] = {"ok": False, "why": "not checked", "target": a.bridge_target, "refutes": a.bridge_refutes}
        else:
            own = [m for m in local_mods if not any(m == p or m.startswith(p + ".") for p in a.upstream_prefix)]
            if not bridge_built:  # audit the theorems alone; the bridge cannot be checked
                thms = [t for t in thms if t != bridge_thm or t in a.theorem]
            per, br, err = audit(tc, root, modules if bridge_built else a.module, thms, bridge_thm if bridge_built else None,
                                 a.bridge_target, a.bridge_refutes, own, a.timeout,
                                 uses=[t for t in a.theorem if t != bridge_thm] if bridge_built else ())
            if bridge_thm and not bridge_built:
                per[bridge_thm] = {"ok": False, "axioms": None, "why": "not checked: the bridge did not build"}
                br = {"ok": False, "why": "not checked: the bridge did not build", "target": a.bridge_target, "refutes": a.bridge_refutes}
            res["axioms"] = per
            if err:
                res["audit_error"] = err
                ok = False
            if bridge_thm:
                res["bridge_target"] = br
        ok &= all(v["ok"] for v in res["axioms"].values())
        if bridge_thm:
            ok &= bool(res["bridge_target"] and res["bridge_target"]["ok"])
    if bridge_thm:
        good = bridge_built and res.get("replay", {}).get("ok") and res["axioms"].get(bridge_thm, {}).get("ok") and res["bridge_target"]["ok"]
        res["fidelity"] = "kernel-checked" if good else "bridge FAILED: see the lines above"
    else:
        res["fidelity"] = "not kernel-checked (no --bridge)"

    res["ok"] = bool(ok)
    return report(res, a, ok, bridge_thm)


def report(res, a, ok, bridge_thm):
    if a.json:
        print(json.dumps(res, indent=1))
        return 0 if ok else 1
    sc = res["source_scan"]
    print("%s source scan (heuristic pre-filter; %d files, local imports included%s)" % (
        "PASS" if not sc["banned"] and (not sc["flagged"] or sc["accepted"]) else "FAIL", len(sc["files"]),
        "; upstream (--upstream-prefix) not scanned: %s" % ", ".join(sc["upstream_not_scanned"]) if sc["upstream_not_scanned"] else ""))
    for b in sc["banned"][:40]:
        print("    banned: " + b)
    for b in sc["flagged"][:40]:
        print("    %s: %s" % ("flagged, accepted" if sc["accepted"] else "flagged, needs a person", b))
    if sc["flagged"]:
        print("    " + ("accepted by a person: %s" % sc["accepted"] if sc["accepted"] else
                         "read the flagged lines; if they are fine, rerun with --accept-flagged REASON"))
    for key in ("build", "bridge_build"):
        b = res.get(key)
        if b and b["modules"] or (b and not b["ok"]):
            print("%s lake build %s" % ("PASS" if b["ok"] else "FAIL", " ".join(b["modules"])))
            for e in b["errors"][:12]:
                print("    " + e[:300])
    p = res.get("pins")
    if p:
        print("%s pinned packages (lake-manifest.json)" % ("PASS" if p["ok"] else "FAIL"))
        for e in p["problems"][:12]:
            print("    " + e)
    r = res.get("replay")
    if r:
        print("%s kernel replay (leanchecker) %s" % ("PASS" if r["ok"] else "FAIL", " ".join(r["modules"])))
        for e in r["errors"][:12]:
            print("    " + e[:300])
    for th, v in res.get("axioms", {}).items():
        print("%s axioms %s: %s (out-of-band audit)%s" % ("PASS" if v["ok"] else "FAIL", th, v.get("axioms"),
                                                         "" if v["ok"] else " (%s)" % v.get("why")))
    if res.get("audit_error"):
        print("FAIL axiom audit: " + res["audit_error"])
    bt = res.get("bridge_target")
    if bt:
        if bt["ok"]:
            print("PASS bridge target: %s states %s%s (kernel definitional equality; target declared in %s)" % (
                bridge_thm, "¬ " if bt["refutes"] else "", bt["target"], bt["module"]))
            if bt.get("uses"):
                print("PASS bridge proof uses %s (reached through its dependencies; this does not show that it is needed)" % ", ".join(bt["uses"]))
        else:
            print("FAIL bridge target: %s" % bt.get("why"))
    if not a.no_build:
        print("%s statement fidelity: %s" % ("INFO" if not bridge_thm else ("PASS" if res["fidelity"] == "kernel-checked" else "FAIL"), res["fidelity"]))
    st = res.get("statement_aid")
    if st:
        tag = ("PASS" if st["same_text"] else "FAIL") if a.statement_gate else "AID "
        print("%s statement text diff (reviewer aid, regex comparison, not a proof): %s" % (tag, "same hypotheses and conclusion" if st["same_text"] else st.get("why", "differs")))
        for label, key in (("only in upstream", "only_upstream"), ("only in ours", "only_ours")):
            for x in st.get(key, [])[:20]:
                print("    %s: %s" % (label, x[:300]))
        if not st["same_text"] and "upstream_conclusion" in st and st["upstream_conclusion"] != st["ours_conclusion"]:
            print("    conclusion upstream: %s\n    conclusion ours:     %s" % (st["upstream_conclusion"][:300], st["ours_conclusion"][:300]))
    if a.no_build:
        print("RESULT:", "SCAN ONLY: nothing banned found (build, kernel replay, axiom audit and bridge not run; "
              "not a gate result)" if ok else "FAIL")
    else:
        print("RESULT:", ("PASS" + (" (flagged items accepted: %s)" % sc["accepted"] if sc["flagged"] else "")) if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
