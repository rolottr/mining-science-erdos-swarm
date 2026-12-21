---
name: stop-rule
description: 'Fix written stop criteria before a problem goes deep: what closes what, what counts as progress, when a line of attack is retired, dated or seat-hour checkpoints, immediate stops, and obstruction notes on parking. Use before a second proving round, whenever a problem holds multiple seats, and at every checkpoint.'
---

# Stop rule

> **Where the tools are.** Commands below are written from the root of a clone of this toolkit (`tools/...`).
> From another repository, use the clone's path: `python3 "$SWARM_TOOLS/NAME.py" ...`, with `SWARM_TOOLS` set
> to the clone's `tools` folder (`scripts/install_skills.sh` prints the line).

**Recommended tier and role:** the coordinator writes it; no proving seat is spent on it. Retiring an individual line of attack is the coordinator's call. Moving seats off a problem is the lead's call: the coordinator brings the checkpoint result and a recommendation.

Without a rule fixed in advance, a problem keeps seats as long as each round produces something that looks new. New reformulations, finite tables, and unchecked lemmas all look new. A written stop rule decides ahead of time which of them actually count.

## What the rule contains

Write `research/maps/<problem>_stop.md` (template: `templates/research/stop.md`), at most twenty lines:

1. **What closes what.** The exact target, and for each possible outcome whether it settles the upstream statement, a named special case, or only a by-product.
2. **What counts as progress.** Only one of:
   - a claim from the gap on `research/maps/<problem>_map.tsv` (`skills/lemma-map`) reaching `reviewed` (completed cross-family blind review) or `lean` (`RESULT: PASS`);
   - a viable route's transitive count of remaining claims below `reviewed` going down (verified by `tools/lemma_map.py status`);
   - an independently verified counterexample or witness passing `tools/crosscheck.py` with canonical witness bytes and per-condition verification.
   Nothing else counts: no new reformulation, no finite table alone, no claim still `unchecked` or provisional, no review merely sent out (a sent review is **pending**, not `reviewed`), and no empty initialized map.
3. **When a line of attack is retired or paused.** Two consecutive rounds ending on the same named open claim, or a failed small-case check followed by one failed repair, retires a line; a retired line reopens only with one sentence stating what mathematical mechanism is different this time (recorded in the retirement ledger). For **Margin-Dominance Pruning**, record the problem-specific scalar margin definition in `<problem>_stop.md` (or write `n/a — no scalar margin for this target shape; Margin-Dominance Pruning does not apply`); once a competing route clears both Gate 0 (`tools/packet_gate.py check`) and a fast-fail Gate 1 cross-family review with an order-of-magnitude wider verified margin than fragile backups, **pause** (do not delete) backup and hedging tracks while keeping their state. A route paused by dominance reopens automatically without a new-mechanism sentence if the dominant route fails review.
4. **Checkpoints.** Two or three checkpoints, each with a UTC date/hour or a seat-hour cap, the exact test applied, and the default action when the test fails (narrow scope, reduce seats, or park). Expiry takes precedence over pending reviews or provisional discovery candidates.
5. **Immediate stops.** An outside full proof or credible claim of the same statement; a finding that the statement was misread; a result passing cross-family blind review (two families for Lean closure prep, or three families plus human review for prose-only claims, shifting seats to Lean formalisation and release prep — enforce the **Lock-the-Win Rule** from `skills/new-pathways`, shipping the verified closure under its honest label first (`claimed`/`claimed-ai-reviewed` until `lean-gate` passes) through `skills/release-checklist`, and treating formalization of an unformalized external dependency as a follow-up campaign after release unless `release-checklist` refuses the label); or hitting a `new-pathways` programme kill switch with zero verified witnesses and zero independently verified gap-reducing reductions.

## Rules

- **Fix it before the checkpoint, not at it.** Never move a missed checkpoint silently. Only the lead changes the rule.
- **Sunk cost is not progress.** Seat-hours already spent never justify another round.
- **Parking is not failure.** A parked problem gets an obstruction note written to `research/obstructions/<problem>.md` (using `prompts/obstruction-writeup.md` as a read-only template: what was tried, where each line stopped, smallest counterexamples, what would reopen it) and attempt rows so later work starts from the frontier instead of repeating dead ends.
- **Read the lemma map at checkpoints, not narrative prose.** Run `python3 tools/lemma_map.py status research/maps/<problem>_map.tsv`. If no valid non-empty map exists, the checkpoint test fails by default.
- **One problem, one rule.** Special cases under the same problem share it.

## At each checkpoint

1. Run `python3 tools/lemma_map.py status research/maps/<problem>_map.tsv`: check which gap claims reached `reviewed` or `lean` since the last checkpoint (pending reviews do not count), and each viable route's transitive remaining unreviewed count then and now.
2. Refresh prior work (`skills/prior-work-search`) so an outside closure is not missed.
3. Apply the written test. Report in plain words: what moved, what did not, the default action, and your recommendation.
4. Log one attempt row (`tools/attempts.py add`) with the checkpoint, test result, and decision.

## Output

`research/maps/<problem>_stop.md`; at each checkpoint, one attempt row and one plain-word decision put to the lead; on parking, `research/obstructions/<problem>.md`.

## With Orca / without Orca

The same in both. Attach the stop-rule path to the problem's work item or issue and apply it at every scheduled checkpoint.
