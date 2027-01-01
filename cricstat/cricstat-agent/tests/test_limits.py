"""The limits for a public page. No network."""
# ruff: noqa: F811 - the imported fixtures are named again by the tests that use them
from datetime import UTC, datetime

import pytest
from test_service import PAID, client, home, make, refuse, web  # noqa: F401 - fixtures

from cricstat_agent import limits
from cricstat_agent.providers import ModelError, Prices, Usage
from cricstat_agent.spending import CapReached

ONE = Prices(input=1, output=1, cache_read=1, cache_write=1)
ME = {"cf-connecting-ip": "203.0.113.7"}
PROXIED = {"AGENT_PROXY": "testclient"}        # the test client stands for the web server


class Clock:
    def __init__(self):
        self.t = datetime(2027, 1, 31, 22, 0, tzinfo=UTC)

    def __call__(self):
        return self.t


def ask(http, headers=ME):
    return http.post("/v1/ask", json={"question": "a"}, headers=headers)


def test_a_visitor_has_so_many_questions_a_day(make):
    clock = Clock()
    service, script = make(*[refuse()] * 4, now=clock, AGENT_VISITOR_DAILY="2", **PROXIED)
    http = web(service)[1]
    assert [ask(http).json()["remaining_today"] for _ in range(2)] == [1, 0]
    over = ask(http)
    assert over.status_code == 429 and over.headers["retry-after"] == "7201"
    assert len(script.systems) == 2
    assert http.get("/v1/quota", headers=ME).json() == {
        "remaining_today": 0, "closed_today": False, "limit_today": 2,
        "resets_at": "2027-02-01T00:00:00Z"}
    other = {"cf-connecting-ip": "203.0.113.8"}
    assert ask(http, other).json()["remaining_today"] == 1
    clock.t = datetime(2027, 2, 1, tzinfo=UTC)
    assert ask(http).json()["remaining_today"] == 1


def test_a_failure_costs_the_visitor_nothing(make):
    service, _ = make(ModelError("HTTP 500", billed=False), **PROXIED)
    app, http = web(service)
    assert ask(http).status_code == 502
    with app.state.busy.on("a" * 32), app.state.busy.on("b" * 32):
        assert ask(http).status_code == 503
    assert http.get("/v1/quota", headers=ME).json()["remaining_today"] == 20


def test_questions_being_answered_count_against_the_limit(tmp_path):
    visitors = limits.Visitors(tmp_path / "v.sqlite", 1)
    with visitors.question("203.0.113.7"):
        with pytest.raises(limits.TooMany), visitors.question("203.0.113.7"):
            pass
    assert visitors.left("203.0.113.7") == 0


def test_only_the_web_server_says_who_is_asking(make):
    service, _ = make(refuse(), refuse(), AGENT_VISITOR_DAILY="1")
    http = web(service)[1]
    assert [ask(http).json()["remaining_today"] for _ in range(2)] == [None, None]


def test_no_address_is_kept_and_yesterday_is_deleted(tmp_path):
    clock = Clock()
    visitors = limits.Visitors(tmp_path / "v.sqlite", 5, clock)
    with visitors.question("203.0.113.7"):
        pass
    assert b"203.0.113.7" not in (tmp_path / "v.sqlite").read_bytes()
    assert (tmp_path / "v.sqlite").stat().st_mode & 0o077 == 0
    clock.t = datetime(2027, 2, 1, tzinfo=UTC)
    limits.Visitors(tmp_path / "v.sqlite", 5, clock)
    assert visitors._db.execute("SELECT COUNT(*) FROM asked").fetchone() == (0,)


def test_addresses_counted_as_one():
    assert limits.network("2001:db8::1") == limits.network("2001:db8::ffff:2")
    assert limits.network("::ffff:203.0.113.7") == "203.0.113.7"
    assert limits.network("nonsense") == limits.network("") == "unknown"


def test_the_day_cap_stops_everyone_until_midnight(make):
    service, _ = make(AGENT_DAILY_CAP_USD="0.000001", **PAID)
    r = ask(web(service)[1], {})
    assert r.status_code == 429 and "tomorrow" in r.json()["detail"] and r.headers["retry-after"]


def test_the_quota_says_when_the_day_cap_has_closed_ask(make):
    clock = Clock()
    service, _ = make(now=clock, AGENT_DAILY_CAP_USD="0.000001", **PAID, **PROXIED)
    http = web(service)[1]
    assert http.get("/v1/quota", headers=ME).json()["closed_today"] is False
    assert ask(http).status_code == 429
    for who in (ME, {"cf-connecting-ip": "203.0.113.8"}):   # closed to every visitor
        quota = http.get("/v1/quota", headers=who).json()
        assert quota["closed_today"] is True and quota["remaining_today"] == 0
    clock.t = datetime(2027, 2, 1, tzinfo=UTC)
    quota = http.get("/v1/quota", headers=ME).json()
    assert quota["closed_today"] is False and quota["remaining_today"] == 20


def test_a_request_stopped_by_one_cap_is_not_counted_in_another(tmp_path):
    day = limits.DailyLedger(tmp_path, 1.0)
    month = limits.MonthlyLedger(tmp_path, 0.5)
    with pytest.raises(CapReached) as stopped:
        limits.Caps(day, month).reserve(0.9)
    assert not isinstance(stopped.value, limits.DayCapReached)
    day.reserve(1.0)                                     # the whole day is still there
    with pytest.raises(limits.DayCapReached):
        limits.Caps(day, month).reserve(0.1)


def test_both_caps_get_the_real_cost(tmp_path):
    day, month = limits.DailyLedger(tmp_path, 1.0), limits.MonthlyLedger(tmp_path, 1.0)
    caps = limits.Caps(day, month)
    assert caps.settle(caps.reserve(0.9), Usage(input=100_000), ONE) == pytest.approx(0.1)
    day.reserve(0.85)
    month.reserve(0.85)


def test_switched_off(make, tmp_path):
    service, script = make(refuse())
    http = web(service)[1]
    (tmp_path / "off").touch()
    assert ask(http).status_code == 503 and script.systems == []
    health = http.get("/v1/health")
    assert health.status_code == 200 and health.json()["off"] is True
    (tmp_path / "off").unlink()
    assert ask(http).status_code == 200
