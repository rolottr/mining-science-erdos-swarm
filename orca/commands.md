# Orca commands for a coordinator

The commands a coordinator needs, with conventions that work and common pitfalls. Check `orca <command> --help` for the current options; Orca changes. Each section ends with the
equivalent without Orca.

## Items: one per target or decision

```sh
orca bot item add --title "Problem N: close the case k = 3" \
  --done-means "lean_gate PASS with bridge to Upstream.erdos_N at k = 3, blind review by another family" \
  --status in-progress
orca bot item link <item> <worker or file or URL>
orca bot item comment <item> --text "<what the lead would want to read later>"
orca bot item done <item> --note "<evidence>"   # only when the done-means is met
orca bot item cancel <item> --reason "<why>"     # dropped
```

Conventions:

- Done-means is a gate ("lean_gate PASS ..."), never an activity ("work on problem N").
- One item per target. A worker is linked to exactly one item.
- Comments are for the lead: decisions, results, costs. Not progress chatter.

Without Orca: an issue per target in your working repository, with the done-means as a checklist.

## Workers: one per brief

```sh
orca orchestration worker-start --spec-file brief.md --agent <claude|codex|...> --model <id> --effort <level> \
  --worktree new-child --name <seat-name> --item <item>
orca orchestration worker-show --dispatch <dispatch>   # state, without reading the whole output
orca orchestration worker-read --dispatch <dispatch>   # bounded output when it has finished
orca orchestration worker-stop --dispatch <dispatch>
orca orchestration worker-start --task <task> --retry-of <dispatch> --agent <...>   # retry the existing task in the same workspace
orca orchestration worker-start --spec-file brief-v2.md --agent <...> --worktree new-child --item <item>   # revised brief: new task referencing earlier output
```

Conventions:

- The brief is a file (`--spec-file`), kept in the run folder, so it can be read later. Note that `--task` / `--retry-of` and `--spec-file` are mutually exclusive: use `--task <task> --retry-of <dispatch>` to retry an existing task, or start a new task with `--spec-file brief-v2.md` referencing the earlier run's output inside the brief.
- A worker reports with one message when done; the coordinator does not poll it.
- A stalled worker is stopped and either retried on the same task (`--task <task> --retry-of <dispatch>`) or replaced by a fresh task with a revised `--spec-file` that points at its previous output, rather than prompted again in place.
- Reviewers are started with another `--agent` family and a brief that does not contain the author's verdict.

Without Orca: `tools/seat.py run --role <role> --name <seat> --brief brief.md --workdir wt/<seat> --detach`, then
`tools/seat.py wait <seat>`; a git worktree per seat (`git worktree add wt/<seat>`).

### Roles and tiers as worker-start options

Each role in `swarm.json` (`docs/method/03-seats-and-budget.md`, agent tiers) maps to one `worker-start` call:
the role's provider is the `--agent`, its model is `--model`, its effort is `--effort`.

| Provider in `swarm.json` | `--agent` | `--model` | `--effort` |
|---|---|---|---|
| `claude` | `claude` | the role's model | the role's effort (low to max) |
| `codex` | `codex` | the role's model | the role's effort |
| `antigravity` | `antigravity` | the role's model (`agy models` lists them) | the role's effort |
| `opencode` | `opencode` | `provider/model` (needs an existing worktree) | not supported; put the variant in the model |

```sh
# tier 1 scribe, tier 2 lean-grinder, tier 3 prover: the same command at different tiers
orca orchestration worker-start --spec-file scoreboard.md --agent <scribe provider> --model <scribe model> --effort low ...
orca orchestration worker-start --spec-file grind.md --agent <grinder provider> --model <grinder model> --effort medium ...
orca orchestration worker-start --spec-file closing.md --agent <prover provider> --model <prover model> --effort high ...
```

Tier 0 work never gets a worker: the coordinator runs the script, or `jobs.py watch --then` wakes it. Before a
tier-3 worker, run `python3 tools/usage_guard.py guard --role <role>`; exit 2 means the tier's daily cap is spent.
A reviewer's `--agent` must be a different family from the author's, at every tier.

## Messages

```sh
orca orchestration send --to <recipient> --subject "<short>" --body "<text>"          # worker or coordinator
orca orchestration check                                                             # read your own messages
orca orchestration reply --id <message> --body "<text>"
orca orchestration ask --question "<question with context>" --options "a,b,c"   # a worker asks the coordinator
```

Conventions:

- Workers end with one completion message: status, three-sentence summary, path to the result file.
- Questions from workers go through `ask`, not through files the coordinator might not read.
- Status to the lead goes in the lead's chat or item comments on schedule, not as a stream of messages.

Without Orca: the result file in the run folder is the completion message; `jobs.py watch --then '<notifier>'`
wakes the coordinator.

## Gates

```sh
orca orchestration gate-create --task <task> --question "Submit problem N vX.Y.Z to the registry?" \
  --options '["yes","no","later"]'
```

Use a gate for every registry submission, upstream pull request and public post. The release waits until the
lead answers.

Without Orca: a pull request in your own repository with the release checklist; the lead merges.

## Memory

```sh
orca bot memory forget --fact "<the exact line to remove>"
```

See `bot/MEMORY.md` for the layout.

## Pitfalls

- **Polling workers** with repeated `worker-show` or reading outputs in a loop: as expensive as any other polling.
  Wait for the completion message.
- **Relayed status**: a second chat that relays the lead's questions into the coordinator's queue interrupts its
  work every time. Give the lead one place to read status.
- **Two items per worker**: a worker linked to two items appears in both histories, and neither reads clearly.
  Link each worker to one item.
- **Workers editing another worker's worktree**: give reviewers pinned copies, not paths into a live worktree.
- **Ids in public files**: Orca session, dispatch, task and message ids are internal; `scripts/sanitize_scan.py`
  blocks them from commits.
