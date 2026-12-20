#!/usr/bin/env python3
"""Attempt log: one append-only row per attempt, kept or not, read before every new attempt.

  attempts.py add --file research/attempts.tsv --problem N --seat A --family openai \
      --hypothesis "..." --ran "..." --result "..." --kept no [--evidence path-or-commit]
  attempts.py show --file research/attempts.tsv --problem N [--last 20]
  attempts.py check --file research/attempts.tsv

Columns (tab separated, header required): date, problem, seat, family, hypothesis, what_was_run, result,
kept, evidence. `kept` is yes or no; `family` is the model family that did the attempt (for example
anthropic, openai, google, zhipu, human). Values may not contain tabs or newlines.

Why: parallel seats that cannot see what the others tried retry the same dead ends. The rule: read the
rows for your problem before starting, and log every attempt, including the ones that failed. A failure
with its obstruction is information.
"""
import argparse, csv, datetime as dt, os, re, sys

COLS = ["date", "problem", "seat", "family", "hypothesis", "what_was_run", "result", "kept", "evidence"]


def clean(x):
    return re.sub(r"\s+", " ", x or "").strip()


def read(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.reader(f, delimiter="\t"))


def cmd_add(a):
    new = not os.path.exists(a.file) or os.path.getsize(a.file) == 0
    if not new and read(a.file)[0] != COLS:
        print("attempts: %s has a different header; run check" % a.file); return 1
    row = [a.date or dt.date.today().isoformat(), str(a.problem), a.seat, a.family, a.hypothesis, a.ran, a.result, a.kept, a.evidence or ""]
    with open(a.file, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter="\t", lineterminator="\n")
        if new:
            w.writerow(COLS)
        w.writerow([clean(x) for x in row])
    print("logged attempt on %s (%s, kept=%s)" % (a.problem, a.seat, a.kept))
    return 0


def cmd_show(a):
    if not os.path.exists(a.file):
        print("0 earlier attempts on %s (0 kept; %s does not exist yet)" % (a.problem, a.file))
        return 0
    rows = read(a.file)[1:]
    mine = [r for r in rows if r[1].lstrip("#") == str(a.problem).lstrip("#")]
    shown = mine if a.all else mine[-a.last:]
    note = "" if a.all or len(mine) <= a.last else " (showing last %d; pass --all for full history)" % a.last
    print("%d earlier attempts on %s (%d kept)%s" % (len(mine), a.problem, sum(r[7] == "yes" for r in mine), note))
    for r in shown:
        print("- %s seat %s (%s), kept=%s: %s -> %s" % (r[0], r[2], r[3], r[7], r[4], r[6]))
    return 0


def cmd_check(a):
    rows, bad = read(a.file), []
    if not rows or rows[0] != COLS:
        bad.append("header must be: " + "\t".join(COLS))
    for i, r in enumerate(rows[1:], 2):
        if len(r) != len(COLS):
            bad.append("line %d: %d columns, expected %d" % (i, len(r), len(COLS))); continue
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", r[0]):
            bad.append("line %d: date %r is not YYYY-MM-DD" % (i, r[0]))
        if r[7] not in ("yes", "no"):
            bad.append("line %d: kept must be yes or no" % i)
        if not r[4] or not r[6]:
            bad.append("line %d: hypothesis and result are required" % i)
    for b in bad:
        print(b)
    print("%s: %d rows, %d problems" % ("PASS" if not bad else "FAIL", len(rows) - 1, len(bad)))
    return 1 if bad else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    ad = sp.add_parser("add")
    for k in ("file", "seat", "family", "hypothesis", "ran", "result"):
        ad.add_argument("--" + k, required=True)
    ad.add_argument("--problem", required=True); ad.add_argument("--kept", choices=["yes", "no"], required=True)
    ad.add_argument("--evidence"); ad.add_argument("--date")
    sh = sp.add_parser("show"); sh.add_argument("--file", required=True); sh.add_argument("--problem", required=True)
    sh.add_argument("--last", type=int, default=20)
    sh.add_argument("--all", action="store_true", help="show every matching attempt row instead of only the last N")
    ch = sp.add_parser("check"); ch.add_argument("--file", required=True)
    a = ap.parse_args(argv)
    return {"add": cmd_add, "show": cmd_show, "check": cmd_check}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
