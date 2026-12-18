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
theorem. `tools/lean_gate.py --theorem THM --bridge MOD:BRIDGE --bridge-target Upstream.decl` builds it, replays
it in the kernel, audits its axioms, checks in the kernel that the bridge's type is the declaration's type, and
checks that the bridge proof uses your theorem. Then nobody has to compare your statement with upstream's by
reading; whether upstream's statement means what the problem means is still read by a person.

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
