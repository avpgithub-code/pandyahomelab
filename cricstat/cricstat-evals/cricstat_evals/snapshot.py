"""Frozen data: a copy of the databases that every model is tested against.

The live files are replaced whole by the daily jobs, never edited (F3 §8), so copying from one open
file gives one consistent build."""
import hashlib
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

FILES = ("cricstat.sqlite", "forecast.sqlite")
MANIFEST = "manifest.json"
API = Path(__file__).resolve().parents[2] / "cricstat-api"


class SnapshotError(Exception):
    pass


def _copy(src: Path, dst: Path) -> str:
    digest = hashlib.sha256()
    with src.open("rb") as i, dst.open("xb") as o:
        while chunk := i.read(1 << 20):
            digest.update(chunk)
            o.write(chunk)
    dst.chmod(0o444)
    return digest.hexdigest()


def _sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def create(source: Path, parent: Path) -> Path:
    """Copy the databases in `source` to a new folder under `parent`, named after the build."""
    source, parent = Path(source), Path(parent)
    parent.mkdir(parents=True, exist_ok=True)
    work = parent / (".partial-%d" % os.getpid())
    work.mkdir()
    try:
        files = {n: _copy(source / n, work / n) for n in FILES}
        with connect(work) as db:
            build, as_of = db.execute("SELECT build_id, data_as_of FROM build_info "
                                      "WHERE status = 'success' ORDER BY build_id DESC").fetchone()
            run = db.execute("SELECT forecast_id, data_as_of, build_id FROM forecast.forecast_runs "
                             "ORDER BY forecast_id DESC").fetchone()
        if run is None or run[1] != as_of:
            raise SnapshotError("the forecast and the statistics are from different data: %s, %s. "
                                "Try again after the daily jobs." % (run and run[1], as_of))
        name = "%s-b%d-f%d" % (as_of, build, run[0])
        manifest = {"name": name, "data_as_of": as_of, "build_id": build, "forecast_id": run[0],
                    "created_at": datetime.now(UTC).isoformat(timespec="seconds"), "sha256": files}
        (work / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n")
        target = parent / name
        if target.exists():
            raise SnapshotError("%s already exists" % target)
        work.rename(target)
        return target
    finally:
        if work.exists():
            for f in work.iterdir():
                f.unlink()
            work.rmdir()


def manifest(folder: Path) -> dict:
    try:
        return json.loads((Path(folder) / MANIFEST).read_text())
    except FileNotFoundError:
        raise SnapshotError("%s is not a snapshot" % folder) from None


def verify(folder: Path) -> dict:
    """The manifest, if every file still matches its checksum."""
    m = manifest(folder)
    for name, digest in m["sha256"].items():
        if _sha256(Path(folder) / name) != digest:
            raise SnapshotError("%s has changed since the snapshot was made" % name)
    return m


@contextmanager
def connect(folder: Path):
    """Read-only. Statistics tables by name; the predictor's as forecast.<table>."""
    stats, forecast = (Path(folder).resolve() / n for n in FILES)
    db = sqlite3.connect("%s?mode=ro&immutable=1" % stats.as_uri(), uri=True)
    try:
        db.execute("ATTACH ? AS forecast", ("%s?mode=ro&immutable=1" % forecast.as_uri(),))
        yield db
    finally:
        db.close()


@contextmanager
def api(folder: Path):
    """The real cricstat-api over the snapshot, in this process: an ApiClient for cricstat-tools."""
    import sys
    if str(API) not in sys.path:
        sys.path.insert(0, str(API))
    from cricstat_tools import ApiClient
    from fastapi.testclient import TestClient
    from presentation_logic.api.app import create_app
    from shared.config import Config

    cfg = Config()
    cfg.SERVING_DB, cfg.FORECAST_DB = (str(Path(folder).resolve() / n) for n in FILES)
    with TestClient(create_app(cfg)) as http:
        yield ApiClient(http=http)
