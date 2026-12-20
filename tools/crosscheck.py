#!/usr/bin/env python3
"""Second-implementation check: run (or read) two results and compare them mechanically.

  crosscheck.py --a 'python3 count_a.py 15' --b './count_b 15' [--normalize lines|sorted|json|numbers] [--extract REGEX]
  crosscheck.py --a-file out_a.json --b-file out_b.json --normalize json
  crosscheck.py ... --timeout 7200 --json

Prints the sha256 of each normalized output, PASS if they agree, and the first differences if not.
Exit 0 agree, 1 differ, 2 one side failed to run.

Scope: compares canonical output bytes only. It does not certify that the two programs are independent,
that they covered a quantified domain, or that a "no hit" search is exhaustive. Compare canonical witness
bytes and per-condition checks, record every shared dependency as the trusted base, and replay exhaustion
or infeasibility certificates independently.

Normalizers:
  lines    strip trailing spaces and blank lines (default)
  sorted   lines, then sorted (for unordered lists of witnesses or graphs)
  json     parse as JSON and dump with sorted keys
  numbers  keep only the integers and decimals, in order (for logs whose wording differs)
--extract keeps only the matches of REGEX (group 1 if present), one per line, before normalizing.
"""
import argparse, difflib, hashlib, json, re, subprocess, sys


def get(cmd, path, timeout):
    if path:
        return 0, open(path, encoding="utf-8", errors="replace").read()
    try:
        p = subprocess.run(cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, "\n[crosscheck] timed out after %ds" % timeout
    return p.returncode, p.stdout + ("" if p.returncode == 0 else "\n[stderr]\n" + p.stderr[-2000:])


def norm(text, how, extract):
    if extract:
        rx = re.compile(extract, re.M)
        text = "\n".join(m.group(1) if m.groups() else m.group(0) for m in rx.finditer(text))
    if how == "json":
        return json.dumps(json.loads(text), sort_keys=True, indent=0)
    if how == "numbers":
        return "\n".join(re.findall(r"-?\d+(?:\.\d+)?", text))
    lines = [l.rstrip() for l in text.splitlines() if l.strip()]
    if how == "sorted":
        lines.sort()
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--a"); ap.add_argument("--b"); ap.add_argument("--a-file"); ap.add_argument("--b-file")
    ap.add_argument("--normalize", default="lines", choices=["lines", "sorted", "json", "numbers"])
    ap.add_argument("--extract"); ap.add_argument("--timeout", type=int, default=3600); ap.add_argument("--json", action="store_true")
    ap.add_argument("--allow-empty", action="store_true", help="accept two empty outputs as agreement (two programs that "
                    "enumerate nothing agree trivially, so this is a failure by default)")
    a = ap.parse_args(argv)
    if not (a.a or a.a_file) or not (a.b or a.b_file):
        ap.error("give --a or --a-file, and --b or --b-file")
    ra, oa = get(a.a, a.a_file, a.timeout)
    rb, ob = get(a.b, a.b_file, a.timeout)
    res = {"a_exit": ra, "b_exit": rb}
    if ra or rb:
        side = " and ".join(s for s, r in (("a", ra), ("b", rb)) if r)
        res.update(ok=False, why="%s side failed to run (exit %s)" % (side, ", ".join(str(r) for r in (ra, rb) if r)),
                   a_tail=oa[-800:], b_tail=ob[-800:])
        code = 2
    else:
        try:
            na, nb = norm(oa, a.normalize, a.extract), norm(ob, a.normalize, a.extract)
        except ValueError as e:
            res.update(ok=False, why="could not normalize: %s" % e); na = nb = None
        if na is not None:
            ha, hb = hashlib.sha256(na.encode()).hexdigest(), hashlib.sha256(nb.encode()).hexdigest()
            res.update(a_sha256=ha, b_sha256=hb, a_lines=na.count("\n") + 1, b_lines=nb.count("\n") + 1, ok=ha == hb,
                       both_empty=not na.strip())
            if res["both_empty"] and not a.allow_empty:
                res.update(ok=False, why="both outputs are empty: agreement on nothing is not a cross-check (--allow-empty to accept)")
            if ha != hb:
                res["diff"] = list(difflib.unified_diff(na.splitlines(), nb.splitlines(), "a", "b", lineterm="", n=1))[:60]
        code = 0 if res.get("ok") else 1
    if a.json:
        print(json.dumps(res, indent=1))
    else:
        print("%s  a=%s  b=%s%s" % ("PASS" if res.get("ok") else "FAIL", res.get("a_sha256", "-")[:16], res.get("b_sha256", "-")[:16],
                                    "  (both outputs empty)" if res.get("both_empty") else ""))
        for k in ("why", "a_tail", "b_tail"):
            if res.get(k):
                print("%s: %s" % (k, res[k]))
        for l in res.get("diff", []):
            print("   ", l)
    return code


if __name__ == "__main__":
    sys.exit(main())
