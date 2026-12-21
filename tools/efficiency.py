#!/usr/bin/env python3
"""Swarm efficiency and before/after gain measurement from attempt logs and seat telemetry.

  efficiency.py [--attempts research/attempts.tsv] [--seats-dir runs/] [--problem ID]
                [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--compare-split YYYY-MM-DD]
                [--lenient] [--json]
  efficiency.py --self-test [--json]

Reads `research/attempts.tsv` (mapped by header name, supporting both the canonical 9/13-column
schema from `tools/attempts.py` and the 8-column `date/lane/problem/.../kept_or_reverted/commit`
production log schema) and/or a seats telemetry directory (`--seats-dir`, e.g. `runs/` containing
`<seat>/meta.json`). Works in attempts-only, seats-only (`--seats-dir` alone), or combined mode.

KPIs reported:
  1. Total attempts, seats (or lanes on production-lane logs without `--seats-dir`), and
     deduplicated seat-hours (each seat's `meta.json` duration is counted once; unmatched seats are
     reconciled into family totals).
  2. Kept vs discarded counts, kept rate (`kept / (kept + discarded)`), and ratio. On production
     logs, unrecognized `kept_or_reverted` statuses are classified as `unknown`, excluded from the
     kept-rate denominator, and reported in an explicit caveat.
  3. Structured stage KPIs (ONLY computed when the `stage` column is present; reported as `null` /
     `n/a (stage column missing)` rather than guessed via regex over `what_was_run`):
     - Review rework rounds per verified result and model-family catches/retractions (driven by
       explicit `outcome` on kept reviews; blank `outcome` is left unclassified with a caveat, and
       a crashed `kept=no` reviewer is never a catch).
     - Premature-Lean ratio: `stage=lean` rows on `(problem, route)` strictly preceding the first
       kept `no-objection` `stage=review` row on that `(problem, route)` (computed on full
       chronological history before date/split filtering; `stage=statement-check` is exempted;
       discarded post-freeze Lean retries are reported separately).
  4. Before-vs-after deltas (`--compare-split YYYY-MM-DD`) on normalized metrics (`kept_rate`,
     `review_rework_rounds_per_verified`, `premature_lean_ratio`, `hours_per_kept`,
     `hours_per_verified`; raw total `estimated_hours` delta direction is reported as `n/a`).

Exit codes: 0 ok, 1 unreadable/malformed input or failed self-test, 2 CLI/usage error.
"""
import argparse
import collections
import csv
import datetime as dt
import json
import math
import os
import re
import sys
import tempfile

DATE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:$|[T .:/_-])")
DATE_EXACT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

NOT_CHECKED_NOTE = (
    "reflects logged attempts and seat meta.json only; unlogged ad-hoc work is not measured; "
    "stage KPIs require an explicit 'stage' column and review outcomes require 'outcome'"
)


def parse_iso_date(val, flag_name):
    if val is None:
        return None
    if not isinstance(val, str) or not DATE_EXACT_RE.fullmatch(val.strip()):
        raise ValueError("%s must be YYYY-MM-DD (got %r)" % (flag_name, val))
    try:
        dt.date.fromisoformat(val.strip())
    except ValueError as exc:
        raise ValueError("%s is not a valid calendar date (%r): %s" % (flag_name, val, exc))
    return val.strip()


def _extract_date_prefix(val):
    if not isinstance(val, str):
        return None
    m = DATE_PREFIX_RE.match(val.strip())
    if not m:
        return None
    ds = m.group(1)
    try:
        dt.date.fromisoformat(ds)
    except ValueError:
        return None
    return ds


def _parse_ts(val):
    if not isinstance(val, str) or not val.strip():
        return None
    s = val.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        t = dt.datetime.fromisoformat(s)
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return t


def _parse_finite_nonneg(val, field_name):
    if val is None:
        return None, None
    s = str(val).strip()
    if not s:
        return None, None
    try:
        x = float(s)
    except ValueError:
        return None, "unparseable numeric %s %r" % (field_name, s)
    if not math.isfinite(x) or x < 0.0:
        return None, "non-finite or negative %s %r" % (field_name, s)
    return x, None


def _normalize_kept(raw_val, strict_yes_no):
    """Return ('kept' | 'discarded' | 'unknown', error_or_None).
    Canonical `kept` schema stays strictly yes/no even in --lenient mode (R2-13).
    Production `kept_or_reverted` maps explicit kept/discarded values and classifies
    ambiguous/free-text operational labels as 'unknown' rather than silently discarding (R2-2)."""
    s = (raw_val or "").strip().lower()
    if strict_yes_no:
        if s == "yes":
            return "kept", None
        if s == "no":
            return "discarded", None
        return None, "kept must be yes or no (got %r)" % raw_val

    if not s:
        return "unknown", None
    if (
        s in ("yes", "y", "true", "1", "keep", "accepted", "merged", "pass", "passed", "proved", "published")
        or s.startswith("kept")
        or s.startswith("keep ")
    ):
        return "kept", None
    if (
        s in ("no", "n", "false", "0")
        or s.startswith((
            "revert", "reject", "discard", "fail", "refut", "drop", "cancel",
            "supersed", "not kept", "abandon", "stale", "kill", "withdraw",
        ))
        or "reverted" in s
        or "rejected" in s
        or "discarded" in s
    ):
        return "discarded", None
    return "unknown", None


