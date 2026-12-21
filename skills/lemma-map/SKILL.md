---
name: lemma-map
description: 'Maintain a one-page per-problem dependency ledger tracking every claim on the route to the target, its earned status, and weakest-premise derived status. Use when a problem has more than one proving round, before writing any brief that builds on earlier claims, and at every stop-rule checkpoint.'
---

# Lemma map

> **Where the tools are.** Commands below are written from the root of a clone of this toolkit (`tools/...`).
> From another repository, use the clone's path: `python3 "$SWARM_TOOLS/NAME.py" ...`, with `SWARM_TOOLS` set
> to the clone's `tools` folder (`scripts/install_skills.sh` prints the line).

**Recommended tier and role:** the coordinator or a tier-1 `scribe` maintains the map; validation, cycle detection, and weakest-premise derived status are tier 0 (`tools/lemma_map.py`). No proving seat is spent on bookkeeping.

After a few rounds, a problem's notes hold dozens of claims at different levels of trust across many files. Without one dependency ledger, seats build on unchecked claims and nobody can tell how many unreviewed steps separate a route from the target.

## The two files

`research/maps/<problem>_map.tsv` (template: `templates/research/map.tsv`), one row per claim:

| Column | Content |
|---|---|
| `id` | short stable label (`L1`, `L2`, `T` for the target) |
| `claim` | one line a program or referee can test, quantifiers explicit |
| `status` | `lean` · `reviewed` · `checked:<range>` · `unchecked` · `failed:<smallest case>` · `retired` |
| `depends_on` | comma-separated premise ids this claim uses (no empty items), or `-` |
| `route` | which line of attack it belongs to |
| `source` | attempt-log row or file path with commit hash |
| `changed` | valid UTC timestamp of the last status change (`YYYY-MM-DDTHH:MMZ` or `YYYY-MM-DDTHH:MM:SSZ`) |

`research/maps/<problem>_map.md` (template: `templates/research/map.md`), at most one page:

1. **Target:** the exact statement being settled, and which answer closes what.
2. **The gap:** claims not yet `reviewed` or `lean` that lie in the intersection of transitive dependencies across all **viable** (unblocked, unretired) routes to the target. This is what seats work on.
3. **Per route:** separate **viable**, **blocked** (transitively resting on a `failed` or `retired` premise), and **retired** routes; list claims in dependency order with earned and derived status (including all tied limiting premises and narrowed ranges), plus one count per viable route: how many claims on its transitive dependency closure are still below `reviewed`.
4. **Retired routes:** one line each, with the reason and the attempt row or counterexample that closed it.

## Tier-0 validation and derived status

Use `tools/lemma_map.py` instead of computing dependencies by eye:

```sh
python3 tools/lemma_map.py init research/maps/<problem>_map.tsv
python3 tools/lemma_map.py validate research/maps/<problem>_map.tsv
python3 tools/lemma_map.py status research/maps/<problem>_map.tsv
python3 tools/lemma_map.py check-premises research/maps/<problem>_map.tsv L1 L2
python3 tools/lemma_map.py check-premises --require-reviewed research/maps/<problem>_map.tsv L1 L2
```

- `validate` checks the header, duplicate ids, strict `depends_on` syntax (rejecting bare commas or empty segments), valid UTC `changed` timestamps, missing dependencies, dependency cycles (using iterative traversal so arbitrarily deep chains never overflow recursion), and allowed status values.
- `status` computes each claim's **weakest-premise transitive derived status** (`failed` < `retired` < `unchecked` < `checked:...` < `reviewed` < `lean`), preserves **all** tied limiting premise ids and intersects comparable `checked:<var><=N` ranges over the same variable (narrowing e.g. `checked:n<=100` resting on `checked:n<=2` to effective `checked:n<=2`), separates viable routes from blocked/retired routes, computes remaining counts and the common gap from the same transitive graph, and flags an empty initialized map explicitly so it cannot be mistaken for a passing checkpoint.
- `check-premises` exits non-zero if any listed premise is missing or has derived status `unchecked`, `failed`, or `retired`, prints an explicit `finite-exploration only` warning for `checked:...` premises (noting narrowed or multi-variable ranges that require an explicit domain-transfer justification), and with `--require-reviewed` refuses anything below `reviewed` / `lean`.

## Rules

- **Status is earned, never assumed.** `checked:<range>` requires a passing deterministic script with a direction-aware planted failure and positive control (`skills/check-first`). `reviewed` requires a completed cross-family blind review (`skills/blind-review`; a review merely sent out is still pending and does not count as `reviewed`). `lean` requires `RESULT: PASS` (`skills/lean-gate`). Everything else is `unchecked`.
- **A claim is only as strong as what it rests on.** Its derived status is the weakest status among itself and all transitive dependencies, preserving all tied limiting premises and the narrowest comparable range (e.g., `checked:n<=2 (bounded by checked:n<=2 A)` or `checked:m<=14 (rests on unchecked L3)`). When two `checked:...` premises cover different variables or domains, state the explicit domain-transfer justification in the brief; never treat finite checks as proof-grade premises.
- **No brief may depend on an `unchecked`, `failed`, or `retired` premise.** Run `tools/lemma_map.py check-premises` before launching a seat (use `--require-reviewed` for proof-grade briefs) and name the approved premise ids in the brief.
- **New-pathways survivors enter as provisional.** A pathway surviving the Phase 3 crucible enters the map as `unchecked` or `checked:<range>` (never `reviewed`) until it passes independent cross-family review.
- **Read the proof before downgrading a claim.** Before marking an existing claim unproven or wrong, read its written proof and review rows, not only its one-line summary on the map.
- **Update the map when settling each round.** A turn that introduces claims without updating the map is not settled.
- **Keep failed claims on the map** with their smallest counterexample so later seats do not rediscover and propose them again.
- **The map replaces narrative history.** Keep the problem's current-state note pointing at the map; settled history belongs in `research/attempts.tsv` and run folders.

## What it drives

- **Briefs:** the sub-goal of a proving brief is one claim id from the gap on a viable route.
- **Stop rule:** progress is a gap claim reaching `reviewed` or `lean`, a viable route's transitive count below `reviewed` dropping, or an independently verified counterexample/witness (`skills/stop-rule`). An empty initialized map or a pending uncompleted review does not count as progress.
- **Blind reviews:** give the reviewer the common blind review packet (`skills/blind-review`): statement, definitions, proof or program source, `check-first` script and output, Lean gate/bridge evidence (if applicable), the lemma-map dependency snapshot for the claim's premises, the dated prior-work table, and Gate-0 evidence (`gate0_receipt.json` / `constants.json` so the reviewer can re-execute the verifier via `tools/packet_gate.py run`, compare `stdout_sha256`, and run `tools/packet_gate.py check --packet-dir <frozen>`) — excluding prior verdicts and chat history.

## Output

Updated `research/maps/<problem>_map.tsv` and `research/maps/<problem>_map.md`, validated with `tools/lemma_map.py validate` and `status`.

## With Orca / without Orca

The same in both. Update the map under one owner per problem desk and attach the `tools/lemma_map.py status` summary to checkpoint reports.
