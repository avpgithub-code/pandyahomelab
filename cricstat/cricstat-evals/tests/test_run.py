"""The runner: settings, spending cap, tool loop, resuming. No network and no real model."""
import json
import sqlite3

import httpx
import pytest
from cricstat_agent import providers
from cricstat_agent.loop import REMINDER, RESEND, STEPS, SUBMIT, Conversation, Toolset
from cricstat_agent.providers import ModelError, Prices, Reply, Settings, SettingsError, Usage
from cricstat_agent.providers import ToolCall as C
from cricstat_agent.spending import CapReached, Ledger, append, most, whole_lines

from cricstat_evals import runs, sources, toolsets
from cricstat_evals.__main__ import main
from cricstat_evals.cases import Case
from cricstat_evals.fake import Fake
from cricstat_evals.marking import Attempt, Mark, Response

PRICES = Prices(input=2, output=10, cache_read=0.1, cache_write=2.5)
PAID = Settings(provider="fake", model="fake", base_url="", prices=PRICES)
FREE = Settings(provider="fake", model="fake", base_url="")
ANSWER = {"outcome": "answer", "values": ["7"], "text": "It is 7."}


# ── settings ──
def env(**more):
    return {"LLM_PROVIDER": "anthropic", "LLM_MODEL": "claude-haiku-5-5", "LLM_PRICE_INPUT": "0.1",
            "LLM_PRICE_OUTPUT": "0.5", **more}


@pytest.mark.parametrize("change, problem", [
    ({"LLM_PROVIDER": "other"}, "LLM_PROVIDER"),
    ({"LLM_MODEL": ""}, "LLM_MODEL"),
    ({"LLM_PRICE_INPUT": ""}, "paid model needs"),
    ({"LLM_PRICE_INPUT": "0"}, "above 0"),
    ({"LLM_PRICE_INPUT": "nan"}, "above 0"),
    ({"LLM_BASE_URL": "http://api.anthropic.com"}, "https"),
    ({"LLM_PROVIDER": "huggingface", "LLM_MODEL": "openai/gpt-oss-120b"}, "one fixed provider"),
    ({"LLM_PROVIDER": "huggingface", "LLM_MODEL": "a/b:cheapest"}, "one fixed provider"),
    ({"LLM_PROVIDER": "lmstudio", "LLM_BASE_URL": "https://example.com/v1"}, "home network"),
    ({"LLM_OPTIONS": '{"max_tokens": 100000}'}, "takes only"),
    ({"LLM_OPTIONS": '{"speed": "fast"}'}, "takes only"),
])
def test_bad_settings_are_refused(change, problem):
    with pytest.raises(SettingsError, match=problem):
        providers.settings(env(**change))


def test_paid_and_free_settings():
    s = providers.settings(env(LLM_PRICE_CACHE_READ="0.01"))
    assert s.paid and s.prices.cache_read == 0.01 and s.prices.cache_write == 0.125
    assert not providers.settings({"LLM_PROVIDER": "lmstudio", "LLM_MODEL": "x",
                                   "LLM_BASE_URL": "http://10.0.0.5:1234/v1"}).paid


def test_a_key_is_needed_and_never_saved():
    s = providers.settings(env(ANTHROPIC_API_KEY="secret"))
    assert "secret" not in s.model_dump_json()
    with pytest.raises(SettingsError, match="ANTHROPIC_API_KEY is not set"):
        providers.connect(s, {})


# ── spending ──
def test_the_cap_counts_every_run_in_the_folder(tmp_path):
    a = Ledger(tmp_path / "s.jsonl", 1.0, "a")
    a.settle(a.reserve(0.9), Usage(output=50_000), PRICES)         # really 0.50
    b = Ledger(tmp_path / "s.jsonl", 1.0, "b")
    assert b.total() == pytest.approx(0.5)
    b.reserve(0.4)                                                  # never settled: it stands
    with pytest.raises(CapReached, match=r"spent \$0.90 of \$1.00"):
        a.reserve(0.2)


