"""Match list with innings scores, one match's scorecard, and leaderboards (F5 §3)."""
from typing import Dict, List, NamedTuple, Optional, Tuple

from db_logic.repository.db import ServingDB
from db_logic.repository.players_repo import _dates, innings_clause


def _match_filter(db: ServingDB, scope: Optional[str], gender: Optional[str],
                  team_key: Optional[int], date_from: Optional[str], date_to: Optional[str]):
    where, args = db.scopes().clause(scope, "m") if scope else ("1", [])
    sql, params = " AND %s" % where, list(args)
    if gender:
        sql += " AND m.gender = ?"
        params.append(gender)
    if team_key:
        sql += " AND (m.team1_key = ? OR m.team2_key = ?)"
        params += [team_key, team_key]
    dates, dargs = _dates("m.start_date", date_from, date_to)
    return sql + dates, params + dargs


_MATCH = (
    "SELECT m.match_id, m.start_date, m.end_date, m.format_key, m.gender, m.result,"
    " m.win_by_runs, m.win_by_wickets, m.win_by_innings, m.method, m.decided_by,"
    " m.team1_key, m.team2_key, w.name AS winner, v.name AS venue, v.city,"
    " c.event_name AS competition, c.competition_slug, c.is_featured%s"
    " FROM matches m JOIN venues v ON v.venue_key = m.venue_key"
    " LEFT JOIN teams w ON w.team_key = m.winner_key"
    " LEFT JOIN competitions c ON c.competition_key = m.competition_key")


def matches(db: ServingDB, scope: Optional[str], gender: Optional[str], team_key: Optional[int],
            date_from: Optional[str], date_to: Optional[str], limit: int,
            offset: int) -> List[dict]:
    """Matches with play, newest first."""
    where, args = _match_filter(db, scope, gender, team_key, date_from, date_to)
    return db.all(
        _MATCH % "" + " WHERE m.has_deliveries = 1 %s ORDER BY m.end_date DESC, m.match_id DESC"
        " LIMIT ? OFFSET ?" % where, args + [limit, offset])


def finals(db: ServingDB, format_key: str, gender: str, slugs: Tuple[str, ...],
           year: Optional[int]) -> List[dict]:
    """The matches marked Final in these competitions, newest first. A final with no play counts."""
    sql = (_MATCH % "" + " WHERE m.event_stage = 'Final' AND m.format_key = ? AND m.gender = ?"
           " AND c.competition_slug IN (%s)" % ", ".join("?" * len(slugs)))
    args = [format_key, gender, *slugs]
    dates, dargs = _dates("m.start_date", *((str(year) + "-01-01", str(year) + "-12-31")
                                            if year else (None, None)))
    return db.all(sql + dates + " ORDER BY m.start_date DESC, m.match_id DESC", args + dargs)


def match(db: ServingDB, match_id: str) -> Optional[dict]:
    """The same columns as a row of `matches`, plus what only a scorecard shows."""
    return db.one(
        _MATCH % (", m.match_key, m.season, m.event_stage, m.event_group, m.event_match_number,"
                  " m.overs_limit, m.balls_per_over, m.toss_winner_key, m.toss_decision")
        + " WHERE m.match_id = ?", [match_id])


def scorecard(db: ServingDB, match_key: int) -> Dict[str, List[dict]]:
    """Innings (super overs included), every player's figures in them, best first, and the
    player(s) of the match. Batters who never faced a ball and weren't out are left out."""
    return {
        "innings": db.all(
            "SELECT innings_no, batting_team_key, bowling_team_key, is_super_over, declared,"
            " forfeited, target_runs, target_overs, total_runs AS runs, total_wickets AS wickets,"
            " legal_balls FROM innings WHERE match_key = ? ORDER BY innings_no", [match_key]),
        "batting": db.all(
            "SELECT b.innings_no, p.player_id, p.name, b.runs, b.balls_faced, b.fours, b.sixes,"
            " b.is_out, b.dismissal_kind FROM batting_innings b JOIN players p USING (player_key)"
            " WHERE b.match_key = ? AND (b.balls_faced > 0 OR b.runs > 0 OR b.is_out = 1)"
            " ORDER BY b.innings_no, b.runs DESC, b.balls_faced, b.batting_position",
            [match_key]),
        "bowling": db.all(
            "SELECT b.innings_no, p.player_id, p.name, b.wickets, b.runs_conceded, b.legal_balls,"
            " b.maidens, b.dots FROM bowling_innings b JOIN players p USING (player_key)"
            " WHERE b.match_key = ?"
            " ORDER BY b.innings_no, b.wickets DESC, b.runs_conceded, b.legal_balls DESC, p.name",
            [match_key]),
        "player_of_match": db.all(
            "SELECT p.player_id, p.name FROM player_of_match x JOIN players p USING (player_key)"
            " WHERE x.match_key = ? ORDER BY p.name", [match_key])}


