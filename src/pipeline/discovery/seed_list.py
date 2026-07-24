from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path

from ..interfaces import UrlDiscovery


class SeedListDiscovery(UrlDiscovery):
    """Yield unique HTTP(S) URLs from a newline-delimited or JSON seed list."""

    def __init__(self, path: Path) -> None:
        self._path = path

    async def discover(self) -> AsyncIterator[str]:
        text = self._path.read_text(encoding="utf-8")
        if self._path.suffix.lower() == ".json":
            payload = json.loads(text)
            # A mapping groups seed URLs, while a JSON list is already flat.
            values = payload.values() if isinstance(payload, dict) else payload
            urls = (item for group in values for item in group) if isinstance(payload, dict) else values
        else:
            # Ignore blank lines and whole-line comments in plain-text seed files.
            urls = (line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#"))
        seen: set[str] = set()
        for url in urls:
            if isinstance(url, str) and url.startswith(("http://", "https://")) and url not in seen:
                # Preserve input order while keeping repeated seeds from being revisited.
                seen.add(url)
                yield url
