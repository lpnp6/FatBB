# Data Acquisition Pipeline Design

> Version: v1.0
> Date: 2026-07-24
> Scope: Raw data collection — crawl HTML, extract clean Markdown, deduplicate, store.
> Architecture: Interface-driven with dependency inversion.

---

## 1. Architecture Principle

```
Pipeline (orchestration — imports ONLY interfaces)
    │
    ├── UrlDiscovery        ← interface (abstract)
    ├── HttpClient          ← interface (abstract)  ← sync/async swap here
    ├── ContentExtractor    ← interface (abstract)
    └── QualityDedup        ← interface (abstract)
              │
              ▼
     Concrete implementations injected at composition root (run.py)
```

Pipeline knows **only interfaces**. It never imports `aiohttp`, `trafilatura`, or `langdetect`. Every dependency is injected at construction time.

---

## 2. Business Flow

```
UrlDiscovery.discover()
        │
        ▼  url (one at a time, async generator)
        │
HttpClient.fetch(url)
        │
        ▼  HttpResponse (html, status, url, headers)
        │
ContentExtractor.extract(html, url)
        │
        ▼  str | None  (Markdown or extraction failure)
        │
QualityDedup.check(content, metadata)
        │
        ▼  FilterResult (passed=True/False, reason)
        │
Save to disk
```

Four stages. No branching for source type. No if-else for sync/async. Pipeline code is pure orchestration.

---

## 3. Abstract Interfaces

### 3.1 `UrlDiscovery`

```python
class UrlDiscovery(ABC):
    """Discover URLs to crawl. Async generator — caller controls pacing and memory."""

    @abstractmethod
    async def discover(self) -> AsyncIterator[str]:
        """Yield URLs one at a time."""
        ...
```

| Concrete Implementation | Source |
|-------------------------|--------|
| `WikipediaCategoryDiscovery` | Wikipedia API `categorymembers` with pagination |
| `SitemapDiscovery` | Parse `/sitemap.xml`, yield `<loc>` entries |
| `SeedListDiscovery` | Read local `.txt` or `.json` file |

### 3.2 `HttpClient`

```python
@dataclass
class HttpResponse:
    status: int
    url: str
    html: str
    headers: dict[str, str]


class HttpClient(ABC):
    """Fetch a URL. Abstract over sync vs async backend."""

    @abstractmethod
    async def fetch(self, url: str) -> HttpResponse:
        ...
```

| Concrete Implementation | Backend | Use Case |
|-------------------------|---------|----------|
| `AiohttpClient` | `aiohttp` | Production — concurrent crawl |
| `RequestsClient` | `requests` (via `run_in_executor`) | Debug / single-thread / test |
| `RateLimitedClient` | **Wraps** another `HttpClient` | Adds per-domain delay, semaphore, retry, backoff |

`RateLimitedClient` is the key DI pattern — rate limiting is a **decorator**, not baked into the crawler:

```python
class RateLimitedClient(HttpClient):
    def __init__(self, inner: HttpClient, policy: RatePolicy):
        self._inner = inner
        self._policy = policy

    async def fetch(self, url: str) -> HttpResponse:
        await self._policy.acquire(url)          # per-domain semaphore + delay
        for attempt in range(self._policy.max_retries):
            try:
                return await self._inner.fetch(url)
            except HttpError:
                await self._policy.backoff(attempt)
        raise MaxRetriesExceeded(url)
```

### 3.3 `ContentExtractor`

```python
class ContentExtractor(ABC):
    """Extract clean text from raw HTML."""

    @abstractmethod
    def extract(self, html: str, url: str) -> str | None:
        """Return clean Markdown, or None if extraction fails / no meaningful content."""
        ...
```

| Concrete Implementation | Engine |
|-------------------------|--------|
| `TrafilaturaExtractor` | `trafilatura` |
| `Html2TextExtractor` | `html2text` (fallback) |
| `CompositeExtractor` | Try primary → fallback chain |

### 3.4 `QualityDedup`

Two sub-interfaces. Filters are stateless; dedup is stateful across the crawl session.

```python
class ContentFilter(ABC):
    """One filter in the chain. Stateless — safe to reuse across threads."""

    @abstractmethod
    def check(self, content: str, metadata: dict) -> bool:
        """True = pass, False = discard."""
        ...


class DedupFilter(ABC):
    """Stateful: tracks seen content fingerprints across the crawl session."""

    @abstractmethod
    def is_duplicate(self, content: str) -> bool:
        """True = already seen, skip it."""
        ...

    @abstractmethod
    def mark_seen(self, content: str) -> None:
        """Register content hash after accepting it."""
        ...
```

