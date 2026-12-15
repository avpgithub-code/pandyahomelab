"""The tools run against the real cricstat-api, in-process, on that service's own fixture DB (a few
Cricsheet-format matches built by cricstat-pipeline). No network."""
import importlib.util
from pathlib import Path

import pytest

from cricstat_tools import ApiClient

_path = Path(__file__).resolve().parents[2] / "cricstat-api" / "tests" / "conftest.py"
_spec = importlib.util.spec_from_file_location("cricstat_api_fixtures", _path)
_api = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_api)          # also puts cricstat-api on sys.path

home = _api.home
client = _api.client


@pytest.fixture
def api(client):
    return ApiClient(http=client)
