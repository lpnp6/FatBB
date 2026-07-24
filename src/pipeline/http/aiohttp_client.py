from __future__ import annotations

import asyncio

from ..interfaces import HttpClient
from ..model import HttpError, HttpResponse


class AiohttpClient(HttpClient):
    def __init__(
        self,
        user_agent: str = "FatBB-Research/1.0",
        timeout_seconds: float = 30.0,
        *,
        use_env_proxy: bool = True,
    ) -> None:
        self._user_agent = user_agent
        self._timeout_seconds = timeout_seconds
        self._use_env_proxy = use_env_proxy
        self._session = None

    async def fetch(self, url: str) -> HttpResponse:
        try:
            import aiohttp
        except ImportError as exc:  # permits importing the project without crawl extras installed
            raise RuntimeError("Install aiohttp to use AiohttpClient") from exc
        if self._session is None or self._session.closed:
            # Reuse one session so connection pooling works across a crawl.
            timeout = aiohttp.ClientTimeout(total=self._timeout_seconds)
            # ``aiohttp`` ignores proxy environment variables unless trust_env is enabled.
            self._session = aiohttp.ClientSession(
                timeout=timeout,
                headers={"User-Agent": self._user_agent},
                trust_env=self._use_env_proxy,
            )
        try:
            async with self._session.get(url, allow_redirects=True) as response:
                # Replacement preserves the crawl when a page has invalid text encoding.
                body = await response.text(errors="replace")
                if response.status >= 400:
                    # Normalize unsuccessful HTTP responses into the pipeline's error type.
                    raise HttpError(str(response.url), f"HTTP {response.status}", status=response.status)
                return HttpResponse(response.status, str(response.url), body, dict(response.headers))
        except HttpError:
            raise
        except asyncio.TimeoutError as exc:
            # Timeouts are transient fetch failures, so the rate-limit wrapper can retry them.
            raise HttpError(url, f"request timed out after {self._timeout_seconds:g} seconds") from exc
        except aiohttp.ClientError as exc:
            raise HttpError(url, str(exc)) from exc

    async def close(self) -> None:
        if self._session is not None:
            # The session owns pooled connections and must be closed explicitly.
            await self._session.close()
