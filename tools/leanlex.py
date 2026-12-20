#!/usr/bin/env python3
r"""Shared Lean 4 source lexer for lean_gate.py and release_check.py (standard library only).

blank(src) returns the source with every comment replaced by spaces and the contents of every string and
character literal removed, keeping all newlines so that line numbers stay valid. It is a single left-to-right
pass, so a comment marker inside a string ("/-", "--") cannot hide code, and a quote inside a comment cannot
start a string. It handles:
  * line comments `-- ...`;
  * block comments `/- ... -/`, including doc comments `/-- -/` and `/-! -/`, nested to any depth;
  * string literals "..." with backslash escapes, and raw strings r"...", r#"..."#, r##"..."##;
  * interpolated strings (s!"...", m!"...", f!"...", and the strings after throwError, throwErrorAt,
    dbg_trace and trace[...]): the text is removed but the code in each `{...}` hole is kept and lexed
    like any other code, so `s!"{by sorry}"` is seen by the scan; `\{` is a literal brace;
  * character literals 'a', '\\n', '"' (a quote after an identifier character is part of the name, as in x');
  * «quoted» names, which may contain comment markers and quotes: copied unchanged.
An unterminated comment or string blanks the rest of the file, which can only make a scan stricter elsewhere
(the gate also builds the file, and Lean rejects unterminated comments and strings).

  python3 tools/leanlex.py FILE.lean     # print the blanked source, for debugging
"""
import re
import sys

_IDENT = re.compile(r"[\w'.!?«»]")
# a string right after one of these is interpolated: its {holes} are code
_INTERP_BEFORE = re.compile(r"(?:(?<![\w.'!?])[smf]!\s*|(?<![\w.'])(?:throwError|dbg_trace|log(?:Info|Warning|Error))\s+|"
                            r"(?<![\w.'])(?:throwErrorAt|log(?:Info|Warning|Error)At)\s+\S+\s+|"
                            r"(?<![\w.'])trace\[[^\]\n]*\]\s*)$")
_RAW = re.compile(r'r(#*)"')
_CHAR = re.compile(r"'(?:\\(?:x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|.)|[^\\'\n])'")


def _interpolated(src, i):
    return _INTERP_BEFORE.search(src[max(0, i - 80):i]) is not None


def _string_end(src, i, interp):
    """src[i] is the opening quote. Returns (index after the closing quote, [(hole start, hole end)])
    where each hole span excludes its braces."""
    j, n, holes = i + 1, len(src), []
    while j < n:
        c = src[j]
        if c == "\\":
            j += 2
        elif c == '"':
            return j + 1, holes
        elif c == "{" and interp:
            k = _hole_end(src, j + 1)
            holes.append((j + 1, k))
            j = k + 1
        else:
            j += 1
    return n, holes


def _hole_end(src, j):
    """Index of the `}` that closes a hole whose code starts at j (nested braces, strings, comments skipped)."""
    n, depth = len(src), 1
    while j < n:
        c, two = src[j], src[j:j + 2]
        if two == "--":
            k = src.find("\n", j); j = n if k < 0 else k
        elif two == "/-":
            d, j = 1, j + 2
            while j < n and d:
                if src.startswith("/-", j):
                    d += 1; j += 2
                elif src.startswith("-/", j):
                    d -= 1; j += 2
                else:
                    j += 1
        elif c == "«":
            k = src.find("»", j + 1); j = n if k < 0 else k + 1
        elif c == "r" and not _IDENT.match(src[j - 1]) and _RAW.match(src, j):
            close = '"' + _RAW.match(src, j).group(1)
            k = src.find(close, _RAW.match(src, j).end()); j = n if k < 0 else k + len(close)
        elif c == '"':
            j = _string_end(src, j, _interpolated(src, j))[0]
        elif c == "'" and (j == 0 or not _IDENT.match(src[j - 1])) and _CHAR.match(src, j):
            j = _CHAR.match(src, j).end()
        elif c == "{":
            depth += 1; j += 1
        elif c == "}":
            depth -= 1
            if not depth:
                return j
            j += 1
        else:
            j += 1
    return n


def _blank_span(out, s):
    out.append("".join("\n" if c == "\n" else " " for c in s))


def blank(src, keep_strings=False):
    """keep_strings=True keeps literal text (for comparing declarations); comments are always blanked."""
    out, i, n = [], 0, len(src)
    while i < n:
        c = src[i]
        two = src[i:i + 2]
        if two == "--":
            j = src.find("\n", i)
            j = n if j < 0 else j
            _blank_span(out, src[i:j]); i = j
        elif two == "/-":
            depth, j = 1, i + 2
            while j < n and depth:
                if src.startswith("/-", j):
                    depth += 1; j += 2
                elif src.startswith("-/", j):
                    depth -= 1; j += 2
                else:
                    j += 1
            _blank_span(out, src[i:j]); i = j
        elif c == "«":  # a quoted name can contain -- /- " ' : it is copied as it is, never lexed
            j = src.find("»", i + 1)
            j = n if j < 0 else j + 1
            out.append(src[i:j]); i = j
        elif c == "r" and (i == 0 or not _IDENT.match(src[i - 1])) and re.match(r'r#*"', src[i:]):
            hashes = re.match(r'r(#*)"', src[i:]).group(1)
            close = '"' + hashes
            j = src.find(close, i + 2 + len(hashes))
            j = n if j < 0 else j + len(close)
            if keep_strings:
                out.append(src[i:j])
            else:
                out.append('""'); _blank_span(out, src[i + 2:j])
            i = j
        elif c == '"':
            j, holes = _string_end(src, i, _interpolated(src, i))
            j = min(j, n)
            if keep_strings:
                out.append(src[i:j])
            elif not holes:
                out.append('""'); _blank_span(out, src[i + 2:j])
            else:  # text blanked, hole code kept (and itself lexed)
                pos = i + 1
                out.append('"')
                for a, b in holes:
                    _blank_span(out, src[pos:a - 1]); out.append("{" + blank(src[a:b]) + ("}" if b < n else ""))
                    pos = b + 1
                _blank_span(out, src[pos:max(pos, j - 1)]); out.append('"' if j - 1 >= pos else "")
            i = j
        elif c == "'" and (i == 0 or not _IDENT.match(src[i - 1])):
            m = re.match(r"'(?:\\(?:x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|.)|[^\\'\n])'", src[i:])
            if m:
                if keep_strings:
                    out.append(m.group(0))
                else:
                    out.append("' '"); _blank_span(out, m.group(0)[3:])
                i += len(m.group(0))
            else:
                out.append(c); i += 1
        else:
            out.append(c); i += 1
    return "".join(out)


def top_level_split(text, token=":="):
    """Index of the first `token` outside (), [], {}, ⟨⟩ in already-blanked text, or -1."""
    depth = 0
    opens, closes = "([{⟨", ")]}⟩"
    i = 0
    while i < len(text):
        ch = text[i]
        if ch in opens:
            depth += 1
        elif ch in closes:
            depth = max(depth - 1, 0)
        elif depth == 0 and text.startswith(token, i):
            return i
        i += 1
    return -1


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] in ("-h", "--help"):
        print(__doc__.strip())
        sys.exit(0 if len(sys.argv) == 2 and sys.argv[1] in ("-h", "--help") else 2)
    sys.stdout.write(blank(open(sys.argv[1], encoding="utf-8").read()))
