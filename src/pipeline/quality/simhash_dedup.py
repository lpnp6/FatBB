from __future__ import annotations

import hashlib
import re
from typing import Any

from ..interfaces import DedupFilter


class SimHashDedup(DedupFilter):
    """In-process 64-bit SimHash near-duplicate detection without a third-party dependency."""

    def __init__(self, threshold: int = 3) -> None:
        self._threshold = threshold
        self._fingerprints: list[int] = []

    def is_duplicate(self, content: str) -> bool:
        fingerprint = self._fingerprint(content)
        return any((fingerprint ^ existing).bit_count() <= self._threshold for existing in self._fingerprints)

    def mark_seen(self, content: str) -> None:
        self._fingerprints.append(self._fingerprint(content))

    def checkpoint_state(self) -> dict[str, Any]:
        return {"fingerprints": self._fingerprints}

    def restore_state(self, state: dict[str, Any]) -> None:
        self._fingerprints = [value for value in state.get("fingerprints", []) if isinstance(value, int)]

    @staticmethod
    def _fingerprint(content: str) -> int:
        normalized = re.sub(r"https?://\S+|\d{4}[-/]\d{1,2}[-/]\d{1,2}|[`*_>#]", " ", content.lower())
        tokens = re.findall(r"[\w\u3040-\u30ff\u3400-\u9fff]{2,}", re.sub(r"\s+", " ", normalized))
        if not tokens:
            return 0
        weights = [0] * 64
        for token in tokens:
            value = int.from_bytes(hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest(), "big")
            for bit in range(64):
                weights[bit] += 1 if value & (1 << bit) else -1
        return sum(1 << bit for bit, weight in enumerate(weights) if weight >= 0)
