import httpx
import pytest

from cricstat_tools import TOOLS, ApiClient


def call(api, tool, **args):
    return TOOLS.call(api, tool, args)


# ── Against the real API ──
def test_player_found(api):
    r = call(api, "resolve_player", name=" kohli ")
    assert r.status == "ok" and not r.truncated
    assert r.data["player"]["name"] == "V Kohli" and r.data["player"]["team"] == "India"
    assert r.data["alternatives"] == []
    assert r.meta["data_as_of"] and r.meta["attribution"]


def test_found_id_works_in_the_api(api):
    pid = call(api, "resolve_player", name="V Kohli").data["player"]["player_id"]
    assert api.get("/v1/players/%s/career" % pid, scope="ODI").data["player"]["player_id"] == pid


def test_player_ambiguous(api):
    r = call(api, "resolve_player", name="IndM")           # ten players: the first eight are shown
    assert r.status == "ambiguous" and r.truncated
    assert len({p["player_id"] for p in r.data["candidates"]}) == 8


def test_player_not_found(api):
    r = call(api, "resolve_player", name="Zzyzx")
    assert r.status == "not_found" and "Zzyzx" in r.data["reason"] and r.meta


def test_a_misspelled_name_of_a_little_known_player_is_asked_about(api):
    r = call(api, "resolve_player", name="Kholi")           # a handful of matches in the fixture
    assert r.status == "ambiguous" and "No player's name is spelled" in r.data["reason"]
    assert [p["name"] for p in r.data["candidates"]] == ["V Kohli"]


def test_gender_reaches_the_api(api):
    assert call(api, "resolve_player", name="IndW 2", gender="female").status == "ok"
    assert call(api, "resolve_player", name="IndW 2", gender="male").status == "not_found"


def test_team_defaults_to_men_when_both_exist(api):
    r = call(api, "resolve_team", name="india")
    assert r.status == "ok" and r.data["team"]["slug"] == "india-men"
    assert r.data["alternatives"][0]["slug"] == "india-women"
    assert "men's team was chosen" in r.data["note"]
    r = call(api, "resolve_team", name="india", gender="female")
    assert r.status == "ok" and r.data["team"]["slug"] == "india-women"


def test_team_not_found(api):
    assert call(api, "resolve_team", name="USA").status == "not_found"


# ── Choosing between candidates, with names and figures from the real data ──
def search(players=(), teams=()):
    def reply(request):
        return httpx.Response(200, json={"meta": {"build_id": 1}, "data": {
            "players": [{"player_id": "%08x" % i, "name": n, "full_name": n, "match": m,
                         "gender": "male", "main_team": t, "matches": c, "years": "2008–2026"}
                        for i, (n, t, c, m) in enumerate(players)],
            "teams": [{"slug": s, "name": n, "gender": (g or ["male"])[0], "team_type": "club",
                       "matches": c} for s, n, c, *g in teams]}})
    return ApiClient(http=httpx.Client(transport=httpx.MockTransport(reply),
                                       base_url="http://api"))


WORD = "word starts with"


@pytest.mark.parametrize("name, players, chosen", [
    ("Kohli", [("Virat Kohli", "India", 842, WORD), ("A Kohli", "Germany", 41, WORD)],
     "Virat Kohli"),
    ("Curran", [("Sam Curran", "England", 509, WORD), ("Tom Curran", "England", 426, WORD)],
     "Sam Curran"),
    # Within 10% of each other: ask.
    ("Mo", [("A Mo", "India", 500, WORD), ("B Mo", "India", 470, WORD)], None),
    ("Babar", [("Babar Azam", "Pakistan", 526, "starts with"),
               ("Babar Hayat", "Hong Kong", 177, "starts with")], "Babar Azam"),
    # An exact match beats a better-known partial one.
    ("Ben Stokes", [("Ben Stokes", "England", 10, "exact"),
                    ("Ben Stokes-Smith", "England", 900, "starts with")], "Ben Stokes"),
    # Neither is well known.
    ("Rao", [("A Rao", "India", 20, WORD), ("B Rao", "India", 2, WORD)], None),
    ("oot", [("Joe Root", "England", 517, "contains")], None),
])
def test_clear_choice_or_ask(name, players, chosen):
    r = call(search(players), "resolve_player", name=name)
    if chosen:
        assert r.status == "ok" and r.data["player"]["name"] == chosen
        assert len(r.data["alternatives"]) == len(players) - 1
        assert "Did you mean" in r.data["note"]
    else:
        assert r.status == "ambiguous" and len(r.data["candidates"]) == len(players)


