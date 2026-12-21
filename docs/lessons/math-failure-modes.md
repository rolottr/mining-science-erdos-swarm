# Math failure modes

Ways that agent-produced mathematics goes wrong, each with how to detect it and how to prevent it. None of
these needs bad faith; they are what fluent text generation produces when nothing checks it. The examples are
illustrative.

## Float certificates accepted as proofs

**What it looks like.** A linear-programming or numerical search finds a bound, and the floating-point solution
is reported as the proof ("the LP gives a bound of 1.5").

**Detect.** Ask what object a reader can check without the solver. If the answer is "re-run the solver", there is
no certificate.

**Prevent.** Convert the solution to exact rationals and verify it with a short standard-library checker that
does not import the solver. The solver found the certificate; only the checker is evidence. Record the checker
command and the hash of the certificate file in the result's README.

## Checks removed at run time

**What it looks like.** A certificate checker written with bare Python `assert` statements. Under `python -O`
every `assert` disappears and the checker accepts anything.

**Detect.** `grep -n "^\s*assert " checker.py`; run the checker under `python -O` on a deliberately broken
certificate and see whether it still passes.

**Prevent.** Explicit checks: `if not condition: raise SystemExit("reason")`. Run the checker in the README
exactly as a reader will. Test it on at least one broken input that must fail.

## Vacuous theorem from an empty range

**What it looks like.** A theorem whose hypotheses nothing satisfies, so it holds trivially. Typical forms: an
extra hypothesis such as `n < 0` on a natural number; "for all n ≥ N" where N is beyond the range the
definitions make sense in; a bound about objects that may not exist, so every bound holds if the class is empty.

**Detect.** For every hypothesis set, try to exhibit an object that satisfies it. In Lean:
`example : ∃ n, Hyp n := ⟨_, by decide⟩`. If you cannot, the theorem may be vacuous.

**Prevent.** Non-vacuity witnesses in the repository, built with the proof (`skills/statement-check`). When a
bound might be vacuous for a reason nobody can rule out (the class could be empty), say so in the first
paragraph of the README and, if possible, prove the implication in Lean so the reader sees it.

## Statement drift between informal and Lean

**What it looks like.** The Lean theorem is proved, and it is not the problem: a quantifier moved, a strict
inequality became non-strict, a definition counts something slightly different, a parameter that the problem
fixes is allowed to grow.

**Detect.** Two checks, both by a seat that has not seen any proof. A blind back-translation: give the seat only
the Lean statement and its definitions, ask for the theorem in plain words, and compare with the problem as the
catalogue states it. And a statement diff against the upstream formal statement, if one exists, as a reviewer aid.

**Prevent.** A kernel bridge: import the upstream declaration and prove `type_of% @Upstream.decl` from your
theorem. `tools/lean_gate.py --module Pkg.Main --theorem Pkg.Main.thm --bridge MOD:BRIDGE --bridge-target Upstream.decl`
builds it, replays it in the kernel, audits its axioms, checks in the kernel that the bridge's type is the
declaration's type, and checks that the bridge proof uses your theorem. Then nobody has to compare your
statement with upstream's by reading; whether upstream's statement means what the problem means is still read
by a person.

## Self-reported proofs that do not survive review

**What it looks like.** A seat reports "proved", with a confident write-up. When another seat tries to break it,
a large share of such reports fail: an explicit counterexample, a step off by a constant factor, a necessity
claim the author's own computation contradicts.

**Detect.** You cannot detect it from the report. That is the point.

**Prevent.** A seat's "proved" means "claimed". Every claim goes to a blind reviewer before anything builds on it
(`skills/blind-review`). The reviewer writes a verdict before reading anyone else's.

## Gaps hidden in a verifier's assumptions

**What it looks like.** A paper proves a theorem; a program verifies certificates for it; both look right. The
program silently relies on a property (a symmetry, an invariance under rescaling, a canonical form) that the
paper's proof establishes incorrectly or not at all.

**Detect.** Ask reviewers to list what the verifier assumes, not only what the paper proves, and to check each
assumption against the text.

**Prevent.** Reviewers from two families, blind, with that list as an explicit part of the task. When a gap is
found and repaired, the repair is reviewed line by line like the original.

