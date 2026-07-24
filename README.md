# FatBB — Food Knowledge Graph

[![Python](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Phase](https://img.shields.io/badge/phase-1%20%E2%80%94%20Data%20Collection-yellow.svg)](.)

Multi-source food knowledge graph. Crawl food pages from Wikipedia + recipe sites → fine-tuned 3B model extracts structured data → Neo4j knowledge graph.

---

## Overview

FatBB builds a structured food knowledge graph by crawling multilingual food content (Wikipedia, recipe sites, food blogs), converting it to clean Markdown, and using a fine-tuned Qwen2.5-3B model to extract dishes, ingredients, cuisines, and their relationships into a Neo4j property graph.

### What You Can Query

| Question | Cypher |
|----------|--------|
| What can I make with chicken breast? | `MATCH (d:Dish)-[:CONTAINS]->(:Ingredient {id:"chicken-breast"}) RETURN d.name` |
| What substitutes exist for butter? | `MATCH (:Ingredient {id:"butter"})-[:SUBSTITUTES]-(alt) RETURN alt.name` |
| Sichuan dishes using Sichuan peppercorn? | Traverse `BELONGS_TO` + `CONTAINS` in one query |
| Dishes with similar taste profiles? | Array property overlap on `taste_profile` |
| What can soybeans be processed into? | `MATCH path = (:Ingredient {id:"soybean"})-[:MAKES*1..3]->(derived) RETURN ...` |

### Graph Schema at a Glance

```
        ┌──────────┐  BELONGS_TO   ┌──────────┐
        │ Cuisine  │◄──────────────│   Dish   │
        │(hierarch)│               │          │
        └──────────┘               │ steps[]  │
                                   └────┬─────┘
                                   CONTAINS {amount, normalized, is_essential, preparation}
                                        │
          ┌─────────────────────────────┼─────────────────────────┐
          ▼                             ▼                         ▼
    ┌──────────┐  COMPLEMENTS    ┌──────────┐  MAKES       ┌──────────┐
    │Ingredient│◄───────────────►│Ingredient│─────────────►│Ingredient│
    └──────────┘                 └──────────┘              └──────────┘
```

**3 node types** (Dish, Ingredient, Cuisine) · **7 relationship types** (CONTAINS, BELONGS_TO, VARIANT_OF, PAIRS_WITH, COMPLEMENTS, SUBSTITUTES, MAKES) · **12 enum sets**

---

## Project Phases

| Phase | Status | Key Deliverable |
|-------|--------|-----------------|
| **Phase 1** — Data Collection | 🟡 In progress | 2,500–3,500 clean Markdown files from multi-source crawl |
| **Phase 2** — Model Fine-Tuning | 🔲 Pending | QLoRA adapter on Qwen2.5-3B-Instruct, auto-labeling pipeline |
| **Phase 3** — KG Construction | 🔲 Pending | Neo4j schema, JSON→Cypher mapping, entity resolution |

**We are currently in Phase 1.** The pipeline has been built and is producing accepted documents. Final corpus quality review is pending.

---

## Tech Stack

| Layer | Choice |
|-------|--------|
| Data Pipeline | Python 3.12+, async, interface-driven |
| HTTP | `aiohttp` (prod) / `requests` (debug), swappable via `HttpClient` interface |
| Content Extraction | `trafilatura` → `html2text` fallback chain |
| Quality & Dedup | Language detection, food-relevance keywords, SimHash near-duplicate detection |
| Fine-Tuning | Qwen2.5-3B-Instruct + QLoRA 4-bit on RTX 4060 8GB |
| Bootstrap Labels | Claude API (500–1,000 seed) |
| KG Database | Neo4j with Cypher |

---

## Quick Start

### Prerequisites

- Python 3.12+
- Git

### Install

```bash
git clone <repo-url>
cd FatBB
pip install -r requirements.txt
```

### Run the Pipeline

```bash
# Sitemap discovery
PYTHONPATH=src python -m pipeline.run \
  --sitemap src/pipeline/seeds/sitemaps.txt \
  --output-dir data

# Sitemap with HTML link expansion
PYTHONPATH=src python -m pipeline.run \
  --sitemap src/pipeline/seeds/sitemaps.txt \
  --follow-links --link-depth 2 \
  --output-dir data

# Wikipedia category discovery
PYTHONPATH=src python -m pipeline.run \
  --categories src/pipeline/seeds/wiki_categories.json \
  --output-dir data
```

### Output

```
data/
├── markdown/        # Accepted Markdown documents
├── raw_html/        # Original HTML (enables extraction re-runs)
├── index.jsonl      # Source metadata per accepted document
├── errors.jsonl     # Fetch, extraction, and quality errors
├── checkpoint.json  # Restart-safe crawl state
└── crawl.log        # Operation log
```

The pipeline is **restart-safe**: re-run the same command to resume an interrupted crawl. Checkpoints track completed URLs, sitemap branch state, link queues, depths, dedup fingerprints, and the discovery type — the pipeline rejects incompatible mode switches at startup.

---

## Project Structure

```
FatBB/
├── README.md                             # This file
├── CLAUDE.md                             # AI coding assistant context
├── AGENT.md                              # Progress tracker & task definitions
├── requirements.txt                      # Python dependencies
│
├── docs/
│   ├── schema-design.md                  # Complete KG schema (v1.2)
│   └── data-pipeline-design.md           # Pipeline architecture & design (v1.1)
│
├── src/pipeline/
│   ├── interfaces.py                     # Abstract interfaces (UrlDiscovery, HttpClient, ...)
│   ├── model.py                          # Value objects (HttpResponse, FilterResult, ...)
│   ├── pipeline.py                       # Orchestrator — imports only interfaces
│   ├── run.py                            # Composition root & CLI
│   │
│   ├── discovery/                        # URL discovery implementations
│   │   ├── sitemap.py                    # Recursive sitemap index traversal
│   │   ├── wiki.py                       # MediaWiki categorymembers API
│   │   ├── link_following.py             # Bounded same-host HTML link expansion
│   │   └── seed_list.py                  # Plain-text / JSON seed lists
│   │
│   ├── http/                             # HTTP client implementations
│   │   ├── aiohttp_client.py             # Async production client
│   │   ├── requests_client.py            # Sync debug client (via run_in_executor)
│   │   └── rate_limited.py               # Decorator: per-domain delay, semaphore, retry
│   │
│   ├── extractor/                        # Content extraction
│   │   ├── trafilatura_ext.py            # Primary extractor
│   │   ├── html2text_ext.py              # Fallback extractor
│   │   └── composite.py                  # Primary → fallback chain
│   │
│   ├── quality/                          # Content quality & deduplication
│   │   ├── min_length.py                 # Minimum character count
│   │   ├── language.py                   # Language filter (zh/en/ja)
│   │   ├── food_relevance.py             # Per-language food keyword matching
│   │   ├── boilerplate.py                # Boilerplate ratio filter
│   │   ├── simhash_dedup.py              # 64-bit SimHash, Hamming distance ≤ 3
│   │   ├── exact_hash_dedup.py           # SHA-256 exact dedup
│   │   └── composite.py                 # Filter chain + dedup orchestrator
│   │
│   ├── seeds/                            # Seed data
│   │   ├── wiki_categories.json          # Wikipedia category seeds (en/zh/ja)
│   │   ├── sitemaps.txt                  # Sitemap entry URLs
│   │   └── recipe_urls.txt              # Manual recipe site URL list
│   │
│   └── README.md                         # Pipeline usage guide
│
├── scripts/
│   └── download_wikipedia_dumps.sh       # Offline Wikipedia dump downloader
│
└── data/                                 # Crawl output (gitignored)
```

## Architecture

FatBB follows **dependency inversion**: the pipeline orchestrator imports only abstract interfaces. Concrete implementations are injected at the composition root ([run.py](src/pipeline/run.py)).

```
Pipeline (orchestration — imports ONLY interfaces)
    │
    ├── UrlDiscovery        ← abstract    (Sitemap, Wikipedia, LinkFollowing, SeedList)
    ├── HttpClient          ← abstract    (AiohttpClient, RequestsClient, RateLimitedClient)
    ├── ContentExtractor    ← abstract    (Trafilatura, Html2Text, Composite)
    └── QualityDedup        ← abstract    (MinLength, Language, FoodRelevance, SimHash, ...)
```

**Key architectural decisions:**
- Rate limiting is a **decorator** (`RateLimitedClient` wraps any `HttpClient`) — not baked into business logic
- Sync/async swappable: change `AiohttpClient` → `RequestsClient` at the composition root, zero pipeline code changes
- Pipeline produces **only clean Markdown** — structured extraction is the fine-tuned model's job
- All enums, DB values, and model output in **English** — multilingual input → English JSON

## Documentation

| Document | Description |
|----------|-------------|
| [docs/schema-design.md](docs/schema-design.md) (v1.2) | Complete KG schema: node types, relationships, enums, Cypher queries, multilingual strategy, LLM output format |
| [docs/data-pipeline-design.md](docs/data-pipeline-design.md) (v1.1) | Pipeline architecture: interfaces, implementations, quality filters, checkpoint/restart, CLI |
| [src/pipeline/README.md](src/pipeline/README.md) | Pipeline usage guide: commands, discovery behavior, output layout, restart |
| [CLAUDE.md](CLAUDE.md) | AI coding assistant context |
| [AGENT.md](AGENT.md) | Progress tracker & task definitions |

## Data Sources

| Source | Language | Discovery | Est. Volume |
|--------|----------|-----------|-------------|
| Wikipedia (en/zh/ja) | en, zh, ja | `WikipediaCategoryDiscovery` | ~2,300 |
| RecipeTin Eats | en | `SitemapDiscovery` | ~500 |
| Well Plated | en | `SitemapDiscovery` | ~500 |
| Manual food blogs | mixed | `SeedListDiscovery` | ~200 |

Target corpus: **2,500–3,500 unique, clean Markdown documents.**

## License

MIT
