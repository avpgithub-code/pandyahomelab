"""F5 contract: envelope, caching, problem+json errors, GET-only, schema served."""
import re

import pytest

from tests.conftest import CRICSTAT, pid

KOHLI = pid("V Kohli")


def test_health(client):
    r = client.get("/v1/health")
    assert r.status_code == 200 and r.json()["status"] == "ok" and r.json()["build_id"] == 1


def test_envelope_carries_provenance(client):
    r = client.get("/v1/players/%s/career?scope=ODI" % KOHLI)
    assert r.status_code == 200
    meta = r.json()["meta"]
    assert meta["build_id"] == 1 and meta["data_as_of"] == "2025-01-10"
    assert meta["filters"] == {"scope": "ODI"}
    assert "Open Data Commons Attribution License 1.0" in meta["attribution"]
    assert "Afghanistan" in meta["coverage"]
    assert "dismissals" in meta["metrics"]["average"]          # from semantic_catalog


def test_etag_and_cache_headers(client):
    r = client.get("/v1/meta/scopes")
    assert r.headers["etag"] == '"1"'
    assert r.headers["cache-control"] == "public, max-age=300, stale-while-revalidate=3600"
    again = client.get("/v1/meta/scopes", headers={"If-None-Match": '"1"'})
    assert again.status_code == 304 and again.content == b""


def _problem(r, status):
    assert r.status_code == status
    assert r.headers["content-type"].startswith("application/problem+json")
    body = r.json()
    assert body["status"] == status and body["title"] and body["detail"]
    return body


def test_errors_are_problem_json(client):
    _problem(client.get("/v1/players/ffffffff"), 404)
    _problem(client.get("/v1/teams/nowhere-men"), 404)
    assert "unknown scope" in _problem(client.get("/v1/players/%s/career?scope=XYZ" % KOHLI),
                                       400)["detail"]
    _problem(client.get("/v1/players/%s/phases?scope=TEST" % KOHLI), 422)
    _problem(client.get("/v1/players/%s/innings?from=yesterday" % KOHLI), 400)
    _problem(client.get("/v1/players/%s/innings?limit=101" % KOHLI), 400)
    _problem(client.get("/v1/players/%s/innings?limit=abc" % KOHLI), 400)
    _problem(client.get("/v1/search?q=x"), 400)
    _problem(client.get("/v1/no-such-endpoint"), 404)


def test_get_only(client):
    assert client.post("/v1/players/%s" % KOHLI).status_code == 405
    assert client.delete("/v1/teams/india-men").status_code == 405


def test_openapi_served_without_cdn_pages(client):
    assert client.get("/openapi.json").json()["info"]["title"] == "cricstat API"
    assert client.get("/docs").status_code == 404


def test_no_db_gives_503(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from presentation_logic.api.app import create_app
    from shared.config import Config

    monkeypatch.setenv("CRICSTAT_HOME", str(tmp_path))
    with TestClient(create_app(Config())) as c:
        assert c.get("/v1/health").status_code == 503
        _problem(c.get("/v1/meta/scopes"), 503)


def test_unsupported_filters_are_errors(client):
    for url in ("/v1/leaderboards/bowling?scope=ODI&venue=x", "/v1/teams/india-men?scope=ODI",
                "/v1/players/%s/career?scope=ODI&from=2020" % KOHLI, "/v1/meta/scopes?_=1"):
        assert "unsupported filter" in _problem(client.get(url), 400)["detail"]
    detail = client.get("/v1/players/%s/career?from=2020" % KOHLI).json()["detail"]
    assert detail == "unsupported filter from; this endpoint takes scope"


def test_blank_filters_are_not_reported_as_applied(client):
    assert client.get("/v1/matches?team=&scope=ODI").json()["meta"]["filters"] == {"scope": "ODI"}


def test_pages_ignore_tracking_parameters(client):
    page = "/pages/countries/india-men/"        # 503 in these tests: the page files aren't there
    assert client.get(page + "?utm_source=x&fbclid=y").status_code == client.get(page).status_code


# Each call the site's pages make, with every filter they can add (read from cricstat/web/assets).
PAGE_CALLS = [
    "/v1/status", "/v1/meta/scopes", "/v1/meta/competitions?featured=true",
    "/v1/search?type=player&limit=12&q=kohli", "/v1/players/{p}",
    "/v1/players/{p}/career?scope=ALL", "/v1/players/{p}/years?scope=ODI",
    "/v1/players/{p}/phases?scope=T20I", "/v1/players/{p}/splits?by=opponent&scope=ODI",
    "/v1/teams?type=international&gender=male", "/v1/teams/india-men/years?scope=ODI",
    "/v1/teams/india-men/record?scope=ODI&from=2024-01-01&to=2025-12-31",
    "/v1/teams/india-men/results?scope=ODI&limit=5&from=2024-01-01&to=2025-12-31",
    "/v1/teams/india-men/head-to-head?scope=ODI&opponent=australia-men",
    "/v1/teams/india-men/home-away?scope=ODI",
    "/v1/teams/india-men/top-players?metric=runs&scope=ODI&from=2024-01-01&to=2025-12-31&limit=2",
    "/v1/records/teams?type=international&scope=ODI&from=2024-01-01",
    "/v1/matches?team=india-men&scope=ODI&limit=16",
    "/v1/matches?scope=ODI&gender=male&limit=100",
    "/v1/leaderboards/batting?scope=ODI&from=2024&to=2024-12-31&limit=5&gender=male",
]
FORECAST_CALLS = [
    "/v1/forecasts/wc-2027/latest", "/v1/forecasts/wc-2027/fixtures",
    "/v1/forecasts/wc-2027/history?team=india-men", "/v1/ratings?scope=ODI&gender=male",
    "/v1/ratings/india-men/history?scope=ODI", "/v1/models/predictor/backtest"]


@pytest.mark.parametrize("url", PAGE_CALLS)
def test_calls_the_pages_make_still_work(client, url):
    r = client.get(url.format(p=KOHLI))
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("url", FORECAST_CALLS)
def test_forecast_calls_keep_their_filters(client, url):
    assert client.get(url).status_code == 503              # no forecast file here, but no 400


def test_no_page_uses_an_endpoint_missing_from_these_lists():
    """A page that starts calling something new must be added above, so its filters get checked."""
    def shape(path):                       # /v1/teams/india-men/record?... → teams/record
        parts = path.split("?")[0].strip("/").split("/")[1:]
        fixed = [x for x in parts if re.fullmatch(r"[a-z]+(-[a-z]+)?", x) and x != "india-men"
                 and x not in ("batting", "bowling")]
        return "/".join(fixed)
    listed = {shape(u.replace("{p}", "X1")) for u in PAGE_CALLS + FORECAST_CALLS}
    used = set()
    for js in (CRICSTAT / "web" / "assets").glob("*.js"):
        for call in re.findall(r'api\(("/v1/[^;]*)', js.read_text(encoding="utf-8")):
            pieces = re.findall(r'"([^"]*)"', call.split(")")[0])
            used.add(shape("X1".join(pieces)))
    assert used and used - listed == set()
