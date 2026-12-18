/-
The project's restatement of the upstream definitions (what result repositories ship as Challenge/Definitions).
A text check can only say these look the same; ToyErdos/UpstreamCheck.lean proves it in the kernel.
-/
namespace ToyErdos

def triangular : Nat → Nat
  | 0 => 0
  | n + 1 => triangular n + (n + 1)

/-- The statement to prove, in the project's own namespace. -/
def ToyStatement : Prop := ∀ n : Nat, 2 * triangular n = n * (n + 1)

end ToyErdos
