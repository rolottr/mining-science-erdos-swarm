---
name: lean-gate
description: 'Decide mechanically whether a Lean proof is done. Run tools/lean_gate.py; only "RESULT: PASS" counts. Use before sending a Lean result to review, before merging it, and before any release.'
---

# Lean gate

> **Where the tools are.** Commands below are written from the root of a clone of this toolkit (`tools/...`).
> From another repository, use the clone's path: `python3 "$SWARM_TOOLS/NAME.py" ...`, with `SWARM_TOOLS` set
> to the clone's `tools` folder (`scripts/install_skills.sh` prints the line).

**Recommended tier and role:** tier 0 (the gate is a script); a tier-2 `lean-grinder` fixes what it reports.

**Architecture-Freeze Before Lean:** do not launch multi-seat Lean formalization on an unsettled or contested proof architecture (early upstream bridges under `skills/statement-check` are exempt; see `skills/swarm-coordinator`). Wait until Gate 0 (`tools/packet_gate.py check`) and one fast-fail cross-family adversarial architecture review clear, then formalize the settled bridge in a single focused sprint.

## Run

```sh
python3 tools/lean_gate.py --root path/to/project \
  --module Pkg.Main --theorem Pkg.main_theorem \
  --bridge Pkg.UpstreamCheck:Pkg.UpstreamCheck.matches_upstream \
  --bridge-target Upstream.erdos_N
```

On a shared Linux compute host, run heavy Lean/Mathlib builds through `tools/jobs.py submit` with explicit
`--cpus`, `--mem`, `--wall`, a shared absolute `--lock /abs/path/to/lean.lock` file (`flock`) enclosing the
whole build or gate, and `LEAN_NUM_THREADS=1`:

```sh
python3 tools/jobs.py submit lean-build --cpus 0 --mem 12G --wall 3600 \
  --lock /abs/path/to/lean.lock -- env LEAN_NUM_THREADS=1 lake build
```

Note that `lake` does not accept a `-j` option: `--lock` serializes whole builds across worktrees, `--cpus 0`
assigns the job to one core on Linux, and `LEAN_NUM_THREADS=1` limits worker threads inside each `lean` process
(verify process-level concurrency on your target toolchain before assuming a single-process bound). Avoid running
heavy or parallel `lake`/`lean` builds on developer laptops or desktops (if a tiny local check is unavoidable, run
one build at a time under a shared `--lock` with `LEAN_NUM_THREADS=1`).

For Lean module-system packaging, `Challenge` / `Solution` splits, `comparator.json`, and independent second-kernel
verification under the registry's current rules, follow `skills/palomar-packaging` and run
`tools/palomar_check.py check --root .`.

`--bridge-target` names the pinned upstream theorem; the gate refuses `--bridge` without it, because only
the target check shows that the bridge theorem states the upstream problem. If the upstream file is vendored
into the work tree instead of a pinned lake package, add `--upstream-prefix Upstream` (its module prefix).

Try it on the toy project first: `make lean-toy` (needs `lake` on PATH) or `make demo` (works without Lean).

## Pass condition

`RESULT: PASS`, and, if a bridge was given, `statement fidelity: kernel-checked`. Anything else is not done.
`--no-build` runs only the source scan and never prints a gate result.

The checks that decide run in Lean, outside the control of the checked modules:

- `lake build` of the modules and of the bridge;
- kernel replay of every local module with the toolchain's `leanchecker` (no `leanchecker`: FAIL);
- an out-of-band axiom audit (`tools/lean/GateAudit.lean` loads the built modules as data and walks every
  constant each theorem uses): at most `propext`, `Classical.choice`, `Quot.sound`;
- the bridge, by the kernel's definitional equality between the bridge theorem's type and the target's type,
  by name; the target must be an upstream theorem, not a `def` and not one of the project's modules;
- every git package in `lake-manifest.json` at its pinned revision with no local edits.

Before them, a source scan (a heuristic pre-filter) fails early on `sorry`, `admit`, `native_decide`,
`ofReduceBool`, `trustCompiler`, `debug.skipKernelTC`, `debug.byAsSorry`, `axiom` or `opaque`, `unsafe`,
`implemented_by`, `extern`, compiler options in the lakefile, and any `set_option` except `maxHeartbeats`,
`maxRecDepth`, `synthInstance.maxHeartbeats` (extend with `--allow-set-option NAME` only for options that
cannot change what is proved, and say why in the result). It flags what it cannot judge: metaprogramming
(`macro`, `elab`, `syntax`, `initialize`, `run_cmd`, `addDecl`, `admitGoal`, ...), «quoted» names, raw strings,
imports it could not read. A flagged line fails the gate until a person reads it and reruns with
`--accept-flagged REASON`; an agent never passes that flag on its own.

## When it fails

- Fix the cause; do not work around the check. A proof that needs `native_decide` is a computer-assisted result
  and is labelled that way; it does not pass this gate.
- If the bridge fails but the main build passes, the project's statement is not the upstream statement. That is a finding:
  report it, do not weaken the bridge.

## What it does not check

Whether the definitions or the upstream statement mean what the problem means (that is `statement-check`),
whether the result is new (that is `prior-work-search`), or whether the prose describes it honestly (that is
`release-checklist`). It trusts the Lean toolchain and kernel and the machine it runs on.

## Output

Paste the full gate output into the result file, with the toolchain and Mathlib versions. Reviewers read it
before the proof.

## With Orca / without Orca

The same. The gate is a script; any agent or CI job can run it.
