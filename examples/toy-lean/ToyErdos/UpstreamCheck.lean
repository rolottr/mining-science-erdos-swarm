import ToyUpstream.Problem
import ToyErdos.Solution

/-!
Kernel-checked statement fidelity. The type of `matches_upstream` is the upstream statement itself
(`type_of%` reads it from the upstream theorem), and its proof is the project's theorem. The gate replays
this module in the kernel, audits its axioms out of band, and compares the type of `matches_upstream` with
the type of `ToyUpstream.toy_conjecture` by name, in the kernel. If that passes, the project's theorem proves
the upstream statement, including the upstream definitions (here `ToyUpstream.triangular`). No text
comparison is involved.
-/
namespace ToyErdos.UpstreamCheck

/-- The restated definition agrees with the upstream one. -/
theorem triangular_eq : ∀ n, ToyErdos.triangular n = ToyUpstream.triangular n := by
  intro n
  induction n with
  | zero => rfl
  | succ k ih => simp only [ToyErdos.triangular, ToyUpstream.triangular, ih]

theorem matches_upstream : type_of% @ToyUpstream.toy_conjecture := by
  intro n
  rw [← triangular_eq]
  exact ToyErdos.toy_conjecture_holds n

end ToyErdos.UpstreamCheck
