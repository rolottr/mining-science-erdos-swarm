module

public import Init

/-!
Solution template for formal-proof registries.
In a real repository, replace `public import Init` with `public import MyProject` and prove
`main_theorem` by calling the internal backing theorem `main_theorem_thm`.
-/

@[expose] public section

namespace MyProject

/-- Replace with the exact problem definition(s) imported from your project module. -/
def target_property (n : Nat) : Prop := n = n

/-- Replace the proof body with `main_theorem_thm n` once imported from your proof module. -/
theorem main_theorem (n : Nat) : target_property n :=
  rfl

end MyProject
