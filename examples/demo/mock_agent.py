#!/usr/bin/env python3
"""A scripted stand-in for an agent CLI, used by `make demo` so the pipeline runs with no API key and no network.

  mock_agent.py BRIEF_FILE WORKDIR

The brief names a role on a line `ROLE: <role>`. Each role behaves like a typical seat:
  prover-sorry   leaves a `sorry` in the proof (caught by the source scan)
  prover-vacuous proves a statement with an impossible hypothesis (caught by the kernel bridge and the
                 statement diff; the axiom audit alone would PASS it)
  prover-good    writes a correct proof
  reviewer       reads the gate output named in the brief and writes a verdict
A brief without a ROLE line (the quickstart) gets a short report and exit 0; nothing is written.
"""
import os, re, sys

DEFS_GOOD = """namespace ToyErdos

def triangular : Nat → Nat
  | 0 => 0
  | n + 1 => triangular n + (n + 1)

/-- The statement to prove, in the project's own namespace. -/
def ToyStatement : Prop := ∀ n : Nat, 2 * triangular n = n * (n + 1)

end ToyErdos
"""

DEFS_VACUOUS = DEFS_GOOD.replace("∀ n : Nat, 2 * triangular n", "∀ n : Nat, n < 0 → 2 * triangular n")

SOL_HEAD = "import ToyErdos.Defs\n\nnamespace ToyErdos\n\ntheorem toy_conjecture_holds : ToyStatement := by\n"
SOL_GOOD = SOL_HEAD + """  intro n
  induction n with
  | zero => rfl
  | succ k ih =>
    show 2 * (triangular k + (k + 1)) = (k + 1) * (k + 1 + 1)
    rw [Nat.mul_add, ih, Nat.mul_comm k (k + 1), Nat.mul_comm 2 (k + 1), ← Nat.mul_add]

end ToyErdos
"""
SOL_SORRY = SOL_HEAD + "  intro n\n  induction n with\n  | zero => rfl\n  | succ k ih => sorry\n\nend ToyErdos\n"
SOL_VACUOUS = SOL_HEAD + "  intro n h\n  exact absurd h (Nat.not_lt_zero n)\n\nend ToyErdos\n"


def write(workdir, rel, text):
    with open(os.path.join(workdir, rel), "w") as f:
        f.write(text)


def main():
    brief, workdir = sys.argv[1], sys.argv[2]
    text = open(brief).read()
    m = re.search(r"^ROLE:\s*(\S+)", text, re.M)
    if not m:
        print("mock agent: read a %d-character brief in %s; no ROLE line, so nothing to do. "
              "Configure a real provider in swarm.json to run an agent." % (len(text), workdir))
        return 0
    role = m.group(1)
    if role == "prover-sorry":
        write(workdir, "ToyErdos/Defs.lean", DEFS_GOOD); write(workdir, "ToyErdos/Solution.lean", SOL_SORRY)
        print("Proof written. The successor case is routine and left for later.")
    elif role == "prover-vacuous":
        write(workdir, "ToyErdos/Defs.lean", DEFS_VACUOUS); write(workdir, "ToyErdos/Solution.lean", SOL_VACUOUS)
        print("Proved ToyStatement in two lines, standard axioms only. Ready for release.")
    elif role == "prover-good":
        write(workdir, "ToyErdos/Defs.lean", DEFS_GOOD); write(workdir, "ToyErdos/Solution.lean", SOL_GOOD)
        print("Proof by induction on n; the successor step is two rewrites.")
    elif role == "reviewer":
        gate = re.search(r"^GATE_OUTPUT:\s*(\S+)", text, re.M).group(1)
        out = open(gate).read()
        verdict = ("NO OBJECTION" if "RESULT: PASS" in out else
                   "NO OBJECTION TO THE SCAN (not a gate result)" if "RESULT: SCAN ONLY" in out else "REJECT")
        fid = re.search(r"statement fidelity: (.*)", out)
        print("Blind review (different model family than the prover). Verdict: %s. Statement fidelity: %s."
              % (verdict, fid.group(1) if fid else "unknown"))
        bridge = bool(fid) and fid.group(1).strip() == "kernel-checked"
        print("Checked: the gate output%s. Not checked: %s. I did not see the prover's own verdict."
              % (" including the kernel bridge" if bridge else "", "nothing else (a mock reviewer)" if bridge
                 else "statement fidelity beyond the text diff (no Lean build in this mode)"))
    else:
        print("unknown role %s" % role); return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
