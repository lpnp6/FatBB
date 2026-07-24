from __future__ import annotations

from ..interfaces import ContentExtractor


class Html2TextExtractor(ContentExtractor):
    def extract(self, html: str, url: str) -> str | None:
        try:
            import html2text
        except ImportError as exc:
            raise RuntimeError("Install html2text to use Html2TextExtractor") from exc
        converter = html2text.HTML2Text()
        converter.ignore_links = True
        converter.ignore_images = True
        value = converter.handle(html).strip()
        return value or None
