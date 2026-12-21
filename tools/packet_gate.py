#!/usr/bin/env python3
"""Deterministic Gate-0 pre-review auditor for proof packets, verifiers, and manuscripts.

  packet_gate.py run --script FILE --out gate0_receipt.json [--timeout 10] [--mem 2G] [--json] [-- ARGS...]
  packet_gate.py check [--packet-dir DIR] [--script FILE ...] [--receipt FILE]
                       [--transcript FILE] [--constants FILE] [--doc FILE ...]
                       [--allow-no-receipt] [--require-receipt] [--require-constants]
                       [--require-fuzz] [--max-wall-sec 10] [--strict-warnings] [--json]
  packet_gate.py check-receipt --script FILE [...] (--receipt FILE | --transcript FILE)
                               [--require-fuzz] [--max-wall-sec 10] [--json]
  packet_gate.py lint-verifier FILE [...] [--strict-warnings] [--json]
  packet_gate.py check-constants --constants FILE --doc FILE [...] [--script FILE ...] [--json]
  packet_gate.py sync-constants --constants FILE --doc FILE [--apply] [--json]
  packet_gate.py --self-test [--json]

What Gate 0 checks (offline, Python 3.9+ standard library only):
  1. Bounded execution & hash-bound receipts (`run`, `check-receipt`, `check`):
     - `run` executes a lightweight verifier in its own directory under bounded wall-time, CPU
       (`RLIMIT_CPU`), process-group cleanup, capped stdout buffering, and best-effort Unix memory
       limits, writing `gate0_receipt.json` (`script`, `script_sha256`, `exit_code`, `status`,
       `wall_seconds`, `stdout_sha256`, `stdout_tail`). Receipts must come from the real run, not
       `--self-test`.
     - `check` requires a receipt (`gate0_receipt.json` or `receipt.json`) or transcript whenever
       verifier scripts are present (both `--packet-dir` and `--script`, unless `--allow-no-receipt`).
       In `--packet-dir` mode every check-bearing `.py` script must be covered by execution evidence;
       helper modules with zero checks remain lint-only.
     - Verifies SHA-256 digests against current on-disk bytes (case-insensitive safe via `samefile`),
       requires integer `exit_code == 0`, enforces `--max-wall-sec`, scans transcripts and
       `stdout_tail` for failure markers, rejects path traversal, and warns on receipts lacking
       `run` metadata.
  2. Anti-theater Python AST linter (`lint-verifier`, `check`):
     - Cost-capped constant folding for literal expressions, pure builtin calls (`all`, `any`,
       `bool`, `len`, `abs`, `sum`, `min`, `max`, `sorted`, `round`, `int`, `float`), and literal
       comprehensions.
     - Exempts falsy guards (`assert False, "unreachable"`); flags truthy literal-only checks as
       ERROR when a file has zero real dynamic checks, and as a single concise warning when mixed.
     - Detects dead constant-false branches (`if False:`) around checks/calls.
     - Detects toy planted-failure / self-test functions across top-level functions, class methods,
       and nested defs (excluding fixture helpers and callable-accepting helpers) that never invoke
       a real verifier function reachable from the normal entry path.
     - Detects silent exception swallowing (`except:` without re-raise, `contextlib.suppress`,
       broad `except Exception:` masking with `pass` or truthy constant returns, and multi-exception
       handlers containing broad/numeric bases; fail-closed `return False/None/0/[]/{}` is allowed).
     - Warns if a `SCALE`-multiplied/divided integer-scaled verifier emits zero formatted values.
  3. Single-Source-of-Truth constant binding (`check-constants`, `sync-constants`, `check`):
     - Verifies single-line `<!-- const:NAME -->VALUE<!-- /const -->` markers (skipping Markdown
       fenced code blocks) against `constants.json` and its optional `script_sha256`.
     - Fails closed if any `.md` file contains const markers without `constants.json`.
  4. Uniform-inequality stress-fuzz manifest shape (`fuzz_checks` in receipt JSON).

Exit codes: 0 pass, 1 check failure or drift, 2 CLI/usage error.
"""
import argparse
import ast
import hashlib
import json
import math
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time

try:
    import resource
except ImportError:  # pragma: no cover
    resource = None

NOT_CHECKED_SUMMARY = (
    "not checked: mathematical validity, Lean kernel elaboration, independent re-execution of "
    "externally written receipts, or fuzz regime coverage beyond manifest shape"
)
HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
TRANSCRIPT_HASH_LINE_RE = re.compile(
    r"^\s*#?\s*script_sha256(?:\(([^)\s]+)\))?\s*[:=]\s*([0-9a-fA-F]{64})(?:\s+(.*))?$"
)
BENIGN_ZERO_FAIL_RE = re.compile(
    r"\b(?:VIOLATION|ERROR|FAIL(?:ED|URES?)?)\s*:\s*(?:0|none)\b", re.I
)
LINE_FAIL_RE = re.compile(
    r"(?:^|\b)(?:RESULT\s*:\s*FAIL\w*|"
    r"ALL\s+CHECKS\s+FAILED\b|gate\s+FAIL\w*|"
    r"SystemExit\s*:\s*[1-9]\d*\b)"
)
LINE_FAIL_CI_RE = re.compile(
    r"(?:^|\b)(?:violation\s*:|traceback \(most recent call last\):|"
    r"exit(?:\s*_?\s*code)?\s*[:=]\s*[1-9]\d*\b)",
    re.I,
)
LINE_BARE_FAIL_RE = re.compile(r"^\s*(?:FAIL\w*|FAILED|ERROR)\s*(?::|$)")
FENCE_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})")
CONST_MARKER_RE = re.compile(
    r"<!--\s*const:([A-Za-z0-9_.\-]+)\s*-->([^\n\r]*?)<!--\s*/const\s*-->"
)
CONST_OPEN_RE = re.compile(r"<!--\s*const:([A-Za-z0-9_.\-]+)\s*-->")
CONST_CLOSE_RE = re.compile(r"<!--\s*/const\s*-->")

CHECKER_HELPER_NAMES = frozenset({
    "need", "check", "require", "expect", "ensure", "must", "ok", "cond", "holds",
    "verify_that", "require_that", "ensure_that", "assert_that",
    "check_true", "check_bound", "check_le", "check_lt", "check_ge", "check_gt", "check_eq",
    "assert_true", "assert_false", "assert_le", "assert_lt", "assert_ge", "assert_gt", "assert_eq",
    "assertTrue", "assertFalse", "assertLess", "assertLessEqual", "assertGreater", "assertGreaterEqual",
    "assertEqual", "assertNotEqual",
})
STRICT_BOOL_CHECKERS = frozenset({
    "check_true", "assert_true", "assert_false", "assertTrue", "assertFalse",
    "assert_that", "require_that", "ensure_that",
})
TWO_ARG_CHECKERS = frozenset({
    "check_le", "check_lt", "check_ge", "check_gt", "check_eq",
    "assert_le", "assert_lt", "assert_ge", "assert_gt", "assert_eq",
    "assertLess", "assertLessEqual", "assertGreater", "assertGreaterEqual",
    "assertEqual", "assertNotEqual",
})
PLANTED_TEST_RE = re.compile(
    r"(?:^|_)(?:planted(?:_?failures?)?|negative(?:_?(?:control|test)s?)?|self_?tests?|mutation(?:_?tests?)?)(?:_|$)",
    re.I,
)
CALLABLE_PARAM_RE = re.compile(r"^(?:fn|func|callable|callback|thunk|action|target_fn|checker_fn)$", re.I)
SCALE_NAME_RE = re.compile(r"(?:^|_)(?:scale|scaled|fixed_scale|denom|precision|unit_scale)(?:$|_)", re.I)
RESERVED_CONST_KEYS = frozenset({"script_sha256", "script", "scripts", "generated_at", "source"})
PASS_STATUSES = frozenset({"pass", "passed", "ok", "success", "succeeded"})
PLACEHOLDER_REGIMES = frozenset({"", "n/a", "na", "none", "null", "todo", "tbd", "-"})
REPORTER_NAMES = frozenset({
    "print", "write", "write_text", "dump", "dumps", "pprint", "echo",
    "warn", "log", "info", "warning", "debug", "error",
})
HARD_TUPLE_EXC_NAMES = frozenset({
    "Exception", "BaseException", "ArithmeticError", "LookupError",
    "ZeroDivisionError", "OverflowError",
})
MEM_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([KMGTP]?)(?:i?B)?\s*$", re.I)
MACOS_SYS_LINKS = frozenset({"/tmp", "/var", "/etc"})
MAX_FOLD_INT_BITS = 4096
MAX_FOLD_SEQ_LEN = 100000
MAX_FOLD_POW_EXP = 1024
MAX_CAPTURE_BYTES = 2 * 1024 * 1024
TAIL_CHARS = 2000


def _norm_key(path):
    rp = os.path.realpath(path)
    if sys.platform in ("darwin", "win32"):
        return rp.lower()
    return os.path.normcase(rp)


def _text_has_failure_marker(text):
    """Detect real failure markers in stdout/transcripts while tolerating zero-count summaries
    and self-test CONTROL_OK lines."""
    lines = text.splitlines()
    for idx, line in enumerate(lines):
        if "CONTROL_OK" in line:
            continue
        cleaned = BENIGN_ZERO_FAIL_RE.sub("", line)
        if LINE_FAIL_RE.search(cleaned) or LINE_FAIL_CI_RE.search(cleaned) or LINE_BARE_FAIL_RE.search(cleaned):
            # Allow a planted VIOLATION line if immediately followed by a CONTROL_OK line
            if "violation" in cleaned.lower() and "traceback" not in cleaned.lower():
                nxt = next((l for l in lines[idx + 1:idx + 4] if l.strip()), "")
                if "CONTROL_OK" in nxt:
                    continue
            return True
    return False


def _has_symlink_path(path, check_ancestors=False):
    if os.path.islink(path):
        return path
    if not check_ancestors:
        return None
    cur = os.path.dirname(os.path.abspath(path))
    while cur and cur != os.path.dirname(cur):
        if cur not in MACOS_SYS_LINKS and os.path.islink(cur):
            return cur
        cur = os.path.dirname(cur)
    return None


def _reject_symlink(path, label, check_ancestors=False):
    bad = _has_symlink_path(path, check_ancestors=check_ancestors)
    if bad:
        return "%s: symlink refused (%s)" % (label, bad)
    return None


def _read_bytes_safe(path, label):
    sym_err = _reject_symlink(path, label)
    if sym_err:
        return None, sym_err
    if not os.path.exists(path):
        return None, "%s: file not found (%s)" % (label, path)
    if not os.path.isfile(path):
        return None, "%s: not a regular file (%s)" % (label, path)
    try:
        with open(path, "rb") as fh:
            return fh.read(), None
    except OSError as exc:
        return None, "%s: unreadable (%s: %s)" % (label, path, exc)


def _read_text_safe(path, label):
    data, err = _read_bytes_safe(path, label)
    if err:
        return None, err
    try:
        return data.decode("utf-8"), None
    except UnicodeDecodeError as exc:
        return None, "%s: non-UTF-8 file (%s: %s)" % (label, path, exc)


def _sha256_file(path, label):
    data, err = _read_bytes_safe(path, label)
    if err:
        return None, err
    return hashlib.sha256(data).hexdigest(), None


def _parse_mem_bytes(spec):
    if spec is None:
        return None
    m = MEM_RE.fullmatch(str(spec))
    if not m:
        raise ValueError("invalid --mem specification %r (use e.g. 512M or 2G)" % (spec,))
    val = float(m.group(1))
    if val <= 0:
        raise ValueError("--mem must be positive")
    mult = {"": 1, "K": 1024, "M": 1024 ** 2, "G": 1024 ** 3, "T": 1024 ** 4, "P": 1024 ** 5}[m.group(2).upper()]
    return int(val * mult)


# --- Cost-capped constant folding for AST anti-theater analysis ---

PURE_BUILTINS = {
    "all": all, "any": any, "bool": bool, "len": len, "abs": abs,
    "sum": sum, "min": min, "max": max, "sorted": sorted,
    "round": round, "int": int, "float": float,
}
BIN_OPS = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
    ast.FloorDiv: lambda a, b: a // b,
    ast.Mod: lambda a, b: a % b,
    ast.BitOr: lambda a, b: a | b,
    ast.BitAnd: lambda a, b: a & b,
    ast.BitXor: lambda a, b: a ^ b,
}
CMP_OPS = {
    ast.Eq: lambda a, b: a == b,
    ast.NotEq: lambda a, b: a != b,
    ast.Lt: lambda a, b: a < b,
    ast.LtE: lambda a, b: a <= b,
    ast.Gt: lambda a, b: a > b,
    ast.GtE: lambda a, b: a >= b,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
    ast.Is: lambda a, b: a is b,
    ast.IsNot: lambda a, b: a is not b,
}