@pytest.mark.parametrize("searched, shown, match", [
    ("Chamari Atapattu", "AC Jayangani", "exact"),
    ("Hasaranga", "PWH de Silva", WORD),
])
def test_a_player_listed_under_another_name_says_it_is_the_same_person(searched, shown, match):
    r = call(search([(shown, "Sri Lanka", 250, match)]), "resolve_player", name=searched)
    assert r.status == "ok" and r.data["player"]["name"] == shown
    assert repr(searched) in r.data["note"] and repr(shown) in r.data["note"]
    assert "same person" in r.data["note"]


@pytest.mark.parametrize("searched, shown", [
    ("kohli", "Virat Kohli"), ("Virat Kohli", "Virat Kohli"), ("Vir Koh", "Virat Kohli"),
    ("O'Brien", "Kevin O'Brien"), ("de Villiers", "AB de Villiers")])
def test_a_name_that_is_shown_needs_no_note(searched, shown):
    r = call(search([(shown, "India", 500, WORD)]), "resolve_player", name=searched)
    assert r.status == "ok" and "note" not in r.data


@pytest.mark.parametrize("players", [
    [("AC Jayangani", "Sri Lanka", 250, "contains")],                # mid-word: a guess
    [("A Silva", "Sri Lanka", 20, WORD), ("B Silva", "Sri Lanka", 18, WORD)],   # which one?
])
def test_an_uncertain_match_is_never_called_the_same_person(players):
    r = call(search(players), "resolve_player", name="Atapattu")
    assert r.status == "ambiguous" and "same person" not in str(r.data)


def test_team_narrows_or_says_so():
    players = [("Sam Curran", "England", 509, WORD), ("Ben Curran", "Zimbabwe", 83, WORD)]
    r = call(search(players), "resolve_player", name="Curran", team="zimbabwe")
    assert r.status == "ok" and r.data["player"]["name"] == "Ben Curran"
    r = call(search(players), "resolve_player", name="Curran", team="India")
    assert r.status == "not_found" and "India" in r.data["reason"]
    assert len(r.data["candidates"]) == 2


def test_long_candidate_lists_are_cut():
    r = call(search([("P%d Khan" % i, "India", 90, WORD) for i in range(50)]), "resolve_player",
             name="Khan")
    assert r.status == "ambiguous" and r.truncated and len(r.data["candidates"]) == 8


def test_men_and_women_say_the_2027_world_cup_is_the_mens(api):
    r = call(api, "resolve_team", name="India")
    assert r.status == "ok" and r.data["team"]["gender"] == "male"
    teams = [("mumbai-indians-men", "Mumbai Indians", 291), ("mumbai-men", "Mumbai", 65)]
    assert "reason" not in call(search(teams=teams), "resolve_team", name="Mumbai").data


def test_mumbai_asks():
    teams = [("mumbai-indians-men", "Mumbai Indians", 291), ("mumbai-men", "Mumbai", 65)]
    r = call(search(teams=teams), "resolve_team", name="Mumbai")
    assert r.status == "ambiguous"
    assert [t["slug"] for t in r.data["candidates"]] == ["mumbai-men", "mumbai-indians-men"]


@pytest.mark.parametrize("args", [
    {}, {"name": "x"}, {"name": "  "}, {"name": "%%"}, {"name": "K" * 61},
    {"name": "Kohli", "gender": "men"}, {"name": "Kohli", "phase": "death"}])
def test_bad_arguments_never_reach_the_api(args):
    def fail(request):
        raise AssertionError("request sent")
    api = ApiClient(http=httpx.Client(transport=httpx.MockTransport(fail), base_url="http://api"))
    r = TOOLS.call(api, "resolve_player", args)
    assert r.status == "unsupported" and r.data["reason"]


