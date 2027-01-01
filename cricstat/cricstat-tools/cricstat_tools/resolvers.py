"""Names → ids. The only tools that accept a name (F5 §6.1)."""
import re
from typing import List, Optional

from pydantic import Field
from typing_extensions import Annotated, Literal

from cricstat_tools.client import ApiClient
from cricstat_tools.legends import DATA_STARTS, gone, is_short_name, legend_for, legend_near
from cricstat_tools.namesakes import NAMESAKES, Namesakes, searched_as
from cricstat_tools.registry import Args, Tool
from cricstat_tools.result import ToolError, ToolResult, fit

# % and _ are wildcards in the API's search, so they never reach it.
Name = Annotated[str, Field(min_length=2, max_length=60, pattern=r"^[^%_]+$")]
Gender = Literal["male", "female"]

SEARCH_LIMIT = 50        # the API's maximum: filter here, then show a few
MAX_CANDIDATES = 8

# One name, several players: take the most-played when he has played at least CLEAR_MATCHES and
# is not within CLOSE_RATIO of the next (so a near tie still asks), and name the runner-up so the
# answer can say "Did you mean ...?". From real names (2026-12): Kohli 842 v 41 and Curran 509 v
# 426 → the first; Rao 20 v 2 → ask.
CLEAR_MATCHES, CLOSE_RATIO = 100, 1.1

# PHL-62: the search marks a name it found only by correcting the spelling. That is a guess, so it
# is answered only for a player with CLEAR_MATCHES who also has this many times the next one's.
CLOSE, GUESS_RATIO = "close spelling", 4


class ResolvePlayerArgs(Args):
    name: Name = Field(description="The player's name as the visitor wrote it, e.g. 'Kohli'.")
    gender: Optional[Gender] = Field(None, description="Only if the visitor made it clear.")
    team: Optional[str] = Field(
        None, min_length=2, max_length=60,
        description="The player's national team, e.g. 'India', only if the visitor gave it.")


class ResolveTeamArgs(Args):
    name: Name = Field(description="The team's full name, e.g. 'India' or 'Mumbai Indians'.")
    gender: Optional[Gender] = Field(None, description="Only if the visitor made it clear.")


def _candidates(rows: List[dict], meta: dict, status: str = "ambiguous",
                reason: Optional[str] = None) -> ToolResult:
    kept, cut = fit(rows, MAX_CANDIDATES)
    data = {"candidates": kept}
    if reason:
        data["reason"] = reason
    return ToolResult(status=status, data=data, meta=meta, truncated=cut)


def _found(key: str, rows: List[dict], chosen: dict, meta: dict,
           note: Optional[str] = None) -> ToolResult:
    """The answer, plus who else the name could have meant, so the choice can be shown."""
    rest = [r for r in rows if r is not chosen]
    if key == "player":
        # Players from the other side are left out when someone from the same side fits: the model
        # named whoever it was handed ("Sharma" → Rohit, then Deepti; PHL-74). Teams keep both.
        rest = [r for r in rest if r["gender"] == chosen["gender"]] or rest
    others, cut = fit(rest, 3)
    data = {key: chosen, "alternatives": others}
    if note and others:
        data["note"] = note
    return ToolResult(status="ok", data=data, meta=meta, truncated=cut)


CHOSEN = ("Several players fit this name and the most-played was chosen. Answer for him or her. "
          "The reply gets a 'Did you mean <the next one>?' line added, so don't ask it yourself.")


# The search matches every name the data holds for a player, but only one is shown. Without this a
# model can get the right player and think it is someone else (PHL-40: 'Chamari Atapattu' came
# back as 'AC Jayangani').
OTHER_NAME = ("%r matches a name the data holds for this player, who is listed as %r. It is the "
              "same person: answer for them, using the name the visitor used.")


SURNAME_MEANS = ("The surname alone was read as %s: answer for that player. The reply gets a "
                 "'Did you mean %s?' line added, so don't ask it yourself.")
PARTIAL = ("The record of %s here is partial: the data starts in %s and holds %d matches. Say so "
           "in the answer.")


NOT_COVERED = ("%s plays for %s. %s Say so in the answer, and give what is there, such as "
               "league figures.")


MISSPELLED = ("No player's name is spelled %r; the closest is %s, so the visitor most likely "
              "mistyped it. Answer for that player, and begin the reply by saying you took the "
              "name as %s.")
WHICH = ("No player's name is spelled %r. These are the closest: ask which one the visitor meant, "
         "and give no figures yet.")


def _words(name: str) -> List[str]:
    return re.findall(r"[^\W_]+", name.lower())


def _shows(shown: str, searched: str) -> bool:
    """Whether every word searched for starts a word of the name shown."""
    have = _words(shown)
    return all(any(h.startswith(w) for h in have) for w in _words(searched))


