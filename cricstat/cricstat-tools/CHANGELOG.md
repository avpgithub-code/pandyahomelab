# Changelog — cricstat-tools

## 0.1.0 (unreleased)
- `resolve_player`: Afghanistan's men are found under Afghanistan, and the result says their country's matches are not in the data (PHL-36).
- The "Did you mean ...?" line offers a player from the same side (men's or women's) before the other (PHL-74).
- `leaderboard` ranks World Cup matches only with `world_cup` (ODI or T20, men's unless said), ranks highest
  score (`best`) and stumpings (kind `fielding`), and says what a World Cup ranking counted (PHL-71).
- A misspelled player name is answered when one well-known player clearly matches, saying who was assumed, and
  asked about otherwise (PHL-62).
- `leaderboard`: the minimums are described as for the visitor to set, not the model (PHL-69).
- `team_record` head-to-head takes `date_from` and `date_to` (PHL-67).
- `leaderboard` can rank run chases or first innings only, with `innings` (PHL-68).
- `innings_split`: a player's batting or bowling over the innings that pass every filter (chasing or batting first, result, batting position, opponent, dates), with wickets by the dismissed batter's position (PHL-61).
- `resolve_player`: "Athapaththu" or "Atapattu" alone means Marvan and offers Chamari (Chamari when women's cricket is asked for), and both are found under either spelling (PHL-41).
- `resolve_player`: when the chosen player is listed under a different name from the one searched, the result says it is the same person (PHL-40).
- `world_cup_final`: a World Cup final by format, men's or women's and year, with no team needed (PHL-35).
- `resolve_player`: the old-players list is reviewed, with 17 more names and other forms of names; a surname alone now answers for the old player instead of returning a current namesake (PHL-31).
- `player_stats` and `leaderboard`: scope text says to use the named format (ODI if none); a reply with scope ALL carries a note that its totals pool internationals and leagues (PHL-31).
- `player_stats` and `leaderboard`: a call with no scope now gets ODI, not ALL (PHL-31).
- Tool foundation (PHL-20): API client, typed inputs, one result shape, 6 KB size limit, registry with JSON schemas.
- Tools: `resolve_player`, `resolve_team`.
- `resolve_team`: when a country's men's and women's teams both match, it says the 2027 World Cup is the men's (PHL-31).
- `resolve_player`: takes the most-played player unless the runner-up is within 10%, and says to ask "Did you mean ...?" (PHL-31).
- Predictor tools (PHL-21): `forecast`, `team_rating`, `predictor_info`, `fixtures`. `resolve_team` finds Afghanistan men.