def test_a_legend_from_before_the_data_is_not_found_and_says_so():
    r = call(search([]), "resolve_player", name="Bradman")
    assert r.status == "not_found" and "December 2001" in r.data["reason"]
    assert "Don Bradman" in r.data["reason"]


def test_a_namesake_of_a_legend_is_flagged_not_taken_for_him():
    api = search([("Rohan Gavaskar", "India", 9, WORD)])
    r = call(api, "resolve_player", name="Gavaskar")
    assert r.status == "not_found" and "Sunil Gavaskar" in r.data["reason"]
    assert "Rohan" not in str(r.data)
    r = call(api, "resolve_player", name="Rohan Gavaskar")
    assert r.status == "ok" and "Only 9 matches" in r.data["note"]


@pytest.mark.parametrize("name, full", [
    ("Sir Don Bradman", "Don Bradman"), ("Donald Bradman", "Don Bradman"),
    ("Sir Vivian Richards", "Viv Richards"), ("Sir Garfield Sobers", "Garry Sobers"),
    ("Sunny Gavaskar", "Sunil Gavaskar"), ("S.M. Gavaskar", "Sunil Gavaskar"),
    ("G.R. Viswanath", "Gundappa Viswanath"), ("Heyhoe Flint", "Rachael Heyhoe Flint"),
    ("Kapil", "Kapil Dev"), ("Tiger Pataudi", "Mansoor Ali Khan Pataudi")])
def test_other_forms_of_a_legends_name_are_recognized(name, full):
    r = call(search([]), "resolve_player", name=name)
    assert r.status == "not_found" and full in r.data["reason"]


def test_a_common_surname_is_not_a_legend():
    from cricstat_tools.legends import legend_for
    assert legend_for("Richards") is None and legend_for("Kapil Dev")
    assert legend_for("Hobbs")[0] == "Jack Hobbs"


def test_did_you_mean_names_the_runner_up_unless_it_is_tiny():
    from cricstat_tools.resolvers import did_you_mean
    sam = {"name": "Sam Curran", "team": "England", "matches": 509}
    tom = {"name": "Tom Curran", "team": "England", "matches": 426}
    tiny = {"name": "Rohit Sharma", "team": "Haryana", "matches": 25}
    said = did_you_mean({"player": sam, "alternatives": [tom]})
    assert said == "Did you mean Tom Curran (England)?"
    assert did_you_mean({"player": sam, "alternatives": [tiny]}) is None
    assert did_you_mean({"player": sam, "alternatives": []}) is None
    assert did_you_mean({"candidates": []}) is None


def test_did_you_mean_offers_the_same_side_first():
    from cricstat_tools.resolvers import did_you_mean
    rohit = {"name": "Rohit Sharma", "team": "India", "matches": 792, "gender": "male"}
    deepti = {"name": "Deepti Sharma", "team": "India", "matches": 383, "gender": "female"}
    ishant = {"name": "Ishant Sharma", "team": "India", "matches": 347, "gender": "male"}
    said = did_you_mean({"player": rohit, "alternatives": [deepti, ishant]})
    assert said == "Did you mean Ishant Sharma (India)?"
    # Nobody close enough on the same side: the other one is still offered.
    said = did_you_mean({"player": rohit, "alternatives": [deepti]})
    assert said == "Did you mean Deepti Sharma (India)?"


@pytest.mark.parametrize("others, offered", [
    ([("Deepti Sharma", "female", 383), ("Ishant Sharma", "male", 347)], ["Ishant Sharma"]),
    # Nobody else from the chosen side fits: the other side is still offered.
    ([("Deepti Sharma", "female", 383)], ["Deepti Sharma"]),
])
def test_other_players_come_from_the_chosen_side(others, offered):
    players = [{"player_id": "%08x" % i, "name": n, "full_name": n, "gender": g,
                "main_team": "India", "matches": c, "match": WORD, "years": "2008–2026"}
               for i, (n, g, c) in enumerate([("Rohit Sharma", "male", 792)] + others)]
    api = ApiClient(http=httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(
        200, json={"meta": {"build_id": 1}, "data": {"players": players, "teams": []}})),
        base_url="http://api"))
    r = call(api, "resolve_player", name="Sharma")
    assert r.data["player"]["name"] == "Rohit Sharma"
    assert [a["name"] for a in r.data["alternatives"]] == offered


