#!/usr/bin/env python3
"""Usage guard: decide whether to start more agent work, from what the seat runner recorded.

  usage_guard.py guard [--provider NAME] [--model M] [--tier N | --role ROLE]   # one line; exit 0 ok, 1 warn, 2 stop
                                                     # tier caps are checked only with --role or --tier
  usage_guard.py report [--hours 24]                   # seat time, runs and estimated cost per provider and tier

Works with any agent CLI or API, because it reads the run folders that tools/seat.py writes (meta.json:
provider, model, start, end, seat seconds, brief and output size). The universal budget unit is the
seat-hour: wall-clock time a seat ran. Limits come from swarm.json:

  "providers": {"codex": {"max_seat_hours_per_day": 20, "max_runs_per_hour": 6, ...}},
  "usage": {"window_hours": 1, "warn_fraction": 0.7, "hold_on_warning": false,
            "prices_usd_per_seat_hour": {"codex": 4.0},
            "max_seat_hours_per_day_by_tier": {"3": 6},
            "hook_check": [{"path": "~/.config/agent/hooks.json", "contains": "block-models", "label": "model-block hook"}]},
  "banned_models": ["some-expensive-model"]

`usage.hook_check` is an optional list of `{path, contains, label}` entries to verify that a pre-run
model-block hook is still installed (agent wrappers can overwrite hook files during updates). A missing
file or missing marker raises a warning (level 1).

Cost figures are estimates you supply; nothing here knows what a provider charges. Character counts
are a floor, not a token count: agents re-read files and their own context many times per run.
If your provider reports live plan usage or quota, track that directly rather than relying on
artificial internal throttles: this guard only sees what the seat runner recorded.
"""
import argparse, datetime as dt, json, os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import swarmcfg  # noqa: E402

UTC = dt.timezone.utc


