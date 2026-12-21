---
name: release-checklist
description: 'Steps before a result becomes public or gets a new version - gate, statement check, review, prior-work recheck on release day, README wording, declaration diff, public-clone verification, evidence labels. Agents prepare; a human publishes registry entries and upstream pull requests.'
---

# Release checklist

> **Where the tools are.** Commands below are written from the root of a clone of this toolkit (`tools/...`).
> From another repository, use the clone's path: `python3 "$SWARM_TOOLS/NAME.py" ...`, with `SWARM_TOOLS` set
> to the clone's `tools` folder (`scripts/install_skills.sh` prints the line).

**Recommended tier and role:** tier 1 `scribe` prepares the checklist, README and notes; tier 3 `headline-reviewer` does the final statement-fidelity review; a human submits.

Copy this list into the release issue or the result file and tick each line with evidence (a command output or a
link). Skeleton repository: `templates/result-repo/`.

> **Private-hold option:** Not every verified partial result has to be published immediately. If the lead
> chooses to hold a promising partial lead private while pursuing a full proof, keep the same verification
> discipline (dated prior-work record, `skills/lemma-map`, `skills/blind-review`, `skills/lean-gate`) and run
> this checklist when the lead clears publication.

## Before the first public version (preliminary)

- [ ] `lean_gate.py` prints `RESULT: PASS` (paste the output) — or, for computer-assisted parts, two independent
      programs and `crosscheck.py` agree on canonical outputs, exhaustion certificates (if any) are replayed,
      and the shared trusted base is written down.
- [ ] Statement check done by a seat that had not seen the proof (`skills/statement-check`): bridge or text-check
      recorded, witnesses, back-translation.
- [ ] Independent cross-family blind review completed on the pinned proof or program (`skills/blind-review`,
      recording reviewer family, date, pinned commit, verdict, and disposition of every objection) — **mandatory
      before any `"proved"` label** (prose-only proofs require three families plus a human mathematician;
      preliminary releases without completed proof review must label the result `"claimed"` / `"preliminary"` and
      list the missing review explicitly at the top).
- [ ] Prior-work recheck run **today** against the saved search (`skills/prior-work-search` using
      `--save-pending` and `--accept`, including bound-digit and citing-list checks for numerical bounds, AND
      explicitly inspecting **open pull requests — not only default branches** — on `formal-conjectures` and
      public AI-audit/review repositories such as `BoltonBailey/formal-conjectures-ai-review` alongside
      `erdosproblemaday.com` working reports and same-day submissions, since bulk audits or informal disproof
      sketches can sit unmerged in an open PR for days; after upgrading `tools/prior_work.py`, regenerate every
      saved search with `--recheck --save-pending` then `--accept` so newly added sources are populated): every
      new hit read, verdict updated, reviewed bytes promoted; `release_check.py prior-work research/prior_work/N.json --problem N`
      passes. The README's Prior work section lists what overlaps and is dated; any stronger external numerical
      record is credited prominently without judging correctness, and any unchecked complete claim is recorded
      factually (withdrawing "remains open").
- [ ] README has: theorem in words and Lean; **What is not claimed** (clearly separating unconditional theorems
      from conditional ones in every lead sentence); evidence labels on the three axes; **Prior work**; **How to
      verify** (one command); **AI involvement** (families, roles, human checks); licence.
      Check from a result repository: `python3 "$SWARM_TOOLS/../scripts/lint_docs.py" --result-readme README.md`
      (or `python3 scripts/lint_docs.py --result-readme README.md` inside the toolkit clone).
- [ ] First lines say "preliminary" and which checks were done and which were not.
- [ ] Authorship and metadata consistency verified across `README.md`, `CITATION.cff`, `NOTICE`,
      `formalization.yaml`, and every commit (`git log --format='%an <%ae> | %cn <%ce>' | sort -u`): use the
      publishing lead's intended author name or handle everywhere, with no personal e-mail unless the person chose
      to publish one.
- [ ] `verify.sh` passes from a fresh clone of the pushed tag:
      `release_check.py clone URL --ref vX.Y.Z --prior-work research/prior_work/N.json --problem N`.

## For every later version

- [ ] Prior-work recheck as above, today.
- [ ] `release_check.py decls --old <last tag> --prior-work research/prior_work/N.json --problem N` passes (needs
      `lake`; it builds both tags and compares elaborated declarations): no published theorem statement,
      definition or structure changed or removed. A changed statement needs a new name and a major version.
- [ ] Headline result (new range, new case): release now. Minor (corollary, small extension): batch, at most one
      release per repository per day. Error fix: release now, with a dated Correction line at the top.
- [ ] Wording review (separate from mathematical proof review) by someone other than the author: read the README
      as a stranger. Every "new" is "no earlier claim found on DATE in these sources". Corollaries are under
      their theorem.
- [ ] Your results list (if you keep one; template `templates/research/results.json`) updated with the three
      labels, limits and trusted base; `python3 "$SWARM_TOOLS/../scripts/lint_docs.py" --results FILE` passes
      (or `python3 scripts/lint_docs.py --results FILE` inside the toolkit clone).

- [ ] Post-publication audit follow-ups (authorship, citation precision, scope wording, upstream bridge notes):
      patch cleanly on `main` with a visible dated correction note rather than rewriting published tags.

## Registries, trackers and upstream (human only)

- [ ] One release coordinator (`skills/swarm-coordinator`) checks for existing submissions before each outward
      action to prevent duplicate submissions.
- [ ] Agent prepares the draft (for Palomar Registry, follow `skills/palomar-packaging` and verify with
      `tools/palomar_check.py check --root .`; plus formal-conjectures pull request text and optional submission
      draft for `erdosproblemaday.com/submit`).
- [ ] A human reads each draft and submits it. No agent submits on its own (`NORMS.md`).
- [ ] The venue's current rules were read today (see `NORMS.md`). Note that `erdosproblemaday.com/submit` is an
      optional fast-turnaround AI-assisted audit/tracker for full solutions, verified partial results, and
      expositions — not human peer review — and complements rather than replaces Lean kernel checks, registries,
      or formal peer review.

## With Orca / without Orca

With Orca, a gate item (`orca orchestration gate-create`) can hold the release until a person approves. Without
Orca, a pull request in your own repository with this checklist as its description does the same.