def load_seats_dir(seats_dir):
    if not seats_dir:
        return [], []
    if not os.path.isdir(seats_dir):
        return [], ["seats-dir not found or not a directory: %s" % seats_dir]
    records = []
    errors = []
    for name in sorted(os.listdir(seats_dir)):
        if name.startswith("."):
            continue
        subdir = os.path.join(seats_dir, name)
        if not os.path.isdir(subdir):
            continue
        meta_path = os.path.join(subdir, "meta.json")
        if not os.path.isfile(meta_path):
            continue
        try:
            with open(meta_path, encoding="utf-8-sig") as fh:
                m = json.load(fh)
        except (OSError, ValueError) as exc:
            errors.append("%s: invalid meta.json (%s)" % (meta_path, exc))
            continue
        if not isinstance(m, dict):
            errors.append("%s: meta.json root must be a JSON object" % meta_path)
            continue

        sec, sec_err = _parse_finite_nonneg(m.get("seat_seconds"), "seat_seconds")
        if sec_err:
            errors.append("%s: %s" % (meta_path, sec_err))
            continue
        start = _parse_ts(m.get("started"))
        end = _parse_ts(m.get("ended"))
        if sec is None and start is not None and end is not None and end >= start:
            sec = (end - start).total_seconds()
        ref_ts = start or end or _parse_ts(m.get("queued"))
        rec_date = ref_ts.astimezone(dt.timezone.utc).strftime("%Y-%m-%d") if ref_ts else None
        fam = str(m.get("family") or m.get("provider") or "unknown").strip().lower() or "unknown"
        raw_prob = str(m.get("problem") or "").strip().lstrip("#")
        prob = raw_prob if raw_prob else None
        records.append({
            "name": str(m.get("name") or name).strip(),
            "family": fam,
            "role": str(m.get("role") or "").strip().lower(),
            "date": rec_date,
            "hours": (sec / 3600.0) if sec is not None else None,
            "exit": m.get("exit"),
            "problem": prob,
        })
    return records, errors


def load_attempts_tsv(path, lenient=False):
    meta_info = {"schema": "none", "has_stage_column": False, "rows_skipped": 0, "uses_lane": False}
    if not path:
        return [], meta_info, []
    if not os.path.exists(path):
        return [], meta_info, ["attempts file not found: %s" % path]
    if not os.path.isfile(path):
        return [], meta_info, ["attempts path is not a regular file: %s" % path]
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            raw = list(csv.reader(fh, delimiter="\t"))
    except (OSError, UnicodeDecodeError) as exc:
        return [], meta_info, ["cannot read %s: %s" % (path, exc)]

    if not raw:
        return [], meta_info, ["%s: empty file (missing header)" % path]
    header = [h.strip().lower() for h in raw[0]]
    col_idx = {h: i for i, h in enumerate(header)}

    has_kept_col = "kept" in col_idx or "kept_or_reverted" in col_idx
    if "date" not in col_idx or "problem" not in col_idx or not has_kept_col:
        return [], meta_info, [
            "%s: header must include 'date', 'problem', and 'kept' (or 'kept_or_reverted')" % path
        ]

    # R2-13: keep strict yes/no for the canonical `kept` schema even under --lenient!
    strict_yes_no = ("kept" in col_idx) and ("kept_or_reverted" not in col_idx)
    kept_key = "kept" if "kept" in col_idx else "kept_or_reverted"
    seat_key = "seat" if "seat" in col_idx else ("lane" if "lane" in col_idx else None)
    ev_key = "evidence" if "evidence" in col_idx else ("commit" if "commit" in col_idx else None)
    stage_key = next((k for k in ("stage", "phase", "kind") if k in col_idx), None)
    route_key = "route" if "route" in col_idx else None
    outcome_key = next((k for k in ("outcome", "review_outcome") if k in col_idx), None)

    meta_info["schema"] = "canonical" if strict_yes_no else "production-lane"
    meta_info["has_stage_column"] = stage_key is not None
    meta_info["uses_lane"] = (seat_key == "lane")

    def _cell(row, key):
        if key is None:
            return ""
        idx = col_idx[key]
        return row[idx].strip() if idx < len(row) else ""

    rows = []
    errors = []
    for lineno, r in enumerate(raw[1:], 2):
        if not any(c.strip() for c in r):
            continue
        if len(r) < min(len(header), 7):
            msg = "%s:%d: truncated row (%d columns, header has %d)" % (path, lineno, len(r), len(header))
            if lenient:
                meta_info["rows_skipped"] += 1
                continue
            errors.append(msg)
            continue

        raw_date = _cell(r, "date")
        date_s = _extract_date_prefix(raw_date)
        if not date_s:
            msg = "%s:%d: invalid date %r (expected YYYY-MM-DD prefix)" % (path, lineno, raw_date)
            if lenient:
                meta_info["rows_skipped"] += 1
                continue
            errors.append(msg)
            continue

        raw_kept = _cell(r, kept_key)
        kept_state, kept_err = _normalize_kept(raw_kept, strict_yes_no=strict_yes_no)
        if kept_err:
            msg = "%s:%d: %s" % (path, lineno, kept_err)
            if lenient:
                meta_info["rows_skipped"] += 1
                continue
            errors.append(msg)
            continue

        hours = None
        dur_err = None
        for hk in ("seat_hours", "hours", "duration_hours"):
            if hk in col_idx and _cell(r, hk):
                hours, dur_err = _parse_finite_nonneg(_cell(r, hk), hk)
                break
        if hours is None and dur_err is None:
            for sk in ("duration_sec", "duration_seconds", "seat_seconds", "seconds"):
                if sk in col_idx and _cell(r, sk):
                    sec, dur_err = _parse_finite_nonneg(_cell(r, sk), sk)
                    if sec is not None:
                        hours = sec / 3600.0
                    break
        if hours is None and dur_err is None:
            for mk in ("duration_min", "duration_minutes", "minutes"):
                if mk in col_idx and _cell(r, mk):
                    mins, dur_err = _parse_finite_nonneg(_cell(r, mk), mk)
                    if mins is not None:
                        hours = mins / 60.0
                    break
        if dur_err:
            msg = "%s:%d: %s" % (path, lineno, dur_err)
            if lenient:
                meta_info["rows_skipped"] += 1
                continue
            errors.append(msg)
            continue

        rows.append({
            "seq": lineno,
            "date": date_s,
            "problem": _cell(r, "problem").lstrip("#") or "unknown",
            "seat": _cell(r, seat_key),
            "family": (_cell(r, "family").lower() if "family" in col_idx else "") or "unknown",
            "hypothesis": _cell(r, "hypothesis"),
            "what_was_run": _cell(r, "what_was_run"),
            "result": _cell(r, "result"),
            "kept_state": kept_state,  # 'kept' | 'discarded' | 'unknown'
            "raw_kept": raw_kept,
            "kept": kept_state == "kept",
            "evidence": _cell(r, ev_key),
            "stage": _cell(r, stage_key).lower(),
            "route": _cell(r, route_key) or "default",
            "outcome": _cell(r, outcome_key).lower(),
            "hours": hours,
        })
    return rows, meta_info, errors


