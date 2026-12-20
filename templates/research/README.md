# Working-repository templates

Copy these into the `research/` folder of your working repository.

- `attempts.tsv`: the attempt log header. Append with `tools/attempts.py add`, read with `tools/attempts.py show`.
- `map.tsv` and `map.md`: per-problem lemma map templates (`skills/lemma-map`). Validate and compute weakest-premise
  derived status with `tools/lemma_map.py`.
- `stop.md`: written stop-rule template (`skills/stop-rule`), fixed before a problem goes deep.
- `scoreboard.md`: one row per target, with a distance-to-goal measure.
- `handover.md`: what the next session needs.
- `results.json`: a results list with the three evidence axes. Check it with `python3 scripts/lint_docs.py --results results.json`.
- `prior-work-watch.yml`: a scheduled GitHub Actions workflow that runs `tools/prior_work.py --watch` over
  `research/targets.txt` and uploads the reports. It opens, posts and commits nothing.