def test_every_listed_legend_is_found_by_full_name_and_by_surname_only_where_marked():
    from cricstat_tools.legends import LEGENDS, legend_for
    assert len(LEGENDS) == 46
    for full, country, by_surname in LEGENDS:
        assert legend_for(full) == (full, country)
        found = legend_for(full.split()[-1])
        assert (found == (full, country)) if by_surname else found is None


def test_a_modern_player_who_shares_a_first_name_is_not_a_legend():
    from cricstat_tools.legends import legend_for
    for name in ("Imran", "Viv", "Jadeja", "Greg", "Virat Kohli", "Ben Stokes"):
        assert legend_for(name) is None


def test_a_club_with_both_sides_defaults_to_men_and_women_can_still_be_asked_for():
    teams = [("trent-rockets-men", "Trent Rockets", 60),
             ("trent-rockets-women", "Trent Rockets", 55, "female")]
    r = call(search(teams=teams), "resolve_team", name="Trent Rockets")
    assert r.status == "ok" and r.data["team"]["slug"] == "trent-rockets-men"
    assert r.data["alternatives"][0]["slug"] == "trent-rockets-women" and r.data["note"]


# ── A surname that means one player (PHL-41), with names and figures from the real data ──
MARVAN = ("8a686d30", "Marvan Atapattu", "male", "Sri Lanka", 80)
CHAMARI = ("ac56b5a7", "AC Jayangani", "female", "Sri Lanka", 391)
ROMANIAN = ("00000001", "R Athapaththu", "male", "Romania", 7)
STORED = {MARVAN: ("Marvan Atapattu", "MS Atapattu"),
          CHAMARI: ("Chamari Atapattu", "C Athapaththu", "AC Jayangani"),
          ROMANIAN: ("R Athapaththu",)}


def atapattus():
    """A search that, like the real one, finds only the spellings the data holds."""
    def reply(request):
        q, gender = request.url.params["q"].lower(), request.url.params.get("gender")
        rows = [{"player_id": i, "name": n, "full_name": n, "gender": g, "main_team": t,
                 "matches": c, "match": "word starts with", "years": "2002–2026"}
                for i, n, g, t, c in STORED
                if gender in (None, g) and any(
                    all(any(h.startswith(w) for h in s.lower().split()) for w in q.split())
                    for s in STORED[(i, n, g, t, c)])]
        return httpx.Response(200, json={"meta": {"build_id": 1},
                                         "data": {"players": rows, "teams": []}})
    return ApiClient(http=httpx.Client(transport=httpx.MockTransport(reply),
                                       base_url="http://api"))


@pytest.mark.parametrize("args", [
    {"name": "Atapattu"}, {"name": "Athapaththu"}, {"name": " athapaththu "},
    {"name": "Athapaththu", "gender": "male"}, {"name": "Atapattu", "team": "Sri Lanka"}])
def test_the_surname_alone_means_marvan_and_offers_chamari(args):
    from cricstat_tools.resolvers import did_you_mean
    r = call(atapattus(), "resolve_player", **args)
    assert r.status == "ok" and r.data["player"]["player_id"] == MARVAN[0]
    assert did_you_mean(r.data) == "Did you mean Chamari Athapaththu (Sri Lanka)?"
    assert "partial" in r.data["note"] and "80 matches" in r.data["note"]
    assert "famous older player" not in r.data["note"]


@pytest.mark.parametrize("name", ["Marvan Atapattu", "Marvan Athapaththu"])
def test_marvan_by_either_spelling(name):
    r = call(atapattus(), "resolve_player", name=name)
    assert r.status == "ok" and r.data["player"]["player_id"] == MARVAN[0]
    assert r.data["alternatives"] == [] and "partial" in r.data["note"]


