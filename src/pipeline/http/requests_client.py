from __future__ import annotations

import asyncio
from functools import partial

from ..interfaces import HttpClient
from ..model import HttpError, HttpResponse


class RequestsClient(HttpClient):
    def __init__(self, user_agent: str = "FatBB-Research/1.0", timeout_seconds: float = 30.0) -> None:
        self._user_agent = user_agent
        self._timeout_seconds = timeout_seconds

    async def fetch(self, url: str) -> HttpResponse:
        try:
            import requests
        except ImportError as exc:
            raise RuntimeError("Install requests to use RequestsClient") from exc
        # ``requests`` is blocking, so execute it outside the event-loop thread.
        request = partial(requests.get, url, headers={"User-Agent": self._user_agent}, timeout=self._timeout_seconds)
        try:
            response = await asyncio.get_running_loop().run_in_executor(None, request)
        except requests.RequestException as exc:
            raise HttpError(url, str(exc)) from exc
        if response.status_code >= 400:
            # Keep error handling consistent with the asynchronous client.
            raise HttpError(response.url, f"HTTP {response.status_code}", status=response.status_code)
        return HttpResponse(response.status_code, response.url, response.text, dict(response.headers))
