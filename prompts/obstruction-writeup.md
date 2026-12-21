# Obstruction note

**Recommended tier and role:** the seat that stops writes it, at its own tier; a tier-1 `scribe` may tidy it.

You are stopping a route or parking a problem. Write down why, so that no other seat repeats it. An obstruction
note is a result. Use this file as a **read-only template** — never overwrite `prompts/obstruction-writeup.md`.

## Write `research/obstructions/<problem>.md`

(For an individual retired route on an active problem, append a section to `research/obstructions/<problem>.md`
or write `research/obstructions/<problem>_<route>.md` and link it from `research/obstructions/<problem>.md`.)

```markdown
# Obstruction: <route> for <problem / sub-goal>

Date, seat, model family, seat-hours spent.

## The route
<What was tried, in three sentences, with the key lemma it needed.>

## Why it fails
<The structural reason. The smallest explicit example that defeats it, with a way to check it (a script, a
Lean `example`, a hand computation).>

## What would have to be true for it to work
<The missing statement, as precisely as possible. Is it at least as hard as the open problem? Known in the
literature as a barrier? Cite if so.>

## Evidence
<Files, commands, outputs. Attempt-log rows added.>

## What is still worth trying
<Zero to three lines. "Nothing on this route" is a valid answer.>
```

Then add one attempt-log row with result `refuted` or `open` and `--kept no`, pointing at the note.

## Before finishing

Commit your deliverables, scripts, notes, and attempt-log rows on your private branch and report the commit SHA
(never put private material or local paths into public repositories). Leave the worktree and review packets intact
for collection; the coordinator removes idle worktrees and disposable build files only after merge/archive and
completed reviews.
