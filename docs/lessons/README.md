# Failure patterns

Agent swarms on open mathematical problems fail in a small number of recurring ways. Each pattern below has a
page entry that says what it looks like, how to detect it, and how to prevent it. The rules in `docs/method/`
exist to prevent these patterns; this table maps each one to what enforces it in this toolkit.

## Mathematical patterns ([math failure modes](math-failure-modes.md))

| Pattern | Detect | Prevent | Enforced by |
|---|---|---|---|
| [Float certificates accepted as proofs](math-failure-modes.md#float-certificates-accepted-as-proofs) | a bound whose only evidence is a solver's floating-point output | exact rational certificates replayed by a small checker | `skills/counterexample-hunt` |
| [Checks removed at run time](math-failure-modes.md#checks-removed-at-run-time) | bare `assert` in a checker | explicit `if ...: raise`; run checkers as readers will | `skills/counterexample-hunt` |
| [Vacuous theorem from an empty range](math-failure-modes.md#vacuous-theorem-from-an-empty-range) | no object satisfies the hypotheses | non-vacuity witnesses in Lean | `skills/statement-check` |
| [Statement drift between informal and Lean](math-failure-modes.md#statement-drift-between-informal-and-lean) | the Lean statement, read back in words, differs from the problem | kernel bridge to the upstream declaration; blind back-translation | `tools/lean_gate.py --bridge`, `skills/statement-check` |
| [Self-reported proofs that do not survive review](math-failure-modes.md#self-reported-proofs-that-do-not-survive-review) | "proved" from the seat that wrote the proof | "claimed" until a blind reviewer has tried to break it | `skills/blind-review` |
| [Gaps hidden in a verifier's assumptions](math-failure-modes.md#gaps-hidden-in-a-verifiers-assumptions) | a verifier that silently relies on an unproved symmetry or invariance | reviewers list what the verifier assumes | `skills/blind-review` |
| [Shared trusted base mistaken for independence](math-failure-modes.md#shared-trusted-base-mistaken-for-independence) | two "independent" programs share a generator, a reduction or a table | write the shared base down; label accordingly | `skills/counterexample-hunt`, evidence labels |
| [Corollaries presented as separate results](math-failure-modes.md#corollaries-presented-as-separate-results) | ranges that follow by arithmetic listed as results | one row per theorem, corollaries under it | `skills/release-checklist` |
| [Known theorems formalised as progress](math-failure-modes.md#known-theorems-formalised-as-progress) | Lean work on classical results attached to an open problem | scope rule; prior-work search for every lemma | chapter 1 |
| [State-space blowup](math-failure-modes.md#state-space-blowup) | each enumeration order costs orders of magnitude more | estimate the next order before assigning seats | chapter 1 rubric |

## Process patterns ([process failure modes](process-failure-modes.md))

| Pattern | Detect | Prevent | Enforced by |
|---|---|---|---|
| [Target already settled elsewhere](process-failure-modes.md#target-already-settled-elsewhere) | outside work appears after seats started | dated prior-work search before a seat and on release day | `tools/prior_work.py`, `skills/prior-work-search` |
| [Budget burned by polling and large contexts](process-failure-modes.md#budget-burned-by-polling-and-large-contexts) | many model calls that only check status | one blocking `wait`; seat-hour budget and guard | `tools/seat.py wait`, `tools/jobs.py`, `tools/usage_guard.py` |
| [Single-family review blind spots](process-failure-modes.md#single-family-review-blind-spots) | author and reviewer from the same model family | reviewer from another family, blind | `skills/blind-review` |
| [Quota ends mid-task](process-failure-modes.md#quota-ends-mid-task) | a provider stops answering; reviews silently shift to one family | guard before start; a fallback family per role | `tools/usage_guard.py`, `swarm.json` |
| [Dead ends retried](process-failure-modes.md#dead-ends-retried) | the same idea attempted twice | attempt log read before every attempt | `tools/attempts.py` |
| [Partial results discarded or inflated](process-failure-modes.md#partial-results-discarded-or-inflated) | everything short of a full solution thrown away, or partial results worded as solutions | closing charter plus evidence labels | chapters 1 and 2 |
| [Activity counted as progress](process-failure-modes.md#activity-counted-as-progress) | status reports count declarations, files or audits | one measurable sub-goal per brief | `prompts/proving-seat-round.md` |
| [Status reports nobody can read](process-failure-modes.md#status-reports-nobody-can-read) | internal codes in updates | updates in words, on a schedule | `prompts/status-update.md`, `scripts/lint_docs.py` |
| [Gates that cannot pass or check the wrong files](process-failure-modes.md#gates-that-cannot-pass-or-check-the-wrong-files) | a gate that always fails, or passes on files it never read | test tools on real cases; outputs say what was not checked | `tests/` |
| [Release churn](process-failure-modes.md#release-churn) | several releases of one repository in hours | batch minor releases; freeze public names | `tools/release_check.py` |
| [Posting where a venue does not accept it](process-failure-modes.md#posting-where-a-venue-does-not-accept-it) | an agent drafts a post for a site whose rules forbid it | read the site's rules; a human submits | `NORMS.md` |
| [Secrets and personal data in public files](process-failure-modes.md#secrets-and-personal-data-in-public-files) | paths, addresses or tokens in a commit | scans before every commit and on history | `scripts/sanitize_scan.py`, gitleaks |
