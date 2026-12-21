# Everything here runs offline with Python 3.9+ (the Lean targets also need a Lean toolchain).
PY ?= python3
TOY := examples/toy-lean

.PHONY: check test scan scan-history lint lean-toy demo hooks

check: test scan lint

test:
	$(PY) -W ignore::ResourceWarning -m unittest discover -s tests -v
	$(PY) tools/packet_gate.py --self-test
	$(PY) tools/packet_gate.py check --packet-dir examples/gate0-packet --require-fuzz
	$(PY) tools/efficiency.py --self-test

scan:
	$(PY) scripts/sanitize_scan.py
	@if command -v gitleaks >/dev/null; then gitleaks dir . --no-banner --redact; else echo "gitleaks not installed: skipped"; fi

scan-history:
	$(PY) scripts/sanitize_scan.py --git-history
	@if command -v gitleaks >/dev/null; then gitleaks git . --no-banner --redact; else echo "gitleaks not installed: skipped"; fi

lint:
	$(PY) scripts/lint_docs.py

lean-toy:
	$(PY) tools/lean_gate.py --root $(TOY) --module ToyErdos.Solution --theorem ToyErdos.toy_conjecture_holds \
	  --bridge ToyErdos.UpstreamCheck:ToyErdos.UpstreamCheck.matches_upstream --bridge-target ToyUpstream.toy_conjecture --upstream-prefix ToyUpstream

demo:
	sh scripts/demo.sh

hooks:
	d=$$(git rev-parse --git-path hooks) && mkdir -p "$$d" && cp scripts/pre-commit "$$d/pre-commit" && chmod +x "$$d/pre-commit" && echo "pre-commit hook installed in $$d"
