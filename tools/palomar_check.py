#!/usr/bin/env python3
"""Static preflight checker and comment-aware renamer for Palomar Registry Lean 4 packages.

  palomar_check.py check [--root DIR] [--allow-import-prefix PFX ...] [--backing-map FILE]
                         [--exclude PATTERN ...] [--max-lean-lines N] [--max-challenge-lines N]
                         [--max-challenge-bytes N] [--allow-placeholders] [--json]
  palomar_check.py check --self-test
  palomar_check.py rename --root DIR --from OLD --to NEW [--namespace NS] [--glob '*.lean']
                          [--include-comparator] [--force] [--apply]

What `check` verifies (offline, standard library only, Python 3.9+):
  1. Module headers and file limits across project `.lean` files (skipping `.git`, `.lake`,
     `__pycache__`, root `lakefile.lean`, root `upstream/`, root `runs/`, root `.jobs/`, and any
     `--exclude` patterns; skipped paths are printed in the report):
     - Every `.lean` file starts with `module` (leading plain `--` or `/- ... -/` comments allowed;
       UTF-8 BOM, `/-! ... -/`, and `/-- ... -/` rejected before `module`);
     - `import` / `public import` / `meta import` statements follow `module` directly, with no
       `/-! ... -/` module docstring before imports;
     - `omit`/`open`/`set_option`/`include ... in` precedes any `/-- ... -/` doc comment;
     - Line and byte limits (defaults: 10,000 lines per `.lean`, 1,000 lines / 100 KiB for Challenge;
       overridable via CLI flags);
     - Top-level `def main` outside a `namespace` or `public section` must be declared `public`.
  2. `comparator.json` structure (`challenge_module`, `solution_module`, `theorem_names`,
     `permitted_axioms`) and Challenge / Solution / project consistency:
     - Challenge imports only high-trust library prefixes (`Init`, `Std`, `Lean`, `Lake`, `Mathlib`,
       `Batteries`, `Aesop`, `Qq`, `ProofWidgets`, plus `--allow-import-prefix`), and never a local
       module or directory shadowing a trusted root;
     - Challenge contains zero `sorry`/`admit` outside the theorems listed in `theorem_names`
       (including uncompared helper theorems, `example`s, anonymous instances, and definitions) and
       zero `axiom` declarations;
     - Solution and project proof modules (excluding `scripts/`) contain zero `sorry`, `admit`,
       `native_decide`, `ofReduceBool`, or `axiom` declarations;
     - Every theorem in `theorem_names` is present and compared in both Challenge and Solution with
       identical normalized statement (handling repeated `... in` prefixes, `let`/`have`/`letI`/
       `haveI`/`let_fun`, strings/chars, `match ... with`, universe parameters, and `_root_.`);
     - Restated-definition differences, context differences, and backing `*_thm` differences are
       reported as warnings.
  3. `formalization.yaml` basic contract (version >= 0.4, required non-empty top-level sections
     `version`, `project` with non-empty `name`/`authors`/`license`, `sources`, `automation`,
     `review`; warns on missing recommended sections `classification`/`status`/`fidelity`/`alignment`;
     flags unfilled `<...>` placeholders while allowing `<you@example.org>` and `<https://...>`).

What `check` does NOT verify:
  Lean kernel elaboration, `lake comparator`, `leanchecker`, or second-kernel replay (`con-ron` /
  `nanoda`). Run `tools/lean_gate.py` and `lake comparator` for kernel verification.

What `rename` does:
  Replaces whole-identifier occurrences of OLD with NEW across `.lean` files using `tools/leanlex.py`
  (`blank(text)`), leaving comments, docstrings, and string literals intact, preserving line endings
  and file mode bits, skipping symlinks, excluding `Challenge`/`Solution` by default, reporting any
  skipped qualified occurrences (`Ns.OLD`), and refusing collisions with an existing NEW identifier
  unless `--force` is given. Dry-run by default; exits 1 if zero replacements match.

Exit codes: 0 pass, 1 findings / failed self-test / zero rename matches, 2 usage error.
"""
import argparse
import fnmatch
import json
import os
import re
import shutil
import stat
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from leanlex import blank  # noqa: E402

INFRA_DIRS = {".git", ".lake", "__pycache__"}
ROOT_EXCLUDED_DIRS = {"upstream", "runs", ".jobs"}
ROOT_EXCLUDED_FILES = {"lakefile.lean"}
DEFAULT_TRUSTED_ROOTS = {
    "Init", "Std", "Lean", "Lake", "Mathlib", "Batteries", "Aesop", "Qq", "ProofWidgets",
}
DEFAULT_MAX_LEAN_LINES = 10000
DEFAULT_MAX_CHALLENGE_LINES = 1000
DEFAULT_MAX_CHALLENGE_BYTES = 100 * 1024
STD_AXIOMS = {"propext", "Classical.choice", "Quot.sound"}

MODS = r"(?:(?:private|protected|public|noncomputable|partial|nonrec|meta|unsafe)\s+)*"
KINDS = r"(?:theorem|lemma|def|abbrev|structure|class|instance|inductive|opaque|axiom|example)"
ATTR = r"@\[(?:[^\[\]]|\[[^\[\]]*\])*\]\s*"
DECL_NAME_RE = r"[^\s:({\[]+(?:(?<=\.)\{[^}\n]*\})?"

# Anchored linear-time matchers used per line in parse_declarations (zero cross-prefix backtracking).
ONE_IN_ANCHORED_RE = re.compile(
    r"((?:open|set_option|namespace|section|universe|variable|include|omit)[ \t]+"
    r"(?:(?!\bin\b)[^\n])*?\bin)[ \t]+"
)
DECL_AFTER_IN_RE = re.compile(
    r"(?:" + ATTR + r")*" + MODS + r"(" + KINDS + r")(?![\w'])(?:[ \t]+(" + DECL_NAME_RE + r"))?"
)
STOP_RE = re.compile(
    r"^[ \t]*(?:"
    r"(?:namespace|section|mutual|end|open|variable|include|omit|universe|set_option|attribute|"
    r"notation|infix|infixl|infixr|prefix|postfix|macro|macro_rules|syntax|declare_syntax_cat|"
    r"elab|elab_rules|alias|export|deriving|scoped|local|unseal|initialize|builtin_initialize)(?![\w'])|"
    r"#\w+|"
    r"(?:" + ATTR + r")*(?:(?:noncomputable|public|private|meta)\s+)*section(?![\w'])|"
    r"(?:" + ATTR + r")*" + MODS + KINDS + r"(?![\w']))",
    re.M,
)
SCOPE_RE = re.compile(
    r"^[ \t]*(?:" + ATTR + r")*((?:(?:noncomputable|public|private|meta)\s+)*)"
    r"(namespace|section|mutual|end)(?![\w'])[ \t]*([^\s]*)([^\n]*)",
    re.M,
)
CTX_CMD_RE = re.compile(r"^[ \t]*(open|variable|include|omit|set_option|universe|local[ \t]+notation)(?![\w'])", re.M)
MAIN_DEF_RE = re.compile(r"^[ \t]*(?:" + ATTR + r")*(" + MODS + r")def[ \t]+main(?![\w'.])", re.M)
IMPORT_LINE_RE = re.compile(
    r"^[ \t]*(?:(?:public|private|meta)\s+)*import[ \t]+(?:all[ \t]+)?((?:«[^»\n]*»|[\w'.])+)",
    re.M,
)
# Backtick Lean Name literals (`sorryAx, `Lean.ofReduceBool) are masked before scanning.
BACKTICK_NAME_RE = re.compile(r"`(?:«[^»\n]+»|[\w'.]+)")
PROJECT_BANNED_RE = re.compile(
    r"(?<![\w'])(?:sorry|sorryAx|native_decide|ofReduceBool)(?![\w'])|"
    r"\bdecide\s*\+\s*native\b|"
    r"(?<![\w'])admit(?![\w'])(?!\s*:)|"
    r"(?<![\w.'])axiom(?![\w'])"
)
CHALLENGE_AXIOM_RE = re.compile(r"(?<![\w.'])axiom(?![\w'])")
LOCAL_BINDERS = {"let", "have", "letI", "haveI", "let_fun"}
MODIFIER_AFTER_DOC_RE = re.compile(
    r"-/[ \t]*\n(?:[ \t]*(?:--[^\n]*)?\n)*[ \t]*(omit|open|set_option|include)\b[^\n]*\bin\b"
)
BEFORE_PIPE_ALLOW_RE = re.compile(r"[\w')\]}⟩]$")
BEFORE_PIPE_BLOCK_KW_RE = re.compile(r"(?<![\w'])(?:with|by)$")


def _is_valid_lean_ident(ident):
    if not ident:
        return False
    for seg in ident.split("."):
        if not seg:
            return False
        if seg.startswith("«") and seg.endswith("»") and len(seg) > 2 and "\n" not in seg and "»" not in seg[1:-1]:
            continue
        if not (seg[0].isalpha() or seg[0] == "_"):
            return False
        if not all(ch.isalnum() or ch in "_'!?" for ch in seg[1:]):
            return False
    return True


def _mask_backtick_names(code):
    return BACKTICK_NAME_RE.sub(lambda m: " " * len(m.group(0)), code)


def _norm(text):
    return re.sub(r"\s+", " ", text).strip()


def _unquote(name):
    return re.sub(r"«([^»]*)»", r"\1", name)


