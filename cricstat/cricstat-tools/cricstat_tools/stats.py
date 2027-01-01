"""Players, leaderboards, teams and matches. The API's answers run to 26 KB, so each tool keeps what
a visitor would ask about. Ratios are cut to 2 decimals, not rounded, as on the site (F4 R23)."""
import math
from decimal import ROUND_DOWN, Decimal
from typing import Any, Dict, List, Optional

from pydantic import BeforeValidator, Field
from typing_extensions import Annotated, Literal

from cricstat_tools.client import ApiClient
from cricstat_tools.registry import TEAM, Args, TeamSlug, Tool
from cricstat_tools.result import ToolError, ToolResult, fit

LEAGUE_SLUGS = ("ipl (Indian Premier League), bbl (Big Bash League), psl, cpl, sa20, mlc, "
                "t20-blast, the-hundred-men, wpl (Women's Premier League), "
                "wbbl (Women's Big Bash League), the-hundred-women")
Scope = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]+$", max_length=60)]
Date = Annotated[str, Field(pattern=r"^\d{4}(-\d{2}){0,2}$")]
SCOPE = ("Use the format the question names: TEST, ODI or T20I (internationals only). If it names "
         "none, use ODI. For one league, its slug: " + LEAGUE_SLUGS +
         "; LEAGUES for all featured leagues pooled (never use it for one named league); "
         "ALL only when the visitor asks for every international and league match together: it is "
         "not a format, and its totals are far larger than any one format's.")
ALL_NOTE = ("scope ALL pools internationals and league matches, so these totals are not any one "
            "format's. If the question names a format (Test, ODI, T20I), call again with that "
            "scope.")


def _warn_if_all(r: ToolResult, scope: str) -> ToolResult:
    if scope == "ALL" and r.status == "ok" and isinstance(r.data, dict):
        r.data["note"] = ALL_NOTE
    return r
DATE = "A date (2020-01-31), a year (2020) or a season (2023-24)."

RATIOS = ("average", "strike_rate", "economy", "bowling_average", "bat_strike_rate",
          "bowl_economy", "win_pct")
RESULT_COUNTS = ("matches", "won", "lost", "tied", "drawn", "no_result", "win_pct")


def cut(v: Optional[float]) -> Optional[float]:
    """6.5577 → 6.55. Through Decimal, because 8.29 * 100 is 828.99… in floating point."""
    if v is None or abs(v) >= 1e15:              # too big to have decimals; infinity too
        return v if v is None or math.isfinite(v) else None
    return float(Decimal(repr(v)).quantize(Decimal("0.01"), ROUND_DOWN))


def tidy(row: Dict[str, Any], keys: Optional[tuple] = None) -> Dict[str, Any]:
    """The row with ratios cut and empty values left out."""
    return {k: cut(row[k]) if k in RATIOS else row[k] for k in (keys or row)
            if row.get(k) is not None}


# ── player_stats ──
def _slugify(v: Any) -> Any:
    """'Australia' or 'Australia Women' -> australia, australia-women."""
    return "-".join(v.strip().lower().split()) if isinstance(v, str) else v



SPLIT_BY = {"opponents": "opponent", "venues": "venue", "seasons": "season"}
SPLIT_BYTES = 2700               # for batting and for bowling, so one can't crowd out the other


