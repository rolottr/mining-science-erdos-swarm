# Tools

Python 3.9+ scripts, standard library only. Each public CLI below replaces something agents used to do by hand,
step by step, inside an expensive model context, and supports `--help`. Configuration is optional and lives in
`swarm.json` (copy `swarm.example.json`); nothing in the defaults points at a real machine or account. Live
GitHub checks in `prior_work.py` require an authenticated GitHub CLI (`gh auth status` or `GH_TOKEN`).

### Public CLI entry points

| Tool | Replaces | Typical call | Exit codes |
|---|---|---|---|
| `prior_work.py` | a long manual literature search that misses recent GitHub, default-branch audits & paginated live open PRs (title/body/branch/file-path matches) on `BoltonBailey/formal-conjectures-ai-review` and `extra_pr_repos`, indexed issues/PRs on `formal-conjectures`, tracker (`erdosproblemaday.com`), registry and preprint work | `prior_work.py N --title "key words" --save research/prior_work/N.json`; before release `prior_work.py --recheck research/prior_work/N.json --save-pending pending.json --out recheck.md` then `prior_work.py --accept pending.json --into research/prior_work/N.json`; on a schedule `prior_work.py --watch research/targets.txt --report-dir research/prior_work/watch` | 0 done, 1 a source failed, 2 usage, 3 new or changed hits (recheck, watch) |
| `web_search.py` | ad-hoc web scraping hooks for `prior_work.web_search_cmd` | `web_search.py "Euler formula polyhedra"` or `--replay saved.html ...` (see `tools/web_search.md`) | 0 ok, 1 final error, 3 transient error |
| `lemma_map.py` | tracking claim dependencies and weakest-premise status by eye | `lemma_map.py validate research/maps/N_map.tsv`; `lemma_map.py status ...`; `lemma_map.py check-premises [--require-reviewed] ... L1 L2` | 0 ok, 1 validation/premise error, 2 usage |
| `packet_gate.py` | sending unexecuted scripts, stale stdout transcripts, vacuous/toy self-tests, or drifted manuscript constants into blind reviews | `packet_gate.py run --script verify.py --out gate0_receipt.json --timeout 10 --mem 2G`; `packet_gate.py check --packet-dir DIR`; `packet_gate.py sync-constants --constants constants.json --doc proof.md --apply`; `packet_gate.py --self-test` | 0 pass, 1 check failure / drift, 2 usage |
| `efficiency.py` | measuring seat-hours, kept rate, structured rework, premature-Lean ratio, and before/after rollout deltas | `efficiency.py --attempts research/attempts.tsv [--seats-dir runs/] [--compare-split YYYY-MM-DD] [--lenient]`; `efficiency.py --self-test` | 0 ok, 1 input/self-test error, 2 usage |
| `seat.py` | hand-started agent processes, lost outputs, too many parallel seats, the wrong model for the job | `seat.py run --role lean-grinder --brief brief.md --workdir wt/ --detach` then one `seat.py wait NAME`; `seat.py roles`; `--review-of RUN` for the cross-family rule | agent's own; 2 refused (guard, tier cap, placeholder model, same-family review); 3 no slot; 124 timeout |
| `usage_guard.py` | nobody watching budgets or overwritten model-block hooks | `usage_guard.py guard --role prover` before starting work (per-provider limits, per-tier caps, strict UTC timestamps, optional `hook_check`) | 0 ok, 1 warn, 2 stop |
| `tick.py` | coordinator model turns spent on routine seat, attempt, map, and guard bookkeeping | `tick.py --root . --stale-hours 6 [--json] [--out tick.json]` | 0 clean, 1 flags/holds to review, 2 usage |
| `jobs.py` | `ssh`/`tail`/`ps` polling loops and uncapped background runs | `jobs.py submit hunt --cpus 0-5 --mem 8G --wall 3600 -- python3 search.py`, then one `jobs.py wait hunt`; add `--lock /abs/path/to/lean.lock` to serialize Lean/Lake builds | 0 ok, 1 failed, 2 lost, 124 timeout |
| `host_health.py` | ad-hoc `free`/`dmesg` checks that halt on confined cgroup OOMs or tiny nonzero PSI | `host_health.py check --min-avail-gib 12 --max-load 17`; `host_health.py monitor --interval 10`; `host_health.py classify-oom --bounded --before 0 --now 1 journal.jsonl` | 0 healthy / confined-only, 1 host stop, 2 unreadable/usage |
| `lean_gate.py` | grepping for `sorry`, `#print axioms` by hand, comparing statements by eye | `lean_gate.py --module Pkg.Main --theorem Pkg.main --bridge Pkg.UpstreamCheck:Pkg.UpstreamCheck.matches_upstream --bridge-target Upstream.erdos_N` | 0 pass, 1 fail, 2 usage |
| `palomar_check.py` | hand-checking Lean `module` headers, `Challenge`/`Solution` statement & restated-def identity, `formalization.yaml` contract, and comment-safe `*_thm` renames | `palomar_check.py check --root .`; `palomar_check.py check --self-test`; `palomar_check.py rename --root . --from OLD --to NEW --apply` | 0 pass, 1 findings / 0 matches, 2 usage |
| `crosscheck.py` | reading two programs' outputs side by side | `crosscheck.py --a './count_a 11' --b './count_b 11' --normalize sorted` | 0 agree, 1 differ (or both empty, unless --allow-empty), 2 a side failed |
| `release_check.py` | release-day checks by hand: stale prior-work searches, before/after declaration dumps, public-clone checks | `release_check.py prior-work research/prior_work/N.json --problem N`; `release_check.py decls --old v1.2.0 --prior-work FILE --problem N`; `release_check.py clone URL --ref v1.3.0 --prior-work FILE --problem N` | 0 pass, 1 fail, 2 usage |
| `attempts.py` | an attempt log nobody read | `attempts.py show --file research/attempts.tsv --problem N --all`; `attempts.py add ... [--stage proving|review|lean|prior-work|statement-check] [--route R1] [--outcome ...] [--duration-sec N]` | 0, 1 on invalid rows, 2 usage |