def _read_text(path):
    with open(path, encoding="utf-8", errors="strict") as fh:
        return fh.read()


def _read_bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


def _is_user_excluded(rel, excludes):
    parts = rel.split("/")
    for pat in excludes:
        pat_clean = pat.rstrip("/")
        if fnmatch.fnmatch(rel, pat_clean) or fnmatch.fnmatch(os.path.basename(rel), pat_clean):
            return True
        if "/" not in pat_clean and any(fnmatch.fnmatch(part, pat_clean) for part in parts):
            return True
    return False


def _find_lean_files(root, user_excludes):
    out = []
    skipped = []
    errs = []
    for dp, dn, fn in os.walk(root):
        is_root = os.path.realpath(dp) == os.path.realpath(root)
        kept_dirs = []
        for d in sorted(dn):
            full_d = os.path.join(dp, d)
            rel_d = os.path.relpath(full_d, root).replace(os.sep, "/")
            if d in INFRA_DIRS:
                continue
            if os.path.islink(full_d):
                skipped.append(rel_d + "/ (symlink dir)")
                continue
            if is_root and d in ROOT_EXCLUDED_DIRS:
                skipped.append(rel_d + "/")
                continue
            if _is_user_excluded(rel_d, user_excludes):
                skipped.append(rel_d + "/")
                continue
            kept_dirs.append(d)
        dn[:] = kept_dirs
        for f in sorted(fn):
            if not f.endswith(".lean"):
                continue
            full = os.path.join(dp, f)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if is_root and f in ROOT_EXCLUDED_FILES:
                skipped.append(rel)
                continue
            if _is_user_excluded(rel, user_excludes):
                skipped.append(rel)
                continue
            if os.path.islink(full) and not os.path.exists(full):
                errs.append("%s: dangling symlink" % rel)
                continue
            out.append(full)
    return out, skipped, errs


def _valid_module_name(mod_name):
    if not isinstance(mod_name, str) or not mod_name.strip():
        return False
    if "/" in mod_name or "\\" in mod_name or ".." in mod_name:
        return False
    parts = _unquote(mod_name).split(".")
    return all(bool(p) and p not in (".", "..") for p in parts)


def _module_to_path(root, mod_name):
    parts = _unquote(mod_name).split(".")
    full = os.path.realpath(os.path.join(root, *parts) + ".lean")
    root_real = os.path.realpath(root)
    if not full.startswith(root_real + os.sep):
        return None
    return os.path.join(root, *parts) + ".lean"


def _strip_line_comments_raw(text):
    """Remove `-- ...` line comments outside `/- ... -/` block comments while keeping newlines."""
    out = []
    i = 0
    n = len(text)
    depth = 0
    while i < n:
        two = text[i:i + 2]
        if depth == 0 and two == "--":
            nl = text.find("\n", i)
            i = n if nl < 0 else nl
            continue
        if two == "/-":
            depth += 1
            out.append(two)
            i += 2
            continue
        if depth > 0 and two == "-/":
            depth -= 1
            out.append(two)
            i += 2
            continue
        out.append(text[i])
        i += 1
    return "".join(out)


def _scopes_of(src):
    """Track namespace, section (including public/meta/noncomputable), mutual, and end scopes."""
    events, stack, info = [], [], {}
    scope_errs = []
    for m in SCOPE_RE.finditer(src):
        mods = (m.group(1) or "").split()
        kw, arg, rest = m.group(2), m.group(3), m.group(4)
        if kw in ("namespace", "section") and (re.match(r"\s+in\b", rest) or arg == "in"):
            continue
        line_no = src.count("\n", 0, m.start()) + 1
        if kw == "namespace":
            if not arg:
                scope_errs.append("line %d: `namespace` without name" % line_no)
                continue
            for seg in arg.split("."):
                info[len(info)] = ("namespace", seg, False)
                stack.append(len(info) - 1)
        elif kw == "section":
            is_pub = "public" in mods
            info[len(info)] = ("section", arg, is_pub)
            stack.append(len(info) - 1)
        elif kw == "mutual":
            info[len(info)] = ("mutual", "", False)
            stack.append(len(info) - 1)
        else:  # end
            if not stack:
                scope_errs.append("line %d: unmatched `end`" % line_no)
            elif arg:
                for seg in reversed(arg.split(".")):
                    if not stack:
                        scope_errs.append("line %d: unmatched `end %s`" % (line_no, arg))
                        break
                    top_kind, top_name, _ = info[stack[-1]]
                    if top_name != seg:
                        scope_errs.append(
                            "line %d: `end %s` does not match open %s `%s`"
                            % (line_no, arg, top_kind, top_name or "(anonymous)")
                        )
                        idx = next((k for k in range(len(stack) - 1, -1, -1) if info[stack[k]][1] == seg), None)
                        if idx is not None:
                            del stack[idx:]
                        break
                    stack.pop()
            else:
                top_kind, top_name, _ = info[stack[-1]]
                if top_kind == "namespace":
                    scope_errs.append(
                        "line %d: bare `end` cannot close named namespace `%s` (use `end %s`)"
                        % (line_no, top_name, top_name)
                    )
                stack.pop()
        events.append((m.start(), tuple(stack)))
    unclosed_ns = [info[i][1] for i in stack if info[i][0] == "namespace" and info[i][1]]
    return events, info, unclosed_ns, scope_errs


def _path_at(events, pos):
    path = ()
    for p, st in events:
        if p >= pos:
            break
        path = st
    return path


def check_header(text, rel, max_lean_lines=DEFAULT_MAX_LEAN_LINES):
    """Check `module` header, BOM, import ordering, doc placement, line limits, and `public` main."""
    errs = []
    if text.startswith("\ufeff"):
        errs.append("%s: UTF-8 BOM before `module` header is rejected by Lean" % rel)
        text = text[1:]

    lines = text.splitlines()
    if len(lines) > max_lean_lines:
        errs.append("%s: exceeds %d-line limit (%d lines)" % (rel, max_lean_lines, len(lines)))

    blanked = blank(text, keep_strings=False)
    toks = list(re.finditer(r"(?:«[^»\n]*»|[\w'.]+)|\S", blanked))
    if not toks or toks[0].group(0) != "module":
        errs.append("%s: missing leading `module` header" % rel)
        imports = [_unquote(m.group(1)) for m in IMPORT_LINE_RE.finditer(blanked)]
        return errs, imports

    # Before `module`, reject doc comments `/--` and module docs `/-!` (outside line comments)
    before_mod = _strip_line_comments_raw(text[:toks[0].start()])
    if "/--" in before_mod:
        errs.append("%s: doc comment `/-- ... -/` cannot appear before `module`" % rel)
    if "/-!" in before_mod:
        errs.append("%s: module docstring `/-! ... -/` must appear after `module` and imports" % rel)

    i = 1
    if i < len(toks) and toks[i].group(0) == "prelude":
        i += 1
    imports = []
    last_import_end = toks[0].end()
    while i < len(toks):
        j = i
        while j < len(toks) and toks[j].group(0) in ("public", "private", "meta"):
            j += 1
        if j >= len(toks) or toks[j].group(0) != "import":
            break
        j += 1
        if j < len(toks) and toks[j].group(0) == "all":
            j += 1
        if j >= len(toks):
            errs.append("%s: incomplete import directive" % rel)
            break
        imports.append(_unquote(toks[j].group(0)))
        last_import_end = toks[j].end()
        i = j + 1

    if imports:
        header_raw = _strip_line_comments_raw(text[toks[0].end():last_import_end])
        if "/-!" in header_raw:
            errs.append("%s: module docstring `/-! ... -/` must appear after imports, not before" % rel)

    for m in IMPORT_LINE_RE.finditer(blanked, pos=last_import_end):
        line_no = blanked.count("\n", 0, m.start()) + 1
        errs.append("%s:%d: import appears after header ended (move imports immediately after `module`)" % (rel, line_no))
        break

    # Reject `omit`/`open`/`set_option`/`include ... in` placed after a doc comment (even across blank lines)
    for m in MODIFIER_AFTER_DOC_RE.finditer(text):
        opener = text.rfind("/-", 0, m.start())
        if opener != -1 and text[opener:opener + 3] == "/--":
            line_no = text.count("\n", 0, m.end()) + 1
            errs.append("%s:%d: `%s ... in` must appear before the doc comment, not after it" % (rel, line_no, m.group(1)))

    # Top-level `def main` outside a namespace or public section must be declared `public`
    events, info, _, _ = _scopes_of(blanked)
    for m in MAIN_DEF_RE.finditer(blanked):
        path = _path_at(events, m.start())
        in_namespace = any(info[idx][0] == "namespace" for idx in path)
        in_public_section = any(info[idx][0] == "section" and info[idx][2] for idx in path)
        if in_namespace or in_public_section:
            continue
        mods = (m.group(1) or "").split()
        if "public" not in mods:
            line_no = blanked.count("\n", 0, m.start()) + 1
            errs.append("%s:%d: `main` must be declared `public` under the Lean module system" % (rel, line_no))

    return errs, imports


