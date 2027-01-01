# F5 — cricstat API contract

Status: **approved** (2026-10-05). Builds on F3 (tables) and F4 (metric rules and views).
This is the **one interface** for every consumer: the web pages, the Ask agent's tools, the MCP server, the
golden-set checks and the eval harness. If a number appears on the site, it came through this API.

## 1. Services and routing
| Public path | Nginx → container | Service | Methods |
|---|---|---|---|
| `/cricket/` | static files (like the homepage) | — | GET |
| `/cricket/api/` | `proxy_pass http://cricstat_api/` (prefix stripped, platform pattern) | `cricstat-api` (FastAPI) | **GET only** |
| `/cricket/ask/api/` | `proxy_pass http://cricstat_agent/`, `proxy_buffering off` (streaming) | `cricstat-agent` (FastAPI + LangGraph) | GET, POST |

- `cricstat-api` opens the serving DB **read-only**. When `build_info` changes, it reopens so it picks up the newly
  swapped file (F3 §8).
- The agent never touches the DB directly. Its tools call `cricstat-api` over the internal Docker network.
  The one exception is the guarded SQL fallback (§6).
- Containers answer at their own root (`/v1/...`), so they don't know their public URL (ADR-003).

## 2. Conventions
- **Versioning:** `/v1/…`. Adding fields or endpoints is non-breaking. Renaming or removing anything means `/v2`.
- **Public identifiers only:** surrogate `*_key` values change between full rebuilds, so they are never exposed.
  | Thing | Public id | Example |
  |---|---|---|
  | Player | Cricsheet `player_id` (8 hex) | `ba607b88` |
  | Match | `match_id` (text) | `1384392`, `wi_201706` |
  | Team | slug of name + gender (+ "club" for leagues) | `india-men`, `india-women`, `mumbai-indians-men` |
  | Competition | `competition_slug` | `ipl`, `icc-cricket-world-cup` |
  | Venue | canonical venue slug | `wankhede-stadium-mumbai` |

  Page URLs add a readable slug for search engines: `/cricket/players/virat-kohli-ba607b88/`. Only the id is used for lookups.
- **Common filters** (any endpoint they make sense for):
  | Filter | Values |
  |---|---|
  | `scope` | `ALL` · `TEST` · `ODI` · `T20I` · `LEAGUES` · a competition slug (F4 R21/R22) |
  | `gender` | `male` · `female` |
  | `from`, `to` | ISO dates, or a season such as `2023` / `2023-24` |
  | `opponent` | team slug |
  | `venue` | venue slug |
  | `phase` | `powerplay` · `middle` · `death` |
  | `min_innings`, `min_balls`, `min_wickets` | qualification thresholds |
  | `limit`, `offset` | `limit` ≤ 100, default 20 |
- **Unsupported filters are errors** (PHL-22): a query parameter the endpoint doesn't support returns 400 naming it and
  listing the ones it takes. `meta.filters` lists only filters that were applied; blank ones are left out. Server-rendered
  pages (`/pages/…`) are exempt, because links to them carry tracking parameters.
- **Numbers:** returned unrounded. Undefined values (e.g. an average with no dismissals) are `null`.
  The page shows "—". Display is the page's job: ratios are cut to 2 decimals, not rounded (F4 R23).
- **Every response uses one envelope**, which also carries the provenance the Ask page shows:
  ```json
  {
    "data": { "...": "..." },
    "meta": {
      "data_as_of": "2026-10-04", "build_id": 412,
      "filters": { "scope": "ODI", "gender": "male" },
      "metrics": { "average": "runs ÷ dismissals (retired hurt is not out)", "strike_rate": "runs × 100 ÷ balls faced (wides excluded)" },
      "coverage": "Cricsheet ball-by-ball, 2001–present; Afghanistan men's matches not included",
      "attribution": "Match data from Cricsheet (cricsheet.org), used under the Open Data Commons Attribution License 1.0.",
      "next": "/v1/…?offset=20"
    }
  }
  ```
  `meta.metrics` comes from `semantic_catalog` (F4 §4), so every number travels with its formula.
