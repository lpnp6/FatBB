from __future__ import annotations

from typing import Any

from ..interfaces import ContentFilter


class MinLengthFilter(ContentFilter):
    def __init__(self, min_chars: int = 500) -> None:
        self._min_chars = min_chars

    def check(self, content: str, metadata: dict[str, Any]) -> bool:
        return len(content.strip()) >= self._min_chars