def _extract_in_prefixes(raw_text, decl_start):
    """Extract `open/omit/include/set_option ... in` prefixes directly above a declaration across doc comments."""
    before = raw_text[:decl_start].rstrip("\n").split("\n")
    while before:
        last = before[-1].strip()
        if not last or last.startswith("--"):
            before.pop()
            continue
        if last.endswith("-/"):
            depth = 0
            while before:
                line = before.pop()
                depth += line.count("-/") - line.count("/-")
                if depth <= 0:
                    break
            continue
        break

    prefixes = []
    while before:
        s = before[-1].strip()
        if not s:
            before.pop()
            continue
        if re.search(r"\bin$", s):
            acc = [before.pop().strip()]
            while not re.match(r"^(?:open|omit|include|set_option)\b", acc[0]) and before:
                prev = before.pop().strip()
                if not prev:
                    break
                acc.insert(0, prev)
            joined = _norm(" ".join(acc))
            if re.match(r"^(?:open|omit|include|set_option)\b.*\bin$", joined):
                prefixes.insert(0, joined)
                continue
            break
        break
    return prefixes


def _split_decl_name_and_univ(raw_token):
    """Split `Demo.main.{u, v}` -> (`Demo.main`, `.{u, v}`)."""
    idx = raw_token.find(".{")
    if idx != -1:
        return _unquote(raw_token[:idx]), raw_token[idx:]
    return _unquote(raw_token), ""


def _has_top_level_arrow(line):
    """Return True if `=>` appears at bracket depth 0 of `line`."""
    depth = 0
    opens, closes = "([{⟨", ")]}⟩"
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch in opens:
            depth += 1
            i += 1
        elif ch in closes:
            depth = max(depth - 1, 0)
            i += 1
        elif depth == 0 and line.startswith("=>", i):
            return True
        else:
            i += 1
    return False


def _strip_leading_attrs_and_mods(chunk_keep, chunk_code):
    """Strip leading attributes and modifiers, returning (keep_tail, code_tail)."""
    pos = 0
    n = len(chunk_code)
    while pos < n and chunk_code[pos].isspace():
        pos += 1
    while True:
        m_attr = re.match(ATTR, chunk_code[pos:])
        if m_attr:
            pos += m_attr.end()
            while pos < n and chunk_code[pos].isspace():
                pos += 1
            continue
        break
    m_mod = re.match(MODS, chunk_code[pos:])
    if m_mod:
        pos += m_mod.end()
    return chunk_keep[pos:], chunk_code[pos:]


def _split_theorem_statement(chunk_keep, chunk_code):
    """Split a theorem/lemma chunk into (normalized_statement, proof_body).

    Computes bracket depth and `:=` / equation-arm cuts on `chunk_code` (strings and chars blanked,
    exact same character offsets as `chunk_keep`), then slices `chunk_keep`.
    """
    if len(chunk_keep) != len(chunk_code):
        raise ValueError("internal length mismatch between keep-strings and blanked chunks")

    keep_rest, code_rest = _strip_leading_attrs_and_mods(chunk_keep, chunk_code)
    m_head = re.match(r"(?:theorem|lemma)[ \t]+(" + DECL_NAME_RE + r")", code_rest)
    if not m_head:
        return _norm(keep_rest), ""

    _, univ_suffix = _split_decl_name_and_univ(m_head.group(1))
    code_tail = code_rest[m_head.end():]
    keep_tail = keep_rest[m_head.end():]

    depth = 0
    opens, closes = "([{⟨", ")]}⟩"
    in_local_bind = False
    in_match_expr = False
    cut = -1
    i = 0
    m_len = len(code_tail)
    while i < m_len:
        ch = code_tail[i]
        if ch in opens:
            depth += 1
            i += 1
        elif ch in closes:
            depth = max(depth - 1, 0)
            i += 1
        elif depth == 0 and code_tail.startswith(":=", i):
            if in_local_bind:
                in_local_bind = False
                i += 2
            else:
                cut = i
                break
        elif depth == 0 and ch == "\n":
            j = i + 1
            while j < m_len and code_tail[j] in " \t":
                j += 1
            before_nl = code_tail[:i].rstrip()
            if j < m_len and code_tail[j] == "|" and not code_tail.startswith("||", j):
                nl = code_tail.find("\n", j)
                line = code_tail[j:m_len if nl < 0 else nl]
                # Only treat `| pat =>` as an equation-compiler proof arm if:
                # (a) we are not inside a depth-0 `match ... with` expression in the statement,
                # (b) text before newline ends with a word char or closing bracket (and not `with`/`by`), AND
                # (c) `=>` occurs at bracket depth 0 on that line (not inside `(fun z => z)`).
                if (
                    not in_match_expr
                    and BEFORE_PIPE_ALLOW_RE.search(before_nl)
                    and not BEFORE_PIPE_BLOCK_KW_RE.search(before_nl)
                    and _has_top_level_arrow(line)
                ):
                    cut = i
                    break
            elif (
                code_tail.startswith("where", j)
                and (j + 5 == m_len or not (code_tail[j + 5].isalnum() or code_tail[j + 5] in "_'"))
                and BEFORE_PIPE_ALLOW_RE.search(before_nl)
                and not BEFORE_PIPE_BLOCK_KW_RE.search(before_nl)
            ):
                cut = i
                break
            i += 1
        elif depth == 0 and (ch.isalpha() or ch == "_"):
            j = i + 1
            while j < m_len and (code_tail[j].isalnum() or code_tail[j] in "_'"):
                j += 1
            word = code_tail[i:j]
            if i == 0 or not (code_tail[i - 1].isalnum() or code_tail[i - 1] in "_'."):
                if word in LOCAL_BINDERS:
                    in_local_bind = True
                elif word == "match":
                    in_match_expr = True
            i = j
        else:
            i += 1

    if cut < 0:
        stmt = (univ_suffix + " " + keep_tail).strip() if univ_suffix else keep_tail
        return _norm(stmt), ""
    stmt = (univ_suffix + " " + keep_tail[:cut]).strip() if univ_suffix else keep_tail[:cut]
    proof_start = cut + 2 if code_tail.startswith(":=", cut) else cut
    return _norm(stmt), keep_tail[proof_start:].strip()


def _normalize_context(ctx_list):
    """Split context commands into (opened_namespaces_set, other_context_tuple)."""
    opens = set()
    others = []
    for raw in ctx_list:
        s = _norm(raw)
        m = re.match(r"^open\s+(scoped\s+)?(.+?)(?:\s+in)?$", s)
        if m:
            scoped = bool(m.group(1))
            body = m.group(2).strip()
            if "(" in body or "hiding" in body or "renaming" in body:
                opens.add(("scoped:" if scoped else "") + body)
            else:
                for tok in body.split():
                    opens.add(("scoped:" if scoped else "") + tok)
        else:
            others.append(s)
    return opens, tuple(others)


def _scan_line_declarations(blank_code):
    """Find every declaration start linearly across lines, handling 0..N same-line `... in` prefixes
    and multi-line `@[...]` attribute blocks that close on the declaration line."""
    found = []  # list of (line_start, decl_body_offset, kind, raw_name_or_None, inline_in_list)
    pos = 0
    n = len(blank_code)
    in_attr_depth = 0
    attr_start_pos = None
    while pos < n:
        nl = blank_code.find("\n", pos)
        line_end = n if nl < 0 else nl
        line = blank_code[pos:line_end]
        col = 0
        llen = len(line)
        line_anchor = pos

        if in_attr_depth > 0:
            # Consume until the multi-line `@[...]` closes on this line
            while col < llen and in_attr_depth > 0:
                if line[col] == "[":
                    in_attr_depth += 1
                elif line[col] == "]":
                    in_attr_depth -= 1
                col += 1
            if in_attr_depth > 0:
                pos = line_end + 1
                continue
            line_anchor = attr_start_pos
            attr_start_pos = None
            while col < llen and line[col] in " \t":
                col += 1
            if col >= llen:
                pos = line_end + 1
                continue
        else:
            while col < llen and line[col] in " \t":
                col += 1

        inline_in = []
        while col < llen:
            m_in = ONE_IN_ANCHORED_RE.match(line, col)
            if not m_in:
                break
            pref = _norm(m_in.group(1))
            if pref.startswith(("open ", "omit ", "include ", "set_option ")):
                inline_in.append(pref)
            col = m_in.end()

        # Check if a multi-line `@[...` opens here and stays open past EOL
        if col < llen and line.startswith("@[", col):
            d = 0
            k = col + 1
            while k < llen:
                if line[k] == "[":
                    d += 1
                elif line[k] == "]":
                    d -= 1
                    if d == 0:
                        break
                k += 1
            if d > 0:
                in_attr_depth = d
                attr_start_pos = pos
                pos = line_end + 1
                continue

        if col < llen:
            m_decl = DECL_AFTER_IN_RE.match(line, col)
            if m_decl:
                found.append((line_anchor, pos + col, m_decl.group(1), m_decl.group(2), inline_in))
        pos = line_end + 1
    return found