- **Errors:** `application/problem+json` (RFC 9457): `{type, title, status, detail}`.
  | Status | Meaning |
  |---|---|
  | 400 | Bad filter |
  | 404 | Unknown id |
  | 422 | Filters that can't combine (e.g. `phase` with `TEST`) |
  | 429 | Rate limited |
  | 503 | Kill switch on (agent only) |
- **Caching:** the data changes about once a day. Responses carry `ETag: "<build_id>"` and
  `Cache-Control: public, max-age=300, stale-while-revalidate=3600`. Cloudflare can cache GETs.
- **Rate limits** (Nginx, keyed on `CF-Connecting-IP` like the existing CSP zone): API about 10 req/s per IP (burst 20).
  Agent limits are in §5.
- **Security:** GET-only stats API, no cookies, no auth, read-only DB, and no CORS (same origin).
  Request size and time limits apply.
- **Performance targets:** API p95 < 300 ms on the NAS. Stats pages p95 < 1 s (F1).

## 3. Endpoints — `cricstat-api`
### Meta and status
| Endpoint | Returns | Used by |
|---|---|---|
| `GET /v1/health` | `{status}` (for Nginx and the deploy smoke test) | ops, CD |
| `GET /v1/status` | Latest build (`build_info`), last ingest runs (added / updated / unchanged), match count, data-as-of | Hub data strip, Methodology "Pipeline status" |
| `GET /v1/meta/scopes` | Scopes and formats, with labels | page filters, agent |
| `GET /v1/meta/competitions?featured=true` | Competitions (slug, name, gender, seasons) | Leagues tab, IPL card |
| `GET /v1/meta/metrics` | Every metric: name, definition, unit (from `semantic_catalog`) | Methodology "Metric definitions", agent prompt |

### Search and identity
| Endpoint | Returns | Used by |
|---|---|---|
| `GET /v1/search?q=&type=player\|team\|competition` | Ranked candidates, each with disambiguation info (country, gender, years active, matches) | search boxes, "Did you mean…", agent `resolve_player` |
| `GET /v1/players/{player_id}` | Identity, Wikidata bio (nullable), teams represented (`player_teams`), formats played | Player header card |

### Players
| Endpoint | Returns | Used by |
|---|---|---|
| `GET /v1/players/{id}/career?scope=` | Batting, bowling and fielding (`v_player_*` views), including run-out involvements, labelled (F4 R12) | Player tables (Test / ODI / T20I / Leagues / All buttons) |
| `GET /v1/players/{id}/years?scope=` | One row per year | Year-by-year chart |
| `GET /v1/players/{id}/phases?scope=&competition=` | Phase splits with labels (`v_player_phase`) | T20 phase splits |
| `GET /v1/players/{id}/splits?by=opponent\|venue\|season&scope=` | Grouped totals and ratios | Top opponents and venues |
| `GET /v1/players/{id}/innings?scope=&from=&to=&limit=` | Innings-by-innings list (the atoms) | Form, agent follow-ups |

### Teams
| Endpoint | Returns | Used by |
|---|---|---|
| `GET /v1/teams/{slug}` | Identity, current ratings by format | Country header |
| `GET /v1/teams/{slug}/record?scope=` | `v_team_record` by format | Record by format |
| `GET /v1/teams/{slug}/results?scope=&from=&to=&limit=` | Recent results | Last 5 (Hub India cards), results by year |
| `GET /v1/teams/{slug}/head-to-head?scope=&opponent=` | `v_head_to_head` | H2H table |
| `GET /v1/teams/{slug}/home-away?scope=` | Home / away / neutral split | Home vs away |
| `GET /v1/teams/{slug}/top-players?scope=&metric=runs\|wickets&limit=` | Leaders for that team | Most runs and most wickets |
| `GET /v1/records/teams?scope=&gender=&type=&from=&to=` (P1.6) | Every team's record in one scope + window, one row per team (W/L/T/D/NR, win %, last date); scope required | World map win % (one call instead of one per team) |

