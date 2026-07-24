from __future__ import annotations

import hashlib
from typing import Any

from ..interfaces import DedupFilter


class ExactHashDedup(DedupFilter):
    def __init__(self) -> None:
        self._seen: set[str] = set()

    def is_duplicate(self, content: str) -> bool:
        return self._digest(content) in self._seen

    def mark_seen(self, content: str) -> None:
        self._seen.add(self._digest(content))

    def checkpoint_state(self) -> dict[str, Any]:
        return {"digests": sorted(self._seen)}

    def restore_state(self, state: dict[str, Any]) -> None:
        self._seen = {value for value in state.get("digests", []) if isinstance(value, str)}

    @staticmethod
    def _digest(content: str) -> str:
        return hashlib.sha256(content.encode("utf-8")).hexdigest()
