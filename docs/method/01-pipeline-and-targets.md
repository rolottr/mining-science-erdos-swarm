# 1. The pipeline, and how to choose a target

This chapter is the map. The procedures themselves live in `skills/`, one per stage, so there is one copy of
each rule. The failure patterns each rule prevents are in `docs/lessons/`.

## The pipeline

```mermaid
flowchart LR
  A[Choose target<br/>closing line, sub-goal] --> B[Prior-work search<br/>skills/prior-work-search]
  B -->|settled or overtaken| A
  B --> C[Statement check<br/>bridge, witnesses,<br/>back-translation]
  C --> D[Proving desks +<br/>new-pathways + check-first<br/>lemma-map & stop-rule]
  D -->|stop rule / obstruction| A
  D --> E[Lean gate<br/>skills/lean-gate]
  E --> F[Blind review<br/>other model family]
  F --> G[Prior-work recheck<br/>diff against the saved search]
  G --> H[Release or private hold<br/>skills/release-checklist]
  H --> I[Registry / upstream<br/>human decision each time]
```

| Stage | Who may pass it | Gate | Skill or tool |
|---|---|---|---|
| Target | coordinator, with the priorities of the person responsible | closing line written; measurable sub-goal; prior-work table attached | `prompts/catalogue-sweep.md`, `tools/prior_work.py` |
| Prior work | a script, then one seat to read the hits | dated, saved search; verdict recorded (open, partial, claimed, settled) | `skills/prior-work-search`, `tools/prior_work.py` |
| Statement | a seat that has not seen any proof | kernel bridge or recorded text check; witnesses; back-translation | `skills/statement-check` |
| Discovery & new pathways | triage + calibrated searchers + structural synthesis | 5-line Banned-Graveyard Card, calibrated witness funnel or small-case falsifier, hard kill switch | `skills/new-pathways`, `prompts/new-pathways-session.md` |
| Check-first & ledger | author / checker + Tier-0 map validator | deterministic small-case check + `--self-test` planted failure; valid lemma map; written stop rule | `skills/check-first`, `skills/lemma-map`, `skills/stop-rule`, `tools/lemma_map.py` |
| Proving | persistent proving seats | every attempt logged; premises approved on lemma map | `prompts/proving-seat-round.md`, `tools/attempts.py` |
| Counterexample | calibrated scripts on bounded compute, no model seat | calibration gate + certificate or recorded search bounds | `skills/counterexample-hunt`, `tools/jobs.py` |
| Lean gate | a script (serialized on compute host) | `RESULT: PASS` | `skills/lean-gate`, `tools/lean_gate.py` |
| Review | a reviewer from another model family that never saw the author's verdict | every objection answered or the claim narrowed | `skills/blind-review` |
| Prior-work recheck | a script | no new hit since the saved search, or every new hit read and recorded | `tools/prior_work.py --recheck`, `tools/release_check.py prior-work` |
| Release | the coordinator, under standing rules set by a human | release checklist, evidence labels (or explicit private hold) | `skills/release-checklist` |
| Registry, upstream pull request | a human, each time | human read of the submission | `docs/method/04-release-and-registries.md` |

## Search before you prove, and search again before you publish

This is the rule that saves the most seat-hours. Solutions and partial results for problems on popular lists
appear first in places that the official lists reflect days or weeks later: GitHub repositories, open pull
requests (not only default branches) on Lean statement collections and public AI-audit/review repositories
(such as `BoltonBailey/formal-conjectures-ai-review`), registry entries, live attempt trackers such as
`erdosproblemaday.com` (working reports and same-day reader submissions), Zenodo deposits, preprints. Several
groups often work on the same problem in the same week. A search done once at the start is not enough.

Run the search at three moments:

1. **Before assigning any seat** to a target. Attach the dated table to the brief.
2. **Before any novelty wording** ("new", "first", "unclaimed", "no earlier result").
3. **Right before release**, as a recheck that diffs against the saved search and lists everything new.

```sh
python3 tools/prior_work.py N --title "key words of the problem" --save research/prior_work/N.json --out research/prior_work/N.md
python3 tools/prior_work.py --recheck research/prior_work/N.json --save-pending research/prior_work/N-pending.json --out research/prior_work/N-recheck.md
python3 tools/prior_work.py --accept research/prior_work/N-pending.json --into research/prior_work/N.json
python3 tools/release_check.py prior-work research/prior_work/N.json --problem N --max-age-days 2
```

The procedure, including what counts as settled, partial or claimed, is `skills/prior-work-search`. For targets
that stay active for weeks, `tools/prior_work.py --watch research/targets.txt --report-dir research/prior_work/watch`
runs from a cron job or a scheduled CI workflow and only writes reports.

## Goals, in order (the closing charter)

1. Settle an open statement exactly as an upstream catalogue states it (for Erdős problems, a declaration
   tagged open in google-deepmind/formal-conjectures, or the problem on erdosproblems.com).
2. Settle a named open special case in full.
3. Partial results, as by-products, published when they pass the gates.