def _value_within_budget(v):
    if isinstance(v, int) and not isinstance(v, bool):
        return v.bit_length() <= MAX_FOLD_INT_BITS
    if isinstance(v, (str, bytes, list, tuple, set, dict)):
        return len(v) <= MAX_FOLD_SEQ_LEN
    return True


def _const_eval(node, env=None, depth=0):
    """Safely fold constant Python AST expressions under strict CPU/RAM budgets."""
    if node is None or depth > 32:
        return False, None
    env = env or {}
    try:
        if isinstance(node, ast.Constant):
            if not _value_within_budget(node.value):
                return False, None
            return True, node.value
        if isinstance(node, ast.Name):
            if node.id in env:
                return True, env[node.id]
            return False, None
        if isinstance(node, ast.UnaryOp):
            ok, v = _const_eval(node.operand, env, depth + 1)
            if not ok:
                return False, None
            if isinstance(node.op, ast.Not):
                return True, not v
            if isinstance(node.op, ast.UAdd):
                return True, +v
            if isinstance(node.op, ast.USub):
                return True, -v
            if isinstance(node.op, ast.Invert):
                return True, ~v
            return False, None
        if isinstance(node, ast.BinOp):
            ok1, a = _const_eval(node.left, env, depth + 1)
            ok2, b = _const_eval(node.right, env, depth + 1)
            if not (ok1 and ok2):
                return False, None
            if isinstance(node.op, ast.Pow):
                if isinstance(b, (int, float)) and (b < 0 or b > MAX_FOLD_POW_EXP):
                    return False, None
                if isinstance(a, int) and not isinstance(a, bool) and isinstance(b, int):
                    if abs(a) > 1 and a.bit_length() * max(b, 1) > MAX_FOLD_INT_BITS:
                        return False, None
                res = a ** b
                return (True, res) if _value_within_budget(res) else (False, None)
            if isinstance(node.op, (ast.LShift, ast.RShift)):
                if isinstance(b, int) and (b < 0 or b > MAX_FOLD_POW_EXP):
                    return False, None
                if isinstance(node.op, ast.LShift) and isinstance(a, int) and isinstance(b, int):
                    if a.bit_length() + b > MAX_FOLD_INT_BITS:
                        return False, None
                res = (a << b) if isinstance(node.op, ast.LShift) else (a >> b)
                return (True, res) if _value_within_budget(res) else (False, None)
            if isinstance(node.op, ast.Mult):
                if isinstance(a, (list, tuple, str, bytes)) and isinstance(b, int):
                    if len(a) * max(b, 0) > MAX_FOLD_SEQ_LEN:
                        return False, None
                if isinstance(b, (list, tuple, str, bytes)) and isinstance(a, int):
                    if len(b) * max(a, 0) > MAX_FOLD_SEQ_LEN:
                        return False, None
            fn = BIN_OPS.get(type(node.op))
            if fn is None:
                return False, None
            res = fn(a, b)
            return (True, res) if _value_within_budget(res) else (False, None)
        if isinstance(node, ast.BoolOp):
            if isinstance(node.op, ast.And):
                res = True
                for val_node in node.values:
                    ok, v = _const_eval(val_node, env, depth + 1)
                    if not ok:
                        return False, None
                    res = v
                    if not v:
                        return True, v
                return True, res
            if isinstance(node.op, ast.Or):
                res = False
                for val_node in node.values:
                    ok, v = _const_eval(val_node, env, depth + 1)
                    if not ok:
                        return False, None
                    res = v
                    if v:
                        return True, v
                return True, res
            return False, None
        if isinstance(node, ast.Compare):
            ok, left = _const_eval(node.left, env, depth + 1)
            if not ok:
                return False, None
            cur = left
            for op, comp in zip(node.ops, node.comparators):
                ok_c, right = _const_eval(comp, env, depth + 1)
                if not ok_c:
                    return False, None
                fn = CMP_OPS.get(type(op))
                if fn is None:
                    return False, None
                if not fn(cur, right):
                    return True, False
                cur = right
            return True, True
        if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
            if len(node.elts) > 1000:
                return False, None
            vals = []
            for e in node.elts:
                ok, v = _const_eval(e, env, depth + 1)
                if not ok:
                    return False, None
                vals.append(v)
            if isinstance(node, ast.Tuple):
                return True, tuple(vals)
            if isinstance(node, ast.List):
                return True, vals
            return True, set(vals)
        if isinstance(node, ast.Dict):
            if len(node.keys) > 1000:
                return False, None
            out = {}
            for k, v in zip(node.keys, node.values):
                ok_k, kv = _const_eval(k, env, depth + 1)
                ok_v, vv = _const_eval(v, env, depth + 1)
                if not (ok_k and ok_v):
                    return False, None
                out[kv] = vv
            return True, out
        if isinstance(node, ast.IfExp):
            ok_t, tv = _const_eval(node.test, env, depth + 1)
            if not ok_t:
                return False, None
            return _const_eval(node.body if tv else node.orelse, env, depth + 1)
        if isinstance(node, ast.Subscript):
            ok_v, vv = _const_eval(node.value, env, depth + 1)
            if not ok_v:
                return False, None
            if isinstance(node.slice, ast.Slice):
                ok_l, lv = (True, None) if node.slice.lower is None else _const_eval(node.slice.lower, env, depth + 1)
                ok_u, uv = (True, None) if node.slice.upper is None else _const_eval(node.slice.upper, env, depth + 1)
                ok_s, sv = (True, None) if node.slice.step is None else _const_eval(node.slice.step, env, depth + 1)
                if not (ok_l and ok_u and ok_s):
                    return False, None
                return True, vv[slice(lv, uv, sv)]
            ok_i, iv = _const_eval(node.slice, env, depth + 1)
            if not ok_i:
                return False, None
            return True, vv[iv]
        if isinstance(node, (ast.ListComp, ast.GeneratorExp, ast.SetComp)):
            if len(node.generators) != 1:
                return False, None
            gen = node.generators[0]
            if not isinstance(gen.target, ast.Name):
                return False, None
            ok_it, it_val = _const_eval(gen.iter, env, depth + 1)
            if not ok_it or not hasattr(it_val, "__iter__"):
                return False, None
            items = list(it_val)
            if len(items) > 1000:
                return False, None
            out = []
            for item in items:
                sub_env = dict(env)
                sub_env[gen.target.id] = item
                keep = True
                for if_node in gen.ifs:
                    ok_if, iv = _const_eval(if_node, sub_env, depth + 1)
                    if not ok_if:
                        return False, None
                    if not iv:
                        keep = False
                        break
                if keep:
                    ok_e, ev = _const_eval(node.elt, sub_env, depth + 1)
                    if not ok_e:
                        return False, None
                    out.append(ev)
            return True, (set(out) if isinstance(node, ast.SetComp) else out)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in PURE_BUILTINS:
            if node.keywords:
                return False, None
            args = []
            for a in node.args:
                if isinstance(a, ast.Starred):
                    ok_a, av = _const_eval(a.value, env, depth + 1)
                    if not ok_a or not hasattr(av, "__iter__"):
                        return False, None
                    args.extend(list(av))
                else:
                    ok_a, av = _const_eval(a, env, depth + 1)
                    if not ok_a:
                        return False, None
                    args.append(av)
            res = PURE_BUILTINS[node.func.id](*args)
            return (True, res) if _value_within_budget(res) else (False, None)
    except (MemoryError, RecursionError, TypeError, ValueError, ZeroDivisionError, OverflowError, KeyError, IndexError, AttributeError):
        return False, None
    return False, None


def _call_name(call_node):
    func = call_node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _is_broad_exception_type(exc_node):
    if exc_node is None:
        return True
    if isinstance(exc_node, ast.Name):
        return exc_node.id in ("Exception", "BaseException")
    if isinstance(exc_node, ast.Attribute):
        return exc_node.attr in ("Exception", "BaseException")
    if isinstance(exc_node, ast.Tuple):
        return any(_is_broad_exception_type(e) for e in exc_node.elts)
    return False


def _classify_multi_exception_tuple(exc_node):
    """Return ('error' | 'warn' | None) for a multi-exception tuple with an empty/pass body."""
    if not isinstance(exc_node, ast.Tuple) or len(exc_node.elts) < 2:
        return None
    for e in exc_node.elts:
        name = e.id if isinstance(e, ast.Name) else (e.attr if isinstance(e, ast.Attribute) else None)
        if name in HARD_TUPLE_EXC_NAMES:
            return "error"
    if len(exc_node.elts) >= 3:
        return "warn"
    return None


def _is_trivial_pass_body(stmts):
    if not stmts:
        return True
    for st in stmts:
        if isinstance(st, (ast.Pass, ast.Continue)):
            continue
        if isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant):
            continue
        return False
    return True


def _handler_reraises(stmts, exc_var=None):
    for node in ast.walk(ast.Module(body=list(stmts), type_ignores=[])):
        if isinstance(node, ast.Raise):
            if node.exc is None:
                return True
            if exc_var and isinstance(node.exc, ast.Name) and node.exc.id == exc_var:
                return True
    return False


def _is_zero_system_exit(raise_node):
    exc = raise_node.exc
    if isinstance(exc, ast.Call) and _call_name(exc) == "SystemExit":
        if not exc.args:
            return True
        ok, v = _const_eval(exc.args[0])
        return ok and v in (0, None, False)
    return False


def _is_swallowing_body(stmts, exc_var=None):
    """True when a broad except body masks failure via pass, ignore, sys.exit(0), raise SystemExit(0),
    or returning a TRUTHY constant (e.g. return True / 'PASS'). Fail-closed falsy returns (False/None/0/[]/{})
    are explicitly allowed."""
    if not stmts:
        return True
    if _handler_reraises(stmts, exc_var=exc_var):
        return False
    for st in stmts:
        if isinstance(st, (ast.Pass, ast.Continue)):
            continue
        if isinstance(st, ast.Raise):
            if _is_zero_system_exit(st):
                continue
            return False
        if isinstance(st, ast.Expr):
            if isinstance(st.value, ast.Constant):
                continue
            if isinstance(st.value, ast.Call) and _call_name(st.value) == "exit":
                if not st.value.args:
                    continue
                ok, v = _const_eval(st.value.args[0])
                if ok and v in (0, None, False):
                    continue
            return False
        if isinstance(st, ast.Return):
            if st.value is None:
                return False  # fail-closed `return None` / bare `return` allowed
            ok, v = _const_eval(st.value)
            if ok and bool(v):
                continue  # truthy constant return (True, "PASS", 1) masks failure!
            return False
        if isinstance(st, ast.Assign):
            ok, v = _const_eval(st.value)
            if ok and bool(v):
                continue
            if exc_var and isinstance(st.value, ast.Name) and st.value.id == exc_var:
                if all(isinstance(t, ast.Name) and t.id == "_" for t in st.targets):
                    continue
            return False
        return False
    return True


def _is_suppress_broad(with_item):
    ctx = with_item.context_expr
    if not isinstance(ctx, ast.Call) or _call_name(ctx) != "suppress":
        return False
    return any(_is_broad_exception_type(arg) for arg in ctx.args)


def _is_main_guard(node):
    if not isinstance(node, ast.If):
        return False
    test = node.test
    if isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], ast.Eq):
        names, consts = [], []
        for side in (test.left, test.comparators[0]):
            if isinstance(side, ast.Name):
                names.append(side.id)
            elif isinstance(side, ast.Constant) and isinstance(side.value, str):
                consts.append(side.value)
        return names == ["__name__"] and consts == ["__main__"]
    return False


def _is_self_test_branch_cond(test_node):
    for sub in ast.walk(test_node):
        if isinstance(sub, ast.Constant) and isinstance(sub.value, str) and "self-test" in sub.value:
            return True
        if isinstance(sub, ast.Attribute) and sub.attr in ("self_test", "selftest"):
            return True
        if isinstance(sub, ast.Name) and sub.id in ("self_test", "selftest"):
            return True
    return False


def _func_contains_raiser(fn_node, known_raisers):
    """Return True if fn_node contains a Raise, exit()/sys.exit(), or call to a known raiser."""
    for sub in ast.walk(fn_node):
        if isinstance(sub, ast.Raise):
            return True
        if isinstance(sub, ast.Call):
            cn = _call_name(sub)
            if cn == "exit" or (cn and cn in known_raisers):
                return True
    return False