def parse_declarations(text):
    """Parse declarations, scopes, and context commands from a Lean source file."""
    if text.startswith("\ufeff"):
        text = text[1:]
    blank_keep = blank(text, keep_strings=True)
    blank_code = blank(text, keep_strings=False)
    if len(blank_keep) != len(blank_code) or len(blank_keep) != len(text):
        raise ValueError("lexer length mismatch while parsing Lean source")

    marks = _scan_line_declarations(blank_code)
    starts = {m[0] for m in marks}
    events, info, unclosed_ns, scope_errs = _scopes_of(blank_code)

    ctx_cmds = []
    for c in CTX_CMD_RE.finditer(blank_code):
        if c.start() in starts:
            continue
        nxt = STOP_RE.search(blank_code, c.end())
        seg_keep = blank_keep[c.start():nxt.start() if nxt else len(blank_keep)]
        seg_code = blank_code[c.start():nxt.start() if nxt else len(blank_code)]
        if re.search(r"\bin[ \t]*$", seg_code.rstrip()):
            continue
        ctx_cmds.append((c.start(), _path_at(events, c.start()), _norm(seg_keep)))

    decls = {}
    anon_idx = 0
    for idx_m, (line_start, body_start, kind, raw_tok, inline_in) in enumerate(marks):
        # End chunk at the next declaration or STOP_RE command after the declaration line
        nl = blank_code.find("\n", body_start)
        search_from = len(blank_code) if nl < 0 else nl + 1
        nxt_stop = STOP_RE.search(blank_code, search_from)
        next_decl_pos = marks[idx_m + 1][0] if idx_m + 1 < len(marks) else len(blank_code)
        end_pos = min(next_decl_pos, nxt_stop.start() if nxt_stop else len(blank_code))

        body_keep = blank_keep[body_start:end_pos]
        body_code = blank_code[body_start:end_pos]
        path = _path_at(events, line_start)
        ns_prefix = [info[i][1] for i in path if info[i][0] == "namespace" and info[i][1]]

        is_anon = not raw_tok or kind == "example"
        if is_anon:
            anon_idx += 1
            raw_name = "_anon_%s_%d" % (kind, anon_idx)
            full_name = ".".join(ns_prefix + [raw_name]) if ns_prefix else raw_name
        else:
            raw_name, _ = _split_decl_name_and_univ(raw_tok)
            if raw_name.startswith("_root_."):
                full_name = raw_name[len("_root_."):]
            elif ns_prefix:
                full_name = ".".join(ns_prefix + [raw_name])
            else:
                full_name = raw_name

        scope_ctx = [t for pos, vp, t in ctx_cmds if pos < line_start and path[:len(vp)] == vp]
        above_in = _extract_in_prefixes(text, line_start)
        ctx = scope_ctx + above_in + inline_in

        if kind in ("theorem", "lemma"):
            stmt, proof = _split_theorem_statement(body_keep, body_code)
        else:
            stripped_keep, _ = _strip_leading_attrs_and_mods(body_keep, body_code)
            stmt, proof = _norm(stripped_keep), ""

        decls[full_name] = {
            "kind": kind,
            "short_name": raw_name,
            "anonymous": is_anon,
            "statement": stmt,
            "proof": proof,
            "context": ctx,
            "raw_chunk": body_code,
            "span": (body_start, end_pos),
        }
    return decls, unclosed_ns, scope_errs


def _has_sorry(text):
    masked = _mask_backtick_names(blank(text, keep_strings=False))
    return re.search(r"(?<![\w'])(?:sorry|sorryAx)(?![\w'])|(?<![\w'])admit(?![\w'])(?!\s*:)", masked) is not None


def _strip_yaml_inline_comments(text):
    """Strip `# ...` YAML comments outside single- or double-quoted strings."""
    out_lines = []
    for line in text.splitlines():
        in_sq = False
        in_dq = False
        i = 0
        cut = len(line)
        while i < len(line):
            ch = line[i]
            if ch == "\\" and in_dq:
                i += 2
                continue
            if ch == "'" and not in_dq:
                in_sq = not in_sq
            elif ch == '"' and not in_sq:
                in_dq = not in_dq
            elif ch == "#" and not in_sq and not in_dq:
                if i == 0 or line[i - 1].isspace():
                    cut = i
                    break
            i += 1
        out_lines.append(line[:cut])
    return "\n".join(out_lines)


def _find_yaml_placeholders(text):
    """Find unfilled `<...>` template placeholders, ignoring emails, URLs, comparisons, and key crossings."""
    cleaned = _strip_yaml_inline_comments(text)
    found = []
    # Require `<` NOT preceded by an identifier character (prevents matching `k<n`, `m<n`, `s<n`).
    for m in re.finditer(r"(?<![A-Za-z0-9_])<([A-Za-z][^<>]*)>", cleaned):
        inner = m.group(1)
        if "\n\n" in inner or "\r\n\r\n" in inner:
            continue
        # Reject odd quote counts (match crossed out of a quoted scalar, e.g. `"k<n and"\nmore: >`).
        if inner.count('"') % 2 == 1:
            continue
        if re.search(r"\n[ \t]*[A-Za-z0-9_-]+\s*:", inner):
            continue
        if "@" in inner or "://" in inner:
            continue
        if "->" in inner or any(sym in inner for sym in ("∧", "∨", "≤", "≥", "≠", "→", "↔")):
            continue
        found.append(m.group(0))
    return found


def _extract_top_level_yaml_sections(text):
    """Return dict mapping top-level YAML key -> (inline_value, indented_lines)."""
    cleaned = _strip_yaml_inline_comments(text)
    sections = {}
    current = None
    for line in cleaned.splitlines():
        if not line.strip():
            if current is not None:
                sections[current][1].append("")
            continue
        if not line[0].isspace():
            m = re.match(r"^([A-Za-z0-9_-]+)\s*:(.*)$", line)
            if m:
                current = m.group(1)
                sections[current] = [m.group(2).strip(), []]
            else:
                current = None
        elif current is not None:
            sections[current][1].append(line)
    return sections


def _unquote_yaml_scalar(val):
    val = val.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
        return val[1:-1].strip()
    return val


def _parse_yaml_flow_map(inline):
    """Best-effort parser for single-line YAML flow maps such as `{name: "X", authors: ["A"]}`."""
    inner = inline.strip()[1:-1].strip()
    if not inner:
        return {}
    entries = {}
    parts = []
    cur = []
    depth = 0
    in_sq = False
    in_dq = False
    for ch in inner:
        if ch == "'" and not in_dq:
            in_sq = not in_sq
        elif ch == '"' and not in_sq:
            in_dq = not in_dq
        elif not in_sq and not in_dq:
            if ch in "[{":
                depth += 1
            elif ch in "]}":
                depth = max(depth - 1, 0)
            elif ch == "," and depth == 0:
                parts.append("".join(cur).strip())
                cur = []
                continue
        cur.append(ch)
    if cur:
        parts.append("".join(cur).strip())
    for p in parts:
        if ":" in p:
            k, v = p.split(":", 1)
            entries[_unquote_yaml_scalar(k)] = (v.strip(), [])
    return entries


def check_formalization_yaml(root, allow_placeholders=False):
    errs = []
    warnings = []
    fpath = os.path.join(root, "formalization.yaml")
    if not os.path.isfile(fpath):
        return ["missing formalization.yaml at repository root"], warnings
    try:
        text = _read_text(fpath)
    except (OSError, UnicodeDecodeError) as exc:
        return ["formalization.yaml: cannot read as UTF-8: %s" % exc], warnings

    sections = _extract_top_level_yaml_sections(text)

    for req in ("version", "project", "sources", "automation", "review"):
        if req not in sections:
            errs.append("formalization.yaml: missing required top-level key %r" % req)
        else:
            inline, body = sections[req]
            has_body = any(l.strip() for l in body)
            if (not inline or inline.lower() in ("null", "~", "{}", "[]")) and not has_body:
                errs.append("formalization.yaml: top-level key %r is empty or null" % req)

    for rec in ("classification", "status", "fidelity", "alignment"):
        if rec not in sections:
            warnings.append("formalization.yaml: recommended section %r is missing" % rec)

    if "version" in sections:
        v_raw = _unquote_yaml_scalar(sections["version"][0])
        m_ver = re.fullmatch(r"v?(\d+)\.(\d+)(?:\.\d+)?", v_raw)
        if not m_ver:
            errs.append("formalization.yaml: unrecognized schema version %r (expected v0.4 or newer)" % v_raw)
        else:
            major, minor = int(m_ver.group(1)), int(m_ver.group(2))
            if (major, minor) < (0, 4):
                errs.append("formalization.yaml: schema version %r is older than minimum v0.4" % v_raw)

    if "project" in sections:
        inline, body = sections["project"]
        direct = {}
        if inline == "{}":
            errs.append("formalization.yaml: project must define name, authors, and license")
        elif inline.startswith("{") and inline.endswith("}"):
            direct = _parse_yaml_flow_map(inline)
        else:
            non_empty = [l for l in body if l.strip()]
            if non_empty:
                base_indent = min(len(l) - len(l.lstrip(" ")) for l in non_empty)
                cur_sub = None
                for l in body:
                    if not l.strip():
                        continue
                    ind = len(l) - len(l.lstrip(" "))
                    if ind == base_indent:
                        sm = re.match(r"^([A-Za-z0-9_-]+)\s*:(.*)$", l[ind:])
                        if sm:
                            cur_sub = sm.group(1)
                            direct[cur_sub] = [sm.group(2).strip(), []]
                        else:
                            cur_sub = None
                    elif cur_sub is not None and ind > base_indent:
                        direct[cur_sub][1].append(l.strip())
        if inline != "{}" and (direct or any(l.strip() for l in body)):
            for sub in ("name", "authors", "license"):
                if sub not in direct:
                    errs.append("formalization.yaml: project.%s missing" % sub)
                    continue
                s_inline, s_body = direct[sub]
                if sub == "authors":
                    if s_inline == "[]" or (not s_inline and not s_body):
                        errs.append("formalization.yaml: project.authors must be non-empty")
                    elif s_inline.startswith("[") and s_inline.endswith("]"):
                        items = [_unquote_yaml_scalar(x) for x in s_inline[1:-1].split(",") if x.strip()]
                        if not any(items):
                            errs.append("formalization.yaml: project.authors must be non-empty")
                    elif not s_inline:
                        items = [_unquote_yaml_scalar(x[1:].strip()) for x in s_body if x.startswith("-")]
                        if not any(items):
                            errs.append("formalization.yaml: project.authors must be non-empty")
                else:
                    val = _unquote_yaml_scalar(s_inline)
                    if not val and not s_body:
                        errs.append("formalization.yaml: project.%s must be non-empty" % sub)

    if not allow_placeholders:
        placeholders = _find_yaml_placeholders(text)
        if placeholders:
            errs.append("formalization.yaml: unfilled template placeholder %r" % placeholders[0])

    return errs, warnings


