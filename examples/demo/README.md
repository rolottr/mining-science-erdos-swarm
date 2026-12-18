# Offline demo

`make demo` replays a small swarm with no API keys and no network: three scripted "seats" (`mock_agent.py`) attempt
the toy problem in `examples/toy-lean`, each is run through `tools/seat.py`, checked by `tools/lean_gate.py` and
logged with `tools/attempts.py`; a scripted reviewer from a second mock "family" reads the gate output; then
`tools/usage_guard.py` reports the seat-hours used.

| Seat | What it submits | Expected gate result |
|---|---|---|
| prover-sorry | a proof with `sorry` | FAIL (source scan) |
| prover-vacuous | a proof of a statement with an extra hypothesis `n < 0` | FAIL (statement diff without Lean; bridge build with Lean) |
| prover-good | a correct proof | PASS; with Lean also `statement fidelity: kernel-checked` |

Without `lake` on PATH the demo runs the gate in scan-only mode (`--no-build --statement-gate`). To use real
agents instead of the mock, copy `swarm.example.json` to `swarm.json` and set the provider commands.
