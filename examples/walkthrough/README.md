# Walkthrough: one target, end to end

This walkthrough takes the toy problem in `examples/toy-lean` through every stage of the pipeline. The toy
"open problem" is `ToyUpstream.toy_conjecture`: twice the n-th triangular number is n (n + 1). It is not open,
of course; it stands in for an upstream declaration written `:= by sorry`, the way formal-conjectures states open
problems. Steps that need the network write `N` for the problem number; replace it with your own target.

Commands run from the repository root. Steps 3 to 7 work offline; steps 5 and 6 need Lean 4.37.0 (`lake`) on PATH
for the full check and fall back to a scan without it.

## 1. Write the closing line and the sub-goal

```markdown
Closing line: Prove ToyUpstream.toy_conjecture exactly as stated upstream. Success leaves nothing open.
Sub-goal: a Lean proof that `tools/lean_gate.py` passes with a kernel bridge to ToyUpstream.toy_conjecture.
```

If success would leave the open statement unchanged, this is a partial-result task; say so in the brief
(`docs/method/01-pipeline-and-targets.md`).

## 2. Search before you prove

```sh
python3 tools/prior_work.py N --title "triangular numbers" \
  --save research/prior_work/N.json --out research/prior_work/N.md
```

Read the hits that could overlap, write one line per hit, and record a verdict (open, partial, claimed or settled)
under the table, as `skills/prior-work-search` describes. A settled or claimed target is dropped or narrowed here,
before any seat time is spent.

## 3. Check the statement before proving it

A seat that has not seen any proof:

- reads `examples/toy-lean/ToyErdos/Defs.lean` and writes the statement in plain words (blind back-translation);
  compares that with the catalogue's wording;
- checks the non-vacuity witnesses in `ToyErdos/Witnesses.lean`: a small instance holds (`2 * triangular 4 = 4 * 5`)
  and a near miss (`n * n`) is false, so the statement is not empty or trivially true.

Procedure: `skills/statement-check`.

## 4. Run seats with a brief and an attempt log

```sh
cp swarm.example.json swarm.json
mkdir -p research wt/prover-1
cp templates/research/attempts.tsv research/attempts.tsv
python3 tools/attempts.py show --file research/attempts.tsv --problem N --all  # read before every attempt
python3 tools/usage_guard.py guard --role try                                 # 0 ok, 1 start nothing new, 2 stop
cp prompts/proving-seat-round.md brief.md                                     # fill in the closing line and sub-goal
python3 tools/seat.py run --role try --name prover-1 --brief brief.md --workdir wt/prover-1 --detach
python3 tools/seat.py wait prover-1                                           # one blocking call, never a polling loop
python3 tools/attempts.py add --file research/attempts.tsv --problem N --seat prover-1 --family mock \
  --hypothesis "induction on n" --ran "seat.py run prover-1" --result partial --kept no --evidence runs/prover-1/result.md
```

Replace `mock` with a real provider once its command is set in `swarm.json`. `make demo` runs three scripted
provers (one leaves a `sorry`, one proves a vacuous statement, one is correct) and a reviewer through these steps.

## 5. Gate the proof

```sh
python3 tools/lean_gate.py --root examples/toy-lean --module ToyErdos.Solution \
  --theorem ToyErdos.toy_conjecture_holds \
  --bridge ToyErdos.UpstreamCheck:ToyErdos.UpstreamCheck.matches_upstream \
  --bridge-target ToyUpstream.toy_conjecture --upstream-prefix ToyUpstream \
  --upstream examples/toy-lean/upstream/ToyUpstream/Problem.lean --upstream-name toy_conjecture --ours-name ToyStatement
```

`RESULT: PASS` needs: a clean build, a kernel replay of every local module (`leanchecker`), an out-of-band axiom
audit with standard axioms only, and a bridge theorem whose type the kernel finds equal to the type of the
upstream theorem `ToyUpstream.toy_conjecture` (`--upstream-prefix ToyUpstream` says that this in-tree folder is
the upstream, not the project). Before those, a source scan (a pre-filter) fails on banned constructs and flags
metaprogramming for a person. The printed text diff of the two statements is a reviewer aid, not evidence.
`make lean-toy` runs the same command without the text diff.

## 6. Review blind, from another model family

Give a reviewer from a family other than the author's the statement, the proof and the gate output, but not the
author's verdict (`prompts/blind-second-attempt.md`, `skills/blind-review`). Its outcomes: holds, counterexample,
gap, or wording. Until then the result is "claimed".

## 7. Label the result

```json
{"checked_by": "lean", "settles": "upstream-kernel-checked", "novelty": "not-new"}
```

Labels are defined in `docs/method/02-verification-and-evidence.md`. Keep a results list from
`templates/research/results.json` and check it with `python3 scripts/lint_docs.py --results FILE`.

## 8. Search again before you publish

```sh
python3 tools/prior_work.py --recheck research/prior_work/N.json \
  --save-pending research/prior_work/N-pending.json --out research/prior_work/N-recheck.md   # exit 3: read new hits
python3 tools/prior_work.py --accept research/prior_work/N-pending.json --into research/prior_work/N.json  # promote exact reviewed file
python3 tools/release_check.py prior-work research/prior_work/N.json --problem N
```

## 9. Release

Copy `templates/result-repo/` into a new repository, fill in the README (start with what is not claimed), and work
through `skills/release-checklist`. `release_check.py decls` and `release_check.py clone` both take
`--prior-work research/prior_work/N.json --problem N` and refuse a stale or incomplete search, or one for
another problem. `decls` needs Lean: it builds both tags and compares the elaborated declarations. A human submits anything that leaves the
repository: registry entries, upstream pull requests, emails to site maintainers (`NORMS.md`).