def test_unknown_use_costs_the_most_it_could(tmp_path):
    ledger = Ledger(tmp_path / "s.jsonl", 1.0)
    assert ledger.settle(ledger.reserve(0.3), None, PRICES) is None
    assert ledger.total() == 0.3


def test_the_most_a_request_can_cost_covers_every_token():
    request = {"max_tokens": 1000, "text": "é" * 5000}
    assert most(request, PRICES) > (10_000 * 2.5 + 1000 * 10) / 1e6
    assert most(request, None) == 0


def test_a_line_cut_short_by_a_crash_is_dropped(tmp_path):
    f = tmp_path / "x.jsonl"
    append(f, {"a": 1})
    with f.open("a") as out:
        out.write('{"a": ')
    assert whole_lines(f) == [{"a": 1}]
    append(f, {"a": 2})
    assert whole_lines(f) == [{"a": 1}, {"a": 2}]


# ── the loop ──
class Script:
    """Gives back prepared replies; an exception is raised."""

    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def request(self, system, tools, items):
        return {"items": list(items), "max_tokens": 10}

    def send(self, request, seconds):
        self.seen.append(request["items"])
        r = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(r, Exception):
            raise r
        return r


def says(*calls, text="", stop="end"):
    return Reply("raw", text, list(calls), stop, Usage(input=100, output=10))


def submit(args=ANSWER):
    return C("s", SUBMIT, args)


def talk(tmp_path, *replies, settings=FREE, call=lambda n, a: ("42", False), clock=lambda: 0.0):
    script, naps = Script(*replies), []
    c = Conversation(script, settings, Toolset("", [], call), Ledger(tmp_path / "s.jsonl", 1.0),
                     clock=clock, sleep=naps.append)
    return c, script, naps


def test_tool_results_go_back_and_the_answer_comes_out(tmp_path):
    c, script, _ = talk(tmp_path, says(C("1", "a", {}), C("2", "b", {"x": 1})), says(submit()))
    t = c.ask("How many?")
    assert t.attempt.status == "ok" and t.attempt.response.values == ["7"]
    assert [(r.id, r.content) for r in script.seen[1][-1][1]] == [("1", "42"), ("2", "42")]
    assert t.usage.input == 200 and not t.reminded
    c.ask("And now?")                       # the next turn sees everything before it
    assert script.seen[2][:2] == script.seen[1][:2] and script.seen[2][-1] == ("user", "And now?")
    assert script.seen[2][-2][0] == "tools"                         # the submission got a result


@pytest.mark.parametrize("first", [
    says(text="It is 7."), says(submit({"outcome": "maybe", "values": [], "text": "x"})),
    says(submit(None))])
def test_one_reminder_then_it_counts_as_unreadable(tmp_path, first):
    c, script, _ = talk(tmp_path, first, says(submit()))
    t = c.ask("How many?")
    assert t.attempt.status == "ok" and t.reminded
    assert REMINDER in str(script.seen[1][-1])
    assert talk(tmp_path, first)[0].ask("How many?").attempt.status == "unreadable"


def test_the_reminder_quotes_a_plain_text_reply_back(tmp_path):
    c, script, _ = talk(tmp_path, says(text="It is 7."), says(submit()))
    c.ask("How many?")
    assert script.seen[1][-1] == ("user", REMINDER + RESEND % "It is 7.")
    c, script, _ = talk(tmp_path, says(), says(submit()))          # nothing said, nothing to quote
    c.ask("How many?")
    assert script.seen[1][-1] == ("user", REMINDER)


def test_a_whole_valid_answer_written_as_text_counts_and_is_flagged(tmp_path):
    body = json.dumps(ANSWER)
    for text in (body, "```json\n%s\n```" % body):
        t = talk(tmp_path, says(text=text))[0].ask("How many?")
        assert t.attempt.status == "ok" and t.attempt.as_text and not t.reminded
        assert t.attempt.response.values == ["7"]
    for text in ("It is 7. " + body, '{"outcome": "maybe", "values": [], "text": "x"}', "{}"):
        t = talk(tmp_path, says(text=text), says(submit()))[0].ask("How many?")
        assert t.reminded and not t.attempt.as_text      # a sentence or bad form: reminded


