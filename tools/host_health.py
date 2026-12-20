#!/usr/bin/env python3
"""Host-health and OOM-classification helper for dedicated Linux compute hosts.

  host_health.py check [--min-avail-gib 12] [--max-load 17] [--immediate-psi 5.0] [--json]
  host_health.py monitor [--interval 10] [--duration 0] [--heavy] [...]
  host_health.py classify-oom [--bounded] [--unit-cgroup /path] [--before N --now N] [JOURNAL_JSONL]

Two problems this solves on shared compute hosts:
1. Confined cgroup OOM vs machine-wide OOM: a bounded job hitting its own cgroup MemoryMax emits a kernel
   `oom-kill:constraint=CONSTRAINT_MEMCG,...` record paired with `Memory cgroup out of memory: Killed process PID`.
   That kills only that job and should NOT halt the whole compute host. A machine-wide OOM, kernel panic,
   missing/ambiguous attribution, or OOM during uncapped work MUST halt new launches.
2. Sustained pressure (PSI) and sliding-window swap thresholds: a capped 1-CPU compile job routinely shows
   tiny nonzero PSI (for example 0.03% to 0.2%) with tens of GiB free. Halting on PSI > 0 causes false-positive
   stops. Instead, stop immediately at high PSI (default >= 5%), or after sustained pressure above a small
   threshold (default > 1% for 6 consecutive 10 s intervals), and halt on swap growth on either 6 consecutive
   rising intervals (counting the first rise) or >= 64 MiB growth across any 60 s sliding window (heavy
   workloads may opt into immediate swap stop via `--heavy`).

Use `monitor` for persistent stateful 10-second tracking (one-shot `check` validates immediate floors only).
Exit codes: 0 healthy / confined-only, 1 host stop triggered, 2 usage or unreadable telemetry.
"""
import argparse
import collections
import json
import os
from pathlib import Path
import re
import sys
import time

GIB = 1 << 30
MIB = 1 << 20


class HostStop(RuntimeError):
    """Raised when host telemetry crosses a hard stop threshold."""


def _default_page_size():
    try:
        return int(os.sysconf("SC_PAGE_SIZE"))
    except (AttributeError, OSError, ValueError):
        return 4096


def parse_oom_attribution(msg):
    """Parse a Linux kernel `oom-kill:` line.

    Returns (pid, cgroup) if and only if the event is unambiguously confined to a memory cgroup
    (`constraint=CONSTRAINT_MEMCG`). Raises HostStop on machine-wide OOM or malformed/ambiguous lines.
    """
    def field(name):
        values = re.findall(r"(?:^|[:,\s])" + name + r"=([^,\s]+)", msg)
        if len(values) != 1:
            raise HostStop("ambiguous or missing OOM " + name)
        return values[0]

    if field("constraint") != "CONSTRAINT_MEMCG":
        raise HostStop("machine-wide OOM")
    group, pid = field("oom_memcg"), field("pid")
    if not re.fullmatch(r"/[^/]+(?:/[^/]+)*", group) or not re.fullmatch(r"[1-9]\d*", pid):
        raise HostStop("invalid OOM identity")
    if any(part in (".", "..") for part in group.split("/")):
        raise HostStop("malformed OOM group")
    if "task_memcg=" in msg:
        task = field("task_memcg")
        if task != group and not task.startswith(group + "/"):
            raise HostStop("mismatched task cgroup")
    return pid, group


