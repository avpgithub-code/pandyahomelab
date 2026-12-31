import httpx
import pytest

from cricstat_tools import TOOLS, ApiClient, Registry, Tool, ToolResult
from cricstat_tools.registry import Args
from cricstat_tools.result import MAX_DATA_BYTES, ToolError, fit, size

OK = {"data": [1], "meta": {"build_id": 1}}


def replies(*answers):
    """A client that gives these answers in turn, and the list of requests it received."""
    left, seen = list(answers), []

    def reply(request):
        seen.append(request)
        a = left.pop(0)
        if isinstance(a, Exception):
            raise a
        return a
    http = httpx.Client(transport=httpx.MockTransport(reply), base_url="http://api")
    return ApiClient(http=http), seen


def problem(status, detail="why"):
    return httpx.Response(status, json={"title": "t", "status": status, "detail": detail})


def test_envelope_and_params():
    api, seen = replies(httpx.Response(200, json=OK))
    env = api.get("/v1/x", a="1", b=None)
    assert env.data == [1] and env.meta == {"build_id": 1}
    assert str(seen[0].url) == "http://api/v1/x?a=1"


@pytest.mark.parametrize("answer, status, reason", [
    (problem(400), "unsupported", "why"), (problem(422), "unsupported", "why"),
    (problem(404), "not_found", "why"), (problem(429), "unavailable", "Too many"),
    (problem(500), "unavailable", "500"),
    (httpx.Response(200, text="<html>"), "unavailable", "200"),
    (httpx.Response(200, json=[1]), "unavailable", "200"),
])
def test_problems_are_not_retried(answer, status, reason):
    api, seen = replies(answer)
    with pytest.raises(ToolError) as e:
        api.get("/v1/x")
    assert e.value.status == status and reason in e.value.reason and len(seen) == 1


@pytest.mark.parametrize("first", [problem(503), httpx.ReadTimeout("slow"),
                                   httpx.ConnectError("down")])
def test_unavailable_is_retried_once(first):
    api, seen = replies(first, httpx.Response(200, json=OK))
    assert api.get("/v1/x").data == [1] and len(seen) == 2
    api, seen = replies(first, problem(503, "still down"))
    with pytest.raises(ToolError) as e:
        api.get("/v1/x")
    assert e.value.status == "unavailable" and e.value.reason == "still down" and len(seen) == 2


def test_fit():
    assert fit([1, 2, 3], 5) == ([1, 2, 3], False)
    assert fit([1, 2, 3], 2) == ([1, 2], True)
    kept, cut = fit(["é" * 100] * 100, 100)
    assert cut and size(kept) <= MAX_DATA_BYTES < size(kept + ["é" * 100])


def test_schemas():
    schemas = {s["name"]: s for s in TOOLS.schemas()}
    assert set(schemas) == {"resolve_player", "resolve_team", "forecast", "team_rating",
                            "predictor_info", "fixtures", "player_stats", "leaderboard",
                            "innings_split",
                            "team_record", "match_summary", "world_cup_final", "player_age",
                            "age_list"}
    for s in schemas.values():
        assert s["description"] and s["input_schema"]["additionalProperties"] is False
    assert schemas["resolve_team"]["input_schema"]["required"] == ["name"]


def test_registry_guards():
    big = Tool("big", "d", Args, lambda c, a: ToolResult(status="ok", data="x" * 7000))
    with pytest.raises(RuntimeError):
        Registry([big]).call(None, "big", {})
    with pytest.raises(ValueError):
        Registry([big, big])
    assert TOOLS.call(None, "drop_table", {}).status == "unsupported"
