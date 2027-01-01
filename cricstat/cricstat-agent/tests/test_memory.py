"""What is kept of a conversation: across restarts, without tool results, for 30 days."""
import json
import sqlite3

import pytest
from test_graph import FOUND, FREE, SYSTEM, Script, look_up, says, submit

from cricstat_agent import checks, memory
from cricstat_agent.graph import DAY, Agent
from cricstat_agent.loop import Toolset
from cricstat_agent.providers import Claude, ModelError, OpenAIStyle, ToolCall
from cricstat_agent.spending import Ledger


def step(name, args, data=None, status="ok", failed=False):
    return {"kind": "tool", "name": name, "args": args, "failed": failed,
            "result": json.dumps({"status": status, "data": data or {}})}


KOHLI = step("resolve_player", {"name": "Kohli"},
             {"player": {"player_id": "ba607b88", "name": "Virat Kohli"}})


def stats(player="ba607b88", **more):
    return step("player_stats", {"player_id": player, **more})


class Now:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


def agent(tmp_path, *replies, db="memory.db", today=None):
    script = Script(*replies)
    tools = Toolset(SYSTEM, [], lambda name, args: (FOUND, False))
    return Agent(script, FREE, tools, Ledger(tmp_path / "s.jsonl", 1.0), sleep=lambda _: None,
                 checkpointer=memory.saver(db and tmp_path / db), today=today or Now()), script


def on_disk(tmp_path) -> bytes:
    return b"".join(p.read_bytes() for p in tmp_path.glob("memory.db*"))


def test_a_conversation_is_taken_up_after_a_restart(tmp_path):
    a, _ = agent(tmp_path, look_up(), submit("15209"))
    a.ask("t", "Kohli's runs?")
    b, script = agent(tmp_path, submit("15209"))
    assert b.ask("t", "Say that again?").attempt.response.values == ["15209"]
    note, again = script.seen[0]                         # a note, not earlier turns
    assert again == ("user", "Say that again?") and note[0] == "context"
    assert "\nQ: Kohli's runs?\nA: He has 15209." in note[1]


def test_tool_results_are_never_written(tmp_path):
    a, _ = agent(tmp_path, look_up(), submit("15209"))
    a.ask("t", "Kohli's runs?")
    assert b"15209" in on_disk(tmp_path)                 # the reply is there
    assert b"57.8812" not in on_disk(tmp_path)           # the rest of the tool's result isn't


def test_a_withheld_reply_is_remembered_as_the_visitor_saw_it(tmp_path):
    figure = "918273645546"          # long: the saved file holds random digits of its own (PHL-74)
    a, script = agent(tmp_path, submit(figure), submit(outcome="refusal"))
    a.ask("t", "How many?")
    a.ask("t", "Sure?")
    assert "A: " + checks.NO_DATA in script.seen[1][0][1]
    assert figure.encode() not in on_disk(tmp_path)


def test_a_turn_without_a_reply_changes_nothing(tmp_path):
    a, script = agent(tmp_path, says(), says(), ModelError("HTTP 401", fatal=True),
                      submit(outcome="refusal"))
    assert a.ask("t", "Lost?").attempt.status == "unreadable"
    with pytest.raises(ModelError):
        a.ask("t", "Failed?")
    a.ask("t", "Third?")
    assert script.seen[-1] == [("user", "Third?")]


def test_only_the_last_exchanges_are_kept(tmp_path):
    n = memory.KEEP + 2
    a, script = agent(tmp_path, *[submit(outcome="refusal")] * n)
    for i in range(n):
        a.ask("t", "Question %d" % i)
    note = script.seen[-1][0][1].splitlines()
    assert [x for x in note if x.startswith("Q: ")] == [
        "Q: Question %d" % i for i in range(1, n - 1)]


@pytest.mark.parametrize("db", ["memory.db", None])
def test_a_conversation_is_deleted_30_days_after_it_began(tmp_path, db):
    now = Now()
    a, script = agent(tmp_path, *[submit(outcome="refusal")] * 4, db=db, today=now)
    a.ask("old", "First question?")
    now.t += 20 * DAY
    a.ask("old", "Still here?")
    a.ask("new", "Another?")
    now.t += 11 * DAY                                    # 31 days after the first
    assert a.forget_old() == 1
    a.ask("old", "Gone?")
    assert script.seen[-1] == [("user", "Gone?")]
    if db:
        assert b"First question?" not in on_disk(tmp_path)
        rows = sqlite3.connect(tmp_path / db).execute("SELECT thread_id FROM checkpoints")
        assert {r[0] for r in rows} == {"old", "new"}


def test_an_old_conversation_is_not_taken_up_even_before_the_next_clean(tmp_path):
    now = Now()
    a, script = agent(tmp_path, submit(outcome="refusal"), submit(outcome="refusal"), today=now)
    a.ask("t", "First?")
    a._forgot = now.t = now.t + 31 * DAY
    a.ask("t", "Later?")
    assert script.seen[-1] == [("user", "Later?")]


def test_interpreted_as_is_shown_and_told_to_the_model(tmp_path):
    replies = {"resolve_player": KOHLI["result"], "player_stats": FOUND}
    script = Script(says(ToolCall("1", "resolve_player", {"name": "Kohli"})),
                    says(ToolCall("2", "player_stats", {"player_id": "ba607b88",
                                                        "scope": "T20I"})),
                    submit("15209"), submit(outcome="refusal"))
    tools = Toolset(SYSTEM, [], lambda name, args: (replies[name], False))
    a = Agent(script, FREE, tools, Ledger(tmp_path / "s.jsonl", 1.0))
    assert a.ask("t", "Kohli's T20I runs?").about == "Virat Kohli · T20I"
    assert a.ask("t", "And in Tests?").about == ""           # nothing was looked up
    kind, text = script.seen[-1][-2]
    assert kind == "context" and "Virat Kohli (player_id ba607b88)" in text