def test_output_the_server_cannot_read_is_the_models_fault(tmp_path):
    garbled = ModelError("HTTP 400", garbled=True)
    c, script, _ = talk(tmp_path, garbled, says(submit()))
    t = c.ask("How many?")
    assert t.attempt.status == "ok" and t.reminded and script.seen[1][-1] == ("user", REMINDER)
    assert talk(tmp_path, garbled)[0].ask("How many?").attempt.status == "unreadable"


def test_broken_arguments_are_reported_to_the_model(tmp_path):
    c, script, _ = talk(tmp_path, says(C("1", "a", None)), says(submit()))
    assert c.ask("How many?").attempt.status == "ok"
    assert script.seen[1][-1][1][0].error


def test_endings_that_are_not_answers(tmp_path):
    def status(*replies, **k):
        return talk(tmp_path, *replies, **k)[0].ask("How many?").attempt.status
    assert status(says(stop="length")) == "truncated"
    assert status(says(submit(), stop="length")) == "truncated"     # may have been cut
    assert status(says(stop="declined")) == "unreadable"
    assert status(ModelError("x", timeout=True, billed=True)) == "timeout"
    assert status(ModelError("x", too_long=True)) == "truncated"
    assert status(ModelError("x")) == "error"
    assert status(says(C("1", "a", {})), call=lambda n, a: 1 / 0) == "error"


def test_a_model_that_never_answers_is_stopped(tmp_path):
    c, script, _ = talk(tmp_path, says(C("1", "a", {})))
    assert c.ask("How many?").attempt.status == "unreadable" and len(script.seen) == STEPS


def test_the_time_limit_is_for_the_whole_turn(tmp_path):
    ticks = iter(range(0, 10_000, 100))
    c, script, _ = talk(tmp_path, says(C("1", "a", {})), clock=lambda: next(ticks))
    assert c.ask("How many?").attempt.status == "timeout" and len(script.seen) < 3


def test_a_busy_provider_is_tried_again_and_costs_nothing(tmp_path):
    busy = ModelError("HTTP 529", retry=True, wait=7)
    c, _, naps = talk(tmp_path, busy, busy, says(submit()), settings=PAID)
    t = c.ask("How many?")
    assert t.attempt.status == "ok" and naps == [7, 7]
    assert t.usd == c.ledger.total() == pytest.approx((100 * 2 + 10 * 10) / 1e6)


def test_a_lost_request_is_counted_in_full(tmp_path):
    c, _, _ = talk(tmp_path, ModelError("lost", retry=True, billed=True), says(submit()),
                   settings=PAID)
    t = c.ask("How many?")
    assert t.usd == pytest.approx(c.ledger.total()) and t.usd > 0.004


def test_a_conversation_that_gets_too_long_is_not_sent(tmp_path):
    c, script, _ = talk(tmp_path, says(submit()), settings=PAID)
    assert c.ask("x" * 200_001).attempt.status == "truncated" and not script.seen


# ── whole runs, on the fixture data ──
def case(i, *asks, **expect):
    return Case(id=i, topic="other", difficulty="easy",
                turns=[{"ask": a, "expect": expect or {"facts": [
                    {"label": "matches", "kind": "number", "sql": "SELECT COUNT(*) FROM matches",
                     "tool": {"name": "predictor_info"}}]}} for a in asks])


CASES = [case("a", "How many matches?"), case("b", "How many games?", "Are you sure?"),
         case("c", "Will it rain?", outcome="refusal"), case("d", "How many in all?")]


def go(snap, tmp_path, name="r", settings=FREE, **k):
    return runs.run(CASES, snap, tmp_path, name, settings, say=lambda _: None, **k)


def results(tmp_path, name="r"):
    return whole_lines(tmp_path / name / "results.jsonl")


