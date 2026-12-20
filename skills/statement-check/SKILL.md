---
name: statement-check
description: 'Check that a Lean statement says what the open problem says and is not vacuous, before anyone tries to prove it. Uses a kernel bridge to the upstream declaration when one exists, non-vacuity witnesses, and a blind back-translation into English.'
---

# Statement check

> **Where the tools are.** Commands below are written from the root of a clone of this toolkit (`tools/...`).
> From another repository, use the clone's path: `python3 "$SWARM_TOOLS/NAME.py" ...`, with `SWARM_TOOLS` set
> to the clone's `tools` folder (`scripts/install_skills.sh` prints the line).

**Recommended tier and role:** tier 2 `statement-checker`, a seat that has not seen the proof; tier 3 for the final check before release.

Do this with a seat that has **not** seen any proof or proof attempt for this statement.

## Inputs

- The project's Lean statement and every definition it uses.
- The upstream declaration (formal-conjectures file and declaration name, pinned to a commit), if one exists.
- The problem text from the catalogue (erdosproblems.com or the paper).

## Steps

1. **Kernel bridge (if there is an upstream declaration).** Copy `templates/lean-upstream-bridge/UpstreamCheck.lean`
   into the project, point it at the upstream declaration and at the project's theorem, and prove
   `theorem matches_upstream : type_of% @Upstream.name := ...`. Usually this needs a small lemma that the
   project's definitions agree with upstream's. Before the main theorem is proved, `sorry` the proof of the main
   theorem only, so that the bridge's own step (project statement ⇒ upstream statement) is checked first.
   Pass at this stage: `lake build Pkg.UpstreamCheck` succeeds, and the only `sorry` is the main theorem's
   proof. The gate is expected to FAIL now (the `sorry` shows in the scan and the axiom audit); that is not a
   broken bridge. Never prove the bridge directly from upstream's side instead: the gate fails a bridge whose
   proof does not use the project's theorem. Once the main theorem is proved,
   `lean_gate.py --module Pkg.Main --theorem Pkg.Main.thm --bridge MOD:BRIDGE --bridge-target Upstream.erdos_N`
   must print `statement fidelity: kernel-checked`.

2. **No upstream declaration?** Then fidelity is text-checked at best. Write down who compared what, and label the
   result `upstream-text-checked` or `own-formulation`.

3. **Non-vacuity witnesses.** For every hypothesis of the main theorem, prove in Lean that some object satisfies
   all of them together (`example : ∃ x, H₁ x ∧ H₂ x := ⟨..., by decide⟩` or a hand construction). For every
   definition, check one or two small values by `decide` or `rfl` against a hand computation. Put these in a
   `Witnesses.lean` (see `examples/toy-lean/ToyErdos/Witnesses.lean`).
   If the hypotheses can only be satisfied when the open problem has a particular answer (for example, bounds about objects that exist only if the answer is no), say so in
   the statement's docstring and in the README's first paragraph.

4. **Blind back-translation.** Give a second fresh seat only the Lean statement and definitions (no problem text, no
   file names that reveal the problem). Ask: "State this theorem in plain mathematical English, with every
   quantifier and hypothesis. Then say what would make it trivially true." Compare its answer with the catalogue
   text, sentence by sentence.

5. **Text diff, as an aid.** `lean_gate.py --root . --module Pkg.Main --no-build --upstream FILE --upstream-name NAME --ours-name NAME` prints a
   normalised diff of hypotheses and conclusion. Use it to find where to look; it is not evidence of equivalence.

## Output

`research/statement_checks/<name>.md`:

```markdown
Statement: <Lean name> at <commit>
Upstream: <declaration> at <commit> | none
Fidelity: kernel-checked (bridge <module>) | text-checked by <seat, family> | own formulation
Witnesses: <file>, <what each shows>
Back-translation (by <seat, family>): <text>
Differences from the catalogue text: <list, or none>
Verdict: ready to prove | fix the statement: <...>
```

## With Orca / without Orca

The same. With Orca, start the two fresh seats as separate workers on the same item so neither sees the other's
output; without, run `tools/seat.py run` twice with separate briefs and workdirs.