### Matches and competitions
| Endpoint | Returns | Used by |
|---|---|---|
| `GET /v1/matches?team=&scope=&competition=&from=&to=` | Match list | India at World Cups, fixtures and results |
| `GET /v1/matches/{match_id}` (PHL-23) | Summary scorecard: innings totals, top batters and bowlers, result, method | Match links, agent |
| `GET /v1/competitions/{slug}/seasons` | Seasons, with winners where known | IPL feature |

Scorecard rules (`/v1/matches/{match_id}`):
- It starts with the same fields as a row of the match list, then adds `toss`, `stage`, `player_of_match` (a list: it
  can be empty or hold several), `innings` and `super_overs`.
- Each innings has its score, `target` (with the reduced overs after rain; null when the source gives none, as in
  Tests) and the top 3 batters (most runs, then fewest balls) and bowlers (most wickets, then fewest runs).
- Super overs are listed only in `super_overs`.
- A tie settled by a super over or bowl-out keeps `result: "tie"`; `winner` and `decided_by` say who went through and how.
  An awarded match has a `winner` and no `margin`.

### Leaderboards (the agent's workhorse)
Built in full in PHL-22. Filters: `metric`, `scope`, `gender`, `from`, `to`, `phase`, `min_innings`, `min_balls`,
`min_wickets` (bowling only), `sort`, `limit`.

| Endpoint | Returns |
|---|---|
| `GET /v1/leaderboards/batting?metric=runs\|average\|strike_rate\|hundreds\|sixes\|best&…filters` | Ranked players, values, qualification used |
| `GET /v1/leaderboards/bowling?metric=wickets\|economy\|average\|strike_rate\|dots&…filters` | Same, for bowlers |
| `GET /v1/leaderboards/fielding?metric=stumpings&…filters` | Same, for stumpings; no phase, innings or minimums |
| `…&tournament=world-cup` (any leaderboard) | World Cup matches only; needs scope ODI or T20I and a gender |

Example: "best death-overs economy in IPL since 2020, min 30 overs" becomes
`/v1/leaderboards/bowling?metric=economy&scope=ipl&from=2020&phase=death&min_balls=180&sort=asc`.

Rules:
- `sort` is `asc` or `desc`. The default puts the best first: ascending for economy, bowling average and bowling
  strike rate; descending for everything else.
- Averages, strike rates and economy always have a minimum. If the caller gives none, the API uses the lower of a
  standard minimum and a fifth of the busiest player's total, so a single season or phase still gives a list.
  | Ratio | Standard minimum |
  |---|---|
  | Batting average | 20 innings |
  | Batting strike rate | 500 balls |
  | Bowling average, economy, strike rate | 600 balls; 2,000 for Tests and other multi-day formats |
- `meta.qualification` says what was needed to be listed, e.g. `{"min_balls": 180, "default": false}`; `default` is true
  when the API chose it.
- `phase` needs one limited-overs format or league as the `scope` (422 otherwise). Hundreds, sixes and dot balls are not
  recorded by phase, so ranking by them with a `phase` is a 422, and they are `null` in the rows.

### Predictor (data written by `cricstat-models`, P1)
| Endpoint | Returns | Used by |
|---|---|---|
| `GET /v1/forecasts/wc-2027/latest` | Per team: probability of each stage; `n_simulations`, `model_version`, `data_as_of`, `mlflow_run_id` | Predictor table, Hub headline and India card |
| `GET /v1/forecasts/wc-2027/history?team=` | Title chance over time, with the match that moved it | Odds-over-time chart, "why did it change?" |
| `GET /v1/ratings?scope=ODI&gender=male` | Current ratings and rank | Country rating card |
| `GET /v1/ratings/{team_slug}/history?scope=` | Rating after each match | Charts |
| `GET /v1/models/predictor/backtest` | The three-model comparison (Elo vs ML vs DL): Brier, log-loss, calibration bins for WC 2019/2023 | Predictor and Methodology backtest |

