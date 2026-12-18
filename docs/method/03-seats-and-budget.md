# 3. Seats, attempts and budget

A **seat** is one agent process working on one task with one brief: a proving seat, a reviewer, a statement
checker, a prior-work searcher. This chapter is about running seats so that their work adds up and the budget
lasts. Operational details are in `skills/swarm-coordinator` and `tools/README.md`.

## Running a seat

```sh
python3 tools/usage_guard.py guard --role prover               # 0 ok, 1 start nothing new, 2 stop
mkdir -p wt/prover-1   # or: git worktree add wt/prover-1
python3 tools/seat.py run --role prover --name prover-1 --brief brief.md --workdir wt/prover-1 --detach
python3 tools/seat.py wait prover-1 --timeout 7200              # one blocking call, not a polling loop
```

`seat.py` reads the command line for each provider from `swarm.json` (see `swarm.example.json`), so any CLI
that takes a prompt and runs in a folder works: Claude Code, Codex, the Antigravity CLI (`agy`), opencode, or a
plain API script. The `mock` provider in `swarm.example.json` needs no account and is the way to try the runner.
Each run gets a folder under `runs/` with the brief, the exact command, `meta.json` (provider, model, start,
end, exit code, seat-seconds, role, tier, effort, brief and output sizes), the full output and the result file. Those folders are
the swarm's memory; nothing important lives only inside a model's context.

Per-provider slot limits (`max_concurrent`) stop the coordinator from starting more seats than a plan or a
machine allows. With `--queue` a seat waits for a free slot; without it, it exits with code 3.

## Agent tiers

Not every job needs the best model at maximum effort. Most of a swarm's work is mechanical; a frontier model at
maximum effort on bookkeeping burns the budget that a closing attempt needed. Every job gets a tier, and every
tier has named roles in `swarm.json` (see `swarm.example.json`; `python3 tools/seat.py roles` lists them).

| Tier | Who | Typical jobs | Example roles |
|---|---|---|---|
| **0** | no model: scripts in `tools/` | polling, status checks, waiting, builds, the Lean gate, scans, diffs, cross-checks, the scheduled prior-work watch | none; agents never poll |
| **1** | small, fast models at low effort | prior-work search runs and summaries of the hits, catalogue triage, bookkeeping (scoreboard, attempt log, handover), formatting, release notes, link checks, first-pass classification | `triage`, `scribe`, `prior-work` |
| **2** | mid models at medium effort | Lean grinding on a fixed statement, tests and checkers, second implementations, counterexample-search code, statement checks, routine reviews | `lean-grinder`, `checker`, `statement-checker`, `reviewer` |
| **3** | frontier models at high or max effort, sparingly | proof search and closing attempts on a chosen target, new proof ideas, adversarial blind review of a headline claim, the final statement-fidelity review before release, coordinator decisions | `prover`, `headline-reviewer`, `coordinator` |

### What goes wrong at the wrong tier

| Tier | Under-tiered (a weaker model than the job needs) | Over-tiered (a stronger model than the job needs) | Context size | In parallel |
|---|---|---|---|---|
| 0 | a model doing a script's job: every status check re-reads a whole context | not applicable | none | as many as the machine holds |
| 1 | a summary that misses the one hit that settles the target; bookkeeping errors that mislead later seats | budget burned on formatting and lookups | small: the task and the files it names, nothing else | many; cheap, limited by rate limits |
| 2 | retries that fail the same gate again and again; checkers that check the wrong thing; reviews that wave through gaps | a frontier model grinding tactics that a mid model would finish at a fraction of the cost | medium: the frozen statement, the relevant files and attempt-log rows | a few per target |
| 3 | false "proved" claims, shallow reviews of the claim that will go public, a coordinator that does not see a trade-off | the most expensive seat-hours spent on work that has no new idea in it | as small as the job allows: a closing line, the obstructions, the prior-work verdict; no history dumps | one or two at a time; capped per day |

### Escalation and de-escalation

- **Start low.** Every job starts at the lowest tier that can plausibly do it.
- **Escalate on a defined signal**, and write the signal in the attempt log:
  - the same job at one tier fails the same gate twice for the same reason;
  - the job turns out to need a new idea rather than more work on a known route;
  - the claim is about to go public (release, registry, upstream): its review and the final statement-fidelity
    check go to tier 3.
- **De-escalate** once the statement is fixed and the remaining work is mechanical: a proof sketch accepted by
  review goes to a tier-2 `lean-grinder`; a passing result's write-up goes to a tier-1 `scribe`.
