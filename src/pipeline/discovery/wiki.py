from __future__ import annotations

import json
from collections.abc import AsyncIterator, Mapping, Sequence
from urllib.parse import quote

from ..interfaces import HttpClient, UrlDiscovery
from ..model import HttpError


class WikipediaCategoryDiscovery(UrlDiscovery):
    """Discover article URLs through MediaWiki's paginated categorymembers API."""

    def __init__(
        self,
        categories: Mapping[str, Sequence[str]] | Sequence[str],
        languages: Sequence[str],
        http: HttpClient,
        *,
        limit: int = 500,
    ) -> None:
        self._categories = categories
        self._languages = languages
        self._http = http
        self._limit = min(max(1, limit), 500)

    async def discover(self) -> AsyncIterator[str]:
        # Categories and languages can overlap, so deduplicate across the entire run.
        seen: set[str] = set()
        for language in self._languages:
            categories = self._categories.get(language, ()) if isinstance(self._categories, Mapping) else self._categories
            for category in categories:
                # MediaWiki returns an opaque continuation token for each page.
                continuation: str | None = None
                while True:
                    url = self._api_url(language, category, continuation)
                    try:
                        payload = json.loads((await self._http.fetch(url)).html)
                    except HttpError:
                        # A permanently unavailable API page should not stop other categories.
                        break
                    for member in payload.get("query", {}).get("categorymembers", []):
                        title = member.get("title")
                        if not title:
                            continue
                        page_url = f"https://{language}.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}"
                        if page_url not in seen:
                            seen.add(page_url)
                            yield page_url
                    continuation = payload.get("continue", {}).get("cmcontinue")
                    if not continuation:
                        # No token means this category has no more member pages.
                        break

    def _api_url(self, language: str, category: str, continuation: str | None) -> str:
        parameters = (
            f"action=query&format=json&list=categorymembers&cmtype=page&cmlimit={self._limit}"
            f"&cmtitle={quote(category, safe=':_')}"
        )
        if continuation:
            # Keep the API's pipe delimiter unescaped inside its opaque token.
            parameters += f"&cmcontinue={quote(continuation, safe='|') }"
        return f"https://{language}.wikipedia.org/w/api.php?{parameters}"