def _is_trusted_import(imp, trusted_prefixes, root):
    parts = _unquote(imp).split(".")
    if os.path.isfile(os.path.join(root, *parts) + ".lean") or os.path.isdir(os.path.join(root, *parts)):
        return False
    for pfx in trusted_prefixes:
        if imp == pfx or imp.startswith(pfx + "."):
            return True
    return False


def check_repo(
    root,
    allow_import_prefixes=None,
    backing_map=None,
    allow_placeholders=False,
    excludes=None,
    max_lean_lines=DEFAULT_MAX_LEAN_LINES,
    max_challenge_lines=DEFAULT_MAX_CHALLENGE_LINES,
    max_challenge_bytes=DEFAULT_MAX_CHALLENGE_BYTES,
):
    root = os.path.abspath(root)
    errs = []
    warnings = []
    trusted_prefixes = set(DEFAULT_TRUSTED_ROOTS) | set(allow_import_prefixes or [])
    user_excludes = list(excludes or [])

    lean_files, skipped_files, scan_errs = _find_lean_files(root, user_excludes)
    errs.extend(scan_errs)
    if not lean_files:
        return {
            "ok": False,
            "errors": errs + ["no .lean files found under %s" % root],
            "warnings": warnings,
            "checked_files": 0,
            "skipped_files": skipped_files,
            "compared_theorems": 0,
            "backing_checked": 0,
            "not_checked": "Lean kernel elaboration, lake comparator, and second-kernel replay",
        }

    imports_by_rel = {}
    texts_by_path = {}
    for fpath in lean_files:
        rel = os.path.relpath(fpath, root).replace(os.sep, "/")
        try:
            text = _read_text(fpath)
        except (OSError, UnicodeDecodeError) as exc:
            errs.append("%s: cannot read as UTF-8: %s" % (rel, exc))
            continue
        texts_by_path[fpath] = text
        h_errs, imps = check_header(text, rel, max_lean_lines=max_lean_lines)
        errs.extend(h_errs)
        imports_by_rel[rel] = imps

    comp_path = os.path.join(root, "comparator.json")
    if not os.path.isfile(comp_path):
        errs.append("missing comparator.json at repository root")
        y_errs, y_warns = check_formalization_yaml(root, allow_placeholders=allow_placeholders)
        errs.extend(y_errs)
        warnings.extend(y_warns)
        return {
            "ok": False,
            "errors": errs,
            "warnings": warnings,
            "checked_files": len(lean_files),
            "skipped_files": skipped_files,
            "compared_theorems": 0,
            "backing_checked": 0,
            "not_checked": "Lean kernel elaboration, lake comparator, and second-kernel replay",
        }

    try:
        comp = json.loads(_read_text(comp_path))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        errs.append("comparator.json: invalid JSON: %s" % exc)
        return {
            "ok": False,
            "errors": errs,
            "warnings": warnings,
            "checked_files": len(lean_files),
            "skipped_files": skipped_files,
            "compared_theorems": 0,
            "backing_checked": 0,
            "not_checked": "Lean kernel elaboration, lake comparator, and second-kernel replay",
        }

    if not isinstance(comp, dict):
        errs.append("comparator.json: root must be a JSON object")
        return {
            "ok": False,
            "errors": errs,
            "warnings": warnings,
            "checked_files": len(lean_files),
            "skipped_files": skipped_files,
            "compared_theorems": 0,
            "backing_checked": 0,
            "not_checked": "Lean kernel elaboration, lake comparator, and second-kernel replay",
        }

    chal_mod = comp.get("challenge_module")
    sol_mod = comp.get("solution_module")
    thm_names = comp.get("theorem_names")
    perm_axioms = comp.get("permitted_axioms")

    if not _valid_module_name(chal_mod):
        errs.append("comparator.json: missing or invalid challenge_module %r" % (chal_mod,))
        chal_mod = None
    if not _valid_module_name(sol_mod):
        errs.append("comparator.json: missing or invalid solution_module %r" % (sol_mod,))
        sol_mod = None
    if chal_mod and sol_mod and chal_mod == sol_mod:
        errs.append("comparator.json: challenge_module and solution_module must be distinct (%r)" % chal_mod)
    if not isinstance(thm_names, list) or not thm_names or not all(isinstance(t, str) and t.strip() for t in thm_names):
        errs.append("comparator.json: theorem_names must be a non-empty list of strings")
        thm_names = []
    if not isinstance(perm_axioms, list) or not all(isinstance(a, str) for a in perm_axioms):
        errs.append("comparator.json: permitted_axioms must be a list of strings")
    else:
        non_std = sorted(set(perm_axioms) - STD_AXIOMS)
        if non_std:
            errs.append("comparator.json: non-standard permitted_axioms: %s" % ", ".join(non_std))

    chal_path = _module_to_path(root, chal_mod) if chal_mod else None
    sol_path = _module_to_path(root, sol_mod) if sol_mod else None

    if chal_mod and (not chal_path or not os.path.isfile(chal_path)):
        errs.append("comparator.json: challenge module file not found for %r" % chal_mod)
        chal_path = None
    if sol_mod and (not sol_path or not os.path.isfile(sol_path)):
        errs.append("comparator.json: solution module file not found for %r" % sol_mod)
        sol_path = None

    chal_loaded = False
    sol_loaded = False
    chal_decls, sol_decls = {}, {}
    compared_set = set(thm_names)

    if chal_path:
        chal_rel = os.path.relpath(chal_path, root).replace(os.sep, "/")
        if chal_path not in texts_by_path:
            errs.append("comparator.json: challenge module %s was excluded or unreadable" % chal_rel)
        else:
            chal_loaded = True
            chal_bytes = _read_bytes(chal_path)
            chal_text = texts_by_path[chal_path]
            if len(chal_bytes) > max_challenge_bytes:
                errs.append("%s: exceeds %d-byte Challenge size limit (%d bytes)" % (chal_rel, max_challenge_bytes, len(chal_bytes)))
            if len(chal_text.splitlines()) > max_challenge_lines:
                errs.append("%s: exceeds %d-line Challenge limit (%d lines)" % (chal_rel, max_challenge_lines, len(chal_text.splitlines())))
            for imp in imports_by_rel.get(chal_rel, []):
                if not _is_trusted_import(imp, trusted_prefixes, root):
                    errs.append("%s: untrusted import %r (Challenge may import only high-trust libraries, not local modules)" % (chal_rel, imp))
            try:
                chal_decls, unclosed_ns, scope_errs = parse_declarations(chal_text)
            except ValueError as exc:
                errs.append("%s: %s" % (chal_rel, exc))
                unclosed_ns, scope_errs = [], []
            for se in scope_errs:
                errs.append("%s: %s" % (chal_rel, se))
            if unclosed_ns:
                warnings.append("%s: unclosed namespace(s) at EOF: %s" % (chal_rel, ", ".join(unclosed_ns)))
            chal_code = blank(chal_text[1:] if chal_text.startswith("\ufeff") else chal_text, keep_strings=False)
            if CHALLENGE_AXIOM_RE.search(_mask_backtick_names(chal_code)):
                errs.append("%s: Challenge module declares an `axiom`" % chal_rel)
            # Only theorems listed in `theorem_names` may contain `sorry` in Challenge.lean (n11 + r2).
            # Mask the chunks of compared theorems, then scan the entire remainder of Challenge.lean.
            masked_chars = list(chal_code)
            for dname, info in chal_decls.items():
                if dname in compared_set and info["kind"] in ("theorem", "lemma"):
                    s_pos, e_pos = info["span"]
                    for k in range(s_pos, min(e_pos, len(masked_chars))):
                        if masked_chars[k] != "\n":
                            masked_chars[k] = " "
                elif dname not in compared_set and _has_sorry(info["raw_chunk"]):
                    errs.append("%s: declaration %s (not in theorem_names) contains `sorry`" % (chal_rel, dname))
            remainder_code = "".join(masked_chars)
            m_rem = re.search(
                r"(?<![\w'])(?:sorry|sorryAx)(?![\w'])|(?<![\w'])admit(?![\w'])(?!\s*:)",
                _mask_backtick_names(remainder_code),
            )
            if m_rem and not any("contains `sorry`" in e for e in errs):
                line_no = remainder_code.count("\n", 0, m_rem.start()) + 1
                errs.append("%s:%d: Challenge contains `%s` outside listed theorem_names" % (chal_rel, line_no, m_rem.group(0)))

    if sol_path:
        sol_rel = os.path.relpath(sol_path, root).replace(os.sep, "/")
        if sol_path not in texts_by_path:
            errs.append("comparator.json: solution module %s was excluded or unreadable" % sol_rel)
        else:
            sol_loaded = True
            sol_text = texts_by_path[sol_path]
            try:
                sol_decls, unclosed_ns, scope_errs = parse_declarations(sol_text)
            except ValueError as exc:
                errs.append("%s: %s" % (sol_rel, exc))
                unclosed_ns, scope_errs = [], []
            for se in scope_errs:
                errs.append("%s: %s" % (sol_rel, se))
            if unclosed_ns:
                warnings.append("%s: unclosed namespace(s) at EOF: %s" % (sol_rel, ", ".join(unclosed_ns)))
            sol_code = blank(sol_text[1:] if sol_text.startswith("\ufeff") else sol_text, keep_strings=False)
            m_ban = PROJECT_BANNED_RE.search(_mask_backtick_names(sol_code))
            if m_ban:
                errs.append("%s: Solution module contains banned construct %r" % (sol_rel, m_ban.group(0)))

    # Index backing declarations & definitions from project proof modules; scan non-scripts/ files
    backing_decls = {}
    project_defs = {}
    for fpath in lean_files:
        if fpath in (chal_path, sol_path) or fpath not in texts_by_path:
            continue
        rel = os.path.relpath(fpath, root).replace(os.sep, "/")
        ptext = texts_by_path[fpath]
        pcode = blank(ptext[1:] if ptext.startswith("\ufeff") else ptext, keep_strings=False)
        # Exempt only standalone audit scripts under `scripts/` from the banned-construct scan (n5)
        if not rel.startswith("scripts/"):
            m_ban = PROJECT_BANNED_RE.search(_mask_backtick_names(pcode))
            if m_ban:
                errs.append("%s: proof module contains banned construct %r" % (rel, m_ban.group(0)))
        try:
            pdecls, _, p_scope_errs = parse_declarations(ptext)
        except ValueError as exc:
            errs.append("%s: %s" % (rel, exc))
            continue
        for se in p_scope_errs:
            warnings.append("%s: %s" % (rel, se))
        for dname, info in pdecls.items():
            backing_decls[dname] = (rel, info)
            if not info["anonymous"] and info["kind"] in ("def", "abbrev", "structure", "inductive"):
                project_defs[dname] = (rel, info)

    # Restated definitions in Challenge vs project modules -> warnings only (N4)
    for dname, cinfo in chal_decls.items():
        if not cinfo["anonymous"] and cinfo["kind"] in ("def", "abbrev", "structure", "inductive") and dname in project_defs:
            prel, pinfo = project_defs[dname]
            if cinfo["statement"] != pinfo["statement"]:
                warnings.append("restated definition %r in Challenge differs from %s" % (dname, prel))

    compared_count = 0
    backing_checked = 0
    if chal_loaded and sol_loaded:
        for tname in thm_names:
            c_info = chal_decls.get(tname)
            s_info = sol_decls.get(tname)
            if not c_info or c_info["kind"] not in ("theorem", "lemma"):
                errs.append("Challenge missing compared theorem %r" % tname)
                continue
            if not _has_sorry(c_info["proof"]):
                warnings.append("Challenge theorem %r does not use `sorry`" % tname)
            if not s_info or s_info["kind"] not in ("theorem", "lemma"):
                errs.append("Solution missing compared theorem %r" % tname)
                continue
            compared_count += 1
            if c_info["statement"] != s_info["statement"]:
                errs.append(
                    "statement mismatch between Challenge and Solution for %r:\n  Challenge: %s\n  Solution:  %s"
                    % (tname, c_info["statement"][:200], s_info["statement"][:200])
                )

            c_opens, c_other = _normalize_context(c_info["context"])
            s_opens, s_other = _normalize_context(s_info["context"])
            if c_opens != s_opens:
                warnings.append(
                    "open-namespace context differs between Challenge and Solution for %r: %s vs %s"
                    % (tname, sorted(c_opens), sorted(s_opens))
                )
            if c_other != s_other:
                warnings.append(
                    "context (variable/omit/include/option) differs between Challenge and Solution for %r: %s vs %s"
                    % (tname, list(c_other), list(s_other))
                )

            bname = (backing_map or {}).get(tname)
            if not bname and (tname + "_thm") in backing_decls:
                bname = tname + "_thm"
            if not bname:
                warnings.append("no backing declaration found for compared theorem %r (expected %s_thm or --backing-map)" % (tname, tname))
            elif bname not in backing_decls:
                errs.append("mapped backing theorem %r for %r not found in project modules" % (bname, tname))
            else:
                backing_checked += 1
                brel, b_info = backing_decls[bname]
                if b_info["statement"] != c_info["statement"]:
                    warnings.append("backing theorem %s (%s) statement text differs from Challenge for %r" % (bname, brel, tname))
                b_opens, b_other = _normalize_context(b_info["context"])
                if b_opens != c_opens or b_other != c_other:
                    warnings.append("backing theorem %s (%s) context differs from Challenge for %r" % (bname, brel, tname))

    y_errs, y_warns = check_formalization_yaml(root, allow_placeholders=allow_placeholders)
    errs.extend(y_errs)
    warnings.extend(y_warns)

    return {
        "ok": len(errs) == 0,
        "errors": errs,
        "warnings": warnings,
        "checked_files": len(lean_files),
        "skipped_files": skipped_files,
        "compared_theorems": compared_count,
        "backing_checked": backing_checked,
        "not_checked": "Lean kernel elaboration, lake comparator, and second-kernel replay",
    }


