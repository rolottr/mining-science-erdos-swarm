#!/bin/sh
# One command that a reader runs to check this repository. Exit 0 only if every step passes.
# Adjust the names below. Requires elan (the toolchain is pinned in lean-toolchain).
#
# What it checks: the build; a kernel replay of every module of this repository (leanchecker; no leanchecker
# is a failure); an axiom audit and the bridge check, run by scripts/GateAudit.lean, which loads the built
# modules as data (their macros, elaborators and initializers do not run) and checks the bridge with the
# kernel's definitional equality; a source scan (a heuristic pre-filter) for constructs a result should not
# contain. What it does not check: whether the upstream statement says what the problem says, and anything
# about the proof's ideas. This script and scripts/GateAudit.lean live in the repository they check, so their
# author could change them: a reader who does not want to trust the author runs the checks with their own
# copy, for example tools/lean_gate.py from mining-science-erdos-swarm.
set -eu
cd "$(dirname "$0")"

ROOTS="MyProject Solution Challenge"      # this repository's modules: a folder, a .lean file, or both, per name
THEOREMS="MyProject.main_theorem"         # theorems whose axioms are audited
BRIDGE_MODULE="MyProject.UpstreamCheck"   # the module with the bridge theorem
BRIDGE_THEOREM="MyProject.UpstreamCheck.matches_upstream"
BRIDGE_TARGET="Upstream.erdos_N"          # an upstream theorem from the pinned package, never from ROOTS
ALLOWED="propext Classical.choice Quot.sound"
# ACCEPT_FLAGGED="reason"                 # set (in the environment) only after a person has read what the scan flags

fail() { echo "FAIL: $*"; exit 1; }

echo "== fetch Mathlib build cache (if the project uses Mathlib)"
if grep -qs mathlib lake-manifest.json; then lake exe cache get || echo "(no cache; building from source)"; fi

echo "== build"
build=""
for r in $ROOTS; do if [ -f "$r.lean" ]; then build="$build $r"; fi; done
lake build $build "$BRIDGE_MODULE"

# the .lean files of this repository and their module names
files=$(for r in $ROOTS; do [ -f "$r.lean" ] && echo "$r.lean"; [ -d "$r" ] && find "$r" -name '*.lean'; done | sort -u)
[ -n "$files" ] || fail "no Lean files under: $ROOTS"
local_mods=$(printf '%s\n' "$files" | sed 's/\.lean$//; s|/|.|g' | tr '\n' ',' | sed 's/,$//')

echo "== source scan (heuristic pre-filter; comments included: keep them clean)"
# «quoted» names are read both with the quotes dropped and as separate words, so set_option «debug».«x» and
# axiom«name» are seen
banned='(^|[^[:alnum:]_])(sorry|sorryAx|admit|native_decide|ofReduceBool|unsafe|implemented_by|trustCompiler)([^[:alnum:]_]|$)|(^|[^[:alnum:]_.'"'"'])(axiom|opaque|extern|initialize|builtin_initialize)([^[:alnum:]_'"'"']|$)|debug\.(skipKernelTC|byAsSorry)|decide[[:space:]]*\+[[:space:]]*native'
flagged='(^|[^[:alnum:]_.])(elab|elab_rules|macro|macro_rules|syntax|declare_syntax_cat|run_cmd|run_elab|run_meta|simproc|dsimproc|addDecl|addDeclCore|addAndCompile|setEnv|modifyEnv|admitGoal|mkSorry|unsafeCast|evalConst|ofReduceNat)([^[:alnum:]_]|$)|#eval|#exit|«|(^|[^[:alnum:]_])r#*"'
found=0; flag=0
for f in $files; do
  for variant in 's/«//g; s/»//g' 's/«/ /g; s/»/ /g'; do
    hits=$(sed "$variant" "$f" | grep -nE "$banned" || true)
    if [ -n "$hits" ]; then printf '%s\n' "$hits" | sed "s|^|$f:|"; found=1; fi
  done
  hits=$(grep -nE "$flagged" "$f" || true)
  if [ -n "$hits" ]; then printf '%s\n' "$hits" | sed "s|^|$f: flagged: |"; flag=1; fi
done
for lf in lakefile.lean lakefile.toml; do
  [ -f "$lf" ] || continue
  hits=$(grep -nEi 'skipKernelTC|byAsSorry|trustCompiler' "$lf" || true)
  if [ -n "$hits" ]; then printf '%s\n' "$hits" | sed "s|^|$lf:|"; found=1; fi
  hits=$(grep -nEi 'leanOptions|moreLeanArgs|weakLeanArgs|moreServerArgs' "$lf" || true)
  if [ -n "$hits" ]; then printf '%s\n' "$hits" | sed "s|^|$lf: flagged: |"; flag=1; fi