**As built (P1.5, 2026-10-08).** Data comes from `data/db/forecast.sqlite` (written by cricstat-models,
same atomic-swap contract as the serving DB); if it's missing only these endpoints answer 503
"Forecast unavailable". ETag = `"<build_id>-f<forecast_id>"`. `meta.coverage` adds the Afghanistan
results-list note. Team ids are the API team slugs (`india-men`); Afghanistan men has `slug: null`
(no team page) but a `team_uid`.
- `latest`: `tournament` (dates, hosts, groups), `forecast` (id, created_at, data_as_of, n_simulations,
  model_version, mlflow_run_id, days_to_start, rating_uncertainty_sd), `stages`, `teams[]`
  (rating, group, direct_qualifier, `probabilities` per stage: qualified, super_series, group, super7,
  semi, final, champion), `model`, `assumptions` (the format's TBC rules), `disclosures` (model, not
  advice, not used, Afghanistan, data, qualifier).
- `history?team=`: one entry per forecast with that team's champion/final/semi/super7 chances and
  `moved_by` (the men's ODIs new since the previous forecast); without `team`, every team's champion
  chance per forecast.
- `ratings?scope=ODI&gender=male` (other scopes → 400): rating, matches, last_match, `active` (an ODI in
  the last two years) and `rank` among active teams. `ratings/{slug}/history`: rating after each match.
- `models/predictor/backtest`: champion (version, MLflow run, Elo parameters, drift, no-result rates),
  metrics, gates, `backtest` (tests A/B/C per tournament, reliability, drift, replay), the `comparison`
  table (Elo live; win-rate reference; ML and DL "planned"), all `versions`, `disclosures`.
- `/v1/admin/jobs` gains a `forecast` block (last forecast + model).
| `GET /v1/models/agent/evals` (*planned*, P3) | Latest eval run per system (accuracy, latency, cost) | Methodology "Analyst evaluation" |

## 4. Response example — `GET /v1/players/{id}/career?scope=ODI`
```json
{
  "data": {
    "player": {"player_id": "ba607b88", "name": "[Player]", "gender": "male"},
    "scope": "ODI",
    "batting": {"matches": 0, "innings": 0, "not_outs": 0, "runs": 0, "balls_faced": 0, "high_score": 0,
                "high_score_not_out": false, "average": null, "strike_rate": null,
                "hundreds": 0, "fifties": 0, "ducks": 0, "fours": 0, "sixes": 0},
    "bowling": {"innings": 0, "legal_balls": 0, "overs_display": "0.0", "maidens": 0, "runs_conceded": 0,
                "wickets": 0, "average": null, "economy": null, "strike_rate": null, "best": {"wickets": 0, "runs": 0}},
    "fielding": {"catches": 0, "stumpings": 0, "run_out_involvements": 0,
                 "notes": {"run_out_involvements": "Not an official statistic: counts each fielder listed in a run-out."}}
  },
  "meta": {"data_as_of": "…", "build_id": 0, "filters": {"scope": "ODI"}, "metrics": {"…": "…"}, "attribution": "…"}
}
```
The values shown are placeholders; the shape is the contract.

## 5. Endpoints — `cricstat-agent`
Updated 2026-12-30 (PHL-52) to match what is built.

| Endpoint | Purpose |
|---|---|
| `POST /v1/ask/stream` | Body `{question, conversation_id?}` (question ≤ 500 chars). A **Server-Sent Events** stream (§5.1). The Ask page uses this |
| `POST /v1/ask` | The same body and reply as one JSON object, no steps. For the evals and checks on the home server |
| `GET /v1/quota` | `{remaining_today, limit_today, resets_at}`, for the "[n] of [N] questions left today" line |
| `GET /v1/health` | Status, including whether the kill switch is on |

**Public paths** (PHL-54), under `/cricket/ask/api/`: `POST v1/ask/stream` and `GET v1/quota`. Nginx answers 404 to
every other path there, 403 to the wrong method and, over 5 questions a minute, 429 with its own error page (not
JSON). `/v1/ask` and `/v1/health` are not public.

### 5.1 Stream events (what the Ask page renders)
| Event | Payload | UI |
|---|---|---|
| `progress` | `{text}`, one of the fixed lines below | The current step |
| `answer` | `{conversation_id, outcome, text, values, interpreted_as, forecast, remaining_today}`; `outcome` is `answer`, `clarify` or `refusal` | The reply, whole; the stream ends |
| `error` | `{status, detail, retry_after}` | The message; the stream ends |

- **Progress lines:** "Reading your question", "Looking up the player", "Looking up the team", "Getting the statistics",
  "Checking the answer". The same line isn't sent twice in a row. No name, argument, tool result or model text is sent
  before the reply has been checked, so a withheld answer can't show its figures.
- **`forecast`** is true when the reply's figures came from the World Cup predictor (the forecast or predictor tools,
  or a follow-up with nothing new looked up). The page then adds its own betting label; the model doesn't write it.
