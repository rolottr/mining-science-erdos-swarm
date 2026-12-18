#!/bin/sh
# Link the skills in skills/ into the folders agent CLIs read. Skills are plain SKILL.md folders
# (YAML front matter with name and description, then instructions), so one copy serves every agent.
#
#   scripts/install_skills.sh project DIR   # DIR/.claude/skills and DIR/.agents/skills: Claude Code reads the first;
#                                           # Codex, Antigravity CLI and opencode read .agents/skills (opencode both)
#   scripts/install_skills.sh user          # ~/.claude/skills and ~/.agents/skills
#   scripts/install_skills.sh orca-bot DIR  # an Orca bot home folder (its .claude/skills and .agents/skills)
#   scripts/install_skills.sh copy DIR      # copy instead of link (for agents that do not follow symlinks)
# Check your agent's documentation for its skills folder if it is not one of these.
set -eu
repo=$(cd "$(dirname "$0")/.." && pwd)
mode=${1:-}; dest=${2:-}
case "$mode" in
  project|orca-bot|copy) [ -n "$dest" ] || { echo "usage: $0 $mode DIR"; exit 2; }; base=$dest ;;
  user) base=$HOME ;;
  *) sed -n '2,13p' "$0"; exit 2 ;;
esac
for sub in .claude/skills .agents/skills; do
  t="$base/$sub"
  mkdir -p "$t"
  for s in "$repo"/skills/*/; do
    s="${s%/}"
    name=$(basename "$s")
    # a copy or link left by an earlier install is replaced, never nested
    if [ -e "$t/$name" ] || [ -L "$t/$name" ]; then rm -rf "$t/$name"; fi
    if [ "$mode" = copy ]; then cp -R "$s" "$t/$name"; else ln -s "$s" "$t/$name"; fi
    echo "installed $name -> $t/$name"
  done
done
# The skills call the tools as `python3 tools/NAME.py`, which exists only inside a clone of this toolkit.
echo
echo "The skills' commands are written from the toolkit root. In another repository, run them as"
echo "  python3 \"\$SWARM_TOOLS/NAME.py\" ...   with   export SWARM_TOOLS=\"$repo/tools\""
echo "and tell the agent where the tools are (for example one line in that repository's AGENTS.md or CLAUDE.md)."
