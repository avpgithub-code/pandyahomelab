"""The 2027 men's ODI World Cup predictor: chances, ratings, accuracy, fixtures. The API answers are
up to 30 KB, so each tool keeps what a visitor would ask about. Chances are given in percent."""
from typing import Any, Dict, List, Optional, Union

from pydantic import Field

from cricstat_tools.client import ApiClient
from cricstat_tools.registry import TEAM, Args, TeamSlug, Tool
from cricstat_tools.result import ToolError, ToolResult, fit

FORECAST = "/v1/forecasts/wc-2027"
TEAMS_SHOWN = 10
CHANGES_SHOWN = 5
HISTORY_SHOWN = 10
# With 50,000 simulations, two runs on the same results typically differ by up to about 0.25 points,
# so moves smaller than this are mostly noise.
MIN_CHANGE_PTS = 0.5


def pct(p: Optional[float]) -> Union[None, float, str]:
    """0.21377 → 21.4. A small chance is never shown as 0."""
    if p is None:
        return None
    return "<0.1" if 0 < p < 0.001 else round(100 * p, 1)


def men_only(team: Optional[str]) -> None:
    if team and team.endswith("-women"):
        raise ToolError("unsupported", "The predictor and its ratings cover men's ODI teams only.")


def team_id(row: Dict[str, Any]) -> str:
    """Afghanistan has no team page, so its slug is null and only team_uid names it."""
    return row["slug"] or row["team_uid"]


# ── forecast ──
class ForecastArgs(Args):
    team: Optional[TeamSlug] = Field(None, description=TEAM + " Leave out for the favorites.")


def forecast(client: ApiClient, args: ForecastArgs) -> ToolResult:
    men_only(args.team)
    d, meta = client.get(FORECAST + "/latest")
    run, notes = d["forecast"], d["disclosures"]
    data = {"tournament": d["tournament"]["name"], "starts": d["tournament"]["start"],
            "hosts": d["tournament"]["hosts"], "results_to": run["data_as_of"],
            "simulations": run["n_simulations"],
            "notes": [notes["not_advice"], notes["not_used"]]}
    if args.team is None:
        rows = [{"team": t["team"], "slug": team_id(t),
                 "win_cup_pct": pct(t["probabilities"].get("champion")),
                 "semi_final_pct": pct(t["probabilities"].get("semi")),
                 "rating": t["rating"]} for t in d["teams"]]
        data["teams"], cut = fit(rows, TEAMS_SHOWN, 3000)
        return ToolResult(status="ok", data=data, meta=meta, truncated=cut)

    rank, team = next(((i, t) for i, t in enumerate(d["teams"], 1) if team_id(t) == args.team),
                      (0, None))
    if team is None:
        return ToolResult(status="not_found", meta=meta, data={
            "reason": "%r is not in the 2027 World Cup forecast." % args.team})
    chances = team["probabilities"]
    skip = ("qualified", "super_series") if team["direct_qualifier"] else ()
    data.update(
        team=team["team"], slug=args.team, rating=team["rating"], group=team["group"],
        rank_by_chance=rank, already_qualified=team["direct_qualifier"],
        chances_pct={s["label"]: pct(chances[s["id"]]) for s in d["stages"]
                     if s["id"] in chances and s["id"] not in skip})
    if not team["direct_qualifier"]:
        data["notes"].append(notes["qualifier"])
    if team["slug"] is None:
        data["notes"].append(notes["afghanistan"])
    series = client.get(FORECAST + "/history", team=args.team).data["series"]
    changes = _changes(series)
    data["recent_changes"], cut = fit(changes[::-1], CHANGES_SHOWN, 1800)
    return ToolResult(status="ok", data=data, meta=meta, truncated=cut)


def _changes(series: List[dict]) -> List[dict]:
    """When the chance of winning the cup really moved, oldest first. `own_matches` is all the API
    knows about why; empty means other teams' results (or a new model version) did it."""
    out = []
    for before, after in zip(series, series[1:]):
        p, q = (s["probabilities"].get("champion") for s in (before, after))
        if p is None or q is None or abs(100 * (q - p)) < MIN_CHANGE_PTS:
            continue
        row = {"results_to": after["data_as_of"], "win_cup_pct": pct(q),
               "change_points": round(100 * (q - p), 1),
               "own_matches": ["%s: %s v %s, %s" % (
                   m["date"], m["team1"], m["team2"],
                   "%s won" % m["winner"] if m["winner"] else m["result"])
                   for m in after["moved_by"]][-3:]}
        if before["model_version"] != after["model_version"]:
            row["model_changed"] = True
        out.append(row)
    return out


