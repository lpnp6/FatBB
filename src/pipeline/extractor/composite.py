from __future__ import annotations

from collections.abc import Sequence

from ..interfaces import ContentExtractor


class CompositeExtractor(ContentExtractor):
    def __init__(self, extractors: Sequence[ContentExtractor]) -> None:
        if not extractors:
            raise ValueError("at least one extractor is required")
        self._extractors = extractors

    def extract(self, html: str, url: str) -> str | None:
        for extractor in self._extractors:
            try:
                result = extractor.extract(html, url)
            except RuntimeError:
                continue
            if result and result.strip():
                return result
        return None
