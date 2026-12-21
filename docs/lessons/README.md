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
| [Unchecked claims used as foundations](math-failure-modes.md#unchecked-claims-used-as-foundations) | premises lack a passing small-case script or blind review | deterministic `check-first` + `--self-test`; gate premises on the lemma map | `skills/check-first`, `skills/lemma-map`, `tools/lemma_map.py` |
| [Late-crossover illusions](math-failure-modes.md#late-crossover-illusions) | small-`n` patterns break on structured larger cases | test adversarial/structured families and note crossover risks | `skills/new-pathways`, `skills/check-first` |
| [Uncalibrated searchers producing silent false negatives or bogus hits](math-failure-modes.md#uncalibrated-searchers-producing-silent-false-negatives-or-bogus-hits) | searcher misses planted violations or disagrees on small values | mandatory calibration gate before every hunt | `skills/counterexample-hunt`, `skills/new-pathways`, `tools/crosscheck.py` |
| [Naive clean-room rediscovery of known dead ends](math-failure-modes.md#naive-clean-room-rediscovery-of-known-dead-ends) | "original" routes reproduce known barriers under new names | 5-line Banned-Graveyard Card; require explicit obstruction bypass | `skills/new-pathways` |
| [Transferred sign-off across diverging drafts](math-failure-modes.md#transferred-sign-off-across-diverging-drafts) | review digest differs from release commit | converge on one frozen digest; never transfer sign-off across drafts | `skills/blind-review` |
| [Unverified external citations](math-failure-modes.md#unverified-external-citations) | cited theorem number, hypothesis, or constant differs from source paper | check every invoked external theorem against the published paper | `skills/blind-review` |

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
| [Central coordinator admission bottleneck and short idea-lottery sprawl](process-failure-modes.md#central-coordinator-admission-bottleneck-and-short-idea-lottery-sprawl) | high coordination share and unchecked-claim buildup | parallel independent desks, Tier-0 `tick.py`, persistent deep-turn authors | `tools/tick.py`, `skills/swarm-coordinator`, `skills/stop-rule` |
| [Parallel Lean builds exhausting host memory](process-failure-modes.md#parallel-lean-builds-exhausting-host-memory) | multiple uncapped `lake`/`lean` jobs on laptops or shared hosts | dedicated Linux compute host, `--mem`/`--wall`, `--lock` (`flock`), `LEAN_NUM_THREADS=1` | `tools/jobs.py`, `tools/job_limits.py`, `skills/lean-gate` |
| [Over-sensitive host-health stops and core collisions](process-failure-modes.md#over-sensitive-host-health-stops-and-core-collisions) | false stops on tiny PSI, isolated swap ticks, or confined cgroup OOMs | distinguish `CONSTRAINT_MEMCG` vs machine OOM; sustained PSI/swap; CPU block partitioning | `tools/host_health.py`, `tools/jobs.py` |
| [Silently overwritten model-block hooks](process-failure-modes.md#silently-overwritten-model-block-hooks) | `hooks.json` regenerated without the model-block hook | check hook integrity on every guard run | `tools/usage_guard.py` (`usage.hook_check`) |
| [Stale parallel work continuing after closure or pivot](process-failure-modes.md#stale-parallel-work-continuing-after-closure-or-pivot) | proving turns or refill loops keep burning quota after closure or pivot | stand-down proving turns on closure/parking; pause breadth refills; one release coordinator | `skills/swarm-coordinator` |
| [Metadata drift across release files](process-failure-modes.md#metadata-drift-across-release-files) | wrong author or email in metadata or commits | check all metadata files and full git log before tagging | `skills/release-checklist` |
| [Rapid prior-work drift between release and packaging](process-failure-modes.md#rapid-prior-work-drift-between-release-and-packaging) | newer external repos or deposits missed before packaging | recheck on release and packaging days; credit stronger external records honestly | `skills/prior-work-search`, `skills/palomar-packaging` |
| [Stranded deliverables in disposable worktrees](process-failure-modes.md#stranded-deliverables-in-disposable-worktrees) | untracked files lost or idle `.lake/build` worktrees fill disk | commit deliverables on private branch before finishing; coordinator removes idle worktrees after merge/archive | `prompts/README.md`, `skills/swarm-coordinator` |
