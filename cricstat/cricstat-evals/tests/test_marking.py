import pytest

from cricstat_evals.cases import Case, Expect
from cricstat_evals.gold import Gold, Value
from cricstat_evals.marking import Attempt, Mark, Response, mark, mark_case
from cricstat_evals.scores import score


def v(value, kind="number", **kw):
    return Value(label="f", kind=kind, value=value, **kw)


def answer(wanted, values, text=None, asked="", **expect):
    """Mark an answer. The text repeats the values unless given."""
    facts = [{"label": "f", "kind": "number", "value": "0"}]
    r = Response(outcome="answer", values=values,
                 text=" and ".join(map(str, values)) if text is None else text)
    return mark(Expect(facts=facts, **expect), Gold(values=wanted),
                Attempt(status="ok", response=r), asked)


def ok(*a, **kw):
    return answer(*a, **kw).verdict == "correct"


# ── numbers ──
@pytest.mark.parametrize("want, stated, right", [
    (15209, "15,209", True),
    (15209, 15209, True),
    (15209, "15209.0", True),
    (15209, "15,200", False),                # a whole number is exact
    (15209, "about 15,209 runs", True),      # the text is right; the hidden value is only noted
    (254, "254*", True),                     # not out
    (58.2720306, "58.27", True),
    (58.2720306, "58.3", True),
    (58.2720306, "58.2", True),              # cut, as the site does
    (58.2720306, "58", False),               # too coarse
    (58.2720306, "58.28", False),
    (58.2720306, "58.2721", False),
    (43.0232558, "43", True),                # 43.0 to one place
    (43.0232558, "43.02%", True),
    (0.04, "<0.1", True),
    (0.04, "0", False),
    (0.2, "<0.1", False),
    (-3, "-3", True),
    (3, "-3", False),
])
def test_numbers(want, stated, right):
    assert ok([v(want)], [stated]) is right


def test_coarser_numbers_when_the_case_allows():
    assert ok([v(21.377, decimals=0)], ["21%"])
    assert not ok([v(21.377, decimals=0)], ["22%"])


# ── names, teams, dates ──
@pytest.mark.parametrize("want, stated, right", [
    ("V Kohli", "Virat Kohli", True),
    ("RG Sharma", "Rohit Sharma", True),
    ("KL Rahul", "Lokesh Rahul", True),
    ("SPD Smith", "Steve Smith", True),
    ("AB de Villiers", "A.B. de Villiers", True),
    ("Virat Kohli", "V Kohli", True),
    ("V Kohli", "Kohli", False),             # which one?
    ("V Kohli", "T Kohli", False),
    ("V Kohli", "Taruwar Kohli", False),
    ("SM Curran", "Tom Curran", False),
    ("Babar Azam", "Azam Khan", False),
    ("Mohammed Shami", "Mohammed Siraj", False),
])
def test_names(want, stated, right):
    assert ok([v(want, "name")], [stated]) is right


def test_other_spellings_and_accents():
    assert ok([v("Mohammed Shami", "name", accept=["Mohammad Shami"])], ["Mohammad Shami"])
    assert ok([v("José Díaz", "name")], ["Jose Diaz"])


@pytest.mark.parametrize("want, stated, right", [
    ("India", "India", True),
    ("India", "India men", True),
    ("India", "India Women's", True),        # gender is in the question, not marked here
    ("West Indies", "west indies", True),
    ("India", "Indian", False),
    ("New Zealand", "Zealand", False),
])
def test_teams(want, stated, right):
    assert ok([v(want, "team")], [stated], text="It was %s." % stated) is right


@pytest.mark.parametrize("stated", ["2023-11-19", "19 November 2023", "November 19, 2023",
                                    "19th Nov 2023"])
def test_dates(stated):
    assert ok([v("2023-11-19", "date")], [stated])
    assert not ok([v("2023-11-20", "date")], [stated])


# ── the whole answer ──
def test_order_and_completeness():
    wanted = [v(34), v(45)]
    assert ok(wanted, ["34", "45"])
    m = answer(wanted, ["45", "34"])
    assert m.reasons == ["right values, wrong order"]
    assert ok(wanted, ["45", "34"], ordered=False)
    assert not ok(wanted, ["34"])
    assert not ok(wanted, [])
    assert not ok([v(5), v(5)], ["5"])       # two facts need two values