def _resolve_player(client: ApiClient, args: ResolvePlayerArgs) -> ToolResult:
    found, meta = client.get("/v1/search", q=args.name, type="player", gender=args.gender,
                             limit=SEARCH_LIMIT)
    # The closest kind of match wins: exact, then a name or surname starting with it, then the rest.
    tier = {"exact": 0, "starts with": 1, "word starts with": 1}
    ranked = [(tier.get(p["match"], 2),
               {"player_id": p["player_id"], "name": p["full_name"] or p["name"],
                "gender": p["gender"], "team": p["main_team"], "matches": p["matches"],
                "years": p["years"],
                **({"coverage_note": p["coverage_note"]} if p.get("coverage_note") else {})})
              for p in found["players"]]
    if not ranked:
        return ToolResult(status="not_found", meta=meta, data={
            "reason": "No player matches %r. Check the spelling or try the surname." % args.name})
    if args.team:
        in_team = [(t, p) for t, p in ranked
                   if (p["team"] or "").lower() == args.team.lower()]
        if not in_team:
            return _candidates([p for _, p in ranked], meta, "not_found",
                               "Nobody matching %r has %r as their main team in this data. "
                               "Players with that name are listed." % (args.name, args.team))
        ranked = in_team
    # The search corrects the spelling only when nothing else matched, so all are guesses or none.
    guessed = found["players"][0]["match"] == CLOSE
    best = min(t for t, _ in ranked)
    rows = [p for _, p in ranked]
    pool = sorted((p for t, p in ranked if t == best), key=lambda p: -p["matches"])
    clear = len(pool) == 1 or (pool[0]["matches"] >= CLEAR_MATCHES
                               and pool[0]["matches"] >= CLOSE_RATIO * pool[1]["matches"])
    if guessed:
        top = pool[0]
        if top["matches"] >= CLEAR_MATCHES and (
                len(pool) == 1 or top["matches"] >= GUESS_RATIO * pool[1]["matches"]):
            return _add_note(_found("player", rows, top, meta),
                             MISSPELLED % (args.name, top["name"], top["name"]))
        return _candidates(pool, meta, reason=WHICH % args.name)
    # A match in the middle of a word ("oot" → Root) is a guess, so it is always confirmed.
    if clear and best < 2:
        return _found("player", rows, pool[0], meta, CHOSEN)
    return _candidates(pool, meta)


def _offer_namesake(client: ApiClient, r: ToolResult, n: Namesakes) -> None:
    """Put the namesake first among the alternatives, so 'Did you mean ...?' offers that one."""
    other = _resolve_player(client, ResolvePlayerArgs(name=n.other))
    if other.status != "ok":
        return
    player = dict(other.data["player"], name=n.other_shown)
    rest = [a for a in r.data["alternatives"] if a["player_id"] != player["player_id"]]
    r.data["alternatives"] = [player] + rest[:2]
    r.data["note"] = SURNAME_MEANS % (n.meant, n.other_shown)


OFFER_SHARE = 0.25     # a runner-up with under a quarter of the matches isn't offered


def did_you_mean(data) -> Optional[str]:
    """'Did you mean X?' for a resolve_player result that chose one player, or None."""
    if not isinstance(data, dict) or not data.get("player") or not data.get("alternatives"):
        return None
    chosen = data["player"]
    close = [a for a in data["alternatives"] if a["matches"] >= OFFER_SHARE * chosen["matches"]]
    if not close:
        return None
    # Someone from the same side first ("Sharma" → Rohit offers Ishant, not Deepti). A listed
    # namesake (PHL-41) was put first on purpose and stays there.
    listed = "The surname alone was read as" in str(data.get("note", ""))
    same = [a for a in close if a.get("gender") == chosen.get("gender")]
    a = close[0] if listed or not same else same[0]
    return "Did you mean %s%s?" % (a["name"], " (%s)" % a["team"] if a.get("team") else "")


def _add_note(r: ToolResult, note: str) -> ToolResult:
    if isinstance(r.data, dict):
        r.data["note"] = (r.data["note"] + " " if r.data.get("note") else "") + note
    return r


def _guessed(r: ToolResult) -> bool:
    """Whether the player was found only by correcting the spelling, or nobody was found."""
    if r.status == "not_found":
        return True
    data = r.data if isinstance(r.data, dict) else {}
    said = "%s %s" % (data.get("note", ""), data.get("reason", ""))
    return "No player's name is spelled" in said


