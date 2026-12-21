# Example Gate-0 Proof Packet

This minimal synthetic proof packet demonstrates the Gate-0 layout checked by `tools/packet_gate.py`:

- Verified margin: <!-- const:margin -->0.125<!-- /const -->
- Required threshold: <!-- const:limit -->0.100<!-- /const -->

Check this packet from the repository root:

```sh
python3 tools/packet_gate.py check --packet-dir examples/gate0-packet --require-fuzz
```

Re-run the verifier and refresh `gate0_receipt.json`:

```sh
python3 tools/packet_gate.py run --script examples/gate0-packet/verify.py --out examples/gate0-packet/gate0_receipt.json
```
