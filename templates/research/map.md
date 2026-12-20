# Lemma map — Problem N

Companion dependency table: `research/maps/N_map.tsv` (validate with `python3 tools/lemma_map.py status research/maps/N_map.tsv`).

## Target

- **Statement:** `<upstream declaration and exact quantifiers>`
- **What closes what:** `<answer -> full upstream closure / named special case / by-product>`

## The gap (active claims below `reviewed`)

- `L1` — `<one-line summary>` (`unchecked`)
- `T` — `<target>` (`unchecked`, rests on `L1`)

## Per route

- **`route-a`** — remaining below `reviewed`: `2`
  - `L1` (`unchecked`, deps: `-`)
  - `T` (`unchecked`, deps: `L1`)

## Retired routes

- None yet. (Keep failed claims on `N_map.tsv` with `failed:<smallest case>` so nobody retries them.)
