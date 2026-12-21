# Process failure modes

Ways that a swarm wastes its budget or loses credibility, each with how to detect it and how to prevent it.

## Target already settled elsewhere

**What it looks like.** Seats work on a problem for hours, and the problem turns out to have been settled, or
overtaken, by another group. Popular problem lists attract many swarms at once, and catalogues lag behind
GitHub and preprint servers by days.

**Detect.** A dated prior-work search: catalogue page, formal statement repository, registries, preprint
servers, code search for the problem number. `tools/prior_work.py N` produces a dated table.

**Prevent.** Search before a seat is assigned, again on the day of any release, and again before using the words
"new" or "first". An empty or failed source is never evidence of novelty; the table says which sources failed.

## Budget burned by polling and large contexts

**What it looks like.** The budget runs out much faster than the work suggests. A seat re-reads its whole
context on every model call, so a seat that checks a job's status every minute pays for its full context every
minute, and a monitoring seat that polls a board can cost more than a proving seat while producing nothing.

**Detect.** Count model calls whose only action was a status check, `sleep`, `tail` or `ps`. Compare seat-hours per
provider with the number of results. `tools/usage_guard.py report` shows seat-hours and estimated cost per provider.

**Prevent.**

- Never poll from a model. Start long work with `tools/jobs.py submit` or `tools/seat.py run --detach`, then make
  one blocking `wait` call with a long timeout, or end the turn and let a notification wake the coordinator.
- Keep briefs short and point to files instead of pasting them; the brief is re-read on every call.
- Run `tools/usage_guard.py guard` before starting any seat, with limits in `swarm.json`.
- Estimate cost per seat-hour before the run (chapter 3) and set `usage.max_est_usd_per_day`.

## Single-family review blind spots

**What it looks like.** Reviews pass that should not, because author and reviewer are models of one family and
share blind spots. This often happens silently: a quota runs out and the remaining reviews all go to one family.

**Detect.** Record the family of author and reviewer for every review (the seat runner writes `family` into
`meta.json`). Count same-family reviews.

**Prevent.** Every review by a family other than the author's, blind to the author's verdict. Keep a fallback
family for each role, so a quota that ends does not quietly turn the swarm into one family checking itself.

## Quota ends mid-task

**What it looks like.** A provider stops answering in the middle of a proof or a review. Work is lost, or a
seat's partial output is taken as its result.

**Detect.** The seat runner records exit codes and output size; a run with a non-zero exit or a tiny output is not
a result.

**Prevent.** `tools/usage_guard.py guard` before starting; warn at 70 % of a limit and start nothing new. Plans with
short windows (a few hours) need smaller seats, not more of them.

## Dead ends retried

**What it looks like.** A seat tries an approach that another seat already tried and refuted, because that
result lived in a branch, a chat or a context nobody reads.

**Detect.** Two attempt-log rows with the same hypothesis.

**Prevent.** One attempt log per working repository (`tools/attempts.py`). Every brief tells the seat to read the
rows for its problem before starting and to append a row before stopping, kept or not. An obstruction note
(`prompts/obstruction-writeup.md`) is a result: it stops the next seat from repeating the work.

## Partial results discarded or inflated

**What it looks like.** Two opposite failures. Either everything short of a full solution is thrown away, so
hours of correct partial work vanish, or partial results are worded as if they settled the problem.

**Detect.** Results that exist only in run folders; or README first lines that do not say what is still open.

**Prevent.** The closing charter (chapter 1) ranks goals: closing an upstream statement first, a named special case
second, partial results as by-products published when they pass the gates. Every published result carries the
three evidence labels (chapter 2), and its README starts with what is not claimed.

## Activity counted as progress

**What it looks like.** Status reports that count declarations written, files audited or runs completed. These
numbers grow whether or not any problem got closer.

**Detect.** Ask what measurable distance to the goal changed since the last report.

**Prevent.** Every brief names one measurable sub-goal and the check that decides it: a bound, a finite case, a
remaining `sorry` count against a frozen statement. The scoreboard template has one distance measure per target.

## Status reports nobody can read

**What it looks like.** Updates full of internal labels (`STATUS_CODE_LIKE_THIS`), sent when someone asks rather
than on a schedule.

