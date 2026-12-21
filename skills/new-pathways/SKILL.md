---
name: new-pathways
description: 'Generate genuinely new mathematical pathways and outside-the-box discovery without falling into circular traps or rediscovering known dead ends. Combines target-shape triage, an informed 5-line Banned-Graveyard Card, dual-track witness-first and structural synthesis, a kill-fast verification crucible, and a hard kill switch.'
---

# New pathways

> **Where the tools are.** Commands below are written from the root of a clone of this toolkit (`tools/...`).
> From another repository, use the clone's path: `python3 "$SWARM_TOOLS/NAME.py" ...`, with `SWARM_TOOLS` set
> to the clone's `tools` folder (`scripts/install_skills.sh` prints the line).

**Recommended tier and role:** tier 0/1 for shape triage and prior-work screening; tier 2 `checker` for calibrated searchers and small-case falsifiers (`tools/jobs.py` at tier 0); tier 3 `prover` (from diverse model families) for obstruction-breaking pathway synthesis; tier 2/3 cross-family `reviewer` before promoting any route.

Standard proving rounds push a known method further, but stall once a known method hits its structural ceiling. Simply asking an agent to "think outside the box" or hiding the literature in a naive clean-room prompt fails in predictable ways: clean-room prompts rediscover decades-old dead ends (often still recalled implicitly anyway), while open-ended brainstorming generates circular reformulations that sound novel and die on the first small test. This skill enforces a disciplined, falsification-first workflow for creating genuinely new mathematical routes.

## Phase 0 — Target shape triage and pre-spend freeze

Match the discovery method to the statement's exact logical shape and quantifier order before spending any tier-3 seats. Never apply one blind template to every problem.

Before starting either track, **freeze four items** in writing: (1) the exact upstream statement with full quantifier order (`∀n ∃x P(n,x)` vs `∃x Q(x)`), (2) which claim a positive outcome settles and which claim a negative outcome settles, (3) the current reference route and outstanding dependencies on `research/maps/<problem>_map.tsv`, and (4) the bounded discovery budget.

| Statement shape | What a positive vs negative outcome settles | Primary discovery track |
|---|---|---|
| **Single finite-witness / falsifiable** (`∃x` finite object, or refuting `∀x P(x)` via one finite counterexample) | Positive: one independently verified object settles the claim. Negative: an **exhausted stated domain** gives an exclusion bound only; timeout is inconclusive. Note: for `∀n ∃x P(n,x)`, one witness for a single `n` does NOT settle the universal statement. | **Track A** (Calibrated Witness-First Funnel) + **Track B** if rigid extremal structure emerges |
| **Bounded-parameter / decidable slice** (fixed small `k` whose search space is verified finite; fixing `k` alone can still leave an infinite space) | Positive: verified finite certificate for that slice. Negative: independently replayed exhaustion/infeasibility proof settles the slice only. Lifting a slice or claiming optimality requires a separate mathematical argument. | **Track A** for sharp threshold data + **Track B** for lifting / transfer reductions |
| **Asymptotic / analytic / structural** (`∀ ε > 0`, `o(f(n))`, density, infinite families, universal structural theorem) | Requires a new invariant, potential function, duality, decomposition, or hybrid analytic + finite bridge; finite probes cannot settle the asymptotic statement. | **Track B** (Obstruction-Breaking Structural Synthesis) backed by small-`n` probes from **Track A** |
| **Explicit-crossover bridge** (published theorems or verified finite tables cover up to threshold `D`, and an explicit analytic or combinatorial method can reach down to `D`) | Positive: closing the overlap at `D` with positive numerical margin settles the universal statement. Negative: exact gap margin tells how far the threshold still needs to move. | **Explicit-Crossover Bridge** (hard scalar scoreboard + lightweight local verifiers + clean Lean interface) |

Confirm a fresh prior-work search (`skills/prior-work-search`) and a verified upstream statement (`skills/statement-check`). Drop targets whose published exhaustive record is already far beyond what your compute budget can reach, or whose statement is already claimed/settled.

### Proof-route credibility hierarchy

Rank candidate closing routes by **external refereeability**, not only internal validity:

1. **Full Lean 4 kernel proof** (or a kernel-checked bridge into an existing Comparator-verified Lean repository).
2. **Short Lean 4 structural reduction + standard published theorems + fast, mechanically replayable deterministic certificate** (witness-backed, spot-checkable in seconds).
3. **Long (30+ page) custom analytic manuscripts only as a last resort** — they remain error-prone even after multi-family review and are routinely downgraded to partial or conditional by external reviewers.