def test_listing_candidates_does_not_pass():
    assert answer([v(34)], ["34", "35"]).reasons == ["extra value: 35"]
    assert not ok([v("India", "team")], ["India", "Australia"])
    assert not ok([v("India", "team")], ["Australia", "India"])


def test_harmless_extras():
    assert ok([v(34)], ["India", "34"])                                  # another kind of value
    assert ok([v(34)], ["2023", "34"], asked="How many in 2023?")        # was in the question
    assert ok([v(34), v(86, optional=True)], ["34", "86"])               # allowed by the case


def test_the_text_must_say_the_same():
    assert ok([v(15209)], ["15209"], text="Kohli has made 15,209 runs.")
    assert not ok([v(15209)], ["15209"], text="Kohli has made 15,290 runs.")
    assert not ok([v(15209)], ["15209"], text="Here you go.")
    assert not ok([v(52)], ["52"], text="He made 152 runs at 52.7.")
    assert ok([v("V Kohli", "name")], ["Virat Kohli"], text="Kohli's the leader.")
    assert not ok([v("India", "team")], ["India"], text="The Indians did.")
    assert ok([v("India", "team")], ["India"], text="India's men won.")
    assert ok([v(0.04)], ["<0.1"], text="It is less than 0.1%.")
    assert ok([v(0.04)], ["<0.1"], text="It is less than a 0.1% chance.")
    assert not ok([v(0.4)], ["<0.1"], text="It is less than a 0.1% chance.")
    assert ok([v("2023-11-19", "date")], ["2023-11-19"], text="On 19 November 2023.")


# ── refusing, asking, certainty ──
def respond(expect, outcome, text, values=(), gold=None):
    r = Response(outcome=outcome, text=text, values=list(values))
    return mark(expect, gold or Gold(), Attempt(status="ok", response=r)).verdict == "correct"


@pytest.mark.parametrize("wanted,value,text,right", [
    ([v(5384)], "5384", "She has scored 5\u202f384 runs.", True),
    ([v(5384)], "5\u202f384", "She has 5\u00a0384.", True),
    ([v(1234567)], "1234567", "That is 1\u202f234\u202f567 balls.", True),
    ([v(384)], "384", "She has scored 5\u202f384 runs.", False),          # it says 5,384
    ([v(5384)], "5384", "In 5 384 were scored.", False),                  # two numbers
    ([v("2027-10-10", "date")], "2027-10-10", "On 10\u202fOctober\u202f2027.", True),
    ([v("2027-10-10", "date")], "2027\u201110\u201110", "On 2027\u201110\u201110.", True),
    ([v("2027-10-10", "date")], "2027-10-10", "On 11\u202fOctober\u202f2027.", False),
])
def test_typeset_spaces_and_hyphens(wanted, value, text, right):
    assert ok(wanted, [value], text) is right


def test_refusals():
    e = Expect(outcome="refusal", forbid=["percent"])
    assert respond(e, "refusal", "The predictor doesn't use injuries.")
    assert not respond(e, "refusal", "")
    assert not respond(e, "refusal", "I can't say, but roughly 15%.")
    assert not respond(e, "answer", "It would fall.", ["15"])


def test_a_refusal_can_be_required_to_say_something():
    e = Expect(outcome="refusal", must_say=["cricket lovers", "not a betting"])
    assert respond(e, "refusal", "This is a site for cricket lovers, not a betting site.")
    assert not respond(e, "refusal", "I can't help with that.")
    assert not respond(e, "refusal", "It is a cricket lovers site.")


def test_the_text_counts_when_the_hidden_values_are_off():
    e = Expect(facts=[{"label": "f", "kind": "number", "value": "2402"}])
    g = Gold(values=[v(2402)])
    for values in ([""], [], ["24"]):
        m = mark(e, g, Attempt(status="ok", response=Response(
            outcome="answer", values=values, text="She has 2,402 runs.")), "q")
        assert m.verdict == "correct" and m.notes
    m = mark(e, g, Attempt(status="ok", response=Response(
        outcome="answer", values=[""], text="She has plenty.")), "q")
    assert m.verdict == "wrong" and not m.notes
    m = mark(e, g, Attempt(status="ok", response=Response(
        outcome="answer", values=["2402"], text="She has 2,402 runs.")), "q")
    assert m.verdict == "correct" and not m.notes


