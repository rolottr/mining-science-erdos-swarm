#!/usr/bin/env python3
"""Docs lint: high-precision checks only, so CI failures always mean something.

  lint_docs.py                       lint this repository's prose
  lint_docs.py --result-readme FILE  structural check of a result repository's README (see templates/)
  lint_docs.py --results FILE        validate your own results list (see templates/research/results.json)
  lint_docs.py --quiet               print only findings

Prose checks (Markdown outside code blocks and inline code):
  * overclaim phrases ("we solved", "breakthrough", "first ever", ...): a fixed list, not ordinary words;
  * internal status codes such as UPPER_SNAKE labels, which readers cannot decode;
  * a line can opt out with the marker `lint: allow` (for quoting a bad example on purpose);
  * a phrase in a negated context ("does not solve Erdős Problem #N") is not a claim and is not reported;
  * sections headed Prior work, References, Related work or Bibliography are skipped for overclaim phrases,
    since they describe other people's papers ("Proves the conjecture for threshold graphs").
Link checks: every relative Markdown link and every repository path in a code span (`tools/x.py`) must exist,
and a link to `file.md#anchor` must name a heading of that file. HTML comments and code blocks are skipped.
Result README checks: required sections (What is not claimed, Prior work, AI involvement or Provenance,
How to verify), a dated prior-work check (YYYY-MM-DD), and an evidence label from docs/method.
Results file checks (--results): required fields and allowed values for the three evidence axes.
"""
import argparse, glob, json, os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OVERCLAIM = [r"\bwe (?:have )?solved\b", r"\bsolves? (?:the )?erd[oő]s\b", r"\bbreakthrough\b", r"\bgroundbreaking\b",
             r"\brevolutionar(?:y|ies)\b", r"\bfirst[- ]ever\b", r"\b100\s?% (?:verified|correct|proven)\b",
             r"\bfully (?:solved|verified) (?:by ai|erd[oő]s)\b", r"\bproves? (?:the )?(?:full )?conjecture\b",
             r"\bunprecedented\b", r"\bgame[- ]chang"]
CODE = re.compile(r"\b[A-Z]{3,}(?:_[A-Z0-9]{2,})+\b(?!\.[A-Za-z])")   # not file names such as NAME_HERE.md
AXES = {
    "checked_by": {"lean", "computer-assisted-independent", "computer-assisted-shared-tcb", "claimed-ai-reviewed", "claimed"},
    "settles": {"upstream-kernel-checked", "upstream-text-checked", "upstream-range", "named-special-case", "own-formulation"},
    "novelty": {"original-unclaimed", "first-formalization", "independent-confirmation", "known-proof-formalization", "not-new"},
}
REQUIRED = ["problem", "title", "repo", "tag", "checked_by", "settles", "novelty", "limits", "reviews", "prior_work_checked"]
PROSE_FILES = ["README.md", "NORMS.md", "CONTRIBUTING.md", "docs/**/*.md", "prompts/*.md", "skills/**/SKILL.md",
               "orca/**/*.md", "examples/**/README.md", "templates/**/*.md"]


def prose(text):
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    text = re.sub(r"\]\([^)\s]*\)", "]", text)          # link targets are paths, not prose
    return re.sub(r"`[^`\n]*`", "", text)


NEGATION = re.compile(r"\b(?:not|no|never|nor|without|cannot|n't)\b(?:\W+\w+){0,3}\W*$", re.I)
CITATION_SECTIONS = re.compile(r"^#+\s*(?:prior work|references|related work|bibliography|earlier work)\b", re.I)


def lint_prose(path):
    out = []
    with open(path, encoding="utf-8") as fh:
        raw_lines = fh.read().splitlines()
    text = prose("\n".join(raw_lines))
    in_citations = False
    for i, line in enumerate(text.splitlines(), 1):
        if re.match(r"^#+\s", line):
            in_citations = bool(CITATION_SECTIONS.match(line))
        if "lint: allow" in line or "<!--" in line:
            continue
        for p in OVERCLAIM:
            if in_citations:
                break
            m = re.search(p, line, re.I)
            if m and not NEGATION.search(line[:m.start()]):
                out.append("%s: overclaim phrase %r: %s" % (path, m.group(0), line.strip()[:100]))
        for m in CODE.finditer(line):
            out.append("%s: internal status code %r (say it in words)" % (path, m.group(0)))
    return out


