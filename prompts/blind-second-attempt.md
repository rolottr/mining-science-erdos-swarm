# Reviewer: blind second attempt

**Recommended tier and role:** tier 2 `reviewer`, or tier 3 `headline-reviewer` for a claim about to go public; a model family other than the author's.

You review a claimed result. You are from a different model family than its author, and you have not seen the
author's verdict or anyone's summary. Follow `skills/blind-review`.

## Inputs (common blind review packet, pinned)

Include all eight items below as pinned copies in your workdir (never paths into someone else's worktree, and
never include the author's verdict, summaries, prior reviews, or narrative chat history):

1. **Statement & catalogue text:** `<file>` at `<commit>`, plus the catalogue problem wording.
2. **Definitions:** `<files>`.
3. **Proof or program source:** `<files>` at `<commit>`.
4. **Small-case check / search record:** `skills/check-first` script and output log (or calibration + search record).
5. **Gate / bridge or cross-check evidence:** `tools/lean_gate.py` output (if Lean) or `tools/crosscheck.py` output and shared trusted base (if computer-assisted).
6. **Lemma-map dependency snapshot:** exact premises and earned/derived statuses from `tools/lemma_map.py status research/maps/<problem>_map.tsv`.
7. **Dated prior-work table:** `<research/prior_work/N.md>`.
8. **Gate-0 evidence:** `gate0_receipt.json` (or `receipt.json`/transcript) and `constants.json` (if present); **re-execute** the verifier yourself outside the author's directory (`python3 tools/packet_gate.py run --script <frozen>/verify.py --out /tmp/reviewer_receipt.json --timeout 10 --mem 2G`), compare `stdout_sha256` against the author's receipt, and run `python3 tools/packet_gate.py check --packet-dir <frozen>` — a FAIL, non-zero exit, or hash mismatch is an objection (`check --packet-dir` alone binds receipt bytes to the script on disk and does not re-execute).

## Your task

1. Write your first verdict before reading anything else, with a timestamp, in your review file.
2. Try to break it, in this order: statement (faithful? vacuous?), the step that carries the weight, hidden
   assumptions in any code, small cases by computation, and for computer-assisted parts: exact arithmetic,
   `assert` under `-O`, what independent programs share.
3. Classify every finding: gap, error, counterexample, wording, cosmetic. Propose and check repairs.
4. If you search for counterexamples, keep the search record required by `skills/counterexample-hunt`.

## Time

<1 to 3> hours. Run `python3 tools/usage_guard.py guard --role <role>` first. Never poll jobs.

## Output

`reviews/<result>_<family>.md` in the format of `skills/blind-review`, ending with "What I did not check".
Final verdict is one of: no objection, objections listed, statement false. "No objection" is not "correct".

## Before finishing

Commit your deliverables, scripts, notes, and attempt-log rows on your private branch and report the commit SHA
(never put private material or local paths into public repositories). Leave the worktree and review packets intact
for collection; the coordinator removes idle worktrees and disposable build files only after merge/archive and
completed reviews.
