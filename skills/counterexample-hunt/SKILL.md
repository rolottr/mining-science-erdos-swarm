---
name: counterexample-hunt
description: 'Search for counterexamples or finite certificates with programs on CPUs, next to the proving seats. Covers writing the search, running it as a background job, and recording what was searched so an empty result means something.'
---

# Counterexample hunt

> **Where the tools are.** Commands below are written from the root of a clone of this toolkit (`tools/...`).
> From another repository, use the clone's path: `python3 "$SWARM_TOOLS/NAME.py" ...`, with `SWARM_TOOLS` set
> to the clone's `tools` folder (`scripts/install_skills.sh` prints the line).

**Recommended tier and role:** tier 2 `checker` writes and reviews the search code; the search itself runs at tier 0 (`tools/jobs.py`), never in a model seat.

## Steps

1. **State exactly what is searched.** "All graphs on n ≤ 11 vertices with property P, up to isomorphism" — with
   the generator, the pruning rules and why each pruning rule is sound.
2. **Write the program** (one seat) with:
   - exact integer or rational arithmetic, never floating point for decisions;
   - explicit checks (`if not ok: raise SystemExit(...)`), not `assert`, which `python -O` removes;
   - a `--self-test` mode with planted cases it must find (negative controls);
   - output that another program can compare: sorted, one object per line, or JSON.
3. **Review the program** (another seat, another family if possible): read the pruning rules against their
   justification before the run, not after.
4. **Run it as a job**, never in a model session:

   ```sh
   python3 tools/jobs.py submit hunt-11 --cpus 0-5 -- python3 search.py --n 11
   python3 tools/jobs.py wait hunt-11 --timeout 36000      # one blocking call
   ```

   Estimate the size first: count the objects at n − 1 and n − 2 and extrapolate. If the next order needs more
   than a day of the machine, stop and look for a reduction instead.
5. **A hit** is checked by a second, simpler program (brute force on that one object) before anyone believes it.
6. **No hit** is recorded as a bound: what was searched, with which program at which commit, how long, which
   ranges were pruned and why.
7. **Two programs** for anything that will be published as computer-assisted: a second, independent program, and
   `tools/crosscheck.py` on every case both cover. Write down what the two share (generator, reduction, tables):
   that is the trusted base.

## Output

`research/searches/<problem>_<what>.md` with the statement searched, program and commit, command lines, run
times, output hashes, the result (hit or bound), and the shared trusted base. Add an attempt-log row.

## With Orca / without Orca

Same commands. With Orca, a worker can end its turn after `jobs.py watch NAME --then '<orca message command>'`
so the coordinator is notified when the job ends. Without Orca, use `--then` with any notifier (mail, a chat
webhook, a file the coordinator reads).