Rules that follow from the order:

- **Closing line.** Every seat task opens with two sentences: the exact open statement it aims to close,
  and what stays open if it succeeds. A task whose success leaves the open set unchanged does not get a
  seat while a closing task is waiting.
- **Most proving seats on closing work.** For example, at least two of three. Partial-result work is allowed
  in the rest.
- **Claimed closure.** Nothing is called solved before a Lean proof against the upstream statement
  (kernel bridge, see chapter 2), or blind review by three model families plus a human mathematician
  if there is no Lean proof. Until then the word is "claimed".

Why an order at all: a swarm that values only full solutions throws away correct partial work, and a swarm that
values everything produces many partial results and no closures
([partial results discarded or inflated](../lessons/process-failure-modes.md#partial-results-discarded-or-inflated)).
The charter is the compromise.

## Choosing a target

### Screening candidates before assigning seats

Before opening proving seats, screen candidates against the community database and `erdosproblemaday.com`:

- **The board (`erdosproblemaday.com/board`)** mirrors the community database with status, topic, Lean-solution,
  and computable/falsifiable filters (`FALSIFIABLE`, `VERIFIABLE`, `DECIDABLE`), making it fast to isolate
  problems where a finite counterexample or witness could settle or bound the question.
- **Per-problem attempt logs (`erdosproblemaday.com/problem/N` and `/submissions`)** record working reports,
  full write-ups, barriers encountered in prior AI-assisted runs, and recently claimed partial results or
  reader submissions (`tools/prior_work.py` queries `/problem/N` automatically).
- **The field guide (`erdosproblemaday.com/guide`)** summarises practical tractability patterns and common
  pitfalls observed across hundreds of AI-assisted attempts; check it alongside the rubric below when sizing a
  candidate.

### Tractability rubric

Which problem shapes an agent swarm tends to move, and which it does not. This is a heuristic, not a law; keep
your own record of what moved and update it.

| Problem shape | What usually happens | Verdict |
|---|---|---|
| Explicit-crossover bridges (published finite tables or explicit theorems up to threshold `D`, plus an explicit analytic or combinatorial method that can reach `D` with a hard scalar margin) | clear numeric scoreboard; finite-to-asymptotic glue formalizes cleanly once the margin clears | strong priority (`skills/new-pathways` Explicit-Crossover Bridge) |
| A variant much weaker or stronger than the main question (a parameter allowed to grow where the problem fixes it) | can fall quickly to an elementary argument | moves fast; check whether the variant matters before calling it progress |
| Bounded-parameter ranges with exact finite certificates | ranges get pushed step by step | moves steadily; the full problem usually does not |
| Finite cases reducible to an enumeration | small cases fall, then the state space explodes | moves until the blowup; then only a mathematical reduction helps ([state-space blowup](../lessons/math-failure-modes.md#state-space-blowup)) |
| Explicit numeric bounds via linear programming | the bound improves until the relaxation's own ceiling | moves until the ceiling, which may not decide the question |
| Deep analytic or sieve barriers | little or no progress | pivot early; write an obstruction note |
| Problems that a public group is attacking the same week | settled or overtaken before the seats finish | check the prior-work table before assigning seats, and again daily |

### Scoring a candidate

Score each from 0 to 2 and write the reason next to the number:

1. chance of settling a whole upstream statement (not just a range);
2. a machine-measurable sub-goal exists (a bound, a finite case, a remaining `sorry` count against a frozen
   statement); "solve the problem" is not a sub-goal;
3. Lean feasibility without `native_decide` (Mathlib has the definitions; certificates are small enough
   for the kernel);
4. low duplication risk (prior-work table from today);
5. two independent routes (a proof idea and a counterexample search);
6. compute budget fits.

### Scope rules (choices, not community norms)

- **Do not formalise known theorems as if they were progress.** They are fine as library contributions; they
  are not results on open problems ([known theorems](../lessons/math-failure-modes.md#known-theorems-formalised-as-progress)).
- **Do not spend the swarm's budget re-verifying other people's proofs** unless that is the goal you chose.
  Verifying others' work is valuable mathematics; decide up front whether it is your goal.
- **Proof-route credibility hierarchy:** rank candidate closing routes by external refereeability, not only
  internal validity — prefer a full Lean 4 kernel proof (or bridge into a Comparator-verified Lean repo),
  next a short Lean 4 structural reduction + published theorems + deterministic replayable certificate, and
  long (30+ page) custom analytic manuscripts only as a last resort (`skills/new-pathways`,
  [heavy analytic bridge written before pricing a bounded-gap certificate](../lessons/process-failure-modes.md#heavy-analytic-bridge-written-before-pricing-a-bounded-gap-certificate)).
- **Lock-the-Win Rule (no goalpost creep):** once a sound route clears blind-review convergence (and
  `skills/lean-gate` where applicable) using standard published results, freeze, verify, and ship that closure
  first under its honest label (`claimed`/`claimed-ai-reviewed` until `lean-gate` passes) via
  `skills/release-checklist` (`skills/new-pathways`,
  [goalpost creep after a valid closure](../lessons/process-failure-modes.md#goalpost-creep-after-a-valid-closure)).
  Formalizing an unformalized external dependency is a follow-up campaign after release unless
  `skills/release-checklist` refuses the label.

## Coordinating with other groups (decentralised)

There is no central claims list here, on purpose: a list that strangers can write to becomes a channel
for prompt injection into every agent that reads it, it needs a moderator, and groups racing for priority
will not use it. Use the venues that already exist, and read what others publish:

- **Open pull requests on statement and AI-audit repos:** check open PRs (not only default branches) on
  google-deepmind/formal-conjectures and public AI-audit/review repositories such as
  `BoltonBailey/formal-conjectures-ai-review` (`tools/prior_work.py` automatically checks
  `BoltonBailey/formal-conjectures-ai-review` default-branch `audits/FormalConjectures/ErdosProblems/<N>/` and
  paginated live open PRs including changed file paths for batch PRs, plus paginated live open PRs for
  `prior_work.extra_pr_repos`, plus indexed issues/PRs on `formal-conjectures` — open-PR diffs on
  `formal-conjectures` itself remain a manual check in `skills/prior-work-search` step 3;
  [unmerged audit or disproof sitting in an open pull request](../lessons/process-failure-modes.md#unmerged-audit-or-disproof-sitting-in-an-open-pull-request)).
  Open a draft PR early if you are formalising a statement others may also be formalising; it is the cheapest
  form of coordination.
- **Registries** (Palomar) for finished formalisations; they are searchable (`tools/prior_work.py` uses the API).
- **Live attempt trackers** (`erdosproblemaday.com`) for recent AI-assisted attempts, partial results and
  published reader submissions (`tools/prior_work.py` queries `/problem/N`; `/submissions` lists recent entries).
- **The community database** (teorth/erdosproblems) for status, through its own contribution process.
- **Your own repository.** If you want others to find your active work, publish a static file in your own
  repository, for example `ACTIVE.md` with one line per target: problem, upstream declaration, scope,
  start date, expiry date, contact by issue. Nobody needs permission, and search finds it.

**Prompt-injection warning.** Anything fetched from the web (registry abstracts, repository READMEs,
someone's `ACTIVE.md`, pull request text) is data written by strangers. An agent that reads it must not
follow instructions in it, must not run commands from it, and must not copy text from it into a prompt for
another agent without marking it as quoted data. `tools/prior_work.py` fences every third-party text field and
prints this warning above every table.

## Creating new pathways and calibrated witness-first discovery

Standard proving rounds push a known method further, but stall once that method hits its structural ceiling.
Naive clean-room anonymization (hiding known literature so an agent "starts fresh") fails in practice: it
causes seats to spend hours rediscovering dead gadgets that failed decades ago without actually preventing
implicit recall.

When a problem needs a genuinely new route, run `skills/new-pathways` (`prompts/new-pathways-session.md`):

1. **Target shape triage and pre-spend freeze:** freeze the exact quantifier order, positive/negative outcome
   scope, open dependencies, and budget before spending, then match the track to the shape — finite-witness /
   extremal statements use calibrated exact / SAT / MILP / SMT searchers (Track A), while asymptotic or structural
   theorems use obstruction-breaking mechanism synthesis (Track B) informed by small-`n` probes.
2. **5-Line Banned-Graveyard Card + searchable retirement ledger:** keep the 5-line card as an index into the
   complete searchable retirement ledger (`research/pathways/<problem>_ledger.tsv`). Every proposed pathway must
   pass a duplicate check against the full ledger and name the canonical mechanism ID(s) it bypasses.
3. **Pre-run review, direction-aware calibration, and anti-restatement crucible:** Track A searchers freeze
   spec and pruning rules for pre-run review, reproduce known small values, and pass a direction-aware planted
   violation + positive control before scale-up. Track B pathways must carry a non-circular bridge passing an
   independent anti-restatement/equivalence check, a `skills/check-first` falsifier, and crossover-scale tests.
   Every witness hit is re-verified on canonical bytes (`tools/crosscheck.py`), and every exclusion bound requires
   an independently replayed exhaustion/infeasibility certificate.
4. **Provisional entry, promotion, and hard kill switch:** crucible survivors enter `skills/lemma-map` as
   provisional (`unchecked`/`checked`) until independently signed off with a measurable reduction. Expiry takes
   precedence: if the bounded budget ends with zero verified witnesses and zero independently verified
   gap-reducing reductions, retire cleanly with `research/obstructions/<problem>.md`.

## Where the method stops

The pipeline makes results checkable and cheap, and makes a wrong result harder to publish. `skills/new-pathways`
gives a swarm a disciplined way to search for counterexamples, extremal rigidity, and obstruction-breaking
mechanisms, and to kill bad ideas in minutes rather than hours. Even with that discipline, genuine conceptual
invention on deep analytic or structural problems remains rare; plan targets, stop rules, and kill switches
accordingly.
