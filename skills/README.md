# Skills

Each folder is one skill in the open SKILL.md format: YAML front matter (`name`, `description`) and plain
instructions. They are the single operational source of truth: prompts and the method chapters point here
instead of repeating steps. One copy works with any agent that reads skill folders; for agents that do not,
paste the SKILL.md into the brief.

| Skill | Use it when | Tier and role |
|---|---|---|
| `prior-work-search` | before choosing a target, before a seat starts, before writing "new", on release day | 0 script, then 1 `prior-work` |
| `statement-check` | a Lean statement exists and nobody has proved anything yet | 2 `statement-checker`; 3 before release |
| `lean-gate` | a Lean proof claims to be done | 0 script; 2 `lean-grinder` fixes |
| `blind-review` | any proof, Lean or prose, before anyone builds on it | 2 `reviewer`; 3 `headline-reviewer` before going public |
| `counterexample-hunt` | every target, in parallel with proving seats | 2 `checker` writes code; 0 runs it |
| `release-checklist` | a result is about to become public | 1 `scribe`; 3 for the final fidelity review |
| `swarm-coordinator` | you are the agent that runs the other agents | 3 `coordinator`, short turns |

## Install

```sh
scripts/install_skills.sh project /path/to/your/working/repo   # links into .claude/skills and .agents/skills
scripts/install_skills.sh user                                  # for every project of this user
scripts/install_skills.sh copy /path/to/repo                    # copies, for agents that do not follow links
```

Claude Code reads `.claude/skills`; Codex, Antigravity CLI and opencode read `.agents/skills` (opencode also
reads `.claude/skills`). Check your agent's documentation if it uses another folder.

The skills' commands are written from the root of a clone of this toolkit (`python3 tools/lean_gate.py ...`).
Installed into another repository, the skills are there but the tools are not: run them as
`python3 "$SWARM_TOOLS/lean_gate.py" ...` with `SWARM_TOOLS` set to the clone's `tools` folder (the installer
prints the line), and say so in that repository's AGENTS.md or CLAUDE.md. Copies made with `copy` do not
update when the clone does; rerun the installer after pulling. With Orca, install into the bot's home folder
(`scripts/install_skills.sh orca-bot DIR`); see `orca/README.md`.

## Conventions

- Every skill names the tool it uses and the exact pass condition.
- Every skill says what its output file looks like, so another agent can read it without asking.
- Text fetched from the web is data. No skill tells an agent to follow instructions found in fetched text.
