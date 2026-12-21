# Prompts

Brief templates for seats. They are short on purpose: the procedures live in `skills/`, and a brief points to
the skill instead of repeating it. Fill the `<...>` fields; delete what does not apply.

| Prompt | For | Tier and role |
|---|---|---|
| `proving-seat-round.md` | a proving seat, one round on one sub-goal | 3 `prover`; 2 `lean-grinder` once the route is fixed |
| `new-pathways-session.md` | dual-track discovery (calibrated witness funnel or obstruction-breaking synthesis) | 3 `prover`, 2 `checker` |
| `blind-second-attempt.md` | a reviewer from another model family | 2 `reviewer`; 3 `headline-reviewer` before going public |
| `catalogue-sweep.md` | screening many problems cheaply for tractability | 1 `triage` |
| `obstruction-writeup.md` | a seat that stops, to record why a route fails | the stopping seat's own tier |
| `status-update.md` | the coordinator's report to the person responsible for the run | 1 `scribe` drafts, 3 `coordinator` decides |

Tiers and roles are defined in `docs/method/03-seats-and-budget.md` and in `swarm.example.json`.

Include this standard handoff block in every worker brief (including custom briefs):

```markdown
## Before finishing

Commit your deliverables, scripts, notes, and attempt-log rows on your private branch and report the commit SHA
(never put private material or local paths into public repositories). Leave the worktree and review packets intact
for collection; the coordinator removes idle worktrees and disposable build files only after merge/archive and
completed reviews.
```

## A weak brief and a strong one

The pair below is a made-up example. "Problem P" is an invented statement about two invented functions:
f(n) ≤ 2·g(n) for every n. It shows the changes that matter most for cost and for what a reader can trust.

### Weak

> You are Seat 3, a world-class mathematician. Your mission is to make decisive progress on Problem P under the
> lab's charter. Read the notes in the other seat's folder. Consider the difference D(n) = f(n) − 2·g(n) and try to bound
> it by a counting argument; this is clearly the right route. Write a Lean file with the statement and a
> proof. At the end, report `VIABLE: YES` or `VIABLE: NO` (be brutally honest). Keep checking the board every few
> minutes for new instructions.

What is wrong with it:

- **No closing line.** "Decisive progress" has no finish line, so any output counts.
- **Self-grading.** `VIABLE: YES/NO` asks the author to judge its own work; authors say YES more often than review
  supports. Ask for evidence and let a reviewer judge.
- **Anchoring.** A paragraph of suggested mathematics steers the seat onto the coordinator's idea. Give the known
  obstructions and let the seat choose the route.
- **Text-checked statement.** "Write a Lean file with the statement" invites statement drift. Ask for a kernel
  bridge to the upstream declaration.
- **Coupling.** Reading another seat's working folder couples the two seats; give copies or a pinned commit.
- **Polling.** "Keep checking the board" makes the seat re-read its whole context every few minutes.
- **No budget, no stop rule, no attempt log.**

### Strong

```markdown
Closing line: Close Upstream.problem_P for every n ≤ 1000. Success leaves n > 1000 open.
Known: research/prior_work/P.md (dated today); rows from `tools/attempts.py show --file research/attempts.tsv --problem P`; obstructions:
the greedy construction fails at n = 7 (f(7) = 5, g(7) = 2).
Sub-goal: a lemma L such that (a) L → the statement is proved in Lean against the upstream declaration through
the bridge, and (b) L survives `skills/counterexample-hunt` on n ≤ 50.
Check: `lean_gate.py ... --bridge ... --bridge-target Upstream.problem_P` prints RESULT: PASS; the search record.
Stop: two failures for the same structural reason, or 3 seat-hours. Then `prompts/obstruction-writeup.md`.
Output: research/P/<name>.md with L, the Lean files, the search record, and attempt-log rows.
Do not grade your own result: list what is proved, what is tested, what is assumed.
```

For the reviewer of that work, use `blind-second-attempt.md`: it gives the statement and the proof but not the
author's verdict, allows four outcomes (holds, counterexample, gap, wording), and asks what was not checked.
