"""Pipeline orchestration; deliberately dependent only on abstractions."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

from .interfaces import ContentExtractor, HttpClient, QualityDedup, UrlDiscovery
from .model import ErrorEntry, HttpError, PipelineStats


logger = logging.getLogger(__name__)


def url_to_filename(url: str, suffix: str = ".md") -> str:
    """Produce a stable, filesystem-safe, collision-resistant filename."""
    parsed = urlparse(url)
    stem = re.sub(r"[^a-zA-Z0-9._-]+", "-", f"{parsed.netloc}{parsed.path}").strip("-.")
    stem = stem[:100] or "page"
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
    return f"{stem}-{digest}{suffix}"


class Pipeline:
    """Coordinate discovery, retrieval, extraction, quality checks, and storage.

    This class intentionally has no knowledge of HTTP libraries, extractors, or
    filtering algorithms.  Those details are supplied through interfaces so a
    production crawler and an offline test can use the same business flow.
    """

    def __init__(
        self,
        discovery: UrlDiscovery,
        http: HttpClient,
        extractor: ContentExtractor,
        quality: QualityDedup,
        output_dir: Path,
        *,
        raw_html_dir: Path | None = None,
        index_path: Path | None = None,
        errors_path: Path | None = None,
        checkpoint_path: Path | None = None,
    ) -> None:
        self._discovery = discovery
        self._http = http
        self._extractor = extractor
        self._quality = quality
        self._output_dir = output_dir / "markdown"
        root = output_dir
        self._raw_html_dir = raw_html_dir or root / "raw_html"
        self._index_path = index_path or root / "index.jsonl"
        self._errors_path = errors_path or root / "errors.jsonl"
        self._checkpoint_path = checkpoint_path or root / "checkpoint.json"
        self._completed_urls: set[str] = set()

    async def run(self) -> PipelineStats:
        # Create the storage layout up front, so a crawl with zero accepted pages
        # still leaves predictable output locations for downstream tooling.
        stats = PipelineStats()
        self._output_dir.mkdir(parents=True, exist_ok=True)
        self._raw_html_dir.mkdir(parents=True, exist_ok=True)
        self._restore_checkpoint()
        logger.info("Crawl started; output directory: %s", self._output_dir)

        # Discovery is an async generator: URLs are processed one by one instead
        # of being accumulated in memory before the crawl begins.
        async for url in self._discovery.discover():
            stats.urls_discovered += 1
            logger.info("[%d] Discovered %s", stats.urls_discovered, url)
            # A completed URL is never fetched again after a normal restart.
            # Fetch/quality exceptions are deliberately absent from this set so
            # transient failures remain eligible for retry.
            if url in self._completed_urls:
                stats.resumed_skipped += 1
                logger.info("Skipped completed URL: %s", url)
                continue

            # Fetch failures affect only this URL.  Record them and continue with
            # later URLs rather than aborting a potentially long-running crawl.
            try:
                response = await self._http.fetch(url)
            except HttpError as exc:
                self._record_error(stats, url, str(exc), "fetch")
                continue
            except Exception as exc:  # protects a long crawl from integration failures
                self._record_error(stats, url, str(exc), "fetch")
                continue

            # Keep source HTML before extraction; it allows extraction rules to be
            # improved and pages to be reprocessed without downloading them again.
            self._save_raw(response.html, response.url)
            # Link-aware discoveries use every fetched HTML page, including pages
            # later rejected by quality filters, to find bounded article candidates.
            self._discovery.observe_page(response.url, response.html, response.headers)
            if not self._discovery.should_save(response.url):
                stats.filtered_out += 1
                self._mark_completed(url)
                logger.info("Skipped navigation page: %s", response.url)
                continue

            # Extractors return None for pages without meaningful article content.
            try:
                markdown = self._extractor.extract(response.html, response.url)
            except Exception as exc:
                self._record_error(stats, response.url, str(exc), "extract")
                stats.extraction_failures += 1
                continue
            if not markdown or not markdown.strip():
                stats.extraction_failures += 1
                self._mark_completed(url)
                logger.info("Skipped empty extraction: %s", response.url)
                continue

            # The quality chain applies stateless filters first, then registers an
            # accepted fingerprint in the stateful deduplication component.
            metadata = {"url": response.url, "status": response.status, "headers": response.headers}
            try:
                result = self._quality.check(markdown, metadata)
            except Exception as exc:
                self._record_error(stats, response.url, str(exc), "quality")
                continue
            if not result.passed:
                if result.reason == "duplicate":
                    stats.skipped_duplicate += 1
                else:
                    stats.filtered_out += 1
                self._mark_completed(url)
                logger.info("Filtered (%s): %s", result.reason, response.url)
                continue

            # Only accepted content becomes part of the training corpus.  Its
            # JSONL index entry links the Markdown deliverable to source metadata.
            path = self._save(markdown, response.url)
            self._append_jsonl(self._index_path, {
                "url": response.url, "status": response.status, "markdown_path": str(path),
                "raw_html_path": str(self._raw_html_dir / url_to_filename(response.url, ".html")),
                "quality": result.reason, "crawled_at": datetime.now(UTC).isoformat(),
            })
            stats.saved += 1
            self._mark_completed(url)
            logger.info("Saved: %s", path)
        logger.info(
            "Crawl finished; discovered=%d saved=%d filtered=%d duplicates=%d errors=%d",
            stats.urls_discovered,
            stats.saved,
            stats.filtered_out,
            stats.skipped_duplicate,
            len(stats.errors),
        )
        return stats

    def _save(self, markdown: str, url: str) -> Path:
        # The URL digest in the filename prevents collisions between similarly
        # named pages from different paths or hosts.
        path = self._output_dir / url_to_filename(url)
        path.write_text(markdown, encoding="utf-8")
        return path

    def _save_raw(self, html: str, url: str) -> None:
        (self._raw_html_dir / url_to_filename(url, ".html")).write_text(html, encoding="utf-8")

    def _record_error(self, stats: PipelineStats, url: str, error: str, stage: str) -> None:
        # Keep errors both in the in-memory summary and in an append-only file so
        # an interrupted crawl retains its diagnostic history.
        entry = ErrorEntry(url=url, error=error, stage=stage)
        stats.errors.append(entry)
        self._append_jsonl(self._errors_path, {"url": url, "error": error, "stage": stage, "at": datetime.now(UTC).isoformat()})
        logger.warning("%s failed for %s: %s", stage, url, error)

    def _restore_checkpoint(self) -> None:
        """Load completed URLs and dedup fingerprints from the prior run.

        Successful URLs in the append-only index are included as a safeguard for
        a process that stops between appending an index record and replacing the
        checkpoint file.
        """
        self._completed_urls = self._completed_urls_from_index()
        if not self._checkpoint_path.exists():
            return
        try:
            state = json.loads(self._checkpoint_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        checkpoint_discovery_type = state.get("discovery_type")
        current_discovery_type = self._discovery.checkpoint_type()
        if isinstance(checkpoint_discovery_type, str) and checkpoint_discovery_type != current_discovery_type:
            raise ValueError(
                "Checkpoint discovery type does not match this run: "
                f"saved={checkpoint_discovery_type}, current={current_discovery_type}. "
                "Use the same discovery options or remove the incompatible checkpoint."
            )
        completed = state.get("completed_urls", [])
        if isinstance(completed, list):
            self._completed_urls.update(url for url in completed if isinstance(url, str))
        quality_state = state.get("quality", {})
        if isinstance(quality_state, dict):
            self._quality.restore_state(quality_state)
        discovery_state = state.get("discovery", {})
        if isinstance(discovery_state, dict):
            self._discovery.restore_state(discovery_state)

    def _completed_urls_from_index(self) -> set[str]:
        """Return URLs already persisted in the append-only crawl index."""
        if not self._index_path.exists():
            return set()
        completed: set[str] = set()
        with self._index_path.open(encoding="utf-8") as handle:
            for line in handle:
                try:
                    url = json.loads(line).get("url")
                except json.JSONDecodeError:
                    continue
                if isinstance(url, str):
                    completed.add(url)
        return completed

    def _mark_completed(self, url: str) -> None:
        self._completed_urls.add(url)
        self._write_checkpoint()

    def _write_checkpoint(self) -> None:
        """Atomically replace state so Ctrl-C cannot leave partial JSON behind."""
        state = {
            "version": 1,
            "discovery_type": self._discovery.checkpoint_type(),
            "completed_urls": sorted(self._completed_urls),
            "quality": self._quality.checkpoint_state(),
            "discovery": self._discovery.checkpoint_state(),
            "updated_at": datetime.now(UTC).isoformat(),
        }
        self._checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._checkpoint_path.with_suffix(self._checkpoint_path.suffix + ".tmp")
        temporary.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        temporary.replace(self._checkpoint_path)

    @staticmethod
    def _append_jsonl(path: Path, value: dict[str, object]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(value, ensure_ascii=False) + "\n")
