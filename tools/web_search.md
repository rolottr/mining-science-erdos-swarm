# Optional web search

From the repository root, use a separate local JSON file with this setting.
Leave the command unset to retain the default unchecked status.

```json
{"prior_work":{"web_search_cmd":["python3","tools/web_search.py","{query}"]}}
```

For an approved manual run, point SWARM_CONFIG at your local configuration.
It replaces the project file, so preserve any other required settings in your copy.

```sh
SWARM_CONFIG="$config" python3 tools/prior_work.py --watch "$targets" --report-dir "$reports"
```

Each private line holds `number | title | OEIS IDs | domain`. Only the number
is required. Use one line per problem. A bare domain adds a search for
`site:domain Erdos number` alongside the ordinary queries. Keep private
annotations after a #. Only use public search terms in the fields.

The adapter sends one DuckDuckGo HTML request per query, with a one-second
pause, 10-second socket timeout, 1 MiB cap, no redirects and no retries.
The hook limits each subprocess to 120 seconds. Up to 20 links per query
are returned as JSON lines. Dates are unknown. No result links are fetched.
A challenge, unexpected page or failed request leaves the web source unchecked.
An explicit empty page returns no hits. Index coverage is incomplete.

Watch compares titles, dates and links to the saved baseline. It cannot detect
edits inside pages or tell whether a claim is correct. Open relevant pages
manually, distinguish partial progress from claimed and verified results,
and review all failures before accepting a new baseline. Exit 3 flags changes
even if another source failed. Read the unchecked list on every run.

Offline checks from the repository root

```sh
PYTHONPATH=tests:tools python3 -m unittest -v test_web_search
python3 tools/web_search.py --replay "$saved_html" "Euler formula polyhedra"
```