def _classify_local_checker_def(fn_node, known_raisers):
    """Classify a local function definition into ('no-op' | 'checker' | 'plain') per N3-1.
    - 'no-op': body is only docstring / pass / return (None, constant, or param) / print-only, never raising.
    - 'checker': <= 8 statements, tests first parameter (ignoring self/cls), and contains a raise,
      exit()/sys.exit(), or call to another raiser anywhere in its body.
    - 'plain': anything else (e.g. an arithmetic helper named `cond(...)`)."""
    body = [
        s for s in fn_node.body
        if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and isinstance(s.value.value, str))
    ]
    params = [a.arg for a in fn_node.args.args if a.arg not in ("self", "cls")]
    has_raiser = _func_contains_raiser(fn_node, known_raisers)

    if not has_raiser:
        if not body:
            return "no-op"
        all_noop = True
        for st in body:
            if isinstance(st, ast.Pass):
                continue
            if isinstance(st, ast.Return):
                if st.value is None:
                    continue
                ok_c, _ = _const_eval(st.value)
                if ok_c:
                    continue
                if isinstance(st.value, ast.Name) and st.value.id in params:
                    continue
                all_noop = False
                break
            if isinstance(st, ast.Expr) and isinstance(st.value, ast.Call) and _call_name(st.value) in REPORTER_NAMES:
                continue
            all_noop = False
            break
        if all_noop:
            return "no-op"
        return "plain"

    # Has a raise / exit / raiser call: check if it behaves as a checker helper
    if params and len(body) <= 8:
        p0 = params[0]
        tests_p0 = False
        for sub in ast.walk(fn_node):
            if isinstance(sub, (ast.If, ast.Assert, ast.IfExp)):
                if any(isinstance(n, ast.Name) and n.id == p0 for n in ast.walk(sub.test)):
                    tests_p0 = True
                    break
            elif isinstance(sub, ast.Call):
                cn = _call_name(sub)
                if cn and cn in known_raisers:
                    if any(isinstance(n, ast.Name) and n.id == p0 for n in ast.walk(sub)):
                        tests_p0 = True
                        break
        if tests_p0:
            return "checker"
    return "plain"


def _takes_callable_arg(fn_node):
    """Return True if a helper function takes a callable parameter (e.g. `def rejected(fn): fn()`)."""
    param_names = [a.arg for a in fn_node.args.args if a.arg not in ("self", "cls")]
    for p in param_names:
        if CALLABLE_PARAM_RE.match(p):
            return True
    pset = set(param_names)
    if not pset:
        return False
    for sub in ast.walk(fn_node):
        if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) and sub.func.id in pset:
            return True
    return False


def _collect_live_calls(node, known_funcs, skip_self_test_branches=False, include_nested_defs=False):
    local_defs = set()
    calls = set()
    subproc_self = False

    class _Visitor(ast.NodeVisitor):
        def visit_FunctionDef(self, fn):
            if fn is not node:
                local_defs.add(fn.name)
                if not include_nested_defs:
                    return
            for st in fn.body:
                self.visit(st)

        def visit_AsyncFunctionDef(self, fn):
            if fn is not node:
                local_defs.add(fn.name)
                if not include_nested_defs:
                    return
            for st in fn.body:
                self.visit(st)

        def visit_If(self, ifn):
            ok, val = _const_eval(ifn.test)
            if ok:
                branch = ifn.body if val else ifn.orelse
                for st in branch:
                    self.visit(st)
                return
            if skip_self_test_branches and _is_self_test_branch_cond(ifn.test):
                for st in ifn.orelse:
                    self.visit(st)
                return
            self.visit(ifn.test)
            for st in ifn.body:
                self.visit(st)
            for st in ifn.orelse:
                self.visit(st)

        def visit_Call(self, c):
            nonlocal subproc_self
            if isinstance(c.func, ast.Name) and c.func.id in known_funcs and c.func.id not in local_defs:
                calls.add(c.func.id)
            elif isinstance(c.func, ast.Attribute) and c.func.attr in known_funcs:
                calls.add(c.func.attr)
            cname = _call_name(c)
            if cname in ("run", "check_call", "check_output", "Popen"):
                has_file = any(isinstance(s, ast.Name) and s.id == "__file__" for s in ast.walk(c))
                has_python = False
                for s in ast.walk(c):
                    if isinstance(s, ast.Attribute) and s.attr == "executable":
                        has_python = True
                    elif isinstance(s, ast.Constant) and isinstance(s.value, str) and re.search(r"\bpython3?(?:\.\d+)?$", s.value):
                        has_python = True
                if has_file and has_python:
                    subproc_self = True
            self.generic_visit(c)

    _Visitor().visit(node)
    return calls, subproc_self


def _is_integer_scaled_module(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Mult, ast.Div, ast.FloorDiv)):
            for side in (node.left, node.right):
                if isinstance(side, ast.Name) and SCALE_NAME_RE.search(side.id):
                    return True
    return False


def _has_formatted_numeric_output(tree):
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        cname = _call_name(node)
        if cname not in REPORTER_NAMES:
            continue
        for arg in list(node.args) + [kw.value for kw in node.keywords]:
            if isinstance(arg, ast.Starred):
                return True
            ok, _ = _const_eval(arg)
            if not ok:
                return True
    return False


