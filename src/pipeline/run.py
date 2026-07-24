"""Composition root for a conservative Wikipedia crawl.

Run with ``PYTHONPATH=src python -m pipeline.run`` after installing requirements.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
from pathlib import Path

from .discovery.link_following import (
    LinkFollowingDiscovery,
    is_crawlable_url,
    is_article_sitemap,
    is_navigation_url,
)
from .discovery.sitemap import SitemapDiscovery
from .discovery.wiki import WikipediaCategoryDiscovery
from .extractor.composite import CompositeExtractor
from .extractor.html2text_ext import Html2TextExtractor
from .extractor.trafilatura_ext import TrafilaturaExtractor
from .http.aiohttp_client import AiohttpClient
from .http.rate_limited import RateLimitedClient
from .model import RatePolicy
from .pipeline import Pipeline
from .quality.boilerplate import BoilerplateFilter
from .quality.composite import QualityDedup
from .quality.food_relevance import FoodRelevanceFilter
from .quality.language import LanguageFilter
from .quality.min_length import MinLengthFilter
from .quality.simhash_dedup import SimHashDedup


logger = logging.getLogger(__name__)


def load_sitemap_urls(path: Path) -> list[str]:
    """Read one sitemap URL per line, ignoring blank lines and comments."""
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


async def main(
    output_dir: Path,
    categories_path: Path,
    sitemap_file: Path | None = None,
    *,
    follow_links: bool = False,
    link_depth: int = 2,
) -> None:
    inner_http = AiohttpClient(user_agent="FatBB-Research/1.0 (educational corpus crawler)")
    http = RateLimitedClient(
        inner_http,
        RatePolicy(
            per_domain_delay={"wikipedia.org": 0.2, "default": 2.0},
            max_concurrency_per_domain={"wikipedia.org": 1, "default": 1},
            max_retries=3,
        ),
    )
    if sitemap_file:
        sitemap_urls = load_sitemap_urls(sitemap_file)
        if not sitemap_urls:
            raise ValueError(f"No sitemap URLs found in {sitemap_file}")
        include_url = is_crawlable_url if follow_links else lambda url: (
            is_crawlable_url(url) and not is_navigation_url(url)
        )
        discovery = SitemapDiscovery(
            sitemap_urls,
            http,
            include_sitemap=is_article_sitemap,
            include_url=include_url,
            should_save_url=lambda url: not is_navigation_url(url),
        )
        if follow_links:
            discovery = LinkFollowingDiscovery(discovery, max_depth=link_depth)
        logger.info("Discovering pages from %d sitemap(s) in %s", len(sitemap_urls), sitemap_file)
    else:
        categories = json.loads(categories_path.read_text(encoding="utf-8"))
        discovery = WikipediaCategoryDiscovery(
            categories=categories, languages=tuple(categories), http=http,
        )
    extractor = CompositeExtractor([TrafilaturaExtractor(), Html2TextExtractor()])
    quality = QualityDedup(
        filters=[
            MinLengthFilter(500),
            LanguageFilter(["zh", "en", "ja"], 0.6),
            FoodRelevanceFilter(),
            BoilerplateFilter(0.3),
        ],
        dedup=SimHashDedup(threshold=3),
    )
    try:
        stats = await Pipeline(discovery, http, extractor, quality, output_dir).run()
        logger.info("Final statistics: %s", stats)
    finally:
        await http.close()


def configure_logging(output_dir: Path, log_file: Path | None) -> Path:
    """Send operational logs to both the console and a persistent file."""
    path = log_file or output_dir.parent / "crawl.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(path, encoding="utf-8"),
        ],
    )
    return path


def cli() -> None:
    parser = argparse.ArgumentParser(description="Crawl food pages into clean Markdown.")
    parser.add_argument("--output-dir", type=Path, default=Path("data/markdown"))
    parser.add_argument("--categories", type=Path, default=Path(__file__).parent / "seeds/wiki_categories.json")
    parser.add_argument(
        "--sitemap",
        "--sitemap-file",
        dest="sitemap_file",
        type=Path,
        metavar="PATH",
        help="File containing one sitemap URL per line; overrides Wikipedia category discovery.",
    )
    parser.add_argument("--follow-links", action="store_true", help="Follow eligible same-site HTML links from sitemap pages.")
    parser.add_argument("--link-depth", type=int, default=2, help="Maximum HTML link hops from a sitemap URL (default: 2).")
    parser.add_argument("--log-file", type=Path, help="Persistent operation-log path (default: OUTPUT_DIR parent/crawl.log).")
    args = parser.parse_args()
    log_path = configure_logging(args.output_dir, args.log_file)
    logger.info("Operation log: %s", log_path)
    asyncio.run(
        main(
            args.output_dir,
            args.categories,
            args.sitemap_file,
            follow_links=args.follow_links,
            link_depth=args.link_depth,
        )
    )


if __name__ == "__main__":
    cli()