**Detect.** `scripts/lint_docs.py` flags upper-case status codes in prose.

**Prevent.** Updates in words, on a schedule the reader chose, saying what changed, what is claimed versus checked,
what is blocked and what it cost (`prompts/status-update.md`).

## Gates that cannot pass or check the wrong files

**What it looks like.** A check that always fails is ignored, which is worse than no check. A check that scans
the wrong files passes things it never read: a `sorry` in an imported file, a comment marker inside a string that
hides code from the scanner, a bridge theorem that states something other than the target.

**Detect.** Test every gate on real cases with a known answer, including deliberately broken inputs, and compare
with something independent (a hand check, `git`, a second count).

**Prevent.** The tools here come with regression tests for each bypass found so far (`tests/`). Every tool output
says what it did not check (for example `not checked: lake not found`), and a skipped check is never reported as a
pass.

## Release churn

**What it looks like.** One repository gets several releases in a few hours; theorem names or statements change
between tags; registries and other people's code point at names that no longer exist.

**Detect.** `git tag` dates; `tools/release_check.py decls --old vX.Y.Z --prior-work FILE --problem N` reports removed or changed declarations.

**Prevent.** Release a headline result at once; batch minor ones (corollaries, small extensions) into at most one
release per repository per day; fixes to errors go out at once. Once tagged, a theorem's name and statement do not
change: add a new name instead. Verify the public tag from a fresh clone (`release_check.py clone`).

## Posting where a venue does not accept it

**What it looks like.** An agent drafts, or posts, a proof claim on a community site whose rules do not accept
such posts, or opens pull requests and registry entries on its own. Maintainers of shared resources are few, and
many swarms automate outreach at once.

**Detect.** Any outward action without a human's name on it.

**Prevent.** Read each venue's current rules before drafting anything for it. Agents prepare drafts; a human reads
and submits each one. See `NORMS.md` and chapter 4.

## Secrets and personal data in public files

**What it looks like.** A public repository built from working notes contains home paths, machine names,
addresses, tokens, session ids or account details.

**Detect.** `scripts/sanitize_scan.py` (paths, addresses, IPs, tokens, keys, orchestrator ids, plus a personal
deny-list kept outside the repository) and gitleaks, on the tree and on every commit (`make scan-history`).

**Prevent.** Run both in a pre-commit hook (`make hooks`) and in CI. Keep your own deny-list in
`.sanitize-extra.txt`, which git ignores.

## Central coordinator admission bottleneck and short idea-lottery sprawl

**What it looks like.** Every problem waits on one central coordinator turn for admission, ledger updates, and
next briefs. Meanwhile, short exploratory "idea lottery" turns flood the workspace with unchecked claims while
burning a quarter or more of total compute on coordination and handovers.

**Detect.** Measure the share of model turns spent on coordination/bookkeeping versus proving, and count the
ratio of `unchecked` claims to `reviewed` claims on each problem's lemma map.

**Prevent.** Split active problems into **parallel independent problem desks** with fixed provider slot shares
and disjoint compute core blocks, offload routine bookkeeping to a Tier-0 script (`tools/tick.py`), and assign
**persistent deep-turn authors** (paired with mandatory `skills/check-first` scripts, `skills/lemma-map`, and
`skills/stop-rule`) instead of short-turn idea lotteries.

## Parallel Lean builds exhausting host memory

**What it looks like.** Multiple `lake build` or `lean` processes run simultaneously on a developer laptop or
desktop (or uncapped on a shared server), rapidly consuming tens of gigabytes of RAM, filling swap, and
triggering a kernel panic or system freeze.

**Detect.** Check for parallel `lake`/`lean` processes without cgroup memory caps or shared build locks, and
inspect host swap/compressor growth.

**Prevent.** Run heavy Lean/Mathlib builds on a dedicated Linux compute host through `tools/jobs.py submit`
with explicit `--cpus`, `--mem`, `--wall`, a shared absolute `--lock /abs/path/to/lean.lock` file (`flock`),
and `LEAN_NUM_THREADS=1` (`lake` itself has no `-j` flag). Never run parallel `lake`/`lean` builds on developer
laptops or desktops.

## Over-sensitive host-health stops and core collisions