class PlayerStatsArgs(Args):
    player_id: Annotated[str, Field(pattern=r"^[0-9a-f]{8}$")] = Field(
        description="From resolve_player, e.g. 'ba607b88'.")
    view: Literal["career", "years", "phases", "opponents", "venues", "seasons"] = Field(
        "career", description="career: totals. years: by calendar year. phases: powerplay, middle "
                              "and death overs; needs one limited-overs scope. opponents, venues, "
                              "seasons: split that way.")
    scope: Scope = Field("ODI", description=SCOPE)
    opponent: Optional[Annotated[str, BeforeValidator(_slugify), Field(
        pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$", max_length=80)]] = Field(
        None, description="Only with view=opponents: just this team. " + TEAM + " A plain name "
                          "such as 'australia' also works and picks the side the player faced.")


def _same_team(slug: str, wanted: str) -> bool:
    """A slug such as australia-women, or a plain name such as australia (either side)."""
    if slug == wanted:
        return True
    return not wanted.endswith(("-men", "-women")) and slug in (wanted + "-men", wanted + "-women")


def _other_side(slug: str) -> Optional[str]:
    """australia-men -> australia-women and back; None for a plain name or a club."""
    if slug.endswith("-women"):
        return slug[:-len("-women")] + "-men"
    if slug.endswith("-men"):
        return slug[:-len("-men")] + "-women"
    return None


def player_stats(client: ApiClient, args: PlayerStatsArgs) -> ToolResult:
    if args.opponent and args.view != "opponents":
        raise ToolError("unsupported", "opponent works only with view=opponents.")
    path = "/v1/players/%s/" % args.player_id
    data: Dict[str, Any] = {"player_id": args.player_id, "view": args.view, "scope": args.scope}
    short = False
    if args.view == "career":
        d, meta = client.get(path + "career", scope=args.scope)
        found = d["matches"]
        data.update(name=d["player"]["name"], gender=d["player"]["gender"], matches=d["matches"],
                    first_match=d["first_date"], last_match=d["last_date"])
        for kind in ("batting", "bowling", "fielding"):
            if d[kind]:
                data[kind] = tidy(d[kind])
    elif args.view in ("years", "phases"):
        rows, meta = client.get(path + args.view, scope=args.scope)
        if args.view == "years":
            rows = sorted(rows, key=lambda r: -r["year"])      # if rows must go, the oldest do
        found = [tidy({k: v for k, v in r.items() if k != "format_family"}) for r in rows]
        data[args.view], short = fit(found, 40, 5500)
    else:
        d, meta = client.get(path + "splits", scope=args.scope, by=SPLIT_BY[args.view])
        found = False
        for kind in ("batting", "bowling"):
            rows = d[kind]
            if args.opponent:
                rows = [r for r in rows if _same_team(r["slug"], args.opponent)]
            if args.view == "seasons":
                rows = sorted(rows, key=lambda r: r["label"], reverse=True)
            rows = [tidy(dict({SPLIT_BY[args.view]: r["label"]}, **{
                k: v for k, v in r.items()
                if k not in ("label", "gender", "team_type", "city", "country")})) for r in rows]
            data[kind], left_out = fit(rows, 40, SPLIT_BYTES)
            found, short = found or bool(rows), short or left_out
    if not found:
        if args.opponent and args.view == "opponents":
            other = _other_side(args.opponent)
            seen = [r for kind in ("batting", "bowling") for r in d[kind]
                    if other and r["slug"] == other]
            if seen:
                return ToolResult(status="not_found", meta=meta, data={
                    "reason": "This player has no matches against %r but has played %r: that "
                              "is the side of the game this player is in. Use opponent=%r." % (
                                  args.opponent, other, other)})
        # ALL leaves out domestic matches outside the featured leagues, so say what there is.
        scopes = client.get("/v1/players/" + args.player_id).data["scopes"]
        return ToolResult(status="not_found", meta=meta, data={
            "reason": "This player has nothing recorded for scope %s%s." % (
                args.scope, " against %r" % args.opponent if args.opponent else ""),
            "scopes_played": {s["scope"]: s["matches"] for s in scopes}})
    return _warn_if_all(ToolResult(status="ok", data=data, meta=meta, truncated=short), args.scope)


# ── innings_split ──
TOP_ORDER_NOTE = "Top order means batting positions 1-3: say so in the answer."


class InningsSplitArgs(Args):
    player_id: Annotated[str, Field(pattern=r"^[0-9a-f]{8}$")] = Field(
        description="From resolve_player, e.g. 'ba607b88'.")
    kind: Literal["batting", "bowling"] = "batting"
    scope: Scope = Field("ODI", description=SCOPE)
    innings: Optional[Literal["first", "chase"]] = Field(
        None, description="Which innings the player batted or bowled in. chase: a run chase (the "
                          "second innings, or a Test's fourth). first: the first innings, limited "
                          "overs only. For bowling, chase means bowling to the side chasing.")
    result: Optional[Literal["won", "lost", "tied", "drawn", "no_result"]] = Field(
        None, description="How the match ended for the player's team.")
    position: Optional[Annotated[str, Field(pattern=r"^\d{1,2}(-\d{1,2})?$")]] = Field(
        None, description="Batting only: the player's own batting position, such as '3', or a "
                          "range such as '1-2' for opening.")
    opponent: Optional[TeamSlug] = Field(None, description="Only against this team. " + TEAM)
    date_from: Optional[Date] = Field(None, description=DATE)
    date_to: Optional[Date] = Field(None, description=DATE)


def innings_split(client: ApiClient, args: InningsSplitArgs) -> ToolResult:
    filters = {k: v for k, v in (
        ("innings", args.innings), ("result", args.result), ("position", args.position),
        ("opponent", args.opponent), ("from", args.date_from), ("to", args.date_to)) if v}
    d, meta = client.get("/v1/players/%s/innings-split" % args.player_id, kind=args.kind,
                         scope=args.scope, **filters)
    totals = d[args.kind]
    data: Dict[str, Any] = {"player_id": args.player_id, "name": d["player"]["name"],
                            "scope": args.scope, "filters": filters}
    if not totals["innings"]:
        return ToolResult(status="not_found", meta=meta, data=dict(
            data, reason="The player has no %s innings that pass these filters." % args.kind))
    data[args.kind] = tidy(totals)
    if args.kind == "bowling":
        data[args.kind]["by_position"] = [
            dict(g, share_pct=cut(g["share_pct"])) for g in totals["by_position"]]
        data["note"] = ("by_position is the dismissed batter's position; its wickets and shares "
                        "are already added up. " + TOP_ORDER_NOTE)
    return _warn_if_all(ToolResult(status="ok", data=data, meta=meta), args.scope)


# ── leaderboard ──
MINIMUM = ("Set only when the visitor names this minimum; otherwise leave out, and the site's "
           "default applies.")


class LeaderboardArgs(Args):
    kind: Literal["batting", "bowling", "fielding"]
    metric: Literal["runs", "wickets", "average", "strike_rate", "economy", "hundreds", "sixes",
                    "dots", "best", "stumpings"] = Field(
        description="batting: runs, average, strike_rate, hundreds, sixes, best (highest "
                    "individual score). bowling: wickets, economy, average, strike_rate, dots. "
                    "fielding: stumpings.")
    world_cup: bool = Field(
        False, description="True ranks World Cup matches only (qualifiers left out): the ODI or, "
                           "with scope T20I, the T20 World Cup; men's unless gender is female. "
                           "For one edition also give its year as date_from and date_to.")
    scope: Scope = Field("ODI", description=SCOPE)
    gender: Optional[Literal["male", "female"]] = Field(
        None, description="Leave out only if men and women should be ranked together.")
    date_from: Optional[Date] = Field(None, description=DATE)
    date_to: Optional[Date] = Field(None, description=DATE)
    phase: Optional[Literal["powerplay", "middle", "death"]] = Field(
        None, description="Needs one limited-overs scope. Not for hundreds, sixes or dots.")
    innings: Optional[Literal["first", "chase"]] = Field(
        None, description="Rank only the innings chasing (the second innings, or a Test's "
                          "fourth) or batting first (limited overs only). For bowling, chase "
                          "means bowling to the side chasing.")
    min_innings: Optional[int] = Field(None, ge=1, description=MINIMUM)
    min_balls: Optional[int] = Field(
        None, ge=1, description="Faced or bowled; 30 overs = 180. " + MINIMUM)
    min_wickets: Optional[int] = Field(None, ge=1, description="Bowling only. " + MINIMUM)
    sort: Optional[Literal["asc", "desc"]] = Field(
        None, description="Leave out to get the best first.")
    limit: int = Field(10, ge=1, le=20)


BOARD_KEYS = {
    "batting": ("matches", "innings", "runs", "balls_faced", "average", "strike_rate", "hundreds",
                "sixes", "best"),
    "bowling": ("matches", "innings", "wickets", "legal_balls", "average", "economy",
                "strike_rate", "dots"),
    "fielding": ("stumpings",)}

# The first edition each World Cup ranking counts.
FIRST_WORLD_CUP = {("ODI", "male"): 2003, ("T20I", "male"): 2007,
                   ("ODI", "female"): 2009, ("T20I", "female"): 2009}


def _world_cup_note(scope: str, gender: str) -> str:
    note = "World Cup matches only, from the %s World Cup on; qualifiers are not counted." % (
        FIRST_WORLD_CUP[scope, gender])
    if gender == "male":
        note += " Matches against Afghanistan are not counted; say so in the reply."
    return note


def leaderboard(client: ApiClient, args: LeaderboardArgs) -> ToolResult:
    gender = args.gender or ("male" if args.world_cup else None)
    rows, meta = client.get(
        "/v1/leaderboards/" + args.kind, metric=args.metric, scope=args.scope, gender=gender,
        tournament="world-cup" if args.world_cup else None,
        phase=args.phase, innings=args.innings, min_innings=args.min_innings,
        min_balls=args.min_balls, min_wickets=args.min_wickets, sort=args.sort, limit=args.limit,
        **{"from": args.date_from, "to": args.date_to})
    if not rows:
        return ToolResult(status="not_found", meta=meta, data={
            "reason": "Nobody meets these filters.", "qualification": meta["qualification"]})
    ranked: List[dict] = []
    for i, r in enumerate(rows):
        level = i and r[args.metric] == rows[i - 1][args.metric]
        ranked.append(dict(
            {"rank": ranked[-1]["rank"] if level else i + 1, "player_id": r["player_id"],
             "name": r["full_name"] or r["name"], "latest_team": r["team"]},
            **tidy(r, BOARD_KEYS[args.kind])))
    kept, short = fit(ranked, args.limit, 5500)
    data = {"kind": args.kind, "metric": args.metric, "scope": args.scope,
            "gender": gender or "any", "innings": args.innings or "all",
            "qualification": meta["qualification"], "players": kept}
    if args.world_cup:
        data["note"] = _world_cup_note(args.scope, gender)
    return _warn_if_all(ToolResult(status="ok", meta=meta, truncated=short, data=data),
                        args.scope)


# ── How a match ended ──
def margin(runs: Optional[int], wickets: Optional[int], innings: Optional[int]) -> str:
    def some(n: int, what: str) -> str:
        return "%d %s%s" % (n, what, "" if n == 1 else "s")
    if innings:
        return " by an innings and %s" % some(runs or 0, "run")
    if runs is not None:
        return " by " + some(runs, "run")
    return " by " + some(wickets, "wicket") if wickets is not None else ""


def tie_break(winner: Optional[str], decided_by: Optional[str]) -> str:
    """Never "won the super over": the 2019 World Cup final's was tied too, and settled on
    boundaries."""
    how = {"super_over": "super over", "bowl_out": "bowl-out"}.get(decided_by or "")
    return "Tied; %s won the tie-break (%s)" % (winner, how) if winner and how else "Tied"


def method(m: Optional[str]) -> str:
    return " (%s method)" % m if m and m != "Awarded" else ""


# ── team_record ──
class TeamRecordArgs(Args):
    team: TeamSlug = Field(description=TEAM)
    view: Literal["record", "head_to_head", "results"] = Field(
        "record", description="record: won and lost, by format or in one scope; for a total over "
                              "a period (since 2023, in 2024) use this with a scope and date_from. "
                              "head_to_head: the same against each opponent, over a period too "
                              "(date_from, date_to). results: only the "
                              "matches newest first with match ids (at most 10); to find one "
                              "particular match give date_from and date_to for its day, "
                              "otherwise you get only the latest few; never add them up to "
                              "count a period.")
    scope: Optional[Scope] = Field(None, description=SCOPE + " Leave out for every format.")
    opponent: Optional[TeamSlug] = Field(None, description="Only with view=head_to_head. " + TEAM)
    date_from: Optional[Date] = Field(
        None, description="view=record also needs a scope. "
                    "With view=results, set both dates to the match day to find that match. "
                    + DATE)
    date_to: Optional[Date] = Field(None, description="As date_from.")
    limit: Optional[int] = Field(None, ge=1, le=10,
                                 description="Only with view=results: how many; 5 if left out.")


def team_record(client: ApiClient, args: TeamRecordArgs) -> ToolResult:
    if args.opponent and args.view != "head_to_head":
        raise ToolError("unsupported", "opponent works only with view=head_to_head.")
    if args.limit and args.view != "results":
        raise ToolError("unsupported", "limit works only with view=results.")
    path = "/v1/teams/%s/" % args.team
    window = {"from": args.date_from, "to": args.date_to}
    if args.view == "record":
        rows, meta = client.get(path + "record", scope=args.scope, **window)
        rows = [tidy(r, ("format",) + RESULT_COUNTS) for r in rows]
        kept, short = fit(rows, 20)
    elif args.view == "head_to_head":
        rows, meta = client.get(path + "head-to-head", scope=args.scope, opponent=args.opponent,
                                **window)
        rows = [dict({"opponent": r["opponent"]["name"], "slug": r["opponent"]["slug"]},
                     **tidy(r, ("format",) + RESULT_COUNTS + ("last_played", "last_outcome")))
                for r in sorted(rows, key=lambda r: -r["matches"])]
        kept, short = fit(rows, 40, 5800)
    else:
        limit = args.limit or 5
        rows, meta = client.get(path + "results", scope=args.scope, limit=limit, **window)
        rows = [_result_row(r) for r in rows]
        kept, short = fit(rows, limit, 5800)
        short = short or "next" in meta
    if not rows:
        return ToolResult(status="not_found", meta=meta, data={
            "reason": "No matches for %r with these filters." % args.team})
    data = {"team": args.team, "view": args.view, "scope": args.scope or "every format",
            args.view: kept}
    if args.view == "head_to_head":             # say which period the counts are for
        data.update({k: v for k, v in (("date_from", args.date_from),
                                       ("date_to", args.date_to)) if v})
    if args.view == "results" and (args.date_from or args.date_to):
        data["note"] = ("These are only the latest matches in that period, not all of them. For "
                        "how many were won or lost over the period, call view=record with a "
                        "scope and the same date_from/date_to.")
    return ToolResult(status="ok", meta=meta, truncated=short, data=data)


def _result_row(r: dict) -> dict:
    outcome = r["outcome"]
    if outcome in ("won", "lost"):
        ending = outcome.capitalize()
        ending += " (awarded)" if r["decided_by"] == "award" else margin(
            r["margin_runs"], r["margin_wickets"], r["margin_innings"])
    elif outcome == "tied":
        ending = tie_break(r["winner"], r["decided_by"])
    else:
        ending = {"drawn": "Drawn"}.get(outcome, "No result")
    return tidy({
        "match_id": r["match_id"], "date": r["date"], "format": r["format"],
        "competition": r["competition"], "opponent": r["opponent"]["name"],
        "opponent_slug": r["opponent"]["slug"], "outcome": outcome,
        "result": ending + method(r["method"]), "venue": r["venue"],
        "scores": ["%s%s: %s" % (s["team"], " (super over)" if s["super_over"] else "", s["score"])
                   for s in r["scores"]]})


# ── world_cup_final ──
def _final_format(v: Any) -> Any:
    """'T20' is what visitors say."""
    if isinstance(v, str):
        v = v.strip().upper()
        return "T20I" if v == "T20" else v
    return v


class WorldCupFinalArgs(Args):
    format: Annotated[Literal["ODI", "T20I"], BeforeValidator(_final_format)] = Field(
        "ODI", description="ODI unless the question says T20.")
    gender: Literal["male", "female"] = Field(
        "male", description="male unless the question says women.")
    year: Optional[int] = Field(
        None, ge=1970, le=2100,
        description="The year the final was played. Leave out for the latest final.")


def world_cup_final(client: ApiClient, args: WorldCupFinalArgs) -> ToolResult:
    rows, meta = client.get("/v1/world-cups/finals", format=args.format, gender=args.gender)
    name = "%s %s World Cup" % ("Women's" if args.gender == "female" else "Men's",
                                "T20" if args.format == "T20I" else "ODI")
    years = [int(m["date"][:4]) for m in rows]
    found = [m for m in rows if args.year in (None, int(m["date"][:4]))]
    if not found:
        reason = "No %s final%s in the data." % (name, " for %d" % args.year if args.year else "")
        if args.gender == "female" and args.year == 2009:
            reason += " The 2009 tournament was played, but its final is not in the data."
        return ToolResult(status="not_found", meta=meta,
                          data={"reason": reason, "years_with_a_final": years})
    m = found[0]
    data = tidy({
        "tournament": name, "year": int(m["date"][:4]), "match_id": m["match_id"],
        "date": m["date"], "teams": [{"name": t["name"], "slug": t["slug"]} for t in m["teams"]],
        "result": _ending(m) + method(m["method"]), "winner": m["winner"], "venue": m["venue"],
        "city": m["city"],
        "scores": ["%s: %s" % (t["name"], ", ".join(t["innings"]))
                   for t in m["teams"] if t["innings"]]})
    data["years_with_a_final"] = years
    data["note"] = ("Say which year this final was. For the player of the match or who scored "
                    "what, call match_summary with this match_id.")
    return ToolResult(status="ok", meta=meta, data=data)


def _ending(m: dict) -> str:
    """How a match row ended, in words."""
    if m["result"] == "win":
        if m["decided_by"] == "award":
            return "%s were awarded the match" % m["winner"]
        return "%s won%s" % (m["winner"], " by " + m["margin"] if m["margin"] else "")
    if m["result"] == "tie":
        return tie_break(m["winner"], m["decided_by"])
    return {"draw": "Drawn"}.get(m["result"], "No result")


# ── match_summary ──
class MatchSummaryArgs(Args):
    match_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_]+$", max_length=20)] = Field(
        description="From world_cup_final, or from team_record with view=results and "
                    "date_from/date_to set to the match day. Never make one up.")