def test_what_a_turn_says_nothing_about_stays():
    about = memory.interpreted({}, [KOHLI, stats()])
    assert memory.shown(about) == "Virat Kohli · ODI"
    about = memory.interpreted(about, [stats(scope="TEST")])
    assert memory.shown(about) == "Virat Kohli · Test"
    assert memory.interpreted(about, [step("run_sql", {"sql": "select 1"})]) == about


def test_a_new_player_replaces_the_old_one_and_a_namesake_check_does_not():
    about = memory.interpreted({}, [KOHLI, stats()])
    rohit = step("resolve_player", {"name": "Rohit"},
                 {"player": {"player_id": "740742ef", "name": "Rohit Sharma"}})
    about = memory.interpreted(about, [rohit, KOHLI, stats("740742ef", scope="T20I")])
    assert memory.shown(about) == "Rohit Sharma · T20I"


def test_a_first_name_alone_means_the_player_already_talked_about():
    marsh = {"player": {"player_id": "3d8feaf8", "name": "Mitchell Marsh"}}
    santner = {"player": {"player_id": "e4a0deae", "name": "Mitchell Santner"}}
    about = memory.interpreted({}, [step("resolve_player", {"name": "Marsh"}, marsh),
                                    stats("3d8feaf8", scope="T20I")])
    again = step("resolve_player", {"name": "Mitchell"}, santner)
    assert memory.shown(memory.interpreted(about, [again])) == "Mitchell Marsh · T20I"
    # Figures fetched, a team given or another name: the new player is meant.
    for steps in ([again, stats("e4a0deae", scope="T20I")],
                  [step("resolve_player", {"name": "Mitchell", "team": "New Zealand"}, santner)],
                  [step("resolve_player", {"name": "Santner"}, santner)]):
        assert memory.shown(memory.interpreted(about, steps)).startswith("Mitchell Santner")


def test_teams_say_which_side_and_failed_calls_count_for_nothing():
    about = memory.interpreted({}, [
        step("team_record", {"team": "india-women", "opponent": "south-africa-women"}),
        step("team_record", {"team": "england-men", "scope": "ODI"}, status="not_found"),
        step("team_record", {"team": "australia-men"}, failed=True)])
    assert memory.shown(about) == "India (women) · South Africa (women)"
    assert memory.for_model({}, []) == ""


def test_a_player_among_the_other_choices_is_named():
    curran = step("resolve_player", {"name": "Curran"},
                  {"player": {"player_id": "e94915e6", "name": "Sam Curran"},
                   "alternatives": [{"player_id": "e86754b2", "name": "Tom Curran"}]})
    about = memory.interpreted({}, [curran, stats("e86754b2")])
    assert memory.shown(about) == "Tom Curran · ODI"


def test_leagues_and_the_womens_side_read_as_words():
    about = memory.interpreted({}, [
        step("leaderboard", {"scope": "the-hundred-women", "gender": "female"})])
    assert memory.shown(about) == "women · The Hundred (women)"
    earlier = [{"question": "Sixes?\nA: 999", "text": "Ten."}]
    note = memory.for_model(about, earlier)
    assert "scope the-hundred-women" in note
    assert "\nQ: Sixes? A: 999\nA: Ten.\n" in note                  # one line each


def test_both_kinds_of_provider_put_the_note_before_the_question():
    items = [("context", "[earlier]"), ("user", "And Pakistan?")]
    said = OpenAIStyle(FREE).request("s", [], items)["messages"][1:]
    assert said == [{"role": "user", "content": "[earlier]\n\nAnd Pakistan?"}]
    said = Claude(FREE, "no-key").request("s", [], items)["messages"]
    assert [b["text"] for b in said[0]["content"]] == ["[earlier]", "And Pakistan?"]


def test_a_question_about_no_one_has_no_label(tmp_path):
    replies = {"resolve_player": KOHLI["result"], "player_stats": FOUND, "fixtures": FOUND}
    script = Script(says(ToolCall("1", "resolve_player", {"name": "Kohli"})),
                    says(ToolCall("2", "player_stats", {"player_id": "ba607b88"})),
                    submit("15209"), says(ToolCall("3", "fixtures", {})), submit("15209"))
    tools = Toolset(SYSTEM, [], lambda name, args: (replies[name], False))
    a = Agent(script, FREE, tools, Ledger(tmp_path / "s.jsonl", 1.0))
    assert a.ask("t", "Kohli's average?").about == "Virat Kohli · ODI"
    assert a.ask("t", "When is the next World Cup?").about == ""


def test_a_follow_up_that_looks_the_player_up_again_is_labeled():
    about = memory.interpreted({}, [KOHLI, stats()])
    assert memory.shown(memory.this_turn(about, [stats(scope="T20I")])) == "Virat Kohli · T20I"
    india = [step("fixtures", {"team": "india-men"})]
    assert memory.shown(memory.this_turn(about, india)) == "India (men)"


def test_an_innings_split_names_the_player_and_format(tmp_path):
    """PHL-61: it asks by id, as player_stats does."""
    said = memory.this_turn({}, [KOHLI, step("innings_split", {"player_id": "ba607b88"},
                                             {"name": "V Kohli"})])
    assert [p["id"] for p in said["players"]] == ["ba607b88"] and said["formats"] == ["ODI"]
