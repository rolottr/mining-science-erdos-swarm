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

## Before the first public version (preliminary)

- [ ] `lean_gate.py` prints `RESULT: PASS` (paste the output) — or, for computer-assisted parts, two programs and
      `crosscheck.py` agree and the trusted base is written down.
- [ ] Statement check done by a seat that had not seen the proof (`skills/statement-check`): bridge or text-check
      recorded, witnesses, back-translation.
- [ ] Prior-work recheck run **today** against the saved search (`skills/prior-work-search`): every new hit read,
      verdict updated, recheck saved; `release_check.py prior-work research/prior_work/N.json` passes. The README's
      Prior work section lists what overlaps and is dated.
- [ ] README has: theorem in words and Lean; **What is not claimed**; evidence labels on the three axes; **Prior
      work**; **How to verify** (one command); **AI involvement** (families, roles, human checks); licence.
      Check: `python3 scripts/lint_docs.py --result-readme README.md`.
- [ ] First lines say "preliminary" and which checks were done and which were not.
- [ ] Author fields use the publishing account's own name or handle; no personal e-mail unless the person chose to
      publish one.
- [ ] `verify.sh` passes from a fresh clone of the pushed tag:
      `release_check.py clone URL --ref vX.Y.Z --prior-work research/prior_work/N.json --problem N`.

## For every later version

- [ ] Prior-work recheck as above, today.
- [ ] `release_check.py decls --old <last tag> --prior-work research/prior_work/N.json --problem N` passes (needs
      `lake`; it builds both tags and compares elaborated declarations): no published theorem statement,
      definition or structure changed or removed. A changed statement needs a new name and a major version.
- [ ] Headline result (new range, new case): release now. Minor (corollary, small extension): batch, at most one
      release per repository per day. Error fix: release now, with a dated Correction line at the top.
- [ ] Wording review by someone other than the author: read the README as a stranger. Every "new" is "no earlier
      claim found on DATE in these sources". Corollaries are under their theorem.
- [ ] Your results list (if you keep one; template `templates/research/results.json`) updated with the three
      labels, limits and trusted base; `python3 scripts/lint_docs.py --results FILE` passes.

## Registries, trackers and upstream (human only)

- [ ] Agent prepares the draft (Palomar `formalization.yaml`, formal-conjectures pull request text, and
      optionally a submission draft for `erdosproblemaday.com/submit`).
- [ ] A human reads each draft and submits it. No agent submits on its own.
- [ ] The venue's current rules were read today (see `NORMS.md`). Note that `erdosproblemaday.com/submit` is an
      optional fast-turnaround AI-assisted audit/tracker for full solutions, verified partial results, and
      expositions — not human peer review — and complements rather than replaces Lean kernel checks, registries,
      or formal peer review.

## With Orca / without Orca

With Orca, a gate item (`orca orchestration gate-create`) can hold the release until a person approves. Without
Orca, a pull request in your own repository with this checklist as its description does the same.