def reconcile_oom(entries, before_count, now_count, bounded=True, unit_cgroup=None, pending=None):
    """Reconcile kernel journal entries against vmstat oom_kill deltas.

    Each entry must be a dict with `MESSAGE` and optional `__CURSOR`. Returns `(events, waiting)` where
    `events` is a list of `(cursor_or_index, cgroup)` for confirmed confined cgroup OOM kills.
    Raises HostStop on kernel panic, machine-wide/unmatched OOM, OOM during uncapped work,
    counter mismatch, or if `unit_cgroup` itself was OOM-killed (`killed:memory`).
    """
    if not isinstance(entries, list):
        raise ValueError("entries must be a list of journal objects")
    if now_count < before_count:
        raise HostStop("invalid OOM counter baseline")
    waiting = dict(pending or {})
    events = []
    matched = set()
    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise ValueError("journal entry %d must be a JSON object" % idx)
        msg = entry.get("MESSAGE")
        key = entry.get("__CURSOR") or ("entry:%d" % idx)
        if not isinstance(msg, str):
            raise HostStop("incomplete kernel telemetry")
        if "kernel panic" in msg.lower():
            raise HostStop("kernel panic")
        if "oom-kill:" in msg:
            pid, group = parse_oom_attribution(msg)
            if pid in waiting or pid in matched:
                raise HostStop("ambiguous OOM PID")
            waiting[pid] = (key, group)
        elif re.search(r"\bout of memory:\s+killed process\b", msg, re.I):
            victim = re.fullmatch(r"Memory cgroup out of memory:\s+Killed process ([1-9]\d*)(?:\s.*)?", msg)
            if not victim or victim[1] not in waiting or msg.lower().count("killed process") != 1:
                raise HostStop("global or unmatched OOM victim")
            if "oom_memcg=" in msg and re.findall(r"\boom_memcg=([^,\s]+)", msg) != [waiting[victim[1]][1]]:
                raise HostStop("mismatched victim cgroup")
            matched.add(victim[1])
            events.append(waiting.pop(victim[1]))
    if not bounded and (events or waiting or now_count > before_count):
        raise HostStop("OOM during uncapped work")
    if now_count - before_count != len(events):
        raise HostStop("incomplete kernel OOM evidence")
    if pending and (set(pending) & set(waiting)):
        raise HostStop("stale OOM attribution")
    if unit_cgroup and any(group == unit_cgroup for _, group in events):
        raise HostStop("killed:memory")
    return events, waiting


class HealthPolicy:
    """Configurable thresholds for Linux compute-host health monitoring."""

    def __init__(self, min_avail_bytes=12 * GIB, max_load=17.0, immediate_psi=5.0,
                 sustained_psi=1.0, sustained_psi_intervals=6,
                 max_swap_growth_bytes=64 * MIB, sustained_swap_intervals=6,
                 swap_window_seconds=60.0, max_sample_gap_seconds=None,
                 heavy_stop_on_any_swap=False, page_size=None):
        self.min_avail_bytes = int(min_avail_bytes)
        self.max_load = float(max_load)
        self.immediate_psi = float(immediate_psi)
        self.sustained_psi = float(sustained_psi)
        self.sustained_psi_intervals = int(sustained_psi_intervals)
        self.max_swap_growth_bytes = int(max_swap_growth_bytes)
        self.sustained_swap_intervals = int(sustained_swap_intervals)
        self.swap_window_seconds = float(swap_window_seconds)
        self.max_sample_gap_seconds = float(max_sample_gap_seconds) if max_sample_gap_seconds is not None else None
        self.heavy_stop_on_any_swap = bool(heavy_stop_on_any_swap)
        self.page_size = int(page_size) if page_size is not None else _default_page_size()


