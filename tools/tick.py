#!/usr/bin/env python3
"""Tier-0 deterministic offline bookkeeping tick for a swarm workspace.

  tick.py [--root DIR] [--runs-dir DIR] [--stale-hours 6] [--json] [--out FILE]

Replaces manual coordinator bookkeeping turns with one zero-cost script pass:
  1. Audits seat folders in runs/ (open, finished, failed, malformed, or overdue past --stale-hours).
  2. Checks research/attempts.tsv (if present) via tools/attempts.py rules.
  3. Validates every research/maps/*_map.tsv (if present) via tools/lemma_map.py and reports gap counts.
  4. Runs tools/usage_guard.py evaluation (resolving relative hook paths from the workspace's swarm.json).

Never launches seats, never edits ledgers, and makes no network calls.
Failed seats (non-zero exit codes) and corrupt metadata emit explicit flags requiring review.
Exit codes: 0 clean, 1 flags/holds require attention, 2 usage error.
"""
import argparse
import datetime as dt
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import attempts as attempts_mod  # noqa: E402
import lemma_map  # noqa: E402
import swarmcfg  # noqa: E402
import usage_guard  # noqa: E402

UTC = dt.timezone.utc


def inspect_runs(rd, now, stale_hours):
    summary = {"total": 0, "open": [], "stale": [], "failed": [], "done": 0}
    flags = []
    if not os.path.isdir(rd):
        return summary, flags
    cutoff = dt.timedelta(hours=float(stale_hours))
    for name in sorted(os.listdir(rd)):
        if name.startswith("."):
            continue
        p = os.path.join(rd, name)
        if not os.path.isdir(p):
            continue
        meta_path = os.path.join(p, "meta.json")
        if not os.path.isfile(meta_path):
            continue
        summary["total"] += 1
        try:
            with open(meta_path, encoding="utf-8") as fh:
                m = json.load(fh)
            if not isinstance(m, dict):
                raise ValueError("meta.json is not a JSON object")
            prov = m.get("provider")
            if prov is not None and (not isinstance(prov, str) or not prov.strip()):
                raise ValueError("invalid provider field")
            start = usage_guard.ts(m.get("started"))
            end = usage_guard.ts(m.get("ended"))
            queued = usage_guard.ts(m.get("queued"))
        except (OSError, ValueError, TypeError) as exc:
            flags.append("malformed seat %s: %s" % (name, exc))
            continue

        if start is None and queued is None and end is None:
            flags.append("malformed seat %s: missing started/queued/ended timestamps" % name)
            continue

        if end is None:
            summary["open"].append(name)
            ref = start or queued
            if ref and (now - ref) > cutoff:
                summary["stale"].append(name)
                flags.append("stale open seat %s (older than %.1f h)" % (name, stale_hours))
        else:
            if start and end < start:
                flags.append("invalid seat %s: ended precedes started" % name)
            elif not start:
                m_copy = dict(m, _start=start, _end=end)
                try:
                    closed = usage_guard.closed_queue(m_copy)
                except ValueError as exc:
                    closed = False
                    flags.append("malformed seat %s: %s" % (name, exc))
                if not closed:
                    flags.append("malformed seat %s: ended without started or confirmed queue closure" % name)
                elif m.get("exit") not in (0, None):
                    summary["failed"].append({"name": name, "exit": m.get("exit")})
                    flags.append("failed seat %s (exit=%s)" % (name, m.get("exit")))
                else:
                    summary["done"] += 1
            elif m.get("exit") not in (0, None):
                summary["failed"].append({"name": name, "exit": m.get("exit")})
                flags.append("failed seat %s (exit=%s)" % (name, m.get("exit")))
            else:
                summary["done"] += 1
    return summary, flags


def inspect_attempts(root):
    path = os.path.join(root, "research", "attempts.tsv")
    if not os.path.isfile(path):
        return {"present": False, "rows": 0}, []
    try:
        rows = attempts_mod.read(path)
    except OSError as exc:
        return {"present": True, "rows": 0}, ["attempts.tsv unreadable: %s" % exc]
    flags = []
    if not rows or len(rows[0]) < len(attempts_mod.COLS) or rows[0][:len(attempts_mod.COLS)] != attempts_mod.COLS:
        flags.append("attempts.tsv: bad header (expected prefix %s)" % "\t".join(attempts_mod.COLS))
        return {"present": True, "rows": max(len(rows) - 1, 0)}, flags
    expected_len = len(rows[0])
    for i, r in enumerate(rows[1:], 2):
        if len(r) < len(attempts_mod.COLS) or len(r) != expected_len:
            flags.append("attempts.tsv:%d expected %d columns, got %d" % (i, expected_len, len(r)))
            continue
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", r[0]):
            flags.append("attempts.tsv:%d date %r is not YYYY-MM-DD" % (i, r[0]))
        if r[7] not in ("yes", "no"):
            flags.append("attempts.tsv:%d kept must be yes or no" % i)
        if not r[4] or not r[6]:
            flags.append("attempts.tsv:%d hypothesis and result are required" % i)
    return {"present": True, "rows": len(rows) - 1}, flags


