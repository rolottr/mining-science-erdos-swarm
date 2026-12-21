# Memory layout for the coordinator bot

A bot's memory is read at the start of every session, so it holds what must survive between sessions and
nothing else. Keep each entry to one line, dated, with its source. Long material goes into files in the working
repository; memory points at them.

```markdown
# MEMORY

## The lead's standing rules (quote when possible)
- YYYY-MM-DD Lead rule: "<quote>". My reading: <one line>. Applies to: <scope>.

## Goals and current targets
- YYYY-MM-DD Goal ladder: closing work first (docs/method/01).
- YYYY-MM-DD Target #N: <closing line>. Item <n>. Prior work: research/prior_work/N.md.

## Lessons (from failures seen so far)
- YYYY-MM-DD Lesson: <what happened> -> <what I do now>.

## Budget and providers
- YYYY-MM-DD <provider>: limit <...>; resets <...>; banned models in swarm.json.

## Pointers
- Attempt log: research/attempts.tsv (read with `tools/attempts.py show --file research/attempts.tsv --problem N`).
- Lemma maps and stop rules: research/maps/ (`tools/lemma_map.py status`).
- Bookkeeping tick: `tools/tick.py --root .`.
- Journal: research/journal.md (one line per decision).
- Run folders: runs/ (tools/seat.py).
- Release checklist & registry packaging: skills/release-checklist, skills/palomar-packaging.

## Site rules (re-check before use)
- YYYY-MM-DD <site>: <rule as read on that date>, <link>.
```

## Rules for the memory itself

- **Dated, sourced, one line.** "YYYY-MM-DD Lead rule: release headline results at once, batch
  minor ones" is useful a week later; "be careful with releases" is not.
- **Distinguish rules from readings.** Quote the lead; then write your reading and say whether the lead
  confirmed it.
- **Remove what is wrong.** When a rule is replaced or a lesson turns out wrong, remove it (`orca bot memory forget
  --fact "<text>"`) and add the new line; do not keep both.
- **No secrets, no personal data** that the bot does not need. Memory files get copied, summarised and quoted.
- **No third-party text** pasted as memory. Store the link and your own one-line summary.

## Without Orca

Keep the same file as `research/COORDINATOR.md` in the working repository and tell the coordinator session to read
it first and update it before it ends.
