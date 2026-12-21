---
name: blind-review
description: 'Try to break a claimed proof (Lean or prose) as a reviewer from a different model family who has not seen the author''s verdict. Use before anyone builds on a result and before any release.'
---

# Blind review

> **Where the tools are.** Commands below are written from the root of a clone of this toolkit (`tools/...`).
> From another repository, use the clone's path: `python3 "$SWARM_TOOLS/NAME.py" ...`, with `SWARM_TOOLS` set
> to the clone's `tools` folder (`scripts/install_skills.sh` prints the line).

**Recommended tier and role:** tier 2 `reviewer` for routine claims, tier 3 `headline-reviewer` for a claim about to go public; always a model family other than the author's (`seat.py run --review-of RUN`).

## Set-up (for the coordinator)

- Pick a reviewer from a **different model family** than the author. For prose proofs without Lean, three model
  families can raise a result only to `claimed-ai-reviewed`; the word "proved" needs a human mathematician
  (docs/method/02).
- **Common blind review packet** (identical across `skills/blind-review`, `skills/lemma-map`, and
  `prompts/blind-second-attempt.md`). Give the reviewer pinned copies of:
  1. the target statement and catalogue wording (at a pinned commit);
  2. all definitions used;
  3. the proof or program source (at a pinned commit);
  4. the small-case `skills/check-first` script and output (or search/calibration record);
  5. the `skills/lean-gate` and bridge evidence (for Lean results) or `tools/crosscheck.py` output and shared
     trusted base (for computer-assisted results);
  6. the `skills/lemma-map` dependency snapshot for the claim's premises with earned and derived statuses
     (`tools/lemma_map.py status`);
  7. the dated prior-work table (`research/prior_work/N.md`).
  **Do not** give: the author's verdict, summaries ("all checks pass"), other reviews, or narrative chat history.
- Time box: 1 to 3 hours. Brief template: `prompts/blind-second-attempt.md`.

## Steps (for the reviewer)

1. **Write your own verdict first.** Before reading anything beyond the inputs, read the statement and proof and
   write a first verdict into your review file, committed or saved with a timestamp. This keeps the review blind
   even if you later read other material.
2. **Attack in this order:**
   - Is the statement what the problem asks? Is it vacuous? (see `statement-check`)
   - Find the step that carries the weight. Check it line by line.
   - Look for hidden assumptions in code: what does the checker or verifier assume that the paper does not prove?
     (A verifier can silently assume a symmetry that the proof never established.)
   - Try small cases by computation. A counterexample at n = 7 ends the discussion.
   - For computer-assisted parts: exact arithmetic? `assert` under `python -O`? What do the independent programs
     share?
3. **Classify every finding:** gap (repairable), error (false step), counterexample (false statement), wording
   (true but described as more), or cosmetic.
4. **Propose a repair** when you can, and check it as carefully as the original.
5. **Verify cited external results:** if the proof invokes an external theorem, constant, or numeric bound from a
   published paper, check the exact theorem number, hypotheses, constant, and range against the cited source
   rather than taking the author's summary on trust.

## Multi-round convergence and repair-review discipline

- **Freeze every revision:** when objections are raised, apply repairs on a new frozen revision (never mutating a
  reviewed revision in place) and re-run finite self-test checks plus cross-family blind review until independent
  families converge on `no objection` on the **exact same frozen commit or digest**.
- **Never transfer sign-off across diverging drafts:** a sign-off on one frozen packet covers that digest alone;
  a separate parallel draft whose files differ requires its own independent checks and review.

## Output

`reviews/<result>_<family>.md`:

```markdown
Reviewer: <seat>, <model family>. Date. Time spent.
Inputs read: <list with commits>
First verdict (before reading anything else): <text, timestamp>
Findings:
1. [gap|error|counterexample|wording|cosmetic] <where>: <what>. Repair: <...> (checked: yes/no)
Final verdict: no objection | objections above | statement false
What I did not check: <list>
```

"No objection" is not "correct". Say what you did not check.

## With Orca / without Orca

With Orca, start the reviewer as a new worker with `--agent` set to another family and only the review brief;
do not link it to the author's chat. Without Orca, `tools/seat.py run --role reviewer --review-of <author's run>` with a fresh
workdir; `--review-of` refuses a reviewer of the author's family.
