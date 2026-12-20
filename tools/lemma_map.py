#!/usr/bin/env python3
"""Tier-0 Lemma Map validator and derived-status calculator (skills/lemma-map).

  lemma_map.py init FILE                             # create an empty map TSV with the standard header
  lemma_map.py validate FILE                         # check schema, dependencies, cycles, and timestamps
  lemma_map.py status FILE [--json]                  # weakest-premise derived status, viable routes, common gap
  lemma_map.py check-premises FILE ID [ID ...]       # exit 0 iff every premise is safe for exploration/proving

Columns (tab-separated, header required):
  id  claim  status  depends_on  route  source  changed

Allowed status values (earned, never assumed):
  lean                  Lean kernel proof passing tools/lean_gate.py
  reviewed              cross-family blind review passed
  checked:<range>       exact deterministic script + planted --self-test passed on <range>
  unchecked             stated but not yet checked or reviewed
  failed:<case>         refuted at <smallest case> (kept on map so nobody retries it)
  retired               route or claim retired

Trust ordering for weakest-premise derived status:
  failed < retired < unchecked < checked:<range> < reviewed < lean

Iterative topological traversal handles deep dependency chains (1,200+ nodes) without recursion limits.
Tied limiting premises and narrower finite check ranges are preserved explicitly rather than masked by a
broader downstream `checked:<range>`. Blocked/retired routes are separated from viable routes, and the
common gap is computed as the intersection of unreviewed transitive requirements across all viable routes.
Exit codes: 0 ok, 1 validation/premise error, 2 usage error.
"""
import argparse
import collections
import datetime as dt
import json
import os
import re
import sys

HEADER = ["id", "claim", "status", "depends_on", "route", "source", "changed"]
EXACT_STATUSES = {"lean", "reviewed", "unchecked", "retired"}
PREFIX_STATUSES = ("checked:", "failed:")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
RANGE_BOUND_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_]*)\s*(<=|<)\s*(\d+)$")

RANK = {
    "failed": 0,
    "retired": 1,
    "unchecked": 2,
    "checked": 3,
    "reviewed": 4,
    "lean": 5,
}


def status_kind(status):
    if status in EXACT_STATUSES:
        return status
    for pref in PREFIX_STATUSES:
        if status.startswith(pref) and len(status) > len(pref):
            return pref[:-1]
    return None


def status_rank(status):
    kind = status_kind(status)
    return RANK[kind] if kind is not None else -1


def parse_checked_bound(status):
    """Parse simple `checked:<var><=<int>` or `checked:<var><<int>` into `(var, inclusive_upper)` or None."""
    if not status.startswith("checked:"):
        return None
    m = RANGE_BOUND_RE.fullmatch(status[len("checked:"):].strip())
    if not m:
        return None
    var, op, val = m.group(1), m.group(2), int(m.group(3))
    return var, (val if op == "<=" else val - 1)


