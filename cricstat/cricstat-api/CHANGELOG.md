# Changelog

## Unreleased

### Changed (2027-01-01, PHL-36)
- A composite side (ICC World XI, Asia XI, Africa XI, World XI) is never a player's `main_team`; its matches still count.
- Afghanistan's men are withheld from the match data, so 38 reviewed players are listed in
  `application-logic/services/player_country.csv` and shown as Afghanistan. Search and profile give them a `coverage_note`.

### Added (2027-01-01, PHL-71)
- `GET /v1/leaderboards/{kind}` takes `tournament=world-cup` (with scope ODI or T20I and a gender): only that
  World Cup's matches, under every name it has had; qualifiers are left out.
- Batting metric `best` (highest individual score), and a `fielding` leaderboard ranking `stumpings`.

### Added (2026-12-31, PHL-62)
- `GET /v1/search`: when no player name contains what was typed, names a typo or two away are returned with
  `match: "close spelling"`.

### Added (2026-12-31, PHL-67, PHL-68)
- Ages: `GET /v1/ages` lists the oldest or youngest players with an international in the last 12 months; the
  profile gives `bio.age`. A birth date that can't be right beside the player's matches is read as unknown (PHL-63).
- `GET /v1/teams/{slug}/head-to-head` takes `from` and `to`.
- `GET /v1/leaderboards/{kind}` takes `innings=first|chase`, with the same meaning of a chase as `innings-split`.

### Added (2026-12-31, PHL-61)
- `GET /v1/players/{id}/innings-split`: a player's batting or bowling over the innings that pass every filter given
  (innings=first|chase, result, position, opponent, from, to). Bowling includes wickets by the dismissed batter's
  position (1-3, 4-7, 8-11). Read-only, from the existing tables.

### Added (2026-12-24, PHL-35)
- `GET /v1/world-cups/finals`: ODI and T20I World Cup finals, newest first; filters format (default ODI), gender
  (default male) and year. Tournament names are listed in `matches_service.WORLD_CUPS`; qualifiers are left out.

### Added (2026-12-15, PHL-23)
- `GET /v1/matches/{match_id}`: summary scorecard with toss, player of the match, each innings' score and target, its top
  3 batters and bowlers, and super overs listed apart.

### Changed (2026-12-15, PHL-22)
- **Unsupported filters return 400** on every `/v1` endpoint (admin excepted). They used to be ignored but echoed in
  `meta.filters`. Blank filters are no longer echoed.
- Leaderboards: metrics average, strike_rate, hundreds, sixes (batting) and economy, average, strike_rate, dots (bowling);
  filters phase, min_innings, min_balls, min_wickets, sort; `meta.qualification`. New row fields: balls_faced, hundreds,
  sixes; legal_balls, strike_rate, dots.
- Leaderboards look up the team only for the players listed, which was most of the time on a cold cache.

### Added (2026-10-07, P0.5)
- Player profile: `full_name` now prefers the Wikidata English label (same surname required),
  then the Register variant; `bio` carries date of birth, birthplace and country for sport from
  Wikidata (`source`); `photo` (self-hosted Commons thumbnail URL, size, licence, licence URL,
  author, file page) or null. Under-18s have no birth details or photo (applied by the build).
- Player pages: "Born …" line, the photo with its credit in the summary, the photo as og:image
  (twitter:card summary) and in the Person JSON-LD with birthDate, birthPlace and sameAs Wikidata.

### Added (2026-10-07, P0.6)
- Server-rendered page heads for search engines and link previews: `/pages/players/{slug}/` and
  `/pages/countries/{slug}/` return the static page shell (cricstat/web, mounted read-only) with
  the page's own title, description, canonical URL, robots rule, JSON-LD (ProfilePage/Person,
  SportsTeam) and a summary table inside the box the page's JavaScript fills. A wrong name in a
  player slug gets a 301 to the canonical one; an unknown id or team a real 404 (noindex).
- Pages below the index bar (10 official internationals or 20 featured-league matches; settings
  `CRICSTAT_INDEX_MIN_INTL` / `_LEAGUE`) get `noindex,follow`; club pages are noindex for now.
- `/pages/sitemap.xml`: every indexable player and international team, with last-match dates.
- `full_name` on the player profile: the Register's full-name variant ("Virat Kohli" for
  "V Kohli"), else the scorecard name.

### Added (2026-10-06)
- GET-only FastAPI service over the serving DB (F5): health, status, meta (scopes, competitions,
  metrics), search, players (profile, career, years, phases, splits, innings) and teams (list,
  identity, record, results, head to head, home/away, years, top players).
- One response envelope with provenance (data_as_of, build_id, filters, metric definitions,
  coverage, attribution); problem+json errors; ETag = build id with 304s; Cache-Control.
- Read-only, immutable SQLite connections reopened when the pipeline swaps in a new build;
  process-wide per-build caches, startup warm-up and a page-cache read-through of each new file.
- Per-query time limit (10 s) and limit ≤ 100 paging.
- Tests run the real pipeline on a synthetic dataset (no network), including a live swap.