def _normalize_stage(stage_str):
    s = (stage_str or "").strip().lower().replace("_", "-")
    if s in ("lean", "formalization", "lean-gate"):
        return "lean"
    if s in ("review", "blind-review", "referee", "stamp"):
        return "review"
    if s in ("statement-check", "statement"):
        return "statement-check"
    if s in ("prior-work",):
        return "prior-work"
    if s in ("proving", "prove", "check", "check-first", "search", ""):
        return "proving"
    return "other"


def _review_classification(row):
    """R2-15: classify kept review rows strictly from explicit `outcome`.
    Blank outcome is 'unclassified' (no fragile prose regex guessing!).
    Crashed/discarded reviews (`kept=False`) are 'inconclusive' (never a catch)."""
    if row["kept_state"] != "kept":
        return "inconclusive"
    out = (row.get("outcome") or "").strip().lower().replace("_", "-")
    if out in ("no-objection", "pass", "passed", "accepted"):
        return "no-objection"
    if out in ("objection", "fail", "failed", "catch"):
        return "objection"
    if out in ("retraction", "retracted", "withdrawn"):
        return "retraction"
    if out in ("inconclusive", "timeout", "aborted"):
        return "inconclusive"
    return "unclassified"


def annotate_chronological_gates(all_rows, has_stage_column):
    if not has_stage_column:
        return {}
    ordered = sorted(all_rows, key=lambda r: (r["date"], r["seq"]))
    gate_cleared = set()
    ann = {}
    for r in ordered:
        st = _normalize_stage(r["stage"])
        pr_key = (r["problem"], r["route"])
        info = {"stage": st, "review_cls": None, "premature_lean": False, "discarded_post_freeze_lean": False}
        if st == "review":
            rcls = _review_classification(r)
            info["review_cls"] = rcls
            if rcls == "no-objection":
                gate_cleared.add(pr_key)
        elif st == "lean":
            if pr_key not in gate_cleared:
                info["premature_lean"] = True
            elif r["kept_state"] == "discarded":
                info["discarded_post_freeze_lean"] = True
        ann[r["seq"]] = info
    return ann


def _ratio(num, den):
    if not den:
        return None
    return round(num / float(den), 4)


