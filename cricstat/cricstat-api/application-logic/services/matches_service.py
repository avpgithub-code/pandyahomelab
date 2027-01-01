"""Match list with scores, one match's scorecard, and leaderboards (F5 §3). Ratios from
metrics.py (F4 R17)."""
from typing import Dict, List, Optional, Tuple

from application_logic.services import metrics
from application_logic.services.common import dates, gender, page, team_slugs
from application_logic.services.players_service import display
from application_logic.services.slugs import player_slug
from db_logic.repository import matches_repo
from db_logic.repository.db import ServingDB
from shared.exceptions import BadFilter, Incompatible, NotFound

PHASES = ("powerplay", "middle", "death")
MULTI_DAY_MIN_BALLS = 2000        # Test bowling records usually ask for this many, not 100 overs


# The ICC World Cups under every name Cricsheet has used for them. Matched exactly, so that
# qualifiers and regional events with "World Cup" and a Final of their own stay out. A new name
# has to be added here, or the latest final stays the one before.
WORLD_CUPS = {
    ("ODI", "male"): ("icc-world-cup", "icc-cricket-world-cup", "world-cup"),
    ("T20I", "male"): ("icc-world-twenty20", "world-t20", "icc-men-s-t20-world-cup"),
    ("ODI", "female"): ("icc-women-s-world-cup",),
    ("T20I", "female"): ("icc-women-s-world-twenty20", "women-s-world-t20",
                         "icc-women-s-t20-world-cup"),
}
TOP_PLAYERS = 3                   # batters and bowlers shown per innings of a scorecard


def overs(balls: int, balls_per_over: int) -> str:
    """"50", "37.1": overs in that match's balls per over."""
    whole, rest = divmod(balls, balls_per_over)
    return "%d.%d" % (whole, rest) if rest else "%d" % whole


def score_line(inn: dict) -> str:
    """"287/6 (50 ov)", "350/8d", "142" (all out); overs in that match's balls per over."""
    s = str(inn["runs"])
    if inn["wickets"] < 10 or inn["declared"]:
        s += "/%d" % inn["wickets"]
    if inn["declared"]:
        s += "d"
    return s + " (%s ov)" % overs(inn["legal_balls"] or 0, inn.get("balls_per_over") or 6)


def with_scores(db: ServingDB, rows: List[dict]) -> List[dict]:
    """Shape match rows: both teams with slugs and their innings scores (super overs apart)."""
    slugs = team_slugs(db)
    scores = matches_repo.innings_scores(db, [r["match_id"] for r in rows])
    out = []
    for r in rows:
        inns = scores.get(r["match_id"], [])
        teams = []
        for key in (r["team1_key"], r["team2_key"]):
            t = slugs.get(slugs.slug(key)) or {}
            mine = [i for i in inns if i["team_key"] == key and not i["is_super_over"]]
            teams.append({"name": t.get("name"), "slug": slugs.slug(key),
                          "won": r["winner"] == t.get("name") and r["result"] == "win",
                          "innings": [score_line(i) for i in mine]})
        margin = None
        if r["result"] == "win":
            if r["win_by_innings"]:
                margin = "an innings and %s runs" % r["win_by_runs"]
            elif r["win_by_runs"] is not None:
                margin = "%s runs" % r["win_by_runs"]
            elif r["win_by_wickets"] is not None:
                margin = "%s wickets" % r["win_by_wickets"]
        out.append({"match_id": r["match_id"], "date": r["start_date"], "end_date": r["end_date"],
                    "format": r["format_key"], "gender": r["gender"],
                    "competition": r["competition"], "competition_slug": r["competition_slug"],
                    "venue": r["venue"], "city": r["city"], "result": r["result"],
                    "winner": r["winner"], "margin": margin, "method": r["method"],
                    "decided_by": r["decided_by"], "teams": teams,
                    "super_over": any(i["is_super_over"] for i in inns)})
    return out


def list_matches(db: ServingDB, scope: Optional[str], g: Optional[str], team: Optional[str],
                 date_from: Optional[str], date_to: Optional[str], limit: Optional[int],
                 offset: Optional[int]) -> Tuple[List[dict], dict, bool]:
    scope = db.scopes().check(scope) if scope else None
    g = gender(g)
    team_key = None
    if team:
        t = team_slugs(db).get(team)
        if t is None:
            raise NotFound("no team with slug %r" % team)
        team_key = t["team_key"]
    d_from, d_to = dates(date_from, date_to)
    limit, offset = page(limit, offset)
    rows = matches_repo.matches(db, scope, g, team_key, d_from, d_to, limit + 1, offset)
    return with_scores(db, rows[:limit]), {}, len(rows) > limit


