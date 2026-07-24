from __future__ import annotations

import re
from typing import Any, Sequence

from ..interfaces import ContentFilter


class LanguageFilter(ContentFilter):
    """Accept supported language text, with a dependency-free Unicode fallback."""

    def __init__(self, targets: Sequence[str], min_ratio: float = 0.6) -> None:
        self._targets = set(targets)
        self._min_ratio = min_ratio

    def check(self, content: str, metadata: dict[str, Any]) -> bool:
        compact = re.sub(r"\s+", "", content)
        if not compact:
            return False
        ratios = {
            "zh": sum("\u4e00" <= char <= "\u9fff" for char in compact) / len(compact),
            "ja": sum("\u3040" <= char <= "\u30ff" for char in compact) / len(compact),
            "en": len(re.findall(r"[A-Za-z]", compact)) / len(compact),
        }
        if any(ratios.get(language, 0.0) >= self._min_ratio for language in self._targets):
            return True
        try:
            from langdetect import detect_langs
            candidates = detect_langs(content[:10000])
        except (ImportError, Exception):
            return False
        return any(item.lang.split("-", 1)[0] in self._targets and item.prob >= self._min_ratio for item in candidates)