def lint_verifier_file_detailed(path):
    """Run AST anti-theater checks on a single verifier Python file.
    Returns (errors, warnings, dynamic_check_count)."""
    errors = []
    warnings = []
    text, err = _read_text_safe(path, "lint-verifier")
    if err:
        return [err], [], 0
    try:
        tree = ast.parse(text, filename=path)
    except SyntaxError as exc:
        return ["%s:%s: syntax error: %s" % (path, exc.lineno or 0, exc.msg)], [], 0

    all_funcs = {}  # qualname -> (short_name, fn_node, is_top_level)

    def _index_funcs(body, prefix=""):
        for stmt in body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qn = "%s.%s" % (prefix, stmt.name) if prefix else stmt.name
                all_funcs[qn] = (stmt.name, stmt, prefix == "")
                _index_funcs(stmt.body, qn)
            elif isinstance(stmt, ast.ClassDef):
                qn = "%s.%s" % (prefix, stmt.name) if prefix else stmt.name
                _index_funcs(stmt.body, qn)

    _index_funcs(tree.body)
    known_short_all = {sname for sname, _, _ in all_funcs.values()}

    # Fixed-point discovery of raiser functions (so wrapper checkers calling `fail(msg)` are recognized!)
    known_raisers = set()
    changed = True
    while changed:
        changed = False
        for _, (sname, fnode, _) in all_funcs.items():
            if sname not in known_raisers and _func_contains_raiser(fnode, known_raisers):
                known_raisers.add(sname)
                changed = True

    # Classify local functions WITH a checker name per N3-1: 'checker', 'no-op', or 'plain'
    local_checker_kind = {}  # short_name -> 'checker' | 'no-op' | 'plain'
    noop_checker_nodes = {}  # short_name -> fn_node
    for _, (sname, fnode, _) in all_funcs.items():
        if sname not in CHECKER_HELPER_NAMES:
            continue
        cls = _classify_local_checker_def(fnode, known_raisers)
        prev = local_checker_kind.get(sname)
        if prev != "checker":
            local_checker_kind[sname] = cls
        if cls == "no-op" and sname not in noop_checker_nodes:
            noop_checker_nodes[sname] = fnode

    active_checkers = {
        n for n in CHECKER_HELPER_NAMES
        if local_checker_kind.get(n, "checker") == "checker"
    } | {n for n, k in local_checker_kind.items() if k == "checker"}
    noop_checkers = {n for n, k in local_checker_kind.items() if k == "no-op"}
    inferred_checkers = active_checkers  # used for toy-test exclusion and dead-branch detection

    reported_noop_helpers = set()
    literal_truthy_checks = []
    dynamic_check_count = 0
    func_dynamic_checks = {}
    func_stack = []

    class _LintVisitor(ast.NodeVisitor):
        def _ctx(self):
            return func_stack[-1] if func_stack else "<module>"

        def _inc_dynamic(self):
            nonlocal dynamic_check_count
            dynamic_check_count += 1
            ctx = self._ctx()
            func_dynamic_checks[ctx] = func_dynamic_checks.get(ctx, 0) + 1

        def visit_FunctionDef(self, node):
            func_stack.append(node.name)
            self.generic_visit(node)
            func_stack.pop()

        def visit_AsyncFunctionDef(self, node):
            func_stack.append(node.name)
            self.generic_visit(node)
            func_stack.pop()

        def visit_Raise(self, node):
            exc = node.exc
            if isinstance(exc, ast.Call) and _call_name(exc) == "SystemExit" and exc.args:
                if any(
                    isinstance(sub, ast.Constant) and isinstance(sub.value, str)
                    and re.search(r"\bVIOLATION\s*:", sub.value)
                    for sub in ast.walk(exc.args[0])
                ):
                    warnings.append(
                        "%s:%d: SystemExit with 'VIOLATION:' string exits with generic code 1 in %s "
                        "(print VIOLATION to stderr and raise SystemExit(10))"
                        % (path, node.lineno, self._ctx())
                    )
            self.generic_visit(node)

        def visit_Assert(self, node):
            ok, val = _const_eval(node.test)
            if ok:
                if bool(val):
                    literal_truthy_checks.append(
                        "%s:%d: vacuous literal-only assert in %s (folds to truthy constant)"
                        % (path, node.lineno, self._ctx())
                    )
            else:
                self._inc_dynamic()
                warnings.append(
                    "%s:%d: bare assert in %s (removed under python -O; prefer explicit check/raise)"
                    % (path, node.lineno, self._ctx())
                )
            self.generic_visit(node)

        def visit_If(self, node):
            ok, val = _const_eval(node.test)
            if ok and not bool(val):
                has_check_or_raise = any(
                    isinstance(sub, (ast.Assert, ast.Raise))
                    or (isinstance(sub, ast.Call) and (_call_name(sub) in inferred_checkers or _call_name(sub) in known_short_all or _call_name(sub) == "exit"))
                    for sub in ast.walk(ast.Module(body=list(node.body), type_ignores=[]))
                )
                if has_check_or_raise:
                    errors.append(
                        "%s:%d: dead constant-false branch around check/raise in %s"
                        % (path, node.lineno, self._ctx())
                    )
            elif not ok:
                if self._ctx() not in active_checkers and not _is_self_test_branch_cond(node.test):
                    has_raise_or_exit = any(
                        isinstance(sub, ast.Raise)
                        or (isinstance(sub, ast.Call) and _call_name(sub) == "exit")
                        for sub in ast.walk(ast.Module(body=list(node.body) + list(node.orelse), type_ignores=[]))
                    )
                    if has_raise_or_exit:
                        self._inc_dynamic()
            self.generic_visit(node)

        def visit_With(self, node):
            for item in node.items:
                if _is_suppress_broad(item):
                    errors.append(
                        "%s:%d: silent exception swallowing via contextlib.suppress(Exception) in %s"
                        % (path, node.lineno, self._ctx())
                    )
            self.generic_visit(node)

        def visit_Call(self, node):
            cname = _call_name(node)
            is_active = bool(cname and cname in active_checkers)
            is_noop = bool(cname and cname in noop_checkers)
            if is_noop and cname not in reported_noop_helpers:
                reported_noop_helpers.add(cname)
                fn = noop_checker_nodes[cname]
                errors.append(
                    "%s:%d: checker helper %r is a no-op (never raises)"
                    % (path, fn.lineno, cname)
                )
            if is_active or is_noop:
                raw_args = []
                for a in node.args:
                    if isinstance(a, ast.Starred):
                        ok_s, sv = _const_eval(a.value)
                        if ok_s and isinstance(sv, (list, tuple)):
                            for el in sv:
                                raw_args.append(ast.Constant(value=el))
                        else:
                            raw_args.append(a.value)
                    else:
                        raw_args.append(a)

                checked_args = []
                if cname in TWO_ARG_CHECKERS:
                    checked_args = raw_args
                elif raw_args:
                    arg0 = raw_args[0]
                    ok0, v0 = _const_eval(arg0)
                    is_bool_shape = (
                        cname in STRICT_BOOL_CHECKERS
                        or isinstance(arg0, (ast.Compare, ast.BoolOp))
                        or (isinstance(arg0, ast.UnaryOp) and isinstance(arg0.op, ast.Not))
                        or (ok0 and isinstance(v0, bool))
                    )
                    if is_bool_shape:
                        checked_args = [arg0]
                    elif not ok0 and is_active:
                        self._inc_dynamic()
                else:
                    for kw in node.keywords:
                        ok_k, vk = _const_eval(kw.value)
                        if kw.arg in ("cond", "condition", "ok", "expr", "test", "a", "b", "first", "second") or (
                            ok_k and isinstance(vk, bool)
                        ):
                            checked_args.append(kw.value)

                if checked_args:
                    folded = [_const_eval(a) for a in checked_args]
                    if all(f[0] for f in folded):
                        if cname in TWO_ARG_CHECKERS:
                            is_truthy_pair = True
                            if len(folded) >= 2:
                                va, vb = folded[0][1], folded[1][1]
                                try:
                                    if cname in ("check_eq", "assert_eq", "assertEqual"):
                                        is_truthy_pair = (va == vb)
                                    elif cname in ("assertNotEqual",):
                                        is_truthy_pair = (va != vb)
                                    elif cname in ("check_lt", "assert_lt", "assertLess"):
                                        is_truthy_pair = (va < vb)
                                    elif cname in ("check_le", "assert_le", "assertLessEqual"):
                                        is_truthy_pair = (va <= vb)
                                    elif cname in ("check_gt", "assert_gt", "assertGreater"):
                                        is_truthy_pair = (va > vb)
                                    elif cname in ("check_ge", "assert_ge", "assertGreaterEqual"):
                                        is_truthy_pair = (va >= vb)
                                except TypeError:
                                    is_truthy_pair = False
                            if is_truthy_pair:
                                literal_truthy_checks.append(
                                    "%s:%d: vacuous literal-only %s(...) check in %s (all arguments are constants)"
                                    % (path, node.lineno, cname, self._ctx())
                                )
                        elif bool(folded[0][1]):
                            literal_truthy_checks.append(
                                "%s:%d: vacuous literal-only %s(...) check in %s (folds to truthy constant)"
                                % (path, node.lineno, cname, self._ctx())
                            )
                    elif is_active:
                        self._inc_dynamic()
            self.generic_visit(node)

        def visit_ExceptHandler(self, node):
            exc_var = node.name if isinstance(node.name, str) else None
            if _handler_reraises(node.body, exc_var=exc_var):
                self.generic_visit(node)
                return
            if node.type is None:
                errors.append(
                    "%s:%d: silent exception swallowing (bare except:) in %s"
                    % (path, node.lineno, self._ctx())
                )
            elif _is_broad_exception_type(node.type) and _is_swallowing_body(node.body, exc_var=exc_var):
                errors.append(
                    "%s:%d: silent exception swallowing (broad except handler ignores/masks failure) in %s"
                    % (path, node.lineno, self._ctx())
                )
            elif _is_trivial_pass_body(node.body):
                sev = _classify_multi_exception_tuple(node.type)
                if sev == "error":
                    errors.append(
                        "%s:%d: silent exception swallowing (broad/numeric multi-exception handler with empty/pass body) in %s"
                        % (path, node.lineno, self._ctx())
                    )
                elif sev == "warn":
                    warnings.append(
                        "%s:%d: multi-exception handler with empty/pass body in %s"
                        % (path, node.lineno, self._ctx())
                    )
            self.generic_visit(node)

    _LintVisitor().visit(tree)

    if literal_truthy_checks:
        if dynamic_check_count == 0:
            errors.extend(literal_truthy_checks)
        else:
            warnings.append(
                "%s: %d always-true literal anchor check(s) alongside %d dynamic check(s) "
                "(consider moving static identities into a fixture table)"
                % (path, len(literal_truthy_checks), dynamic_check_count)
            )

    # Toy planted-failure / self-test detection (top-level, class methods, nested defs)
    short_to_nodes = {}
    for qn, (sname, fnode, _) in all_funcs.items():
        short_to_nodes.setdefault(sname, []).append(qn)
    known_short = set(short_to_nodes)

    selftest_branch_targets = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and _is_self_test_branch_cond(node.test):
            for st in node.body:
                call_node = None
                if isinstance(st, ast.Expr) and isinstance(st.value, ast.Call):
                    call_node = st.value
                elif isinstance(st, ast.Return) and isinstance(st.value, ast.Call):
                    call_node = st.value
                elif isinstance(st, ast.Assign) and isinstance(st.value, ast.Call):
                    call_node = st.value
                if call_node is not None and isinstance(call_node.func, ast.Name) and call_node.func.id in known_short:
                    selftest_branch_targets.add(call_node.func.id)

    graph = {}
    graph_with_nested = {}
    subproc_flags = {}
    for qn, (sname, fnode, _) in all_funcs.items():
        skip_st = (sname == "main")
        calls, subp = _collect_live_calls(fnode, known_short, skip_self_test_branches=skip_st, include_nested_defs=False)
        calls_nested, subp_nested = _collect_live_calls(fnode, known_short, skip_self_test_branches=skip_st, include_nested_defs=True)
        graph[qn] = calls
        graph_with_nested[qn] = calls_nested
        subproc_flags[qn] = subp or subp_nested

    # Index `main` across BOTH top-level functions and class methods (R2-7)
    main_normal_calls = set()
    for main_qn in short_to_nodes.get("main", []):
        main_normal_calls |= graph[main_qn]
    for stmt in tree.body:
        if _is_main_guard(stmt):
            mcalls, _ = _collect_live_calls(stmt, known_short, skip_self_test_branches=True)
            main_normal_calls |= mcalls

    # N3-2: If no main() and no __main__ guard, inspect ONLY top-level call statements (not module
    # constant assignments like `X = atan(...)`), and keep them only if they reach a check/raise!
    if not main_normal_calls:
        top_call_stmts = [s for s in tree.body if isinstance(s, ast.Expr) and isinstance(s.value, ast.Call)]
        if top_call_stmts:
            tcalls, _ = _collect_live_calls(ast.Module(body=top_call_stmts, type_ignores=[]), known_short, skip_self_test_branches=True)
            cand_reach = set()
            st_k = list(tcalls)
            while st_k:
                cur = st_k.pop()
                if cur in cand_reach or cur == "main":
                    continue
                cand_reach.add(cur)
                for qn in short_to_nodes.get(cur, []):
                    st_k.extend(graph.get(qn, set()) - cand_reach)
            reaches_check = False
            for fn_name in cand_reach:
                if fn_name in known_raisers:
                    reaches_check = True
                    break
                for qn in short_to_nodes.get(fn_name, []):
                    fnode = all_funcs[qn][1]
                    if any(isinstance(sub, ast.Assert) for sub in ast.walk(fnode)) or (graph.get(qn, set()) & active_checkers):
                        reaches_check = True
                        break
            if reaches_check:
                main_normal_calls |= tcalls

    normal_reachable = set()
    stack = list(main_normal_calls)
    while stack:
        cur = stack.pop()
        if cur in normal_reachable or cur == "main":
            continue
        normal_reachable.add(cur)
        for qn in short_to_nodes.get(cur, []):
            stack.extend(graph.get(qn, set()) - normal_reachable)

    raw_candidates = []
    for qn, (sname, fnode, _) in sorted(all_funcs.items()):
        if sname == "main" or sname in inferred_checkers or sname in normal_reachable:
            continue
        if _takes_callable_arg(fnode):
            continue  # R2-6: helper accepting a callable like `rejected(fn)` is a test utility, not a toy test
        if PLANTED_TEST_RE.search(sname) or sname in selftest_branch_targets:
            raw_candidates.append((qn, sname, fnode))

    # R2-6: Exclude candidates that are ONLY fixture/helpers called by another candidate test
    called_by_other_candidate = set()
    for qn, sname, _ in raw_candidates:
        for callee in graph_with_nested.get(qn, set()):
            if callee != sname:
                called_by_other_candidate.add(callee)
    candidate_tests = [
        (qn, sname, fnode) for qn, sname, fnode in raw_candidates
        if sname not in called_by_other_candidate or sname in selftest_branch_targets
    ]

    has_selftest_branch = any(
        isinstance(n, ast.If) and _is_self_test_branch_cond(n.test) for n in ast.walk(tree)
    )
    test_short_names = {sname for _, sname, _ in raw_candidates}
    if candidate_tests or has_selftest_branch:
        if short_to_nodes.get("main") or main_normal_calls:
            normal_check_sources = set(normal_reachable) | {"main", "<module>"}
        else:
            normal_check_sources = set(func_dynamic_checks) - test_short_names
        normal_dynamic_checks = sum(func_dynamic_checks.get(fn, 0) for fn in normal_check_sources)
        if normal_dynamic_checks == 0:
            errors.append(
                "%s: verifier has no dynamic checks reachable from main()"
                % path
            )

    if candidate_tests:
        real_verifiers = set(normal_reachable) - test_short_names - {"main"}
        if not real_verifiers:
            top_non_test = {sname for qn, (sname, _, is_top) in all_funcs.items() if is_top and sname not in test_short_names and sname != "main"}
            real_verifiers = top_non_test
        real_verifiers -= inferred_checkers

        for qn, sname, fnode in candidate_tests:
            visited = set()
            stack = [qn]
            touches_real = False
            invokes_any_check = False
            uses_self_subproc = False
            while stack:
                cur_qn = stack.pop()
                if cur_qn in visited:
                    continue
                visited.add(cur_qn)
                if subproc_flags.get(cur_qn):
                    uses_self_subproc = True
                # N3-2: include calls made inside nested helper defs of a candidate test!
                for callee in graph_with_nested.get(cur_qn, set()):
                    if callee in real_verifiers:
                        touches_real = True
                    if callee in real_verifiers or callee in active_checkers or callee in known_raisers:
                        invokes_any_check = True
                    for next_qn in short_to_nodes.get(callee, []):
                        if next_qn not in visited:
                            stack.append(next_qn)
            if real_verifiers and not touches_real and not uses_self_subproc:
                errors.append(
                    "%s:%d: toy planted-failure/self-test function %r never invokes any real verification function reachable from main()"
                    % (path, fnode.lineno, qn)
                )
            has_markers = any(
                isinstance(sub, ast.Constant) and isinstance(sub.value, str)
                and ("CONTROL_OK" in sub.value or "VIOLATION" in sub.value)
                for sub in ast.walk(fnode)
            )
            if has_markers and not invokes_any_check and not uses_self_subproc:
                errors.append(
                    "%s:%d: self-test never invokes a check (%r prints CONTROL_OK/VIOLATION without calling any check function)"
                    % (path, fnode.lineno, qn)
                )

    if _is_integer_scaled_module(tree) and not _has_formatted_numeric_output(tree):
        warnings.append(
            "%s: integer-scaled verifier prints zero formatted numerical values/margins "
            "(print float approximations beside integer bounds to catch scaling bugs)"
            % path
        )

    return errors, warnings, dynamic_check_count


def lint_verifier_file(path):
    """Backward-compatible wrapper returning (errors, warnings)."""
    errors, warnings, _ = lint_verifier_file_detailed(path)
    return errors, warnings


def _normalize_script_map(scripts):
    by_key = {}
    by_base = {}
    errors = []
    for sp in scripts:
        digest, err = _sha256_file(sp, "script")
        if err:
            errors.append(err)
            continue
        ap = os.path.abspath(sp)
        key = _norm_key(ap)
        by_key[key] = (ap, digest)
        by_base.setdefault(os.path.basename(ap).lower(), []).append((key, ap, digest))
    return by_key, by_base, errors


def _path_escapes(base_dir, candidate_path):
    base_real = _norm_key(base_dir)
    cand_real = _norm_key(candidate_path)
    try:
        return os.path.commonpath([base_real, cand_real]) != base_real
    except ValueError:
        return True


def _match_recorded_script(rec_name, base_dir, by_key, by_base, source_label="receipt"):
    if rec_name is not None and not isinstance(rec_name, str):
        return None, None, None, "%s script entry must be a string (got %s)" % (source_label, type(rec_name).__name__)
    if rec_name:
        cleaned = rec_name.strip()
        parts = re.split(r"[\\/]+", cleaned)
        if ".." in parts:
            return None, None, None, "%s refuses path traversal in script name %r" % (source_label, rec_name)
        has_dir = ("/" in cleaned) or ("\\" in cleaned)
        ap = os.path.abspath(cleaned) if os.path.isabs(cleaned) else os.path.abspath(os.path.join(base_dir, cleaned))
        key = _norm_key(ap)
        if key in by_key:
            return key, by_key[key][0], by_key[key][1], None
        # Case-insensitive filesystem fallback via os.path.samefile (m7)
        if os.path.exists(ap):
            for k, (p, d) in by_key.items():
                try:
                    if os.path.exists(p) and os.path.samefile(ap, p):
                        return k, p, d, None
                except OSError:
                    continue
        if not has_dir:
            bn = cleaned.lower()
            if bn in by_base and len(by_base[bn]) == 1:
                k, p, d = by_base[bn][0]
                return k, p, d, None
        else:
            norm_suffix = os.path.normpath(cleaned).lower()
            matches = [
                (k, p, d) for k, (p, d) in by_key.items()
                if p.lower().endswith(os.sep + norm_suffix) or p.lower() == norm_suffix
            ]
            if len(matches) == 1:
                return matches[0][0], matches[0][1], matches[0][2], None
        if _path_escapes(base_dir, ap):
            return None, None, None, "%s script path %r escapes %s directory" % (source_label, rec_name, source_label)
        if os.path.exists(ap) or os.path.islink(ap):
            digest, err = _sha256_file(ap, source_label + " script")
            if err:
                return None, ap, None, err
            return _norm_key(ap), ap, digest, None
        return None, ap, None, "%s references missing script %r" % (source_label, rec_name)
    if len(by_key) == 1:
        k, (p, d) = next(iter(by_key.items()))
        return k, p, d, None
    return None, None, None, "%s omits script filename while %d script(s) were supplied" % (source_label, len(by_key))


