# New pathways discovery session

**Recommended tier and role:** tier 3 `prover` (from a distinct model family) for Track B structural synthesis;
tier 2 `checker` for Track A calibrated searchers and `check-first` falsifiers; tier 0 (`tools/jobs.py`) for runs.

You are running a disciplined discovery session (`skills/new-pathways`). Do **not** rephrase a dead method or
write an unchecked speculative essay. Every proposed pathway must bypass a named graveyard obstruction and carry
an immediate small-case falsifier.

## Target, quantifier scope, and pre-spend freeze

- **Closing line:** `<Sentence 1: exact open statement, full quantifier order, and upstream declaration. Sentence 2: what positive and negative outcomes each settle, and what remains open.>`
- **Logical shape:** `<single-finite-witness / bounded-parameter-slice / asymptotic-structural>`
- **Reference route & open dependencies:** `<research/maps/N_map.tsv snapshot>`
- **Prior work (dated):** `<research/prior_work/N.md>` (`open` / `partial` — do not duplicate existing results).
- **Bounded discovery budget (expiry takes precedence):** `<seat-hours / wall-time / cycle cap>`.

## 5-Line Banned-Graveyard Card (index into `research/pathways/<problem>_ledger.tsv`)

1. **Bare mathematical statement:** `<exact quantifier order, parameters, and what positive/negative outcomes close>`
2. **Published frontier / record:** `<exact verified range, bound, or extremal family>`
3. **Banned method #1 (`M1`) & failure witness:** `<method and smallest counterexample / barrier>`
4. **Banned method #2 (`M2`) & failure witness:** `<second dead route and exact failure witness>`
5. **Banned method #3 (`M3`) / structural trap & ledger pointer:** `<reformulation loop, late crossover, or analytic barrier; full ledger at research/pathways/<problem>_ledger.tsv>`

## Track assignment

- **Track A (Calibrated Witness-First):** build an exact compiled/SAT/MILP/SMT searcher. Before any scale-up:
  (1) freeze spec, reference suite, generator, seeds, and pruning rules for independent review; (2) reproduce
  known small values cross-checked on canonical witness bytes (`tools/crosscheck.py`); (3) pass a
  direction-aware planted violation (`--self-test` exits with a dedicated violation code + structured
  `VIOLATION:` record) AND a restored positive control (`exit 0`, `CONTROL_OK`). Run bounded via
  `tools/jobs.py submit NAME --cpus ... --mem ... --wall ... -- <cmd>`. Classify every completed run as
  `verified witness`, `exhausted stated domain` (requires independently replayed exhaustion/infeasibility
  certificate), or `inconclusive / timeout`.
- **Track B (Obstruction-Breaking Synthesis):** check the full retirement ledger for duplicates, then propose
  2 to 4 genuinely distinct candidate pathways. For each, supply ALL five required fields:
  1. **Obstruction bypassed:** canonical mechanism ID(s) from the ledger it breaks and why.
  2. **Non-circular bridge & anti-restatement argument:** explicit logical path to the target statement plus
     why the new open premise is NOT merely equivalent to the target (strictly smaller domain or genuinely
     independent proof strategy).
  3. **Immediate small-case falsifier:** concrete `skills/check-first` script spec (exact arithmetic +
     direction-aware `--self-test` planted violation + positive control).
  4. **Crossover-scale estimate & adversarial test plan:** scale where small-`n` agreement could break,
     adversarial families on both sides where feasible, and explicit note marking untestable regimes open.
  5. **Measurable reduction:** which gap claim or viable-route count on `research/maps/<problem>_map.tsv` shrinks.

## Kill-fast crucible, provisional entry, and kill switch

- Run every Track B falsifier (confirming structured `VIOLATION:` + `CONTROL_OK` on `--self-test`) as a bounded
  job before writing a long proof.
- Submit surviving Track B pathways to an independent cross-family anti-restatement review; they enter
  `research/maps/<problem>_map.tsv` only as **provisional** (`unchecked` / `checked:<range>`) until signed off.
- Cross-check any Track A witness hit on canonical witness bytes with an independent, simpler per-condition
  verifier (`tools/crosscheck.py`) and record every shared dependency as the trusted base.
- **Hard kill switch (expiry takes precedence):** if the bounded budget expires with zero verified witnesses
  and zero independently verified gap-reducing reductions, stop cleanly and write an obstruction note to
  `research/obstructions/<problem>.md` using `prompts/obstruction-writeup.md` as a read-only template (never
  overwrite the prompt file).

## Output

- Updated `research/pathways/<problem>_graveyard.md` and `research/pathways/<problem>_ledger.tsv`;
- Frozen spec & pruning review, calibration report / `check-first` scripts, and bounded-job logs;
- Provisional candidate entries in `research/maps/<problem>_map.tsv` (validated with `tools/lemma_map.py validate`);
- On kill-switch retirement: `research/obstructions/<problem>.md`;
- Attempt-log rows (`tools/attempts.py add`) for every killed, reformulated, and surviving pathway.

## Before finishing

Commit your deliverables, scripts, notes, and attempt-log rows on your private branch and report the commit SHA
(never put private material or local paths into public repositories). Leave the worktree and review packets intact
for collection; the coordinator removes idle worktrees and disposable build files only after merge/archive and
completed reviews.
