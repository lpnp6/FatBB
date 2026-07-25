# Data Acquisition Pipeline Design

> Version: v1.2
> Date: 2026-07-25
> Scope: Raw data collection — crawl HTML, extract clean Markdown, deduplicate, store.
> Architecture: Interface-driven with dependency inversion.
> Status: **Implemented.** English recipe corpus complete (5,564 docs).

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
completed URL? ── yes ──► Skip page fetch
        │ no
        ▼
HttpClient.fetch(url)
        │
        ▼  HttpResponse (html, status, url, headers)
        │
UrlDiscovery.observe_page()  # optional HTML-link discovery hook
        │
        ▼
UrlDiscovery.should_save() ── no ──► Keep links, skip corpus storage
        │ yes
        ▼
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

The pipeline is source-agnostic: the same orchestration supports category, sitemap,
and link-following discovery. Its concrete behavior also includes raw HTML persistence,
restart checkpoints, and per-URL completion tracking.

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

    def observe_page(self, url: str, html: str, headers: dict[str, str]) -> None:
        """Optional hook for discoveries that learn from fetched HTML."""

    def should_save(self, url: str) -> bool:
        """Whether the fetched URL may become corpus content."""
        return True

    def checkpoint_state(self) -> dict[str, Any]: ...
    def restore_state(self, state: dict[str, Any]) -> None: ...
    def checkpoint_type(self) -> str: ...
```

| Concrete Implementation | Source |
|-------------------------|--------|
| `WikipediaCategoryDiscovery` | Wikipedia API `categorymembers` with pagination |
| `SitemapDiscovery` | Parse `/sitemap.xml`, yield `<loc>` entries |
| `LinkFollowingDiscovery` | Decorate another discovery with bounded same-host HTML links |
| `SeedListDiscovery` | Read local `.txt` or `.json` file |

#### Implemented sitemap and HTML traversal

`SitemapDiscovery` recursively parses `sitemapindex` documents until it reaches
`urlset` documents. It stores `pending`, `completed`, `yielded`, and the currently
active sitemap in its checkpoint state. On restart, completed sitemap branches are
skipped, while an active sitemap is reparsed to avoid losing URLs after an interruption.

For sitemap runs, child sitemap names containing `author`, `category`, `image`,
`page`, `tag`, or `video` are excluded. URL candidates reject static assets. With
`--follow-links`, category/tag/author/search *pages* are still fetched as navigation
pages: their links are expanded but they are not saved as Markdown.

`LinkFollowingDiscovery` performs breadth-first HTML expansion. It normalizes URLs,
requires HTTP(S) and the same host, rejects static assets, tracks the shallowest known
depth, and queues only links within `--link-depth`. URLs beyond that depth are logged
and stored in `deferred_by_depth`; they become eligible only when a later run raises
the configured depth.

> **Practical note on depth:** deferred URLs are predominantly comment-pagination pages
> (`/comment-page/N/`). These pages share the same recipe body as the canonical article
> URL — only the user comment section differs. SimHash correctly identifies them as
> near-duplicates after stripping URLs and dates, so raising `--link-depth` primarily
> recovers pages that will be filtered. To meaningfully grow the corpus, add new
> sitemap sources rather than drilling deeper into an already-exhausted domain.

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

### 4.1 Current implementation details

The executable implementation extends the illustrative flow above with the following
restart-safe behavior:

1. Create the output and raw-HTML directories, then restore `checkpoint.json` and
   accepted URLs from `index.jsonl`.
2. Skip a completed page URL before requesting it.
3. After a successful request, save raw HTML and call `discovery.observe_page()` before
   extraction. This lets directory pages contribute outbound links without becoming
   corpus documents.
4. Call `discovery.should_save()`; navigation pages are marked complete and skipped
   before Markdown extraction.
5. Save accepted Markdown, append source metadata to `index.jsonl`, and atomically
   update the checkpoint after every completed URL.

The checkpoint includes page completion, quality/dedup state, and discovery state. It
also records `discovery_type`; a run with a different discovery composition (for
example, changing `--follow-links`) fails before crawling rather than overwriting an
incompatible link queue or deferred URLs.

---

## 5. Composition Root

`run.py` is the **only** file that imports concrete classes. Everything else imports only interfaces. The following snippet illustrates the dependency-injection shape; the current CLI wiring and sitemap options are specified immediately after it.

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
    output_dir=Path("data"),
)

stats = asyncio.run(pipeline.run())
print(stats)
```

### 5.1 Current CLI wiring

```bash
# Wikipedia category discovery (default)
PYTHONPATH=src python -m pipeline.run --categories src/pipeline/seeds/wiki_categories.json

# Recursive sitemap discovery
PYTHONPATH=src python -m pipeline.run --sitemap src/pipeline/seeds/sitemaps.txt

# Sitemap discovery plus bounded same-host HTML expansion
PYTHONPATH=src python -m pipeline.run \
  --sitemap src/pipeline/seeds/sitemaps.txt \
  --follow-links \
  --link-depth 2
```