- **No word-by-word text.** "Which player do you mean?" is a `clarify` reply in words, and the visitor types the
  answer. No result tables at launch.
- **Refused before the stream starts**, with an ordinary status and `{detail}`: a bad request (415, 422), the kill
  switch (503), the visitor's daily limit (429), a busy conversation (409) or service (503). Failures after that,
  such as a spending cap or the model, arrive as `error`.
- **Keep-alive:** a comment line after 5 seconds of quiet.
- **Leaving early:** the reply is still finished, saved and counted.

### 5.2 Agent limits and privacy
- **Per IP:** 5 questions a minute (Nginx, PHL-54) and **20 a day** (the agent). A question counts when a reply comes
  back, not when the service fails.
- **Spending:** $0.25 a day and $5 a month for everyone together; over the day's cap 429, over the month's 503.
  The kill switch returns 503.
- **Threads:** conversation state (recent questions and replies, "Interpreted as") is kept in the LangGraph SQLite
  checkpointer, keyed by a random `conversation_id` held only in the page's memory. **No cookies.** Threads and traces
  are deleted after **30 days** (privacy page). IPs are used only for rate limiting.
- **Untrusted data:** tool results are treated as data, never as instructions.

## 6. Agent tools ↔ API (and MCP)
Updated 2026-12-15 (PHL-19). **API** says whether the endpoints behind a tool exist today.

| Tool | Calls | API | Notes |
|---|---|---|---|
| `resolve_player(name, gender?, team?)` | `/v1/search?type=player` | Built | Ambiguous → candidates, which the agent asks about in a `clarify` reply |
| `resolve_team(name, gender?)` | `/v1/search?type=team`, then `/v1/ratings` | Built | Same. The ratings are checked only when the search finds nothing: Afghanistan men have a forecast but no match data |
| `player_stats(player_id, view, scope, opponent?)` | `/v1/players/{id}/career`, `/years`, `/phases`, `/splits` | Built | `view`: career, years, phases, opponents, venues or seasons. No date filter. `opponent` picks one row of the opponents view |
| `leaderboard(kind, metric, filters)` | `/v1/leaderboards/batting\|bowling\|fielding` | Built | Give `meta.qualification` with the answer |
| `team_record(team, view, scope, filters)` | `/v1/teams/{slug}/record`, `/head-to-head`, `/results` | Built | Dates work for `record` and `results`; opponent for `head-to-head` only |
| `match_summary(match_id)` | `/v1/matches/{match_id}` | Built | Top 3 batters and bowlers per innings, not the full card. A tie can still have a `winner`: see `decided_by` |
| `forecast(team?)` | `/v1/forecasts/wc-2027/latest`, `/history` | Built | No team → the leading teams' chances only |
| `team_rating(team?, history?)` | `/v1/ratings`, `/v1/ratings/{team_slug}/history` | Built | "Why is India rated so highly?" Men's ODI only. History is the most recent points |
| `predictor_info()` | `/v1/models/predictor/backtest` | Built | "How accurate is it?" Headline scores and disclosures only |
| `fixtures(team?, limit?)` | `/v1/forecasts/wc-2027/fixtures` | Built | "When do they play at the World Cup?" World Cup matches only. Leaves out venue photos and history |
| `run_sql(query)` (fallback) | **Internal only:** a read-only connection to the semantic views, SELECT-only (parsed), at most 50 rows, limited in time and memory | Built (PHL-25) | Not in the tool list: the agent adds it. Never in the public API or MCP. Totals only, no dates |

