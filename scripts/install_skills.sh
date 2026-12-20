#!/bin/sh
# Link or copy the skills in skills/ into the folders agent CLIs read. Skills are plain SKILL.md folders
# (YAML front matter with name and description, then instructions), so one copy serves every agent.
#
#   scripts/install_skills.sh [--backup] project DIR   # DIR/.claude/skills and DIR/.agents/skills
#   scripts/install_skills.sh [--backup] user          # ~/.claude/skills and ~/.agents/skills
#   scripts/install_skills.sh [--backup] orca-bot DIR  # an Orca bot home folder
#   scripts/install_skills.sh [--backup] copy DIR      # copy instead of link
#
# Safety: preflights both destination trees before modifying anything. Unchanged symlinks to this checkout
# and unmodified managed copies are updated in place. Any foreign file, foreign directory, edited copy, or
# link to another location is refused by default; pass --backup to move colliding originals to unique
# recoverable backup paths before installing.
set -eu
repo=$(cd "$(dirname "$0")/.." && pwd)
backup=0
mode=""
dest=""
for arg in "$@"; do
  case "$arg" in
    --backup) backup=1 ;;
    -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
    *)
      if [ -z "$mode" ]; then mode=$arg
      elif [ -z "$dest" ]; then dest=$arg
      else echo "unexpected argument: $arg" >&2; exit 2
      fi
      ;;
  esac
done
case "$mode" in
  project|orca-bot|copy) [ -n "$dest" ] || { echo "usage: $0 [--backup] $mode DIR" >&2; exit 2; }; base=$dest ;;
  user) base=$HOME ;;
  *) sed -n '2,13p' "$0" >&2; exit 2 ;;
esac

python3 - "$repo" "$mode" "$base" "$backup" <<'PY'
import datetime as dt
import hashlib
import json
import os
import shutil
import sys
import tempfile

repo, mode, base, backup_flag = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4] == "1"
skills_src = os.path.join(repo, "skills")
skill_names = sorted(
    d for d in os.listdir(skills_src)
    if os.path.isdir(os.path.join(skills_src, d)) and os.path.isfile(os.path.join(skills_src, d, "SKILL.md"))
)
if not skill_names:
    sys.exit("install_skills: no skills found under %s" % skills_src)


def tree_digest(path):
    """Deterministic SHA-256 of every file path and content under a directory."""
    h = hashlib.sha256()
    for dp, dn, fn in os.walk(path):
        dn.sort()
        for f in sorted(fn):
            full = os.path.join(dp, f)
            rel = os.path.relpath(full, path).replace(os.sep, "/")
            if os.path.islink(full):
                h.update(("L:" + rel + "->" + os.readlink(full) + "\0").encode("utf-8"))
            else:
                h.update(("F:" + rel + "\0").encode("utf-8"))
                with open(full, "rb") as fh:
                    while True:
                        chunk = fh.read(65536)
                        if not chunk:
                            break
                        h.update(chunk)
                h.update(b"\0")
    return h.hexdigest()


src_digests = {name: tree_digest(os.path.join(skills_src, name)) for name in skill_names}
sub_dirs = [os.path.join(base, ".claude", "skills"), os.path.join(base, ".agents", "skills")]
MANIFEST_NAME = ".mining-science-skills-manifest.json"


