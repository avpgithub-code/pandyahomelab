"""Player queries. Counts come from the marts and atoms; ratios from the F4 views where a view
covers the request (career), otherwise application-logic/services/metrics.py computes them."""
from typing import List, Optional, Tuple

from db_logic.repository.db import ServingDB


def identity(db: ServingDB, player_id: str) -> Optional[dict]:
    return db.one("SELECT p.player_key, p.player_id, p.name, p.unique_name, b.wikidata_qid,"
                  " b.date_of_birth, b.birthplace, b.country_for_sport, b.full_name AS wd_name,"
                  " b.photo_file, b.photo_width, b.photo_height, b.photo_licence,"
                  " b.photo_licence_url, b.photo_author, b.photo_source_url"
                  " FROM players p LEFT JOIN player_bio b USING (player_key)"
                  " WHERE p.player_id = ?", (player_id,))


def active_internationals(db: ServingDB, since: str, gender: Optional[str],
                          team_key: Optional[int], format_key: Optional[str]) -> List[dict]:
    """One row per player and international side with a match after `since`, latest first, with the
    birth date and the span of the whole career."""
    where, args = "m.start_date > ? AND t.team_type = 'international'", [since]
    for column, value in (("m.gender", gender), ("mp.team_key", team_key),
                          ("m.format_key", format_key)):
        if value is not None:
            where, args = where + " AND %s = ?" % column, args + [value]
    return db.all(
        "WITH a AS (SELECT mp.player_key, mp.team_key, m.gender, MAX(m.start_date) AS last_match"
        " FROM matches m JOIN match_players mp USING (match_key)"
        " JOIN teams t ON t.team_key = mp.team_key WHERE %s"
        " GROUP BY mp.player_key, mp.team_key, m.gender)"
        " SELECT p.player_id, p.name, b.full_name AS wd_name, b.date_of_birth, a.gender,"
        " t.name AS team, a.last_match,"
        " (SELECT MIN(first_date) FROM player_career c WHERE c.player_key = a.player_key)"
        "  AS first_date,"
        " (SELECT MAX(last_date) FROM player_career c WHERE c.player_key = a.player_key)"
        "  AS last_date"
        " FROM a JOIN players p USING (player_key) JOIN teams t ON t.team_key = a.team_key"
        " LEFT JOIN player_bio b ON b.player_key = a.player_key"
        " ORDER BY a.last_match DESC, p.player_id" % where, args)


def teams(db: ServingDB, player_key: int) -> List[dict]:
    return db.all("SELECT t.name, t.gender, t.team_type, pt.matches, pt.first_date, pt.last_date"
                  " FROM player_teams pt JOIN teams t USING (team_key)"
                  " WHERE pt.player_key = ? ORDER BY t.team_type = 'club', pt.matches DESC",
                  (player_key,))


def scopes_played(db: ServingDB, player_key: int) -> List[dict]:
    return db.all("SELECT scope, gender, matches, first_date, last_date FROM player_career"
                  " WHERE player_key = ? ORDER BY matches DESC", (player_key,))


def career(db: ServingDB, player_key: int, scope: str) -> dict:
    out = {}
    for view, key in (("v_player_batting", "batting"), ("v_player_bowling", "bowling"),
                      ("v_player_fielding", "fielding")):
        out[key] = db.one("SELECT * FROM %s WHERE player_key = ? AND scope = ?" % view,
                          (player_key, scope))
    out["matches"] = db.one("SELECT matches, gender, first_date, last_date FROM player_career"
                            " WHERE player_key = ? AND scope = ?", (player_key, scope))
    return out


def years(db: ServingDB, player_key: int, scope: str) -> List[dict]:
    return db.all("SELECT year, matches, runs, bat_innings, not_outs, balls_faced, wickets,"
                  " legal_balls, runs_conceded FROM player_year"
                  " WHERE player_key = ? AND scope = ? ORDER BY year", (player_key, scope))