| Concrete `ContentFilter` | Check |
|--------------------------|-------|
| `MinLengthFilter(min_chars=500)` | `len(content) >= 500` |
| `LanguageFilter(targets=['zh','en','ja'])` | Target language ratio ≥ 60% |
| `FoodRelevanceFilter(keywords_by_lang)` | ≥ 2 food keywords hit |
| `BoilerplateFilter(max_ratio=0.3)` | Boilerplate ratio < 30% |

| Concrete `DedupFilter` | Method |
|------------------------|--------|
| `SimHashDedup(threshold=3)` | 64-bit SimHash + Hamming distance |
| `ExactHashDedup()` | SHA-256, exact match only |

Composite that runs both:

```python
@dataclass
class FilterResult:
    passed: bool
    reason: str          # "ok" | "min_length" | "language" | "food_relevance" | "duplicate" | ...


class QualityDedup:
    def __init__(self, filters: list[ContentFilter], dedup: DedupFilter):
        self._filters = filters
        self._dedup = dedup

    def check(self, content: str, metadata: dict) -> FilterResult:
        for f in self._filters:
            if not f.check(content, metadata):
                return FilterResult(False, reason=type(f).__name__)
        if self._dedup.is_duplicate(content):
            return FilterResult(False, reason="duplicate")
        self._dedup.mark_seen(content)
        return FilterResult(True, reason="ok")
```

---

## 4. Pipeline Orchestrator

The only business logic. All dependencies injected.

```python
@dataclass
class PipelineStats:
    urls_discovered: int = 0
    extraction_failures: int = 0
    filtered_out: int = 0
    skipped_duplicate: int = 0
    saved: int = 0
    errors: list[ErrorEntry] = field(default_factory=list)


class Pipeline:
    def __init__(
        self,
        discovery: UrlDiscovery,
        http: HttpClient,
        extractor: ContentExtractor,
        quality: QualityDedup,
        output_dir: Path,
    ):
        self._discovery = discovery
        self._http = http
        self._extractor = extractor
        self._quality = quality
        self._output_dir = output_dir

    async def run(self) -> PipelineStats:
        stats = PipelineStats()
        async for url in self._discovery.discover():
            stats.urls_discovered += 1

            # 1. Fetch
            try:
                response = await self._http.fetch(url)
            except HttpError as e:
                stats.errors.append(ErrorEntry(url, str(e)))
                continue

            # 2. Extract
            markdown = self._extractor.extract(response.html, response.url)
            if markdown is None:
                stats.extraction_failures += 1
                continue

            # 3. Quality + Dedup
            result = self._quality.check(markdown, metadata={
                'url': response.url,
                'status': response.status,
            })
            if not result.passed:
                if result.reason == "duplicate":
                    stats.skipped_duplicate += 1
                else:
                    stats.filtered_out += 1
                continue

            # 4. Save
            self._save(markdown, response.url)
            stats.saved += 1

        return stats

    def _save(self, markdown: str, url: str) -> None:
        filename = url_to_filename(url)
        filepath = self._output_dir / filename
        filepath.parent.mkdir(parents=True, exist_ok=True)
        filepath.write_text(markdown, encoding='utf-8')
```

---

## 5. Composition Root

`run.py` is the **only** file that imports concrete classes. Everything else imports only interfaces.

```python
# run.py — the single assembly point

from pipeline.interfaces import UrlDiscovery, HttpClient, ContentExtractor
from pipeline.discovery.wiki import WikipediaCategoryDiscovery
from pipeline.http.aiohttp_client import AiohttpClient
from pipeline.http.rate_limited import RateLimitedClient, RatePolicy
from pipeline.extractor.trafilatura_ext import TrafilaturaExtractor
from pipeline.quality.composite import QualityDedup
from pipeline.quality.min_length import MinLengthFilter
from pipeline.quality.language import LanguageFilter
from pipeline.quality.food_relevance import FoodRelevanceFilter
from pipeline.quality.simhash_dedup import SimHashDedup
from pipeline.pipeline import Pipeline

# ── Wire everything ──────────────────────────────────────────

# HTTP layer: async production client wrapped in rate limiter
inner_http = AiohttpClient(user_agent="FatBB-Research/1.0")
http = RateLimitedClient(
    inner=inner_http,
    policy=RatePolicy(
        per_domain_delay={"wikipedia.org": 0.2, "xiachufang.com": 3.0, "default": 2.0},
        max_concurrency_per_domain={"wikipedia.org": 1, "default": 1},
        max_retries=3,
    ),
)

# Extraction layer
extractor = TrafilaturaExtractor(
    output_format="markdown",
    favor_recall=True,
    include_tables=True,
    include_images=False,
    include_links=False,
)

# Quality layer
filters = [
    MinLengthFilter(min_chars=500),
    LanguageFilter(targets=["zh", "en", "ja"], min_ratio=0.6),
    FoodRelevanceFilter(),
]
dedup = SimHashDedup(threshold=3)
quality = QualityDedup(filters=filters, dedup=dedup)

# Discovery layer
discovery = WikipediaCategoryDiscovery(
    categories=[
        "Category:Foods_by_country",
        "Category:Chinese_cuisine",
        "Category:Japanese_cuisine",
    ],
    languages=["en", "zh", "ja"],
)

# ── Run ──────────────────────────────────────────────────────

pipeline = Pipeline(
    discovery=discovery,
    http=http,
    extractor=extractor,
    quality=quality,
    output_dir=Path("data/markdown"),
)

stats = asyncio.run(pipeline.run())
print(stats)
```

