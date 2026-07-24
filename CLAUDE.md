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

**Phase 1: Data Collection and Corpus Validation** ← we are here

- [x] KG schema design
- [x] Pipeline architecture design
- [x] Implement abstract interfaces and data models
- [x] Implement Wikipedia, sitemap, and optional bounded HTML-link discovery
- [x] Implement HTTP rate limiting, extraction fallback, quality filters, and SimHash dedup
- [x] Implement raw HTML/index/error output plus restart-safe checkpoints
- [x] Run pipeline → collected **5,303** clean Markdown files (exceeded 2,500–3,500 target)

## Pipeline Operational Status

- Sitemap crawls use `src/pipeline/seeds/sitemaps.txt`; each line is an entry sitemap URL.
- `--follow-links --link-depth N` enables same-host HTML link expansion. Directory pages are traversal-only; content filters decide final corpus eligibility.
- Checkpoints persist completed URLs, sitemap branches, pending link URLs, depths, and depth-deferred URLs. A deferred URL runs only after the configured link depth is raised sufficiently.
- Checkpoints are bound to the discovery composition. Changing link-following mode with the same output directory is deliberately rejected.
- **Corpus complete:** 5,303 accepted Markdown documents (58 MB) from 2 recipe sites (Well Plated ~3,150, RecipeTin Eats ~2,180). No extraction failures. 16 permanent HTTP errors (403/404/410).
- **Deferred URLs are comment-pagination noise:** URLs beyond `--link-depth` are almost exclusively `/comment-page/N/` variants. These share the same recipe body as the canonical article — SimHash correctly flags them as near-duplicates. Raising depth recovers nothing useful; adding fresh sitemap seeds is the way to grow coverage.
- Wikipedia category discovery has not been exercised in the final crawl run; the corpus is purely English-language recipe content. Multilingual coverage from zh/ja Wikipedia is pending.

## Known Follow-up Work

1. Review the completed crawl for source, language, and content-quality balance before labeling. The count target is exceeded, but the corpus is 100% English from 2 domains — multilingual diversity is missing.
2. Run Wikipedia category discovery (`--categories`) to add zh/ja food article coverage and balance the source mix.
3. Continue validating sitemap children, not only sitemap roots, when adding sources; anti-bot controls have blocked otherwise valid-looking sitemap seeds.
4. Use a fresh output directory for a full link-following crawl when migrating from checkpoints created before discovery-state persistence.
5. Add more recipe-site sitemap seeds (Simply Recipes, Spend With Pennies, Gimme Some Oven, etc.) to broaden domain coverage beyond the current 2 sites.

**Phase 2: Model Fine-Tuning** (not started)

- [ ] Bootstrap labeling (Claude API, 500–1000 seed)
- [ ] QLoRA fine-tune Qwen2.5-3B-Instruct on RTX 4060
- [ ] Auto-label remaining corpus with v1 model
- [ ] Train v2 on full 3000–5000 labeled set

**Phase 3: KG Construction** (not started)

- [ ] Neo4j schema creation
- [ ] JSON → Cypher mapping layer
- [ ] Batch import pipeline
- [ ] Cross-source entity resolution
