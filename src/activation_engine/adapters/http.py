"""Minimal JSON-over-HTTP helper shared by the adapters (standard library only)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

Opener = Callable[[urllib.request.Request], Any]


def default_opener(request: urllib.request.Request) -> Any:
    return urllib.request.urlopen(request, timeout=30)


@dataclass(frozen=True)
class Response:
    status: int | None
    body: str = ""
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.status is not None and 200 <= self.status < 300 and self.status != 207


def send_json(
    method: str,
    url: str,
    body: Any,
    headers: Mapping[str, str],
    opener: Opener | None = None,
    raw: bytes | None = None,
) -> Response:
    """Send one request. HTTP and network errors are returned, never raised."""
    request = urllib.request.Request(
        url,
        data=raw if raw is not None else json.dumps(body).encode(),
        method=method,
        headers={"Content-Type": "application/json", "Accept": "application/json", **headers},
    )
    try:
        with (opener or default_opener)(request) as response:
            text = response.read().decode(errors="replace") if hasattr(response, "read") else ""
            return Response(response.status, text[:2000])
    except urllib.error.HTTPError as exc:
        return Response(exc.code, error=exc.read().decode(errors="replace")[:500])
    except urllib.error.URLError as exc:
        return Response(None, error=str(exc.reason))
