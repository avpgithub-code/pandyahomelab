"""Checks on a reply, in code. The loop already checks its form; these check where its figures came
from."""
import json
import re
from collections.abc import Iterable

from cricstat_agent.replies import Response

NO_DATA = "I couldn't look that up just now. Please ask again."
NUMBER = re.compile(r"\d+(?:\.\d+)?")


def data(result: str):
    """What a tool found, without the parts that only repeat the request. None if nothing."""
    reply = json.loads(result)
    found = reply if "status" not in reply else reply["data"] if reply["status"] == "ok" else None
    if not isinstance(found, dict):
        return found
    if found.get("rows") == []:
        return None
    return {k: v for k, v in found.items() if k not in ("query", "columns", "truncated")}


def found_by(steps: Iterable[dict]) -> list:
    """The data each successful tool call of a turn gave."""
    out = []
    for s in steps:
        if s.get("kind") == "tool" and not s["failed"]:
            got = data(s["result"])
            if got:
                out.append(got)
    return out


def from_memory(response: Response, found: list, system: str) -> bool:
    """Figures are stated, no tool has given any data in this conversation, and at least one of them
    isn't in the instructions either (the data's end date, the World Cup's year)."""
    return response.outcome == "answer" and not found and any(
        not re.search(r"(?<![\w.-])%s(?![\w-])" % re.escape(v), system) for v in response.values)


def unmatched(response: Response, found: list) -> list[str]:
    """Numbers stated that are in no tool result, allowing for rounding. Only a note: some answers
    are calculated. Names and dates are spelled too many ways to be compared here."""
    if response.outcome != "answer" or not found:
        return []
    there = [float(n) for n in NUMBER.findall(json.dumps(found).replace(",", ""))]
    out = []
    for v in response.values:
        t = v.strip().rstrip("%*").replace(",", "")
        if NUMBER.fullmatch(t):
            places = len(t.partition(".")[2])
            if not any(round(x, places) == float(t) for x in there):
                out.append(v)
    return out