class HostHealthMonitor:
    """Stateful monitor evaluating periodic host samples under a HealthPolicy."""

    def __init__(self, baseline, policy=None, baseline_time=0.0):
        self.policy = policy or HealthPolicy()
        self._check_immediate(baseline)
        self.last = baseline
        self.last_time = float(baseline_time)
        self.psi_streak = 0
        self.swap_streak = 0
        # Timestamped sliding window of (time_s, pswpout_pages, swap_used_bytes)
        self.swap_window = collections.deque([(self.last_time, baseline["out"], baseline["used"])])

    def _check_immediate(self, s):
        if not isinstance(s, dict):
            raise HostStop("invalid telemetry sample")
        p = self.policy
        for k in ("out", "used", "count", "available"):
            if type(s.get(k)) is not int or s[k] < 0:
                raise HostStop("invalid host counter %s" % k)
        for k in ("some", "full", "load"):
            if not isinstance(s.get(k), (int, float)) or isinstance(s.get(k), bool):
                raise HostStop("invalid host metric %s" % k)
        if not s.get("boot") or not isinstance(s.get("boot"), str):
            raise HostStop("missing boot id")
        if s["available"] < p.min_avail_bytes:
            raise HostStop("available memory %.2f GiB below %.2f GiB floor"
                           % (s["available"] / GIB, p.min_avail_bytes / GIB))
        if not (0 <= s["load"] <= p.max_load):
            raise HostStop("load %.2f exceeds %.2f" % (s["load"], p.max_load))
        if s["some"] >= p.immediate_psi or s["full"] >= p.immediate_psi:
            raise HostStop("memory PSI %.2f%%/%.2f%% reached immediate stop %.2f%%"
                           % (s["some"], s["full"], p.immediate_psi))

    def check(self, now_s, s):
        """Evaluate one sample taken at monotonic/epoch time `now_s`.

        Returns a dict summarizing current watch state (`psi_streak`, `swap_watching`, `swap_streak`, `swap_window_growth`).
        Raises HostStop if any immediate or sustained limit is breached.
        """
        now_s = float(now_s)
        p = self.policy
        self._check_immediate(s)
        if now_s < self.last_time:
            raise HostStop("non-monotonic sample timestamp")
        if p.max_sample_gap_seconds is not None and (now_s - self.last_time) > p.max_sample_gap_seconds:
            raise HostStop("missed health sample interval (gap %.1fs > %.1fs)"
                           % (now_s - self.last_time, p.max_sample_gap_seconds))
        if s["boot"] != self.last["boot"] or s["out"] < self.last["out"] or s["count"] < self.last["count"]:
            raise HostStop("lost host baseline")

        # Sustained PSI check (avoids false stops on tiny nonzero pressure like 0.03% during capped 1-CPU jobs)
        if s["some"] > p.sustained_psi or s["full"] > p.sustained_psi:
            self.psi_streak += 1
            if self.psi_streak >= p.sustained_psi_intervals:
                raise HostStop("sustained memory PSI above %.2f%% for %d intervals"
                               % (p.sustained_psi, self.psi_streak))
        else:
            self.psi_streak = 0

        # Consecutive rising swap interval count (counts the first rising interval as 1)
        rising = s["out"] > self.last["out"] or s["used"] > self.last["used"]
        if rising:
            if p.heavy_stop_on_any_swap:
                raise HostStop("swap growth during heavy workload")
            self.swap_streak += 1
            if self.swap_streak >= p.sustained_swap_intervals:
                raise HostStop("sustained swap growth for %d consecutive intervals" % self.swap_streak)
        else:
            self.swap_streak = 0

        # Timestamped sliding window for rolling swap volume growth (default 60 s)
        self.swap_window.append((now_s, s["out"], s["used"]))
        cutoff = now_s - p.swap_window_seconds
        while len(self.swap_window) > 1 and self.swap_window[0][0] < cutoff:
            self.swap_window.popleft()
        min_out = min(pt[1] for pt in self.swap_window)
        min_used = min(pt[2] for pt in self.swap_window)
        growth_bytes = max((s["out"] - min_out) * p.page_size, s["used"] - min_used)
        if growth_bytes >= p.max_swap_growth_bytes:
            raise HostStop("swap growth %d MiB in %.0fs window reached %d MiB cap"
                           % (growth_bytes // MIB, p.swap_window_seconds, p.max_swap_growth_bytes // MIB))

        self.last = s
        self.last_time = now_s
        return {
            "psi_streak": self.psi_streak,
            "swap_watching": growth_bytes > 0 or self.swap_streak > 0,
            "swap_streak": self.swap_streak,
            "swap_window_growth": growth_bytes,
        }


def _proc_fields(path):
    return {k.rstrip(":"): int(v) for k, v, *_ in
            (line.split() for line in Path(path).read_text().splitlines() if line.strip())}


def sample_linux_host():
    """Read current Linux memory, PSI, swap, load, oom_kill and boot_id telemetry."""
    if sys.platform != "linux":
        raise RuntimeError("Linux /proc telemetry is only available on Linux hosts")
    mem = _proc_fields("/proc/meminfo")
    vm = _proc_fields("/proc/vmstat")
    pressure = {}
    for line in Path("/proc/pressure/memory").read_text().splitlines():
        name, *values = line.split()
        pressure[name] = float(dict(x.split("=") for x in values)["avg10"])
    return {
        "some": pressure["some"],
        "full": pressure["full"],
        "load": os.getloadavg()[0],
        "available": mem["MemAvailable"] * 1024,
        "out": vm["pswpout"],
        "used": (mem["SwapTotal"] - mem["SwapFree"]) * 1024,
        "count": vm["oom_kill"],
        "boot": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    c = sp.add_parser("check", help="one-shot Linux host immediate-floor check")
    c.add_argument("--min-avail-gib", type=float, default=12.0)
    c.add_argument("--max-load", type=float, default=17.0)
    c.add_argument("--immediate-psi", type=float, default=5.0)
    c.add_argument("--json", action="store_true")

    m = sp.add_parser("monitor", help="persistent 10-second stateful Linux host health monitor")
    m.add_argument("--interval", type=float, default=10.0)
    m.add_argument("--duration", type=float, default=0.0, help="seconds to monitor (0 = run until stopped or HostStop)")
    m.add_argument("--min-avail-gib", type=float, default=12.0)
    m.add_argument("--max-load", type=float, default=17.0)
    m.add_argument("--immediate-psi", type=float, default=5.0)
    m.add_argument("--sustained-psi", type=float, default=1.0)
    m.add_argument("--heavy", action="store_true", help="halt immediately on any swap growth")

    o = sp.add_parser("classify-oom", help="classify kernel journal JSONL OOM records")
    o.add_argument("file", nargs="?", help="JSONL file (default: stdin)")
    o.add_argument("--bounded", action="store_true", help="treat workload as cgroup-bounded")
    o.add_argument("--unit-cgroup", help="cgroup path of the current job (triggers killed:memory if matched)")
    o.add_argument("--before", type=int, default=0, help="vmstat oom_kill count before window")
    o.add_argument("--now", type=int, default=0, help="vmstat oom_kill count after window")

    a = ap.parse_args(argv)
    if a.cmd == "check":
        try:
            s = sample_linux_host()
        except (OSError, RuntimeError, KeyError, ValueError) as exc:
            print("host_health: unavailable: %s" % exc, file=sys.stderr)
            return 2
        policy = HealthPolicy(min_avail_bytes=int(a.min_avail_gib * GIB),
                              max_load=a.max_load, immediate_psi=a.immediate_psi)
        try:
            HostHealthMonitor(s, policy)
        except HostStop as exc:
            if a.json:
                print(json.dumps({"ok": False, "stop": str(exc), "sample": s}))
            else:
                print("STOP: %s" % exc)
            return 1
        if a.json:
            print(json.dumps({"ok": True, "sample": s}))
        else:
            print("OK: avail=%.2fGiB load=%.2f psi=%.2f%%/%.2f%% swap=%.1fMiB oom_kill=%d"
                  % (s["available"] / GIB, s["load"], s["some"], s["full"], s["used"] / MIB, s["count"]))
        return 0

    if a.cmd == "monitor":
        if a.interval <= 0:
            ap.error("--interval must be positive")
        try:
            t0 = time.monotonic()
            base = sample_linux_host()
            policy = HealthPolicy(
                min_avail_bytes=int(a.min_avail_gib * GIB),
                max_load=a.max_load,
                immediate_psi=a.immediate_psi,
                sustained_psi=a.sustained_psi,
                max_sample_gap_seconds=max(25.0, 2.5 * a.interval),
                heavy_stop_on_any_swap=a.heavy,
            )
            mon = HostHealthMonitor(base, policy, baseline_time=t0)
            while True:
                if a.duration > 0 and (time.monotonic() - t0) >= a.duration:
                    print("OK: monitored cleanly for %.0fs" % (time.monotonic() - t0))
                    return 0
                time.sleep(a.interval)
                mon.check(time.monotonic(), sample_linux_host())
        except (OSError, RuntimeError, KeyError, ValueError) as exc:
            if isinstance(exc, HostStop):
                print("STOP: %s" % exc)
                return 1
            print("host_health: unavailable: %s" % exc, file=sys.stderr)
            return 2

    try:
        raw = Path(a.file).read_text(encoding="utf-8") if a.file else sys.stdin.read()
        entries = [json.loads(line) for line in raw.splitlines() if line.strip()]
        if any(not isinstance(e, dict) for e in entries):
            raise ValueError("each JSONL line must be a JSON object")
    except (OSError, ValueError) as exc:
        print("host_health: cannot read journal entries: %s" % exc, file=sys.stderr)
        return 2
    try:
        events, waiting = reconcile_oom(entries, a.before, a.now, bounded=a.bounded, unit_cgroup=a.unit_cgroup)
        if waiting:
            raise HostStop("unresolved OOM attribution")
    except ValueError as exc:
        print("host_health: invalid journal input: %s" % exc, file=sys.stderr)
        return 2
    except HostStop as exc:
        print("STOP: %s" % exc)
        return 1
    print("OK: %d confined cgroup OOM event(s)" % len(events))
    return 0


if __name__ == "__main__":
    sys.exit(main())
