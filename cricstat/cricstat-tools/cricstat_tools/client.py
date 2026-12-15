"""HTTP client for cricstat-api: one GET, the F5 envelope back, problems as ToolError."""
import os
from typing import Any, NamedTuple, Optional

import httpx

from cricstat_tools.result import ToolError

DEFAULT_URL = "http://cricstat-api:8000"     # container name on cricstat-network
DEFAULT_TIMEOUT = 12.0                       # the API gives up on a query at 10 s


class Envelope(NamedTuple):
    data: Any
    meta: dict


class ApiClient:
    """Settings: CRICSTAT_API_URL and CRICSTAT_API_TIMEOUT (seconds). `http` takes a ready-made
    httpx client, such as FastAPI's TestClient."""

    def __init__(self, http: Optional[httpx.Client] = None):
        self._http = http or httpx.Client(
            base_url=os.getenv("CRICSTAT_API_URL", DEFAULT_URL),
            timeout=float(os.getenv("CRICSTAT_API_TIMEOUT", DEFAULT_TIMEOUT)))

    def close(self) -> None:
        self._http.close()

    def get(self, path: str, **params: Any) -> Envelope:
        """Parameters that are None are not sent. A 503 or a failed connection is tried twice:
        a slow first query often succeeds once the database is in the disk cache."""
        params = {k: v for k, v in params.items() if v is not None}
        try:
            return self._get(path, params)
        except _Retry:
            try:
                return self._get(path, params)
            except _Retry as e:
                raise ToolError("unavailable", str(e)) from e

    def _get(self, path: str, params: dict) -> Envelope:
        try:
            r = self._http.get(path, params=params)
        except httpx.TransportError as e:
            raise _Retry("The statistics service did not answer.") from e
        try:
            body = r.json()
        except ValueError:
            body = None
        body = body if isinstance(body, dict) else {}
        if r.status_code == 200 and "data" in body and "meta" in body:
            return Envelope(body["data"], body["meta"])
        detail = body.get("detail")
        if r.status_code == 503:
            raise _Retry(detail or "The statistics service is unavailable.")
        if r.status_code == 404:
            raise ToolError("not_found", detail or "Not found.")
        if r.status_code in (400, 422):
            raise ToolError("unsupported", detail or "The statistics service can't answer this.")
        if r.status_code == 429:
            raise ToolError("unavailable", "Too many requests; try again shortly.")
        raise ToolError("unavailable", "The statistics service gave an unexpected answer (%d)."
                        % r.status_code)


class _Retry(Exception):
    pass
