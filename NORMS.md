# Norms

Binding for this repository and recommended for anyone who uses its tools. Many groups now point agent swarms at the
same open problems; the people who maintain catalogues, registries and upstream projects are few. These rules exist
so that automation does not become their workload.

## Anti-flood rules

1. **No agent submits anything on its own.** No pull requests, registry entries, issues, forum posts or comments by
   an agent. Agents prepare drafts; a human reads each one and submits it.
2. **Human review before anything leaves your repository** for a third-party venue.
3. **Batch.** Release headline results when they are ready; batch minor ones into at most one release per repository
   per day. One upstream pull request per problem, not one per lemma.
4. **Throttle automated queries** to community sites. `tools/prior_work.py` caches results and spaces requests (three
   seconds for erdosproblems.com, one second elsewhere). Do not lower these, do not run it in a loop, and do not run
   many copies against one site.
5. **No mass submissions** of formalisations, statements or claims, even if each one is correct.

## Each site's rules come first

Read a site's current rules before posting anything, every time; they change. At the time of writing:

- **erdosproblems.com** stopped taking new comments and proof claims on problem pages in October 2026. The site
  owner's post (https://www.erdosproblems.com/forum/thread/blog:9) says what the site still welcomes and how to
  send it; read it there rather than relying on a summary. Do not use the site to advertise AI-generated proofs.
- **formal-conjectures** and the **community database** (teorth/erdosproblems) have their own contribution guides,
  including policies on AI-generated content; follow them.
- **erdosproblemaday.com** permits polite read access in its `robots.txt` and accepts optional human-reviewed
  submissions via `/submit` (full solutions, verified partial results, expositions, and unresolved attempts). It
  runs an independent AI-assisted audit rather than human peer review; follow its submission form rules and never
  let an agent submit automatically.

## Claims

- **Verify before claiming.** "Proved" means the gates in `docs/method/02-verification-and-evidence.md` passed. Until then, "claimed".
- **Say what is not claimed**, at the top.
- **Search before you prove, and search again before you publish.** A prior-work search before any agent starts,
  and a recheck on the release day (`skills/prior-work-search`).
- **Novelty is dated.** "No earlier claim found on DATE in these sources", never "first".
- **Corrections are visible**: dated, at the top, never silent.

## Credit

- Cite published work with standard academic citations, and repository-only work by its GitHub handle and link.
- If prior work exists, say so in the first paragraph.
- Do not judge the correctness of other people's work in public documents of this repository. Describe what they
  claim, in their words, and what the new work adds.
- Building on someone's proof or code: name them first, respect their licence, and do not redistribute unlicensed code.

## AI disclosure

Every result says which model families did what (search, proof, Lean, programs, review) and which checks people did,
including "no human review" when that is the case.

## Scope

Re-verifying other people's proofs and formalising known theorems are valuable work. Decide up front whether they
are your goal; if not, do not present them as progress on an open problem.

## Privacy and security

No secrets, personal e-mail addresses, machine names, home paths, internal ids or account details in public files.
`scripts/sanitize_scan.py` and gitleaks run before every commit and in CI.
