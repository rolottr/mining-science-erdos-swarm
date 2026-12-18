import ToyErdos.Defs

namespace ToyErdos

theorem toy_conjecture_holds : ToyStatement := by
  intro n
  induction n with
  | zero => rfl
  | succ k ih =>
    show 2 * (triangular k + (k + 1)) = (k + 1) * (k + 1 + 1)
    rw [Nat.mul_add, ih, Nat.mul_comm k (k + 1), Nat.mul_comm 2 (k + 1), ← Nat.mul_add]

end ToyErdos