done
[ "$found" = 0 ] || fail "forbidden construct found"
if [ "$flag" = 1 ]; then
  [ -n "${ACCEPT_FLAGGED:-}" ] || fail "the lines above need a person (metaprogramming, quoted names, raw strings, compiler options); after reading them, rerun with ACCEPT_FLAGGED=\"reason\""
  echo "flagged lines accepted by a person: $ACCEPT_FLAGGED"
fi

echo "== kernel replay (leanchecker)"
checker=$(lake env sh -c 'command -v leanchecker || { [ -x "$LEAN_SYSROOT/bin/leanchecker" ] && echo "$LEAN_SYSROOT/bin/leanchecker"; }' || true)
[ -n "$checker" ] || fail "not checked: the toolchain has no leanchecker, so the kernel replay cannot run"
for r in $ROOTS; do
  if [ -f "$r.lean" ] || [ -d "$r" ]; then lake env "$checker" "$r" || fail "kernel replay of $r"; fi
done

echo "== axioms and bridge (scripts/GateAudit.lean: modules loaded as data, bridge by kernel definitional equality)"
nonce=$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')
# every module of this repository that was built, and the bridge module
mods=$(for m in $(printf '%s' "$local_mods" | tr ',' ' ') "$BRIDGE_MODULE"; do
         [ -f ".lake/build/lib/lean/$(printf '%s' "$m" | tr . /).olean" ] && echo "$m"; done | sort -u | tr '\n' ',' | sed 's/,$//')
out=$(lake env sh -c 'p=$LEAN_PATH; env -u LEAN_PATH -u LEAN_SRC_PATH "$LEAN_SYSROOT/bin/lean" --run scripts/GateAudit.lean \
        --nonce "$1" --path "$p" --modules "$2" --theorems "$3" --bridge "$4" --target "$5" --local "$6" --uses "$7"' \
      sh "$nonce" "$mods" "$(echo $THEOREMS $BRIDGE_THEOREM | tr ' ' ',')" "$BRIDGE_THEOREM" "$BRIDGE_TARGET" "$local_mods" \
      "$(echo $THEOREMS | tr ' ' ',')" 2>&1) \
  || { echo "$out"; fail "the audit did not run"; }
mine=$(printf '%s\n' "$out" | grep "^$nonce	" | cut -f2-)
for t in $THEOREMS $BRIDGE_THEOREM; do
  kind=$(printf '%s\n' "$mine" | awk -F'\t' -v t="$t" '$1=="KIND" && $2==t {print $3}')
  [ "$(printf '%s\n' "$mine" | awk -F'\t' -v t="$t" '$1=="AXIOMS" && $2==t' | wc -l | tr -d ' ')" = 1 ] || fail "no single axiom report for $t"
  [ "$kind" = theorem ] || fail "$t is a ${kind:-missing constant}, not a theorem"
  axioms=$(printf '%s\n' "$mine" | awk -F'\t' -v t="$t" '$1=="AXIOMS" && $2==t {print $3}' | tr ',' ' ')
  echo "$t: axioms [${axioms}]"
  for ax in $axioms; do
    case " $ALLOWED " in *" $ax "*) ;; *) fail "$t uses axiom $ax (allowed: $ALLOWED)" ;; esac
  done
done
br=$(printf '%s\n' "$mine" | grep -E '^BRIDGE (OK|FAIL)' || true)
[ "$(printf '%s\n' "$br" | grep -c .)" = 1 ] || fail "no single bridge result"
case "$br" in "BRIDGE OK"*) echo "bridge: $BRIDGE_THEOREM states $BRIDGE_TARGET" ;; *) fail "bridge: $(printf '%s' "$br" | cut -f2)" ;; esac
for t in $THEOREMS; do   # a bridge that proves the upstream statement on its own says nothing about these theorems
  [ "$(printf '%s\n' "$mine" | awk -F'\t' -v t="$t" '$1=="USES" && $2==t {print $3}')" = yes ] \
    || fail "bridge: the proof of $BRIDGE_THEOREM does not use $t"
  echo "bridge uses $t (its proof reaches it; this does not show that it needs it)"
done

echo "== witness scripts (if any)"
if [ -f scripts/verify_witness.py ]; then python3 scripts/verify_witness.py; fi

echo "PASS"