def innings_scores(db: ServingDB, match_ids: List[str]) -> Dict[str, List[dict]]:
    """{match_id: [{innings_no, team_key, runs, wickets, legal_balls, declared, super_over}]}"""
    if not match_ids:
        return {}
    marks = ", ".join("?" * len(match_ids))
    out: Dict[str, List[dict]] = {}
    for r in db.all("SELECT m.match_id, i.innings_no, i.batting_team_key AS team_key,"
                    " i.total_runs AS runs, i.total_wickets AS wickets, i.legal_balls,"
                    " i.declared, i.forfeited, i.is_super_over, m.balls_per_over"
                    " FROM innings i JOIN matches m USING (match_key)"
                    " WHERE m.match_id IN (%s) ORDER BY m.match_id, i.innings_no" % marks,
                    match_ids):
        out.setdefault(r.pop("match_id"), []).append(r)
    return out


class Board(NamedTuple):
    """What a leaderboard ranks. `value` and the totals it uses are columns of the grouped query."""
    value: str                       # SQL over the totals; NULL (no balls, no wickets) is left out
    best_first: str                  # "asc" or "desc"
    volume: Optional[str] = None     # ratios only: the total a minimum applies to by default...
    floor: int = 0                   # ...and that minimum, when the caller gives none


BATTING = {
    "runs": Board("runs", "desc"),
    "average": Board("runs * 1.0 / NULLIF(outs, 0)", "desc", "innings", 20),
    "strike_rate": Board("runs * 100.0 / NULLIF(balls_faced, 0)", "desc", "balls_faced", 500),
    "hundreds": Board("hundreds", "desc"),
    "sixes": Board("sixes", "desc"),
    "best": Board("best", "desc"),      # highest individual score
}
BOWLING = {
    "wickets": Board("wickets", "desc"),
    "economy": Board("runs_conceded * 6.0 / NULLIF(legal_balls, 0)", "asc", "legal_balls", 600),
    "average": Board("runs_conceded * 1.0 / NULLIF(wickets, 0)", "asc", "legal_balls", 600),
    "strike_rate": Board("legal_balls * 1.0 / NULLIF(wickets, 0)", "asc", "legal_balls", 600),
    "dots": Board("dots", "desc"),
}
FIELDING = {"stumpings": Board("stumpings", "desc")}
BOARDS = {"batting": BATTING, "bowling": BOWLING, "fielding": FIELDING}

# Totals per player, from the innings atoms or, for one phase, from phase_stats (which holds no
# sixes, dots or scores, and never super overs).
_TOTALS = {
    ("batting", False): (
        "SUM(a.runs) AS runs, SUM(a.balls_faced) AS balls_faced, SUM(a.is_out) AS outs,"
        " MAX(a.runs) AS best, SUM(a.runs >= 100) AS hundreds, SUM(a.sixes) AS sixes",
        "batting_innings a", "a.is_super_over = 0"),
    ("bowling", False): (
        "SUM(a.wickets) AS wickets, SUM(a.legal_balls) AS legal_balls,"
        " SUM(a.runs_conceded) AS runs_conceded, SUM(a.dots) AS dots",
        "bowling_innings a", "a.is_super_over = 0"),
    ("batting", True): (
        "SUM(a.bat_runs) AS runs, SUM(a.bat_balls) AS balls_faced, SUM(a.bat_outs) AS outs,"
        " NULL AS best, NULL AS hundreds, NULL AS sixes",
        "phase_stats a", "a.phase = ? AND (a.bat_balls > 0 OR a.bat_outs > 0)"),
    ("bowling", True): (
        "SUM(a.bowl_wkts) AS wickets, SUM(a.bowl_balls) AS legal_balls,"
        " SUM(a.bowl_runs) AS runs_conceded, NULL AS dots",
        "phase_stats a", "a.phase = ? AND (a.bowl_balls > 0 OR a.bowl_runs > 0)"),
    # Only players with a stumping: the table has a row only where a player did something in the
    # field, so it can't say how many matches or innings they played. Super overs aren't in it.
    ("fielding", False): ("SUM(a.stumpings) AS stumpings", "fielding_events a", "a.stumpings > 0"),
}
_TIES = {"batting": "runs DESC, innings ASC", "bowling": "wickets DESC, runs_conceded ASC",
         "fielding": "matches ASC"}              # fewer matches with a stumping first