The composition root uses `AiohttpClient`, wrapped by `RateLimitedClient`. Rate-limit
delays are **no longer hardcoded**: `_resolve_robots_delays()` fetches each host's
`robots.txt` on startup via the un-rate-limited inner HTTP client and parses
`Crawl-delay`, building the `per_domain_delay` mapping automatically. Wikipedia
mode falls back to `{"wikipedia.org": 0.2, "default": 2.0}`.

The extraction layer uses `CompositeExtractor` (`TrafilaturaExtractor` →
`Html2TextExtractor`). The quality chain runs minimum-length, language,
food-relevance, boilerplate, and SimHash checks.

When `--sitemap` is supplied, it overrides category discovery. `--follow-links`
wraps the sitemap discovery with `LinkFollowingDiscovery`; without it, navigation
URLs from sitemaps are excluded before fetching.

### 5.2 Pipeline improvements since v1.1

| Improvement | File | Description |
|---|---|---|
| robots.txt auto-detection | `run.py` | `_resolve_robots_delays()` reads each host's `Crawl-delay` before constructing the rate limiter; no manual configuration |
| Sitemap gzip support | `discovery/sitemap.py` | `.xml.gz` child sitemaps served as `application/octet-stream` are auto-decompressed via gzip magic-byte (`\x1f\x8b`) detection |
| Pagination depth flattening | `discovery/link_following.py` | `/page/N/` links keep the same crawl depth to prevent false deferral; `comment-page-N` chains still count against the depth budget |
| Seed re-injection on restore | `discovery/sitemap.py` | new sitemap URLs added to `sitemaps.txt` are merged into pending on checkpoint restore, preventing silent loss |
| Raw bytes in HttpResponse | `model.py`, `http/aiohttp_client.py` | `HttpResponse.raw` preserves the original response bytes for gzip detection and future binary processing |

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
│   ├── link_following.py        # LinkFollowingDiscovery + URL rules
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
│   ├── recipe_urls.txt          # Manual seed list for recipe sites
│   └── sitemaps.txt             # Sitemap entry URLs, one per line
│
├── README.md                     # Usage, traversal, checkpoint, and output guide
└── run.py                        # Composition root and CLI
```

---

## 8. Data Sources

### 8.1 Recipe Sites (~100% of current corpus)

| Site | Language | Discovery | Actual Pages |
|------|----------|-----------|--------------|
| Well Plated | en | `SitemapDiscovery` | ~3,380 |
| RecipeTin Eats | en | `SitemapDiscovery` | ~2,180 |
| RecipeTin Meals (redirect alias) | en | `SitemapDiscovery` | 1 |

Total from recipe sites: **~5,564**. Current sitemap entries live in
`src/pipeline/seeds/sitemaps.txt`.

### 8.2 Chinese Recipe Sites (attempted — blocked)

| Site | Sitemap | Content Pages | Blocker |
|------|---------|---------------|---------|
| 下厨房 xiachufang.com | ✅ 1,565 child sitemaps | ❌ | 302 → CAPTCHA human verification |
| 豆果美食 douguo.com | ✅ 1,071 child sitemaps | ❌ | 403 Forbidden |

Both serve sitemap indexes and child sitemaps but block all content-page access
regardless of User-Agent or crawl-delay. Infrastructure support for `.xml.gz`
sitemaps and robots.txt delay auto-detection was added; the sites are left in
`sitemaps.txt` commented out for future retry.

### 8.3 Wikipedia (~0% — not yet exercised)

| Source | Language | Discovery | Status |
|--------|----------|-----------|--------|
| `en.wikipedia.org` — food categories | en | `WikipediaCategoryDiscovery` | Pending |
| `zh.wikipedia.org` — 饮食分类 | zh | `WikipediaCategoryDiscovery` | Pending |
| `ja.wikipedia.org` — 食文化カテゴリ | ja | `WikipediaCategoryDiscovery` | Pending |

Wikipedia category discovery is implemented but deprioritized. The English-first
strategy targets proving the full pipeline (label → fine-tune → KG import) before
investing in multilingual expansion.

### 8.4 Edge Content (~0%)

- `SeedListDiscovery` from manually curated food blog URLs — not yet exercised
- Additional English recipe-site sitemap seeds (Simply Recipes, Spend With Pennies, etc.)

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
Normalize → Tokenize → SimHash 64-bit → Hamming distance ≤ 3 → Discard duplicate
```

SimHash is a locality-sensitive hash: similar documents produce similar hashes, so
near-duplicates can be detected by comparing bit patterns rather than raw text.

#### 9.3.1 Normalization

Before fingerprinting, content is aggressively normalized so superficial differences
don't affect the hash:

