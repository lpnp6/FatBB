"""Shared value objects used by the pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping


class HttpError(RuntimeError):
    """A recoverable error while fetching one URL."""

    def __init__(self, url: str, message: str, *, status: int | None = None) -> None:
        self.url = url
        self.status = status
        super().__init__(message)


class MaxRetriesExceeded(HttpError):
    """Raised by the rate-limit decorator after all retry attempts fail."""


@dataclass(frozen=True, slots=True)
class HttpResponse:
    status: int
    url: str
    html: str
    headers: dict[str, str]
    raw: bytes | None = None


@dataclass(frozen=True, slots=True)
class FilterResult:
    passed: bool
    reason: str


@dataclass(frozen=True, slots=True)
class ErrorEntry:
    url: str
    error: str
    stage: str = "fetch"


@dataclass(slots=True)
class PipelineStats:
    urls_discovered: int = 0
    resumed_skipped: int = 0
    extraction_failures: int = 0
    filtered_out: int = 0
    skipped_duplicate: int = 0
    saved: int = 0
    errors: list[ErrorEntry] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class RatePolicy:
    """Host-specific pacing and retry settings for :class:`RateLimitedClient`."""

    per_domain_delay: Mapping[str, float] = field(default_factory=lambda: {"default": 2.0})
    max_concurrency_per_domain: Mapping[str, int] = field(
        default_factory=lambda: {"default": 1}
    )
    max_retries: int = 3
    backoff_base: float = 1.0

    def delay_for(self, host: str) -> float:
        return self.per_domain_delay.get(host, self.per_domain_delay.get("default", 0.0))

    def concurrency_for(self, host: str) -> int:
        return max(1, self.max_concurrency_per_domain.get(host, self.max_concurrency_per_domain.get("default", 1)))