def compute_metrics(rows, seats, has_stage_column, annotations=None, caveats=None, uses_lane=False):
    annotations = annotations or {}
    caveats = list(caveats or [])
    ordered = sorted(rows, key=lambda r: (r["date"], r["seq"]))

    seat_by_name = {s["name"]: s for s in seats}
    rows_per_seat = {}
    for r in ordered:
        if r["seat"] and r["hours"] is None and r["seat"] in seat_by_name and seat_by_name[r["seat"]]["hours"] is not None:
            rows_per_seat[r["seat"]] = rows_per_seat.get(r["seat"], 0) + 1

    matched_seat_names = set()
    by_problem = {}
    by_family = {}

    total_kept = 0
    total_discarded = 0
    total_unknown_kept = 0
    unknown_kept_counts = collections.Counter()
    unclassified_reviews = 0
    total_review_attempts = 0
    total_review_rework = 0
    total_lean = 0
    total_premature_lean = 0
    total_discarded_post_freeze_lean = 0
    total_hours = 0.0
    any_hours = False

    def _pstat(prob):
        return by_problem.setdefault(prob, {
            "attempts": 0, "kept": 0, "discarded": 0, "unknown_kept": 0,
            "estimated_hours": 0.0, "_has_hours": False,
            "verified": False,
            "review_attempts": 0, "review_rework_rounds": 0,
            "lean_attempts": 0, "premature_lean_attempts": 0, "discarded_post_freeze_lean": 0,
        })

    def _fstat(fam):
        return by_family.setdefault(fam, {
            "attempts": 0, "kept": 0, "discarded": 0, "unknown_kept": 0,
            "estimated_hours": 0.0, "_has_hours": False,
            "review_attempts": 0, "review_catches": 0, "review_retractions": 0,
            "lean_attempts": 0, "premature_lean_attempts": 0,
        })

    for r in ordered:
        prob = r["problem"] or "unknown"
        fam = r["family"]
        if fam == "unknown" and r["seat"] in seat_by_name:
            fam = seat_by_name[r["seat"]]["family"]
        ps = _pstat(prob)
        fs = _fstat(fam)

        hrs = r["hours"]
        if hrs is None and r["seat"] in rows_per_seat:
            matched_seat_names.add(r["seat"])
            hrs = seat_by_name[r["seat"]]["hours"] / float(rows_per_seat[r["seat"]])
        elif r["seat"] in seat_by_name:
            matched_seat_names.add(r["seat"])

        ps["attempts"] += 1
        fs["attempts"] += 1
        if r["kept_state"] == "kept":
            total_kept += 1
            ps["kept"] += 1
            fs["kept"] += 1
        elif r["kept_state"] == "discarded":
            total_discarded += 1
            ps["discarded"] += 1
            fs["discarded"] += 1
        else:
            total_unknown_kept += 1
            ps["unknown_kept"] += 1
            fs["unknown_kept"] += 1
            unknown_kept_counts[(r["raw_kept"] or "<empty>").strip()] += 1

        if hrs is not None:
            total_hours += hrs
            any_hours = True
            ps["estimated_hours"] += hrs
            ps["_has_hours"] = True
            fs["estimated_hours"] += hrs
            fs["_has_hours"] = True

        if has_stage_column:
            info = annotations.get(r["seq"], {})
            st = info.get("stage", _normalize_stage(r["stage"]))
            if st == "review":
                total_review_attempts += 1
                ps["review_attempts"] += 1
                fs["review_attempts"] += 1
                rcls = info.get("review_cls")
                if rcls == "objection":
                    total_review_rework += 1
                    ps["review_rework_rounds"] += 1
                    fs["review_catches"] += 1
                elif rcls == "retraction":
                    fs["review_retractions"] += 1
                elif rcls == "no-objection":
                    ps["verified"] = True
                elif rcls == "unclassified":
                    unclassified_reviews += 1
            elif st == "lean":
                total_lean += 1
                ps["lean_attempts"] += 1
                fs["lean_attempts"] += 1
                if info.get("premature_lean"):
                    total_premature_lean += 1
                    ps["premature_lean_attempts"] += 1
                    fs["premature_lean_attempts"] += 1
                elif info.get("discarded_post_freeze_lean"):
                    total_discarded_post_freeze_lean += 1
                    ps["discarded_post_freeze_lean"] += 1
                if r["kept_state"] == "kept" and not info.get("premature_lean"):
                    ps["verified"] = True

    for s in seats:
        if s["name"] in matched_seat_names:
            continue
        if s["hours"] is None:
            continue
        total_hours += s["hours"]
        any_hours = True
        fs = _fstat(s["family"])
        fs["estimated_hours"] += s["hours"]
        fs["_has_hours"] = True
        if s["problem"]:
            ps = _pstat(s["problem"])
            ps["estimated_hours"] += s["hours"]
            ps["_has_hours"] = True

    total_attempts = len(ordered)
    seat_label = "seats" if (seats or not uses_lane) else "lanes"
    total_seats = len(seats) if seats else len({(r["problem"], r["seat"]) for r in ordered if r["seat"]})
    est_hours = round(total_hours, 3) if any_hours else None
    verified_problems = sum(1 for p in by_problem.values() if p["verified"]) if has_stage_column else None

    if total_unknown_kept > 0:
        top_vals = ", ".join(k for k, _ in unknown_kept_counts.most_common(5))
        caveats.append(
            "%d rows with unrecognized kept_or_reverted values (%d distinct: %s) excluded from kept rate"
            % (total_unknown_kept, len(unknown_kept_counts), top_vals)
        )
    if unclassified_reviews > 0:
        caveats.append(
            "%d kept review row(s) had blank 'outcome' and were left unclassified (log --outcome via attempts.py add)"
            % unclassified_reviews
        )
    if not has_stage_column:
        caveats.append("stage column missing: premature-Lean and review-rework KPIs are reported as n/a (not inferred via regex)")

    classified_total = total_kept + total_discarded

    clean_problems = {}
    for prob in sorted(by_problem):
        ps = by_problem[prob]
        p_class = ps["kept"] + ps["discarded"]
        clean_problems[prob] = {
            "attempts": ps["attempts"],
            "kept": ps["kept"],
            "discarded": ps["discarded"],
            "unknown_kept": ps["unknown_kept"],
            "kept_rate": _ratio(ps["kept"], p_class),
            "kept_to_discarded_ratio": _ratio(ps["kept"], ps["discarded"]),
            "estimated_hours": round(ps["estimated_hours"], 3) if ps["_has_hours"] else None,
            "verified": ps["verified"] if has_stage_column else None,
            "review_attempts": ps["review_attempts"] if has_stage_column else None,
            "review_rework_rounds": ps["review_rework_rounds"] if has_stage_column else None,
            "lean_attempts": ps["lean_attempts"] if has_stage_column else None,
            "premature_lean_attempts": ps["premature_lean_attempts"] if has_stage_column else None,
            "premature_lean_ratio": _ratio(ps["premature_lean_attempts"], ps["lean_attempts"]) if has_stage_column else None,
            "discarded_post_freeze_lean": ps["discarded_post_freeze_lean"] if has_stage_column else None,
        }

    clean_families = {}
    for fam in sorted(by_family):
        fs = by_family[fam]
        f_class = fs["kept"] + fs["discarded"]
        clean_families[fam] = {
            "attempts": fs["attempts"],
            "kept": fs["kept"],
            "discarded": fs["discarded"],
            "unknown_kept": fs["unknown_kept"],
            "kept_rate": _ratio(fs["kept"], f_class),
            "estimated_hours": round(fs["estimated_hours"], 3) if fs["_has_hours"] else None,
            "review_attempts": fs["review_attempts"] if has_stage_column else None,
            "review_catches": fs["review_catches"] if has_stage_column else None,
            "review_retractions": fs["review_retractions"] if has_stage_column else None,
            "lean_attempts": fs["lean_attempts"] if has_stage_column else None,
            "premature_lean_attempts": fs["premature_lean_attempts"] if has_stage_column else None,
        }

    premature_lean_ratio_val = (
        None
        if (not has_stage_column or unclassified_reviews > 0)
        else _ratio(total_premature_lean, total_lean)
    )

    return {
        "portfolio": {
            "total_attempts": total_attempts,
            "total_seats": total_seats,
            "seat_label": seat_label,
            "estimated_hours": est_hours,
            "hours_per_kept": round(est_hours / total_kept, 3) if (est_hours is not None and total_kept > 0) else None,
            "hours_per_verified": (
                round(est_hours / verified_problems, 3)
                if (est_hours is not None and verified_problems)
                else None
            ),
            "kept": total_kept,
            "discarded": total_discarded,
            "unknown_kept": total_unknown_kept,
            "kept_rate": _ratio(total_kept, classified_total),
            "kept_to_discarded_ratio": _ratio(total_kept, total_discarded),
            "verified_results": verified_problems,
            "review_attempts": total_review_attempts if has_stage_column else None,
            "unclassified_reviews": unclassified_reviews if has_stage_column else None,
            "review_rework_rounds": total_review_rework if has_stage_column else None,
            "review_rework_rounds_per_verified": (
                _ratio(total_review_rework, verified_problems) if has_stage_column else None
            ),
            "lean_attempts": total_lean if has_stage_column else None,
            "premature_lean_attempts": total_premature_lean if has_stage_column else None,
            "premature_lean_ratio": premature_lean_ratio_val,
            "discarded_post_freeze_lean": total_discarded_post_freeze_lean if has_stage_column else None,
        },
        "by_problem": clean_problems,
        "by_family": clean_families,
        "caveats": caveats,
        "not_checked": NOT_CHECKED_NOTE,
    }


