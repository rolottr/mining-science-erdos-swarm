---
name: counterexample-hunt
description: 'Search for counterexamples or finite certificates with programs on CPUs, next to the proving seats. Covers writing the search, running it as a background job, and recording what was searched so an empty result means something.'
---

# Counterexample hunt

> **Where the tools are.** Commands below are written from the root of a clone of this toolkit (`tools/...`).
> From another repository, use the clone's path: `python3 "$SWARM_TOOLS/NAME.py" ...`, with `SWARM_TOOLS` set
> to the clone's `tools` folder (`scripts/install_skills.sh` prints the line).

**Recommended tier and role:** tier 2 `checker` writes and reviews the search code; the search itself runs at tier 0 (`tools/jobs.py`), never in a model seat.

## Steps

1. **State the exact quantifier order, domain, and outcome scope.** Write the full quantifier order (e.g., `∀G` vs `∀n ∃G`), the exact domain ("all simple graphs on n ≤ 11 vertices with property P, up to isomorphism"), the generator, random seeds if any, every pruning rule with its soundness justification, and what positive vs negative outcomes each settle. Lifting a finite slice or claiming optimality requires a separate mathematical argument.
2. **Write and calibrate the program** (one seat) with:
   - exact integer or rational arithmetic, never floating point for decisions;
   - explicit checks (`if not ok: raise SystemExit(...)`), not `assert`, which `python -O` removes;
   - a mandatory direction-aware calibration gate (`--self-test` mode): reproduce exact known small values on a frozen reference suite (cross-checked on canonical witness bytes against an independent reference) AND test a named planted violation tailored to the claim's direction (for `∀x, f(x) ≤ B`, tighten `B` downward or inject a violating object — relaxing `B` upward does not fail a passing object; exit with a dedicated non-zero violation code such as `10` and print a structured `VIOLATION:` record, never conflating a generic crash `exit 1` with calibration) AND pass a restored positive control (`exit 0`, `CONTROL_OK`);
   - canonical machine-readable output (canonical witness bytes and per-condition check status, sorted or JSON) so another implementation can compare with `tools/crosscheck.py`.
3. **Review the program before scale-up** (another seat, another family if possible): inspect the frozen spec, generator, pruning rules against their justification, and calibration output before launching the full run, not after.
4. **Run it as a bounded job**, never in a model session and never uncapped on a shared host:

   ```sh
   python3 tools/jobs.py submit hunt-11 --cpus 0-5 --mem 8G --wall 36000 -- python3 search.py --n 11
   python3 tools/jobs.py wait hunt-11 --timeout 36600      # one blocking call
   ```

   Estimate the size first: count the objects at n − 1 and n − 2 and extrapolate. Before launching multi-hour
   compute for a bounded numerical gap `[A, B]` or large search, spend ~10 minutes minimizing the algebraic
   covering modulus / residue-class count and running a 1-minute calibrated benchmark (and build any Lean
   structural reduction in parallel while the certificate runs). If the next order still needs more than a day
   of the machine, stop and look for a reduction instead (see `skills/new-pathways`).
5. **Classify the outcome honestly** into exactly one of three states:
   - **Verified witness:** a hit re-verified on canonical witness bytes by a second, simpler, independent program checking every quantifier condition directly before anyone believes it.
   - **Exhausted stated domain:** the entire stated finite domain completed without timeout AND the exhaustion/infeasibility claim is backed by an independently replayed certificate (independent exhaustive enumeration, DRAT/LRAT, or exact rational dual certificate — a solver status or heuristic search alone is not an exhaustion proof). Only this state justifies an exclusion bound; record program, commit, duration, pruning rules, and certificate replay.
   - **Inconclusive / timeout:** heuristic search, partial coverage, or wall-time expiry. Never report an inconclusive "no hit" as an exclusion bound.
6. **Self-certifying certificates, two independent programs, and honest `crosscheck.py` scope** for anything published as computer-assisted:
   - Prefer **deterministic, witness-backed certificates** (for example deterministic primality proofs such as Proth/Pocklington witnesses rather than probabilistic tests, or checkable DRAT/exact-rational proof objects) over black-box scans, paired with **independent-language checkpoint replays** (such as a short pure-Python verifier checking sampled and boundary witnesses) and **segment SHA-256 replay proofs** so external referees can spot-check any slice in seconds.
   - Write a second independent program (ideally another model family), compare canonical witness bytes and per-condition outputs with `tools/crosscheck.py` on every case both cover, and remember that `crosscheck.py` compares output bytes only — it does not prove independence or domain coverage. Write down every shared dependency (generator, reduction, tables, solver) as the trusted base.

## Output

`research/searches/<problem>_<what>.md` with the exact quantifier statement and domain searched, frozen spec and pruning review, calibration report, program and commit, command lines, run times, canonical output hashes, outcome class (`verified witness` / `exhausted stated domain` / `inconclusive`), certificate replay (for bounds), and the shared trusted base. Add an attempt-log row.

## With Orca / without Orca

Same commands. With Orca, a worker can end its turn after `jobs.py watch NAME --then '<orca message command>'`
so the coordinator is notified when the job ends. Without Orca, use `--then` with any notifier (mail, a chat
webhook, a file the coordinator reads).