REPO_PATH = re.compile(r"`((?:docs|skills|tools|prompts|templates|examples|scripts|orca|tests)/[^`\s]*)`")


def anchor(heading):
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


def lint_links(path, root):
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    text = re.sub(r"<!--.*?-->", "", re.sub(r"```.*?```", "", text, flags=re.S), flags=re.S)
    out = []
    for m in re.finditer(r"\]\(([^)\s]+)\)", text):
        url = m.group(1)
        if re.match(r"[a-z]+:", url):
            continue
        target, _, frag = url.partition("#")
        full = os.path.normpath(os.path.join(os.path.dirname(path), target)) if target else path
        if not os.path.exists(full):
            out.append("%s: broken link %s" % (path, url)); continue
        if frag and full.endswith(".md"):
            with open(full, encoding="utf-8") as fh:
                heads = [anchor(h) for h in re.findall(r"^#+\s*(.+)$", re.sub(r"```.*?```", "", fh.read(), flags=re.S), re.M)]
            if frag not in heads:
                out.append("%s: link to a missing heading %s" % (path, url))
    for m in REPO_PATH.finditer(text):
        p = m.group(1).rstrip(".,")
        if not any(c in p for c in "<*{") and not os.path.exists(os.path.join(root, p)):
            out.append("%s: path in code span does not exist: %s" % (path, p))
    return out


def lint_results(path):
    out = []
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as e:
        return ["%s: cannot read (%s)" % (path, e)]
    for i, r in enumerate(data.get("results", [])):
        where = "%s: result %d (%s)" % (path, i, r.get("problem", "?"))
        for k in REQUIRED:
            if k not in r:
                out.append("%s: missing %s" % (where, k))
        for k, allowed in AXES.items():
            if k in r and r[k] not in allowed:
                out.append("%s: %s=%r not in %s" % (where, k, r[k], sorted(allowed)))
        if r.get("checked_by", "").startswith("computer-assisted") and not r.get("trusted_base"):
            out.append("%s: computer-assisted results need trusted_base" % where)
        if "prior_work_checked" in r and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(r["prior_work_checked"])):
            out.append("%s: prior_work_checked must be YYYY-MM-DD" % where)
    return out


def lint_result_readme(path):
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    heads = [h.lower() for h in re.findall(r"^#+\s*(.+)$", text, re.M)]
    out = []
    for need, alts in (("What is not claimed", ["what is not claimed"]), ("Prior work", ["prior work"]),
                       ("AI involvement", ["ai involvement", "provenance"]), ("How to verify", ["how to verify"])):
        if not any(any(h.startswith(a) for a in alts) for h in heads):
            out.append("%s: missing section %r" % (path, need))
    if not re.search(r"\b20\d\d-\d\d-\d\d\b|\b\d{1,2} (?:January|February|March|April|May|June|July|August|September|October|November|December) 20\d\d\b", text):
        out.append("%s: no dated prior-work check found" % path)
    if not re.search(r"evidence|kernel-checked|computer-assisted|claimed", text, re.I):
        out.append("%s: no evidence label" % path)
    return out + lint_prose(path)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--result-readme"); ap.add_argument("--results"); ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--root", default=ROOT)
    a = ap.parse_args(argv)
    if a.result_readme:
        res = lint_result_readme(a.result_readme)
    elif a.results:
        res = lint_results(a.results)
    else:
        files = sorted({f for pat in PROSE_FILES for f in glob.glob(os.path.join(a.root, pat), recursive=True)})
        res = [r.replace(a.root + os.sep, "") for f in files for r in lint_prose(f) + lint_links(f, a.root)]
        tpl = os.path.join(a.root, "templates", "research", "results.json")
        if os.path.exists(tpl):  # the template must itself be valid
            res += [r.replace(a.root + os.sep, "") for r in lint_results(tpl)]
        if not a.quiet:
            print("lint_docs: %d prose files checked" % len(files))
    for r in res:
        print(r)
    if not a.quiet or res:
        print("lint_docs: %d finding(s)" % len(res))
    return 1 if res else 0


if __name__ == "__main__":
    sys.exit(main())