def _delta_entry(before_val, after_val, higher_is_better):
    if before_val is None or after_val is None:
        return {"before": before_val, "after": after_val, "delta": None, "pct_change": None, "direction": "n/a"}
    delta = round(after_val - before_val, 4)
    pct = round(((after_val - before_val) / float(before_val)) * 100.0, 2) if before_val != 0 else None
    if higher_is_better is None:
        direction = "n/a"
    elif delta == 0:
        direction = "unchanged"
    elif (delta > 0) == higher_is_better:
        direction = "improved"
    else:
        direction = "regressed"
    return {
        "before": before_val,
        "after": after_val,
        "delta": delta,
        "pct_change": pct,
        "direction": direction,
    }


def compare_split(rows, seats, split_date, has_stage_column, annotations, uses_lane=False):
    b_rows = [r for r in rows if r["date"] < split_date]
    a_rows = [r for r in rows if r["date"] >= split_date]
    b_seats = [s for s in seats if s["date"] and s["date"] < split_date]
    a_seats = [s for s in seats if s["date"] and s["date"] >= split_date]
    dateless_seats = sum(1 for s in seats if not s["date"])

    b_probs = {r["problem"] for r in b_rows}
    a_probs = {r["problem"] for r in a_rows}
    straddling = sorted(b_probs & a_probs)

    before = compute_metrics(b_rows, b_seats, has_stage_column, annotations=annotations, uses_lane=uses_lane)
    after = compute_metrics(a_rows, a_seats, has_stage_column, annotations=annotations, uses_lane=uses_lane)
    bp, ap = before["portfolio"], after["portfolio"]
    deltas = {
        "kept_rate": _delta_entry(bp["kept_rate"], ap["kept_rate"], higher_is_better=True),
        "review_rework_rounds_per_verified": _delta_entry(
            bp["review_rework_rounds_per_verified"], ap["review_rework_rounds_per_verified"], higher_is_better=False
        ),
        "premature_lean_ratio": _delta_entry(
            bp["premature_lean_ratio"], ap["premature_lean_ratio"], higher_is_better=False
        ),
        "hours_per_kept": _delta_entry(bp["hours_per_kept"], ap["hours_per_kept"], higher_is_better=False),
        "hours_per_verified": _delta_entry(bp["hours_per_verified"], ap["hours_per_verified"], higher_is_better=False),
        "estimated_hours": _delta_entry(bp["estimated_hours"], ap["estimated_hours"], higher_is_better=None),
    }
    return {
        "split_date": split_date,
        "split_straddling_problems": straddling,
        "dateless_seats_excluded": dateless_seats,
        "before": before,
        "after": after,
        "deltas": deltas,
    }


def filter_records(rows, seats, problem=None, since=None, until=None):
    prob_norm = problem.strip().lstrip("#") if problem is not None else None
    f_rows = []
    for r in rows:
        if prob_norm and r["problem"] != prob_norm:
            continue
        if since and r["date"] < since:
            continue
        if until and r["date"] > until:
            continue
        f_rows.append(r)

    referenced_seats = {r["seat"] for r in f_rows if r["seat"]}
    f_seats = []
    excluded_unattributed = 0
    excluded_dateless = 0
    for s in seats:
        if since or until:
            if not s["date"]:
                excluded_dateless += 1
                continue
            if since and s["date"] < since:
                continue
            if until and s["date"] > until:
                continue
        if prob_norm:
            if s["problem"] == prob_norm or s["name"] in referenced_seats:
                f_seats.append(s)
            else:
                if s["problem"] is None:
                    excluded_unattributed += 1
                continue
        else:
            f_seats.append(s)
    return f_rows, f_seats, excluded_unattributed, excluded_dateless


def _fmt_num(val, suffix=""):
    if val is None:
        return "n/a"
    return "%s%s" % (val, suffix)


def _fmt_pct(val):
    if val is None:
        return "n/a"
    return "%.1f%%" % (val * 100.0)


