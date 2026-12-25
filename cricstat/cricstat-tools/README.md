# cricstat-tools

Typed tools over `cricstat-api` for Ask the Analyst. The contract is [F5 §6](../docs/F5-api-contract.md).

This is a library, not a service: no container, no port. It is its own package because the agent, the MCP server and
the eval harness all use the same tools, and it imports no agent framework.

```python
from cricstat_tools import TOOLS, ApiClient

api = ApiClient()                                    # or ApiClient(http=<any httpx client>)
TOOLS.schemas()                                      # name, description, input_schema for an LLM or MCP
TOOLS.call(api, "resolve_player", {"name": "Kohli"}) # → ToolResult(status, data, meta, truncated)
```

| Setting | Default | Meaning |
|---|---|---|
| `CRICSTAT_API_URL` | `http://cricstat-api:8000` | The API's base URL |
| `CRICSTAT_API_TIMEOUT` | `12` | Seconds per request. Requests that time out or get a 503 are tried twice |

## Tools
| Tool | Gives |
|---|---|
| `resolve_player(name, gender?, team?)` | A `player_id`, or candidates to ask about |
| `resolve_team(name, gender?)` | A team slug, or candidates to ask about |
| `forecast(team?)` | World Cup 2027 chances by stage, and what moved them; or the favorites |
| `team_rating(team?, history?)` | Elo rating and rank, and the rating after recent matches |
| `predictor_info()` | How the predictor works and how accurate it was |
| `fixtures(team?, limit?)` | Upcoming World Cup matches, with each side's chances |
| `player_stats(player_id, view?, scope?, opponent?)` | Career totals, or figures by year, phase, opponent, venue or season |
| `leaderboard(kind, metric, scope?, …filters)` | Ranked players, and the minimum needed to be listed |
| `team_record(team, view?, scope?, …filters)` | Wins and losses, head-to-head, or recent results with match ids |
| `match_summary(match_id)` | Result, toss, and each innings' score and top 3 players |
| `world_cup_final(format?, gender?, year?)` | A World Cup final without naming the teams; men's ODI and the latest unless asked otherwise |

The predictor tools cover men's ODI teams only. Chances are in percent; one below 0.1 is given as `"<0.1"`.
Afghanistan's men are in the predictor but not in the match statistics, so `resolve_team` finds them through the
ratings and says which tools know them.

**When a name is clear enough:** the best-known player is chosen only with at least 100 matches and five times as many
as the next candidate. "Kohli" gives Virat Kohli (842 matches against 41); "Curran" asks. Other players the name could
mean come back as `alternatives`. Short forms such as "USA" or "RCB" are not recognized yet.

**`run_sql(query)` is separate and off by default.** It answers questions no other tool covers with one read-only SELECT
over the six semantic views. It is not in `TOOLS`, and must never be given to the MCP server or the public API. To use it:

```python
from cricstat_tools.run_sql import run_sql_tool      # needs the extra: pip install "cricstat-tools[sql]"
tools = TOOLS.plus(run_sql_tool("/cricstat/data/db/cricstat.sqlite"))      # mount that folder read-only
```

| Layer | What it does |
|---|---|
| `sql_check` | Parses the query and refuses anything not on its list of allowed parts, views and functions |
| Authorizer | SQLite itself allows only the columns those views read, and no other action |
| Connection | Read-only |
| Own process | All of this runs in one: 256 MB, 5 seconds, low priority, no file writes, no environment variables; two queries at once |
| Output | 50 rows, 6 KB |

**Figures match the site:** ratios are cut to two decimals, not rounded (F4 R23). `player_stats` takes no dates, so
"Kohli's ODI average since 2020" is `unsupported`. No tool finds a match by description: the agent lists a team's results
for the date, then uses the `match_id`.

## Adding a tool
Subclass `Args` for the inputs, write `run(client, args) -> ToolResult`, and add the `Tool` to `TOOLS` in
`cricstat_tools/__init__.py`. Use `fit()` for lists: a result over 6 KB raises an error.

## Tests
```
python -m pip install -r requirements-dev.txt
ruff check . && python -m pytest -q
```
They run against the real `cricstat-api` code, in-process, on that service's fixture database. No network.