def ts(s):
    if s is None:
        return None
    if not isinstance(s, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z", s, re.ASCII):
        raise ValueError("expected UTC YYYY-MM-DDTHH:MM:SS[.ffffff]Z")
    fmt = "%Y-%m-%dT%H:%M:%S" + (".%f" if "." in s else "") + "Z"
    return dt.datetime.strptime(s, fmt).replace(tzinfo=UTC)


def closed_queue(record):
    """A reconciled or refused queue entry can end without ever starting a worker."""
    recovery = record.get("recovery")
    if not isinstance(recovery, dict) or recovery.get("state") not in (
        "stale queue closed at reconciliation",
        "refused at admission",
    ):
        return False
    if recovery.get("state") == "stale queue closed at reconciliation":
        if any(record.get(k) is not None for k in ("actual_start", "exit", "seat_seconds")):
            return False
    else:
        if record.get("actual_start") is not None or record.get("seat_seconds") not in (0, 0.0, None):
            return False
    queued = ts(record.get("queued"))
    return queued is not None and queued <= record["_end"] and ts(recovery.get("recorded")) == record["_end"]


def runs(rd):
    out = []
    if not os.path.isdir(rd):
        return out
    for n in os.listdir(rd):
        path = os.path.join(rd, n, "meta.json")
        try:
            with open(path) as fh:
                m = json.load(fh)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except (OSError, ValueError) as exc:
            raise ValueError("%s: %s" % (path, exc)) from exc
        if not isinstance(m, dict):
            raise ValueError("%s: expected a seat object" % path)
        prov = m.get("provider")
        if prov is not None and (not isinstance(prov, str) or not prov.strip()):
            raise ValueError("%s: invalid provider" % path)
        if m.get("queued") is not None:
            try:
                ts(m.get("queued"))
            except ValueError as exc:
                raise ValueError("%s: invalid queued: %s" % (path, exc)) from exc
        for field, key in (("started", "_start"), ("ended", "_end")):
            try:
                m[key] = ts(m.get(field))
            except ValueError as exc:
                raise ValueError("%s: invalid %s: %s" % (path, field, exc)) from exc
        if m["_end"] and not m["_start"]:
            try:
                closed = closed_queue(m)
            except ValueError as exc:
                raise ValueError("%s: invalid queue timestamp: %s" % (path, exc)) from exc
            if not closed:
                raise ValueError("%s: ended without started or confirmed queue closure" % path)
        elif m["_end"] and m["_end"] < m["_start"]:
            raise ValueError("%s: ended precedes started" % path)
        out.append(m)
    return out


def seat_hours(m, since, until):
    """Seat time of one run inside [since, until]; a running run counts up to now."""
    s, e = m["_start"], m["_end"] or until
    if not s or e <= since or s >= until:
        return 0.0
    return (min(e, until) - max(s, since)).total_seconds() / 3600


def check_hooks(cfg):
    """Check configured model-block hook files for integrity.

    Returns warning/error messages (malformed entries are prefixed with 'invalid hook_check: ' so
    evaluate() fails closed at level 2). Relative hook paths resolve against cfg['_config_dir'].
    """
    issues = []
    checks = cfg.get("usage", {}).get("hook_check")
    if checks is None:
        return issues
    if not isinstance(checks, list):
        return ["invalid hook_check: expected a list"]
    base_dir = cfg.get("_config_dir") or os.getcwd()
    for idx, item in enumerate(checks):
        if not isinstance(item, dict):
            issues.append("invalid hook_check: entry %d must be an object" % idx)
            continue
        raw_path = item.get("path")
        marker = item.get("contains")
        if not isinstance(raw_path, str) or not raw_path.strip():
            issues.append("invalid hook_check: entry %d missing non-empty 'path'" % idx)
            continue
        if not isinstance(marker, str) or not marker.strip():
            issues.append("invalid hook_check: entry %d missing non-empty 'contains'" % idx)
            continue
        label = item.get("label") if isinstance(item.get("label"), str) and item.get("label").strip() else raw_path
        path = swarmcfg.resolve_path(raw_path, base_dir=base_dir)
        try:
            text = open(path, encoding="utf-8", errors="replace").read()
        except OSError:
            issues.append("%s missing (%s)" % (label, raw_path))
            continue
        if marker not in text:
            issues.append("%s missing marker %r in %s" % (label, marker, raw_path))
    return issues


def evaluate(cfg, rd, provider=None, model=None, at=None, tier=None):
    """Return (level, message): 0 ok, 1 warn, 2 stop. With a tier, also apply that tier's seat-hour cap."""
    at = at or dt.datetime.now(UTC)
    if model and model in cfg.get("banned_models", []):
        return 2, "model %s is on the banned list" % model
    try:
        rs = runs(rd)
    except ValueError as exc:
        return 2, str(exc)
    provs = [provider] if provider else sorted(set(cfg["providers"]) | {m.get("provider") for m in rs if m.get("provider")})
    wf = float(cfg["usage"].get("warn_fraction", 0.7))
    level, msgs = 0, []
    hook_issues = check_hooks(cfg)
    for hi in hook_issues:
        level = max(level, 2 if hi.startswith("invalid hook_check:") else 1)
        msgs.append(hi)
    for p in provs:
        pc = cfg["providers"].get(p, {})
        mine = [m for m in rs if m.get("provider") == p]
        day = sum(seat_hours(m, at - dt.timedelta(days=1), at) for m in mine)
        hour_runs = sum(1 for m in mine if m["_start"] and m["_start"] >= at - dt.timedelta(hours=1))
        for value, limit, label in ((day, pc.get("max_seat_hours_per_day"), "seat-hours in 24 h"),
                                    (hour_runs, pc.get("max_runs_per_hour"), "runs started in the last hour")):
            if limit is None:
                continue
            if value >= limit:
                level = 2; msgs.append("%s: %.1f %s (limit %s)" % (p, value, label, limit))
            elif value >= wf * limit:
                level = max(level, 1); msgs.append("%s: %.1f %s (warn at %.0f%% of %s)" % (p, value, label, 100 * wf, limit))
    tier_cap = cfg["usage"].get("max_seat_hours_per_day_by_tier", {}).get(str(tier)) if tier is not None else None
    if tier_cap is not None:
        used = sum(seat_hours(m, at - dt.timedelta(days=1), at) for m in rs if str(m.get("tier")) == str(tier))
        if used >= float(tier_cap):
            level = 2; msgs.append("tier %s: %.1f seat-hours in 24 h (cap %s)" % (tier, used, tier_cap))
        elif used >= wf * float(tier_cap):
            level = max(level, 1); msgs.append("tier %s: %.1f seat-hours in 24 h (warn at %.0f%% of %s)" % (tier, used, 100 * wf, tier_cap))
    cap = cfg["usage"].get("max_est_usd_per_day")
    if cap:
        usd = estimate_usd(cfg, rs, at - dt.timedelta(days=1), at)
        if usd >= cap:
            level = 2; msgs.append("estimated $%.0f in 24 h (cap $%s)" % (usd, cap))
        elif usd >= wf * cap:
            level = max(level, 1); msgs.append("estimated $%.0f in 24 h (warn, cap $%s)" % (usd, cap))
    return level, "; ".join(msgs) or "within limits"


def estimate_usd(cfg, rs, since, until):
    prices = cfg["usage"].get("prices_usd_per_seat_hour", {})
    return sum(seat_hours(m, since, until) * float(prices.get(m.get("provider"), 0)) for m in rs)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs-dir")
    sp = ap.add_subparsers(dest="cmd", required=True)
    g = sp.add_parser("guard"); g.add_argument("--provider"); g.add_argument("--model"); g.add_argument("--tier"); g.add_argument("--role")
    r = sp.add_parser("report"); r.add_argument("--hours", type=float, default=24)
    a = ap.parse_args(argv)
    cfg = swarmcfg.load()
    rd = swarmcfg.expand(a.runs_dir or cfg["runs_dir"])
    if a.cmd == "guard":
        tier, provider, model = a.tier, a.provider, a.model
        if a.role:
            seat, err = swarmcfg.resolve(cfg, a.role, a.provider, a.model)
            if err:
                print("stop: %s" % err); return 2
            tier, provider, model = seat["tier"], seat["provider"], seat["model"]
        level, msg = evaluate(cfg, rd, provider, model, tier=tier)
        print("%s: %s" % (["ok", "warn", "stop"][level], msg))
        return level
    at = dt.datetime.now(UTC)
    since = at - dt.timedelta(hours=a.hours)
    try:
        rs = runs(rd)
    except ValueError as exc:
        print("stop: %s" % exc, file=sys.stderr)
        return 2
    print("Seat usage over the last %.0f h (from %s)" % (a.hours, rd))
    print("%-14s %5s %8s %10s %10s" % ("provider", "runs", "seat-h", "brief kB", "est. USD"))
    for p in sorted({m.get("provider", "?") for m in rs}):
        mine = [m for m in rs if m.get("provider") == p and m["_start"] and (m["_end"] or at) >= since]
        print("%-14s %5d %8.2f %10.1f %10.2f" % (p, len(mine), sum(seat_hours(m, since, at) for m in mine),
                                                  sum(m.get("brief_chars", 0) for m in mine) / 1e3, estimate_usd(cfg, mine, since, at)))
    tiers = sorted({str(m.get("tier")) for m in rs if m.get("tier") is not None})
    if tiers:
        caps = cfg["usage"].get("max_seat_hours_per_day_by_tier", {})
        print("%-14s %5s %8s %10s" % ("tier", "runs", "seat-h", "cap/24h"))
        for t in tiers:
            mine = [m for m in rs if str(m.get("tier")) == t and m["_start"] and (m["_end"] or at) >= since]
            print("%-14s %5d %8.2f %10s" % ("tier " + t, len(mine), sum(seat_hours(m, since, at) for m in mine), caps.get(t, "-")))
    print("Estimates use prices_usd_per_seat_hour from swarm.json; they are not provider bills.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