### Internal helper modules and Lean scripts (not standalone CLIs)

- `job_limits.py`: bounded-job supervisor copied into each job directory by `jobs.py`.
- `swarmcfg.py`: shared `swarm.json` loader and role/family resolver imported by `seat.py`, `usage_guard.py`, `tick.py`, and `jobs.py`.
- `leanlex.py`: Lean lexer shared by `lean_gate.py`'s source scan, `release_check.py`'s text aid, and
  `palomar_check.py`'s header/statement/rename checks (comments, nested comments, strings, raw strings, character
  literals and «quoted» names), so a comment marker inside a string cannot hide code or corrupt renames.
- `lean/GateAudit.lean` and `lean/DeclsDump.lean`: Lean scripts run by `lean_gate.py` and `release_check.py` using the toolchain's own `lean`.

## Bounded jobs, CPU partitioning, and Lean serialization

```sh
python3 tools/jobs.py submit demo --cpus 0-1 --allowed-cpus 0-7 --mem 4G --wall 1800 -- python3 search.py
python3 tools/jobs.py submit lean-build --cpus 0 --mem 12G --wall 3600 \
  --lock /abs/path/to/lean.lock -- env LEAN_NUM_THREADS=1 lake build
python3 tools/jobs.py wait demo --every 5 --timeout 1900
```

Passing `--mem` or `--wall` enables the shared supervisor in `tools/job_limits.py` (Python 3.9+ on the target):

- **Linux with systemd user manager (cgroup v2):** enforces `MemoryMax`, `MemorySwapMax=0`, `OOMPolicy=kill`,
  `RuntimeMaxSec`, `CPUAffinity`, and `SystemCallFilter=~sched_setaffinity`, verifying kernel cgroup settings
  before `exec`. A job hitting its own `MemoryMax` emits a confined `CONSTRAINT_MEMCG` OOM and terminates only
  that unit (`reason=killed:memory`), never halting the rest of the host (`tools/host_health.py classify-oom`).
- **Linux fallback (no user systemd):** best-effort `prlimit --as`, `timeout --kill-after`, `taskset`, process
  groups, and a subreaper.
- **macOS fallback:** sampled aggregate RSS watchdog and wall-time cap with inherited environment-token tree
  cleanup (CPU affinity and swap are uncontrolled; keep heavy builds and searches on a dedicated Linux host).
- **CPU block partitioning:** set `jobs.allowed_cpus` in `swarm.json` (or `JOBS_ALLOWED_CPUS` / `--allowed-cpus`)
  to pin each desk or swarm to a disjoint core block on a shared compute host. CLI `--allowed-cpus` may narrow
  configured `jobs.allowed_cpus` but cannot widen it.
- **Lean/Lake serialization:** pass an absolute `--lock /abs/path/to/lean.lock` (shared across worktrees;
  nonblocking `flock` polling respects `stop` markers and `--wall` deadlines while queued), `--cpus 0`, and
  `LEAN_NUM_THREADS=1` (`lake` itself has no `-j` option; verify process concurrency on the target toolchain).

## Rules for agents that use them

1. Run `usage_guard.py guard --role ROLE` before starting work. Exit 1: warn (holds starts if
   `usage.hold_on_warning` is set); exit 2: stop.
2. Never poll. Start long work with `jobs.py submit` or `seat.py run --detach`, then make **one** blocking
   `wait` call with a long timeout, or `jobs.py watch NAME --then '<notify command>'` and end the turn.
