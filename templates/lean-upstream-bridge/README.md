# Lean upstream bridge (template)

`UpstreamCheck.lean` proves that your theorem implies the upstream open statement, by giving a theorem whose type
*is* the upstream declaration's type (`type_of% @Upstream.name`). When the gate passes it (kernel replay,
axiom audit, and a kernel comparison of the two types by name), the Lean result is the upstream statement as
upstream wrote it: nobody has to compare the two statements by reading. Whether the upstream statement says
what the problem says is still read by a person. See `docs/method/02-verification-and-evidence.md`,
sections 1 to 3.

A working miniature, without Mathlib: `examples/toy-lean/ToyErdos/UpstreamCheck.lean` (`make lean-toy`).

## Use

1. Add formal-conjectures as a dependency of your Lake project, pinned to a commit (the gate checks that the
   package is at the pinned revision with no local edits). Vendoring the one upstream file you need into your
   tree also works (keep its licence header), but then nothing pins it: pass its module prefix with
   `--upstream-prefix`, and expect a reviewer to compare it with the upstream commit. If the toolchains differ,
   build the bridge in a scratch copy that pins upstream's toolchain, and record both versions.
2. Copy `UpstreamCheck.lean` into your project as `MyProject/UpstreamCheck.lean`; replace the imports and names.
3. Prove `defs_agree` for every definition you restated, then `matches_upstream`.
4. Run the gate with `--bridge MyProject.UpstreamCheck:MyProject.UpstreamCheck.matches_upstream --bridge-target
   <the upstream declaration>`. The gate checks in the kernel that the bridge theorem's type is that
   declaration's type (or its negation, with `--bridge-refutes`), and that the target is an upstream theorem,
   not a definition and not one of your own modules.

## Licence

This folder is Apache-2.0 (see `LICENSE` and `NOTICE`), because files made from it import and restate
formal-conjectures declarations, which are Apache-2.0. Keep both files with anything you make from it.