@pytest.mark.parametrize("mode", runs.MODES)
def test_a_full_run(snap, tmp_path, mode):
    assert go(snap, tmp_path, mode=mode) == "finished"
    saved = results(tmp_path)
    assert [(r["case"], r["verdict"], len(r["turns"])) for r in saved] == [
        ("a", "correct", 1), ("b", "correct", 2), ("c", "correct", 1), ("d", "correct", 1)]
    text = runs.report(CASES, snap, tmp_path / "r")
    assert "4 of 4 questions asked" in text
    if mode == "tools":
        assert saved[0]["turns"][0]["tools"] == ["predictor_info"]
        assert "4 of   4 right" in text and "not counted as right: none" in text
    else:                                   # the fake model never runs a query: only the refusal
        assert "1 of   4 right" in text and "not counted as right: 3: a, b, d" in text
        assert "wrong:" not in text


def test_the_cap_stops_a_run_and_it_goes_on_later(snap, tmp_path):
    with pytest.raises(SettingsError, match="--paid and --cap"):
        go(snap, tmp_path, settings=PAID, cap=1.0)
    with pytest.raises(SettingsError, match="--paid and --cap"):
        go(snap, tmp_path, settings=PAID, paid=True)
    cap = 0.11                          # room for one request, not for all four
    end = go(snap, tmp_path, settings=PAID, paid=True, cap=cap)
    before = results(tmp_path)
    ledger = Ledger(tmp_path / "spend-fake.jsonl", cap)
    assert end.startswith("stopped at the spending cap") and 0 < len(before) < len(CASES)
    assert 0 < ledger.total() <= cap
    end = go(snap, tmp_path, "another", settings=PAID, paid=True, cap=cap)
    assert end.startswith("stopped at the spending cap") and ledger.total() <= cap
    assert go(snap, tmp_path, settings=PAID, paid=True, cap=9.0) == "finished"
    after = results(tmp_path)
    assert after[:len(before)] == before and [r["case"] for r in after] == ["a", "b", "c", "d"]


class Broken(Fake):
    def __init__(self, error, *a):
        super().__init__(*a)
        self.error, self.asked = error, 0

    def send(self, request, seconds):
        self.asked += 1
        raise self.error


def test_faults_outside_the_model_stop_the_run_and_are_asked_again(snap, tmp_path, monkeypatch):
    monkeypatch.setattr(runs, "IN_A_ROW", 2)
    assert "2 questions in a row" in go(snap, tmp_path,
                                        provider=Broken(ModelError("HTTP 400"), [], {}))
    assert [r["verdict"] for r in results(tmp_path)] == ["not_scored"] * 2
    assert go(snap, tmp_path) == "finished"
    assert {r["case"]: r["verdict"] for r in results(tmp_path)} == dict.fromkeys("abcd", "correct")


def test_a_wrong_key_stops_the_run_at_once(snap, tmp_path):
    p = Broken(ModelError("HTTP 401", fatal=True), [], {})
    assert "refused" in go(snap, tmp_path, provider=p) and p.asked == 1
    assert results(tmp_path) == []


def test_a_run_does_not_go_on_with_other_settings(snap, tmp_path):
    go(snap, tmp_path)
    with pytest.raises(runs.RunError, match="different settings"):
        go(snap, tmp_path, settings=FREE.model_copy(update={"max_tokens": 9}))
    with pytest.raises(runs.RunError, match="different mode"):
        go(snap, tmp_path, mode="sql")


def test_a_report_marks_again_with_corrected_answers(snap, tmp_path):
    go(snap, tmp_path)
    changed = [CASES[0].model_copy(deep=True), *CASES[1:3],
               case("d", "How many, then?")]
    changed[0].turns[0].expect.facts[0].sql = "SELECT -1"
    text = runs.report(changed, snap, tmp_path / "r")
    assert "wrong: a: " in text and "the question has changed since: d" in text
    assert "2 of   3 right" in text


