# Contributing

Contributions are welcome: tools, prior-work sources, skills, prompts, failure patterns seen in your own runs, and
corrections. Please read [NORMS.md](NORMS.md) first.

## Set-up

```sh
touch .sanitize-extra.txt   # your personal deny-list (gitignored); the hook refuses to run without it
make hooks     # installs the pre-commit hook: sanitisation scan, gitleaks, docs lint
make check     # tests, scans and lint, as CI runs them
make demo
```

Python 3.9 or later, standard library only, for everything in `tools/` and `scripts/`. Lean 4.37.0 (through elan)
for the Lean tests and `make lean-toy`. gitleaks for the secret scan (`brew install gitleaks` or a release binary).

## Before you open a pull request

- `make check` passes. If you changed a tool, add or update its test in `tests/`.
- No secrets or personal data: put your own names, hosts and addresses into `.sanitize-extra.txt` (one per line;
  ignored by git) so the scan can catch them, and run `make scan-history` if you rewrote history.
- Commit hygiene: maintainer commits on `main` use a public GitHub noreply identity (`rolottr
  <85008132+rolottr@users.noreply.github.com>`) for both author and committer. One published historical merge
  commit (`f9bc08b7c698799076d30fd3deb8778ef7f942dd`) carries GitHub's web-UI committer
  `GitHub <noreply@github.com>` and is preserved intact as an inherited exception.
- Prose is plain and specific. `scripts/lint_docs.py` rejects promotional phrases and internal status codes.
- A new rule in the method needs a failure pattern in `docs/lessons/` that motivates it, with how to detect and
  prevent it.
- A new prior-work source needs a parser that takes a recorded answer, and a fixture and test in
  `tests/fixtures/prior_work/` and `tests/test_tools.py`.
- Procedures go in `skills/`; prompts and docs link to skills instead of repeating them.

## Reporting a security or privacy problem

If you find a secret, a personal address or other personal data in this repository or its history, do not open a
public issue with the details. Open an issue titled "privacy report" without the data, or use GitHub's private
vulnerability reporting for this repository if it is enabled, and a maintainer will follow up.

## Conduct

See [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
