/-
Stand-in for an upstream statement file, written the way formal-conjectures states open problems:
the statement is a theorem whose proof is `sorry`. The gate does not scan upstream code (this in-tree folder
is named with `--upstream-prefix ToyUpstream`); the axiom audit of the bridge theorem shows that the proof
does not use this `sorry`.
-/
namespace ToyUpstream

/-- The n-th triangular number 0 + 1 + ... + n. -/
def triangular : Nat → Nat
  | 0 => 0
  | n + 1 => triangular n + (n + 1)

/-- Toy "open problem": twice the n-th triangular number is n (n + 1). -/
theorem toy_conjecture : ∀ n : Nat, 2 * triangular n = n * (n + 1) := by
  sorry

end ToyUpstream