# ── did it use cricstat? ──
def test_a_report_without_traces_says_so(snap, tmp_path):
    go(snap, tmp_path)
    (tmp_path / "r" / "spans.jsonl").unlink()
    text = runs.report(CASES, snap, tmp_path / "r")
    assert "no trace, so not checked for that: a, b, c, d" in text


@pytest.mark.parametrize("result, found", [
    ('{"status":"ok","data":{"runs":7}}', {"runs": 7}),
    ('{"status":"not_found","data":{"reason":"no player 7"}}', None),
    ('{"status":"ambiguous","data":{"candidates":["A","B"]}}', None),
    ('{"status":"ok","data":{"query":"SELECT 7","columns":["n"],"rows":[]}}', None),
    ('{"status":"ok","data":{"query":"SELECT 7","columns":["n"],"rows":[[8]]}}', {"rows": [[8]]}),
    ('{"columns":["n"],"rows":[[8]],"truncated":false}', {"rows": [[8]]})])
def test_what_counts_as_data(result, found):
    assert sources.data(result) == found


def answers(*values, outcome="answer"):
    return Attempt(status="ok", response=Response(outcome=outcome, values=values, text="x"))


def test_an_answer_needs_data_from_this_turn_or_an_earlier_one():
    right, wrong = Mark(verdict="correct"), Mark(verdict="wrong", reasons=["x"])

    def verdicts(attempts, given, found):
        return [m.verdict for m in sources.check(attempts, given, found)[0]]
    two = [answers("7"), answers("7")]
    assert verdicts(two, [right, right], {1: [{"n": 7}]}) == ["correct", "correct"]
    assert verdicts(two, [right, right], {2: [{"n": 7}]}) == ["wrong", "correct"]
    for outcome in ("refusal", "clarify"):                          # these need no data
        assert verdicts([answers(outcome=outcome)], [right], {}) == ["correct"]
    assert sources.check(two[:1], [wrong], {})[0] == [wrong]


@pytest.mark.parametrize("stated, seen", [
    ("58.27", True), ("58.3", True), ("59", False), ("15,209", True), ("79", True),
    ("Virat Kohli", True), ("Joe Root", False), ("India", True), ("August 18, 2008", True),
    ("2008-08-19", False)])
def test_values_in_no_tool_result_are_pointed_out(stated, seen):
    found = {1: [{"name": "V Kohli", "team": "India", "first": "2008-08-18", "none": None,
                  "batting": [{"average": 58.27, "runs": 15209}], "result": "won by 79 runs"}]}
    given, unseen = sources.check([answers(stated)], [Mark(verdict="correct")], found)
    assert given[0].verdict == "correct"                            # only a hint
    assert unseen == ([] if seen else ["turn 1: " + stated])


def test_spans_have_the_names_phoenix_uses(snap, tmp_path):
    go(snap, tmp_path, settings=PAID, paid=True, cap=9.0)
    spans = whole_lines(tmp_path / "r" / "spans.jsonl")
    assert {s["span_kind"] for s in spans} == {"CHAIN", "AGENT", "LLM", "TOOL"}
    ids = {s["context.span_id"] for s in spans}
    assert len(ids) == len(spans)
    assert all(s["parent_id"] in ids or s["span_kind"] == "CHAIN" for s in spans)
    model = next(s for s in spans if s["span_kind"] == "LLM")
    assert model["attributes.llm.token_count.prompt"] > 0 < model["attributes.llm.cost.total"]
    assert all(s["end_time"] >= s["start_time"][:19] for s in spans)


def test_choosing_questions():
    assert [c.id for c in runs.choose(CASES, limit=2)] == ["a", "c"]
    assert [c.id for c in runs.choose(CASES, kinds=["conversation"])] == ["b"]
    with pytest.raises(runs.RunError, match="no such question: z"):
        runs.choose(CASES, ids=["a", "z"])