# ── team_rating ──
class TeamRatingArgs(Args):
    team: Optional[TeamSlug] = Field(None, description=TEAM + " Leave out for the top teams.")
    history: bool = Field(False, description="Also give the rating after each recent match. "
                                             "Needs a team.")


def team_rating(client: ApiClient, args: TeamRatingArgs) -> ToolResult:
    men_only(args.team)
    if args.history and not args.team:
        raise ToolError("unsupported", "history needs a team.")
    rows, meta = client.get("/v1/ratings", scope="ODI", gender="male")
    ranked = [{"rank": r["rank"], "team": r["team"], "slug": team_id(r), "rating": r["rating"],
               "matches": r["matches"], "last_match": r["last_match"]} for r in rows]
    active = [r for r in ranked if r["rank"]]
    if not args.team:
        kept, cut = fit(active, TEAMS_SHOWN)
        return ToolResult(status="ok", data={"teams": kept}, meta=meta, truncated=cut)
    team = next((r for r in ranked if r["slug"] == args.team), None)
    if team is None:
        return ToolResult(status="not_found", meta=meta, data={
            "reason": "%r has no rating. Ratings cover men's ODI teams." % args.team})
    # The neighbors in the table say how big a lead or gap is.
    near = [r for r in active if team["rank"] and abs(r["rank"] - team["rank"]) == 1]
    data = {"team": team, "teams_ranked": len(active),
            "neighbors": [{k: r[k] for k in ("rank", "team", "rating")} for r in near]}
    cut = False
    if args.history:
        points = client.get("/v1/ratings/%s/history" % args.team, scope="ODI").data["points"]
        recent = [{"date": b["date"], "rating": b["rating"],
                   "change": round(b["rating"] - a["rating"], 1)}
                  for a, b in zip(points, points[1:])]
        data["recent_matches"], cut = fit(recent[::-1], HISTORY_SHOWN)
        if points:
            data["highest"] = {k: max(points, key=lambda p: p["rating"])[k]
                               for k in ("date", "rating")}
    return ToolResult(status="ok", data=data, meta=meta, truncated=cut)


# ── predictor_info ──
class PredictorInfoArgs(Args):
    pass


def predictor_info(client: ApiClient, args: PredictorInfoArgs) -> ToolResult:
    d, meta = client.get("/v1/models/predictor/backtest")
    tests = d["backtest"]
    test_a, test_b = tests.get("test_a", {}), tests.get("test_b", {}).get("pooled", {})

    def scores(test: dict) -> Optional[dict]:
        ours, simple = test.get("elo"), test.get("win_rate")
        if not ours or not simple:
            return None
        return {"matches": ours["n"], "picked_the_winner_pct": pct(ours["accuracy"]),
                "log_loss": ours["log_loss"],
                "simple_win_rate_model": {"picked_the_winner_pct": pct(simple["accuracy"]),
                                          "log_loss": simple["log_loss"]}}
    cups = []
    for key, cup in sorted(tests.get("test_c", {}).items()):
        row = {"world_cup": key[2:], "champion": cup["champion"],
               "champion_chance_before_pct": pct(cup.get("p_champion"))}
        if cup.get("teams"):
            top = max(cup["teams"], key=lambda t: t["p_champion"])
            row["model_favorite"] = {"team": top["team"], "chance_pct": pct(top["p_champion"])}
        cups.append(row)
    data = {
        "model": {"name": "cricstat Elo", "version": d["champion"]["model_version"],
                  "how": d["disclosures"]["model"]},
        "odis_since_%s" % (test_a.get("from") or "2019")[:4]: scores(test_a),
        "world_cup_matches_2019_and_2023": scores(test_b),
        "whole_tournaments": cups,
        "calibration": [{"model_said_pct": pct(b["predicted"]),
                         "actually_won_pct": pct(b["observed"]), "matches": b["n"]}
                        for b in d["reliability"]
                        if (b["test"], b["model"]) == ("test_a", "elo")],
        "how_to_read": "Log loss: lower is better; a coin flip scores 0.693. Two tournaments are "
                       "too few to prove anything on their own.",
        "other_models": [{"model": c["model"], "status": c["status"]} for c in d["comparison"]
                         if c["status"] == "planned"],
        "notes": [d["disclosures"][k] for k in ("not_advice", "not_used")]}
    return ToolResult(status="ok", data=data, meta=meta)


