#!/usr/bin/env python3
"""Attempt log: one append-only row per attempt, kept or not, read before every new attempt.

  attempts.py add --file research/attempts.tsv --problem N --seat A --family openai \
      --hypothesis "..." --ran "..." --result "..." --kept no [--evidence path-or-commit] \
      [--stage proving|review|lean|prior-work|statement-check] [--route R1] \
      [--outcome no-objection|objection|retraction|inconclusive|pass|fail] [--duration-sec N]
  attempts.py show --file research/attempts.tsv --problem N [--last 20] [--all]
  attempts.py check --file research/attempts.tsv

Core columns (tab separated, header required): date, problem, seat, family, hypothesis, what_was_run,
result, kept, evidence. Optional trailing columns (such as stage, route, outcome, duration_sec) are
supported seamlessly by `add`, `show`, `check`, `tools/tick.py`, and `tools/efficiency.py`.
`kept` is yes or no; `family` is the model family that did the attempt (for example anthropic, openai,
google, zhipu, human). Values may not contain tabs or newlines.

Why: parallel seats that cannot see what the others tried retry the same dead ends. The rule: read the
rows for your problem before starting, and log every attempt, including the ones that failed. A failure
with its obstruction is information.
"""
import argparse, csv, datetime as dt, math, os, re, stat, sys, tempfile

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None

COLS = ["date", "problem", "seat", "family", "hypothesis", "what_was_run", "result", "kept", "evidence"]
EXTRA_COLS = ["stage", "route", "outcome", "duration_sec"]
STAGES = ("proving", "review", "lean", "prior-work", "statement-check")
OUTCOMES = ("no-objection", "objection", "retraction", "inconclusive", "pass", "fail")


def clean(x):
    return re.sub(r"\s+", " ", x or "").strip()


def read(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        return list(csv.reader(f, delimiter="\t"))


def _write_rows_atomic(path, rows, mode=None):
    parent = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=parent, prefix=".attempts-")
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh, delimiter="\t", lineterminator="\n")
            w.writerows(rows)
            fh.flush()
            os.fsync(fh.fileno())
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _with_lock(path, fn):
    parent = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(parent, exist_ok=True)
    lock_path = os.path.join(parent, "." + os.path.basename(path) + ".lock")
    if fcntl is None:
        return fn()
    with open(lock_path, "a+") as lf:
        fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
        try:
            return fn()
        finally:
            fcntl.flock(lf.fileno(), fcntl.LOCK_UN)


def cmd_add(a):
    dur_str = ""
    if a.duration_sec is not None:
        if not math.isfinite(a.duration_sec) or a.duration_sec < 0:
            print("attempts: --duration-sec must be a finite non-negative number", file=sys.stderr)
            return 2
        dur_str = "%g" % a.duration_sec

    extra_values = {
        "stage": a.stage or "",
        "route": a.route or "",
        "outcome": a.outcome or "",
        "duration_sec": dur_str,
    }
    has_extras = any(extra_values.values())
    core_row = [
        a.date or dt.date.today().isoformat(),
        str(a.problem), a.seat, a.family, a.hypothesis, a.ran, a.result, a.kept, a.evidence or "",
    ]

    def _do_add():
        new = not os.path.exists(a.file) or os.path.getsize(a.file) == 0
        if new:
            header = (COLS + EXTRA_COLS) if has_extras else list(COLS)
            row = core_row + ([extra_values[c] for c in EXTRA_COLS] if has_extras else [])
            with open(a.file, "a", newline="", encoding="utf-8") as f:
                w = csv.writer(f, delimiter="\t", lineterminator="\n")
                w.writerow(header)
                w.writerow([clean(x) for x in row])
            return 0

        existing = read(a.file)
        if not existing or len(existing[0]) < len(COLS) or existing[0][:len(COLS)] != COLS:
            print("attempts: %s has a different header; run check" % a.file)
            return 1
        header = existing[0]
        missing_needed = [c for c in EXTRA_COLS if extra_values[c] and c not in header]
        if missing_needed:
            orig_mode = stat.S_IMODE(os.stat(a.file).st_mode)
            new_header = header + [c for c in EXTRA_COLS if c not in header]
            upgraded = [new_header] + [r + ([""] * max(0, len(new_header) - len(r))) for r in existing[1:]]
            row = core_row + [extra_values.get(c, "") for c in new_header[len(COLS):]]
            upgraded.append([clean(x) for x in row])
            _write_rows_atomic(a.file, upgraded, mode=orig_mode)
        else:
            row = core_row + [extra_values.get(c, "") for c in header[len(COLS):]]
            with open(a.file, "a", newline="", encoding="utf-8") as f:
                w = csv.writer(f, delimiter="\t", lineterminator="\n")
                w.writerow([clean(x) for x in row])
        return 0

    rc = _with_lock(a.file, _do_add)
    if rc == 0:
        print("logged attempt on %s (%s, kept=%s)" % (a.problem, a.seat, a.kept))
    return rc