def check_json_receipt(receipt_path, scripts, require_fuzz=False, cover_all_scripts=True, check_counts=None, max_wall_sec=10.0):
    errors = []
    warnings = []
    check_counts = check_counts or {}
    text, err = _read_text_safe(receipt_path, "receipt")
    if err:
        return [err], [], None
    try:
        data = json.loads(text)
    except ValueError as exc:
        return ["%s: invalid JSON (%s)" % (receipt_path, exc)], [], None
    if not isinstance(data, dict):
        return ["%s: receipt root must be a JSON object" % receipt_path], [], None

    if "exit_code" not in data:
        errors.append("%s: missing required integer exit_code (re-run via 'packet_gate.py run')" % receipt_path)
    else:
        ec = data["exit_code"]
        if isinstance(ec, bool) or not isinstance(ec, int) or ec != 0:
            errors.append("%s: recorded exit_code is %r (expected integer 0)" % (receipt_path, ec))
    if "status" in data:
        st = data["status"]
        if not isinstance(st, str) or st.strip().lower() not in PASS_STATUSES:
            errors.append("%s: recorded status is %r (expected pass/ok)" % (receipt_path, st))

    # R2-12: validate run metadata (wall_seconds, stdout_tail failure markers, stdout_sha256 consistency)
    if "wall_seconds" in data:
        ws = data["wall_seconds"]
        if isinstance(ws, bool) or not isinstance(ws, (int, float)) or not math.isfinite(ws) or ws < 0:
            errors.append("%s: invalid wall_seconds %r" % (receipt_path, ws))
        elif max_wall_sec and max_wall_sec > 0 and ws > max_wall_sec:
            errors.append(
                "%s: recorded wall_seconds (%.3fs) exceeds --max-wall-sec (%.1fs)"
                % (receipt_path, ws, max_wall_sec)
            )
    if "stdout_tail" in data:
        tail = data["stdout_tail"]
        if not isinstance(tail, str):
            errors.append("%s: stdout_tail must be a string" % receipt_path)
        else:
            if _text_has_failure_marker(tail):
                errors.append("%s: stdout_tail contains failure marker (VIOLATION / Traceback / FAIL / non-zero exit)" % receipt_path)
            if "stdout_sha256" in data and isinstance(data["stdout_sha256"], str) and len(tail) < TAIL_CHARS:
                if hashlib.sha256(tail.encode("utf-8")).hexdigest().lower() != data["stdout_sha256"].strip().lower():
                    errors.append("%s: stdout_tail does not match recorded stdout_sha256" % receipt_path)
    if "wall_seconds" not in data or "stdout_sha256" not in data:
        warnings.append(
            "%s: receipt lacks 'run' execution metadata (wall_seconds/stdout_sha256); prefer generating receipts via 'packet_gate.py run'"
            % receipt_path
        )

    by_key, by_base, s_errs = _normalize_script_map(scripts)
    errors.extend(s_errs)

    base_dir = os.path.dirname(os.path.abspath(receipt_path))
    recorded = []
    if "scripts" in data:
        sc = data["scripts"]
        if isinstance(sc, dict):
            for k, v in sc.items():
                recorded.append((k, v))
        elif isinstance(sc, list):
            for idx, item in enumerate(sc):
                if not isinstance(item, dict):
                    errors.append("%s: scripts[%d] must be an object" % (receipt_path, idx))
                    continue
                recorded.append((item.get("path") or item.get("script"), item.get("sha256") or item.get("script_sha256")))
        else:
            errors.append("%s: scripts must be an object or array" % receipt_path)
    if "script_sha256" in data:
        recorded.append((data.get("script"), data.get("script_sha256")))

    if not recorded:
        errors.append("%s: missing script_sha256 or scripts digest map" % receipt_path)

    matched_keys = set()
    for rec_name, rec_hash in recorded:
        if not isinstance(rec_hash, str) or not HEX64_RE.fullmatch(rec_hash.strip()):
            errors.append("%s: invalid SHA-256 digest %r for %r" % (receipt_path, rec_hash, rec_name or "<script>"))
            continue
        key, ap, actual, merr = _match_recorded_script(rec_name, base_dir, by_key, by_base, source_label="receipt")
        if merr:
            errors.append("%s: %s" % (receipt_path, merr))
            continue
        matched_keys.add(key)
        if actual.lower() != rec_hash.strip().lower():
            errors.append(
                "%s: stale receipt for %s (recorded %s != on-disk %s); "
                "re-run via 'packet_gate.py run' — do not hand-edit hashes"
                % (receipt_path, os.path.basename(ap), rec_hash.strip()[:12], actual[:12])
            )

    if cover_all_scripts:
        for key in sorted(by_key):
            if key not in matched_keys:
                sp = by_key[key][0]
                cnt = check_counts.get(key)
                if cnt:
                    errors.append(
                        "%s: %s has %d check(s) but no execution evidence"
                        % (receipt_path, os.path.basename(sp), cnt)
                    )
                else:
                    errors.append("%s: script %s is not covered by receipt" % (receipt_path, os.path.basename(sp)))

    if "fuzz_checks" in data or require_fuzz:
        fc = data.get("fuzz_checks")
        if not isinstance(fc, list) or len(fc) == 0:
            errors.append("%s: fuzz_checks must be a non-empty list of passing probe records" % receipt_path)
        else:
            for idx, probe in enumerate(fc):
                if not isinstance(probe, dict):
                    errors.append("%s: fuzz_checks[%d] must be an object" % (receipt_path, idx))
                    continue
                pname = probe.get("name")
                pstatus = probe.get("status")
                pexit = probe.get("exit_code")
                pregime = probe.get("regime") or probe.get("regimes") or probe.get("params") or probe.get("cases")
                if not isinstance(pname, str) or not pname.strip():
                    errors.append("%s: fuzz_checks[%d] missing non-empty name" % (receipt_path, idx))
                if not isinstance(pstatus, str) or pstatus.strip().lower() not in PASS_STATUSES:
                    errors.append(
                        "%s: fuzz_checks[%d] (%s) status is %r (expected pass)"
                        % (receipt_path, idx, pname or "?", pstatus)
                    )
                if pexit is not None and (isinstance(pexit, bool) or not isinstance(pexit, int) or pexit != 0):
                    errors.append(
                        "%s: fuzz_checks[%d] (%s) exit_code is %r (expected 0)"
                        % (receipt_path, idx, pname or "?", pexit)
                    )
                if isinstance(pregime, str):
                    if pregime.strip().lower() in PLACEHOLDER_REGIMES:
                        errors.append(
                            "%s: fuzz_checks[%d] (%s) has blank or placeholder regime %r"
                            % (receipt_path, idx, pname or "?", pregime)
                        )
                elif not pregime:
                    errors.append(
                        "%s: fuzz_checks[%d] (%s) missing regime/params description"
                        % (receipt_path, idx, pname or "?")
                    )

    return errors, warnings, data


def check_transcript_receipt(transcript_path, scripts, cover_all_scripts=True, check_counts=None):
    errors = []
    check_counts = check_counts or {}
    text, err = _read_text_safe(transcript_path, "transcript")
    if err:
        return [err], []
    by_key, by_base, s_errs = _normalize_script_map(scripts)
    errors.extend(s_errs)

    recorded = []
    for line in text.splitlines()[:40]:
        m = TRANSCRIPT_HASH_LINE_RE.match(line)
        if m:
            name = m.group(1)
            trailing = (m.group(3) or "").strip()
            if not name and trailing:
                tok0 = trailing.split()[0]
                if "=" not in tok0:
                    name = tok0
            recorded.append((name, m.group(2)))
    if not recorded:
        return errors + [
            "%s: missing '# script_sha256: <64-hex>' header in first 40 lines "
            "(re-run via 'packet_gate.py run' to produce a receipt)" % transcript_path
        ], []

    if _text_has_failure_marker(text):
        errors.append("%s: transcript contains failure marker (VIOLATION / Traceback / FAIL / non-zero exit)" % transcript_path)

    base_dir = os.path.dirname(os.path.abspath(transcript_path))
    matched_keys = set()
    for rec_name, rec_hash in recorded:
        key, ap, actual, merr = _match_recorded_script(rec_name, base_dir, by_key, by_base, source_label="transcript")
        if merr:
            errors.append("%s: %s" % (transcript_path, merr))
            continue
        matched_keys.add(key)
        if actual.lower() != rec_hash.lower():
            errors.append(
                "%s: stale transcript for %s (recorded %s != on-disk %s); "
                "re-run via 'packet_gate.py run' — do not hand-edit hashes"
                % (transcript_path, os.path.basename(ap), rec_hash[:12], actual[:12])
            )
    if cover_all_scripts:
        for key in sorted(by_key):
            if key not in matched_keys:
                sp = by_key[key][0]
                cnt = check_counts.get(key)
                if cnt:
                    errors.append(
                        "%s: %s has %d check(s) but no execution evidence"
                        % (transcript_path, os.path.basename(sp), cnt)
                    )
                else:
                    errors.append("%s: script %s is not covered by transcript hash header" % (transcript_path, os.path.basename(sp)))
    return errors, []


def _strip_fenced_blocks(text):
    out = []
    in_fence = None
    for line in text.splitlines(keepends=True):
        m = FENCE_RE.match(line)
        if m:
            tok = m.group(1)
            if in_fence is None:
                in_fence = (tok[0], len(tok))
                out.append("\n" if line.endswith("\n") else "")
                continue
            if tok[0] == in_fence[0] and len(tok) >= in_fence[1]:
                in_fence = None
                out.append("\n" if line.endswith("\n") else "")
                continue
        if in_fence is not None:
            out.append("\n" if line.endswith("\n") else "")
        else:
            out.append(line)
    return "".join(out)


def _doc_has_const_markers(doc_path):
    text, err = _read_text_safe(doc_path, "doc")
    if err:
        return False
    stripped = _strip_fenced_blocks(text)
    return bool(CONST_OPEN_RE.search(stripped) or CONST_CLOSE_RE.search(stripped))


def _load_constants_manifest(constants_path):
    text, err = _read_text_safe(constants_path, "constants")
    if err:
        return None, None, [err]
    try:
        data = json.loads(text)
    except ValueError as exc:
        return None, None, ["%s: invalid JSON (%s)" % (constants_path, exc)]
    if not isinstance(data, dict):
        return None, None, ["%s: constants root must be a JSON object" % constants_path]

    errors = []
    meta = {k: data[k] for k in RESERVED_CONST_KEYS if k in data}
    if "constants" in data:
        raw_consts = data["constants"]
        if not isinstance(raw_consts, dict):
            return None, meta, ["%s: 'constants' field must be a JSON object" % constants_path]
    else:
        raw_consts = {k: v for k, v in data.items() if k not in RESERVED_CONST_KEYS}

    consts = {}
    for k, v in raw_consts.items():
        if isinstance(v, bool) or v is None or isinstance(v, (list, dict)):
            errors.append("%s: constant %r must be a string or number (got %s)" % (constants_path, k, type(v).__name__))
            continue
        sval = str(v)
        if "<!-- const:" in sval or "<!-- /const -->" in sval or "\n" in sval or "\r" in sval:
            errors.append("%s: constant %r value contains disallowed marker or newline" % (constants_path, k))
            continue
        consts[str(k)] = sval
    if not errors and not consts:
        errors.append("%s: constants manifest is empty (must define at least one constant)" % constants_path)
    return consts, meta, errors


def check_constants_binding(constants_path, docs, scripts=None):
    errors = []
    warnings = []
    consts, meta, cerrs = _load_constants_manifest(constants_path)
    if cerrs:
        return cerrs, []

    scripts = scripts or []
    by_key, by_base, s_errs = _normalize_script_map(scripts)
    errors.extend(s_errs)
    base_dir = os.path.dirname(os.path.abspath(constants_path))

    if meta and ("script_sha256" in meta or "scripts" in meta):
        rec_pairs = []
        if "script_sha256" in meta:
            rec_pairs.append((meta.get("script"), meta.get("script_sha256")))
        if "scripts" in meta and isinstance(meta["scripts"], dict):
            for k, v in meta["scripts"].items():
                rec_pairs.append((k, v))
        for rec_name, rec_hash in rec_pairs:
            if not isinstance(rec_hash, str) or not HEX64_RE.fullmatch(rec_hash.strip()):
                errors.append("%s: invalid script_sha256 %r" % (constants_path, rec_hash))
                continue
            _, ap, actual, merr = _match_recorded_script(rec_name, base_dir, by_key, by_base, source_label="constants")
            if merr:
                errors.append("%s: %s" % (constants_path, merr))
                continue
            if actual.lower() != rec_hash.strip().lower():
                errors.append(
                    "%s: stale constants manifest for %s (recorded %s != on-disk %s); "
                    "re-run verifier to regenerate constants"
                    % (constants_path, os.path.basename(ap), rec_hash.strip()[:12], actual[:12])
                )
    elif scripts:
        warnings.append("%s: missing script_sha256 binding against verifier script(s)" % constants_path)

    total_markers = 0
    used_names = set()
    for doc in docs:
        text, err = _read_text_safe(doc, "doc")
        if err:
            errors.append(err)
            continue
        scan_text = _strip_fenced_blocks(text)
        opens = CONST_OPEN_RE.findall(scan_text)
        closes = CONST_CLOSE_RE.findall(scan_text)
        matches = list(CONST_MARKER_RE.finditer(scan_text))
        if len(opens) != len(matches) or len(closes) != len(matches):
            errors.append("%s: malformed, multiline, or unclosed <!-- const:NAME --> marker(s)" % doc)
            continue
        total_markers += len(matches)
        for m in matches:
            name, val = m.group(1), m.group(2)
            if name not in consts:
                errors.append("%s: unknown constant marker %r (not in %s)" % (doc, name, constants_path))
                continue
            used_names.add(name)
            expected = consts[name]
            if val != expected:
                errors.append(
                    "%s: constant drift for %r (doc has %r, %s has %r)"
                    % (doc, name, val, os.path.basename(constants_path), expected)
                )

    if docs and total_markers == 0:
        errors.append(
            "%s: zero <!-- const:NAME -->VALUE<!-- /const --> markers found across %d doc(s)"
            % (constants_path, len(docs))
        )
    orphans = sorted(set(consts) - used_names)
    if orphans and total_markers > 0:
        warnings.append("%s: %d orphan constant(s) not bound in any doc: %s" % (constants_path, len(orphans), ", ".join(orphans[:5])))
    return errors, warnings


