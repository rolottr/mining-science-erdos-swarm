---
name: check-first
description: 'Test a claimed lemma, inequality, reduction, construction, or transfer step on small cases with an exact deterministic script and a planted failing self-test before anyone builds on it. Use for every new mathematical claim in the same round that produced it; unchecked claims are never foundations.'
---

# Check first

> **Where the tools are.** Commands below are written from the root of a clone of this toolkit (`tools/...`).
> From another repository, use the clone's path: `python3 "$SWARM_TOOLS/NAME.py" ...`, with `SWARM_TOOLS` set
> to the clone's `tools` folder (`scripts/install_skills.sh` prints the line).

**Recommended tier and role:** the author writes the check in the same round as the claim; the run is tier 0 (`tools/jobs.py` on the compute host); a tier-2 `checker` writes the check when the author cannot.

A prose argument can look plausible for hours before a reviewer catches an error. A small deterministic script that tests the claim on small cases finds most false lemmas in minutes and costs no model time while it runs.

## When

- Every new lemma, inequality, reduction, or construction a proving seat claims, before any later brief relies on it.
- Every transfer step that lifts a finite statement to an asymptotic or general statement: check the finite statement itself and the first several instances of the transfer.
- Before a blind review is requested: reviewers receive the check script and its output alongside the claim.

## Steps

1. **State the claim so a program can test it.** Write the full quantifier order explicitly (e.g., `∀n ≤ 9, ...` vs `∃x, ...`), name all parameters, fix the exact domain tested, and state what a positive run and a negative run each settle (for example, holding for `m ≤ 14` is finite evidence only, whereas a verified witness for a universal claim refutes it). If no finite instance exists, state why in one line and test the nearest finite consequence.
2. **Write the check** (following `skills/counterexample-hunt` hygiene):
   - exact integer or rational arithmetic, never floating point for pass/fail decisions;
   - **differential float-vs-interval cross-checking:** alongside exact integer-scaled bounds, print human-readable floating-point values and margins so scaling-factor errors jump out immediately;
   - explicit failure checks (`if not ok: raise SystemExit(...)`), never bare `assert` (which `python -O` removes) and never literal-only checks;
   - **single-source-of-truth constants:** emit manuscript numeric constants from the verifier (`constants.json`) and bind them into prose via `tools/packet_gate.py sync-constants` and `check-constants` (marker and manifest format in `tools/README.md`) instead of hand-transcribing numbers;
   - **self-certifying deterministic certificates:** for computational bridges, emit deterministic witness-backed proof objects (for example deterministic primality certificates such as Proth/Pocklington witnesses rather than probabilistic tests, or checkable DRAT/exact-rational certificates) paired with independent-language checkpoint replays (e.g. a pure-Python verifier checking sampled and boundary witnesses) and segment SHA-256 replay proofs so external referees can spot-check any slice in seconds;
   - deterministic, machine-readable output (canonical witness bytes and per-condition check status) so another implementation can compare with `tools/crosscheck.py`.
3. **Stress-fuzz uniform, non-integer, and functional inequalities.** Extend small-case checks beyond tiny integers:
   - **asymptotic / fixed-modulus probes:** evaluate every claimed uniform inequality across several orders of magnitude of the asymptotic parameter (for example `N` or a height parameter) while holding resonant moduli fixed;
   - **non-integer floor/ceiling edges and parameter corners:** test fractional boundaries (such as `k + 0.5` and `k + 0.99`) and domain corners where floor/ceiling partitions can drop a singleton term;
   - **1D functional / integral probes:** test stated analytic or integral inequalities on simple step functions and extreme support lengths to catch missing constant factors.
   Record passing probes under `fuzz_checks` in `gate0_receipt.json` when a packet claims uniform or asymptotic inequalities.
4. **Plant a direction-aware failure (`--self-test`).** Add a `--self-test` mode that mutates inputs to the **real verification functions called from `main()`** (never a local mock validator) and tests BOTH:
   - a **planted violation** tailored to the claim's direction (for a universal upper bound `∀x, f(x) ≤ B`, tightening `B` downward or injecting a known violating object causes a failure, whereas relaxing `B` upward does not; for an existential/feasibility check, choose a known failing instance or tighten the target so it must fail) — the checker MUST exit with a dedicated non-zero violation code (for example `10`, distinct from generic crash/import/usage codes `1` or `2`) AND emit a structured `VIOLATION:` record naming the planted case;
   - a **positive control** restoring the original condition on the same reference object — it MUST exit `0` and print `CONTROL_OK`.
   Inspect the structured output and exact child exit code; never accept a generic `exit 1` from a broken script or missing file as a passed `--self-test`. A check that cannot fail on a planted violation and pass on the restored control is not a check.
5. **Execute locally for lightweight checks (`<= 10 s`, 1 core, `<= 2 GB` RAM; memory cap is advisory on macOS), and use bounded compute for heavy jobs:**
   - **Authors MUST execute their own lightweight deterministic verifier locally** via `python3 tools/packet_gate.py run --script <verifier.py> --out gate0_receipt.json --timeout 10 --mem 2G` (never write arithmetic or outward-interval verifiers blind; memory cap is advisory on macOS) and pass Gate 0 (`python3 tools/packet_gate.py check --packet-dir <dir>`) before freezing a packet for blind review.
   - **Jobs exceeding 10 s or 2 GB RAM** go on the dedicated compute host as bounded jobs, never inside a model polling loop:

   ```sh
   python3 tools/jobs.py submit check-L1 --cpus 0 --mem 2G --wall 600 -- \
     python3 research/checks/<problem>_<claim>.py --self-test
   python3 tools/jobs.py wait check-L1 --timeout 900
   ```

   After `--self-test` confirms the structured `VIOLATION:` + `CONTROL_OK` pass (not a broken-script crash), run the real range with `--cpus`, `--mem`, and `--wall`. Record whether the run ended as **verified witness**, **exhausted stated domain**, or **inconclusive/timeout** (only an exhausted stated domain justifies a finite-range `checked:<range>` label).
6. **Record the outcome** in the attempt log (`tools/attempts.py add`) and on the problem's lemma map (`skills/lemma-map`): `checked:<range>` (holds on the whole range), `failed:<smallest case>`, or `unchecked` (with a one-line reason if no finite instance exists).

## What the outcomes mean

| Outcome | Meaning | Next |
|---|---|---|
| `failed:<case>` | the claim is false as stated | drop or repair it; record the counterexample on the map; nothing may depend on it |
| `checked:<range>` | finite evidence over the exhausted domain, not proof | usable for bounded exploratory work only (labeled finite-exploration on the lemma map); ALWAYS still requires independent `blind-review` (and `lean-gate` for Lean claims) before it counts as proved |
| `unchecked` | no finite check passed | never a foundation for another seat's brief until checked for exploration or blind-reviewed for proof |

A finite check never upgrades a claim to "proved" and never substitutes for independent blind review (`skills/blind-review`). Small-`n` patterns can break at a late crossover. It stops false claims early and gives reviewers concrete data to attack.

## Output

`research/checks/<problem>_<claim>.py` (the script with `--self-test`), its bounded-job log, the attempt-log row, and the updated status on `research/maps/<problem>_map.tsv`. The coordinator refuses any brief that depends on a claim marked `unchecked` or `failed`.

## With Orca / without Orca

The same in both. Run the bounded check via `tools/jobs.py` on the compute host before marking the turn complete.