def test_the_commands(snap, tmp_path, monkeypatch, capsys):
    cases = tmp_path / "cases"
    cases.mkdir()
    (cases / "x.toml").write_text('[[case]]\nid = "rain"\ntopic = "other"\ndifficulty = "easy"\n'
                                  'ask = "Will it rain?"\nexpect.outcome = "refusal"\n')
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    more = ["--cases", str(cases)]
    assert main(["run", str(snap), str(tmp_path / "out"), "r1", *more]) == 0
    assert main(["report", str(snap), str(tmp_path / "out" / "r1"), *more]) == 0
    assert "1 of   1 right" in capsys.readouterr().out
    monkeypatch.setenv("LLM_PROVIDER", "nobody")
    assert main(["run", str(snap), str(tmp_path / "out"), "r2", *more]) == 1


# ── text-to-SQL ──
def test_the_baseline_reads_both_databases(snap):
    text, failed = toolsets.query(snap, "SELECT COUNT(*) FROM matches, forecast.forecast_runs")
    assert not failed and json.loads(text)["rows"][0][0] > 0
    system = toolsets.text_to_sql(snap).system
    assert "forecast.forecast_team" in system and "v_player_batting" in system
    assert '"The 2027 World Cup" always means the men\'s ODI World Cup' in system


@pytest.mark.parametrize("sql", [
    "DELETE FROM players", "ATTACH '/tmp/x.db' AS x", "PRAGMA writable_schema=1",
    "SELECT * FROM pragma_table_info('players')", "SELECT load_extension('x')",
    "SELECT 1; SELECT 2", "nonsense"])
def test_the_baseline_can_only_select(snap, sql):
    text, failed = toolsets.query(snap, sql)
    assert failed and "error" in json.loads(text)


def test_an_endless_query_is_stopped(snap):
    text, failed = toolsets.query(snap, "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 "
                                        "FROM n) SELECT COUNT(*) FROM n", seconds=1)
    assert failed and "too long" in text


def test_the_baseline_gets_one_query_per_turn(snap):
    tools = toolsets.text_to_sql(snap)
    assert not tools.call("run_query", {"query": "SELECT 1"})[1]
    assert tools.call("run_query", {"query": "SELECT 1"})[1]
    tools.new_turn()
    assert not tools.call("run_query", {"query": "SELECT 1"})[1]


def test_empty_tables_are_left_out(snap, source, tmp_path):
    db = sqlite3.connect(source / "cricstat.sqlite")
    empty = [n for n, in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND "
                                    "name NOT LIKE 'sqlite_%'")
             if not db.execute('SELECT 1 FROM "%s"' % n).fetchone()]
    db.close()
    text = toolsets.layout(snap)
    assert empty and not any("CREATE TABLE %s " % n in text for n in empty)


# ── the providers' own forms ──
ITEMS = [("user", "Hi"), ("assistant", None), ("tools", [providers.Result("t1", "42", True)]),
         ("user", "More")]
TOOL = {"name": "a", "description": "d", "input_schema": {"type": "object"}}


def test_chat_completions():
    s = Settings(provider="huggingface", model="m:p", base_url="https://x/v1", prices=PRICES,
                 options={"reasoning_effort": "low"})
    sent = []

    def answer(request):
        sent.append((request, json.loads(request.content)))
        return httpx.Response(200, json={
            "model": "m", "usage": {"prompt_tokens": 100, "completion_tokens": 5,
                                    "prompt_tokens_details": {"cached_tokens": 60}},
            "choices": [{"finish_reason": "tool_calls", "message": {"content": None, "tool_calls": [
                {"id": "t1", "function": {"name": "a", "arguments": '{"x": 1}'}},
                {"id": "t2", "function": {"name": "a", "arguments": '{"x": '}}]}}]})
    p = providers.OpenAIStyle(s, "key", httpx.MockTransport(answer))
    r = p.send(p.request("sys", [TOOL], [("user", "Hi")]), 5)
    assert r.calls == [C("t1", "a", {"x": 1}), C("t2", "a", None)]
    assert r.usage == Usage(input=40, output=5, cache_read=60)
    p.send(p.request("sys", [TOOL], [ITEMS[0], ("assistant", r.raw), *ITEMS[2:]]), 5)
    request, body = sent[1]
    assert str(request.url) == "https://x/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer key" and body["reasoning_effort"] == "low"
    assert [m["role"] for m in body["messages"]] == ["system", "user", "assistant", "tool", "user"]