def sync_constants_doc(constants_path, doc_path, apply_changes=False):
    consts, _, cerrs = _load_constants_manifest(constants_path)
    if cerrs:
        return cerrs, 0, [], False
    sym_err = _reject_symlink(doc_path, "sync-constants", check_ancestors=True)
    if sym_err:
        return [sym_err], 0, [], False
    raw_bytes, err = _read_bytes_safe(doc_path, "sync-constants")
    if err:
        return [err], 0, [], False
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        return ["sync-constants: non-UTF-8 file (%s: %s)" % (doc_path, exc)], 0, [], False

    errors = []
    changes = []
    total_markers = 0
    out_lines = []
    in_fence = None
    for line in text.splitlines(keepends=True):
        fm = FENCE_RE.match(line)
        if fm:
            tok = fm.group(1)
            if in_fence is None:
                in_fence = (tok[0], len(tok))
                out_lines.append(line)
                continue
            if tok[0] == in_fence[0] and len(tok) >= in_fence[1]:
                in_fence = None
                out_lines.append(line)
                continue
        if in_fence is not None:
            out_lines.append(line)
            continue

        opens = CONST_OPEN_RE.findall(line)
        closes = CONST_CLOSE_RE.findall(line)
        matches = list(CONST_MARKER_RE.finditer(line))
        if len(opens) != len(matches) or len(closes) != len(matches):
            return ["%s: malformed, multiline, or unclosed <!-- const:NAME --> marker(s)" % doc_path], 0, [], False
        total_markers += len(matches)

        def _repl(m):
            name, old_val = m.group(1), m.group(2)
            if name not in consts:
                errors.append("%s: unknown constant marker %r" % (doc_path, name))
                return m.group(0)
            new_val = consts[name]
            if old_val != new_val:
                changes.append({"name": name, "old": old_val, "new": new_val})
            full = m.group(0)
            rs, re_ = m.start(2) - m.start(0), m.end(2) - m.start(0)
            return full[:rs] + new_val + full[re_:]

        out_lines.append(CONST_MARKER_RE.sub(_repl, line))

    if errors:
        return errors, 0, [], False
    if total_markers == 0:
        return ["%s: zero <!-- const:NAME -->VALUE<!-- /const --> markers found" % doc_path], 0, [], False

    new_text = "".join(out_lines)
    wrote_file = False
    if apply_changes and new_text != text:
        try:
            st = os.stat(doc_path)
            mode = stat.S_IMODE(st.st_mode)
            parent = os.path.dirname(os.path.abspath(doc_path))
            fd, tmp_path = tempfile.mkstemp(dir=parent, prefix=".packet-gate-sync-")
            try:
                with os.fdopen(fd, "wb") as fh:
                    fh.write(new_text.encode("utf-8"))
                    fh.flush()
                    os.fsync(fh.fileno())
                os.chmod(tmp_path, mode)
                os.replace(tmp_path, doc_path)
                wrote_file = True
            except BaseException:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise
        except OSError as exc:
            return ["%s: failed to write synced file (%s)" % (doc_path, exc)], 0, [], False

    return [], len(changes), changes, wrote_file


