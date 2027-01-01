"""Players: profile, career, years, phases, splits, innings (F5 §3 "Players")."""
import re
from typing import Dict, List, Optional, Tuple

from application_logic.services import ages, countries, metrics
from application_logic.services.common import catalog_defs, dates, page, team_slugs
from application_logic.services.slugs import GENDER, full_name, player_slug
from db_logic.repository import meta_repo, pages_repo, players_repo
from db_logic.repository.db import ServingDB
from shared.exceptions import BadFilter, Incompatible, NotFound

ROLE_RULE = ("Derived from the ALL scope (or the most-played one): wicketkeeper when stumpings"
             " ≥ 1 per 20 matches; all-rounder when bowling in ≥ half the matches and averaging"
             " ≥ 20 with the bat; bowler when bowling in ≥ half the matches; otherwise batter.")
SPLITS = ("opponent", "venue", "season")
KINDS = ("batting", "bowling")
INNINGS = ("first", "chase")
ORDERS = ("oldest", "youngest")
FORMATS = ("TEST", "ODI", "T20I")
RESULTS = ("won", "lost", "tied", "drawn", "no_result")
POSITION_GROUPS = ((1, 3), (4, 7), (8, 11))     # 1-3 is what "top order" means here
_POSITIONS = re.compile(r"^(\d{1,2})(?:-(\d{1,2}))?$")
PHOTO_PATH = "/cricket/photos/"      # served by Nginx from data/photos (read-only)


def _player(db: ServingDB, player_id: str) -> dict:
    p = players_repo.identity(db, player_id)
    if p is None:
        raise NotFound("no player with id %r" % player_id)
    return p


def photo(p: dict) -> Optional[dict]:
    """The self-hosted Commons thumbnail and the credit its licence needs (P0.5), or None."""
    if not p.get("photo_file"):
        return None
    return {"url": PHOTO_PATH + p["photo_file"], "width": p["photo_width"],
            "height": p["photo_height"], "licence": p["photo_licence"],
            "licence_url": p["photo_licence_url"], "author": p["photo_author"],
            "source_url": p["photo_source_url"], "source": "Wikimedia Commons"}


def display(db: ServingDB, player_ids: List[str]) -> Dict[str, dict]:
    """{player_id: {"full_name", "photo_url"}} for a list of players (P0.5), same name rule as
    the profile; adds them to leaderboard and top-performer rows."""
    return {r["player_id"]: {"full_name": full_name(r["name"], (r["variants"] or "").split("|"),
                                                    r["wd_name"]),
                             "photo_url": PHOTO_PATH + r["photo_file"] if r["photo_file"] else None}
            for r in pages_repo.display_names(db, player_ids)}


def _ref(p: dict) -> dict:
    return {"player_id": p["player_id"], "name": p["name"],
            "slug": player_slug(p["name"], p["player_id"])}


def data_as_of(db: ServingDB) -> Optional[str]:
    return db.cached("build", lambda: meta_repo.latest_build(db) or {}).get("data_as_of")


AGE_RULE = ("Whole years on the data's last day, from a full Wikidata birth date. Unknown where"
            " there is none or it can't be right beside the player's matches.")


def age_list(db: ServingDB, order: str, gender: Optional[str], team: Optional[str],
             format_key: Optional[str], limit: Optional[int]) -> Tuple[dict, dict]:
    """The oldest or youngest of the players with an international match in the last 12 months."""
    if order not in ORDERS:
        raise BadFilter("order must be one of %s" % ", ".join(ORDERS))
    if format_key and format_key not in FORMATS:
        raise BadFilter("scope must be one of %s" % ", ".join(FORMATS))
    if gender and gender not in GENDER:
        raise BadFilter("gender must be male or female")
    side = team_slugs(db).get(team) if team else None
    if team and (side is None or side["team_type"] != "international"):
        raise NotFound("no international team %r" % team)
    limit, _ = page(limit, None)
    as_of = data_as_of(db)
    since = ages.window_start(as_of)
    rows = players_repo.active_internationals(db, since, gender, side and side["team_key"],
                                              format_key)
    latest: Dict[str, dict] = {}
    for r in rows:                              # latest first: the side he or she last played for
        latest.setdefault(r["player_id"], r)
    known = []
    for r in latest.values():
        born = ages.known_birth(r["date_of_birth"], r["first_date"], r["last_date"])
        if ages.age(born, as_of) is not None:
            known.append(r)
    known.sort(key=lambda r: r["player_id"])
    known.sort(key=lambda r: r["date_of_birth"], reverse=order == "youngest")
    shown = display(db, [r["player_id"] for r in known[:limit]])
    players = [dict(_ref(r), full_name=shown.get(r["player_id"], {}).get("full_name"),
                    gender=r["gender"], team=r["team"], date_of_birth=r["date_of_birth"],
                    age=ages.age(r["date_of_birth"], as_of), last_match=r["last_match"])
               for r in known[:limit]]
    return ({"order": order, "active_after": since, "active_players": len(latest),
             "with_birth_date": len(known), "players": players}, {"age": AGE_RULE})


