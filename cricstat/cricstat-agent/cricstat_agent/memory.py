"""What is kept of a conversation, and for how long. Plain data only: the questions, the replies the
visitor saw, who and what they were about ("Interpreted as") and whether any data was found. Tool
results and the model's own blocks are not kept."""
import json
import re
import sqlite3

from langgraph.checkpoint.memory import InMemorySaver

KEEP = 6                             # exchanges
DAYS = 30                            # from a conversation's first question
DAY = 86400
# The model gets earlier exchanges as a note, not as turns of its own: shown its own replies without
# the look-ups behind them, Haiku told visitors it had made the figures up.
EARLIER = ("Earlier in this conversation, for context. The replies were given to the visitor and "
           "their figures came from the data, so don't correct, re-check or mention them unless "
           "the visitor asks. Look up whatever the new question needs. A new message that is only "
           "a name asks the last question again, about that player or team: answer it, and don't "
           "ask what they want to know.")
PLAYER_TOOLS = ("player_stats", "innings_split")    # a player's figures, asked for by id
SCOPED = ("player_stats", "innings_split", "leaderboard", "team_record")
TEAM_TOOLS = ("team_record", "forecast", "team_rating", "fixtures")
PREDICTOR = ("forecast", "predictor_info")    # a reply from these is labelled an estimate
PERCENT = re.compile(r"\d\s*(?:%|per ?cent\b)")
# Scopes as a visitor reads them. League slugs are cricstat-tools' LEAGUE_SLUGS.
SCOPES = {"TEST": "Test", "ALL": "all matches", "LEAGUES": "all leagues", "ipl": "IPL",
          "wpl": "WPL", "bbl": "BBL", "wbbl": "WBBL", "psl": "PSL", "cpl": "CPL", "sa20": "SA20",
          "mlc": "MLC", "t20-blast": "T20 Blast", "the-hundred-men": "The Hundred (men)",
          "the-hundred-women": "The Hundred (women)"}
SIDES = {"male": "men", "female": "women"}


def saver(path=None):
    """Where conversations are saved. Without a path they last as long as the program."""
    if path is None:
        return InMemorySaver()
    from langgraph.checkpoint.sqlite import SqliteSaver
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.execute("PRAGMA secure_delete=ON")          # deleted rows are overwritten
    out = SqliteSaver(conn)
    out.setup()
    return out


def old(started: float, now: float) -> bool:
    return now - started > DAYS * DAY


def forget_old(saved, now: float) -> int:
    """Delete conversations begun more than DAYS ago. Gives back how many."""
    ages: dict[str, float] = {}
    for c in saved.list(None):
        thread = c.config["configurable"]["thread_id"]
        started = c.checkpoint["channel_values"].get("started", 0)     # 0: nothing was saved
        ages[thread] = max(ages.get(thread, 0), started)
    gone = [t for t, started in ages.items() if old(started, now)]
    for thread in gone:
        saved.delete_thread(thread)
    conn = getattr(saved, "conn", None)
    if gone and conn:                                   # or they stay in SQLite's side file
        with saved.lock:                                # another question may be saving
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return len(gone)


def interpreted(before: dict, steps: list[dict]) -> dict:
    """Who and what the conversation is about, from the arguments of this turn's tool calls. What
    this turn says nothing about stays as it was."""
    return {**before, **_named(before, steps)}


def this_turn(before: dict, steps: list[dict]) -> dict:
    """Only what this turn's tool calls were about: the label under a reply. `before` still says
    who a name or an id means."""
    return _named(before, steps)


