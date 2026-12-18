# The Orca layer (optional)

[Orca](https://github.com/stablyai/orca) is an app that runs agent CLIs as supervised workers in git worktrees, with bots that keep memory and track
work items. Everything in this repository works without it. This folder is for people who use Orca and want a
ready set-up.

| Piece | What it gives you with Orca | Without Orca, use |
|---|---|---|
| `bot/SOUL.md` | a coordinator bot: role, standing rules, how it starts and reviews workers | any long-running agent session with `skills/swarm-coordinator` loaded |
| `bot/MEMORY.md` | the bot's memory layout: standing rules, lessons, pointers | a `research/journal.md` plus a rules file the coordinator reads at start |
| `commands.md` | the orchestration and item commands a coordinator needs, with the pitfalls, and how roles and tiers map to `worker-start --agent --model --effort` | `tools/seat.py`, `tools/jobs.py`, run folders, issues in your repository |
| skills | the same `skills/` folder, installed into the bot's home | `scripts/install_skills.sh project DIR` for any agent |

## Set-up with Orca

1. Create a bot for the coordinator (`orca bot create`, or from the app). Give it the text of `bot/SOUL.md` as
   its definition, adapted to the priorities of the person leading the run (the lead).
2. Seed its memory from `bot/MEMORY.md`: the standing rules section at least.
3. Install the skills into the bot's home folder: `scripts/install_skills.sh orca-bot <bot home folder>`.
4. Copy `swarm.example.json` to `swarm.json` in the working repository and set the providers you have. The tools
   (`seat.py`, `jobs.py`, `usage_guard.py`) work the same inside Orca workers.
5. Open one item per target (`orca bot item add`), with a done-means that is a gate, not an activity.

## What Orca adds over the plain tools

- Workers in their own worktrees, started and stopped by the coordinator, with their output readable afterwards.
- Items as the lead's record of each target, with workers and files linked to them.
- Messages between the coordinator and workers that wake the recipient, instead of polling.
- Gates: a release can wait for the lead's yes inside the tool the lead already watches.

## What it does not replace

The gates in `tools/`, the evidence labels, the prior-work search and the review rules. Orca runs agents; it does
not check mathematics.