def derive_role(c: Dict[str, Optional[dict]]) -> Optional[str]:
    m = (c.get("matches") or {}).get("matches") or 0
    if not m:
        return None
    bat, bowl, fld = c.get("batting") or {}, c.get("bowling") or {}, c.get("fielding") or {}
    if (fld.get("stumpings") or 0) * 20 >= m:
        return "wicketkeeper"
    bowls = (bowl.get("innings") or 0) * 2 >= m
    if bowls and (bat.get("average") or 0) >= 20:
        return "all-rounder"
    return "bowler" if bowls else "batter"


def profile(db: ServingDB, player_id: str) -> Tuple[dict, dict]:
    p = _player(db, player_id)
    slugs = team_slugs(db)
    teams = []
    for t in players_repo.teams(db, p["player_key"]):
        teams.append(dict(slug=slugs.find(t["name"], t["gender"], t["team_type"]),
                          name=t["name"], gender=t["gender"], team_type=t["team_type"],
                          matches=t["matches"], first_date=t["first_date"],
                          last_date=t["last_date"]))
    scopes = players_repo.scopes_played(db, p["player_key"])
    gender = scopes[0]["gender"] if scopes else None
    basis = next((s["scope"] for s in scopes if s["scope"] == "ALL"),
                 scopes[0]["scope"] if scopes else None)
    role = derive_role(players_repo.career(db, p["player_key"], basis)) if basis else None
    main = countries.main_team(p["player_id"], gender, teams)
    if main and "slug" not in main:             # a listed country: it has no team page here
        main = dict(main, slug=slugs.find(main["name"], main["gender"], main["team_type"]),
                    matches=None, first_date=None, last_date=None)
    variants = pages_repo.name_variants(db, p["player_key"])
    born = ages.known_birth(p["date_of_birth"], *ages.span(scopes))
    data = dict(_ref(p), full_name=full_name(p["name"], variants, p["wd_name"]),
                unique_name=p["unique_name"], gender=gender,
                gender_label=GENDER.get(gender), main_team=main, role=role,
                coverage_note=countries.coverage_note(p["player_id"]),
                bio={"wikidata_qid": p["wikidata_qid"], "date_of_birth": born,
                     "age": ages.age(born, data_as_of(db)),
                     "birthplace": p["birthplace"], "country_for_sport": p["country_for_sport"],
                     "source": "Wikidata (CC0)" if p["wikidata_qid"] else None},
                photo=photo(p),
                teams=teams,
                scopes=[{"scope": s["scope"], "matches": s["matches"],
                         "first_date": s["first_date"], "last_date": s["last_date"]}
                        for s in scopes],
                first_date=min((s["first_date"] for s in scopes), default=None),
                last_date=max((s["last_date"] for s in scopes), default=None))
    return data, {"role": ROLE_RULE, "age": AGE_RULE}


def career(db: ServingDB, player_id: str, scope: str) -> Tuple[dict, dict]:
    p = _player(db, player_id)
    scope = db.scopes().check(scope)
    c = players_repo.career(db, p["player_key"], scope)
    bat, bowl, fld = c["batting"], c["bowling"], c["fielding"]
    data = {
        "player": dict(_ref(p), gender=(c["matches"] or {}).get("gender")),
        "scope": scope,
        "matches": (c["matches"] or {}).get("matches", 0),
        "first_date": (c["matches"] or {}).get("first_date"),
        "last_date": (c["matches"] or {}).get("last_date"),
        "batting": _bat(bat),
        "bowling": _bowl(bowl),
        "fielding": None if not fld else {
            "catches": fld["catches"], "stumpings": fld["stumpings"],
            "run_out_involvements": fld["run_outs"], "dismissals": fld["dismissals"],
            "notes": {"run_out_involvements": "Not an official statistic: counts each fielder"
                                              " listed in a run-out, so shared run-outs credit"
                                              " both."}},
    }
    defs = catalog_defs(db, [("v_player_batting", "average"), ("v_player_batting", "strike_rate"),
                             ("v_player_batting", "balls_faced"), ("v_player_bowling", "economy"),
                             ("v_player_bowling", "average"), ("v_player_bowling", "strike_rate"),
                             ("v_player_bowling", "wickets"), ("v_player_bowling", "maidens"),
                             ("v_player_fielding", "run_outs")])
    return data, defs


