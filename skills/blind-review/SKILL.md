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
- Give the reviewer: the statement, the proof (or the Lean files plus the gate output), the definitions, and the
  dated prior-work table. **Do not** give: the author's verdict, summaries ("all checks pass"), other reviews.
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