# ── fixtures ──
class FixturesArgs(Args):
    team: Optional[TeamSlug] = Field(None, description=TEAM + " Leave out for all teams.")
    opponent: Optional[TeamSlug] = Field(
        None, description="With team: only their match against this team. " + TEAM)
    limit: int = Field(5, ge=1, le=10, description="How many upcoming matches, soonest first.")


def _plays(f: dict, team: str) -> bool:
    for slot in ("slot1", "slot2"):
        if f[slot + "_slug"] == team or f[slot].lower().replace(" ", "-") + "-men" == team:
            return True
    return False


def fixtures(client: ApiClient, args: FixturesArgs) -> ToolResult:
    men_only(args.team)
    men_only(args.opponent)
    if args.opponent and not args.team:
        raise ToolError("unsupported", "opponent needs a team too: give both teams' slugs.")
    d, meta = client.get(FORECAST + "/fixtures")
    cup = client.get(FORECAST + "/latest").data["tournament"]
    upcoming = sorted((f for f in d["fixtures"] if not f.get("played")
                       and (not args.team or _plays(f, args.team))
                       and (not args.opponent or _plays(f, args.opponent))),
                      key=lambda f: (f["date"], f.get("time") or "", int(f["match_no"])))
    rows = []
    for f in upcoming:
        row = {"match_no": f["match_no"], "stage": f["stage"], "date": f["date"],
               "time": f.get("time"), "team1": f["slot1"], "team2": f["slot2"],
               "venue": f.get("venue")}
        c = f.get("chances")
        if c:
            row["chances_pct"] = {f["slot1"]: pct(c["team1"]), f["slot2"]: pct(c["team2"]),
                                  "tie": pct(c["tie"]), "no_result": pct(c["no_result"])}
        rows.append(row)
    kept, cut = fit(rows, args.limit, 4500)
    notes = ["2027 World Cup matches only. Dates and times are as listed in the published "
             "schedule."]
    if args.team and args.opponent and not rows:
        notes.append("%r and %r have no decided World Cup match against each other yet; later "
                     "rounds depend on results." % (args.team, args.opponent))
    elif args.team:
        notes.append("Only matches whose teams are already decided are listed; later rounds "
                     "depend on results." if rows else
                     "%r has no decided World Cup match ahead. It may still have to qualify, be "
                     "out of the tournament, or not be taking part." % args.team)
    if any("chances" not in f for f in upcoming[:len(kept)]):
        notes.append(meta["metrics"]["slot"])
    dates = {"first_match": cup["start"], "last_match": cup["end"]}
    return ToolResult(status="ok", data={"tournament": dates, "fixtures": kept, "notes": notes},
                      meta=meta,
                      truncated=cut)


FORECAST_TOOL = Tool(
    "forecast",
    "Chances in the 2027 men's ODI World Cup, from the site's own model. With a team: its chance "
    "of reaching each stage and recent changes of half a point or more in its chance of winning. "
    "In recent_changes, own_matches are that team's results since the previous forecast; if it is "
    "empty, do not guess a match: other teams' results or a model change moved it. Without a "
    "team: the favorites. For why a team's chance is high or low, also use team_rating; hosts "
    "get home advantage.",
    ForecastArgs, forecast)

TEAM_RATING = Tool(
    "team_rating",
    "Current strength rating (Elo) and rank of men's ODI teams; the forecast is built on it. With "
    "history, the rating after each recent match. Not the ICC rankings.",
    TeamRatingArgs, team_rating)

PREDICTOR_INFO = Tool(
    "predictor_info",
    "How the World Cup predictor works and how accurate it was on past matches and on the 2019 and "
    "2023 World Cups. Takes no arguments.",
    PredictorInfoArgs, predictor_info)

FIXTURES = Tool(
    "fixtures",
    "Upcoming 2027 men's ODI World Cup matches, with each side's chance of winning once the teams "
    "are known. For when the World Cup is played, give the tournament's first and last match "
    "dates, not one match's; the Qualifier before it is a separate event. "
    "For when two teams meet, give team and opponent. It knows no other matches: "
    "never use it to say when a team plays next outside the World Cup.",
    FixturesArgs, fixtures)