def _bat(b: Optional[dict]) -> Optional[dict]:
    if not b:
        return None
    out = {k: b[k] for k in ("innings", "not_outs", "runs", "balls_faced", "high_score", "average",
                             "strike_rate", "hundreds", "fifties", "ducks", "fours", "sixes")}
    out["high_score_not_out"] = bool(b["high_score_not_out"])
    return out


def _bowl(b: Optional[dict]) -> Optional[dict]:
    if not b:
        return None
    out = {k: b[k] for k in ("innings", "legal_balls", "overs_display", "maidens", "runs_conceded",
                             "wickets", "average", "economy", "strike_rate", "four_wkt_hauls",
                             "five_wkt_hauls")}
    out["best"] = {"wickets": b["best_bowling_wkts"], "runs": b["best_bowling_runs"]}
    return out


def years(db: ServingDB, player_id: str, scope: str) -> Tuple[List[dict], dict]:
    p = _player(db, player_id)
    scope = db.scopes().check(scope)
    rows = []
    for y in players_repo.years(db, p["player_key"], scope):
        outs = (y["bat_innings"] or 0) - (y["not_outs"] or 0)
        rows.append(dict(y, average=metrics.batting_average(y["runs"], outs),
                         strike_rate=metrics.strike_rate(y["runs"], y["balls_faced"]),
                         bowling_average=metrics.bowling_average(y["runs_conceded"], y["wickets"]),
                         economy=metrics.economy(y["runs_conceded"], y["legal_balls"])))
    return rows, _defs("average", "strike_rate", "bowling_average", "economy")


def phases(db: ServingDB, player_id: str, scope: str) -> Tuple[List[dict], dict]:
    p = _player(db, player_id)
    scopes = db.scopes()
    scope = scopes.check(scope)
    if scope in ("ALL", "LEAGUES") or scopes.family(scope) == "multi_day":
        raise Incompatible("phases need one limited-overs format or league (e.g. T20I, ODI, ipl);"
                           " %s mixes or has no phases" % scope)
    rows = []
    for r in players_repo.phases(db, p["player_key"], scope):
        rows.append({"format_family": r["format_family"], "phase": r["phase"],
                     "label": r["label"], "bat_runs": r["bat_runs"], "bat_balls": r["bat_balls"],
                     "bat_outs": r["bat_outs"],
                     "bat_strike_rate": metrics.strike_rate(r["bat_runs"], r["bat_balls"]),
                     "bowl_balls": r["bowl_balls"], "bowl_runs": r["bowl_runs"],
                     "bowl_wkts": r["bowl_wkts"],
                     "bowl_economy": metrics.economy(r["bowl_runs"], r["bowl_balls"])})
    defs = _defs("strike_rate", "economy")
    defs.update(catalog_defs(db, [("v_player_phase", "")]))
    return rows, defs


def splits(db: ServingDB, player_id: str, scope: str, by: str) -> Tuple[dict, dict]:
    p = _player(db, player_id)
    if by not in SPLITS:
        raise BadFilter("by must be one of %s" % ", ".join(SPLITS))
    scope = db.scopes().check(scope)
    raw = players_repo.splits(db, p["player_key"], scope, by)
    slugs = team_slugs(db)
    out = {}
    for kind, rows in raw.items():
        shaped = []
        for r in rows:
            row = dict(r)
            if by == "opponent":
                row["slug"] = slugs.find(r["label"], r["gender"], r["team_type"])
            if kind == "batting":
                row["average"] = metrics.batting_average(r["runs"], r["outs"])
                row["strike_rate"] = metrics.strike_rate(r["runs"], r["balls_faced"])
            else:
                row["average"] = metrics.bowling_average(r["runs_conceded"], r["wickets"])
                row["economy"] = metrics.economy(r["runs_conceded"], r["legal_balls"])
            shaped.append(row)
        key = "runs" if kind == "batting" else "wickets"
        out[kind] = sorted(shaped, key=lambda r: (-(r[key] or 0), str(r["label"])))
    return {"by": by, "scope": scope, **out}, _defs("average", "strike_rate", "bowling_average",
                                                     "economy")