**What it looks like.** Healthy compute hosts halt repeatedly because a capped 1-CPU compile shows `0.03%`–`0.2%`
memory PSI with tens of GiB free, a single isolated swap page triggers a stop, a bounded job hitting its own
`MemoryMax` (`CONSTRAINT_MEMCG`) halts unrelated work, or two swarms on a shared host land on the same CPU cores.

**Detect.** Inspect kernel journal OOM records (`tools/host_health.py classify-oom`), PSI trends, and running
processes on the host before accepting a hold.

**Prevent.** Classify confined cgroup OOMs (`CONSTRAINT_MEMCG`, kills only that job) separately from
machine-wide OOMs (`tools/host_health.py`), use sustained PSI (`> 1%` for six 10 s intervals on 1-CPU capped
jobs; `>= 5%` immediate) and rolling swap-growth thresholds (`>= 64 MiB` or six rising intervals), partition
shared hosts into disjoint CPU blocks (`jobs.allowed_cpus`), and exempt remote-only reasoning hosts with no
local compute from local CPU-idle stops.

## Silently overwritten model-block hooks

**What it looks like.** A pre-run CLI hook configured to block an unusually expensive model stops firing after
an agent wrapper or IDE update regenerates `hooks.json`, quietly burning quota on the blocked model.

**Detect.** Check the hook configuration file before every launch rather than assuming a one-time setup persists.

**Prevent.** Register the hook path and expected marker in `usage.hook_check` in `swarm.json` so
`tools/usage_guard.py guard` warns immediately whenever the hook file is missing or overwritten, alongside
`banned_models` in `swarm.json`.

## Stale parallel work continuing after closure or pivot

**What it looks like.** One branch closes a problem and publishes, or the lead pivots to Focus-and-Conserve mode,
while parallel proving turns, alternative drafts, or automatic refill loops keep burning frontier quota on
superseded revisions or duplicate submissions.

**Detect.** Compare running seats and active automations against the current priority list and published tags.

**Prevent.** Issue an immediate **research stand-down** for further proving turns and superseded drafts once a
target closes and publishes (or when the lead parks it), letting pending reviews and release-day checks finish;
pause automated breadth refills during Focus-and-Conserve pivots (do not backfill parked slots onto another
provider unless the lead permits it); and use one release coordinator (`skills/swarm-coordinator`).

## Metadata drift across release files

**What it looks like.** Release scripts or local git configs inject a wrong author name or unintended email into
`CITATION.cff`, `NOTICE`, `README.md`, `formalization.yaml`, or git commit metadata.

**Detect.** Compare author name, handle, licence, and email policy across every metadata file and every commit
(`git log --format='%an <%ae> | %cn <%ce>' | sort -u`) before tagging.

**Prevent.** Run the metadata consistency check in `skills/release-checklist` before tagging, and patch any
post-publication metadata findings on `main` with visible dated correction notes without rewriting published tags.

## Rapid prior-work drift between release and packaging

**What it looks like.** An independent repository, registry entry, or deposit appears within hours of a release
(or is discoverable only via bound digits or a citing list), leaving the README claiming an outdated numerical
record or stating that a problem "remains open" despite a public claim.

**Detect.** Re-run `tools/prior_work.py`, optional manual GitHub code search, bound-digit search, and citing-list
checks on both release day and packaging day.

**Prevent.** Enforce release-day and packaging-day rechecks (`skills/prior-work-search`,
`skills/palomar-packaging`), credit stronger external records prominently without judging correctness, separate
conditional from unconditional theorems in lead sentences, and withdraw "remains open" when unchecked complete
claims exist.

## Stranded deliverables in disposable worktrees

**What it looks like.** Valuable proofs, verification scripts, or attempt-log rows are left untracked in a
disposable worker worktree and lost, or merged worktrees and multi-gigabyte `.lake/build` caches accumulate until
disk space runs out.

**Detect.** Check `git status` in worker worktrees before closing tasks, and inspect `git worktree list` and
build-cache sizes periodically.

**Prevent.** Require workers to commit deliverables on their private branch before finishing while leaving
worktrees intact for collection (`prompts/README.md`), and have the coordinator remove idle worktrees and
disposable build caches only after merge/archive and completed reviews (`skills/swarm-coordinator`).
