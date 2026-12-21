---
name: palomar-packaging
description: 'Package a Lean 4 result repository for a formal-proof registry such as Palomar: port to the Lean module system, build the Challenge/Solution split and comparator.json, author formalization.yaml, dry-run comparator and second-kernel verifiers, and prepare the human-submitted registry package.'
---

# Palomar packaging

> **Where the tools are.** Commands below are written from the root of a clone of this toolkit (`tools/...`).
> From another repository, use the clone's path: `python3 "$SWARM_TOOLS/NAME.py" ...`, with `SWARM_TOOLS` set
> to the clone's `tools` folder (`scripts/install_skills.sh` prints the line).

**Recommended tier and role:** tier 2 `lean-grinder` for the module-system port and dry runs; tier 1 `scribe` for
metadata and static checks; a human pushes, triggers external workflows, submits, and registers (`NORMS.md`).

Use this skill when packaging an already gated Lean 4 repository (`skills/lean-gate`) for a formal-proof registry
that enforces the Lean module system, a `Challenge` / `Solution` comparator split, and independent second-kernel
verification (`con-ron` / `nanoda`). Skeleton files live in `templates/result-repo/`.

## Current registry requirements (re-read the registry's current rules before packaging)

Registry rules evolve; verify the target registry's current submission contract before starting a port. Under the
Palomar Registry contract this procedure was written against:

- **Toolchain & module system:** Lean v4.35.0-rc2+ (typically current Mathlib v4.37.0), with `lean-toolchain`
  matching the Mathlib dependency's own `lean-toolchain`, and every project `.lean` file starting with `module`.
- **Size limits:** every `.lean` file at or below 10,000 lines; `Challenge.lean` at or below 1,000 lines and
  100 KiB (`tools/palomar_check.py` accepts `--max-lean-lines`, `--max-challenge-lines`, and
  `--max-challenge-bytes` if these limits change).
- **Metadata & queue:** root `formalization.yaml` (schema `v0.4`), root `comparator.json`, and a one-active-submission
  queue (`POST /api/submit` -> mechanical verification -> editorial review -> `GET /api/review` -> `POST /register`).

## 1. Before porting (no build lock needed)

1. **Packaging-day prior-work recheck.** Outside repositories and registry entries can appear within hours of a
   release. Re-run `tools/prior_work.py` (plus an optional manual GitHub code search `erdos_<N> language:Lean` and
   a direct registry check) on packaging day. Record any newer external work factually by date in `README.md` and
   `formalization.yaml` without judging its correctness; if a stronger external numerical record exists, credit it
   first and state clearly that your claim is the strongest kernel-verified bound rather than the numerical record.
2. **Read the baseline CI log.** Inspect the previous release's build log for pre-existing linter warnings
   (`unusedSectionVars`, `unusedVariables`, `haveI`/`letI`, deprecated lemmas) so you fix them up front.
3. **Pre-check API diffs across toolchains.** Before taking a shared compute build lock, compare the identifiers
   your proofs use against both the old and target Mathlib and core (`Init`/`Std`) trees (including `alias`
   deprecations, binder renames, and tactic patterns that try to unfold non-exposed library definitions).
4. **Generate idempotently from git.** Read clean baseline sources with `git show <tag>:<path>` rather than
   mutating a dirty working tree in place, and verify the exact committed tree (`git archive HEAD`) before handoff.

## 2. Port to the Lean `module` system

1. **Toolchain and manifest alignment.** Meet the registry's current toolchain floor, ensure `lean-toolchain` matches
   the Mathlib dependency's `lean-toolchain`, and **never hand-edit or re-serialize `lake-manifest.json`** — commit
   the exact canonical file Lake writes.
2. **Every `.lean` file needs a `module` header.** This includes proof modules, `Challenge.lean`, `Solution.lean`,
   and helper/audit scripts such as `templates/result-repo/scripts/GateAudit.lean`:
   - Plain comments (`--`, `/- ... -/`) may precede `module` (never `/-- ... -/` or `/-! ... -/`). Place
     `import` / `public import` / `meta import` immediately after `module`, and put module docstrings (`/-! ... -/`)
     **after** imports.
   - Mark top-level `main` as `public` (e.g. `public unsafe def main`) in any script invoked via `lean --run`.
   - Use `public import` where exported signatures require it, and `@[expose] public section` around public
     definitions and theorems.