def phases(db: ServingDB, player_key: int, scope: str) -> List[dict]:
    where, args = db.scopes().clause(scope, "s")
    return db.all(
        "SELECT f.format_family, s.phase, d.label, d.from_over,"
        " SUM(s.bat_runs) AS bat_runs, SUM(s.bat_balls) AS bat_balls, SUM(s.bat_outs) AS bat_outs,"
        " SUM(s.bowl_balls) AS bowl_balls, SUM(s.bowl_runs) AS bowl_runs,"
        " SUM(s.bowl_wkts) AS bowl_wkts"
        " FROM phase_stats s"
        " JOIN (SELECT DISTINCT format_key, format_family FROM format_map) f USING (format_key)"
        " JOIN phase_defs d ON d.format_family = f.format_family AND d.phase = s.phase"
        " WHERE s.player_key = ? AND %s"
        " GROUP BY f.format_family, s.phase, d.label, d.from_over"
        " ORDER BY f.format_family, d.from_over" % where, [player_key] + args)


_SPLIT = {
    "opponent": ("o.name AS label, o.gender, o.team_type", "teams o ON o.team_key = a.opponent_key",
                 "a.opponent_key"),
    "venue": ("cv.name AS label, cv.city, cv.country", "venues v ON v.venue_key = a.venue_key"
              " JOIN venues cv ON cv.venue_key = COALESCE(v.canonical_venue_key, v.venue_key)",
              "cv.venue_key"),
    "season": ("a.season AS label", None, "a.season"),
}


def splits(db: ServingDB, player_key: int, scope: str, by: str) -> dict:
    """Batting and bowling totals grouped by opponent, canonical venue or season."""
    cols, join, group = _SPLIT[by]
    out = {}
    for kind, table, sums in (
            ("batting", "batting_innings", "COUNT(*) AS innings, SUM(a.runs) AS runs,"
             " SUM(a.balls_faced) AS balls_faced, SUM(a.is_out) AS outs,"
             " SUM(a.runs >= 100) AS hundreds, SUM(a.runs BETWEEN 50 AND 99) AS fifties"),
            ("bowling", "bowling_innings", "COUNT(*) AS innings, SUM(a.legal_balls) AS legal_balls,"
             " SUM(a.runs_conceded) AS runs_conceded, SUM(a.wickets) AS wickets")):
        where, args = db.scopes().clause(scope, "a")
        out[kind] = db.all(
            "SELECT %s, %s, COUNT(DISTINCT a.match_key) AS matches FROM %s a %s"
            " WHERE a.player_key = ? AND a.is_super_over = 0 AND %s GROUP BY %s"
            % (cols, sums, table, ("JOIN " + join) if join else "", where, group),
            [player_key] + args)
    return out


def innings_clause(innings_of: Optional[str]) -> str:
    """SQL on innings atoms `a`. A chase is the second innings, or the fourth of a Test; the first
    innings is for limited overs only."""
    if innings_of == "chase":
        return " AND a.innings_no = CASE a.format_key WHEN 'TEST' THEN 4 ELSE 2 END"
    if innings_of == "first":
        return " AND a.innings_no = 1 AND a.format_key <> 'TEST'"
    return ""