```python
normalized = re.sub(
    r"https?://\S+|\d{4}[-/]\d{1,2}[-/]\d{1,2}|[`*_>#]",
    " ",
    content.lower(),
)
```

| Pattern | Removes | Why |
|---------|---------|-----|
| `https?://\S+` | All URLs | Same article on different domains / CDN paths |
| `\d{4}[-/]\d{1,2}[-/]\d{1,2}` | Date strings (2024-07-23, 2024/07/23) | Publish dates differ, body is identical |
| `` [`*_>#] `` | Markdown formatting tokens | Extraction differences between trafilatura / html2text |

After regex stripping, whitespace is collapsed to single spaces.

#### 9.3.2 Tokenization

```python
tokens = re.findall(r"[\w぀-ヿ㐀-鿿]{2,}", normalized)
```

Tokens are **2+ character sequences** drawn from:
- `\w` — ASCII word characters (ingredient, recipe, sauté, …)
- `぀-ヿ` — Japanese Hiragana + Katakana (レシピ, 調理, …)
- `㐀-鿿` — CJK Unified Ideographs (食材, 烹饪, 炒, …)

The `{2,}` minimum avoids noise from single-character punctuation and CJK particles.

#### 9.3.3 Weighted 64-bit Fingerprint

Each token is hashed with **BLAKE2b** (8-byte digest) to produce a 64-bit vector. The
fingerprint is constructed by **bit-wise weighted voting** across all tokens:

```
weights = [0] * 64
for each token:
    value = BLAKE2b(token, 8 bytes) → int
    for bit in 0..63:
        if value has bit set:   weights[bit] += 1
        else:                   weights[bit] -= 1

fingerprint = sum(1 << bit for each bit where weights[bit] >= 0)
```

A token that overwhelmingly appears across similar documents "votes" consistently for
the same bit direction. Noise tokens (ads, random IDs) contribute weak or neutral votes
that cancel out. The result is a stable 64-bit integer where structurally similar
content lands on the same or very close bit patterns.

#### 9.3.4 Hamming Distance Threshold

```python
def is_duplicate(self, content: str) -> bool:
    fingerprint = self._fingerprint(content)
    return any(
        (fingerprint ^ existing).bit_count() <= 3
        for existing in self._fingerprints
    )
```

Two documents are considered near-duplicates when their 64-bit fingerprints differ in
**≤ 3 bits** (Hamming distance ≤ 3). With a 64-bit space, this translates to
roughly **95%+ content similarity**. The threshold is deliberately strict: false
positives (killing a novel dish because it shares cooking verbs with another) are more
expensive at corpus-building time than false negatives (letting a near-duplicate
through).

#### 9.3.5 What It Catches — and What It Doesn't

| Scenario | Caught? | Reason |
|----------|---------|--------|
| Same recipe, different site (syndication) | ✅ Yes | URLs stripped; body text dominates the fingerprint |
| Same article, different URL params (`?lang=en`) | ✅ Yes | URLs stripped before tokenization |
| Different publish date, same body | ✅ Yes | Date patterns removed in normalization |
| Page with extra ad/nav blocks | ✅ Yes | Core content tokens outweigh boilerplate noise |
| Two different chicken stir-fry recipes | ❌ No | Ingredient lists and step descriptions diverge enough |
| Same dish in different languages (en vs zh) | ❌ No | Token sets are disjoint; SimHash sees unrelated texts |
| Short page (< 500 chars) | ❌ N/A | Already rejected by `MinLengthFilter` |

SimHash is a **content-based** filter, not a semantic one. It won't recognize that
"Kung Pao Chicken" and "宫保鸡丁" are the same dish — that cross-lingual entity
resolution belongs to the Phase 2 model extraction layer.

---

## 10. Storage Layout

```
data/
├── markdown/                        # Accepted Markdown, URL-derived stable filenames
├── raw_html/                        # Original HTML, retained before extraction/filtering
├── index.jsonl                      # One accepted document per line with source metadata
├── errors.jsonl                     # Fetch, extraction, and quality errors
├── checkpoint.json                  # Page, discovery, and dedup restart state
└── crawl.log                         # Console-equivalent operation log by default
```

`checkpoint.json` is atomically replaced after a completed URL. It records completed
page URLs, quality state, sitemap branch state, HTML pending queues, URL depths,
depth-deferred URLs, and the discovery implementation type.

---

## 11. Volumes

| Stage | Estimated | Actual (final crawl, 2026-07-25) |
|-------|-----------|-----------------------------------|
| URLs discovered | ~4,000–6,000 | 8,512 |
| Successfully crawled | ~3,500–5,000 | 7,554 |
| After quality filters | ~3,000–4,000 | 5,564 |
| After dedup (unique) | **~2,500–3,500** | **5,564** |
| Extraction failures | — | 0 |
| Permanent HTTP errors | — | 58 |

The cumulative `index.jsonl` holds 5,564 entries, exceeding the original 2,500–3,500
target. 2,027 pages were filtered by quality/navigation checks and ~1,000
near-duplicates were caught by SimHash — predominantly comment-pagination pages and
print-friendly variants.

**Current limitation:** the corpus is 100% English from 2 recipe-site domains.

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