def cmd_show(a):
    if not os.path.exists(a.file):
        print("0 earlier attempts on %s (0 kept; %s does not exist yet)" % (a.problem, a.file))
        return 0
    rows = read(a.file)[1:]
    mine = [r for r in rows if len(r) >= len(COLS) and r[1].lstrip("#") == str(a.problem).lstrip("#")]
    shown = mine if a.all else mine[-a.last:]
    note = "" if a.all or len(mine) <= a.last else " (showing last %d; pass --all for full history)" % a.last
    print("%d earlier attempts on %s (%d kept)%s" % (len(mine), a.problem, sum(r[7] == "yes" for r in mine), note))
    for r in shown:
        print("- %s seat %s (%s), kept=%s: %s -> %s" % (r[0], r[2], r[3], r[7], r[4], r[6]))
    return 0


def cmd_check(a):
    rows, bad = read(a.file), []
    if not rows or len(rows[0]) < len(COLS) or rows[0][:len(COLS)] != COLS:
        bad.append("header must start with: " + "\t".join(COLS))
        expected_len = len(COLS)
        col_map = {}
    else:
        expected_len = len(rows[0])
        col_map = {name.strip().lower(): idx for idx, name in enumerate(rows[0])}
    for i, r in enumerate(rows[1:], 2):
        if len(r) < len(COLS) or len(r) != expected_len:
            bad.append("line %d: %d columns, expected %d" % (i, len(r), expected_len))
            continue
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", r[0]):
            bad.append("line %d: date %r is not YYYY-MM-DD" % (i, r[0]))
        if r[7] not in ("yes", "no"):
            bad.append("line %d: kept must be yes or no" % i)
        if not r[4] or not r[6]:
            bad.append("line %d: hypothesis and result are required" % i)
        if "stage" in col_map:
            sv = r[col_map["stage"]].strip()
            if sv and sv not in STAGES:
                bad.append("line %d: stage %r not in %s" % (i, sv, ", ".join(STAGES)))
        if "outcome" in col_map:
            ov = r[col_map["outcome"]].strip()
            if ov and ov not in OUTCOMES:
                bad.append("line %d: outcome %r not in %s" % (i, ov, ", ".join(OUTCOMES)))
        if "duration_sec" in col_map:
            dv = r[col_map["duration_sec"]].strip()
            if dv:
                try:
                    x = float(dv)
                    if not math.isfinite(x) or x < 0:
                        raise ValueError("non-finite or negative")
                except ValueError:
                    bad.append("line %d: duration_sec %r must be a finite non-negative number" % (i, dv))
    for b in bad:
        print(b)
    print("%s: %d rows, %d problems" % ("PASS" if not bad else "FAIL", max(len(rows) - 1, 0), len(bad)))
    return 1 if bad else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    ad = sp.add_parser("add")
    for k in ("file", "seat", "family", "hypothesis", "ran", "result"):
        ad.add_argument("--" + k, required=True)
    ad.add_argument("--problem", required=True)
    ad.add_argument("--kept", choices=["yes", "no"], required=True)
    ad.add_argument("--evidence")
    ad.add_argument("--date")
    ad.add_argument("--stage", choices=STAGES, help="optional workflow stage (enables efficiency.py KPIs)")
    ad.add_argument("--route", help="optional route identifier for per-route gating")
    ad.add_argument("--outcome", choices=OUTCOMES, help="optional structured review or gate outcome")
    ad.add_argument("--duration-sec", type=float, help="optional duration in seconds")
    sh = sp.add_parser("show")
    sh.add_argument("--file", required=True)
    sh.add_argument("--problem", required=True)
    sh.add_argument("--last", type=int, default=20)
    sh.add_argument("--all", action="store_true", help="show every matching attempt row instead of only the last N")
    ch = sp.add_parser("check")
    ch.add_argument("--file", required=True)
    a = ap.parse_args(argv)
    return {"add": cmd_add, "show": cmd_show, "check": cmd_check}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