def match_summary(client: ApiClient, args: MatchSummaryArgs) -> ToolResult:
    m, meta = client.get("/v1/matches/" + args.match_id)
    ending = _ending(m)
    toss = m["toss"]
    data = tidy({
        "match_id": m["match_id"], "date": m["date"],
        "end_date": m["end_date"] if m["end_date"] != m["date"] else None,
        "teams": [{"name": t["name"], "slug": t["slug"]} for t in m["teams"]],
        "format": m["format"], "gender": m["gender"], "competition": m["competition"],
        "stage": m["stage"], "venue": m["venue"], "city": m["city"],
        "result": ending + method(m["method"]), "winner": m["winner"],
        "toss": "%s won it and chose to %s" % (toss["winner"]["name"], toss["decision"])
                if toss and toss["decision"] else None,
        "player_of_match": [_who(p) for p in m["player_of_match"]] or None})
    data["innings"] = [_innings(i) for i in m["innings"]]
    if m["super_overs"]:
        data["super_overs"] = [_innings(i) for i in m["super_overs"]]
    data["note"] = "Only the leading batters and bowlers of each innings are listed."
    return ToolResult(status="ok", data=data, meta=meta)


def _who(p: dict) -> dict:
    return {"player_id": p["player_id"], "name": p.get("full_name") or p["name"]}


