from __future__ import annotations

import asyncio
import logging
import random
import time
from urllib.parse import urlparse

from ..interfaces import HttpClient
from ..model import HttpError, HttpResponse, MaxRetriesExceeded, RatePolicy


logger = logging.getLogger(__name__)


class RateLimitedClient(HttpClient):
    """Decorator adding host-local concurrency limits, pacing, and retry/backoff."""

    def __init__(self, inner: HttpClient, policy: RatePolicy) -> None:
        self._inner = inner
        self._policy = policy
        self._semaphores: dict[str, asyncio.Semaphore] = {}
        self._last_request: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def fetch(self, url: str) -> HttpResponse:
        # Rate limits apply per origin, so unrelated sites do not block one another.
        host = urlparse(url).hostname or "default"
        semaphore = self._semaphores.setdefault(host, asyncio.Semaphore(self._policy.concurrency_for(host)))
        async with semaphore:
            await self._pace(host)
            last_error: HttpError | None = None
            for attempt in range(self._policy.max_retries):
                try:
                    return await self._inner.fetch(url)
                except HttpError as exc:
                    last_error = exc
                    if attempt + 1 < self._policy.max_retries:
                        # Exponential backoff plus jitter avoids synchronized retry bursts.
                        logger.warning(
                            "Request failed (%d/%d); retrying %s: %s",
                            attempt + 1,
                            self._policy.max_retries,
                            url,
                            exc,
                        )
                        await asyncio.sleep(self._policy.backoff_base * (2**attempt) + random.uniform(0, 0.25))
            raise MaxRetriesExceeded(url, f"failed after {self._policy.max_retries} attempts: {last_error}")

    async def _pace(self, host: str) -> None:
        # Serialize timestamp updates; otherwise concurrent tasks could bypass the delay.
        lock = self._locks.setdefault(host, asyncio.Lock())
        async with lock:
            now = time.monotonic()
            wait = self._policy.delay_for(host) - (now - self._last_request.get(host, 0.0))
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_request[host] = time.monotonic()

    async def close(self) -> None:
        # Decorators do not own resources themselves; forward cleanup to the transport.
        close = getattr(self._inner, "close", None)
        if close is not None:
            await close()