@pytest.mark.parametrize("status, body, expected", [
    (401, "no", {"fatal": True, "retry": False}), (429, "slow", {"retry": True, "billed": False}),
    (504, "late", {"retry": True, "billed": True}),
    (400, "exceeds the context length", {"too_long": True, "retry": False}),
    (400, "bad", {"too_long": False, "fatal": False, "garbled": False}),
    (400, "The model produced output that does not match the expected peg-native format",
     {"garbled": True, "retry": False}),
    (400, '{"error":"Engine protocol predict request failed: fetch failed"}',
     {"retry": True, "wait": 10.0, "garbled": False}),
    (400, "Error: Channel Error", {"retry": True, "wait": 10.0}),
    (200, "<html>", {"billed": True, "retry": False})])
def test_refusals_are_understood(status, body, expected):
    p = providers.OpenAIStyle(FREE.model_copy(update={"base_url": "http://x"}), "",
                              httpx.MockTransport(lambda _: httpx.Response(status, text=body)))
    with pytest.raises(ModelError) as e:
        p.send({}, 5)
    assert {k: getattr(e.value, k) for k in expected} == expected


def test_the_claude_api():
    import httpx2
    s = Settings(provider="anthropic", model="claude-haiku-5-5", prices=PRICES,
                 base_url="https://api.anthropic.com", options={"output_config": {"effort": "low"}})
    sent = []
    content = [{"type": "thinking", "thinking": "", "signature": "sig"},
               {"type": "text", "text": "Looking."},
               {"type": "tool_use", "id": "t1", "name": "a", "input": {"x": 1}}]

    def answer(request):
        sent.append(json.loads(request.content))
        if len(sent) == 3:
            return httpx2.Response(529, json={"error": {"type": "overloaded_error"}},
                                   headers={"retry-after": "9"})
        return httpx2.Response(200, json={
            "id": "m", "type": "message", "role": "assistant", "model": "claude-haiku-5-5",
            "content": content, "stop_reason": "tool_use", "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 60,
                      "cache_creation_input_tokens": 7}})
    p = providers.Claude(s, "key", httpx2.Client(transport=httpx2.MockTransport(answer)))
    r = p.send(p.request("sys", [TOOL], [("user", "Hi")]), 5)
    assert r.calls == [C("t1", "a", {"x": 1})] and r.text == "Looking."
    assert r.usage == Usage(input=10, output=5, cache_read=60, cache_write=7)
    p.send(p.request("sys", [TOOL], [ITEMS[0], ("assistant", r.raw), *ITEMS[2:]]), 5)
    body = sent[1]
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "user"]
    assert body["messages"][1]["content"] == content                # thinking goes back unchanged
    assert [b["type"] for b in body["messages"][2]["content"]] == ["tool_result", "text"]
    assert body["system"][0]["cache_control"] and body["output_config"] == {"effort": "low"}
    with pytest.raises(ModelError) as e:
        p.send(p.request("sys", [], ITEMS[:1]), 5)
    assert e.value.retry and e.value.wait == 9 and not e.value.billed and len(sent) == 3


def test_did_you_mean_is_added_in_code_once_and_only_to_answers():
    from cricstat_agent.loop import Submission, Turn, with_follow_up
    result = ('{"status":"ok","data":{"player":{"name":"Sam Curran","team":"England",'
              '"matches":509},"alternatives":[{"name":"Tom Curran","team":"England",'
              '"matches":426}]}}')
    turn = Turn(ask="q", attempt=Attempt(status="ok"), started="", seconds=0, steps=[
        {"kind": "tool", "name": "resolve_player", "result": result},
        {"kind": "tool", "name": "resolve_player", "result": result}])
    said = with_follow_up(turn, Submission(outcome="answer", values=["75"], text="Sam has 75."))
    assert said.text == "Sam has 75. Did you mean Tom Curran (England)?"
    again = with_follow_up(turn, said)
    assert again.text == said.text
    ask = Submission(outcome="clarify", values=["a"], text="Which one?")
    assert with_follow_up(turn, ask).text == "Which one?"