def _innings(i: dict) -> dict:
    out = {"team": i["batting_team"]["name"], "score": i["score"]}
    if i["forfeited"]:
        out["forfeited"] = True
    if i["target"]:
        out["target"] = tidy(i["target"])
    out["top_batters"] = [dict(_who(p), runs=p["runs"], balls=p["balls_faced"],
                               not_out=p["not_out"]) for p in i["top_batters"]]
    out["top_bowlers"] = [dict(_who(p), figures="%d/%d" % (p["wickets"], p["runs_conceded"]),
                               overs=p["overs"]) for p in i["top_bowlers"]]
    return out


PLAYER_STATS = Tool(
    "player_stats",
    "One player's batting, bowling and fielding figures: career totals, or split by year, phase, "
    "opponent, venue or season. It has no date range and can't combine splits (such as death overs "
    "against Australia): say so rather than adding up or averaging rows yourself. For chasing or "
    "batting first, matches won or lost, batting position or a date range, use innings_split.",
    PlayerStatsArgs, player_stats)

INNINGS_SPLIT = Tool(
    "innings_split",
    "One player's batting or bowling over only the innings that pass every filter given: chasing "
    "or batting first, match won or lost, own batting position, opponent and dates. Filters "
    "combine, e.g. hundreds in successful chases is innings='chase' with result='won'. With "
    "kind='bowling' it also counts wickets by the dismissed batter's position (top order, middle, "
    "tail). It can't split by over or ball.",
    InningsSplitArgs, innings_split)