3. **Module-system pitfalls to expect:**
   - **Opaque non-exposed definitions:** imported `def`s not marked `@[expose]` cannot be unfolded by `simp`,
     `rcases`, or `rfl`. Prove small helper lemmas from the library's public API instead of unfolding.
   - **Private helpers:** a `public` theorem cannot reference a `private` helper inside `@[expose] public section`;
     remove `private` on helpers used by public theorems (`private example` checks remain allowed).
   - **No `#eval` + `getEnv` theorem checks:** under the module system, `#eval` sees imported theorems as
     `axiomInfo` (proofs unloaded). Replace `#eval` statement checkers with kernel-checked declarations
     (`private example : expected := @Theorem`, using `@` when the theorem starts with implicit binders) or
     out-of-band `lean --run` scripts using `importModules`.
   - **Prefix and scope order:** `omit ... in` and `open ... in` must appear **before** any `/-- ... -/` doc
     comment. Close dotted namespaces explicitly (`namespace A.B` closes with `end A.B`, never a bare `end`).
     Because `linter.unusedSectionVars` counts proof usage, rebuild and re-read warnings after each `omit` edit —
     removing one unused variable can expose another on the next pass. Do not silence linters with disallowed
     `set_option` directives.
   - **Default targets:** if a library has no umbrella root module file, list explicit module targets in
     `defaultTargets` in `lakefile.toml` so plain `lake build` succeeds.

## 3. Challenge / Solution split and `comparator.json`

1. **Preserve public theorem names via backing names.** `Solution.lean` cannot re-declare a theorem name already
   declared in an imported module. Rename internal headline theorems in proof modules to `*_thm` backing names
   using comment-aware renaming (excludes `Challenge`/`Solution` by default, preserves comments, strings, CRLF,
   and file modes, and refuses collisions with existing identifiers unless `--force` is passed):

   ```sh
   python3 tools/palomar_check.py rename --root . --from main_theorem --to main_theorem_thm --apply
   ```

   Then declare the exact public theorem names in `Solution.lean` calling the `*_thm` backing proofs (see
   `templates/result-repo/Solution.lean`). Update any generator scripts that emit backing theorem files so
   regeneration matches byte for byte.
2. **Author `Challenge.lean` for high trust** (skeleton: `templates/result-repo/Challenge.lean`).
   - Import only high-trust libraries (`Mathlib` / `Init` / `Std`), never project proof modules.
   - Restate every definition reached by the compared theorem statements verbatim in matching `open` / `variable`
     scope contexts (generate from the source files rather than retyping numerals or binders).
   - State every compared theorem with `:= by sorry` and zero `sorry` or `axiom` outside compared theorem proofs.
   - **Declaration-closure rule:** `lake comparator` walks constants through definition values too. Any supporting
     lemma cited inside a compared definition (whose generated `_private` simp helpers differ across modules) must
     also be listed in `theorem_names` in `comparator.json` so it is compared by statement rather than proof term.
3. **Run static preflight checks offline.** Verify module headers, size limits, `comparator.json`, `Challenge` /
   `Solution` statement and restated-definition identity, banned constructs, and `formalization.yaml` structure:

   ```sh
   python3 tools/palomar_check.py check --root .
   python3 tools/palomar_check.py check --self-test
   ```

   `palomar_check.py` is a static preflight only; it does not run Lean kernel elaboration or `lake comparator`.

## 4. `formalization.yaml` and metadata hygiene

- Place `formalization.yaml` at the repository root (see `templates/result-repo/formalization.yaml`).
- Include all schema-required top-level sections (`version`, `project` with non-empty `name`/`authors`/`license`,
  `sources`, `automation`, `review`) plus recommended sections (`classification`, `status`, `fidelity`,
  `alignment`, and `repository.role`). For original proofs, include a `type: "original-proof"` source with
  `relationship: "other"` (and `background` / `other` for references); source-based formalizations use
  `formalizes`, `adapts`, or `independently-proves`.
- Keep `status.scope` strictly honest: state exact ranges, conditions, and what remains open.
- Verify author name, maintainer handle, license, and contact/email policy match across `README.md`,
  `CITATION.cff`, `NOTICE` (template: `templates/result-repo/NOTICE`), `formalization.yaml`, and every commit
  (`git log --format='%an <%ae> | %cn <%ce>' | sort -u`).

