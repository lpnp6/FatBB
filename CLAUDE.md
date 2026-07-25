# FatBB — Food Knowledge Graph

Multi-source food knowledge graph. Crawl food pages from Wiki + recipe sites → fine-tuned 3B model extracts structured data → Neo4j knowledge graph.

## Tech Stack

| Layer | Choice | Details |
|-------|--------|---------|
| KG Database | Neo4j | Cypher queries, property graph model |
| Data Pipeline | Python 3.12+ | Async, interface-driven with dependency inversion |
| HTTP Client | aiohttp (prod) / requests (test) | Swappable via `HttpClient` interface |
| Content Extraction | trafilatura | HTML → clean Markdown, single extraction path |
| Fine-Tuning | Qwen2.5-3B-Instruct + QLoRA 4-bit | RTX 4060 8GB, rank 8–16 |
| Labeling Bootstrap | Claude API | First 500–1000 seed labels |

## Documentation

All docs in **English**. See [docs/](docs/).

| Document | Version | Content |
|----------|---------|---------|
| [schema-design.md](docs/schema-design.md) | v1.2 | Complete KG schema: 3 node types, 7 relationships, 12 enum sets, Cypher queries, multilingual strategy |
| [data-pipeline-design.md](docs/data-pipeline-design.md) | v1.1 | Implemented data acquisition pipeline: sitemap/link discovery, filters, checkpoints, and CLI |

## Architecture Decisions

1. **Everything in English** — docs, enum values, DB storage, model output. Multilingual input → English JSON output. Original names preserved in `aliases[]`.
2. **Dependency inversion** — Pipeline orchestrator imports only interfaces (`UrlDiscovery`, `HttpClient`, `ContentExtractor`, `QualityDedup`). Concrete impls injected at `run.py`.
3. **Rate limiting as decorator** — `RateLimitedClient` wraps any `HttpClient`. Retry, backoff, per-domain semaphore live outside business logic.
4. **`cooking_steps` as JSON array property** on Dish — not standalone nodes. Array order = cooking order. `ingredient_refs[]` links each step to ingredients.
5. **Ingredients form their own subgraph** via COMPLEMENTS, SUBSTITUTES, MAKES relationships.
6. **No structured extraction in pipeline** — pipeline produces only clean Markdown. JSON extraction is the fine-tuned model's job.
7. **`CONTAINS` edge** (Dish→Ingredient) with `amount`, `amount_normalized`, `is_essential`, `preparation` — not a simple attribute array.

## Project Structure

```
d:\FatBB\
├── CLAUDE.md                           # This file
├── AGENT.md                            # Progress tracker & task definitions
├── docs/
│   ├── schema-design.md                # KG schema (v1.2)
│   └── data-pipeline-design.md         # Pipeline design (v1.1)
├── src/
│   └── pipeline/                       # Implemented data pipeline
│       ├── interfaces.py
│       ├── model.py
│       ├── pipeline.py
│       ├── discovery/
│       │   └── link_following.py
│       ├── http/
│       ├── extractor/
│       ├── quality/
│       ├── seeds/
│       ├── README.md
│       └── run.py
└── data/                               # Active crawl output and restart state
    ├── raw_html/
    ├── markdown/
    ├── index.jsonl
    └── errors.jsonl
```

## Schema Summary

**Nodes**: Dish, Ingredient, Cuisine (hierarchical via `parent`)

**Relationships**:
- `CONTAINS` (Dish→Ingredient) — amount, amount_normalized, is_essential, preparation
- `BELONGS_TO` (Dish→Cuisine) — confidence, is_primary
- `VARIANT_OF` (Dish↔Dish) — variant_type (6 values), note
- `PAIRS_WITH` (Dish↔Dish) — context
- `COMPLEMENTS` (Ingredient↔Ingredient) — strength, context, note
- `SUBSTITUTES` (Ingredient↔Ingredient) — direction, impact, condition, note
- `MAKES` (Ingredient→Ingredient) — process, is_reversible, note

**LLM I/O**: Multilingual Markdown input → English JSON output per schema Section 7.

## Current Phase

**Phase 1: Data Collection** ← complete → **Phase 2: Model Fine-Tuning** ← we are here

- [x] KG schema design
- [x] Pipeline architecture design
- [x] Implement abstract interfaces and data models
- [x] Implement sitemap and optional bounded HTML-link discovery
- [x] Implement HTTP rate limiting, extraction fallback, quality filters, and SimHash dedup
- [x] Implement raw HTML/index/error output plus restart-safe checkpoints
- [x] Run pipeline → collected **5,564** clean Markdown files from 2 English recipe sites
- [ ] Bootstrap labeling (Claude API, 500–1000 seed)
- [ ] QLoRA fine-tune Qwen2.5-3B-Instruct on RTX 4060
- [ ] Auto-label remaining corpus with v1 model
- [ ] Train v2 on full labeled set

## Pipeline Operational Status

- Sitemap crawls use `src/pipeline/seeds/sitemaps.txt`; each line is an entry sitemap URL.
- `--follow-links --link-depth N` enables same-host HTML link expansion. Directory pages are traversal-only.
- **robots.txt auto-detection:** `_resolve_robots_delays()` reads each host's `Crawl-delay` on startup via un-rate-limited HTTP; no manual configuration needed.
- **Sitemap gzip support:** `.xml.gz` child sitemaps with `Content-Type: application/octet-stream` are auto-decompressed via gzip magic-byte detection.
- **Pagination depth flattening:** `/page/N/` links keep the same crawl depth to prevent false deferral; `comment-page-N` chains still count against depth budget.
- **Seed re-injection:** new sitemap URLs added to `sitemaps.txt` are merged into the pending worklist on checkpoint restore.
- Checkpoints are bound to the discovery composition. Changing link-following mode with the same output directory is deliberately rejected.
- **Corpus complete:** 5,564 accepted Markdown documents from 2 English recipe sites (Well Plated ~3,380, RecipeTin Eats ~2,180 + 1 redirect alias). No extraction failures.

### Chinese expansion attempted — blocked

| Site | Sitemap | Content Pages | Blocker |
|------|---------|---------------|---------|
| 下厨房 xiachufang.com | ✅ 1,565 child sitemaps | ❌ | 302 → CAPTCHA |
| 豆果美食 douguo.com | ✅ 1,071 child sitemaps | ❌ | 403 Forbidden |

Both serve sitemaps but block content-page access regardless of User-Agent or crawl delay. **Strategy: English-first.** Prove the full pipeline (label → fine-tune → KG import) with the existing English corpus before revisiting multilingual expansion.

## Known Follow-up Work

1. **Bootstrap labeling** — design prompt + JSON schema; run Claude API on 500–1000 seed documents.
2. Add more English recipe-site sitemap seeds (Simply Recipes, Spend With Pennies, Gimme Some Oven) to broaden domain coverage.
3. Chinese Wikipedia category discovery (`--categories`) remains a viable future path for zh/ja coverage.
4. Validate sitemap children, not only sitemap roots, when adding sources; anti-bot controls selectively block content pages while allowing sitemap access.

**Phase 3: KG Construction** (not started)

- [ ] Neo4j schema creation
- [ ] JSON → Cypher mapping layer
- [ ] Batch import pipeline
- [ ] Cross-source entity resolution
