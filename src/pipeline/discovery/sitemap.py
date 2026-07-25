from __future__ import annotations

import gzip
from collections.abc import AsyncIterator, Callable, Sequence
from typing import Any
from xml.etree import ElementTree

from ..interfaces import HttpClient, UrlDiscovery
from ..model import HttpError


class SitemapDiscovery(UrlDiscovery):
    """Read sitemap indexes recursively and yield URLs from relevant URL sets."""

    def __init__(
        self,
        sitemap_urls: str | Sequence[str],
        http: HttpClient,
        *,
        include_sitemap: Callable[[str], bool] | None = None,
        include_url: Callable[[str], bool] | None = None,
        should_save_url: Callable[[str], bool] | None = None,
        max_sitemaps: int | None = None,
    ) -> None:
        self._sitemap_urls = (sitemap_urls,) if isinstance(sitemap_urls, str) else tuple(sitemap_urls)
        self._http = http
        self._include_sitemap = include_sitemap or (lambda _: True)
        self._include_url = include_url or (lambda _: True)
        self._should_save_url = should_save_url or (lambda _: True)
        self._max_sitemaps = max_sitemaps
        self._pending = list(reversed(self._sitemap_urls))
        self._completed: set[str] = set()
        self._yielded: set[str] = set()
        self._active_sitemap: str | None = None

    async def discover(self) -> AsyncIterator[str]:
        # Treat nested sitemap indexes as a worklist instead of assuming one level.
        while self._pending and (
            self._max_sitemaps is None or len(self._completed) < self._max_sitemaps
        ):
            sitemap = self._pending.pop()
            if sitemap in self._completed:
                continue
            self._active_sitemap = sitemap
            try:
                response = await self._http.fetch(sitemap)
            except HttpError:
                # Skip this sitemap after retries and continue with other pending files.
                self._active_sitemap = None
                continue
            # Some sitemaps are stored as raw .xml.gz files (e.g. xiachufang.com)
            # without a Content-Encoding header.  aiohttp does not decompress
            # these automatically, so we handle gzip ourselves.
            body = response.html
            if response.raw and response.raw[:2] == b"\x1f\x8b":
                try:
                    body = gzip.decompress(response.raw).decode("utf-8", errors="replace")
                except gzip.BadGzipFile:
                    pass  # fall through to the original html
            try:
                root = ElementTree.fromstring(body)
            except ElementTree.ParseError:
                # A malformed sitemap must not prevent discovery from the rest of the worklist.
                self._active_sitemap = None
                continue
            # XML namespaces vary by sitemap producer; compare only the local tag name.
            is_index = root.tag.rsplit("}", 1)[-1] == "sitemapindex"
            for loc in root.iterfind(".//{*}loc"):
                if not loc.text:
                    continue
                url = loc.text.strip()
                if is_index:
                    if self._include_sitemap(url):
                        self._pending.append(url)
                elif self._include_url(url) and url not in self._yielded:
                    # A URL can occur in multiple sitemap files, but consumers see it once.
                    self._yielded.add(url)
                    yield url
            self._completed.add(sitemap)
            self._active_sitemap = None

    def should_save(self, url: str) -> bool:
        return self._should_save_url(url)

    def checkpoint_state(self) -> dict[str, Any]:
        return {
            "pending": self._pending,
            "completed": sorted(self._completed),
            "yielded": sorted(self._yielded),
            "active_sitemap": self._active_sitemap,
        }

    def restore_state(self, state: dict[str, Any]) -> None:
        pending = state.get("pending")
        completed = state.get("completed")
        yielded = state.get("yielded")
        active = state.get("active_sitemap")
        if not isinstance(pending, list) or not isinstance(completed, list) or not isinstance(yielded, list):
            return
        self._pending = [url for url in pending if isinstance(url, str)]
        self._completed = {url for url in completed if isinstance(url, str)}
        self._yielded = {url for url in yielded if isinstance(url, str)}
        if isinstance(active, str) and active not in self._completed:
            # A checkpoint can be written while this sitemap generator is paused
            # at a yielded URL. Reparse it after restart rather than lose its tail.
            self._pending.append(active)
        # Seed sitemap URLs added since the last checkpoint must be injected
        # back into the worklist so new sources are not silently ignored.
        for url in self._sitemap_urls:
            if url not in self._completed and url not in self._pending:
                self._pending.append(url)
        self._active_sitemap = None
