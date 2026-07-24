from __future__ import annotations

from typing import Any, Sequence

from ..interfaces import ContentFilter


class BoilerplateFilter(ContentFilter):
    def __init__(self, max_ratio: float = 0.3, phrases: Sequence[str] | None = None) -> None:
        self._max_ratio = max_ratio
        self._phrases = tuple((phrases or ("cookie policy", "privacy policy", "all rights reserved", "subscribe to", "版权所有")))

    def check(self, content: str, metadata: dict[str, Any]) -> bool:
        lines = [line.strip().lower() for line in content.splitlines() if line.strip()]
        if not lines:
            return False
        boilerplate = sum(any(phrase.lower() in line for phrase in self._phrases) for line in lines)
        return boilerplate / len(lines) < self._max_ratio