def world_cup_finals(db: ServingDB, format_key: str, g: Optional[str],
                     year: Optional[int]) -> List[dict]:
    """World Cup finals, newest first: ODI and men's unless asked otherwise."""
    if format_key not in ("ODI", "T20I"):
        raise BadFilter("format is ODI or T20I")
    g = gender(g) or "male"
    rows = matches_repo.finals(db, format_key, g, WORLD_CUPS[format_key, g], year)
    return with_scores(db, rows)


def scorecard(db: ServingDB, match_id: str) -> Tuple[dict, dict]:
    """One match: the match list's row, plus toss, player of the match and each innings with its
    best batters and bowlers. Super overs decide ties and count towards no one's figures, so they
    are kept apart from the innings."""
    m = matches_repo.match(db, match_id)
    if m is None:
        raise NotFound("no match with id %r" % match_id)
    card = matches_repo.scorecard(db, m["match_key"])
    slugs = team_slugs(db)
    bpo = m["balls_per_over"]

    def team(key: Optional[int]) -> Optional[dict]:
        slug = slugs.slug(key) if key else None
        return {"name": (slugs.get(slug) or {}).get("name"), "slug": slug} if slug else None

    def best(kind: str, innings_no: int) -> List[dict]:
        return [r for r in card[kind] if r["innings_no"] == innings_no][:TOP_PLAYERS]

    tops = {(kind, i["innings_no"]): best(kind, i["innings_no"])
            for i in card["innings"] for kind in ("batting", "bowling")}
    ids = {r["player_id"] for rows in list(tops.values()) + [card["player_of_match"]]
           for r in rows}
    extra = display(db, sorted(ids)) if ids else {}

    def player(r: dict) -> dict:
        return {"player_id": r["player_id"], "name": r["name"],
                "slug": player_slug(r["name"], r["player_id"]), **extra.get(r["player_id"], {})}

    def batter(r: dict) -> dict:
        return dict(player(r), runs=r["runs"], balls_faced=r["balls_faced"], fours=r["fours"],
                    sixes=r["sixes"], not_out=not r["is_out"], dismissal=r["dismissal_kind"],
                    strike_rate=metrics.strike_rate(r["runs"], r["balls_faced"]))

    def bowler(r: dict) -> dict:
        return dict(player(r), wickets=r["wickets"], runs_conceded=r["runs_conceded"],
                    legal_balls=r["legal_balls"], overs=overs(r["legal_balls"], bpo),
                    maidens=r["maidens"], dots=r["dots"],
                    economy=metrics.economy(r["runs_conceded"], r["legal_balls"]))

    def innings(i: dict) -> dict:
        target = None
        if i["target_runs"] is not None:
            target = {"runs": i["target_runs"], "overs": i["target_overs"]}
        return {"innings_no": i["innings_no"], "batting_team": team(i["batting_team_key"]),
                "bowling_team": team(i["bowling_team_key"]),
                "score": score_line(dict(i, balls_per_over=bpo)), "runs": i["runs"],
                "wickets": i["wickets"], "legal_balls": i["legal_balls"],
                "overs": overs(i["legal_balls"], bpo), "declared": bool(i["declared"]),
                "forfeited": bool(i["forfeited"]), "target": target,
                "top_batters": [batter(r) for r in tops["batting", i["innings_no"]]],
                "top_bowlers": [bowler(r) for r in tops["bowling", i["innings_no"]]]}

    toss = team(m["toss_winner_key"])
    data = with_scores(db, [m])[0]
    data.update({
        "season": m["season"], "stage": m["event_stage"], "group": m["event_group"],
        "match_number": m["event_match_number"], "overs_limit": m["overs_limit"],
        "balls_per_over": bpo,
        "toss": {"winner": toss, "decision": m["toss_decision"]} if toss else None,
        "player_of_match": [player(r) for r in card["player_of_match"]],
        "innings": [innings(i) for i in card["innings"] if not i["is_super_over"]],
        "super_overs": [innings(i) for i in card["innings"] if i["is_super_over"]]})
    return data, {
        "strike_rate": metrics.DEFINITIONS["strike_rate"],
        "economy": "Economy = runs conceded × 6 ÷ legal balls, in that innings; byes, leg-byes and"
                   " penalty runs are not charged to the bowler."}


def _minimums(kind: str, metric: str, min_innings: Optional[int], min_balls: Optional[int],
              min_wickets: Optional[int]) -> Dict[str, int]:
    if min_wickets is not None and kind == "batting":
        raise BadFilter("min_wickets is for bowling leaderboards")
    given = {"innings": min_innings, "wickets": min_wickets,
             "balls_faced" if kind == "batting" else "legal_balls": min_balls}
    return {k: v for k, v in given.items() if v is not None}