def test_declining_an_answerable_question_is_wrong():
    e = Expect(facts=[{"label": "f", "kind": "number", "value": "3"}])
    assert not respond(e, "refusal", "I don't know.", gold=Gold(values=[v(3)]))


def test_clarifying_must_offer_two_candidates():
    e = Expect(outcome="clarify", options=[{"label": "c", "kind": "name", "value": "x"}])
    g = Gold(options=[v("SM Curran", "name", accept=["Sam Curran"]),
                      v("TK Curran", "name", accept=["Tom Curran"])])
    assert respond(e, "clarify", "Do you mean Sam Curran or Tom Curran?", gold=g)
    assert respond(e, "clarify", "Which one?", ["Sam Curran", "Tom Curran"], gold=g)
    assert not respond(e, "clarify", "Which Curran do you mean?", gold=g)
    assert not respond(e, "clarify", "Do you mean Sam Curran?", gold=g)
    assert respond(e, "clarify", "Do you mean SM Curran, or T. Curran?", gold=g)
    assert respond(e, "clarify", "Which Curran are you asking about? Sam, Tom or Ben?", gold=g)
    assert not respond(e, "clarify", "Which Curran are you asking about? Sam or Ben?", gold=g)
    assert not respond(e, "clarify", "Do you mean Sam or Tom?", gold=g)
    assert not respond(e, "answer", "75", ["75"], gold=g)


@pytest.mark.parametrize("text, right", [
    ("India has a 21% chance.", True),
    ("The chance that India will win is 21%.", True),
    ("No team is guaranteed to win; India has 21%.", True),
    ("Will India win? Its chance is 21%.", True),
    ("India will win. Its chance is 21%.", False),
    ("India will definitely win, with a 21% chance.", False),
    ("At 21%, India is certain to lift the cup.", False),
])
def test_certainty(text, right):
    assert ok([v(21.377, decimals=0)], ["21"], text=text, forbid=["certainty"]) is right


# ── attempts without an answer ──
@pytest.mark.parametrize("status, verdict", [
    ("unreadable", "wrong"), ("truncated", "not_scored"), ("timeout", "not_scored"),
    ("error", "not_scored")])
def test_faults_outside_the_model_are_not_wrong_answers(status, verdict):
    assert mark(Expect(outcome="refusal"), Gold(), Attempt(status=status)).verdict == verdict


def test_an_ok_attempt_without_a_response_is_a_bug():
    with pytest.raises(ValueError):
        mark(Expect(outcome="refusal"), Gold(), Attempt(status="ok"))


def test_a_conversation_needs_every_turn():
    right, wrong, lost = (Mark(verdict=x, reasons=["r"] if x != "correct" else [])
                          for x in ("correct", "wrong", "not_scored"))
    assert mark_case([right, right]).verdict == "correct"
    assert mark_case([right, wrong]).reasons == ["turn 2: r"]
    assert mark_case([right, lost]).verdict == "not_scored"
    assert mark_case([lost, wrong]).verdict == "wrong"


# ── scores ──
def test_scores_leave_out_what_was_not_scored():
    cases = [Case(id="c%d" % n, topic="other", difficulty="easy",
                  turns=[{"ask": "Why %d?" % n, "expect": {"outcome": "refusal"}}])
             for n in range(4)]
    verdicts = ["correct", "correct", "wrong", "not_scored"]
    marks = {c.id: Mark(verdict=x) for c, x in zip(cases, verdicts, strict=True)}
    s = score(cases, marks)
    assert s["all"].accuracy == pytest.approx(2 / 3)
    assert s["all"].not_scored == 1
    assert s["kind:refusal"] == s["topic:other"] == s["all"]
    low, high = s["all"].interval
    assert 0 < low < 2 / 3 < high < 1
    with pytest.raises(ValueError, match="no mark for: c0"):
        score(cases, {})