@pytest.mark.parametrize("args", [
    {"name": "Chamari Atapattu"}, {"name": "Chamari Athapaththu"},
    {"name": "Athapaththu", "gender": "female"}, {"name": "Atapattu", "gender": "female"}])
def test_chamari_with_no_mention_of_marvan(args):
    r = call(atapattus(), "resolve_player", **args)
    assert r.status == "ok" and r.data["player"]["player_id"] == CHAMARI[0]
    assert r.data["alternatives"] == [] and "Marvan" not in r.data["note"]


def test_the_surname_with_another_team_is_that_teams_player():
    r = call(atapattus(), "resolve_player", name="Athapaththu", team="Romania")
    assert r.status == "ok" and r.data["player"]["player_id"] == ROMANIAN[0]
    assert r.data["alternatives"] == []


# ── Misspelled names (PHL-62), with names and figures from the real data ──
CLOSE = "close spelling"


def test_a_clear_misspelling_is_answered_and_says_who_was_assumed():
    api = search([("Jasprit Bumrah", "India", 407, CLOSE), ("Sachin Bhudia", "Uganda", 77, CLOSE)])
    r = call(api, "resolve_player", name="Bhumra")
    assert r.status == "ok" and r.data["player"]["name"] == "Jasprit Bumrah"
    assert "took the name as Jasprit Bumrah" in r.data["note"]
    assert "same person" not in r.data["note"]


@pytest.mark.parametrize("name, players", [
    ("python", [("Yusuf Pathan", 287), ("Irfan Pathan", 259)]),      # no clear one
    ("india", [("Indika Batuwitarachchi", 2)]),                      # only one, but hardly known
])
def test_a_weak_guess_is_asked_about(name, players):
    api = search([(n, "India", m, CLOSE) for n, m in players])
    r = call(api, "resolve_player", name=name)
    assert r.status == "ambiguous" and "give no figures yet" in r.data["reason"]


@pytest.mark.parametrize("name", ["gavasker", "Gavaskr"])
def test_a_misspelled_old_player_is_not_swapped_for_a_namesake(name):
    r = call(search([("Rohan Gavaskar", "India", 11, CLOSE)]), "resolve_player", name=name)
    assert r.status == "not_found" and "Sunil Gavaskar" in r.data["reason"]


def test_a_misspelled_old_player_who_finds_nobody_is_still_explained():
    r = call(search([]), "resolve_player", name="sunil gavasker")
    assert r.status == "not_found" and "Sunil Gavaskar" in r.data["reason"]


@pytest.mark.parametrize("name", ["atapatu", "Athapathu"])
def test_a_misspelled_shared_surname_still_means_the_man(name):
    asked = []

    def reply(request):
        q = request.url.params["q"]
        asked.append(q)
        return httpx.Response(200, json={"meta": {"build_id": 1}, "data": {"players": [
            {"player_id": "00000001", "name": q, "full_name": q, "match": "exact", "gender": "male",
             "main_team": "Sri Lanka", "matches": 270, "years": "2008–2026"}]}})

    http = httpx.Client(transport=httpx.MockTransport(reply), base_url="http://cricstat")
    r = call(ApiClient(http=http), "resolve_player", name=name)
    assert r.status == "ok" and asked[0] == "Marvan Atapattu"


def test_a_listed_country_finds_the_player_and_says_what_is_missing():
    row = {"player_id": "5f547c8b", "name": "Rashid Khan", "full_name": "Rashid Khan",
           "gender": "male", "main_team": "Afghanistan", "matches": 411, "match": "exact",
           "coverage_note": "Afghanistan men's matches are not in the data.", "years": "2016–2026"}
    api = ApiClient(http=httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(
        200, json={"meta": {"build_id": 1}, "data": {"players": [row], "teams": []}})),
        base_url="http://cricstat"))
    r = call(api, "resolve_player", name="Rashid Khan", team="Afghanistan")
    assert r.status == "ok" and r.data["player"]["team"] == "Afghanistan"
    assert "Afghanistan men's matches are not in the data." in r.data["note"]