---

## 6. Sync/Async Swap

The pipeline code is `async`. To go fully synchronous (test, debug, single-threaded crawl), swap one line at the composition root:

```python
# Production — async concurrent
http = RateLimitedClient(AiohttpClient(), policy)

# Test / debug — sync single-thread
http = RateLimitedClient(RequestsClient(), policy)
```

`RequestsClient.fetch()` is `async def` that internally calls `loop.run_in_executor()` for the blocking `requests.get()`. The pipeline stays async — **no `if sync/async` branch anywhere**.

---

## 7. File Layout

```
src/pipeline/
├── interfaces.py                # UrlDiscovery, HttpClient, ContentExtractor,
│                                #   ContentFilter, DedupFilter
├── model.py                     # HttpResponse, FilterResult, PipelineStats, ErrorEntry, RatePolicy
├── pipeline.py                  # Pipeline orchestrator (imports interfaces.py only)
│
├── discovery/
│   ├── wiki.py                  # WikipediaCategoryDiscovery
│   ├── sitemap.py               # SitemapDiscovery
│   └── seed_list.py             # SeedListDiscovery
│
├── http/
│   ├── aiohttp_client.py        # AiohttpClient
│   ├── requests_client.py       # RequestsClient
│   └── rate_limited.py          # RateLimitedClient (decorator over HttpClient)
│
├── extractor/
│   ├── trafilatura_ext.py       # TrafilaturaExtractor
│   ├── html2text_ext.py         # Html2TextExtractor
│   └── composite.py             # CompositeExtractor (primary → fallback chain)
│
├── quality/
│   ├── min_length.py            # MinLengthFilter
│   ├── language.py              # LanguageFilter
│   ├── food_relevance.py        # FoodRelevanceFilter
│   ├── boilerplate.py           # BoilerplateFilter
│   ├── simhash_dedup.py         # SimHashDedup
│   ├── exact_hash_dedup.py      # ExactHashDedup
│   └── composite.py            # QualityDedup (filters + dedup)
│
├── seeds/
│   ├── wiki_categories.json     # Seed categories for Wikipedia discovery
│   └── recipe_urls.txt          # Manual seed list for recipe sites
│
└── run.py                       # Composition root — wires everything, kicks off Pipeline.run()
```

---

## 8. Data Sources

### 8.1 Wikipedia (~40%)

| Source | Language | Discovery | Est. Pages |
|--------|----------|-----------|------------|
| `en.wikipedia.org` — food categories | en | `WikipediaCategoryDiscovery` | ~1200 |
| `zh.wikipedia.org` — 饮食分类 | zh | `WikipediaCategoryDiscovery` | ~800 |
| `ja.wikipedia.org` — 食文化カテゴリ | ja | `WikipediaCategoryDiscovery` | ~300 |

### 8.2 Recipe Sites (~50%)

| Site | Language | Discovery | Est. Pages |
|------|----------|-----------|------------|
| 下厨房 (xiachufang.com) | zh | `SitemapDiscovery` | ~800 |
| 美食天下 (meishichina.com) | zh | `SitemapDiscovery` | ~500 |
| Allrecipes.com | en | `SitemapDiscovery` | ~400 |
| Serious Eats | en | `SitemapDiscovery` | ~200 |
| Just One Cookbook | en/ja | `SitemapDiscovery` | ~200 |
| Cookpad (cookpad.com) | ja | `SitemapDiscovery` | ~200 |

### 8.3 Edge Content (~10%)

- `SeedListDiscovery` from manually curated food blog URLs
- Diet-specific sites for dietary enum coverage
- Multi-version dish pages for VARIANT_OF coverage