## Shared trusted base mistaken for independence

**What it looks like.** "Two independent programs agree" when both use the same generator, the same reduction
from the same paper, the same isomorphism argument, or the same unverified table of bounds. If the shared part
is wrong, both are wrong together.

**Detect.** For each pair of programs, list every external tool, table and lemma they use. Anything on both lists
is shared.

**Prevent.** Write the shared trusted base next to the result (`trusted_base` in your results file, see
`templates/research/results.json`) and use the `computer-assisted-shared-tcb` label when it is large. Where
possible, re-run without the unverified part and report the coverage of that re-run separately.

## Corollaries presented as separate results

**What it looks like.** A results table with many rows, most of which follow from one theorem by arithmetic.
The table looks larger than the mathematics.

**Detect.** For each row, ask whether it has its own proof or is an instance of another row.

**Prevent.** One row per theorem; corollaries are listed under the theorem they follow from, with "follows from
Theorem X". The release checklist has a wording pass for this.

## Known theorems formalised as progress

**What it looks like.** Seat-hours go into Lean proofs of classical results that are attached to an open problem
as background. The proofs are correct and are not progress on the problem.

**Detect.** The prior-work search finds the result in a textbook or a paper decades old.

**Prevent.** The scope rule in chapter 1: formalising known theorems is fine as a contribution to a library, not
as a result on an open problem. Run the prior-work search before a seat starts, including for "just a lemma".

## State-space blowup

**What it looks like.** An enumeration settles small cases quickly, then the next case needs orders of magnitude
more states and the seats keep trying.

**Detect.** Before assigning seats to case k + 1, estimate its size from the growth between earlier cases.

**Prevent.** If the next case is out of reach, stop enumerating and look for a mathematical reduction instead;
progress past a blowup comes from mathematics, not from more CPU. The tractability rubric in chapter 1 scores this
up front.

## Unchecked claims used as foundations

**What it looks like.** Over several rounds, proving seats accumulate dozens of intermediate lemmas and transfer
steps across scattered notes. Later seats assume earlier claims are solid and build entire proof trees on top
of a lemma that fails at `n = 5`.

**Detect.** Inspect the dependency graph of claims: count how many premises have neither a passing small-case
script nor a blind review (`tools/lemma_map.py status`).

**Prevent.** Enforce `skills/check-first` (exact deterministic script + `--self-test` planted failure in the
same round) and `skills/lemma-map` (`tools/lemma_map.py check-premises`). Refuse any brief that depends on an
`unchecked`, `failed`, or `retired` premise.

## Late-crossover illusions

**What it looks like.** A conjectured inequality, monotonicity property, or structural pattern holds for all
small `n <= 12` (or all random small graphs) and leads a seat to invest hours trying to prove it, only for a
larger `n` or an extremal structured family to violate it beyond a threshold crossover.

**Detect.** Test candidate claims not only on tiny exhaustive ranges, but also on adversarial/structured
extremal families and the largest tractable `n` before committing long proving rounds.

**Prevent.** Require an explicit late-crossover note in `skills/new-pathways`, treat `checked:<range>` as
evidence rather than proof, and keep counterexample searches running beyond the small-`n` range.

## Uncalibrated searchers producing silent false negatives or bogus hits

**What it looks like.** A fast compiled or SAT/MILP counterexample searcher runs for hours and reports "no
counterexample found" (or reports a bogus hit) because of an inverted inequality, off-by-one vertex index, or
over-aggressive pruning rule.

**Detect.** Run the searcher on small cases with known exact answers and on a direction-aware planted violation
(tightening the bound or injecting a known violating object so the checker must flag it with a dedicated
violation exit code and structured output, then passing a restored positive control).

**Prevent.** Mandate a pre-run pruning review and calibration gate before any real hunt
(`skills/counterexample-hunt`, `skills/new-pathways` Track A): exact agreement on canonical witness bytes with
an independent reference checker (`tools/crosscheck.py`) on known small values AND passing a direction-aware
planted violation plus restored positive control.

## Naive clean-room rediscovery of known dead ends

**What it looks like.** To encourage "original thinking", a prompt strips out prior literature and renames
variables. The agent spends hours rediscovering classical methods or dead gadgets that failed decades ago
(while still implicitly recalling surface patterns).