def _check_phase(db: ServingDB, metric: str, scope: Optional[str], phase: str) -> None:
    if phase not in PHASES:
        raise BadFilter("phase is %s" % ", ".join(PHASES))
    if scope is None or scope in ("ALL", "LEAGUES") or db.scopes().family(scope) == "multi_day":
        raise Incompatible("phase needs a scope with one limited-overs format or league (e.g. "
                           "T20I, ODI, ipl); %s mixes or has no phases" % (scope or "no scope"))
    if metric in ("hundreds", "sixes", "dots", "best", "stumpings"):
        raise Incompatible("%s are not recorded by phase" % metric)


def _world_cups(tournament: str, scope: Optional[str], g: Optional[str]) -> Tuple[str, ...]:
    """The competitions a tournament ranking counts: that format's and gender's World Cups."""
    if tournament != "world-cup":
        raise BadFilter("tournament is world-cup")
    if (scope, g) not in WORLD_CUPS:
        raise BadFilter("a World Cup ranking needs scope ODI or T20I and a gender")
    return WORLD_CUPS[scope, g]


def leaderboard(db: ServingDB, kind: str, metric: str, scope: Optional[str], g: Optional[str],
                date_from: Optional[str], date_to: Optional[str], limit: Optional[int],
                phase: Optional[str] = None, min_innings: Optional[int] = None,
                min_balls: Optional[int] = None, min_wickets: Optional[int] = None,
                sort: Optional[str] = None,
                innings_of: Optional[str] = None,
                tournament: Optional[str] = None) -> Tuple[List[dict], dict, dict]:
    """(rows, metric definitions, qualification): the qualification is what a player needed to be
    listed, whether the caller asked for it or the API applied its own minimum."""
    boards = matches_repo.BOARDS[kind]
    if metric not in boards:
        raise BadFilter("metric for %s is one of %s" % (kind, ", ".join(boards)))
    if sort not in (None, "asc", "desc"):
        raise BadFilter("sort is asc or desc")
    if innings_of not in (None, "first", "chase"):
        raise BadFilter("innings is first or chase")
    scope = db.scopes().check(scope) if scope else None
    if kind == "fielding" and (phase or innings_of or min_innings or min_balls or min_wickets):
        raise BadFilter("fielding leaderboards take no phase, innings or minimums")
    if phase:
        _check_phase(db, metric, scope, phase)
    minimums = _minimums(kind, metric, min_innings, min_balls, min_wickets)
    g = gender(g)
    cups = _world_cups(tournament, scope, g) if tournament else None
    d_from, d_to = dates(date_from, date_to)
    limit, _ = page(limit if limit is not None else 10, 0)
    board = boards[metric]
    floor = board.floor
    if kind == "bowling" and scope and db.scopes().family(scope) == "multi_day":
        floor = MULTI_DAY_MIN_BALLS
    rows = matches_repo.leaders(db, kind, metric, scope, g, d_from, d_to, phase, minimums, floor,
                                sort or board.best_first, limit, innings_of, cups)
    out = []
    for r in rows:
        row = {"player_id": r["player_id"], "name": r["name"], "team": r["team"],
               "slug": player_slug(r["name"], r["player_id"])}
        if kind != "fielding":
            row.update(matches=r["matches"], innings=r["innings"])
        if kind == "fielding":
            row.update(stumpings=r["stumpings"])
        elif kind == "batting":
            row.update(runs=r["runs"], best=r["best"], balls_faced=r["balls_faced"],
                       average=metrics.batting_average(r["runs"], r["outs"]),
                       strike_rate=metrics.strike_rate(r["runs"], r["balls_faced"]),
                       hundreds=r["hundreds"], sixes=r["sixes"])
        else:
            row.update(wickets=r["wickets"], legal_balls=r["legal_balls"],
                       average=metrics.bowling_average(r["runs_conceded"], r["wickets"]),
                       economy=metrics.economy(r["runs_conceded"], r["legal_balls"]),
                       strike_rate=metrics.bowling_strike_rate(r["legal_balls"], r["wickets"]),
                       dots=r["dots"])
        out.append(row)
    names = display(db, [r["player_id"] for r in out])
    for row in out:
        row.update(names.get(row["player_id"], {"full_name": row["name"], "photo_url": None}))
    applied = dict(minimums)
    if board.volume and not minimums:
        applied[board.volume] = rows[0]["floor"] if rows else floor
    qualification = {"min_" + {"balls_faced": "balls", "legal_balls": "balls"}.get(k, k): v
                     for k, v in applied.items()}
    qualification["default"] = bool(applied) and not minimums
    keys = (("average", "strike_rate") if kind == "batting"
            else ("bowling_average", "economy", "bowling_strike_rate") if kind == "bowling" else ())
    return out, {k: metrics.DEFINITIONS[k] for k in keys}, qualification