def valid_changed_ts(value):
    if not isinstance(value, str) or not value:
        return False
    for fmt in ("%Y-%m-%dT%H:%MZ", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d"):
        try:
            dt.datetime.strptime(value, fmt)
            return True
        except ValueError:
            continue
    return False


def parse_depends(raw):
    """Parse depends_on strictly: `-` means none; otherwise comma-separated non-empty IDs."""
    s = raw.strip()
    if s == "-":
        return [], None
    if not s:
        return [], "empty depends_on (use '-' for none)"
    parts = [p.strip() for p in s.split(",")]
    if any(not p for p in parts):
        return [], "malformed depends_on %r (empty segment)" % raw
    return parts, None


def topological_order(rows, order):
    """Iterative Kahn topological order (premises before dependents). Returns (topo_ids, cycle_nodes)."""
    indeg = {cid: 0 for cid in order}
    dependents = collections.defaultdict(list)
    for cid in order:
        for dep in rows[cid]["_deps"]:
            if dep in rows:
                dependents[dep].append(cid)
                indeg[cid] += 1
    q = collections.deque(cid for cid in order if indeg[cid] == 0)
    topo = []
    while q:
        u = q.popleft()
        topo.append(u)
        for v in dependents[u]:
            indeg[v] -= 1
            if indeg[v] == 0:
                q.append(v)
    cycle_nodes = [cid for cid in order if indeg[cid] > 0]
    return topo, cycle_nodes


def load_rows(path):
    """Parse a lemma-map TSV and return (rows_by_id, ordered_ids, errors)."""
    errors = []
    rows = {}
    order = []
    if not os.path.isfile(path):
        return rows, order, ["file not found: %s" % path]
    with open(path, encoding="utf-8") as fh:
        lines = [line.rstrip("\r\n") for line in fh]
    non_empty = [(idx, line) for idx, line in enumerate(lines, 1) if line.strip()]
    if not non_empty:
        return rows, order, ["%s: empty file (missing header)" % path]
    hdr_line_no, hdr_raw = non_empty[0]
    hdr = hdr_raw.split("\t")
    if hdr != HEADER:
        return rows, order, ["%s:%d: expected header %r, got %r" % (path, hdr_line_no, HEADER, hdr)]
    for line_no, raw in non_empty[1:]:
        parts = raw.split("\t")
        if len(parts) != len(HEADER):
            errors.append("%s:%d: expected %d columns, got %d" % (path, line_no, len(HEADER), len(parts)))
            continue
        row = dict(zip(HEADER, [p.strip() for p in parts]))
        row["_line"] = line_no
        cid = row["id"]
        if not ID_RE.fullmatch(cid):
            errors.append("%s:%d: invalid claim id %r" % (path, line_no, cid))
            continue
        if cid in rows:
            errors.append("%s:%d: duplicate claim id %r (first seen on line %d)" % (path, line_no, cid, rows[cid]["_line"]))
            continue
        if not row["claim"]:
            errors.append("%s:%d: claim %s has empty claim text" % (path, line_no, cid))
        if status_kind(row["status"]) is None:
            errors.append("%s:%d: claim %s has invalid status %r" % (path, line_no, cid, row["status"]))
        if not row["route"]:
            errors.append("%s:%d: claim %s has empty route" % (path, line_no, cid))
        if not row["source"]:
            errors.append("%s:%d: claim %s has empty source" % (path, line_no, cid))
        if not valid_changed_ts(row["changed"]):
            errors.append("%s:%d: claim %s has invalid changed timestamp %r (expected YYYY-MM-DD[THH:MM[:SS]Z])"
                          % (path, line_no, cid, row["changed"]))
        deps, dep_err = parse_depends(row["depends_on"])
        if dep_err:
            errors.append("%s:%d: claim %s: %s" % (path, line_no, cid, dep_err))
        if len(deps) != len(set(deps)):
            errors.append("%s:%d: claim %s lists duplicate dependencies" % (path, line_no, cid))
        if cid in deps:
            errors.append("%s:%d: claim %s depends on itself" % (path, line_no, cid))
        row["_deps"] = deps
        rows[cid] = row
        order.append(cid)

    for cid in order:
        row = rows[cid]
        for dep in row["_deps"]:
            if dep not in rows:
                errors.append("%s:%d: claim %s depends on unknown id %r" % (path, row["_line"], cid, dep))

    _, cycle_nodes = topological_order(rows, order)
    if cycle_nodes:
        errors.append("%s: dependency cycle involving %s" % (path, ", ".join(cycle_nodes[:10])))

    return rows, order, errors


def compute_derived(rows, order):
    """Compute weakest-premise transitive derived status iteratively, preserving tied limiting premises and ranges."""
    topo, _ = topological_order(rows, order)
    ancestors = {}
    for cid in topo:
        anc = set()
        for dep in rows[cid]["_deps"]:
            anc.add(dep)
            anc.update(ancestors[dep])
        ancestors[cid] = anc

    order_idx = {cid: i for i, cid in enumerate(order)}
    results = {}
    for cid in topo:
        row = rows[cid]
        own_status = row["status"]
        own_rank = status_rank(own_status)
        closure = sorted(ancestors[cid] | {cid}, key=lambda x: order_idx[x])
        min_rank = min(status_rank(rows[x]["status"]) for x in closure)
        limiting_all = [x for x in closure if status_rank(rows[x]["status"]) == min_rank]
        limiting_anc = [x for x in limiting_all if x != cid]

        # Compute effective derived status, tightening comparable checked:var<=K ranges across tied limiting premises.
        effective_status = own_status if min_rank == own_rank else rows[limiting_anc[0]]["status"]
        limiting_notes = []
        if min_rank == RANK["checked"]:
            own_bound = parse_checked_bound(own_status)
            bounds_by_var = collections.defaultdict(list)
            for x in limiting_all:
                b = parse_checked_bound(rows[x]["status"])
                if b:
                    bounds_by_var[b[0]].append((b[1], x, rows[x]["status"]))
            if own_bound and own_bound[0] in bounds_by_var:
                narrowest = min(bounds_by_var[own_bound[0]], key=lambda t: t[0])
                if narrowest[0] < own_bound[1]:
                    effective_status = "checked:%s<=%d" % (own_bound[0], narrowest[0])
            for x in limiting_anc:
                limiting_notes.append("%s %s" % (rows[x]["status"], x))
        else:
            for x in limiting_anc:
                limiting_notes.append("%s %s" % (rows[x]["status"], x))

        weakest_id = limiting_anc[0] if limiting_anc else None
        if limiting_notes:
            if min_rank < own_rank:
                summary = "%s (rests on %s)" % (own_status, "; ".join(limiting_notes))
            else:
                summary = "%s (effective %s; bounded by %s)" % (own_status, effective_status, "; ".join(limiting_notes))
        else:
            summary = own_status

        results[cid] = {
            "id": cid,
            "route": row["route"],
            "claim": row["claim"],
            "status": own_status,
            "own_rank": own_rank,
            "derived_status": effective_status,
            "derived_kind": status_kind(effective_status),
            "derived_rank": min_rank,
            "weakest_id": weakest_id,
            "limiting_premises": [{"id": x, "status": rows[x]["status"]} for x in limiting_anc],
            "ancestors": sorted(ancestors[cid], key=lambda x: order_idx[x]),
            "summary": summary,
            "depends_on": list(row["_deps"]),
        }
    return [results[cid] for cid in order]


def summarize(rows, order):
    derived = compute_derived(rows, order)
    by_id = {d["id"]: d for d in derived}
    routes = collections.OrderedDict()
    for d in derived:
        routes.setdefault(d["route"], []).append(d)

    route_stats = {}
    viable_route_unreviewed_sets = []
    active_unreviewed_union = []
    seen_union = set()

    for rname, items in routes.items():
        all_retired = all(it["status"] == "retired" for it in items)
        active_items = [it for it in items if it["status"] != "retired"]
        blocked_items = [it["id"] for it in active_items if it["derived_rank"] <= RANK["retired"]]
        if all_retired:
            state = "retired"
        elif blocked_items:
            state = "blocked"
        else:
            state = "viable"

        # Transitive unreviewed requirements for this route
        route_closure = []
        seen_rc = set()
        for it in active_items:
            for cid in it["ancestors"] + [it["id"]]:
                if cid not in seen_rc:
                    seen_rc.add(cid)
                    route_closure.append(cid)
        unreviewed = [cid for cid in route_closure if by_id[cid]["derived_rank"] < RANK["reviewed"] and by_id[cid]["derived_rank"] > RANK["retired"]]
        if state == "viable":
            viable_route_unreviewed_sets.append(set(unreviewed))
            for cid in unreviewed:
                if cid not in seen_union:
                    seen_union.add(cid)
                    active_unreviewed_union.append(cid)

        route_stats[rname] = {
            "state": state,
            "total": len(items),
            "active": len(active_items),
            "blocked_ids": blocked_items,
            "remaining_below_reviewed": len(unreviewed) if state == "viable" else 0,
            "remaining_ids": unreviewed if state == "viable" else [],
            "retired": state == "retired",
            "has_failed": any(status_kind(it["status"]) == "failed" or it["derived_kind"] == "failed" for it in items),
        }

    if viable_route_unreviewed_sets:
        common = set.intersection(*viable_route_unreviewed_sets)
        gap = [cid for cid in order if cid in common]
    else:
        gap = []

    return {
        "empty": len(order) == 0,
        "claims": derived,
        "by_id": by_id,
        "routes": route_stats,
        "gap": gap,
        "active_unreviewed": active_unreviewed_union,
    }


def cmd_init(path):
    if os.path.exists(path):
        print("lemma_map: %s already exists" % path, file=sys.stderr)
        return 1
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\t".join(HEADER) + "\n")
    print("initialized %s" % path)
    return 0


def cmd_validate(path):
    rows, order, errors = load_rows(path)
    if errors:
        for e in errors:
            print(e, file=sys.stderr)
        print("lemma_map: FAIL (%d error(s))" % len(errors), file=sys.stderr)
        return 1
    print("lemma_map: OK (%d claim(s) in %s)" % (len(order), path))
    return 0


def cmd_status(path, as_json=False):
    rows, order, errors = load_rows(path)
    if errors:
        for e in errors:
            print(e, file=sys.stderr)
        return 1
    info = summarize(rows, order)
    if as_json:
        out = {
            "file": path,
            "empty": info["empty"],
            "claims": info["claims"],
            "routes": info["routes"],
            "gap": info["gap"],
            "active_unreviewed": info["active_unreviewed"],
        }
        print(json.dumps(out, indent=2))
        return 0
    if info["empty"]:
        print("Lemma map: %s (empty — 0 claims recorded; not a progress checkpoint)" % path)
        return 0
    print("Lemma map: %s (%d claim(s))" % (path, len(order)))
    for d in info["claims"]:
        deps = ",".join(d["depends_on"]) or "-"
        print("  %-8s [%-14s] deps=%-12s %s" % (d["id"], d["route"], deps, d["summary"]))
    print("Routes:")
    for rname, st in info["routes"].items():
        if st["state"] == "viable":
            print("  %-18s (viable): %d remaining below reviewed%s"
                  % (rname, st["remaining_below_reviewed"],
                     (" [%s]" % ", ".join(st["remaining_ids"])) if st["remaining_ids"] else ""))
        elif st["state"] == "blocked":
            print("  %-18s (blocked by failed/retired premise): %s" % (rname, ", ".join(st["blocked_ids"])))
        else:
            print("  %-18s (retired)" % rname)
    print("Common gap (required by every viable route): %s" % (", ".join(info["gap"]) if info["gap"] else "none"))
    if info["active_unreviewed"] != info["gap"]:
        print("All viable unreviewed claims: %s" % (", ".join(info["active_unreviewed"]) or "none"))
    return 0


def cmd_check_premises(path, ids, require_reviewed=False):
    rows, order, errors = load_rows(path)
    if errors:
        for e in errors:
            print(e, file=sys.stderr)
        return 1
    info = summarize(rows, order)
    min_required = RANK["reviewed"] if require_reviewed else RANK["checked"]
    bad = []
    notes = []
    for cid in ids:
        d = info["by_id"].get(cid)
        if d is None:
            bad.append("%s: unknown claim id" % cid)
        elif d["derived_rank"] < min_required:
            bad.append("%s: unsafe premise (%s)" % (cid, d["summary"]))
        elif d["derived_rank"] == RANK["checked"]:
            notes.append("%s: finite-exploration only (%s)" % (cid, d["summary"]))
    if bad:
        for msg in bad:
            print("REFUSE: %s" % msg, file=sys.stderr)
        return 1
    if notes:
        print("OK (finite-exploration premises; not unrestricted proofs): %s" % "; ".join(notes))
    else:
        print("OK: unrestricted premises approved (%s)" % ", ".join(ids))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    i = sp.add_parser("init"); i.add_argument("file")
    v = sp.add_parser("validate"); v.add_argument("file")
    s = sp.add_parser("status"); s.add_argument("file"); s.add_argument("--json", action="store_true")
    c = sp.add_parser("check-premises"); c.add_argument("file"); c.add_argument("ids", nargs="+")
    c.add_argument("--require-reviewed", action="store_true",
                   help="require every premise (and its dependencies) to be at least reviewed/lean")
    a = ap.parse_args(argv)
    if a.cmd == "init":
        return cmd_init(a.file)
    if a.cmd == "validate":
        return cmd_validate(a.file)
    if a.cmd == "status":
        return cmd_status(a.file, as_json=a.json)
    return cmd_check_premises(a.file, a.ids, require_reviewed=a.require_reviewed)


if __name__ == "__main__":
    sys.exit(main())
