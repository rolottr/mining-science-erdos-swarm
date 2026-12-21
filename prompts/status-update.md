# Status update

**Recommended tier and role:** tier 1 `scribe` drafts it from the run folders and the usage report; the tier-3 `coordinator` adds decisions and recommendations.

For the coordinator. The reader is a person with limited time who is responsible for the run. Send this on
the schedule they chose, and also at once when something below changes the plan.

## Format

```markdown
<Date, time.> <One sentence: the most important thing since the last update.>

Results
- <problem>: <what changed>. Checked by: <Lean gate / two programs / one review / nobody yet>. Status: claimed |
  checked | released (link).

Blocked or at risk
- <what>, <why>, <what you recommend>.

Cost
- <seat-hours or estimated cost since last update>; <budget left by provider>; <anything about to run out>.

Decisions needed
- <question>, <options>, <recommendation>. (Or: none.)

Next
- <what happens until the next update>.
```

## Rules

- In words. No internal labels or codes; if a label is unavoidable, explain it once.
- Say "claimed" until a result has passed its gates. Say who checked what.
- Short. If it does not fit on one screen, it is too long.
- Ask before: any registry entry, upstream pull request, public post, spending beyond the agreed budget,
  dropping a target the reader chose.

## Before finishing

Commit your deliverables, scripts, notes, and attempt-log rows on your private branch and report the commit SHA
(never put private material or local paths into public repositories). Leave the worktree and review packets intact
for collection; the coordinator removes idle worktrees and disposable build files only after merge/archive and
completed reviews.