def print_text_report(report):
    p = report["portfolio"]
    lbl = p.get("seat_label", "seats").capitalize()
    print("Swarm efficiency summary")
    print("  Attempts: %d  |  %s: %d  |  Estimated hours: %s" % (
        p["total_attempts"], lbl, p["total_seats"], _fmt_num(p["estimated_hours"], "h")
    ))
    unk_note = ("  |  Unknown status: %d" % p["unknown_kept"]) if p.get("unknown_kept") else ""
    print("  Kept vs discarded: %d / %d (kept rate %s, ratio %s)%s" % (
        p["kept"], p["discarded"], _fmt_pct(p["kept_rate"]), _fmt_num(p["kept_to_discarded_ratio"]), unk_note
    ))
    if p["review_rework_rounds"] is None:
        print("  Review rework rounds / verified result: n/a (stage column missing)")
        print("  Premature-Lean ratio: n/a (stage column missing)")
    else:
        print("  Review rework rounds / verified result: %s (%d rework rounds across %d verified result(s))" % (
            _fmt_num(p["review_rework_rounds_per_verified"]), p["review_rework_rounds"], p["verified_results"]
        ))
        if p.get("unclassified_reviews"):
            print("  Premature-Lean ratio: n/a (unclassified reviews — log --outcome)")
        else:
            print("  Premature-Lean ratio: %s (%d / %d Lean attempts; %d discarded post-freeze retries)" % (
                _fmt_pct(p["premature_lean_ratio"]), p["premature_lean_attempts"], p["lean_attempts"],
                p["discarded_post_freeze_lean"],
            ))

    if report["by_problem"]:
        print("\nPer-problem KPIs:")
        for prob, ps in report["by_problem"].items():
            print("  - %s: %d attempts (%d kept, %s), hours=%s, rework=%s, premature_lean=%s" % (
                prob, ps["attempts"], ps["kept"], _fmt_pct(ps["kept_rate"]),
                _fmt_num(ps["estimated_hours"], "h"),
                _fmt_num(ps["review_rework_rounds"]),
                _fmt_pct(ps["premature_lean_ratio"]),
            ))

    if report["by_family"]:
        print("\nModel-family breakdown:")
        for fam, fs in report["by_family"].items():
            print("  - %s: %d attempts (kept %s), hours=%s, reviews=%s (catches=%s, retractions=%s)" % (
                fam, fs["attempts"], _fmt_pct(fs["kept_rate"]), _fmt_num(fs["estimated_hours"], "h"),
                _fmt_num(fs["review_attempts"]), _fmt_num(fs["review_catches"]), _fmt_num(fs["review_retractions"]),
            ))

    if "comparison" in report:
        cmp_d = report["comparison"]
        print("\nBefore vs after %s:" % cmp_d["split_date"])
        if cmp_d["split_straddling_problems"]:
            print("  (split-straddling problems: %s)" % ", ".join(cmp_d["split_straddling_problems"]))
        if cmp_d.get("dateless_seats_excluded"):
            print("  (excluded %d dateless seat(s) from split buckets)" % cmp_d["dateless_seats_excluded"])
        for metric, d in cmp_d["deltas"].items():
            pct_s = (" (%+.2f%%)" % d["pct_change"]) if d["pct_change"] is not None else ""
            print("  - %s: %s -> %s (delta %s%s, %s)" % (
                metric, _fmt_num(d["before"]), _fmt_num(d["after"]),
                _fmt_num(d["delta"]), pct_s, d["direction"],
            ))

    if report.get("caveats"):
        print("\nCaveats:")
        for c in report["caveats"]:
            print("  - %s" % c)


