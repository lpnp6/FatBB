"""Bounded same-site HTML link expansion for URL discoveries."""

from __future__ import annotations

import re
from collections import deque
from collections.abc import AsyncIterator
from html.parser import HTMLParser
import logging
from typing import Any
from urllib.parse import urljoin, urlsplit, urlunsplit

from ..interfaces import UrlDiscovery


logger = logging.getLogger(__name__)


_DIRECTORY_SEGMENTS = frozenset({"author", "authors", "category", "categories", "search", "tag", "tags"})
_STATIC_SUFFIXES = frozenset({
    ".7z", ".avi", ".css", ".csv", ".doc", ".docx", ".gif", ".gz", ".ico", ".jpeg",
    ".jpg", ".js", ".m4a", ".mov", ".mp3", ".mp4", ".pdf", ".png", ".rar", ".svg",
    ".tar", ".webm", ".webp", ".woff", ".woff2", ".xls", ".xlsx", ".zip",
})

# Pagination tokens that merely advance a series index rather than creating a
# genuinely deeper page.  Replacing them with a placeholder lets us detect
# sibling links (page/7 → page/8, comment-page-3 → comment-page-4) so their
# crawl depth stays flat instead of inflating with every sequential step.
_PAGINATION_RE = re.compile(r"/page/\d+(?=/|$)", re.IGNORECASE)


def _is_sibling_link(source_url: str, target_url: str) -> bool:
    """Return True when *target_url* is a pagination sibling of *source_url*.

    Two URLs whose only difference is a ``/page/N`` token live at the same
    logical crawl depth — without this check every pagination step inflates
    the hop count.  ``comment-page-N`` is deliberately excluded so comment
    chains still count against the depth budget.
    """
    if source_url == target_url:
        return True
    source_norm = _PAGINATION_RE.sub("/__P__/", source_url)
    target_norm = _PAGINATION_RE.sub("/__P__/", target_url)
    return source_norm == target_norm


class _AnchorParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        for name, value in attrs:
            if name.lower() == "href" and value:
                self.hrefs.append(value)


def normalize_url(url: str) -> str | None:
    """Return a canonical HTTP(S) URL without fragment or query-string variants."""
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    path = parsed.path or "/"
    return urlunsplit((parsed.scheme, parsed.netloc.lower(), path, "", ""))


def is_crawlable_url(url: str) -> bool:
    """Reject non-HTML-like assets before an expensive page request."""
    parsed = urlsplit(url)
    path = parsed.path.lower().rstrip("/")
    if any(path.endswith(suffix) for suffix in _STATIC_SUFFIXES):
        return False
    return True


def is_navigation_url(url: str) -> bool:
    """Return whether a URL is a directory page used only for link expansion."""
    path = urlsplit(url).path.lower().rstrip("/")
    segments = {segment for segment in path.split("/") if segment}
    return bool(segments & _DIRECTORY_SEGMENTS)


def is_article_sitemap(url: str) -> bool:
    """Keep article-like child sitemaps and reject known directory sitemap types."""
    path = urlsplit(url).path.lower()
    return not any(token in path for token in ("author", "category", "image", "page", "tag", "video"))


class LinkFollowingDiscovery(UrlDiscovery):
    """Extend a discovery with bounded, same-host links seen in fetched HTML pages."""

    def __init__(self, inner: UrlDiscovery, *, max_depth: int = 2) -> None:
        if max_depth < 0:
            raise ValueError("max_depth must be non-negative")
        self._inner = inner
        self._max_depth = max_depth
        self._pending: deque[tuple[str, int]] = deque()
        self._depths: dict[str, int] = {}
        self._deferred_by_depth: dict[str, int] = {}

    async def discover(self) -> AsyncIterator[str]:
        async for url in self._inner.discover():
            normalized = normalize_url(url)
            if normalized and normalized not in self._depths and is_crawlable_url(normalized):
                self._depths[normalized] = 0
                yield normalized

        while self._pending:
            url, depth = self._pending.popleft()
            if self._depths.get(url) == depth and depth <= self._max_depth:
                yield url

    def observe_page(self, url: str, html: str, headers: dict[str, str]) -> None:
        normalized = normalize_url(url)
        if not normalized:
            return
        depth = self._depths.get(normalized)
        if depth is None or not self._is_html(headers):
            return
        parser = _AnchorParser()
        try:
            parser.feed(html)
        except Exception:
            return
        source_host = urlsplit(normalized).netloc
        for href in parser.hrefs:
            candidate = normalize_url(urljoin(normalized, href))
            if (
                candidate
                and urlsplit(candidate).netloc == source_host
                and is_crawlable_url(candidate)
            ):
                step_depth = depth if _is_sibling_link(normalized, candidate) else depth + 1
                self._schedule(candidate, step_depth)

    def should_save(self, url: str) -> bool:
        return self._inner.should_save(url) and not is_navigation_url(url)

    def checkpoint_state(self) -> dict[str, Any]:
        return {
            "inner": self._inner.checkpoint_state(),
            "pending": list(self._pending),
            "depths": self._depths,
            "deferred_by_depth": self._deferred_by_depth,
        }

    def restore_state(self, state: dict[str, Any]) -> None:
        inner_state = state.get("inner")
        if isinstance(inner_state, dict):
            self._inner.restore_state(inner_state)
        depths = state.get("depths")
        pending = state.get("pending")
        deferred = state.get("deferred_by_depth")
        if not isinstance(depths, dict) or not isinstance(pending, list) or not isinstance(deferred, dict):
            return
        self._depths = {url: depth for url, depth in depths.items() if isinstance(url, str) and isinstance(depth, int)}
        self._pending.clear()
        self._deferred_by_depth = {
            url: depth for url, depth in deferred.items() if isinstance(url, str) and isinstance(depth, int)
        }
        for item in pending:
            if isinstance(item, list | tuple) and len(item) == 2 and isinstance(item[0], str) and isinstance(item[1], int):
                url, depth = item
                if self._depths.get(url) == depth and depth <= self._max_depth:
                    self._pending.append((url, depth))
        for url, depth in list(self._deferred_by_depth.items()):
            if depth <= self._max_depth:
                self._deferred_by_depth.pop(url)
                self._pending.append((url, depth))

    def checkpoint_type(self) -> str:
        return f"{super().checkpoint_type()}[{self._inner.checkpoint_type()}]"

    def _schedule(self, url: str, depth: int) -> None:
        # Keep the shallowest known path: crawl it now when within the configured
        # limit, otherwise persist it as deferred work for a later, deeper run.
        existing_depth = self._depths.get(url)
        if existing_depth is not None and existing_depth <= depth:
            return
        self._depths[url] = depth
        if depth <= self._max_depth:
            self._deferred_by_depth.pop(url, None)
            self._pending.append((url, depth))
        else:
            self._deferred_by_depth[url] = depth
            logger.info(
                "Deferred URL beyond link depth %d (discovered at depth %d): %s",
                self._max_depth,
                depth,
                url,
            )

    @staticmethod
    def _is_html(headers: dict[str, str]) -> bool:
        content_type = next((value for key, value in headers.items() if key.lower() == "content-type"), "")
        return not content_type or "html" in content_type.lower()
