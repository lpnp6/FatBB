from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ..interfaces import ContentFilter, DedupFilter, QualityDedup as QualityDedupInterface
from ..model import FilterResult


class QualityDedup(QualityDedupInterface):
    def __init__(self, filters: Sequence[ContentFilter], dedup: DedupFilter) -> None:
        self._filters = filters
        self._dedup = dedup

    def check(self, content: str, metadata: dict[str, Any]) -> FilterResult:
        for content_filter in self._filters:
            if not content_filter.check(content, metadata):
                return FilterResult(False, type(content_filter).__name__)
        if self._dedup.is_duplicate(content):
            return FilterResult(False, "duplicate")
        self._dedup.mark_seen(content)
        return FilterResult(True, "ok")

    def checkpoint_state(self) -> dict[str, Any]:
        return {"dedup": self._dedup.checkpoint_state()}

    def restore_state(self, state: dict[str, Any]) -> None:
        dedup_state = state.get("dedup", {})
        if isinstance(dedup_state, dict):
            self._dedup.restore_state(dedup_state)
