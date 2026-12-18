# <Title: what is proved, in words> (Erdős Problem #<N>)

**Version <X.Y.Z>. Preliminary:** <which checks were done (gate, statement check by whom, reviews by which
families) and which were not (wording review, human review)>.

<One paragraph: the theorem in words.> <One sentence: what this does not prove, if a reader might assume it,
e.g. "The problem is open. This repository proves it only for ...".>

## The problem

<The problem as the catalogue states it, with a link to erdosproblems.com/<N> and to the upstream declaration
in google-deepmind/formal-conjectures pinned to a commit.>

## The theorem

> Theorem. <statement in words>

```lean
theorem <name> : <statement> := ...
```

Statement fidelity: <kernel-checked by `UpstreamCheck.lean` against `<upstream declaration>` at `<commit>` |
text-checked by <seat, model family> on <date> | the authors' own formulation; its link to the problem is ...>.

Non-vacuity: <what `Witnesses.lean` shows>.

## Evidence

| Part | Checked by | Settles | Novelty (as far as found on <date>) |
|---|---|---|---|
| <theorem or range> | <lean / computer-assisted-independent / computer-assisted-shared-tcb / claimed-ai-reviewed / claimed> | <upstream-kernel-checked / upstream-text-checked / upstream-range / named-special-case / own-formulation> | <original-unclaimed / first-formalization / independent-confirmation / known-proof-formalization / not-new> |

Labels are defined in <link to docs/method/02-verification-and-evidence.md of mining-science-erdos-swarm or your own copy>.
For computer-assisted parts, the trusted base: <generator, compilers, shared reductions, unverified tables>.

## What is not claimed

- <The problem is open / the general case is open.>
- <Ranges or cases not covered.>
- <Steps that are paper proofs only, or rest on unverified parts.>

## Prior work

Searched on <YYYY-MM-DD> in: <sources>; rechecked on the release day (saved search: `research/prior_work/<N>.json`).
This is not a complete literature search.

- <Citation>. <What it claims, in its own words>. <How it relates to this result.>

## How to verify

```sh
./verify.sh
```

verify.sh builds the project, replays every module in the kernel (leanchecker), audits the axioms and checks
the bridge with scripts/GateAudit.lean (modules loaded as data, bridge by kernel definitional equality), runs a
source scan as a pre-filter, and runs the witness scripts. It does not check that the upstream statement says
what the problem says. verify.sh is part of this repository; an independent check uses its own copy of the
tools. <Toolchain and Mathlib versions.>

## AI involvement

<Which model families did what (proof search, Lean, programs, reviews), and which checks were done by people.
Say "no human review" if there was none.>

## Citation

See `CITATION.cff`.

## Licence

<Licence of the code and Lean files; licence and NOTICE of any upstream material restated.>
Contact: open an issue in this repository, or <your email>.