The **MCP server** (P6) exposes the same tools, except `run_sql`, by calling the same endpoints. The **eval harness**
(P3) and the **golden-set check** (F4 §3) also call the API, so they test exactly what visitors see.

Head to Head (player v player) tools are added after that feature ships (PR #2).

### 6.1 Tool rules
- **Plain Python**, in `cricstat/cricstat-tools/` (PHL-20). Tools import no agent framework; LangGraph, the MCP server and the eval harness wrap them.
- **Ids, not names.** Only the two resolvers accept a name. Every other tool takes a `player_id`, team slug or `match_id`.
- **Typed inputs.** Arguments are checked before any request. An unsupported filter or combination is an error,
  never dropped.
- **One result shape:** `{status, data, meta, truncated}`.
  | `status` | Meaning |
  |---|---|
  | `ok` | `data` holds the answer |
  | `ambiguous` | `data` holds the candidates; ask the visitor |
  | `not_found` | Unknown id, or no match for the name |
  | `unsupported` | The API can't answer this (400 or 422); `data` gives the reason |
  | `unavailable` | Timeout, rate limit or 503; may be retried once |
- **Provenance:** `meta` is the API envelope's `meta`, unchanged, so the Ask page can show formula and data date.
- **Size:** `data` is at most **6 KB** of JSON (roughly 2,000 tokens), so several results fit the 8,192-token context
  used for local models. Tools drop fields and rows to fit, and set `truncated` when rows were left out. For scale,
  the raw fixtures and rating-history responses are about 30 KB each.
- **Ratios** are cut to 2 decimals, not rounded, so answers match the pages (F4 R23).
- **Data, not instructions:** text inside a result is never treated as an instruction (§5.2).

## 7. Review decisions (2026-10-05)
1. **API docs published:** FastAPI's OpenAPI docs go public and read-only at `/cricket/api/docs`, rate-limited.
2. **Agent limits:** **20 questions per IP per day** (under the global daily budget cap); threads and chat logs are
   **deleted after 30 days**. These values replace `[N]` in §5.2 and go on the privacy page (F8).
3. **Streaming: Server-Sent Events.** One request per question; it works with the existing Nginx per-IP limits and logs,
   and Cloudflare passes it through. WebSockets were rejected (more code and config for two-way traffic we don't need).
   The live World Cup tracker polls every few minutes instead.

## 8. Implementation notes (P0.3, 2026-10-06)
- **Additions** (non-breaking): `GET /v1/teams?gender=&type=` (team picker) and `GET /v1/teams/{slug}/years`
  (Countries "Results by year").
- **Dates:** `from`/`to` accept `YYYY-MM-DD`, a year (`2023`) or a season (`2023-24` = 1 Jul 2023 – 30 Jun 2024).
- **Scopes** accepted everywhere: `ALL`, `LEAGUES`, any format key (`TEST`, `ODI`, `T20I`, `HUNDRED`…) and featured
  league slugs (`ipl`, `wpl`, `bbl`…). `phases` with `ALL`, `LEAGUES` or a multi-day format → 422.
- **Docs:** decision 7.1 is pending a self-hosted docs page (P0.4): Swagger/ReDoc load scripts from a CDN, which the
  privacy promise rules out, so only `/openapi.json` is served for now.
- **Time limit:** a query over 10 s is interrupted → 503 "Query took too long".

## 9. Additions (2026-10-10)
- `GET /pages/predictor/` (not part of `/v1`, like the P0.6 player/team pages): the predictor's static shell with
  the live forecast written in — search title, description with the top-3 chances, "The forecast in words"
  (4 Q&A + every team's chances), WebPage `dateModified` + FAQPage JSON-LD, own og:image. Nginx `location =
  /cricket/predictor/` proxies it and serves the static page on 502/503/504. ETag = forecast id + shell mtime.
- `GET /pages/sitemap.xml` also lists `/cricket/predictor/` and `/cricket/methodology/`, dated by the latest forecast.
- **HEAD** is answered like GET without a body on every route (`HeadAsGet` middleware); before, HEAD got 405.
