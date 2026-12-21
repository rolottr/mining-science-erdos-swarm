#!/bin/sh
# make demo: the whole loop on a toy problem, in about a minute, with no API key and no network.
#
# Three scripted "provers" and one "reviewer" (examples/demo/mock_agent.py) run through the real seat
# runner, the real Lean gate and the real attempt log. Two provers fail in common ways (a leftover sorry,
# a vacuous statement), the third succeeds, the reviewer signs off only on the gated result.
# With a Lean toolchain on PATH (lake, Lean 4.37.0) every gate step runs. Without one, the demo still
# runs the source scan and the statement diff, and says which checks it skipped.
set -eu
repo=$(cd "$(dirname "$0")/.." && pwd)
py=${PYTHON:-python3}

for req in "$repo/tools/seat.py" "$repo/tools/lean_gate.py" "$repo/tools/attempts.py" "$repo/tools/usage_guard.py" "$repo/examples/demo/mock_agent.py"; do
  [ -f "$req" ] || { echo "demo FAIL: missing required file $req" >&2; exit 1; }
done

work=$(mktemp -d "${TMPDIR:-/tmp}/mining-science-demo.XXXXXX")
trap 'rm -rf "$work"' EXIT
cp -R "$repo/examples/toy-lean" "$work/toy"
rm -rf "$work/toy/.lake"
mkdir -p "$work/runs"
cat > "$work/swarm.json" <<EOF
{"runs_dir": "$work/runs",
 "providers": {
   "mock-a": {"family": "mock-family-a", "max_concurrent": 1, "cmd": ["$py", "$repo/examples/demo/mock_agent.py", "{brief_file}", "{workdir}"], "stdin": "none", "result": "stdout", "max_runs_per_hour": 10},
   "mock-b": {"family": "mock-family-b", "max_concurrent": 1, "cmd": ["$py", "$repo/examples/demo/mock_agent.py", "{brief_file}", "{workdir}"], "stdin": "none", "result": "stdout", "max_runs_per_hour": 10}}}
EOF
export SWARM_CONFIG="$work/swarm.json"
log="$work/attempts.tsv"

if "$py" -c 'import sys; sys.path.insert(0, sys.argv[1]); import lean_gate; sys.exit(0 if lean_gate.find_lake() else 1)' "$repo/tools"; then
  mode="--theorem ToyErdos.toy_conjecture_holds --bridge ToyErdos.UpstreamCheck:ToyErdos.UpstreamCheck.matches_upstream --bridge-target ToyUpstream.toy_conjecture --upstream-prefix ToyUpstream"
  full=1
  echo "Lean found: full gate (build, kernel replay, out-of-band axiom audit, kernel bridge; the source scan is a pre-filter and the statement diff a reviewer aid)."
else
  mode="--no-build --statement-gate --upstream-prefix ToyUpstream"
  full=0
  echo "No lake found: build, kernel replay, axiom audit and kernel bridge are skipped; the source scan runs and the statement diff gates (a demo stand-in, not a gate result)."
fi

fail() {
  echo "demo FAIL: $*" >&2
  exit 1
}

run_seat() {
  name=$1; prov=$2; brief=$3; shift 3
  out="$work/seat-$name.out"
  set +e
  "$py" "$repo/tools/seat.py" run --provider "$prov" --brief "$brief" --workdir "$work/toy" --name "$name" "$@" > "$out" 2>&1
  rc=$?
  set -e
  sed 's/^/  /' "$out"
  [ "$rc" -eq 0 ] || fail "seat.py failed for $name (exit $rc)"
  [ -s "$work/runs/$name/result.md" ] || fail "missing result.md for $name"
}

run_gate() {
  name=$1
  out="$work/gate-$name.txt"
  set +e
  # shellcheck disable=SC2086
  "$py" "$repo/tools/lean_gate.py" --root "$work/toy" --module ToyErdos.Solution $mode \
    --upstream "$work/toy/upstream/ToyUpstream/Problem.lean" --upstream-name toy_conjecture --ours-name ToyStatement > "$out" 2>&1
  GATE_RC=$?
  set -e
  sed 's/^/    /' "$out"
}

