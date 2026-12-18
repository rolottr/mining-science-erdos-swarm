# Toy Lean project (core Lean, no Mathlib)

A miniature of a real result repository, small enough to build in seconds: an "upstream" open statement written
the way formal-conjectures writes them (`:= by sorry`), the project's definitions and proof, a kernel bridge that proves the
upstream statement from ours, and non-vacuity witnesses.

| File | Role |
|---|---|
| `upstream/ToyUpstream/Problem.lean` | the upstream statement, `theorem toy_conjecture : ∀ n, 2 * triangular n = n * (n + 1) := by sorry` |
| `ToyErdos/Defs.lean` | the restated definition and statement |
| `ToyErdos/Solution.lean` | the proof |
| `ToyErdos/UpstreamCheck.lean` | the bridge: `theorem matches_upstream : type_of% @ToyUpstream.toy_conjecture` |
| `ToyErdos/Witnesses.lean` | small values checked by `decide` |

Run `make lean-toy` (needs `lake` for Lean 4.37.0 on PATH) or `make demo` (runs with or without Lean).