def _named(before: dict, steps: list[dict]) -> dict:
    calls = [(s["name"], s["args"], json.loads(s["result"])) for s in steps
             if s.get("kind") == "tool" and not s["failed"]]
    names = {p["id"]: p["name"] for p in before.get("players", [])}
    teams_known = {t["slug"]: t["name"] for t in before.get("teams", [])}
    earlier = before.get("players", [])
    # Every player a tool named, the other choices too: "And Tom?" is often one of them.
    for name, _, reply in calls:
        if name not in PLAYER_TOOLS:
            names.update(_players_in(reply.get("data")))
    looked_up, found, used, teams, formats, sides = [], [], [], [], [], []
    for name, args, reply in calls:
        if reply.get("status") != "ok":
            continue
        got = reply.get("data") or {}
        if name == "resolve_player" and "player" in got:
            # "Mitchell." after Mitchell Marsh is still him, though the look-up offers another
            # Mitchell first. A team or gender given says someone in particular.
            same = [] if args.get("team") or args.get("gender") else [
                p["id"] for p in earlier if _fits(p["name"], args.get("name", ""))]
            looked_up += same or [got["player"]["player_id"]]
        if name == "resolve_team" and "team" in got:
            teams_known[got["team"]["slug"]] = got["team"]["name"]
            found.append(got["team"]["slug"])
        if name in PLAYER_TOOLS:
            used.append(args.get("player_id"))
            if got.get("name"):                      # the short form, such as TK Curran
                names.setdefault(args.get("player_id"), got["name"])
        if name in TEAM_TOOLS:
            teams += [args[k] for k in ("team", "opponent") if args.get(k)]
        if name in SCOPED:
            formats.append(args.get("scope") or (None if name == "team_record" else "ODI"))
        if name == "world_cup_final":
            formats.append(got.get("format") or args.get("format"))
        if name in ("leaderboard", "world_cup_final"):
            sides.append(SIDES.get(args.get("gender")))
    out = {}
    # A look-up counts only where no figures were asked for by id, as with free-form SQL: a
    # second name is often looked up just to tell namesakes apart.
    players = _once(used or looked_up)
    if players:
        out["players"] = [{"id": i, "name": names.get(i, i)} for i in players]
    slugs = _once(teams or ([] if players else found))
    if slugs:
        out["teams"] = [{"slug": t, "name": teams_known.get(t) or _from_slug(t)} for t in slugs]
    if _once(formats):
        out["formats"] = _once(formats)
    if _once(sides):
        out["sides"] = _once(sides)
    return out


def from_predictor(steps: list[dict], text: str) -> bool:
    """Whether the reply's figures are the World Cup predictor's. A fixtures look-up gives win
    chances along with dates and venues, so it counts only if the reply states a percentage."""
    for s in steps:
        if s.get("kind") != "tool" or s["failed"]:
            continue
        reply = json.loads(s["result"])
        if reply.get("status") != "ok":
            continue
        if s["name"] in PREDICTOR:
            return True
        if (s["name"] == "fixtures" and PERCENT.search(text)
                and any("chances_pct" in f for f in reply["data"].get("fixtures", []))):
            return True
    return False


def _fits(name: str, searched: str) -> bool:
    """Whether every word searched for starts a word of the name."""
    have = re.findall(r"\w+", name.lower())
    words = re.findall(r"\w+", searched.lower())
    return bool(words) and all(any(h.startswith(w) for h in have) for w in words)


def _players_in(value) -> dict:
    """Every id and name pair in a tool's data."""
    if isinstance(value, dict):
        if value.get("player_id") and value.get("name"):
            return {value["player_id"]: value["name"]}
        value = list(value.values())
    out = {}
    for x in value if isinstance(value, list) else []:
        out |= _players_in(x)
    return out


def _once(items: list) -> list:
    return list(dict.fromkeys(x for x in items if x))


def _from_slug(slug: str) -> str:
    name, _, side = slug.rpartition("-")
    return name.replace("-", " ").title() if side in ("men", "women") else slug


def _team(t: dict) -> str:
    side = t["slug"].rpartition("-")[2]
    return "%s (%s)" % (t["name"], side) if side in ("men", "women") else t["name"]


def _sides(about: dict) -> list[str]:
    """Men's or women's, where no player or team says it."""
    return [] if about.get("players") or about.get("teams") else about.get("sides", [])


def _formats(about: dict) -> list[str]:
    return [SCOPES.get(f, f) for f in about.get("formats", [])]


def shown(about: dict) -> str:
    """The "Interpreted as" line a visitor reads."""
    return " · ".join([p["name"] for p in about.get("players", [])]
                      + [_team(t) for t in about.get("teams", [])]
                      + _sides(about) + _formats(about))


def for_model(about: dict, exchanges: list[dict]) -> str:
    """The note that goes before a follow-up question. Each question and reply is one line, so that
    neither can pose as another."""
    if not exchanges:
        return ""
    lines = [EARLIER]
    for e in exchanges:
        lines += ["Q: " + " ".join(e["question"].split()), "A: " + " ".join(e["text"].split())]
    parts = ["player %s (player_id %s)" % (p["name"], p["id"]) for p in about.get("players", [])]
    parts += ["team %s (%s)" % (_team(t), t["slug"]) for t in about.get("teams", [])]
    parts += ["side %s" % x for x in _sides(about)]
    parts += ["scope %s" % f for f in about.get("formats", [])]      # as the tools take it
    if parts:
        lines.append("This was about: %s. The new question decides: if it names another player, "
                     "team or format, use that." % "; ".join(parts))
    return "[%s]" % "\n".join(lines)