def resolve_player(client: ApiClient, args: ResolvePlayerArgs) -> ToolResult:
    searched, namesakes = searched_as(args.name, args.gender, args.team)
    r = _resolve_player(client, args.model_copy(update={"name": searched}))
    if namesakes and r.status == "ok":
        _offer_namesake(client, r, namesakes)
    # A misspelled old player ("Gavasker") must not be handed a namesake either.
    legend = legend_for(args.name) or (_guessed(r) and legend_near(args.name)) or None
    if legend and is_short_name(args.name):
        # A surname alone means the old player, so a namesake is never handed over in his place.
        r.status, r.truncated = "not_found", False
        r.data = {"reason": gone(*legend) + " If the visitor meant a current player with this "
                                            "name, ask for the full name."}
    elif r.status == "not_found" and legend:
        r.data = {"reason": gone(*legend)}
    elif legend:
        _add_note(r, "Not to be confused with: " + gone(*legend))
    player = r.data["player"] if r.status == "ok" else {}
    if player.get("coverage_note"):
        _add_note(r, NOT_COVERED % (player["name"], player["team"], player["coverage_note"]))
    # Otherwise 'ok' is only ever an exact or start-of-word match, and the search matched a name
    # the data holds, even when another one is shown.
    if r.status == "ok" and not _guessed(r) and not _shows(r.data["player"]["name"], args.name):
        _add_note(r, OTHER_NAME % (args.name, r.data["player"]["name"]))
    if r.status == "ok" and any(r.data["player"]["name"] == n.meant for n in NAMESAKES):
        _add_note(r, PARTIAL % (r.data["player"]["name"], DATA_STARTS, r.data["player"]["matches"]))
    elif r.status == "ok" and r.data["player"]["matches"] < CLEAR_MATCHES:
        _add_note(r, "Only %d matches in the data, which starts in %s. If the visitor meant a "
                     "famous older player, say that player is not in the data and who you "
                     "found instead." % (r.data["player"]["matches"], DATA_STARTS))
    return r


def _rated_only(client: ApiClient, args: ResolveTeamArgs) -> Optional[ToolResult]:
    """Afghanistan men are in the predictor but not in the match data, so search can't find them."""
    if args.gender == "female":
        return None
    try:
        rows, meta = client.get("/v1/ratings", scope="ODI", gender="male")
    except ToolError:
        return None
    for r in rows:
        if r["slug"] is None and r["team"].lower() == args.name.lower():
            return ToolResult(status="ok", meta=meta, data={
                "team": {"slug": r["team_uid"], "name": r["team"], "gender": "male",
                         "team_type": "international", "matches": 0},
                "alternatives": [],
                "note": "Only forecast, team_rating and fixtures know this team; its matches and "
                        "players are not in the statistics."})
    return None


MENS_ONLY = ("The 2027 World Cup is the men's ODI World Cup, and forecast, team_rating and "
             "fixtures cover men's teams only: for those, use the men's team without asking.")


MENS_DEFAULT = ("This name has a men's and a women's team and the visitor didn't say which, so "
                "the men's team was chosen. Answer for it and say so in one line, such as "
                "\"I took this as the men's team; ask if you meant the women's.\" If the visitor "
                "or the conversation is about the women's side, call resolve_team again with "
                "gender female.")


def resolve_team(client: ApiClient, args: ResolveTeamArgs) -> ToolResult:
    found, meta = client.get("/v1/search", q=args.name, type="team", gender=args.gender,
                             limit=SEARCH_LIMIT)
    rows = [{k: t[k] for k in ("slug", "name", "gender", "team_type", "matches")}
            for t in found["teams"]]
    if not rows:
        return _rated_only(client, args) or ToolResult(status="not_found", meta=meta, data={
            "reason": "No team matches %r. Use the full name, not a short form (for example "
                      "'United States of America', not 'USA')." % args.name})
    q = args.name.lower()
    exact = [t for t in rows if t["name"].lower() == q]
    if not exact:
        return _found("team", rows, rows[0], meta) if len(rows) == 1 else _candidates(rows, meta)
    # "Mumbai" is a state side, but Mumbai Indians play far more matches: worth asking.
    bigger = [t for t in rows if t not in exact and t["name"].lower().startswith(q)
              and t["matches"] > max(e["matches"] for e in exact)]
    if len(exact) == 1 and not bigger:
        return _found("team", rows, exact[0], meta)
    # A men's and a women's side with the same name, and no gender asked for: take the men's side
    # and say so (owner rule, 2026-12-19). The women's side stays in 'alternatives'.
    mens = [t for t in exact if t["gender"] == "male"]
    if (len(exact) == 2 and len(mens) == 1 and not bigger and not args.gender
            and {t["gender"] for t in exact} == {"male", "female"}
            and exact[0]["team_type"] == exact[1]["team_type"]):
        return _found("team", exact + [t for t in rows if t not in exact], mens[0], meta,
                      note=MENS_DEFAULT)
    both = {t["gender"] for t in exact if t["team_type"] == "international"} == {"male", "female"}
    return _candidates(exact + bigger, meta, reason=MENS_ONLY if both else None)


RESOLVE_PLAYER = Tool(
    "resolve_player",
    "Find a cricketer's player_id from a name. Call this before any tool that needs a player_id. "
    "If the status is 'ok', use that player: it is the most-played, and the other names that fit "
    "are in 'alternatives'. If the status is 'ambiguous', ask which candidate they mean.",
    ResolvePlayerArgs, resolve_player)

RESOLVE_TEAM = Tool(
    "resolve_team",
    "Find a team's slug from its name. Call this before any tool that needs a team. Most "
    "countries and some clubs have a men's and a women's team: with no gender given, the men's "
    "team is chosen (see the note) unless the visitor or the conversation is about women, "
    "then pass gender 'female'. If the status is 'ambiguous', ask which candidate they mean.",
    ResolveTeamArgs, resolve_team)