def test_did_you_mean_is_added_when_the_reply_only_says_the_words():
    from cricstat_agent.loop import Submission, Turn, with_follow_up
    result = ('{"status":"ok","data":{"player":{"name":"Amelia Kerr","team":"New Zealand",'
              '"matches":200},"alternatives":[{"name":"Jess Kerr","team":"New Zealand",'
              '"matches":150}]}}')
    turn = Turn(ask="q", attempt=Attempt(status="ok"), started="", seconds=0, steps=[
        {"kind": "tool", "name": "resolve_player", "result": result}])
    text = "I took Kerr as Amelia Kerr; a 'Did you mean' note may follow."
    said = with_follow_up(turn, Submission(outcome="answer", values=["1"], text=text))
    assert said.text == text + " Did you mean Jess Kerr (New Zealand)?"


def test_the_agent_graph_is_scored_like_the_loop(snap, tmp_path):
    assert go(snap, tmp_path, "plain") == go(snap, tmp_path, "agent", engine="graph") == "finished"
    plain, agent = (runs.finished(tmp_path / n) for n in ("plain", "agent"))
    assert {i: r["verdict"] for i, r in agent.items()} == {
        i: r["verdict"] for i, r in plain.items()}
    scored = runs.report(CASES, snap, tmp_path / "agent")
    assert "replies withheld for having no data: none" in scored
    assert "agent graph" not in runs.report(CASES, snap, tmp_path / "plain")
    with pytest.raises(runs.RunError, match="different engine"):
        go(snap, tmp_path, "plain", engine="graph")
    # A run saved before there was an engine to choose was the loop's.
    path = tmp_path / "plain" / "run.json"
    about = json.loads(path.read_text())
    del about["engine"]
    path.write_text(json.dumps(about))
    assert go(snap, tmp_path, "plain") == "finished"


def test_saved_traces_load_into_phoenix_once(snap, tmp_path):
    go(snap, tmp_path, "r1")
    stored = {}

    def phoenix(request):
        data = json.loads(request.content)["data"]
        have = [s["context"] for s in data if s["context"]["span_id"] in stored]
        if have:
            return httpx.Response(400, json={"detail": json.dumps({"duplicate_spans": have})})
        stored.update({s["context"]["span_id"]: s for s in data})
        return httpx.Response(202, json={})

    said = []
    for _ in range(2):
        runs.load_traces(tmp_path, "http://p", say=said.append,
                         transport=httpx.MockTransport(phoenix))
    saved = whole_lines(tmp_path / "r1" / "spans.jsonl")
    assert len(stored) == len(saved) and said[0].endswith("%d new" % len(saved))
    assert said[1].endswith(" 0 new")
    marked = [s for s in stored.values() if "metadata" in s["attributes"]]
    assert marked and all(s["attributes"]["metadata"]["run"] == "r1" for s in marked)


@pytest.mark.parametrize("text", ["Rohit has 75. Or did you want Deepti or Ishant Sharma?",
                                  "Rohit has 75. There is also Deepti Sharma."])
def test_no_did_you_mean_when_the_text_already_offers_that_player(text):
    from cricstat_agent.loop import Submission, Turn, with_follow_up
    result = ('{"status":"ok","data":{"player":{"name":"Rohit Sharma","team":"India",'
              '"matches":500},"alternatives":[{"name":"Deepti Sharma","team":"India",'
              '"matches":400}]}}')
    turn = Turn(ask="q", attempt=Attempt(status="ok"), started="", seconds=0, steps=[
        {"kind": "tool", "name": "resolve_player", "result": result}])
    given = Submission(outcome="answer", values=["75"], text=text)
    assert with_follow_up(turn, given).text == text