## 5. Compute-host dry runs and second-kernel checks

Run all heavy builds on a dedicated Linux compute host under the shared build lock using `tools/jobs.py submit`
with `--cpus 0 --mem 12G --wall 3600 --lock /abs/path/to/lean.lock` and `LEAN_NUM_THREADS=1`, then one blocking
`tools/jobs.py wait` (`skills/lean-gate`):

1. **Real `.lake/packages` for `lake comparator`.** If a sandboxed comparator rejects a symlinked `.lake/packages`
   directory, copy or hardlink (`cp -al`) a verified matching packages directory into a real `.lake/packages`
   inside the build tree, verify every package revision matches `lake-manifest.json`, and run:

   ```sh
   lake env lean Challenge.lean    # verify only the expected theorem `sorry` warnings
   lake build
   lake comparator --config comparator.json
   ```

   Expect `Your solution is okay!` alongside a clean `tools/lean_gate.py` `RESULT: PASS`.
2. **Second-kernel dry run (`con-ron` / `nanoda`) and large-divisor OOM avoidance.** For proofs with large
   `decide +kernel` witnesses or multi-megabit literals, export with `lake env leanexport` and dry-run every
   independent kernel (`con-ron`, `nanoda`) under a memory cap before handoff. Large-divisor `Nat.div` / `Nat.mod`
   on huge literals can cause unbounded memory growth in `con-ron`; replace large-divisor divisions with bit-shift
   splits (`>>>`, parenthesizing `(a * b) >>> n` because `>>>` binds tighter than `*`) backed by symbolic
   equivalence lemmas (`Nat.shiftRight_eq_div_pow`, `Nat.div_add_mod`).
3. **Verify the exact committed tree.** Export `git archive HEAD` into a fresh empty directory (or
   `git archive --prefix=repo/ HEAD` extracted without `--strip-components=1`), verify `git ls-files` checksums
   match the checkout, delete any stale `.lake/build`, and confirm `lake build`, `verify.sh`, and
   `lake comparator` all pass on the exact commit to hand off.

## 6. Advisory preflight and human-submitted registry lifecycle (`NORMS.md`)

**Binding rule (`NORMS.md`):** agents prepare packages, workflow files, and exact request payloads; a **human**
reads them and executes every external push, workflow trigger, submission, and registration.

1. **Prepare the advisory preflight workflow.** Copy `templates/result-repo/palomar-preflight.yml.example` to
   `.github/workflows/palomar-preflight.yml`, check the registry's current `submission.yml` workflow schema and
   pinned commit SHA, fill in the inputs (`repository`, `commit`, `pipeline_commit`, `request_id`, `mode`,
   `execution_profile`, and `options` carrying `comparator_config_path` and the maintainer relationship label), and
   hand the verified commit to the human to push and trigger. Once the human runs preflight, confirm the report
   passes with zero errors, high Challenge trust, and every report `sha256` matching `git show HEAD:<path>`.
2. **Prepare the sequential submission and registration handoff.** Respect the registry's one-active-submission
   queue:
   - Prepare the exact `POST /api/submit` request payload (repository, pinned commit SHA, maintainer relationship)
     and stop for the human to submit.
   - After mechanical verification and editorial review complete, read `GET /api/review`, verify
     `blocking_problems_identified` equals `false`, and record the exact `review_sha256` (if any blocking problem
     is flagged, stop and report it to the lead).
   - Prepare the exact `POST /register` request payload with the recorded `review_sha256` and stop for the human to
     register.

## Output

- Updated Lean module-system repository (`Challenge.lean`, `Solution.lean`, `comparator.json`, root
  `formalization.yaml`, `NOTICE`, `lake-manifest.json`, `verify.sh`, and preflight workflow draft);
- Passing `tools/palomar_check.py check`, `tools/lean_gate.py`, and `lake comparator` outputs, plus the human-run
  preflight report with matching SHA-256 digests and exact prepared submission/registration payloads;
- Clean worktree and temporary scratch directories removed by the coordinator after merge and verification.

## With Orca / without Orca

The same. With Orca, attach the prepared package, preflight report link, commit SHA, and request payload to the
release item behind a human gate; without Orca, track the checklist in the repository's release issue or pull
request.
