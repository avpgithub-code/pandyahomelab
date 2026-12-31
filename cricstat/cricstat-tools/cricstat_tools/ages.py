"""Players' ages: one player's, and the oldest or youngest still playing (PHL-63)."""
from typing import Any, Dict, Optional

from pydantic import Field
from typing_extensions import Annotated, Literal

from cricstat_tools.client import ApiClient
from cricstat_tools.registry import TEAM, Args, TeamSlug, Tool
from cricstat_tools.result import ToolResult

STILL_PLAYING = ("'Still playing' here means an international match in the 12 months to %s: say "
                 "so in the answer.")
KNOWN_ONLY = ("Only %d of those %d players have a known birth date: say the answer covers known "
              "birth dates only.")
UNDER_18 = "Players under 18 have no birth details on this site, on purpose."


class PlayerAgeArgs(Args):
    player_id: Annotated[str, Field(pattern=r"^[0-9a-f]{8}$")] = Field(
        description="From resolve_player, e.g. 'ba607b88'.")


def player_age(client: ApiClient, args: PlayerAgeArgs) -> ToolResult:
    d, meta = client.get("/v1/players/" + args.player_id)
    bio = d["bio"]
    data: Dict[str, Any] = {"player_id": args.player_id, "name": d["full_name"] or d["name"],
                            "last_match": d["last_date"]}
    if bio["date_of_birth"]:
        data["born"] = bio["date_of_birth"]
    if bio["age"] is None:
        data["note"] = ("This player's age is not known here: say so, and never give one from "
                        "memory." + (" Only part of the birth date is known."
                                     if bio["date_of_birth"] else ""))
    else:
        data.update(age=bio["age"], age_on=meta.get("data_as_of"))
    return ToolResult(status="ok", data=data, meta=meta)


class AgeListArgs(Args):
    order: Literal["oldest", "youngest"] = "oldest"
    gender: Optional[Literal["male", "female"]] = Field(
        None, description="Only if the visitor made it clear; left out ranks men and women "
                          "together.")
    team: Optional[TeamSlug] = Field(None, description="Only this national team. " + TEAM)
    scope: Optional[Literal["TEST", "ODI", "T20I"]] = Field(
        None, description="Only if the question names a format.")
    limit: int = Field(5, ge=1, le=10)


def age_list(client: ApiClient, args: AgeListArgs) -> ToolResult:
    d, meta = client.get("/v1/ages", order=args.order, gender=args.gender, team=args.team,
                         scope=args.scope, limit=args.limit)
    notes = [STILL_PLAYING % meta.get("data_as_of"),
             KNOWN_ONLY % (d["with_birth_date"], d["active_players"])]
    if args.order == "youngest":
        notes.append(UNDER_18 + " So this is the youngest aged 18 or over: say that.")
    if not d["players"]:
        return ToolResult(status="not_found", meta=meta, data={
            "reason": "No player still playing with these filters has a known birth date."})
    players = [{"name": p["full_name"] or p["name"], "player_id": p["player_id"],
                "gender": p["gender"], "team": p["team"], "born": p["date_of_birth"],
                "age": p["age"], "last_match": p["last_match"]} for p in d["players"]]
    return ToolResult(status="ok", meta=meta, data={
        "order": d["order"], "players": players, "players_still_playing": d["active_players"],
        "with_known_birth_date": d["with_birth_date"], "note": " ".join(notes)})


PLAYER_AGE = Tool(
    "player_age",
    "One player's birth date and age. Use it for how old a player is or when he or she was born.",
    PlayerAgeArgs, player_age)

AGE_LIST = Tool(
    "age_list",
    "The oldest or youngest players still playing international cricket, by known birth date, "
    "overall or for one national team or format. It can't rank retired players, leagues or past "
    "years, or filter by an age.",
    AgeListArgs, age_list)