def _positions(value: str) -> Tuple[int, int]:
    """'1' or '1-3' -> (1, 3)."""
    m = _POSITIONS.match(value)
    if m:
        low, high = int(m.group(1)), int(m.group(2) or m.group(1))
        if 1 <= low <= high <= 12:               # 12: a concussion or impact substitute
            return low, high
    raise BadFilter("position is a number or a range such as 1-2, between 1 and 12")


def innings_split(db: ServingDB, player_id: str, scope: str, kind: str, innings_of: Optional[str],
                  result: Optional[str], position: Optional[str], opponent: Optional[str],
                  date_from: Optional[str], date_to: Optional[str]) -> Tuple[dict, dict]:
    p = _player(db, player_id)
    scopes = db.scopes()
    scope = scopes.check(scope)
    for name, value, allowed in (("kind", kind, KINDS), ("innings", innings_of, INNINGS),
                                 ("result", result, RESULTS)):
        if value and value not in allowed:
            raise BadFilter("%s must be one of %s" % (name, ", ".join(allowed)))
    if position and kind != "batting":
        raise Incompatible("position is the player's own batting position, so it needs"
                           " kind=batting; bowling already gives wickets by position")
    if innings_of == "first" and scope not in ("ALL", "LEAGUES") \
            and scopes.family(scope) == "multi_day":
        raise Incompatible("innings=first is for limited overs; in Tests only innings=chase"
                           " (the fourth innings) is supported")
    positions = _positions(position) if position else None
    team = team_slugs(db).get(opponent) if opponent else None
    if opponent and team is None:
        raise NotFound("no team %r" % opponent)
    opponent_key = team["team_key"] if team else None
    d_from, d_to = dates(date_from, date_to)
    totals, by_position = players_repo.innings_split(
        db, p["player_key"], scope, kind, innings_of, result, positions, opponent_key, d_from,
        d_to)
    totals = {k: v or 0 for k, v in totals.items()}          # no innings: zeros, not nulls
    data = {"player": _ref(p), "scope": scope, "kind": kind}
    if kind == "batting":
        outs = totals.pop("outs")
        data["batting"] = dict(
            totals, not_outs=totals["innings"] - outs,
            high_score=totals["high_score"] if totals["innings"] else None,
            average=metrics.batting_average(totals["runs"], outs),
            strike_rate=metrics.strike_rate(totals["runs"], totals["balls_faced"]))
        defs = _defs("average", "strike_rate")
    else:
        count = {r["position"]: r["wickets"] for r in by_position}
        credited = sum(count.values())
        groups = []
        for low, high in POSITION_GROUPS:
            high_seen = max([high] + [n for n in count if n > high]) if high == 11 else high
            n = sum(count.get(i, 0) for i in range(low, high_seen + 1))
            groups.append({"positions": "%d-%d" % (low, high), "wickets": n,
                           "share_pct": n * 100.0 / credited if credited else None})
        data["bowling"] = dict(
            totals,
            average=metrics.bowling_average(totals["runs_conceded"], totals["wickets"]),
            economy=metrics.economy(totals["runs_conceded"], totals["legal_balls"]),
            by_position=groups)
        defs = _defs("bowling_average", "economy")
    return data, defs


def innings(db: ServingDB, player_id: str, scope: str, date_from: Optional[str],
            date_to: Optional[str], limit: Optional[int], offset: Optional[int]
            ) -> Tuple[List[dict], dict, bool]:
    p = _player(db, player_id)
    scope = db.scopes().check(scope)
    d_from, d_to = dates(date_from, date_to)
    limit, offset = page(limit, offset)
    rows = players_repo.innings(db, p["player_key"], scope, d_from, d_to, limit + 1, offset)
    more = len(rows) > limit
    rows = rows[:limit]
    detail = players_repo.innings_detail(db, p["player_key"], [r["match_id"] for r in rows])
    slugs = team_slugs(db)
    out = []
    for r in rows:
        out.append({"match_id": r["match_id"], "date": r["start_date"], "format": r["format_key"],
                    "team": slugs.slug(r["team_key"]),
                    "opponent": {"name": r["opponent"],
                                 "slug": slugs.find(r["opponent"], r["gender"], r["team_type"])},
                    "venue": r["venue"], "city": r["city"], "result": r["result"],
                    "winner": r["winner"],
                    "batting": [b for b in detail["batting"] if b["match_id"] == r["match_id"]],
                    "bowling": [b for b in detail["bowling"] if b["match_id"] == r["match_id"]]})
    for row in out:
        for b in row["batting"] + row["bowling"]:
            b.pop("match_id")
    return out, {}, more


def _defs(*keys: str) -> dict:
    return {k: metrics.DEFINITIONS[k] for k in keys}