## Phase 1 — Informed Banned-Graveyard Card and searchable retirement ledger

Do **not** use naive clean-room anonymization (renaming symbols and hiding known failures): hiding the graveyard makes seats spend hours rediscovering dead gadgets that failed decades ago without actually preventing memorised recall.

Instead, maintain **two synchronized records**:

1. **Complete searchable retirement ledger** (`research/pathways/<problem>_ledger.tsv`, alongside failed/retired rows in `research/maps/<problem>_map.tsv`): every retired method, gadget, and failed candidate gets a canonical mechanism ID (`M1`, `M2`, ...), one-line description, exact failure witness/barrier, and source commit/attempt row. Every new candidate MUST pass a duplicate check against the full ledger, not only the top three items.
2. **Compact 5-line Banned-Graveyard Card** (`research/pathways/<problem>_graveyard.md`, placed in `prompts/new-pathways-session.md`) acting as an index into the full ledger:
   1. **Bare mathematical statement:** exact quantifier order, parameters, and what positive/negative outcomes close.
   2. **Current frontier / record:** exact verified range, known best bound, or tight extremal family.
   3. **Banned method #1 (`M1`) & exact failure witness:** which classical route dies and the smallest counterexample or barrier that kills it.
   4. **Banned method #2 (`M2`) & exact failure witness:** the second dead route / gadget (e.g., LP relaxation ceiling, greedy failure, parity obstruction).
   5. **Banned method #3 (`M3`) / structural trap & ledger pointer:** known reformulation loop, late-crossover trap, or analytic barrier, plus the pointer to `research/pathways/<problem>_ledger.tsv` (`N` total retired mechanisms).

**Hard rule:** every candidate pathway proposed in Phase 2 MUST pass the full-ledger duplicate check, name the canonical mechanism ID(s) it bypasses, and explain the exact mathematical mechanism that defeats the old failure witness.

## Phase 2 — Dual-track pathway generation

Run Track A and Track B according to Phase 0 triage (in parallel when both apply), using different model families where possible to avoid single-family blind spots.

### Track A — Calibrated Witness-First / Computational Discovery Funnel

Use compiled exact searchers, SAT/SMT solvers, MILP/ILP, or local-search-plus-exact-verifier pipelines on bounded compute (`tools/jobs.py submit NAME --cpus ... --mem ... --wall ... -- <cmd>`) to hunt for:

- **Direct finite counterexamples** beyond the published frontier;
- **Sharp phase transitions** where a quantity jumps or a bound becomes tight;
- **Rigid extremal families** (unique or tightly structured near-extremal objects whose shared symmetries reveal a new structural invariant).

**Mandatory pre-run review and calibration gate (non-negotiable before any scale-up):**

1. **Freeze and review pruning before scale-up:** freeze the input spec, reference suite, generator, random seeds (if any), and every pruning rule with its soundness justification. Have a second seat (another family if possible) review the pruning rules and spec against the upstream statement BEFORE launching the full hunt.
2. **Reproduce known small values:** the searcher/evaluator MUST match exact known values on the frozen reference suite and agree with an independent slower checker (`tools/crosscheck.py`) on canonical witness bytes and per-condition checks across random and extremal small instances (zero discrepancies).
3. **Direction-aware planted violation + positive control:** construct a named planted case tailored to the claim's inequality/quantifier direction (e.g., for `∀x, f(x) ≤ B`, tighten `B` downward or inject a known violating object; relaxing `B` upward will NOT trigger a violation on an object that already passed). Run `--self-test` and verify BOTH: (a) the planted case exits with a dedicated violation code (e.g., `10`, distinct from generic script crash codes `1`/`2`) and emits a structured `VIOLATION:` record naming the planted case, AND (b) restoring the original constraint exits `0` with `CONTROL_OK` on the same object. Never treat a generic `exit 1` from a broken script as a passed calibration.
4. **Verify exactness and outcomes:** exact integer/rational arithmetic only; explicit failure raises (never bare `assert`); deterministic canonical output. Classify every completed run into exactly one of: **verified witness**, **exhausted stated domain** (only an exhaustive search with independently replayed exhaustion/infeasibility certificates justifies an exclusion bound; a heuristic or solver status alone does not), or **inconclusive / timeout**.

