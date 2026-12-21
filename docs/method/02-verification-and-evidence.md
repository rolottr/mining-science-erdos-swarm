# 2. Verification and evidence

A result is worth exactly as much as the weakest check between the open statement and the reader. This
chapter lists those checks in the order a result meets them, says which ones a machine can do, and defines
the labels a result carries when it is published. The procedures are in `skills/statement-check`,
`skills/lean-gate` and `skills/blind-review`.

## The chain of trust

```text
upstream statement -> your Lean statement -> check-first & lemma map -> Lean proof & axioms -> blind review -> prose
     (1) fidelity        (2) non-vacuity      (3) earned premises        (4) kernel gate      (5) cross-family  (6) wording
```

Each arrow can fail on its own. A kernel-checked proof of the wrong statement is worth nothing; a correct
proof described in prose as more than it is misleads anyway. Each arrow has its own failure pattern
(see [math failure modes](../lessons/math-failure-modes.md)).

## 1. Statement fidelity: two different strengths

**Kernel-checked bridge (preferred).** Import the upstream file, then prove in Lean that your theorem implies
the upstream declaration:

```lean
import Upstream.ErdosProblems.N
import Ours.Main

theorem matches_upstream : type_of% @Upstream.erdos_N := by
  -- unfold your definitions into upstream's, then apply your theorem
  exact Ours.main_theorem
```

`type_of% @Upstream.erdos_N` is the upstream statement itself, read from the upstream declaration (which is
written `:= by sorry` in formal-conjectures, so proving it means proving exactly that statement). If the
bridge passes the gate (below), the Lean proof settles the upstream statement as upstream wrote it; whether
upstream wrote what the problem means is still a question for a person (section 2). `templates/lean-upstream-bridge/`
has the file; `examples/toy-lean/ToyErdos/UpstreamCheck.lean` is a working miniature;
`tools/lean_gate.py --module Pkg.Main --theorem Pkg.Main.thm --bridge MOD:THM --bridge-target Upstream.erdos_N`
builds it, audits its axioms, and checks
with the kernel, by name, that the bridge theorem's type is the target theorem's type (a bridge that proves
something else, however similar, fails). Read the source of `type_of%` in the file as a convenience for the
author: the gate does not trust what the file's syntax expands to, only the types of the named declarations.

Practical notes:

- Your definitions usually differ from upstream's in form (a `Finset` sum against a `List` sum). The bridge
  proves the definitions agree; that small lemma is often the only extra work.
- If the upstream project and yours cannot share one Lean toolchain, build the bridge in a scratch copy that
  pins upstream's toolchain. Record both versions.
- A bridge to a *variant* or *part* of a problem proves only that variant. Say which declaration it targets.

**Text-checked (weaker).** Without a bridge, a person or a seat compares your statement with upstream's by
reading. `lean_gate.py` prints a normalised text diff to help with this; it is a reviewer aid, never evidence
of equivalence (two statements can differ textually and agree, or agree textually after normalisation and
differ in a definition they both use). Label such results `upstream-text-checked`, and say who read them.

## 2. Is the statement worth proving? Non-vacuity and back-translation

A faithful Lean statement can still be empty. Two checks, both done by a seat that has not seen any proof:

- **Non-vacuity witnesses.** For every hypothesis set in the theorem, exhibit in Lean an object that satisfies
  it (`example : ∃ x, Hyp x := ⟨_, by decide⟩`), and for every definition, a small value computed both by
  hand and by `decide` or `rfl`. A theorem whose hypotheses nothing satisfies proves nothing. A bound about a
  class of objects that might be empty is true for that trivial reason; if nobody can rule it out, say so and
  prove the implication (see
  [vacuous theorem from an empty range](../lessons/math-failure-modes.md#vacuous-theorem-from-an-empty-range)).
- **Blind back-translation.** Give a fresh seat only the Lean statement and its definitions, and ask it to
  write the theorem in plain mathematical English. Compare that text with the problem as the catalogue states
  it. Disagreements are either a misreading of Lean or a mismatch in the statement; both are worth knowing
  before anyone proves anything.

The demo shows the cheapest version: seat 2 in `make demo` proves a statement with an extra hypothesis
(`n < 0`) that no natural number satisfies. The text diff catches it in scan-only mode; with Lean installed the
kernel bridge refuses it.

## 2b. Check-first and the lemma map (before building on any claim)

Most false lemmas in a multi-round proof attempt fail on small finite cases long before anyone finishes a
review or a Lean formalisation. Two low-cost rules keep false claims from compounding:

- **Check-first (`skills/check-first`):** every new claimed lemma, inequality, reduction, construction, or
  transfer step gets a small deterministic script with exact arithmetic, explicit failure raises, and a
  direction-aware `--self-test` mode (planted violation with dedicated exit code + structured `VIOLATION:`
  output AND a restored positive control). Run it as a bounded job
  (`tools/jobs.py submit NAME --cpus ... --mem ... --wall ... -- <cmd>`) in the same round. A passing check
  never upgrades a claim to "proved" and never substitutes for independent blind review (small-`n` agreement
  can still break at a late crossover), but it kills false claims early and gives reviewers concrete data.
- **Lemma map (`skills/lemma-map`, `tools/lemma_map.py`):** keep one dependency table per problem
  (`research/maps/<problem>_map.tsv`) recording each claim's earned status (`lean`, `reviewed`,
  `checked:<range>`, `unchecked`, `failed:<case>`, `retired`) and dependencies. A claim's derived status is
  the weakest status among itself and all transitive dependencies. Before sending a brief, run
  `python3 tools/lemma_map.py check-premises research/maps/<problem>_map.tsv <ids...>` and refuse any brief
  whose premises are `unchecked`, `failed`, or `retired`. Keep failed claims on the map with their smallest
  counterexample so later seats do not propose them again.

## 3. The Lean gate

`tools/lean_gate.py` decides whether a Lean proof counts as done in this method. The checks that decide run
in Lean, outside the control of the modules being checked:

- **Build.** `lake build` of the modules and of the bridge module.
- **Kernel replay.** The toolchain's `leanchecker` replays every declaration of every local module in the
  kernel. A declaration that a module added to the environment without the kernel's check fails here. If the
  toolchain has no `leanchecker`, the gate fails and says so.
- **Axiom audit, out of band.** `tools/lean/GateAudit.lean`, run with the toolchain's own `lean`, loads the
  built modules as data (their macros, elaborators, commands and initializers do not run), walks every constant
  each theorem uses, and lists the axioms it reaches. Allowed: at most `propext`, `Classical.choice` and
  `Quot.sound` (a subset, including none, is fine). It does not read `#print axioms` output, so a module
  cannot change what the audit prints.
- **Bridge.** The same script checks with the kernel's definitional equality that the bridge theorem's type is
  the target's type (or its negation, for a disproof), that the target is a theorem and not a definition, and
  that it comes from the upstream package (`--upstream-prefix` names in-tree upstream folders), not from the
  project's own modules.
- **Pinned packages.** Every git package in `lake-manifest.json` must be checked out at its pinned revision
  with no local edits; otherwise "kernel-checked" would mean "against a local copy". The fresh-clone check
  (`release_check.py clone`) covers the same ground for a published repository.
- **Source scan, a heuristic pre-filter.** Every local file the modules import is scanned for `sorry`,
  `admit`, `native_decide`, `ofReduceBool`, `trustCompiler`, `debug.skipKernelTC`, `debug.byAsSorry`, `axiom`
  and `opaque`, `unsafe`, `implemented_by`, `extern`, and `set_option` outside a short allow list (comments and
  strings removed by a lexer). Lakefile options that change the compiler are banned or flagged. Constructs
  the scan cannot judge are flagged for a person: metaprogramming commands (`macro`, `elab`, `syntax`,
  `initialize`, `run_cmd`, ...), calls such as `addDecl` or `admitGoal`, «quoted» names, raw strings, and
  imports the header parser did not read. A flagged line fails the gate until a person reads it and reruns
  with `--accept-flagged REASON`, which is printed with the result. The scan only fails early and points at
  lines; it is not what makes a PASS sound.
- It prints `RESULT: PASS` or `RESULT: FAIL` with every reason. `--no-build` runs the scan alone and says
  that this is not a gate result.

Why `native_decide` and `ofReduceBool` are banned: they trust compiled code instead of the kernel. A proof
that uses them may be right, but it is not a kernel proof, and a reader cannot tell the difference from the
theorem statement. If a certificate is too big for the kernel, the result is computer-assisted, and it is
labelled that way (below).

What a PASS means: the named theorems were accepted by the kernel (the project's modules replayed by
`leanchecker`), use no axioms beyond the three, the bridge theorem's type is the pinned upstream theorem's
type, and the bridge proof reaches the project's theorem. What it does not mean: that the definitions or the
upstream statement mean what the problem means (section 2), that the Lean toolchain, the kernel and the
lakefile are free of bugs or tricks, that packages under `.lake` (Mathlib, the pinned upstream) were replayed
(they are trusted by their pin; `leanchecker --fresh MODULE` replays one fully), that the machine running the
gate was not tampered with, or that a person read anything the scan flagged unless `--accept-flagged` says so. The gate is a set of checks a
reader can rerun, not a replacement for reading the statement.

## 4. Blind review by another model family

Every claimed proof, Lean or not, goes to at least one reviewer from a different model family than the
author, using the common blind review packet (`skills/blind-review`: pinned statement and definitions, proof
or program source, `check-first` script and output, Lean gate/bridge or `crosscheck.py` evidence, lemma-map
dependency snapshot, and dated prior-work table — never the author's verdict, summaries, or chat history). The
reviewer's task is to break it: find a counterexample, a gap, an unproved step, a vacuous hypothesis, a
statement mismatch. Procedure and output format: `skills/blind-review`; prompt: `prompts/blind-second-attempt.md`.
A dated independent blind review verdict on the pinned proof or program is mandatory before any result carries
a `"proved"` label (preliminary releases without completed proof review remain `"claimed"` / `"preliminary"`
with the missing review named explicitly at the top).

Why another family: models of one family tend to share blind spots, and when a provider's quota runs out the
remaining reviews can silently become one family checking itself
([single-family review blind spots](../lessons/process-failure-modes.md#single-family-review-blind-spots)).
Why blind: a reviewer who reads "PASS, all checks green" first tends to confirm it. Self-reported proofs fail
review often enough that a seat's "proved" means "claimed" until someone else has tried to break it.

For prose proofs without Lean, the bar for the word "proved" is three families plus a human mathematician.

**Multi-round convergence and citation checks.** When reviewers raise objections on a frozen packet, repair on a
new frozen revision (never mutating the reviewed revision in place) and re-run finite self-test checks plus
cross-family blind review until independent families converge on `no objection` on the exact same frozen digest.
Never transfer a sign-off from one packet to a separate parallel draft whose files differ. Whenever a proof relies
on an external theorem, constant, or range from a published paper, verify the exact statement, hypotheses, and
numbers against the published source.

## 5. Computer-assisted results and the trusted base

Some results rest on programs (exhaustive enumeration, LP certificates, bounded-gap computational ladders). Three rules:

1. **Self-certifying deterministic certificates over black-box scans.** Prefer deterministic, witness-backed
   certificates (such as deterministic primality certificates like Proth/Pocklington witnesses rather than
   probabilistic tests, or checkable DRAT/exact-rational proof objects) paired with **independent-language
   checkpoint replays** (for example a short pure-Python verifier checking sampled and boundary witnesses) and
   **segment SHA-256 replay proofs** so external referees can spot-check any slice in seconds (`skills/check-first`,
   `skills/counterexample-hunt`).
2. **Two independent programs**, written separately, ideally by different model families, compared with
   `tools/crosscheck.py` on every case where both run.
3. **Write down what they share.** Two programs that both use the same graph generator, the same
   reduction from the paper, the same isomorphism-transfer argument, or the same unverified table of bounds
   are not independent on those points: if the shared part is wrong, both are wrong together. List the shared
   parts in the result's README and, if you keep a results list, under `trusted_base`
   (template: `templates/research/results.json`).

Exact arithmetic only: no floating-point certificate counts. Prefer explicit `if ...: raise` checks to `assert`,
which `python -O` removes, so a checker built on `assert` silently accepts anything under `-O`
([checks removed at run time](../lessons/math-failure-modes.md#checks-removed-at-run-time)).

## 6. Evidence labels (three axes)

Every published result carries one value on each axis. `scripts/lint_docs.py --results FILE` checks a results
list against these lists (template: `templates/research/results.json`).

**`checked_by`: what checks the proof.**

| Value | Meaning |
|---|---|
| `lean` | Lean kernel, gate PASS, standard axioms only |
| `computer-assisted-independent` | two or more programs from different families, with the shared trusted base recorded |
| `computer-assisted-shared-tcb` | programs that share most of their trusted base (same family, same generator, same unverified step) |
| `claimed-ai-reviewed` | a written proof reviewed blind by models; includes an AI-reviewed paper. Still a claim |
| `claimed` | written proof with no independent review |

**`settles`: what the result settles.**

| Value | Meaning |
|---|---|
| `upstream-kernel-checked` | an upstream open declaration, with a kernel bridge |
| `upstream-text-checked` | an upstream open declaration, compared by reading |
| `upstream-range` | a range or finite part of an upstream statement (for example all n ≤ 1000) |
| `named-special-case` | a special case with its own name in the literature (for example the conjecture restricted to planar graphs) |
| `own-formulation` | a statement the authors formulated; its link to the problem is argued, not imposed by upstream |

**`novelty`: what is new, as far as a dated prior-work search found.**

| Value | Meaning |
|---|---|
| `original-unclaimed` | no earlier claim of this statement was found |
| `first-formalization` | the statement was known or claimed; the Lean proof is the first one found |
| `independent-confirmation` | someone claimed it first; this checks it by different means |
| `known-proof-formalization` | a formalisation of someone else's proof |
| `not-new` | everything here was known; published for completeness |

`novelty` is always "as far as the search found on DATE". It is never a priority claim. Novelty is decided by the
prior-work search (`skills/prior-work-search`), not by the seat that produced the result.

## 7. Wording

The last link in the chain is the sentence a reader sees. Rules:

- The first line of a result README says what is not claimed if a reader might assume it (for example
  "The conjecture is open. This repository proves it only for configurations of at most 8 points.").
- A corollary is not a regime. If a range follows from a theorem by arithmetic, say "follows from", and do
  not present it as a separate result.
- "Preliminary" until the release checklist's review steps are done, and say which were done.
- No promotional words (`solves`, `first ever`, `breakthrough`). `scripts/lint_docs.py` checks a short list.