---

## 9. Quality Filters Detail

### 9.1 Filter Pipeline

| # | Filter | Threshold | Action |
|---|--------|-----------|--------|
| 1 | `MinLengthFilter` | ≥ 500 chars | Discard shorter |
| 2 | `LanguageFilter` | Target language ≥ 60% of text | Discard |
| 3 | `FoodRelevanceFilter` | ≥ 2 food keywords matched | Discard non-food |
| 4 | `BoilerplateFilter` | < 30% known boilerplate | Discard |

### 9.2 Food-Relevance Keywords

Per-language keyword sets. Page must contain ≥ 2 to pass.

```
EN: ingredient, recipe, dish, cuisine, cooking, sauté, boil, bake, roast,
    fry, steam, simmer, grill, seasoning, spice, sauce, marinade, dough, batter

ZH: 食材, 食谱, 烹饪, 做法, 调料, 炒, 煮, 蒸, 炸, 烤, 炖, 焖, 拌,
    酱汁, 腌, 面粉, 切, 火候, 步骤, 原料, 配料

JA: 食材, レシピ, 料理, 調理, 煮る, 焼く, 炒める, 蒸す, 揚げる,
    調味料, ソース, 漬ける, 切る, 火加減, 手順, 材料
```

### 9.3 Deduplication Strategy

```
Normalize → SimHash 64-bit → Hamming distance ≤ 3 → Keep longest per cluster
```

**Normalization** before hashing: lowercase, collapse whitespace, strip URLs/timestamps/boilerplate lines, remove markdown formatting for comparison only.

---

## 10. Storage Layout

```
d:\FatBB\data\
├── raw_html/                        # Original HTML (reprocessable)
│   ├── wiki_en/<pageid>.html
│   ├── wiki_zh/<pageid>.html
│   └── <source>/<slug>.html
│
├── markdown/                        # Cleaned Markdown (deliverable)
│   ├── wiki_en/<pageid>.md
│   ├── wiki_zh/<pageid>.md
│   └── <source>/<slug>.md
│
├── index.jsonl                      # One line per page: metadata + quality info
├── errors.jsonl                     # Failed pages with error details
├── dedup_report.json                # Duplicate groups and which file was kept
│
└── logs/
    └── crawl_<timestamp>.log
```

---

## 11. Estimated Volumes

| Stage | Count |
|-------|-------|
| URLs discovered | ~4000–6000 |
| Successfully crawled | ~3500–5000 |
| After quality filters | ~3000–4000 |
| After dedup (unique) | **~2500–3500 Markdown files** |

---

## 12. Dependencies

```
aiohttp>=3.9            # Async HTTP (AiohttpClient)
requests>=2.31          # Sync HTTP fallback (RequestsClient)
trafilatura>=1.12       # HTML → Markdown extraction
langdetect>=1.0.9       # Language detection
simhash>=2.1.2          # Near-duplicate detection
tqdm>=4.66              # Progress bars
```

No GPU. No LLM calls. Runs on CPU.

---

## 13. What the Pipeline Does NOT Do

| Not Done Here | Done Where |
|---------------|------------|
| Extract structured JSON (ingredients, steps, etc.) | Fine-tuned 3B model |
| Translate content to English | Fine-tuned 3B model |
| Label training data | Separate labeling step (bootstrap with Claude API) |
| Resolve entity identity (merge "Kung Pao Chicken" ↔ "宫保鸡丁") | Dedup + model extraction layer |
| Normalize ingredient names | Model extraction layer |
| Generate training splits | Separate packaging step |

The pipeline produces exactly one deliverable: **clean, deduplicated Markdown files indexed by `index.jsonl`**.

---

## 14. Risks & Mitigations

| Risk | Probability | Impact | Mitigation |
|------|-----------|--------|------------|
| Recipe site blocks crawler IP | Medium | Medium | `RateLimitedClient` with conservative delays; honest User-Agent; proxy rotation if needed |
| Wikipedia dump more efficient than API | Low | Low | API fine at 2000-3000 pages; switch to dump if >5000 |
| trafilatura drops content on unusual layouts | Low | Medium | Raw HTML saved; reprocess with different params or `CompositeExtractor` fallback |
| Many 404/redirect on recipe sites | Medium | Low | Logged to `errors.jsonl`; expected churn |
| Language misclassification (zh/ja confusion) | Low | Low | `langdetect` handles mixed text well; keyword overlap mitigates |
| 30%+ of URLs are non-food noise | Medium | Low | `FoodRelevanceFilter` catches most; false negatives on edge cases are rare |
