# Changelog — cricstat-tools

## 0.1.0 (unreleased)
- `player_stats` and `leaderboard`: scope text says to use the named format (ODI if none); a reply with scope ALL carries a note that its totals pool internationals and leagues (PHL-31).
- Tool foundation (PHL-20): API client, typed inputs, one result shape, 6 KB size limit, registry with JSON schemas.
- Tools: `resolve_player`, `resolve_team`.
- `resolve_team`: when a country's men's and women's teams both match, it says the 2027 World Cup is the men's (PHL-31).
- `resolve_player`: takes the most-played player unless the runner-up is within 10%, and says to ask "Did you mean ...?" (PHL-31).
- Predictor tools (PHL-21): `forecast`, `team_rating`, `predictor_info`, `fixtures`. `resolve_team` finds Afghanistan men.
