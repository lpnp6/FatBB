from __future__ import annotations

from ..interfaces import ContentExtractor


class TrafilaturaExtractor(ContentExtractor):
    def __init__(
        self, output_format: str = "markdown", favor_recall: bool = True,
        include_tables: bool = True, include_images: bool = False, include_links: bool = False,
    ) -> None:
        self._options = dict(output_format=output_format, favor_recall=favor_recall,
                             include_tables=include_tables, include_images=include_images,
                             include_links=include_links)

    def extract(self, html: str, url: str) -> str | None:
        try:
            import trafilatura
        except ImportError as exc:
            raise RuntimeError("Install trafilatura to use TrafilaturaExtractor") from exc
        return trafilatura.extract(html, url=url, **self._options)