def comment_aware_rename(text, old_ident, new_ident, namespace=None):
    """Replace whole-identifier occurrences of `old_ident` with `new_ident` outside comments and strings.

    Returns (updated_text, count, skipped_qualified_list) where skipped_qualified_list holds
    `(line_no, matched_text)` for qualified `.OLD` occurrences skipped when `old_ident` is unqualified.
    When `namespace` is given for an unqualified `old_ident`, also renames `NS.old_ident` and `_root_.NS.old_ident`.
    """
    blanked = blank(text, keep_strings=False)
    if len(blanked) != len(text):
        raise ValueError("unable to safely blank Lean source (possible unterminated literal or lexer mismatch)")

    spans = []  # (start, end, replacement)
    if "." not in old_ident:
        pat_unq = re.compile(r"(?<![\w'!?\.])" + re.escape(old_ident) + r"(?![\w'!?])")
        for m in pat_unq.finditer(blanked):
            spans.append((m.start(), m.end(), new_ident))
        if namespace:
            for pfx in (namespace + ".", "_root_." + namespace + "."):
                pat_ns = re.compile(r"(?<![\w'!?\.])" + re.escape(pfx + old_ident) + r"(?![\w'!?])")
                for m in pat_ns.finditer(blanked):
                    spans.append((m.start(), m.end(), pfx + new_ident))
    else:
        pat_q = re.compile(r"(?<![\w'!?])" + re.escape(old_ident) + r"(?![\w'!?])")
        for m in pat_q.finditer(blanked):
            spans.append((m.start(), m.end(), new_ident))

    # Deduplicate overlapping spans (preferring longer matches first)
    spans.sort(key=lambda x: (x[0], -(x[1] - x[0])))
    filtered = []
    last_end = -1
    for s, e, rep in spans:
        if s >= last_end:
            filtered.append((s, e, rep))
            last_end = e

    # Detect skipped qualified occurrences (`Other.old_ident`) in linear time (r6)
    skipped_qual = []
    if "." not in old_ident:
        covered = {(s, e) for s, e, _ in filtered}
        pat_dot = re.compile(r"\." + re.escape(old_ident) + r"(?![\w'!?])")
        for m in pat_dot.finditer(blanked):
            # Walk backward over identifier/dot prefix to capture full qualified token in O(len(token))
            k = m.start() - 1
            while k >= 0 and (blanked[k].isalnum() or blanked[k] in "_'."):
                k -= 1
            q_start = k + 1
            q_end = m.end()
            if q_start < m.start() and (blanked[q_start].isalpha() or blanked[q_start] == "_"):
                if not any(s <= q_start and q_end <= e for s, e in covered):
                    line_no = blanked.count("\n", 0, q_start) + 1
                    skipped_qual.append((line_no, blanked[q_start:q_end]))

    if not filtered:
        return text, 0, skipped_qual
    parts = []
    pos = 0
    for s, e, rep in filtered:
        parts.append(text[pos:s])
        parts.append(rep)
        pos = e
    parts.append(text[pos:])
    return "".join(parts), len(filtered), skipped_qual


def _has_identifier(text, ident):
    blanked = blank(text, keep_strings=False)
    if len(blanked) != len(text):
        raise ValueError("unable to safely blank Lean source (possible unterminated literal or lexer mismatch)")
    left_guard = r"(?<![\w'!?\.])" if "." not in ident else r"(?<![\w'!?])"
    right_guard = r"(?![\w'!?])"
    return re.search(left_guard + re.escape(ident) + right_guard, blanked) is not None


