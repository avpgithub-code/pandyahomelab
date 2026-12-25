"""The tools run against the real cricstat-api, in-process, on that service's own fixture DB (a few
Cricsheet-format matches built by cricstat-pipeline). No network."""
import importlib.util
from pathlib import Path

import pytest

from cricstat_tools import ApiClient

API_TESTS = Path(__file__).resolve().parents[2] / "cricstat-api" / "tests"


def _load(filename):
    spec = importlib.util.spec_from_file_location("cricstat_api_" + filename, API_TESTS / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_api = _load("conftest.py")             # first: it also puts cricstat-api on sys.path
_forecast = _load("test_forecast.py")
_scorecard = _load("test_scorecard.py")
_finals = _load("test_finals.py")

home, client = _api.home, _api.client
forecast_db, fclient = _forecast.forecast_db, _forecast.fclient

cards = _scorecard.cards                # matches that end in every way the data has
cups = _finals.cups                     # World Cup finals and look-alikes


@pytest.fixture
def api(client):
    return ApiClient(http=client)


@pytest.fixture
def fapi(client, fclient):
    """The same API with a small forecast database: two forecasts, four rated teams. `client` is
    asked for first so that it is created without that database."""
    return ApiClient(http=fclient)