def inspect_maps(root):
    maps_dir = os.path.join(root, "research", "maps")
    if not os.path.isdir(maps_dir):
        return {}, []
    out = {}
    flags = []
    for path in sorted(glob.glob(os.path.join(maps_dir, "*_map.tsv"))):
        rel = os.path.relpath(path, root)
        rows, order, errs = lemma_map.load_rows(path)
        if errs:
            flags.extend(["map %s: %s" % (rel, e) for e in errs])
            out[rel] = {"valid": False, "errors": len(errs)}
            continue
        info = lemma_map.summarize(rows, order)
        out[rel] = {
            "valid": True,
            "claims": len(order),
            "gap": info["gap"],
            "routes": {k: v["remaining_below_reviewed"] for k, v in info["routes"].items() if v["state"] == "viable"},
        }
    return out, flags


def run_tick(root, runs_dir=None, stale_hours=6.0, now=None, cfg=None):
    root = os.path.abspath(root)
    now = now or dt.datetime.now(UTC)
    if cfg is None:
        cfg_file = os.path.join(root, "swarm.json")
        if os.path.isfile(cfg_file):
            cfg = swarmcfg.load(cfg_file)
        else:
            cfg = swarmcfg.load(None)
            cfg["_config_dir"] = root
    else:
        cfg = dict(cfg)
        cfg.setdefault("_config_dir", root)
    rd = runs_dir or cfg["runs_dir"]
    if not os.path.isabs(rd):
        rd = os.path.join(root, swarmcfg.expand(rd))

    run_sum, run_flags = inspect_runs(rd, now, stale_hours)
    att_sum, att_flags = inspect_attempts(root)
    map_sum, map_flags = inspect_maps(root)
    guard_level, guard_msg = usage_guard.evaluate(cfg, rd, at=now)
    flags = list(run_flags) + list(att_flags) + list(map_flags)
    if guard_level >= 1:
        flags.append("usage_guard %s: %s" % (["ok", "warn", "stop"][guard_level], guard_msg))

    report = {
        "checked_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "root": root,
        "runs": run_sum,
        "attempts": att_sum,
        "maps": map_sum,
        "usage_guard": {"level": guard_level, "status": ["ok", "warn", "stop"][guard_level], "message": guard_msg},
        "flags": flags,
    }
    return report, (1 if flags else 0)


def format_text(report):
    lines = [
        "Swarm bookkeeping tick (%s)" % report["checked_at"],
        "  runs: total=%d done=%d open=%d stale=%d failed=%d"
        % (report["runs"]["total"], report["runs"]["done"], len(report["runs"]["open"]),
           len(report["runs"]["stale"]), len(report["runs"]["failed"])),
        "  attempts: %s" % ("%d row(s)" % report["attempts"]["rows"] if report["attempts"]["present"] else "none"),
        "  usage_guard: %s (%s)" % (report["usage_guard"]["status"], report["usage_guard"]["message"]),
    ]
    if report["maps"]:
        lines.append("  maps:")
        for rel, info in report["maps"].items():
            if not info["valid"]:
                lines.append("    %s: INVALID (%d error(s))" % (rel, info["errors"]))
            else:
                lines.append("    %s: %d claim(s), gap=%s" % (rel, info["claims"], ", ".join(info["gap"]) or "none"))
    if report["flags"]:
        lines.append("Flags (%d):" % len(report["flags"]))
        for f in report["flags"]:
            lines.append("  - %s" % f)
    else:
        lines.append("Status: clean (0 flags)")
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=".", help="working repository root (default: .)")
    ap.add_argument("--runs-dir", help="override runs directory")
    ap.add_argument("--stale-hours", type=float, default=6.0, help="flag open seats older than this (default: 6)")
    ap.add_argument("--json", action="store_true", help="output JSON")
    ap.add_argument("--out", help="also write the report to FILE")
    a = ap.parse_args(argv)
    if a.stale_hours <= 0:
        ap.error("--stale-hours must be positive")
    report, code = run_tick(a.root, runs_dir=a.runs_dir, stale_hours=a.stale_hours)
    text = (json.dumps(report, indent=2) + "\n") if a.json else format_text(report)
    if a.out:
        parent = os.path.dirname(os.path.abspath(a.out))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(text)
    sys.stdout.write(text)
    return code


if __name__ == "__main__":
    sys.exit(main())
