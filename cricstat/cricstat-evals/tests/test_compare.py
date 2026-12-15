"""Expected answers against the real tools."""
import pytest

from cricstat_evals import compare
from cricstat_evals.__main__ import main
from cricstat_evals.cases import Case, load
from cricstat_evals.compare import pick

DATA = {"batting": {"average": 58.27},
        "years": [{"year": 2018, "runs": 5}, {"year": 2019, "runs": 9}],
        "rows": [["V Kohli", 1], ["RG Sharma", 2]]}


@pytest.mark.parametrize("path, found", [
    ("batting.average", 58.27),
    ("years[year=2019].runs", 9),
    ("years[max runs].year", 2019),
    ("years[].runs", [5, 9]),
    ("years[:1].runs", [5]),
    ("rows[].0", ["V Kohli", "RG Sharma"]),
    ("rows.1.0", "RG Sharma"),
])
def test_pick(path, found):
    assert pick(DATA, path) == found


def test_every_shipped_question_about_the_data_has_a_tool_call():
    """Conversations get theirs with PHL-29."""
    missing = [c.id for c in load() if c.kind in ("single", "clarify")
               for f in c.turns[0].expect.facts + c.turns[0].expect.options if f.tool is None]
    assert missing == []


def chance(id, value, **tool):
    return Case.model_validate({
        "id": id, "topic": "predictor", "difficulty": "easy", "ask": "India's chance?",
        "expect": {"facts": [{"label": "chance", "kind": "number", "value": value, "tool": {
            "name": "forecast", "args": {"team": "india-men"},
            "get": "chances_pct.Win the World Cup", **tool}}]}})


def refusal(id, **expect):
    return Case.model_validate({"id": id, "topic": "other", "difficulty": "easy", "ask": "Rain?",
                                "expect": {"outcome": "refusal", **expect}})


def test_agreement_difference_and_missing_call(snap):
    women = {"name": "forecast", "args": {"team": "india-women"}}
    agreed, different, unchecked = compare.compare([
        chance("right", "60"), chance("wrong", "61"), chance("bad-path", "60", get="nope"),
        refusal("declined", tool={**women, "status": "unsupported"}),
        refusal("not-declined", tool=women), refusal("no-call")], snap)
    assert agreed == 2
    assert [d.split()[0] for d in different] == ["wrong", "bad-path", "not-declined"]
    assert unchecked == ["no-call turn 1"]


def test_run_sql_questions_are_marked_as_such():
    assert chance("a", "1", name="run_sql").needs_run_sql
    assert not chance("a", "1").needs_run_sql


def test_command_line_fails_on_a_difference(snap, tmp_path, capsys):
    (tmp_path / "c.toml").write_text("""[[case]]
id = "chance"
topic = "predictor"
difficulty = "easy"
ask = "India's chance?"
[[case.expect.facts]]
label = "chance"
kind = "number"
value = "61"
tool = { name = "forecast", args = { team = "india-men" }, get = "chances_pct.Win the World Cup" }
""")
    assert main(["compare", str(snap), "--cases", str(tmp_path)]) == 1
    assert "0 agree, 1 differ" in capsys.readouterr().out
