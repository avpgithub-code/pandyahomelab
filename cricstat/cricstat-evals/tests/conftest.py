"""Frozen-data tests use a snapshot of cricstat-api's fixture databases. No network, no model."""
import importlib.util
import shutil
from pathlib import Path

import pytest

from cricstat_evals import snapshot

API_TESTS = Path(__file__).resolve().parents[2] / "cricstat-api" / "tests"


def _load(filename):
    spec = importlib.util.spec_from_file_location("cricstat_api_" + filename, API_TESTS / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_api = _load("conftest.py")             # first: it also puts cricstat-api on sys.path
_forecast = _load("test_forecast.py")
home, client, forecast_db = _api.home, _api.client, _forecast.forecast_db


@pytest.fixture(scope="module")
def source(home, forecast_db, tmp_path_factory):
    """Both databases side by side, as on the NAS, with the same data date."""
    import sqlite3
    folder = tmp_path_factory.mktemp("db")
    shutil.copy(home / "data" / "db" / "cricstat.sqlite", folder)
    shutil.copy(forecast_db, folder / "forecast.sqlite")
    db = sqlite3.connect(folder / "cricstat.sqlite")
    as_of, = db.execute("SELECT data_as_of FROM build_info ORDER BY build_id DESC").fetchone()
    db.close()
    db = sqlite3.connect(folder / "forecast.sqlite")
    db.execute("UPDATE forecast_runs SET data_as_of = ?", (as_of,))
    db.commit()
    db.close()
    return folder


@pytest.fixture(scope="module")
def snap(source, tmp_path_factory):
    return snapshot.create(source, tmp_path_factory.mktemp("snapshots"))