def run_self_test(as_json=False):
    failures = []
    cases = 0

    def chk(name, ok, detail):
        nonlocal cases
        cases += 1
        if not ok:
            failures.append("%s: %s" % (name, detail))

    with tempfile.TemporaryDirectory() as tmp:
        # 1. Canonical 9-col without stage: NO bogus premature-Lean regex
        tsv9 = os.path.join(tmp, "demo9.tsv")
        with open(tsv9, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh, delimiter="\t", lineterminator="\n")
            w.writerow(["date", "problem", "seat", "family", "hypothesis", "what_was_run", "result", "kept", "evidence"])
            w.writerow(["2026-01-05", "T1", "p1", "openai", "proof", "seat.py + lean_gate.py", "gate PASS", "yes", "e"])
        r9, m9, e9 = load_attempts_tsv(tsv9)
        rep9 = compute_metrics(r9, [], m9["has_stage_column"])
        chk("no_stage_no_regex_guess", not e9 and rep9["portfolio"]["premature_lean_ratio"] is None and rep9["portfolio"]["kept"] == 1, rep9)

        # 2. Structured 13-col log: route-scoped premature Lean, statement-check exemption, blank outcome -> unclassified (R2-15)
        tsv13 = os.path.join(tmp, "structured.tsv")
        cols13 = ["date", "problem", "seat", "family", "hypothesis", "what_was_run", "result", "kept", "evidence", "stage", "route", "outcome", "duration_sec"]
        srows = [
            ["2026-01-10", "P1", "stmt-1", "openai", "bridge check", "lean_gate", "ok", "yes", "s.lean", "statement-check", "R1", "pass", "300"],
            ["2026-01-10", "P1", "p1", "openai", "draft", "prover", "lemma verified numerically", "yes", "a.md", "proving", "R1", "", "1800"],
            ["2026-01-10", "P1", "l1", "openai", "early lean", "lake build", "partial", "no", "l1.lean", "lean", "R1", "fail", "1800"],
            ["2026-01-10", "P1", "r-crash", "zhipu", "review", "review", "timed out", "no", "rc.md", "review", "R1", "inconclusive", "600"],
            ["2026-01-10", "P1", "r-blank", "zhipu", "review blank", "review", "rejected v1 approach is gone", "yes", "rb.md", "review", "R1", "", "600"],
            ["2026-01-10", "P1", "r1", "zhipu", "review v1", "review", "found constant drift", "yes", "r1.md", "review", "R1", "objection", "1200"],
            ["2026-01-31", "P1", "r2", "google", "review v2", "review", "No objection.", "yes", "r2.md", "review", "R1", "no-objection", "900"],
            ["2026-02-02", "P1", "l2", "openai", "tactic retry", "lake build", "timeout", "no", "l2.lean", "lean", "R1", "fail", "600"],
            ["2026-02-02", "P1", "l3", "openai", "final lean", "lean_gate", "RESULT: PASS", "yes", "l3.lean", "lean", "R1", "pass", "600"],
            ["2026-02-02", "P1", "l4", "openai", "unreviewed route", "lake build", "ok", "yes", "l4.lean", "lean", "R2", "pass", "600"],
        ]
        with open(tsv13, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh, delimiter="\t", lineterminator="\n")
            w.writerow(cols13)
            w.writerows(srows)
        r13, m13, e13 = load_attempts_tsv(tsv13)
        ann13 = annotate_chronological_gates(r13, m13["has_stage_column"])
        rep13 = compute_metrics(r13, [], m13["has_stage_column"], annotations=ann13)
        p13 = rep13["portfolio"]
        chk("structured_premature_and_post_freeze", p13["lean_attempts"] == 4 and p13["premature_lean_attempts"] == 2 and p13["discarded_post_freeze_lean"] == 1, p13)
        chk("blank_outcome_unclassified_not_catch", p13["review_rework_rounds"] == 1 and rep13["by_family"]["zhipu"]["review_catches"] == 1 and any("unclassified" in c for c in rep13["caveats"]), (p13, rep13["caveats"]))

        # 3. Split-straddling preserves gate state + raw hours direction is n/a
        cmp13 = compare_split(r13, [], "2026-02-01", m13["has_stage_column"], ann13)
        chk("split_preserves_gate_state", cmp13["after"]["portfolio"]["premature_lean_attempts"] == 1 and "P1" in cmp13["split_straddling_problems"], cmp13["after"]["portfolio"])
        chk("raw_hours_direction_na", cmp13["deltas"]["estimated_hours"]["direction"] == "n/a", cmp13["deltas"]["estimated_hours"])

        # 4. Deduplicated multi-row seat hours & unmatched family reconciliation & --problem isolation
        tsv_dup = os.path.join(tmp, "dup.tsv")
        with open(tsv_dup, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh, delimiter="\t", lineterminator="\n")
            w.writerow(["date", "problem", "seat", "family", "hypothesis", "what_was_run", "result", "kept", "evidence"])
            for i in range(3):
                w.writerow(["2026-02-10", "P1", "s1", "openai", "h%d" % i, "run", "ok", "yes", "e"])
        sdir = os.path.join(tmp, "seats")
        os.makedirs(os.path.join(sdir, "s1"))
        os.makedirs(os.path.join(sdir, "s2"))
        with open(os.path.join(sdir, "s1", "meta.json"), "w", encoding="utf-8") as fh:
            json.dump({"name": "s1", "family": "openai", "started": "2026-02-10T01:00:00Z", "seat_seconds": 3600}, fh)
        with open(os.path.join(sdir, "s2", "meta.json"), "w", encoding="utf-8") as fh:
            json.dump({"name": "s2", "family": "anthropic", "started": "2026-02-10T02:00:00Z", "seat_seconds": 7200}, fh)
        rd, md, _ = load_attempts_tsv(tsv_dup)
        sd, _ = load_seats_dir(sdir)
        rep_all = compute_metrics(rd, sd, md["has_stage_column"])
        chk("dedup_seat_hours_and_unmatched_family", rep_all["portfolio"]["estimated_hours"] == 3.0 and rep_all["by_family"]["openai"]["estimated_hours"] == 1.0 and rep_all["by_family"]["anthropic"]["estimated_hours"] == 2.0, rep_all)
        fr_p1, fs_p1, excl_u, _ = filter_records(rd, sd, problem="P1")
        rep_p1 = compute_metrics(fr_p1, fs_p1, md["has_stage_column"])
        chk("problem_filter_no_seat_leak", rep_p1["portfolio"]["total_seats"] == 1 and rep_p1["portfolio"]["estimated_hours"] == 1.0 and excl_u == 1, (rep_p1, excl_u))

        # 5. Production 8-col schema: keep private -> kept, unknown values excluded with caveat, seat_label == 'lanes' (R2-2)
        tsv8 = os.path.join(tmp, "prod8.tsv")
        with open(tsv8, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh, delimiter="\t", lineterminator="\n")
            w.writerow(["date", "lane", "problem", "hypothesis", "what_was_run", "result", "kept_or_reverted", "commit"])
            w.writerow(["2026-02-10T05:42:27Z..05:57:04Z", "desk-a", "#99", "h", "run", "ok", "keep private", "abc123"])
            w.writerow(["2026-02-10T06:00Z", "desk-a", "#99", "h2", "run", "bad", "reverted", "def456"])
            w.writerow(["2026-02-10T06:30Z", "desk-b", "#99", "h3", "run", "draft", "proof draft", "ghi789"])
        r8, m8, e8 = load_attempts_tsv(tsv8)
        rep8 = compute_metrics(r8, [], m8["has_stage_column"], uses_lane=m8["uses_lane"])
        chk(
            "production_unknown_kept_caveat_and_lanes",
            not e8 and rep8["portfolio"]["kept"] == 1 and rep8["portfolio"]["discarded"] == 1
            and rep8["portfolio"]["unknown_kept"] == 1 and rep8["portfolio"]["kept_rate"] == 0.5
            and rep8["portfolio"]["seat_label"] == "lanes"
            and any("unrecognized kept_or_reverted" in c for c in rep8["caveats"]),
            rep8,
        )

        # 6. Canonical --lenient keeps strict yes/no (skips `maybe`, never counts as discarded) (R2-13)
        tsv_m = os.path.join(tmp, "maybe.tsv")
        with open(tsv_m, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh, delimiter="\t", lineterminator="\n")
            w.writerow(["date", "problem", "seat", "family", "hypothesis", "what_was_run", "result", "kept", "evidence"])
            w.writerow(["2026-02-10", "P1", "s1", "openai", "h1", "r", "ok", "yes", "e"])
            w.writerow(["2026-02-10", "P1", "s2", "openai", "h2", "r", "ok", "maybe", "e"])
        rm, mm, em = load_attempts_tsv(tsv_m, lenient=True)
        chk("canonical_lenient_skips_invalid_kept", not em and len(rm) == 1 and mm["rows_skipped"] == 1, (rm, mm, em))

        # 7. Non-finite duration rejected
        tsv_inf = os.path.join(tmp, "inf.tsv")
        with open(tsv_inf, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh, delimiter="\t", lineterminator="\n")
            w.writerow(["date", "problem", "seat", "family", "hypothesis", "what_was_run", "result", "kept", "evidence", "duration_sec"])
            w.writerow(["2026-02-10", "P1", "s1", "openai", "h", "run", "ok", "yes", "e", "1e400"])
        _, _, e_inf = load_attempts_tsv(tsv_inf)
        chk("reject_nonfinite_duration", bool(e_inf), e_inf)

    payload = {"result": "PASS" if not failures else "FAIL", "cases": cases, "errors": failures}
    if as_json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        for f in failures:
            print("SELF-TEST FAIL: %s" % f, file=sys.stderr)
        print("efficiency self-test: %s (%d cases)" % (payload["result"], cases))
    return 0 if not failures else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--attempts", default=None, help="path to attempts.tsv (defaults to research/attempts.tsv if --seats-dir omitted)")
    ap.add_argument("--seats-dir", help="optional directory of seat folders containing meta.json (e.g. runs/)")
    ap.add_argument("--problem", help="filter metrics to one problem identifier")
    ap.add_argument("--since", help="inclusive start date filter (YYYY-MM-DD)")
    ap.add_argument("--until", help="inclusive end date filter (YYYY-MM-DD)")
    ap.add_argument("--compare-split", help="compute before (< DATE) vs after (>= DATE) KPI deltas (YYYY-MM-DD)")
    ap.add_argument("--lenient", action="store_true", help="skip malformed rows instead of aborting, recording rows_skipped")
    ap.add_argument("--json", action="store_true", help="emit JSON output")
    ap.add_argument("--self-test", action="store_true", help="run built-in positive and negative regression suite")
    a = ap.parse_args(argv)

    if a.self_test:
        return run_self_test(as_json=a.json)

    try:
        since = parse_iso_date(a.since, "--since")
        until = parse_iso_date(a.until, "--until")
        split_date = parse_iso_date(a.compare_split, "--compare-split")
    except ValueError as exc:
        print("efficiency: %s" % exc, file=sys.stderr)
        return 2
    if since and until and since > until:
        print("efficiency: --since (%s) cannot be after --until (%s)" % (since, until), file=sys.stderr)
        return 2
    if a.problem is not None and not a.problem.strip().lstrip("#"):
        print("efficiency: --problem must name a non-empty identifier (got %r)" % a.problem, file=sys.stderr)
        return 2

    attempts_path = a.attempts
    if attempts_path is None and not a.seats_dir:
        attempts_path = "research/attempts.tsv"

    rows, meta_info, errs = (
        load_attempts_tsv(attempts_path, lenient=a.lenient)
        if attempts_path
        else ([], {"schema": "seats-only", "has_stage_column": False, "rows_skipped": 0, "uses_lane": False}, [])
    )
    seats, serrs = load_seats_dir(a.seats_dir)
    all_errs = errs + serrs
    if all_errs:
        if a.json:
            print(json.dumps({"result": "ERROR", "errors": all_errs}, indent=2, sort_keys=True))
        else:
            for e in all_errs:
                print("efficiency: %s" % e, file=sys.stderr)
        return 1

    annotations = annotate_chronological_gates(rows, meta_info["has_stage_column"])
    f_rows, f_seats, excl_unattr, excl_dateless = filter_records(
        rows, seats, problem=a.problem, since=since, until=until
    )
    caveats = []
    if meta_info["rows_skipped"]:
        caveats.append("lenient mode skipped %d malformed row(s)" % meta_info["rows_skipped"])
    if excl_unattr:
        caveats.append("excluded %d seat(s) from --seats-dir with no 'problem' metadata during --problem filter" % excl_unattr)
    if excl_dateless:
        caveats.append("excluded %d dateless seat(s) from --seats-dir during date filtering" % excl_dateless)

    report = compute_metrics(
        f_rows, f_seats, meta_info["has_stage_column"],
        annotations=annotations, caveats=caveats, uses_lane=meta_info["uses_lane"],
    )
    report["schema"] = meta_info["schema"]
    report["rows_skipped"] = meta_info["rows_skipped"]
    report["filters"] = {
        "attempts": attempts_path,
        "seats_dir": a.seats_dir,
        "problem": a.problem,
        "since": since,
        "until": until,
    }
    if split_date:
        report["comparison"] = compare_split(
            f_rows, f_seats, split_date, meta_info["has_stage_column"], annotations, uses_lane=meta_info["uses_lane"]
        )

    if a.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print_text_report(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
