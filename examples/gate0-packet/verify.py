#!/usr/bin/env python3
"""Minimal example verifier for the Gate-0 proof-packet layout (`examples/gate0-packet/`)."""
import math
import sys

SCALE = 1000000
LIMIT = 100000
MARGIN = 125000


def need(ok, msg):
    if not ok:
        print("VIOLATION: " + msg, file=sys.stderr)
        raise SystemExit(10)


def verify_margin(limit):
    need(MARGIN > limit, "margin %d did not exceed limit %d" % (MARGIN, limit))
    print("margin=%.6f > limit=%.6f" % (MARGIN / SCALE, limit / SCALE))
    return MARGIN


def verify_fuzz_probes(margin=MARGIN, limit=LIMIT):
    # Probe 1: asymptotic regime N in [100, 10000] with fixed small moduli q in {3, 5, 7}
    for n in (100, 500, 2000, 10000):
        for q in (3, 5, 7):
            err_scaled = (SCALE + n * q - 1) // (n * q)
            need(margin - err_scaled > limit, "asymptotic margin eroded at n=%d q=%d" % (n, q))
    print("fuzz large-asymptotic-regime: pass (N in [100, 10000], fixed moduli)")

    # Probe 2: non-integer floor/ceiling edges k + 0.5 and k + 0.99 preserve strict margin above limit
    for k in (1, 10, 50, 100):
        for frac in (0.5, 0.99):
            x = k + frac
            frac_loss = int(math.ceil((x - math.floor(x)) * 10000))
            ceil_loss = (math.ceil(x) - k) * 10000
            need(margin - frac_loss > limit, "fractional-edge margin eroded at x=%.2f" % x)
            need(margin - ceil_loss > limit, "ceiling-partition margin eroded at x=%.2f" % x)
    print("fuzz non-integer-boundary: pass (k + 0.5 and k + 0.99 floor edges)")


def run_self_test():
    try:
        verify_margin(200000)
    except SystemExit as exc:
        if exc.code != 10:
            raise SystemExit("expected dedicated violation exit code 10, got %r" % (exc.code,))
    else:
        raise SystemExit("planted violation did not fail")
    verify_margin(LIMIT)
    verify_fuzz_probes()
    print("CONTROL_OK")


def main():
    if "--self-test" in sys.argv:
        run_self_test()
    else:
        verify_margin(LIMIT)
        verify_fuzz_probes()


if __name__ == "__main__":
    main()