- **Cross-family rule, at every tier.** A review of a claim uses a different model family from the one that
  produced it. `seat.py run --review-of RUN` refuses a reviewer of the same family as RUN.
- **Caps.** `usage.max_seat_hours_per_day_by_tier` caps seat-hours per tier; the usage guard refuses a seat whose
  tier is past its cap, so tier-3 time cannot quietly take the whole budget. The cap applies to seats started
  with `--role` (or on a provider that sets `tier`), and `usage_guard.py guard` checks it only when given
  `--role ROLE` or `--tier N`: start seats by role, and guard by role.
- **Family is the model's.** One CLI can run several families (the Antigravity CLI runs Gemini and Claude models;
  opencode runs `provider/model` from anyone). A seat's family is the role's `family` if set, else the family its
  model name shows (`claude-*` and `anthropic/*` are anthropic, `gpt-*`, `o3` and `openai/*` are openai,
  `gemini-*` and `google/*` are google, and so on), else the provider's `family`.

```sh
mkdir -p wt/claim-1 wt/review-1
python3 tools/seat.py run --role prover --name claim-1 --brief brief.md --workdir wt/claim-1 --detach
python3 tools/seat.py wait claim-1
python3 tools/seat.py run --role headline-reviewer --review-of claim-1 --name review-1 --brief review.md --workdir wt/review-1
```

## The brief

Every brief has the same parts (template: `prompts/proving-seat-round.md`):

1. **Closing line**: the exact open statement and what stays open if the task succeeds (chapter 1).
2. **What is already known**: the dated prior-work table, and the relevant rows of the attempt log.
3. **One measurable sub-goal** and the check that decides it (a gate command, a script, a bound).
4. **Stop rule**: when to stop and report an obstruction instead of trying again.
5. **Output contract**: what file to write, in which format, with which evidence label.