attempt() {
  name=$1; role=$2; expect_gate_rc=$3; expect_pattern=$4
  printf 'ROLE: %s\nTask: prove ToyUpstream.toy_conjecture (see prompts/proving-seat-round.md for the real brief).\n' "$role" > "$work/brief-$name.md"
  echo; echo "== seat $name ($role)"
  run_seat "$name" mock-a "$work/brief-$name.md"
  sed 's/^/  agent says: /' "$work/runs/$name/result.md"
  echo "  gate:"
  run_gate "$name"
  [ "$GATE_RC" -eq "$expect_gate_rc" ] || fail "gate for $name exited $GATE_RC, expected $expect_gate_rc"
  grep -Eq "$expect_pattern" "$work/gate-$name.txt" || fail "gate output for $name did not match expected pattern: $expect_pattern"
  if [ "$GATE_RC" -eq 0 ]; then
    kept=yes
    res="gate PASS"
    [ "$full" = 1 ] || res="scan passed (not a gate result)"
  else
    kept=no
    res="gate FAIL: $(grep -E '^(FAIL|AID)' "$work/gate-$name.txt" | head -2 | tr '\n' ' ')"
  fi
  add_out="$work/add-$name.out"
  "$py" "$repo/tools/attempts.py" add --file "$log" --problem toy --seat "$name" --family mock-family-a \
    --hypothesis "$role" --ran "seat.py + lean_gate.py" --result "$res" --kept "$kept" > "$add_out" 2>&1
  sed 's/^/  /' "$add_out"
}

attempt seat-1 prover-sorry 1 'banned:.*sorry'
if [ "$full" = 1 ]; then
  attempt seat-2 prover-vacuous 1 'FAIL.*(bridge|build)'
  attempt seat-3 prover-good 0 'RESULT: PASS'
else
  attempt seat-2 prover-vacuous 1 'only in ours: n < 0'
  attempt seat-3 prover-good 0 'RESULT: SCAN ONLY'
fi

echo; echo "== blind review by another family (mock-b), reading only the gate output"
printf 'ROLE: reviewer\nGATE_OUTPUT: %s\n' "$work/gate-seat-3.txt" > "$work/brief-review.md"
run_seat review-1 mock-b "$work/brief-review.md" --review-of seat-3
sed 's/^/  reviewer says: /' "$work/runs/review-1/result.md"
grep -qi 'Blind review' "$work/runs/review-1/result.md" || fail "unexpected reviewer output"

echo; echo "== attempt log (read this before the next attempt)"
"$py" "$repo/tools/attempts.py" check --file "$log" > "$work/att-check.out" 2>&1 || fail "attempts.py check failed"
"$py" "$repo/tools/attempts.py" show --file "$log" --problem toy --all > "$work/att-show.out" 2>&1
sed 's/^/  /' "$work/att-show.out"
grep -q '3 earlier attempts on toy (1 kept)' "$work/att-show.out" || fail "unexpected attempt count in log"

echo; echo "== seat usage recorded by the runner"
"$py" "$repo/tools/usage_guard.py" report --hours 1 > "$work/usage-rep.out" 2>&1
sed 's/^/  /' "$work/usage-rep.out"
"$py" "$repo/tools/usage_guard.py" guard > "$work/usage-guard.out" 2>&1
sed 's/^/  guard: /' "$work/usage-guard.out"
grep -q '^ok:' "$work/usage-guard.out" || fail "usage_guard did not report ok"

echo; echo "== Gate-0 packet audit (examples/gate0-packet) and efficiency summary"
"$py" "$repo/tools/packet_gate.py" check --packet-dir "$repo/examples/gate0-packet" --require-fuzz > "$work/gate0.out" 2>&1 || fail "packet_gate check failed on examples/gate0-packet"
sed 's/^/  /' "$work/gate0.out"
"$py" "$repo/tools/efficiency.py" --attempts "$log" --seats-dir "$work/runs" > "$work/eff.out" 2>&1 || fail "efficiency.py failed on demo log"
sed 's/^/  /' "$work/eff.out"
grep -q 'stage column missing' "$work/eff.out" || fail "efficiency.py did not report missing stage caveat on 9-col demo log"

echo
if [ "$full" = 0 ]; then
  echo "Demo finished in scan-only mode. Seat 2's vacuous statement was caught by the textual statement diff;"
  echo "with Lean installed, the kernel bridge rejects it, which is the check that counts."
else
  echo "Demo finished: seat 1 failed the source scan; seat 2's theorem built with standard axioms, but the kernel"
  echo "bridge showed it does not prove the upstream statement; seat 3 passed every check; the reviewer from"
  echo "another family read the gate output of seat 3 and raised no objection."
fi