def load_manifest(target_root):
    p = os.path.join(target_root, MANIFEST_NAME)
    if not os.path.isfile(p):
        return {}
    try:
        data = json.loads(open(p, encoding="utf-8").read())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_manifest(target_root, data):
    p = os.path.join(target_root, MANIFEST_NAME)
    fd, tmp = tempfile.mkstemp(dir=target_root, prefix=".manifest-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def classify_target(target_root, name, manifest):
    dest = os.path.join(target_root, name)
    src = os.path.join(skills_src, name)
    if not os.path.lexists(dest):
        return "absent"
    if os.path.islink(dest):
        try:
            link_target = os.readlink(dest)
            resolved = os.path.normpath(os.path.join(target_root, link_target)) if not os.path.isabs(link_target) else os.path.normpath(link_target)
            if os.path.realpath(resolved) == os.path.realpath(src):
                return "managed-link"
        except OSError:
            pass
        return "collision:foreign-symlink"
    if os.path.isdir(dest):
        digest = tree_digest(dest)
        recorded = manifest.get(name)
        if digest == src_digests[name] or (isinstance(recorded, str) and digest == recorded):
            return "managed-copy"
        return "collision:foreign-or-edited-dir"
    return "collision:existing-file"


def unique_backup_path(target_root, name):
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    pid = os.getpid()
    for n in range(1, 10000):
        cand = os.path.join(target_root, "%s.backup.%s.%d.%d" % (name, stamp, pid, n))
        if not os.path.lexists(cand):
            return cand
    raise RuntimeError("could not allocate backup path for %s" % name)


# Phase 1: Preflight BOTH destination trees before modifying anything.
manifests = {sub: load_manifest(sub) for sub in sub_dirs}
plan = []
collisions = []
for sub in sub_dirs:
    for name in skill_names:
        state = classify_target(sub, name, manifests[sub])
        plan.append((sub, name, state))
        if state.startswith("collision:"):
            collisions.append((os.path.join(sub, name), state.split(":", 1)[1]))

if collisions and not backup_flag:
    sys.stderr.write("install_skills: refusing to overwrite existing unmanaged path(s):\n")
    for path, why in collisions:
        sys.stderr.write("  - %s (%s)\n" % (path, why))
    sys.stderr.write("Move or remove them, or rerun with --backup to move originals to unique backup paths.\n")
    sys.exit(1)

# Phase 2: Execute staged atomic installs.
for sub in sub_dirs:
    os.makedirs(sub, exist_ok=True)

for sub, name, state in plan:
    dest = os.path.join(sub, name)
    src = os.path.join(skills_src, name)
    staged = os.path.join(sub, ".staging-%s-%d" % (name, os.getpid()))
    if os.path.lexists(staged):
        if os.path.isdir(staged) and not os.path.islink(staged):
            shutil.rmtree(staged)
        else:
            os.unlink(staged)

    if mode == "copy":
        shutil.copytree(src, staged)
    else:
        os.symlink(src, staged)

    old_tmp = None
    if state.startswith("collision:"):
        bpath = unique_backup_path(sub, name)
        os.rename(dest, bpath)
        print("backed up %s -> %s" % (dest, bpath))
    elif state in ("managed-link", "managed-copy"):
        old_tmp = os.path.join(sub, ".old-%s-%d" % (name, os.getpid()))
        if os.path.lexists(old_tmp):
            shutil.rmtree(old_tmp) if (os.path.isdir(old_tmp) and not os.path.islink(old_tmp)) else os.unlink(old_tmp)
        os.rename(dest, old_tmp)

    try:
        os.rename(staged, dest)
    except BaseException:
        if old_tmp and os.path.lexists(old_tmp) and not os.path.lexists(dest):
            os.rename(old_tmp, dest)
        if os.path.lexists(staged):
            shutil.rmtree(staged) if (os.path.isdir(staged) and not os.path.islink(staged)) else os.unlink(staged)
        raise

    if old_tmp and os.path.lexists(old_tmp):
        shutil.rmtree(old_tmp) if (os.path.isdir(old_tmp) and not os.path.islink(old_tmp)) else os.unlink(old_tmp)

    if mode == "copy":
        manifests[sub][name] = src_digests[name]
    else:
        manifests[sub].pop(name, None)
    print("installed %s -> %s" % (name, dest))

for sub in sub_dirs:
    if manifests[sub]:
        save_manifest(sub, manifests[sub])
    else:
        mp = os.path.join(sub, MANIFEST_NAME)
        if os.path.isfile(mp):
            os.unlink(mp)
PY

echo
echo "The skills' commands are written from the toolkit root. In another repository, run them as"
echo "  python3 \"\$SWARM_TOOLS/NAME.py\" ...   with   export SWARM_TOOLS=\"$repo/tools\""
echo "and tell the agent where the tools are (for example one line in that repository's AGENTS.md or CLAUDE.md)."