A brief that says "make progress on problem N" produces volume, not progress: status reports then count
declarations written or files audited, numbers that grow whether or not any problem gets closer
([activity counted as progress](../lessons/process-failure-modes.md#activity-counted-as-progress)).

## The attempt log

`research/attempts.tsv` (template in `templates/research/`), one row per attempt, kept or not:
date, problem, seat, model family, hypothesis, what was run, result, kept, evidence. Use `tools/attempts.py`:

```sh
python3 tools/attempts.py show --file research/attempts.tsv --problem N     # before every attempt
python3 tools/attempts.py add --file research/attempts.tsv --problem N --seat prover-2 --family openai \
  --hypothesis "..." --ran "..." --result refuted --kept no --evidence runs/prover-2/result.md
```

Rule: a seat reads the log for its problem before it starts, and appends a row before it stops. Work that lives
only on unmerged branches or in a model's context is invisible to the next seat, which then retries the same dead
ends. The log only helps if it is read; that is why `show` is part of every brief.

## Stop rule

A seat stops and writes an obstruction note (`prompts/obstruction-writeup.md`) when:

- two consecutive attempts fail for the same structural reason, or
- the sub-goal turns out to need a statement at least as hard as the open problem, or
- its time budget ends.

An obstruction note says what was tried, why it fails, and what would have to be true for the route to work.
It is a result: it stops the next seat from repeating the same work. Problems behind deep analytic barriers are
usually best parked this way after a few seat-hours.

## Counterexample search

Every target gets a search for counterexamples next to the proving seats, on CPUs, not in model seats:
a short program, written by one seat, reviewed by another, run with `tools/jobs.py` on idle cores. Rules:

- exact arithmetic; no `python -O`; explicit checks instead of `assert`;
- record the search bounds (what was searched, in what order, what was pruned and why);
- a found object is checked by a second, simpler program before anyone believes it;
- an empty search is a bound on where counterexamples can be, never evidence that there are none.

Procedure: `skills/counterexample-hunt`.

## Budget

### The unit: seat-hours

Providers count usage differently (tokens, requests, 5-hour windows, weekly windows, dollars). The one measure
every CLI shares is wall time per seat, so `tools/usage_guard.py` budgets in seat-hours per provider per day,
runs per hour, and an estimated dollar cost from a price per seat-hour that you set. If your provider reports
plan usage, watch that as well; the guard only sees what the seat runner recorded.

### Where the budget goes

A seat re-reads its whole context on every model call. Cost is therefore roughly

```text
cost per seat-hour ≈ calls per hour × (context tokens × input price + output tokens per call × output price)
```

with the input price split into a cached and an uncached part on providers that cache. Two consequences:

- **Context size multiplies everything.** A seat whose context has grown to 100,000 tokens pays for 100,000
  tokens on every call, including calls that only check a status.
- **Polling is pure overhead.** A seat that checks a job every minute makes 60 calls an hour that produce
  nothing. A monitoring seat that polls a board can cost more than a proving seat
  ([budget burned by polling](../lessons/process-failure-modes.md#budget-burned-by-polling-and-large-contexts)).
  Hence the rule in `tools/README.md`: never poll; make one blocking `wait` call.

### Estimating cost before a run

1. **Measure one seat.** Run one representative seat for an hour with `tools/seat.py` and read the provider's own
   usage report (or its session logs) for calls, input tokens (cached and uncached) and output tokens.
2. **Price it.** Apply your provider's current prices to get a cost per seat-hour for that role. On a
   subscription plan, convert to "share of the window per seat-hour" instead of dollars; the arithmetic is the same.
3. **Add reviews.** A blind review reads the statement, the proof and the brief once, then works; estimate it as
   one short seat (often 10 to 30 minutes) per claim, per reviewing family.
4. **Multiply by the plan**: seats × hours × cost per seat-hour, plus reviews, plus the coordinator.
5. **Set limits** in `swarm.json`: `prices_usd_per_seat_hour` per provider, `max_seat_hours_per_day`,
   `max_runs_per_hour`, `usage.max_est_usd_per_day`. Run `tools/usage_guard.py guard` before every start.

Illustrative example (made-up numbers, not any provider's prices): a seat that makes 300 calls an hour at a mean
context of 80,000 tokens, 95 % cached, with 500 output tokens per call, at assumed prices of 0.25 USD per million
cached input tokens, 2.50 uncached and 15 output:

| Item | Tokens per hour | Assumed price per million | Estimate per seat-hour |
|---|---|---|---|
| Cached input | 22,800,000 | 0.25 | about 5.70 USD |
| Uncached input | 1,200,000 | 2.50 | about 3.00 USD |
| Output | 150,000 | 15 | about 2.25 USD |
| **Total** | | | **about 11 USD** |
| The same seat, assuming a quarter of its calls were polling and are removed | | | about 8 USD |

Three proving seats and a coordinator running for 24 hours at that rate come to about a thousand dollars a day
before reviews, which is why the guard, short contexts and the no-polling rule matter as much as the choice of model.

### Choosing models within a tier

Measure on your own problems; the pattern below is a starting point, not a benchmark.

| Job | Tier | What matters | Common problem |
|---|---|---|---|
| Lean formalisation of a written proof | 2 | stamina in long sessions, tool use | long sessions burn quota fast; trust the gate, not self-reports |
| Enumeration and certificate programs | 2 | exactness, tests | two programs from one family share blind spots; get the second from another family |
| Blind review of a headline claim | 3 | willingness to disagree | a reviewer of the author's family shares its blind spots |
| Statement checks and back-translation | 2, and 3 before release | reading Lean precisely | a seat that wrote the proof is the worst reader of its own statement |
| Prior-work search | 0, then 1 | none for the search: a script does it | seats asked to "search the literature" spend long and miss recent GitHub work; run `tools/prior_work.py`, then a tier-1 seat summarises the hits |
| Coordination | 3, in short turns | brevity, tools that wait instead of poll | a monitor that polls costs more than a prover |

Seat-hour prices differ by tier as much as by provider; estimate one per role (the method above) and set them in
`swarm.json`. Illustratively, a tier-1 seat-hour can cost a tenth or less of a tier-3 one, so moving bookkeeping and
summaries down a tier often pays for the closing attempts.

Mix families on purpose: author and reviewer from different families, two programs from different families, and
a fallback family for each role in case a quota runs out.

### Concurrency and hardware

- Seats: one coordinator, at most three proving seats per target, and reviewers on demand. More seats on one
  target tend to produce duplicate work, not faster closure.
- Compute: counterexample searches and certificate checks run on any spare machine through `tools/jobs.py`.
  CPU pinning (`--cpus`) keeps searches from starving the Lean builds.
- Lean builds with Mathlib need several GB of RAM per build; do not run more parallel builds than the
  machine holds.

## Reporting

The person responsible for the run is not a seat. Updates are short, in words (no internal codes), on a schedule
that person picked, and say: what changed, what is claimed versus checked, what is blocked, what it cost.
Template: `prompts/status-update.md`.