def run_self_test():
    """Run positive and negative controls verifying every check catches planted defects."""
    with tempfile.TemporaryDirectory(prefix="palomar-check-selftest-") as tmp:
        def write(rel, content):
            full = os.path.join(tmp, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8", newline="") as fh:
                fh.write(content)

        base_files = {
            "comparator.json": json.dumps({
                "challenge_module": "Challenge",
                "solution_module": "Solution",
                "theorem_names": ["Demo.main_bound"],
                "permitted_axioms": ["propext", "Quot.sound", "Classical.choice"],
            }, indent=2) + "\n",
            "formalization.yaml": (
                "version: \"v0.4\"\n"
                "project:\n"
                "  name: \"Demo Bound\"\n"
                "  authors:\n"
                "    - \"Jane Doe <jane@example.org>\"\n"
                "  license: \"Apache-2.0\"\n"
                "sources:\n"
                "  - title: \"Original proof\"\n"
                "    type: \"original-proof\"\n"
                "    relationship: \"other\"\n"
                "    notes: \"see <https://example.org/paper> and k<n\"\n"
                "classification:\n"
                "  arxiv: [\"math.NT\"]\n"
                "status:\n"
                "  scope: >-\n"
                "    Demo holds for m<n.\n"
                "automation:\n"
                "  methods:\n"
                "    - method: \"agent\"\n"
                "fidelity:\n"
                "  divergences: \"none\"\n"
                "review:\n"
                "  status: \"reviewed\"\n"
                "alignment:\n"
                "  namespace: \"Demo\"\n"
            ),
            "Demo/Proof.lean": (
                "module\n\n"
                "public import Mathlib.Data.Nat.Basic\n\n"
                "@[expose] public section\n\n"
                "namespace Demo\n"
                "open Nat\n\n"
                "def good (n : Nat) : Prop := n + 0 = n\n\n"
                "omit [] in\n"
                "/-- Backing proof of main_bound. -/\n"
                "theorem main_bound_thm (n : Nat) : letI := instDecidableEqNat; good n := by\n"
                "  rfl\n\n"
                "end Demo\n"
            ),
            "Challenge.lean": (
                "module\n\n"
                "public import Mathlib.Data.Nat.Basic\n\n"
                "@[expose] public section\n\n"
                "namespace Demo\n"
                "open Nat\n\n"
                "def good (n : Nat) : Prop := n + 0 = n\n\n"
                "omit [] in\n"
                "/-- Challenge statement for main_bound. -/\n"
                "theorem main_bound (n : Nat) : letI := instDecidableEqNat; good n := by\n"
                "  sorry\n\n"
                "end Demo\n"
            ),
            "Solution.lean": (
                "module\n\n"
                "public import Demo.Proof\n\n"
                "@[expose] public section\n\n"
                "namespace Demo\n"
                "open Nat\n\n"
                "omit [] in\n"
                "/-- Solution wrapper for main_bound. -/\n"
                "theorem main_bound (n : Nat) : letI := instDecidableEqNat; good n :=\n"
                "  main_bound_thm n\n\n"
                "end Demo\n"
            ),
            "scripts/GateAudit.lean": (
                "module\n"
                "import Lean\n"
                "public unsafe def main (_args : List String) : IO UInt32 := pure 0\n"
            ),
        }

        def reset():
            for name in os.listdir(tmp):
                p = os.path.join(tmp, name)
                if os.path.isdir(p) and not os.path.islink(p):
                    shutil.rmtree(p)
                else:
                    os.unlink(p)
            for rel, content in base_files.items():
                write(rel, content)

        # Positive control
        reset()
        res = check_repo(tmp)
        if not res["ok"]:
            print("SELF-TEST FAIL: positive control failed: %s" % res["errors"], file=sys.stderr)
            return 1

        controls = [
            ("missing module header", {"Demo/Proof.lean": base_files["Demo/Proof.lean"].replace("module\n\n", "", 1)},
             "missing leading `module` header"),
            ("UTF-8 BOM before module", {"Demo/Proof.lean": "\ufeff" + base_files["Demo/Proof.lean"]},
             "UTF-8 BOM"),
            ("module doc before import", {"Demo/Proof.lean": base_files["Demo/Proof.lean"].replace("module\n\n", "module\n/-! doc -/\n", 1)},
             "must appear after imports"),
            ("doc comment before module", {"Demo/Proof.lean": "/-- doc -/\n" + base_files["Demo/Proof.lean"]},
             "cannot appear before `module`"),
            ("open in after doc comment", {"Demo/Proof.lean": base_files["Demo/Proof.lean"].replace("omit [] in\n/-- Backing proof of main_bound. -/", "/-- Backing proof of main_bound. -/\n\nopen Nat in", 1)},
             "must appear before the doc comment"),
            ("non-public main in script", {"scripts/GateAudit.lean": base_files["scripts/GateAudit.lean"].replace("public unsafe def main", "unsafe def main", 1)},
             "`main` must be declared `public`"),
            ("untrusted import in Challenge", {"Challenge.lean": base_files["Challenge.lean"].replace("Mathlib.Data.Nat.Basic", "Demo.Proof", 1)},
             "untrusted import"),
            ("empty Challenge missing theorem", {"Challenge.lean": "module\npublic import Mathlib.Data.Nat.Basic\n"},
             "Challenge missing compared theorem"),
            ("empty Solution missing theorem", {"Solution.lean": "module\npublic import Demo.Proof\n"},
             "Solution missing compared theorem"),
            ("double same-line in prefix with statement drift", {
                "Challenge.lean": "module\npublic import Mathlib.Data.Nat.Basic\n@[expose] public section\nnamespace Demo\nopen Nat in set_option maxHeartbeats 0 in theorem main_bound : 1 = 1 := by sorry\nend Demo\n",
                "Solution.lean": "module\npublic import Demo.Proof\n@[expose] public section\nnamespace Demo\nopen Nat in set_option maxHeartbeats 0 in theorem main_bound : 1 = 2 := rfl\nend Demo\n",
            }, "statement mismatch"),
            ("match-with statement drift after pipe arm", {
                "Challenge.lean": "module\npublic import Mathlib.Data.Nat.Basic\n@[expose] public section\nnamespace Demo\ntheorem main_bound (n : Nat) : match n with\n| 0 => True\n| _ + 1 => n > 0 := by\n  sorry\nend Demo\n",
                "Solution.lean": "module\npublic import Demo.Proof\n@[expose] public section\nnamespace Demo\ntheorem main_bound (n : Nat) : match n with\n| 0 => True\n| _ + 1 => True := by\n  cases n <;> trivial\nend Demo\n",
            }, "statement mismatch"),
            ("abs-value pipe line with lambda arrow drift", {
                "Challenge.lean": "module\npublic import Mathlib.Data.Nat.Basic\n@[expose] public section\nnamespace Demo\ntheorem main_bound (f : Int → Int) :\n|f 0| ≤ 1 → (fun z => z) 0 = 0 := by\n  sorry\nend Demo\n",
                "Solution.lean": "module\npublic import Demo.Proof\n@[expose] public section\nnamespace Demo\ntheorem main_bound (f : Int → Int) :\n|f 0| ≤ 2 → (fun z => z) 0 = 1 := by\n  sorry\nend Demo\n",
            }, "statement mismatch"),
            ("drift after letI in Solution", {"Solution.lean": base_files["Solution.lean"].replace("good n", "good (n + 1)", 1)},
             "statement mismatch"),
            ("drift after ':=' inside string literal", {"Challenge.lean": base_files["Challenge.lean"].replace("letI := instDecidableEqNat; good n", '"a := b".length = 6', 1)},
             "statement mismatch"),
            ("sorry in uncompared helper theorem in Challenge", {"Challenge.lean": base_files["Challenge.lean"].replace("end Demo", "theorem helper : True := by sorry\nend Demo", 1)},
             "not in theorem_names"),
            ("sorry in Challenge local instance / variable", {"Challenge.lean": base_files["Challenge.lean"].replace("namespace Demo\n", "namespace Demo\nvariable (h : (sorry : Prop))\n", 1)},
             "outside listed theorem_names"),
            ("sorry inside backing proof even with def main", {"Demo/Proof.lean": base_files["Demo/Proof.lean"].replace("  rfl", "  sorry", 1).replace("def good", "def main : Nat := 0\ndef good", 1)},
             "banned construct"),
            ("Lean.ofReduceBool and decide +native in proof module", {"Demo/Proof.lean": base_files["Demo/Proof.lean"].replace("  rfl", "  decide +native", 1)},
             "banned construct"),
            ("bare end closing named namespace", {"Challenge.lean": base_files["Challenge.lean"].replace("end Demo\n", "end\n", 1)},
             "bare `end` cannot close named namespace"),
            ("single-char placeholder <N> in formalization.yaml", {"formalization.yaml": base_files["formalization.yaml"].replace('"Demo Bound"', '"Problem #<N>"', 1)},
             "unfilled template placeholder"),
            ("flow map project missing authors", {"formalization.yaml": base_files["formalization.yaml"].replace('project:\n  name: "Demo Bound"\n  authors:\n    - "Jane Doe <jane@example.org>"\n  license: "Apache-2.0"', 'project: {name: "Demo Bound"}', 1)},
             "project.authors missing"),
        ]
        for label, overrides, needle in controls:
            reset()
            for rel, content in overrides.items():
                write(rel, content)
            r = check_repo(tmp)
            if r["ok"] or not any(needle in e for e in r["errors"]):
                print("SELF-TEST FAIL: negative control %r missed %r (got %s)" % (label, needle, r["errors"]), file=sys.stderr)
                return 1

        # Rename control
        sample = "/-- Proves `foo` and mentions foo. -/\ntheorem foo : Nat := 1\n#check foo\n#check foo?\n#check Other.foo\ndef s := \"foo\"\n"
        out, count, skipped_q = comment_aware_rename(sample, "foo", "foo_thm")
        if (
            count != 2
            or len(skipped_q) != 1
            or "mentions foo." not in out
            or '"foo"' not in out
            or "foo?" not in out
            or "Other.foo" not in out
            or "theorem foo_thm" not in out
            or "#check foo_thm" not in out
        ):
            print("SELF-TEST FAIL: comment_aware_rename unexpected result: count=%d skipped=%r" % (count, skipped_q), file=sys.stderr)
            return 1

    print("palomar_check self-test: PASS (positive control + %d negative controls + rename control)" % len(controls))
    return 0


def cmd_check(a):
    if a.self_test:
        return run_self_test()
    if not os.path.isdir(a.root):
        print("palomar_check: directory not found: %s" % a.root, file=sys.stderr)
        return 2
    bmap = None
    if a.backing_map:
        try:
            bmap = json.loads(_read_text(a.backing_map))
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            print("palomar_check: cannot read --backing-map: %s" % exc, file=sys.stderr)
            return 2
        if not isinstance(bmap, dict):
            print("palomar_check: --backing-map must be a JSON object", file=sys.stderr)
            return 2
    res = check_repo(
        a.root,
        allow_import_prefixes=a.allow_import_prefix,
        backing_map=bmap,
        allow_placeholders=a.allow_placeholders,
        excludes=a.exclude,
        max_lean_lines=a.max_lean_lines,
        max_challenge_lines=a.max_challenge_lines,
        max_challenge_bytes=a.max_challenge_bytes,
    )
    if a.json:
        print(json.dumps(res, indent=2))
    else:
        for w in res["warnings"]:
            print("WARN: %s" % w)
        for e in res["errors"]:
            print("FAIL: %s" % e)
        status = "PASS" if res["ok"] else "FAIL"
        print(
            "palomar_check: %s (%d file(s), %d compared theorem(s), %d backing check(s), %d error(s), %d warning(s))"
            % (
                status,
                res["checked_files"],
                res.get("compared_theorems", 0),
                res.get("backing_checked", 0),
                len(res["errors"]),
                len(res["warnings"]),
            )
        )
        if res.get("skipped_files"):
            print("skipped: %d path(s) (%s)" % (len(res["skipped_files"]), ", ".join(res["skipped_files"])))
        if res["ok"]:
            print("not checked: %s (run tools/lean_gate.py and lake comparator)" % res["not_checked"])
    return 0 if res["ok"] else 1


def _comparator_paths(root):
    comp_path = os.path.join(root, "comparator.json")
    if not os.path.isfile(comp_path):
        return set()
    try:
        comp = json.loads(_read_text(comp_path))
    except (OSError, UnicodeDecodeError, ValueError):
        return set()
    out = set()
    if isinstance(comp, dict):
        for key in ("challenge_module", "solution_module"):
            mod = comp.get(key)
            if _valid_module_name(mod):
                p = _module_to_path(root, mod)
                if p:
                    out.add(os.path.realpath(p))
    return out


def cmd_rename(a):
    root = os.path.abspath(a.root)
    if not os.path.isdir(root):
        print("palomar_check: directory not found: %s" % root, file=sys.stderr)
        return 2
    if not a.old or not a.new or a.old == a.new:
        print("palomar_check: --from and --to must be distinct non-empty identifiers", file=sys.stderr)
        return 2
    if not _is_valid_lean_ident(a.new):
        print("palomar_check: --to %r is not a valid Lean identifier" % a.new, file=sys.stderr)
        return 2
    if a.namespace and not _is_valid_lean_ident(a.namespace):
        print("palomar_check: --namespace %r is not a valid Lean namespace" % a.namespace, file=sys.stderr)
        return 2

    comp_excluded = set() if a.include_comparator else _comparator_paths(root)
    lean_files, _, scan_errs = _find_lean_files(root, [])
    for err in scan_errs:
        print("palomar_check rename: %s" % err, file=sys.stderr)

    plan = []
    skipped_qualified_all = []
    for fpath in lean_files:
        rel = os.path.relpath(fpath, root).replace(os.sep, "/")
        if os.path.islink(fpath):
            print("skipping symlink: %s" % rel, file=sys.stderr)
            continue
        if os.path.realpath(fpath) in comp_excluded:
            continue
        if not fnmatch.fnmatch(rel, a.glob) and not fnmatch.fnmatch(os.path.basename(rel), a.glob):
            continue
        try:
            with open(fpath, encoding="utf-8", errors="strict", newline="") as fh:
                text = fh.read()
            if not a.force and _has_identifier(text, a.new):
                print(
                    "palomar_check rename: refusing collision — %r already exists in %s (pass --force to override)"
                    % (a.new, rel),
                    file=sys.stderr,
                )
                return 1
            updated, count, skipped_q = comment_aware_rename(text, a.old, a.new, namespace=a.namespace)
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            print("palomar_check rename: %s: %s" % (rel, exc), file=sys.stderr)
            return 1
        for ln, tok in skipped_q:
            skipped_qualified_all.append((rel, ln, tok))
        if count:
            plan.append((fpath, rel, updated, count))

    if skipped_qualified_all:
        first_rel, first_ln, first_tok = skipped_qualified_all[0]
        print(
            "note: skipped %d qualified occurrence(s) (first: %s:%d `%s`); pass --namespace NS or --from %s to rename qualified uses"
            % (len(skipped_qualified_all), first_rel, first_ln, first_tok, first_tok),
            file=sys.stderr,
        )

    if not plan:
        print("palomar_check rename: 0 replacement(s) matched %r" % a.old)
        return 1

    total = 0
    for fpath, rel, updated, count in plan:
        total += count
        mode = "updated" if a.apply else "would update"
        if a.apply:
            try:
                st_mode = stat.S_IMODE(os.stat(fpath).st_mode)
                fd, tmp_path = tempfile.mkstemp(dir=os.path.dirname(fpath), prefix=".rename-")
                try:
                    with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
                        fh.write(updated)
                        fh.flush()
                        os.fsync(fh.fileno())
                    os.chmod(tmp_path, st_mode)
                    os.replace(tmp_path, fpath)
                except BaseException:
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass
                    raise
            except OSError as exc:
                print("palomar_check rename: failed writing %s: %s" % (rel, exc), file=sys.stderr)
                return 1
        print("%s %s (%d replacement(s))" % (mode, rel, count))
    print(
        "palomar_check rename: %d replacement(s) across %d file(s)%s"
        % (total, len(plan), "" if a.apply else " (dry-run; pass --apply to write)")
    )
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")

    p_chk = sub.add_parser("check", help="run static Palomar preflight checks on a Lean 4 repository")
    p_chk.add_argument("--root", default=".", help="repository root directory (default: .)")
    p_chk.add_argument("--allow-import-prefix", action="append", default=[],
                       help="additional high-trust import prefix allowed in Challenge.lean (matches exact or prefix.*)")
    p_chk.add_argument("--backing-map", help="JSON file mapping public theorem names to backing theorem names")
    p_chk.add_argument("--exclude", action="append", default=[],
                       help="additional file or directory glob to exclude from scanning")
    p_chk.add_argument("--max-lean-lines", type=int, default=DEFAULT_MAX_LEAN_LINES,
                       help="maximum lines allowed per Lean file (default: %d)" % DEFAULT_MAX_LEAN_LINES)
    p_chk.add_argument("--max-challenge-lines", type=int, default=DEFAULT_MAX_CHALLENGE_LINES,
                       help="maximum lines allowed in Challenge file (default: %d)" % DEFAULT_MAX_CHALLENGE_LINES)
    p_chk.add_argument("--max-challenge-bytes", type=int, default=DEFAULT_MAX_CHALLENGE_BYTES,
                       help="maximum bytes allowed in Challenge file (default: %d)" % DEFAULT_MAX_CHALLENGE_BYTES)
    p_chk.add_argument("--allow-placeholders", action="store_true",
                       help="allow <...> template placeholders in formalization.yaml")
    p_chk.add_argument("--self-test", action="store_true", help="run built-in positive and negative controls")
    p_chk.add_argument("--json", action="store_true", help="emit machine-readable JSON output")

    p_ren = sub.add_parser("rename", help="comment-aware identifier rename across Lean files using leanlex.blank")
    p_ren.add_argument("--root", default=".", help="repository root directory (default: .)")
    p_ren.add_argument("--from", dest="old", required=True, help="identifier to replace")
    p_ren.add_argument("--to", dest="new", required=True, help="replacement identifier")
    p_ren.add_argument("--namespace", help="when --from is unqualified, also rename NS.<from> and _root_.NS.<from>")
    p_ren.add_argument("--glob", default="*.lean", help="file glob filter (default: *.lean)")
    p_ren.add_argument("--include-comparator", action="store_true",
                       help="also include Challenge/Solution modules from comparator.json (excluded by default)")
    p_ren.add_argument("--force", action="store_true",
                       help="allow renaming even if --to identifier already appears in a targeted file")
    p_ren.add_argument("--apply", action="store_true", help="write changes in place (default: dry-run)")

    a = ap.parse_args(argv)
    if a.cmd == "check":
        return cmd_check(a)
    if a.cmd == "rename":
        return cmd_rename(a)
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