Never launch a multi-hour hunt on an uncalibrated or unreviewed searcher.

### Track B — Obstruction-Breaking Structural / Proof Pathway Synthesis

Ask a tier-3 `prover` (given ONLY the 5-line Banned-Graveyard Card, the full retirement ledger index, relevant `lemma-map` facts, and any Track A extremal data — never long narrative history) to propose 2 to 4 genuinely distinct candidate mechanisms, such as:

- a **new invariant, potential, or energy function** that separates the extremal family from failed constructions;
- a **transfer or compactness reduction** linking a finite verifiable certificate to an infinite family;
- a **dual / LP / spectral / entropy relaxation** strictly tighter than the banned relaxation on the graveyard's failure witness;
- a **structural decomposition or algebraic/combinatorial encoding** (polynomial method, incidence geometry, group/lattice quotient, hypergraph container, weight redistribution);
- a **hybrid computer-assisted + analytic bridge** (exact finite base plus an induction or stability step).

Every candidate pathway MUST include five mandatory fields before it earns compute or a second round:

1. **Obstruction bypassed:** canonical mechanism ID(s) from the ledger it breaks and why the old failure witness no longer stops it.
2. **Non-circular bridge and anti-restatement argument:** an explicit logical path from the proposed lemma/invariant to the target statement, showing why the new open premise is NOT merely equivalent to the target in new notation (must either have a strictly smaller domain or a concrete independent proof strategy not applicable to the original statement).
3. **Immediate small-case falsifier:** a concrete finite test specification ready for `skills/check-first` (exact arithmetic + direction-aware `--self-test` planted violation + positive control).
4. **Crossover-scale estimate and adversarial test plan:** explicit estimate of the scale where small-`n` agreement could break (parity, logarithmic thresholds, dense vs sparse regimes, threshold shifts), concrete adversarial families to test on both sides of the scale where feasible, and an explicit note marking any untestable regime as open.
5. **Measurable reduction:** which open gap claim or remaining unreviewed count on `research/maps/<problem>_map.tsv` shrinks if this lemma holds.

### Explicit-Crossover Bridge (Target Scorecard)

Alongside Track A and Track B, actively score and prioritize open statements matching all four crossover-bridge traits:

1. **Published finite coverage:** explicit published theorems or verified numerical tables cover the range up to a concrete finite threshold `D`.
2. **Reachable explicit asymptotic method:** an explicit analytic or combinatorial method can plausibly reach down to `D` directly without fragile intermediate bridge layers.
3. **Hard scalar scoreboard:** progress is tracked as a concrete real margin or slack (for example an error budget dropping below the main-term constant), not a vague qualitative barrier.
4. **Clean finite-to-asymptotic Lean interface:** the finite base, congruence/structural glue, and conditional implication formalize cleanly in Lean in a short sprint once the proof architecture freezes.

**Bounded-gap compute-first & algebraic reduction before compute:** whenever a problem reduces to a bounded numerical gap `[A, B]` between two published anchors, price out a deterministic computational certificate or ladder (such as deterministic primality witnesses like Proth/Pocklington certificates, exact residue trees, or SAT/DRAT proofs) *before* writing a long custom analytic bridge. Before launching multi-hour compute, spend ~10 minutes minimizing the algebraic covering modulus / residue-class count and running a 1-minute calibrated benchmark to project wall-time accurately, and build the Lean structural reduction in parallel while the certificate runs.

## Phase 3 — Kill-fast crucible, anti-restatement check, and independent verification

Before committing persistent top-tier proving seats to any candidate pathway or celebrating any witness hit:

