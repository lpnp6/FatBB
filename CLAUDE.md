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
| [data-pipeline-design.md](docs/data-pipeline-design.md) | v1.0 | Data acquisition pipeline: DI architecture, 4 abstract interfaces, composition root pattern |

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
│   └── data-pipeline-design.md         # Pipeline design (v1.0)
├── src/
│   └── pipeline/                       # (planned) Data pipeline implementation
│       ├── interfaces.py
│       ├── model.py
│       ├── pipeline.py
│       ├── discovery/
│       ├── http/
│       ├── extractor/
│       ├── quality/
│       └── run.py
└── data/                               # (planned) Crawled data storage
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

**Phase 1: Data Pipeline Implementation** ← we are here

- [x] KG schema design
- [x] Pipeline architecture design
- [ ] Implement abstract interfaces
- [ ] Implement Wikipedia discovery + crawl
- [ ] Implement recipe site discovery + crawl
- [ ] Implement quality filters + dedup
- [ ] Run pipeline → collect 2500–3500 clean Markdown files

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
