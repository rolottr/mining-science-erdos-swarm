import ToyErdos.Defs

/-!
Non-vacuity and boundary witnesses, kernel-checked. They show that the statement talks about
something real: a small instance holds, and a near-miss formula is false, so the statement is not
trivially true because of a typo (for example natural-number subtraction or a vacuous hypothesis).
-/
namespace ToyErdos.Witnesses

example : 2 * triangular 4 = 4 * 5 := by decide

/-- A near miss: n * n instead of n * (n + 1) fails already at n = 1. -/
example : ¬ (∀ n : Nat, 2 * triangular n = n * n) := fun h => by
  have := h 1
  revert this
  decide

end ToyErdos.Witnesses