# Where each kind's latest team is read from. In a tournament ranking it is the latest team in that
# tournament, so a World Cup list names countries, not a later franchise.
_LATEST = {
    "batting": "batting_innings b JOIN teams t ON t.team_key = b.team_key"
               " WHERE b.player_key = top.player_key%s ORDER BY b.start_date DESC",
    "bowling": "bowling_innings b JOIN teams t ON t.team_key = b.team_key"
               " WHERE b.player_key = top.player_key%s ORDER BY b.start_date DESC",
    "fielding": "match_players b JOIN matches x USING (match_key)"
                " JOIN teams t ON t.team_key = b.team_key"
                " WHERE b.player_key = top.player_key%s ORDER BY x.start_date DESC",
}


def leaders(db: ServingDB, kind: str, metric: str, scope: Optional[str], gender: Optional[str],
            date_from: Optional[str], date_to: Optional[str], phase: Optional[str],
            minimums: Dict[str, int], floor: int, sort: str, limit: int,
            innings_of: Optional[str] = None,
            competitions: Optional[Tuple[str, ...]] = None) -> List[dict]:
    """Players ranked by one metric. `minimums` maps a total (innings, balls_faced, legal_balls,
    wickets) to the least a player needs. Without any, a ratio gets `floor`, or a fifth of the
    busiest player's total where that is lower (one season, one phase), so short windows still
    have a list; `floor` in each row says what was used.

    Matches are chosen first (indexed), then atoms are read by primary key. Each player's latest
    team is looked up only for the rows returned: doing it for everyone took most of the time."""
    board = BOARDS[kind][metric]
    totals, table, only = _TOTALS[kind, phase is not None]
    where, args = _match_filter(db, scope, gender, None, date_from, date_to)
    args = list(args)
    team_only, team_args = "", []
    if competitions:                                    # slugs, matched exactly
        keys = ("(SELECT competition_key FROM competitions WHERE competition_slug IN (%s))"
                % ", ".join("?" * len(competitions)))
        where += " AND m.competition_key IN " + keys
        args += competitions
        team_only = " AND %s.competition_key IN %s" % ("x" if kind == "fielding" else "b", keys)
        team_args = list(competitions)
    args += [phase] if phase else []
    least_sql = "0"
    if board.volume and not minimums:
        least_sql = "MIN(%d, (MAX(%s) OVER () + 4) / 5)" % (floor, board.volume)
    keep = ["value IS NOT NULL"]
    if board.volume and not minimums:
        keep.append("%s >= floor" % board.volume)
    for column, least in sorted(minimums.items()):
        keep.append("%s >= ?" % column)
        args.append(least)
    order = "value %s, %s, player_key" % ("ASC" if sort == "asc" else "DESC", _TIES[kind])
    return db.all(
        "WITH g AS (SELECT a.player_key, COUNT(*) AS innings,"
        "  COUNT(DISTINCT a.match_key) AS matches, " + totals + " FROM " + table +
        "  WHERE a.match_key IN (SELECT m.match_key FROM matches m WHERE m.has_deliveries = 1"
        + where + ") AND " + only + innings_clause(innings_of) + " GROUP BY a.player_key),"
        " r AS (SELECT g.*, " + board.value + " AS value, " + least_sql + " AS floor FROM g),"
        " top AS (SELECT * FROM r WHERE " + " AND ".join(keep) + " ORDER BY " + order +
        "  LIMIT ?)"
        " SELECT top.*, p.player_id, p.name,"
        "  (SELECT t.name FROM " + _LATEST[kind] % team_only + " LIMIT 1) AS team"
        " FROM top JOIN players p USING (player_key) ORDER BY " + order,
        args + [limit] + team_args)