LEADERBOARD = Tool(
    "leaderboard",
    "Players ranked by one batting, bowling or fielding (stumpings) measure, for 'who has the "
    "most' and 'who is the best' questions, including in run chases or batting first (innings) "
    "and in World Cups only (world_cup). It ranks players, never team totals. "
    "Always give the qualification with the answer: it is the minimum a player "
    "needed to be listed. latest_team is the team of the player's latest match, not necessarily "
    "the one they played for in this list.",
    LeaderboardArgs, leaderboard)

WORLD_CUP_FINAL = Tool(
    "world_cup_final",
    "A World Cup final (the ICC ODI or T20 World Cup, men's or women's): date, both teams, "
    "winner, scores and match_id. No team is needed: use it for any question about a World Cup "
    "final that has been played. Not for the World Test Championship or league finals.",
    WorldCupFinalArgs, world_cup_final)

TEAM_RECORD = Tool(
    "team_record",
    "A team's wins and losses, its record against each opponent, or its recent results. Tied "
    "includes matches later settled by a super over. To find a past match (a final, a particular "
    "day), call view=results with date_from and date_to set to that day, then pass the match_id "
    "it returns to match_summary.",
    TeamRecordArgs, team_record)

MATCH_SUMMARY = Tool(
    "match_summary",
    "One match: result, toss, player of the match, and each innings' score and leading players. "
    "Needs a match_id. Quote result as given: a tie can still have a winner.",
    MatchSummaryArgs, match_summary)
