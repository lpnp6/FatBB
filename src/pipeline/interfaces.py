"""Stable abstractions. Concrete integrations belong outside this module."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from typing import Any

from .model import FilterResult, HttpResponse


class UrlDiscovery(ABC):
    @abstractmethod
    async def discover(self) -> AsyncIterator[str]:
        """Yield crawlable URLs one at a time."""
        yield ""  # pragma: no cover

    def observe_page(self, url: str, html: str, headers: dict[str, str]) -> None:
        """Receive a fetched page so stateful discoveries can schedule more URLs."""

    def should_save(self, url: str) -> bool:
        """Return whether a fetched URL is eligible for corpus storage."""
        return True

    def checkpoint_state(self) -> dict[str, Any]:
        """Return serializable discovery state for restart recovery, if supported."""
        return {}

    def restore_state(self, state: dict[str, Any]) -> None:
        """Restore prior discovery state. Stateless implementations do nothing."""

    def checkpoint_type(self) -> str:
        """Return a stable identifier used to validate checkpoint compatibility."""
        return f"{type(self).__module__}.{type(self).__qualname__}"


class HttpClient(ABC):
    @abstractmethod
    async def fetch(self, url: str) -> HttpResponse:
        """Fetch one URL or raise ``HttpError``."""
        raise NotImplementedError


class ContentExtractor(ABC):
    @abstractmethod
    def extract(self, html: str, url: str) -> str | None:
        """Return clean Markdown, or ``None`` when extraction has no content."""
        raise NotImplementedError


class ContentFilter(ABC):
    @abstractmethod
    def check(self, content: str, metadata: dict[str, Any]) -> bool:
        """Return whether the content should be retained."""
        raise NotImplementedError


class DedupFilter(ABC):
    @abstractmethod
    def is_duplicate(self, content: str) -> bool:
        raise NotImplementedError

    @abstractmethod
    def mark_seen(self, content: str) -> None:
        raise NotImplementedError

    def checkpoint_state(self) -> dict[str, Any]:
        """Return serializable state for restart recovery, if supported."""
        return {}

    def restore_state(self, state: dict[str, Any]) -> None:
        """Restore a previous checkpoint. Stateless implementations do nothing."""


class QualityDedup(ABC):
    @abstractmethod
    def check(self, content: str, metadata: dict[str, Any]) -> FilterResult:
        raise NotImplementedError

    def checkpoint_state(self) -> dict[str, Any]:
        return {}

    def restore_state(self, state: dict[str, Any]) -> None:
        pass