def innings_split(db: ServingDB, player_key: int, scope: str, kind: str, innings_of: Optional[str],
                  result: Optional[str], positions: Optional[Tuple[int, int]],
                  opponent_key: Optional[int], date_from: Optional[str],
                  date_to: Optional[str]) -> Tuple[dict, List[dict]]:
    """Totals over the player's innings that pass every filter and, for bowling, the wickets in
    those innings by the dismissed batter's position. Super overs are left out. A chase is the
    second innings, or the fourth of a Test."""
    where, args = db.scopes().clause(scope, "a")
    dates, dargs = _dates("a.start_date", date_from, date_to)
    where, args = "a.player_key = ? AND a.is_super_over = 0 AND " + where + dates, \
        [player_key] + args + dargs
    join = ""
    if result:
        join = (" JOIN team_results t ON t.match_key = a.match_key AND t.team_key = a.team_key")
        where, args = where + " AND t.outcome = ?", args + [result]
    where += innings_clause(innings_of)
    if positions:
        where, args = where + " AND a.batting_position BETWEEN ? AND ?", args + list(positions)
    if opponent_key is not None:
        where, args = where + " AND a.opponent_key = ?", args + [opponent_key]
    if kind == "batting":
        totals = db.one(
            "SELECT COUNT(DISTINCT a.match_key) AS matches, COUNT(*) AS innings,"
            " SUM(a.runs) AS runs, SUM(a.balls_faced) AS balls_faced, SUM(a.is_out) AS outs,"
            " MAX(a.runs) AS high_score, SUM(a.runs >= 100) AS hundreds,"
            " SUM(a.runs >= 100 AND a.is_out = 0) AS hundreds_not_out,"
            " SUM(a.runs BETWEEN 50 AND 99) AS fifties"
            " FROM batting_innings a%s WHERE %s" % (join, where), args)
        return totals, []
    totals = db.one(
        "SELECT COUNT(DISTINCT a.match_key) AS matches, COUNT(*) AS innings,"
        " SUM(a.legal_balls) AS legal_balls, SUM(a.runs_conceded) AS runs_conceded,"
        " SUM(a.wickets) AS wickets FROM bowling_innings a%s WHERE %s" % (join, where), args)
    by_position = db.all(
        "SELECT b.batting_position AS position, COUNT(*) AS wickets FROM bowling_innings a%s"
        " JOIN dismissals d ON d.match_key = a.match_key AND d.innings_no = a.innings_no"
        "  AND d.bowler_key = a.player_key AND d.credited_to_bowler = 1"
        " JOIN batting_innings b ON b.match_key = d.match_key AND b.innings_no = d.innings_no"
        "  AND b.player_key = d.player_out_key"
        " WHERE %s GROUP BY b.batting_position" % (join, where), args)
    return totals, by_position


def innings(db: ServingDB, player_key: int, scope: str, date_from: Optional[str],
            date_to: Optional[str], limit: int, offset: int) -> List[dict]:
    """One row per match: the player's batting and bowling in it (super overs excluded)."""
    where, args = db.scopes().clause(scope, "m")
    dates, dargs = _dates("m.start_date", date_from, date_to)
    return db.all(
        "SELECT m.match_id, m.start_date, m.format_key, m.gender, t.name AS team,"
        " o.name AS opponent, o.team_type, v.name AS venue, v.city, mp.team_key, m.result,"
        " w.name AS winner"
        " FROM match_players mp JOIN matches m USING (match_key)"
        " JOIN teams t ON t.team_key = mp.team_key"
        " JOIN teams o ON o.team_key = CASE WHEN m.team1_key = mp.team_key THEN m.team2_key"
        "  ELSE m.team1_key END"
        " JOIN venues v ON v.venue_key = m.venue_key"
        " LEFT JOIN teams w ON w.team_key = m.winner_key"
        " WHERE mp.player_key = ? AND m.has_deliveries = 1 AND %s %s"
        " ORDER BY m.start_date DESC, m.match_id DESC LIMIT ? OFFSET ?" % (where, dates),
        [player_key] + args + dargs + [limit, offset])


def innings_detail(db: ServingDB, player_key: int, match_ids: List[str]) -> dict:
    if not match_ids:
        return {"batting": [], "bowling": []}
    marks = ", ".join("?" * len(match_ids))
    bat = db.all("SELECT m.match_id, a.innings_no, a.batting_position, a.runs, a.balls_faced,"
                 " a.fours, a.sixes, a.is_out, a.dismissal_kind FROM batting_innings a"
                 " JOIN matches m USING (match_key) WHERE a.player_key = ? AND a.is_super_over = 0"
                 " AND m.match_id IN (%s) ORDER BY a.innings_no" % marks, [player_key] + match_ids)
    bowl = db.all("SELECT m.match_id, a.innings_no, a.legal_balls, a.runs_conceded, a.wickets,"
                  " a.maidens, a.wides, a.noballs, a.dots FROM bowling_innings a"
                  " JOIN matches m USING (match_key) WHERE a.player_key = ?"
                  " AND a.is_super_over = 0 AND m.match_id IN (%s) ORDER BY a.innings_no"
                  % marks, [player_key] + match_ids)
    return {"batting": bat, "bowling": bowl}


def _dates(col: str, date_from: Optional[str], date_to: Optional[str]):
    sql, args = "", []
    if date_from:
        sql += " AND %s >= ?" % col
        args.append(date_from)
    if date_to:
        sql += " AND %s <= ?" % col
        args.append(date_to)
    return sql, args
