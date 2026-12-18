## What this changes

<one paragraph>

## Checks

- [ ] `make check` passes (tests, sanitisation scan, gitleaks, docs lint)
- [ ] New or changed tool behaviour has a test in `tests/`
- [ ] New method rules link to a failure pattern in `docs/lessons/` (how to detect it, how to prevent it)
- [ ] Procedures live in `skills/`; docs and prompts link to them
- [ ] No secrets, personal addresses, host names, home paths or internal ids (pre-commit hook installed with `make hooks`)
- [ ] New prior-work sources have a parser, a fixture and a test