3. Never build on unchecked claims: validate premises with `tools/lemma_map.py check-premises` before starting a
   proving brief, and test new claims immediately (`skills/check-first`).
4. A Lean result goes to a reviewer only after `lean_gate.py` prints `RESULT: PASS`. With a bridge module
   the gate also prints `statement fidelity: kernel-checked`; without one, fidelity is text-checked at best.
5. Search before you prove, and search again before you publish (`tools/prior_work.py --save`, then
   `--recheck SAVED.json --save-pending PENDING.json --out REVIEW.md` followed by
   `--accept PENDING.json --into SAVED.json` before release). After upgrading `prior_work.py`, regenerate every
   saved search with `--recheck --save-pending` then `--accept` so newly added sources are populated. Transient
   failures retry once within a bounded retry budget; plain searches reuse same-UTC-day successful source
   results (never reused for `--save`, `--recheck`, `--watch`, or `--refresh`, and fresh fetches invalidate
   superseded day-cache entries).
6. Before a release, `release_check.py prior-work FILE --problem N` passes on a fresh non-replay saved search,
   `release_check.py decls --old TAG --prior-work FILE --problem N` passes against the last published tag, and
   `release_check.py clone URL --ref TAG --prior-work FILE --problem N` passes on the pushed repository.

## What each tool does not do

- `lean_gate.py` checks the Lean side: build, kernel replay (`leanchecker`), an out-of-band axiom audit and the
  bridge by kernel definitional equality (`tools/lean/GateAudit.lean`), pinned packages. Its source scan is a
  heuristic pre-filter that flags metaprogramming and other constructs for a person; it is not what makes a
  PASS sound. The gate cannot tell you that the upstream statement says what the mathematician meant; that is
  what the non-vacuity witnesses and the blind back-translation in `skills/statement-check` are for. It trusts
  the Lean toolchain and the machine it runs on. Its text diff is a reviewer aid, not a proof of equivalence.
- `release_check.py decls` needs `lake`: it builds both refs and compares the elaborated declarations read
  from the built environment (`tools/lean/DeclsDump.lean`). Without Lean it fails ("not checked"). The text
  comparison it prints is a reviewer aid. The saved prior-work file it checks is a record that a search ran,
  not proof: it keeps an honest team from forgetting the search.
- `usage_guard.py` measures seat time, not tokens. Seat time is the only measure every CLI and API shares.
  Track live provider quotas directly alongside it.
- `prior_work.py` searches; it does not judge. A hit is a lead to read, not a verdict on someone's work,
  and an empty or failed source is never evidence of novelty. It covers the sources listed in its `--help`;
  mailing lists, talks and private communication are not covered.
- `palomar_check.py` is an offline static preflight only: it does not run Lean kernel elaboration, `leanchecker`,
  `lake comparator`, or second-kernel replay (`con-ron`/`nanoda`). Run `tools/lean_gate.py` and `lake comparator`
  for kernel verification.
- `packet_gate.py` is a deterministic Gate-0 hygiene auditor only: `run` executes a lightweight verifier under
  bounded `--timeout` / `--mem` limits and writes `gate0_receipt.json` (`script`, `script_sha256`, `exit_code`,
  `status`, `wall_seconds`, `stdout_sha256`); `check --packet-dir DIR` requires a receipt whenever verifier
  scripts exist (unless `--allow-no-receipt`), checks single-line `<!-- const:NAME -->VALUE<!-- /const -->`
  markers (outside Markdown fenced code blocks) against `constants.json` (example: `examples/gate0-packet/`),
  runs anti-theater AST checks, and checks `fuzz_checks` manifest shape. It explicitly does not check
  mathematical validity, Lean kernel elaboration, independent re-execution of externally written receipts, or
  fuzz regime coverage beyond manifest shape.
- `efficiency.py` summarizes logged attempts (mapping columns by header name across canonical 9/13-column logs
  and 8-column `lane`/`kept_or_reverted` logs) and/or `--seats-dir` `meta.json` telemetry (deduplicating seat
  hours once per seat). Structured rework and premature-Lean KPIs are computed only when an explicit `stage`
  column is present (reported as `n/a` otherwise), and unlogged ad-hoc work is not measured.
- `crosscheck.py` compares canonical output bytes only. It cannot prove that the two programs are independent,
  that they checked the stated quantified domain, or that an exhaustion claim holds. Two programs that share a
  generator, solver, or idea can agree and both be wrong: compare canonical witness bytes and per-condition
  outputs, replay exact exhaustion/infeasibility certificates separately, and record every shared dependency
  as the trusted base (see `docs/method/02-verification-and-evidence.md`).