**Detect.** Compare proposed routes against known obstructions from the literature and attempt log; notice
when "novel" ideas reproduce known barriers under new names.

**Prevent.** Use an informed **5-Line Banned-Graveyard Card** (`skills/new-pathways` Phase 1) listing the bare
statement, exact frontier, and named dead methods with their failure witnesses, and reject any candidate
pathway that does not explicitly explain which obstruction it bypasses and why.

## Transferred sign-off across diverging drafts

**What it looks like.** A blind review sign-off obtained on one revision is treated as covering a later repair or
a separate parallel draft whose files differ.

**Detect.** Compare the exact commit SHA or file digest recorded in every review against the release commit.

**Prevent.** Freeze every repair as a new revision, require independent families to converge on `no objection` on
the exact same frozen digest (`skills/blind-review`), and never transfer sign-off across diverging drafts.

## Unverified external citations

**What it looks like.** A proof invokes a theorem, constant, or range from a published paper with a misremembered
hypothesis, constant, or threshold.

**Detect.** Check every external theorem number, hypothesis, constant, and range directly against the published
source text before treating the step as established.

**Prevent.** Make source-text verification of every cited external theorem an explicit step of blind review
(`skills/blind-review`) before calling a proof complete.

## Unaudited intermediate lemmas from unrefereed preprints

**What it looks like.** A proof plugs in an intermediate explicit inequality or numerical table from an
unrefereed arXiv preprint monograph as a black-box dependency, inheriting a draft typo, sign flip, or scaling bug
that makes the bridge unsound or causes external reviewers to downgrade the result to conditional.

**Detect.** Inspect every external dependency's publication status and check GitHub for existing sorry-free Lean
formalizations of major external theorems (which often document and repair draft defects in preprint monographs).

**Prevent.** Never treat an unrefereed preprint's intermediate explicit inequalities as black-box gospel: audit
every cited intermediate lemma directly during `skills/blind-review`, search for existing sorry-free Lean
formalizations (`skills/prior-work-search`), and prefer routes that invoke only the universally accepted,
refereed headline theorem.

## Fixed-modulus asymptotic blowup in uniform bounds

**What it looks like.** An analytic or combinatorial inequality claimed to hold uniformly over all parameters
passes finite checks near the base threshold, yet diverges when a large asymptotic parameter (such as `N` or a
height parameter) grows while a resonant modulus stays fixed.

**Detect.** Sweep every claimed uniform inequality across several orders of magnitude of the asymptotic
parameter while pinning small and resonant moduli, before requesting blind review.

**Prevent.** Include asymptotic and fixed-modulus stress-fuzz probes in `skills/check-first` and record passing
regimes under `fuzz_checks` in `gate0_receipt.json` (`tools/packet_gate.py` checks manifest shape).

## Non-integer floor and ceiling edge failures

**What it looks like.** A prose inequality or case partition assumes an expression behaves like an integer
(for example substituting a continuous bound into a factorial or splitting a range at a non-integer endpoint),
failing at fractional edges such as `k + 0.5` or `k + 0.99` or dropping an odd singleton term near a floor
boundary.

**Detect.** Fuzz every stated inequality and range partition over non-integer boundary values (`k + 0.5`,
`k + 0.99`) and odd/even corner cases in Python.

**Prevent.** Mandate non-integer floor/ceiling edge fuzzing and step-function probes for 1D functional
inequalities in `skills/check-first` before freezing a proof packet.

## Scaling-factor double-multiplication in integer-scaled verifiers

**What it looks like.** An exact integer-scaled outward-interval verifier accidentally multiplies or divides by
the integer scale factor twice, silently comparing a tiny value (off by orders of magnitude) against a threshold
and printing `PASS` without anyone noticing.

**Detect.** Print human-readable floating-point approximations beside every integer-scaled bound and compare
them against the manuscript's constants; `tools/packet_gate.py lint-verifier` warns when a `SCALE`-multiplied
or divided verifier prints zero formatted numerical values.

**Prevent.** Require differential float-vs-interval cross-checking and code-generated manuscript constants
(`tools/packet_gate.py sync-constants` / `check-constants`) in `skills/check-first`.