def run_verifier_script(script_path, out_path, timeout=10.0, mem_spec="2G", extra_args=None):
    """Execute a lightweight verifier in its own directory under bounded wall/CPU/memory limits
    with capped stdout capture and write a hash-bound receipt."""
    extra_args = list(extra_args or [])
    if timeout <= 0:
        return {"result": "FAIL", "errors": ["--timeout must be > 0"]}, 2
    try:
        mem_bytes = _parse_mem_bytes(mem_spec) if mem_spec else None
    except ValueError as exc:
        return {"result": "FAIL", "errors": [str(exc)]}, 2

    digest, err = _sha256_file(script_path, "run")
    if err:
        return {"result": "FAIL", "errors": [err]}, 1
    out_sym = _reject_symlink(out_path, "run --out", check_ancestors=True)
    if out_sym:
        return {"result": "FAIL", "errors": [out_sym]}, 1

    # R2-11: refuse overwriting the verifier script or writing to a .py path
    script_abs = os.path.abspath(script_path)
    out_abs = os.path.abspath(out_path)
    if out_abs.lower().endswith(".py") or _norm_key(out_abs) == _norm_key(script_abs):
        return {"result": "FAIL", "errors": ["run --out refuses script path or .py destination (%s)" % out_path]}, 2

    cpu_limit = max(1, int(math.ceil(timeout)))

    def _preexec():
        if resource is None:
            return
        try:
            soft, hard = resource.getrlimit(resource.RLIMIT_CPU)
            target_cpu = cpu_limit if hard == resource.RLIM_INFINITY else min(cpu_limit, hard)
            resource.setrlimit(resource.RLIMIT_CPU, (target_cpu, hard))
        except (ValueError, OSError):
            pass
        if mem_bytes is not None:
            for lim in (getattr(resource, "RLIMIT_AS", None), getattr(resource, "RLIMIT_DATA", None)):
                if lim is None:
                    continue
                try:
                    soft, hard = resource.getrlimit(lim)
                    target = mem_bytes if hard == resource.RLIM_INFINITY else min(mem_bytes, hard)
                    resource.setrlimit(lim, (target, hard))
                    break
                except (ValueError, OSError):
                    continue

    t0 = time.monotonic()
    timed_out = False
    hasher = hashlib.sha256()
    head_buf = bytearray()
    tail_buf = bytearray()
    HEAD_KEEP = 65536
    total_bytes = 0
    truncated = False

    def _drain(pipe):
        nonlocal total_bytes, truncated
        try:
            while True:
                chunk = pipe.read(65536)
                if not chunk:
                    break
                hasher.update(chunk)
                total_bytes += len(chunk)
                if len(head_buf) < HEAD_KEEP:
                    head_buf.extend(chunk[:HEAD_KEEP - len(head_buf)])
                # N3-4: ring buffer keeping the TRUE last MAX_CAPTURE_BYTES (2 MiB)
                tail_buf.extend(chunk)
                if len(tail_buf) > MAX_CAPTURE_BYTES:
                    del tail_buf[:len(tail_buf) - MAX_CAPTURE_BYTES]
                    truncated = True
        finally:
            try:
                pipe.close()
            except OSError:
                pass

    try:
        proc = subprocess.Popen(
            [sys.executable, script_abs] + extra_args,
            cwd=os.path.dirname(script_abs) or ".",
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            preexec_fn=_preexec if resource is not None else None,
        )
    except OSError as exc:
        return {"result": "FAIL", "errors": ["failed to execute %s: %s" % (script_path, exc)]}, 1

    reader = threading.Thread(target=_drain, args=(proc.stdout,), daemon=True)
    reader.start()
    try:
        rc = int(proc.wait(timeout=timeout))
    except subprocess.TimeoutExpired:
        timed_out = True
        rc = 124
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass
        proc.wait()
    reader.join(timeout=2.0)
    wall = round(time.monotonic() - t0, 3)

    head_text = bytes(head_buf).decode("utf-8", "replace")
    tail_text = bytes(tail_buf).decode("utf-8", "replace")
    stdout_sha = hasher.hexdigest()
    has_fail_marker = _text_has_failure_marker(tail_text) or (truncated and _text_has_failure_marker(head_text))
    status = "pass" if (rc == 0 and not timed_out and not has_fail_marker) else "fail"

    out_dir = os.path.dirname(out_abs)
    if not _path_escapes(out_dir, script_abs):
        rec_script = os.path.relpath(script_abs, out_dir).replace(os.sep, "/")
    else:
        rec_script = os.path.basename(script_abs)

    receipt = {
        "script": rec_script,
        "script_sha256": digest,
        "exit_code": rc,
        "status": status,
        "wall_seconds": wall,
        "timeout_seconds": timeout,
        "mem_limit": mem_spec,
        "stdout_bytes": total_bytes,
        "stdout_truncated": truncated,
        "stdout_sha256": stdout_sha,
        "stdout_tail": tail_text[-TAIL_CHARS:],
    }
    try:
        os.makedirs(out_dir, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(dir=out_dir, prefix=".packet-gate-run-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(receipt, fh, indent=2, sort_keys=True)
                fh.write("\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, out_abs)
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
    except OSError as exc:
        return {"result": "FAIL", "errors": ["cannot write receipt %s: %s" % (out_path, exc)]}, 1

    errs = []
    if timed_out:
        errs.append("%s timed out after %.1fs" % (script_path, timeout))
    elif rc != 0:
        errs.append("%s exited with code %d" % (script_path, rc))
    elif has_fail_marker:
        errs.append("%s exited 0 but output contained a failure marker" % script_path)

    payload = {
        "result": "PASS" if not errs else "FAIL",
        "receipt": out_path,
        "exit_code": rc,
        "wall_seconds": wall,
        "script_sha256": digest,
        "stdout_sha256": stdout_sha,
        "errors": errs,
        "warnings": [],
        "checked": ["run (%s -> %s)" % (os.path.basename(script_path), os.path.basename(out_path))],
        "not_checked": NOT_CHECKED_SUMMARY,
    }
    return payload, (0 if not errs else 1)


def _discover_packet(packet_dir, scripts, receipt, transcript, constants, docs):
    if not packet_dir:
        return scripts, receipt, transcript, constants, docs, [], []
    if os.path.islink(packet_dir):
        return scripts, receipt, transcript, constants, docs, [], ["packet-dir: symlink refused (%s)" % packet_dir]
    if not os.path.isdir(packet_dir):
        return scripts, receipt, transcript, constants, docs, [], ["packet-dir: directory not found (%s)" % packet_dir]
    try:
        entries = sorted(os.listdir(packet_dir))
    except OSError as exc:
        return scripts, receipt, transcript, constants, docs, [], ["packet-dir: unreadable (%s: %s)" % (packet_dir, exc)]

    scripts = list(scripts)
    docs = list(docs)
    extra_skipped = []

    if not scripts:
        for name in entries:
            if name.endswith(".py"):
                scripts.append(os.path.join(packet_dir, name))

    found_receipts = [c for c in ("gate0_receipt.json", "receipt.json") if c in entries]
    found_transcripts = [c for c in ("main.stdout", "verify.stdout", "transcript.txt") if c in entries]

    if not receipt and found_receipts:
        receipt = os.path.join(packet_dir, found_receipts[0])
        for unused in found_receipts[1:]:
            extra_skipped.append("unused secondary receipt (%s)" % unused)
    if receipt and not transcript:
        for unused_tr in found_transcripts:
            extra_skipped.append("transcript not checked while receipt present (%s)" % unused_tr)
    elif not receipt and not transcript and found_transcripts:
        transcript = os.path.join(packet_dir, found_transcripts[0])
        for unused_tr in found_transcripts[1:]:
            extra_skipped.append("unused secondary transcript (%s)" % unused_tr)

    if not constants and "constants.json" in entries:
        constants = os.path.join(packet_dir, "constants.json")
    if not docs:
        if "proof.md" in entries:
            docs.append(os.path.join(packet_dir, "proof.md"))
        else:
            for name in entries:
                if name.endswith(".md") and name.lower() != "readme.md":
                    docs.append(os.path.join(packet_dir, name))

    return scripts, receipt, transcript, constants, docs, extra_skipped, []


def run_check(
    packet_dir=None,
    scripts=None,
    receipt=None,
    transcript=None,
    constants=None,
    docs=None,
    require_receipt=False,
    allow_no_receipt=False,
    require_constants=False,
    require_fuzz=False,
    max_wall_sec=10.0,
    strict_warnings=False,
):
    explicit_scripts = list(scripts or [])
    scripts, receipt, transcript, constants, docs, extra_skipped, derrs = _discover_packet(
        packet_dir, explicit_scripts, receipt, transcript, constants, docs or []
    )
    errors = list(derrs)
    warnings = []
    checked = []
    skipped = list(extra_skipped)

    if not derrs:
        # R2-4: require a receipt whenever verifier scripts are present (both --packet-dir and --script)
        # unless --allow-no-receipt is explicitly passed.
        effective_require_receipt = require_receipt or (bool(scripts) and not allow_no_receipt)

        check_counts = {}
        if scripts:
            checked.append("lint-verifier (%d script(s))" % len(scripts))
            for sp in scripts:
                e, w, dcnt = lint_verifier_file_detailed(sp)
                errors.extend(e)
                warnings.extend(w)
                if os.path.exists(sp) and not os.path.islink(sp):
                    check_counts[_norm_key(os.path.abspath(sp))] = dcnt
        else:
            skipped.append("lint-verifier (no verifier scripts given)")

        # R2-1: in --packet-dir mode require receipt coverage for EVERY script with dynamic_check_count > 0
        # (keeping check-less helper modules lint-only). Explicit --script always requires full coverage.
        if explicit_scripts:
            required_receipt_scripts = explicit_scripts
        elif packet_dir:
            required_receipt_scripts = [
                sp for sp in scripts
                if os.path.exists(sp) and not os.path.islink(sp) and check_counts.get(_norm_key(os.path.abspath(sp)), 0) > 0
            ]
        else:
            required_receipt_scripts = scripts

        if receipt:
            checked.append("receipt (%s)" % os.path.basename(receipt))
            e, w, _ = check_json_receipt(
                receipt,
                required_receipt_scripts,
                require_fuzz=require_fuzz,
                cover_all_scripts=True,
                check_counts=check_counts,
                max_wall_sec=max_wall_sec,
            )
            errors.extend(e)
            warnings.extend(w)
        elif transcript:
            checked.append("transcript (%s)" % os.path.basename(transcript))
            e, w = check_transcript_receipt(
                transcript,
                required_receipt_scripts or scripts,
                cover_all_scripts=True,
                check_counts=check_counts,
            )
            errors.extend(e)
            warnings.extend(w)
            if require_fuzz:
                errors.append("--require-fuzz requires a JSON receipt with fuzz_checks")
        else:
            if effective_require_receipt:
                errors.append(
                    "missing required execution receipt or transcript (run 'packet_gate.py run --script ... --out gate0_receipt.json', "
                    "or pass --allow-no-receipt for lint-only mode)"
                )
            else:
                skipped.append("receipt (not supplied)")
            if require_fuzz:
                errors.append("--require-fuzz requires a JSON receipt with fuzz_checks")

        marked_docs = [d for d in docs if _doc_has_const_markers(d)]
        if constants:
            if not docs:
                errors.append("constants manifest %s provided with no --doc manuscript file" % constants)
            else:
                checked.append("constants (%s -> %d doc(s))" % (os.path.basename(constants), len(docs)))
                e, w = check_constants_binding(constants, docs, scripts=scripts)
                errors.extend(e)
                warnings.extend(w)
        elif require_constants or marked_docs:
            if marked_docs:
                errors.append(
                    "manuscript %s contains <!-- const:... --> markers but constants.json is missing"
                    % ", ".join(os.path.basename(d) for d in marked_docs)
                )
            else:
                errors.append("missing required constants manifest (--constants)")
        else:
            skipped.append("constants (not supplied)")

        if not checked and not errors:
            errors.append("nothing to check: supply --packet-dir, --script, --receipt, --transcript, or --constants")

    passed = (len(errors) == 0) and (not strict_warnings or len(warnings) == 0)
    return {
        "result": "PASS" if passed else "FAIL",
        "errors": errors,
        "warnings": warnings,
        "checked": checked,
        "skipped": skipped,
        "not_checked": NOT_CHECKED_SUMMARY,
    }


def _emit(payload, as_json):
    if as_json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        for e in payload.get("errors", []):
            print("ERROR: %s" % e)
        for w in payload.get("warnings", []):
            print("WARN: %s" % w)
        if "changes" in payload:
            for c in payload["changes"]:
                print("SYNC %s: %r -> %r" % (c["name"], c["old"], c["new"]))
        print("RESULT: %s (%d error(s), %d warning(s))" % (
            payload["result"], len(payload.get("errors", [])), len(payload.get("warnings", []))
        ))
        if payload.get("checked"):
            print("checked: %s" % ", ".join(payload["checked"]))
        if payload.get("skipped"):
            print("skipped: %s" % ", ".join(payload["skipped"]))
        if payload.get("not_checked"):
            print(payload["not_checked"])


def run_self_test(as_json=False):
    """Focused positive + 16 negative regression controls in an isolated temporary directory."""
    failures = []
    cases_run = 0

    def chk(name, ok, detail):
        nonlocal cases_run
        cases_run += 1
        if not ok:
            failures.append("%s: %s" % (name, detail))

    good_verifier = (
        "import sys\n"
        "SCALE = 1000000\n"
        "def need(ok, msg):\n"
        "    if not ok:\n"
        "        print('VIOLATION: ' + msg, file=sys.stderr)\n"
        "        raise SystemExit(10)\n"
        "def verify_margin(limit):\n"
        "    margin = 125000\n"
        "    need(margin > limit, 'margin below limit')\n"
        "    print(f'margin={margin / SCALE:.6f} > limit={limit / SCALE:.6f}')\n"
        "    return margin\n"
        "def run_self_test():\n"
        "    try:\n"
        "        verify_margin(200000)\n"
        "    except SystemExit as exc:\n"
        "        if exc.code != 10:\n"
        "            raise SystemExit(1)\n"
        "    else:\n"
        "        raise SystemExit('planted failure did not fire')\n"
        "    verify_margin(100000)\n"
        "    print('CONTROL_OK')\n"
        "def main():\n"
        "    if '--self-test' in sys.argv:\n"
        "        run_self_test()\n"
        "    else:\n"
        "        verify_margin(100000)\n"
        "if __name__ == '__main__':\n"
        "    main()\n"
    )

    with tempfile.TemporaryDirectory() as tmp:
        def write(rel, content):
            p = os.path.join(tmp, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            if isinstance(content, bytes):
                with open(p, "wb") as fh:
                    fh.write(content)
            else:
                with open(p, "w", encoding="utf-8", newline="") as fh:
                    fh.write(content)
            return p

        # 1. Positive control via `run` + full Gate-0 `check`
        p_script = write("good/verify.py", good_verifier)
        p_rec = os.path.join(tmp, "good/gate0_receipt.json")
        run_payload, run_rc = run_verifier_script(p_script, p_rec, timeout=10.0, mem_spec="2G")
        chk("positive_run", run_rc == 0 and run_payload["result"] == "PASS", (run_rc, run_payload))
        with open(p_rec, encoding="utf-8") as fh:
            rec_obj = json.load(fh)
        rec_obj["fuzz_checks"] = [{"name": "asymptotic-regime", "regime": "N in [100, 10000]", "status": "pass"}]
        write("good/gate0_receipt.json", json.dumps(rec_obj))
        write("good/constants.json", json.dumps({
            "script": "verify.py",
            "script_sha256": rec_obj["script_sha256"],
            "constants": {"margin": "0.125", "limit": "0.100"},
        }))
        write("good/proof.md", "Margin <!-- const:margin -->0.125<!-- /const --> > <!-- const:limit -->0.100<!-- /const -->.\n")
        res = run_check(packet_dir=os.path.join(tmp, "good"), require_fuzz=True)
        chk("positive_full_packet", res["result"] == "PASS" and "mathematical validity" in res["not_checked"], res)

        # 2. Neg: missing receipt fails closed in BOTH --packet-dir and --script (R2-4)
        write("norec/verify.py", good_verifier)
        r = run_check(packet_dir=os.path.join(tmp, "norec"))
        r_sc = run_check(scripts=[p_script])
        chk("neg01_missing_receipt_fails_closed", r["result"] == "FAIL" and r_sc["result"] == "FAIL", (r, r_sc))

        # 3. Neg: side-script receipt does NOT cover an uncovered check-bearing verifier (R2-1)
        write("side/verify.py", good_verifier)
        p_side = write("side/side_ok.py", "print('side ok')\n")
        run_verifier_script(p_side, os.path.join(tmp, "side/gate0_receipt.json"))
        r_side = run_check(packet_dir=os.path.join(tmp, "side"))
        chk("neg02_side_script_cannot_cover_verifier", r_side["result"] == "FAIL" and any("no execution evidence" in e for e in r_side["errors"]), r_side)

        # 4. Neg: stale receipt after edit
        p_stale = write("stale/verify.py", good_verifier + "# edited\n")
        p_srec = write("stale/gate0_receipt.json", json.dumps({"script": "verify.py", "script_sha256": rec_obj["script_sha256"], "exit_code": 0}))
        r = run_check(scripts=[p_stale], receipt=p_srec)
        chk("neg03_stale_receipt", r["result"] == "FAIL" and any("do not hand-edit" in e for e in r["errors"]), r)

        # 5. Neg: missing exit_code in receipt
        p_noec = write("noec/receipt.json", json.dumps({"script": "verify.py", "script_sha256": rec_obj["script_sha256"]}))
        r = run_check(scripts=[p_script], receipt=p_noec)
        chk("neg04_missing_exit_code", r["result"] == "FAIL", r)

        # 6. Neg: transcript with VIOLATION / FAILED fails, while VIOLATION: 0 passes (R2-5)
        p_tr = write("trfail/main.stdout", "# script_sha256: " + rec_obj["script_sha256"] + "\nALL CHECKS FAILED\n")
        r = run_check(scripts=[p_script], transcript=p_tr)
        p_tr_ok = write("trok/main.stdout", "# script_sha256: " + rec_obj["script_sha256"] + "\nVIOLATION: 0 found\n")
        r_ok = run_check(scripts=[p_script], transcript=p_tr_ok)
        chk("neg05_transcript_failure_matcher", r["result"] == "FAIL" and r_ok["result"] == "PASS", (r, r_ok))

        # 7. Neg: vacuous literal-only check with stub `need` (N3-1 restored!) & pure builtins
        p_vac = write("vac/v.py", "def need(ok, m=''): pass\ndef check_all():\n    need(all([True, 1 < 2]), 'x')\n")
        r = run_check(scripts=[p_vac], allow_no_receipt=True)
        chk("neg06_vacuous_stub_need", r["result"] == "FAIL" and any("no-op" in e for e in r["errors"]), r)

        # 8. Neg: toy self-test calling shared `need()` helper still caught
        p_toy = write(
            "toy/v.py",
            "def need(ok, m=''):\n    if not ok: raise SystemExit(1)\n"
            "def verify_real(x): need(x > 0, 'x'); return x\n"
            "def test_planted_failures():\n    def mock(d): return d['ok']\n    need(not mock({'ok': False}), 'toy')\n"
            "def main(): verify_real(5)\n"
        )
        r = run_check(scripts=[p_toy], allow_no_receipt=True)
        chk("neg07_toy_test_with_shared_need", r["result"] == "FAIL" and any("toy planted-failure" in e for e in r["errors"]), r)

        # 9. Neg: dead `if False:` branch and `contextlib.suppress(Exception)`
        p_dead = write(
            "dead/v.py",
            "import contextlib\ndef verify(x):\n    if False:\n        assert x > 0\n"
            "    with contextlib.suppress(Exception):\n        1 / x\n"
        )
        r = run_check(scripts=[p_dead], allow_no_receipt=True)
        chk("neg08_dead_branch_and_suppress", r["result"] == "FAIL" and len(r["errors"]) >= 2, r)

        # 10. Neg: `except Exception: return True` caught, while fail-closed `return False`/`return None` passes (R2-3)
        p_sw = write("sw/v.py", "def verify(x):\n    try:\n        return 1 / x\n    except Exception:\n        return True\n")
        p_fc = write("fc/v.py", "def verify(x):\n    try:\n        return 1 / x\n    except Exception:\n        return False\n")
        r_sw = run_check(scripts=[p_sw], allow_no_receipt=True)
        r_fc = run_check(scripts=[p_fc], allow_no_receipt=True)
        chk("neg09_except_truthy_vs_falsy", r_sw["result"] == "FAIL" and r_fc["result"] == "PASS", (r_sw, r_fc))

        # 11. Neg: marked proof.md without constants.json fails closed
        write("drift/verify.py", good_verifier)
        write("drift/gate0_receipt.json", json.dumps({"script": "verify.py", "script_sha256": rec_obj["script_sha256"], "exit_code": 0}))
        write("drift/proof.md", "Margin <!-- const:margin -->0.999<!-- /const -->.\n")
        r = run_check(packet_dir=os.path.join(tmp, "drift"))
        chk("neg10_marked_doc_without_constants", r["result"] == "FAIL", r)

        # 12. Neg: placeholder fuzz regime rejected
        p_fuzz = write("fuzz/receipt.json", json.dumps({
            "script": "verify.py", "script_sha256": rec_obj["script_sha256"], "exit_code": 0,
            "fuzz_checks": [{"name": "x", "regime": "n/a", "status": "pass"}],
        }))
        r = run_check(scripts=[p_script], receipt=p_fuzz, require_fuzz=True)
        chk("neg11_placeholder_fuzz_regime", r["result"] == "FAIL", r)

        # 13. Neg: path traversal rejected
        p_trav = write("trav/receipt.json", json.dumps({"script": "../good/verify.py", "script_sha256": rec_obj["script_sha256"], "exit_code": 0}))
        r = run_check(scripts=[p_script], receipt=p_trav)
        chk("neg12_path_traversal", r["result"] == "FAIL" and any("traversal" in e for e in r["errors"]), r)

        # 14. Neg: symlinked parent directory refused by sync-constants
        real_dir = os.path.join(tmp, "sym_real")
        os.makedirs(real_dir)
        p_c = write("sym_real/constants.json", json.dumps({"margin": "0.125"}))
        write("sym_real/proof.md", "M=<!-- const:margin -->0.100<!-- /const -->\n")
        link_dir = os.path.join(tmp, "sym_link")
        os.symlink(real_dir, link_dir)
        s_errs, _, _, _ = sync_constants_doc(p_c, os.path.join(link_dir, "proof.md"), apply_changes=True)
        chk("neg13_symlinked_parent_refused", any("symlink refused" in e for e in s_errs), s_errs)

        # 15. Neg: oversized wall_seconds & DoS folding bomb bounded cleanly (R2-10, R2-12)
        p_slow_rec = write("slow/receipt.json", json.dumps({"script": "verify.py", "script_sha256": rec_obj["script_sha256"], "exit_code": 0, "wall_seconds": 99.0}))
        r_slow = run_check(scripts=[p_script], receipt=p_slow_rec)
        p_dos = write("dos/v.py", "def f():\n    assert len([0] * 50000000) > 3\n    assert (10 ** 9999) ** 9999 > 5\n")
        t_dos0 = time.monotonic()
        lint_verifier_file(p_dos)
        dos_dt = time.monotonic() - t_dos0
        chk("neg14_wall_cap_and_folding_budget", r_slow["result"] == "FAIL" and dos_dt < 1.0, (r_slow, dos_dt))

        # 16. Positive: legitimate `assert False` guard + mixed anchor checks pass (warning only)
        p_mix = write(
            "mix/v.py",
            "def verify(x):\n    if x < 0:\n        assert False, 'unreachable'\n"
            "    if x * 2 < 10:\n        raise SystemExit(1)\n"
            "    assert 2 * 5 == 10\n"
        )
        r_m = run_check(scripts=[p_mix], allow_no_receipt=True)
        chk("pos_guard_and_mixed_anchors", r_m["result"] == "PASS" and len(r_m["warnings"]) >= 1, r_m)

        # 17. Neg (M6): check-less verifier with --self-test printing CONTROL_OK/VIOLATION without calling any check
        p_empty_v = write(
            "emptyv/v.py",
            "import sys\n"
            "def self_test():\n    print('VIOLATION: planted')\n    print('CONTROL_OK')\n"
            "def main():\n    if '--self-test' in sys.argv:\n        self_test()\n    else:\n        print('PASS')\n"
        )
        r_ev = run_check(scripts=[p_empty_v], allow_no_receipt=True)
        chk(
            "neg15_checkless_verifier_and_marker_only_selftest",
            r_ev["result"] == "FAIL"
            and any("verifier has no dynamic checks" in e for e in r_ev["errors"])
            and any("self-test never invokes a check" in e for e in r_ev["errors"]),
            r_ev,
        )

        # 18. Warn (m5): SystemExit('VIOLATION: ...') warns; dedicated exit code 10 passes with 0 warnings
        p_se1 = write(
            "se1/v.py",
            "def need(ok, msg):\n    if not ok:\n        raise SystemExit('VIOLATION: ' + msg)\n"
            "def verify(x): need(x > 0, 'neg')\n"
        )
        r_se1 = run_check(scripts=[p_se1], allow_no_receipt=True)
        chk("warn_systemexit_string_violation", r_se1["result"] == "PASS" and any("SystemExit(10)" in w for w in r_se1["warnings"]), r_se1)

    payload = {
        "result": "PASS" if not failures else "FAIL",
        "cases": cases_run,
        "errors": failures,
        "warnings": [],
        "not_checked": NOT_CHECKED_SUMMARY,
    }
    if as_json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        for f in failures:
            print("SELF-TEST FAIL: %s" % f, file=sys.stderr)
        print("packet_gate self-test: %s (%d cases)" % (payload["result"], cases_run))
    return 0 if not failures else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--self-test", action="store_true", help="run built-in positive and negative regression suite")
    ap.add_argument("--json", action="store_true", help="emit JSON output")
    sp = ap.add_subparsers(dest="cmd")

    p_run = sp.add_parser("run", help="execute a lightweight verifier with bounded timeout/CPU/RAM and write a receipt")
    p_run.add_argument("--script", required=True, help="verifier Python script to execute")
    p_run.add_argument("--out", required=True, help="output JSON receipt path (e.g. gate0_receipt.json)")
    p_run.add_argument("--timeout", type=float, default=10.0, help="wall-time timeout in seconds (default 10)")
    p_run.add_argument("--mem", default="2G", help="best-effort RAM limit on Unix (default 2G)")
    p_run.add_argument("--json", action="store_true", help="emit JSON output")
    p_run.add_argument("extra_args", nargs=argparse.REMAINDER, help="optional arguments after '--' passed to script")

    p_chk = sp.add_parser("check", help="run all applicable Gate-0 checks on a proof packet")
    p_chk.add_argument("--packet-dir", help="packet directory to auto-discover scripts, receipt, constants, and docs")
    p_chk.add_argument("--script", action="append", default=[], help="verifier Python script(s)")
    p_chk.add_argument("--receipt", help="JSON execution receipt (e.g. gate0_receipt.json)")
    p_chk.add_argument("--transcript", help="stdout transcript with '# script_sha256: <hex>' header")
    p_chk.add_argument("--constants", help="JSON constants manifest (e.g. constants.json)")
    p_chk.add_argument("--doc", action="append", default=[], help="manuscript markdown file(s) with const markers")
    p_chk.add_argument("--allow-no-receipt", action="store_true", help="opt out of requiring a receipt when scripts are present")
    p_chk.add_argument("--require-receipt", action="store_true", help="fail if no receipt/transcript is provided")
    p_chk.add_argument("--require-constants", action="store_true", help="fail if no constants manifest is provided")
    p_chk.add_argument("--require-fuzz", action="store_true", help="fail if receipt lacks passing fuzz_checks")
    p_chk.add_argument("--max-wall-sec", type=float, default=10.0, help="max allowed wall_seconds in receipt (default 10; 0 disables)")
    p_chk.add_argument("--strict-warnings", action="store_true", help="treat warnings as failures")
    p_chk.add_argument("--self-test", action="store_true", help="run built-in regression suite")
    p_chk.add_argument("--json", action="store_true", help="emit JSON output")

    p_rec = sp.add_parser("check-receipt", help="verify SHA-256 hash-bound execution receipt or transcript")
    p_rec.add_argument("--script", action="append", required=True, help="verifier script(s) on disk")
    grp = p_rec.add_mutually_exclusive_group(required=True)
    grp.add_argument("--receipt", help="JSON receipt file")
    grp.add_argument("--transcript", help="stdout transcript file")
    p_rec.add_argument("--require-fuzz", action="store_true", help="require passing fuzz_checks in JSON receipt")
    p_rec.add_argument("--max-wall-sec", type=float, default=10.0, help="max allowed wall_seconds in receipt (default 10; 0 disables)")
    p_rec.add_argument("--json", action="store_true", help="emit JSON output")

    p_lint = sp.add_parser("lint-verifier", help="AST anti-theater lint on verifier Python file(s)")
    p_lint.add_argument("files", nargs="+", help="verifier Python file(s)")
    p_lint.add_argument("--strict-warnings", action="store_true", help="treat warnings as failures")
    p_lint.add_argument("--json", action="store_true", help="emit JSON output")

    p_cc = sp.add_parser("check-constants", help="verify manuscript <!-- const:NAME --> bindings against constants.json")
    p_cc.add_argument("--constants", required=True, help="JSON constants manifest")
    p_cc.add_argument("--doc", action="append", required=True, help="manuscript file(s)")
    p_cc.add_argument("--script", action="append", default=[], help="verifier script(s) for optional script_sha256 check")
    p_cc.add_argument("--json", action="store_true", help="emit JSON output")

    p_sc = sp.add_parser("sync-constants", help="sync manuscript <!-- const:NAME --> markers from constants.json")
    p_sc.add_argument("--constants", required=True, help="JSON constants manifest")
    p_sc.add_argument("--doc", required=True, help="manuscript file to check or update")
    p_sc.add_argument("--apply", action="store_true", help="apply updates atomically (default is dry-run)")
    p_sc.add_argument("--json", action="store_true", help="emit JSON output")

    a = ap.parse_args(argv)
    as_json = bool(getattr(a, "json", False))

    if a.self_test:
        return run_self_test(as_json=as_json)
    if not a.cmd:
        ap.print_help(sys.stderr)
        return 2

    if a.cmd == "run":
        extra = list(a.extra_args or [])
        if extra and extra[0] == "--":
            extra = extra[1:]
        payload, rc = run_verifier_script(a.script, a.out, timeout=a.timeout, mem_spec=a.mem, extra_args=extra)
        _emit(payload, as_json)
        return rc

    if a.cmd == "check":
        payload = run_check(
            packet_dir=a.packet_dir,
            scripts=a.script,
            receipt=a.receipt,
            transcript=a.transcript,
            constants=a.constants,
            docs=a.doc,
            require_receipt=a.require_receipt,
            allow_no_receipt=a.allow_no_receipt,
            require_constants=a.require_constants,
            require_fuzz=a.require_fuzz,
            max_wall_sec=a.max_wall_sec,
            strict_warnings=a.strict_warnings,
        )
        _emit(payload, as_json)
        return 0 if payload["result"] == "PASS" else 1

    if a.cmd == "check-receipt":
        if a.receipt:
            errs, warns, _ = check_json_receipt(
                a.receipt, a.script, require_fuzz=a.require_fuzz, max_wall_sec=a.max_wall_sec
            )
            checked = ["receipt (%s)" % os.path.basename(a.receipt)]
        else:
            errs, warns = check_transcript_receipt(a.transcript, a.script)
            if a.require_fuzz:
                errs.append("--require-fuzz requires a JSON receipt with fuzz_checks")
            checked = ["transcript (%s)" % os.path.basename(a.transcript)]
        payload = {
            "result": "PASS" if not errs else "FAIL",
            "errors": errs,
            "warnings": warns,
            "checked": checked,
            "skipped": [],
            "not_checked": NOT_CHECKED_SUMMARY,
        }
        _emit(payload, as_json)
        return 0 if not errs else 1

    if a.cmd == "lint-verifier":
        errs, warns = [], []
        for f in a.files:
            e, w = lint_verifier_file(f)
            errs.extend(e)
            warns.extend(w)
        passed = (not errs) and (not a.strict_warnings or not warns)
        payload = {
            "result": "PASS" if passed else "FAIL",
            "errors": errs,
            "warnings": warns,
            "checked": ["lint-verifier (%d script(s))" % len(a.files)],
            "skipped": [],
            "not_checked": NOT_CHECKED_SUMMARY,
        }
        _emit(payload, as_json)
        return 0 if passed else 1

    if a.cmd == "check-constants":
        errs, warns = check_constants_binding(a.constants, a.doc, scripts=a.script)
        payload = {
            "result": "PASS" if not errs else "FAIL",
            "errors": errs,
            "warnings": warns,
            "checked": ["constants (%s -> %d doc(s))" % (os.path.basename(a.constants), len(a.doc))],
            "skipped": [],
            "not_checked": NOT_CHECKED_SUMMARY,
        }
        _emit(payload, as_json)
        return 0 if not errs else 1

    if a.cmd == "sync-constants":
        errs, count, changes, wrote_file = sync_constants_doc(a.constants, a.doc, apply_changes=a.apply)
        if errs:
            result_str = "FAIL"
            rc = 1
        elif count > 0 and not a.apply:
            result_str = "DRIFT (%d pending)" % count
            rc = 1
        else:
            result_str = "PASS"
            rc = 0
        payload = {
            "result": result_str,
            "applied": wrote_file,
            "updated": count,
            "changes": changes,
            "errors": errs,
            "warnings": [],
            "checked": ["sync-constants (%s -> %s)" % (os.path.basename(a.constants), os.path.basename(a.doc))],
            "not_checked": NOT_CHECKED_SUMMARY,
        }
        _emit(payload, as_json)
        return rc

    return 2


if __name__ == "__main__":
    sys.exit(main())
