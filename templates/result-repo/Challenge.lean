module

public import Init

/-!
High-trust Challenge template for formal-proof registries.
Replace imports with only the high-trust libraries (e.g. Mathlib modules) needed by the
restated definitions and theorem statements; never import project proof modules here.
-/

@[expose] public section

namespace MyProject

/-- Replace with the exact problem definition(s) reached by `main_theorem`. -/
def target_property (n : Nat) : Prop := n = n

/-- Replace with the exact headline theorem statement proved in `Solution.lean`. -/
theorem main_theorem (n : Nat) : target_property n := by
  sorry

end MyProject