1. **Kill fast on small cases (`skills/check-first`):** implement and run each Track B candidate's falsifier script (verifying structured `VIOLATION:` + `CONTROL_OK` on `--self-test`) as a bounded job (`tools/jobs.py submit NAME ...`). Kill every candidate that fails on a small case or matches the banned relaxation's ceiling.
2. **Anti-restatement / equivalence check (cross-family reviewer):** before any surviving Track B pathway earns persistent proving seats, an independent reviewer expands all definitions, attempts the reverse implication (target ⇒ new premise), checks that the new open premise has a strictly smaller domain or genuinely independent proof strategy, and confirms a measurable reduction. Mere equivalences are classified as `reformulation` and blocked from promotion until they deliver a real reduction step.
3. **Independent verification of every Track A hit or exhaustion claim:** `tools/crosscheck.py` compares canonical output bytes — it does NOT by itself prove independence, quantifier coverage, or domain exhaustion. For any Track A witness hit, a second simpler independent program (ideally another model family) MUST verify every quantifier condition directly on the canonical witness bytes, record every shared dependency as the trusted base, and match via `crosscheck.py`. For any exclusion bound, independently replay the exhaustion or infeasibility certificate (e.g., DRAT/LRAT, exact rational dual certificate, or independent exhaustive enumeration).
4. **Check crossover regimes:** test surviving Track B inequalities/invariants on adversarial structured families on both sides of the estimated crossover scale where tractable; mark any unresolved regime explicitly as open on the lemma map.
5. **Update the retirement ledger and graveyard:** every killed pathway, reformulation, and smallest counterexample is added to `research/attempts.tsv`, `research/pathways/<problem>_ledger.tsv`, `research/maps/<problem>_map.tsv`, and `research/pathways/<problem>_graveyard.md` so no later seat repeats it.

## Phase 4 — Provisional entry, promotion, and hard kill switch

- **Provisional entry first:** a Track B candidate that survives Phase 3 enters `research/maps/<problem>_map.tsv` (`skills/lemma-map`) only as **provisional** (`unchecked` or `checked:<range>`, never `reviewed`). It does NOT count as stop-rule progress while provisional or while review is pending.
- **Promotion to persistent proving:** a provisional Track B route promotes to persistent top-tier proving seats ONLY after passing independent cross-family sign-off (including the Phase 3 anti-restatement check) with a recorded measurable reduction, under the problem's written `skills/stop-rule`, then proceeds to persistent proving, cross-family `skills/blind-review`, and `skills/lean-gate`. A verified Track A witness promotes directly to `skills/statement-check`, independent per-condition verification (`tools/crosscheck.py`), `skills/lean-gate` (if kernel-checkable), and `skills/blind-review`.
- **Lock-the-Win Rule (No Goalpost Creep):** once a sound route clears blind-review convergence (and `skills/lean-gate` where applicable) using standard published results, freeze, verify, and ship that closure first under its honest evidence label (`claimed`/`claimed-ai-reviewed` until `skills/lean-gate` passes) through `skills/release-checklist` (a human submits any outward release per `NORMS.md`). Formalizing an unformalized external dependency is a follow-up campaign after release unless `skills/release-checklist` refuses the label.
- **Orthogonal simplification sprints:** when a heavy route hits an external-acceptance or complexity wall, run a budgeted parallel simplification sprint per `skills/swarm-coordinator` rather than polishing the heavy bridge serially.
- **Hard programme kill switch (expiry takes precedence):** fix a bounded discovery budget up front (for example, one calibration + bounded probe window on Track A, or two synthesis-and-crucible cycles on Track B, within a stated seat-hour and wall-time cap). Expiry takes precedence over pending reviews or unverified provisional routes: if the budget expires with **zero verified witnesses** and **zero independently verified gap-reducing reductions**, retire the discovery campaign cleanly and write the obstruction note to `research/obstructions/<problem>.md` (using `prompts/obstruction-writeup.md` as a read-only template) recording the updated Graveyard Card, retirement ledger, exact search frontiers, and what new tool or theorem would reopen it.

## Output

- `research/pathways/<problem>_graveyard.md` (5-line Banned-Graveyard Card index) and `research/pathways/<problem>_ledger.tsv` (complete searchable retirement ledger);
- for Track A: frozen spec & pruning review, calibrated searcher, calibration report (known values + direction-aware planted violation + positive control), bounded-job search frontier with outcome class (`verified witness` / `exhausted stated domain` / `inconclusive`), and independent per-condition verification + trusted base record;
- for Track B: candidate pathway cards (all five mandatory fields), `check-first` falsifier scripts and logs, anti-restatement review, and provisional entries in `research/maps/<problem>_map.tsv`;
- on kill-switch retirement: `research/obstructions/<problem>.md` (never overwrite `prompts/obstruction-writeup.md`);
- attempt-log rows (`tools/attempts.py add`) for every killed, reformulated, and promoted pathway.

## With Orca / without Orca

The same in both. Run Track A bounded compute via `tools/jobs.py submit NAME ...` on a dedicated compute host (never heavy searches on a developer laptop/desktop) and run Track B synthesis across distinct model families in separate worktrees.
