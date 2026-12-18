/-
Copyright the contributors of this file.
Licensed under the Apache License, Version 2.0 (see LICENSE in this folder). This template restates
nothing from formal-conjectures itself, but files made from it import and quote formal-conjectures
declarations, which are Apache-2.0; keep this licence and the NOTICE with them.
-/
-- Replace the two imports: the pinned upstream file, and the module with your main theorem.
import FormalConjectures.ErdosProblems.N   -- upstream statement, pinned to a commit in lake-manifest.json
import MyProject.Main                       -- your main theorem

/-!
# Kernel-checked statement fidelity

`matches_upstream` has as its type the upstream declaration's own statement (`type_of%` reads it), and its
proof uses your theorem. The gate below does not trust this file's syntax: it replays the module in the
kernel, audits the axioms out of band (only `propext`, `Classical.choice` and `Quot.sound` are allowed), and
compares the type of `matches_upstream` with the type of the upstream theorem by name, in the kernel. If it
passes, your result proves the upstream statement, with the upstream definitions. No text comparison is
involved.

Upstream open statements in formal-conjectures are written `theorem ... := by sorry`, so the upstream
declaration itself depends on `sorryAx`; that does not matter here, because only its *type* is used.

Check it with:

    python3 tools/lean_gate.py --root . --module MyProject.Main --theorem MyProject.main_theorem \
      --bridge MyProject.UpstreamCheck:MyProject.UpstreamCheck.matches_upstream \
      --bridge-target Upstream.Namespace.erdos_N [--upstream-prefix Upstream]   # the prefix only for a vendored copy

For a variant or a part of a problem, point `type_of%` at that declaration (for example
`Upstream.Namespace.erdos_N.variants.some_variant`), and say in the README which declaration the bridge targets.
For a disproof, prove `theorem refutes_upstream : ¬ type_of% @Upstream.Namespace.erdos_N` instead, gate it with
`--bridge-refutes`, and say so in the README. (Some upstream files state the answer with `answer(True)` or `answer(False)`; then the bridge
targets that declaration as written.)
-/
namespace MyProject.UpstreamCheck

/-- If you restated an upstream definition, prove the two agree. Delete if you use upstream's directly. -/
theorem defs_agree : ∀ n, MyProject.myDef n = Upstream.Namespace.theirDef n := by
  sorry -- replace: usually `rfl`, `funext`, or an induction

theorem matches_upstream : type_of% @Upstream.Namespace.erdos_N := by
  -- Typical shape: introduce the upstream binders, rewrite upstream definitions into ours with
  -- `defs_agree`, then apply the main theorem.
  sorry -- replace with the proof; the lean gate fails while any `sorry` remains

end MyProject.UpstreamCheck
