# Agent Progress Tracker

> Last updated: 2026-07-24

## Current State

| Layer | Status | Deliverable |
|-------|--------|-------------|
| KG Schema | ✅ Done | [docs/schema-design.md](docs/schema-design.md) v1.2 |
| Pipeline Design | ✅ Done | [docs/data-pipeline-design.md](docs/data-pipeline-design.md) v1.1 |
| Pipeline Implementation | ✅ Done | `src/pipeline/` with sitemap, HTML-link, filter, and checkpoint support |
| Data Collection | ✅ Done | 5,303 accepted Markdown files (58 MB), exceeded 2,500–3,500 target |
| Bootstrap Labeling | 🔲 Pending | 500–1000 seed labels (Claude API) |
| Model Fine-Tuning v1 | 🔲 Pending | QLoRA adapter on Qwen2.5-3B |
| Auto-Labeling | 🔲 Pending | 2000–3000 additional labels |
| Model Fine-Tuning v2 | 🔲 Pending | Final extraction model |
| KG Import | 🔲 Pending | Neo4j populated graph |

## Immediate Next Task

Crawl is complete. Before bootstrap labeling:

1. **Address multilingual gap** — corpus is 100% English from 2 recipe-site domains (Well Plated ~3,150, RecipeTin Eats ~2,180). Run Wikipedia category discovery (`--categories`) to add zh/ja food articles.
2. **Broaden domain coverage** — add 3–5 new recipe-site sitemap seeds to `src/pipeline/seeds/sitemaps.txt` (e.g. Simply Recipes, Spend With Pennies, Gimme Some Oven).
3. **Review corpus quality** — spot-check accepted Markdown from both domains for extraction fidelity, language misclassification, and food-relevance false positives.
4. **Decide on labeling scope** — whether to start labeling with the current English-only corpus or wait for multilingual expansion.

## Crawl Summary (2026-07-24)

Final sitemap run: `--follow-links --link-depth 5`

| Metric | Value |
|--------|-------|
| URLs discovered | 3,778 |
| Resumed (skipped) | 42 |
| Extraction failures | 0 |
| Filtered out (nav + quality) | 1,083 |
| Near-duplicates (SimHash) | 1,038 |
| **Saved** | **1,599** |
| Permanent HTTP errors | 16 (403/404/410) |
| Cumulative `index.jsonl` | **5,303** entries |

- **Duplicate rate:** ~39% of non-navigation fetched pages. Deferred URLs and filtered
  duplicates are almost exclusively `/comment-page/N/` pagination — SimHash correctly
  identifies these as near-duplicates of the canonical recipe page.
- **Raising `--link-depth` is ineffective:** deeper URLs are comment-pagination pages
  that share the same recipe body. Add new sitemap seeds instead.

## Pipeline Implementation Status

- `SitemapDiscovery` recursively resolves eligible sitemap indexes to URL sets and checkpoints completed/pending branches.
- `LinkFollowingDiscovery` optionally performs bounded, same-host HTML link expansion. Directory pages can expand links but are not saved as corpus content.
- URL candidates are normalized, deduplicated, limited to HTTP(S), and filtered for static assets; final corpus acceptance remains content-based.
- URLs beyond `--link-depth` are logged and persisted as deferred work. They resume only when a later run raises the depth limit. **In practice, deferred URLs are comment-pagination pages that SimHash will filter — raising depth recovers nothing useful.**
- `Pipeline` saves raw HTML, appends accepted-document metadata to `index.jsonl`, records errors, restores checkpoints, and skips completed URLs.
- Checkpoints contain discovery type information; switching between `--follow-links` and normal sitemap mode with the same output directory is rejected rather than overwriting discovery state.
- **`--output-dir data`** (v1.2): the output directory is now the root container; `markdown/`, `raw_html/`, `index.jsonl`, `errors.jsonl`, `checkpoint.json`, and `crawl.log` are all placed under it.

## Open Issues / Follow-up

1. **Multilingual gap** — Corpus is 100% English. Wikipedia zh/ja food articles need to be crawled before labeling to meet the multilingual design goal.
2. **Domain diversity** — Only 2 recipe sites (Well Plated, RecipeTin Eats). Broader domain coverage reduces site-specific extraction bias.
3. **Source availability** — Website anti-bot behavior can allow a sitemap index but reject child sitemaps. Seeds require ongoing verification with the crawler User-Agent.
4. **Checkpoint migration** — Checkpoints created before discovery-state persistence do not contain link depths or deferred URLs. Resume them only for sitemap page completion, or use a fresh output directory for complete link-following recovery.
5. **Mode consistency** — A checkpoint is intentionally tied to its discovery composition. Use a separate output directory when changing `--follow-links` or discovery source strategy.
6. **Content scope** — URL rules reduce directory/static noise but do not semantically identify recipes; food relevance and deduplication remain the final corpus gate.

## Key Constraints

- Model: Qwen2.5-3B-Instruct, QLoRA 4-bit, RTX 4060 8GB
- All enum values and DB storage in English
- Model input: multilingual Markdown → Output: English JSON
- Pipeline: no structured extraction, no labeling — clean Markdown only
- Architecture: dependency inversion, pipeline imports only interfaces

## Design Decisions Log

| Date | Decision | Rationale |
|------|----------|-----------|
| 2026-07-23 | CONTAINS as edge, not attribute array | Efficient bidirectional traversal; O(out-degree) vs O(N×M) |
| 2026-07-23 | Ingredient-to-ingredient relations (COMPLEMENTS, SUBSTITUTES, MAKES) | Upgrades ingredients from leaf nodes to interconnected subgraph |
| 2026-07-23 | `cooking_steps` as JSON array property on Dish | Array order = cooking order; no cross-dish sharing needed |
| 2026-07-23 | Extend `variant_type` from 4 to 6 enum values | `regional_version` + `school_version` cover multi-version dishes |
| 2026-07-24 | All docs, enums, DB values in English | Consistency; queries language-agnostic; model translates in single pass |
| 2026-07-24 | Multilingual model design | Input any language → model extracts + translates → English JSON |
| 2026-07-24 | Pipeline: no structured extraction | Separation of concerns; pipeline = clean text, model = structure |
| 2026-07-24 | Dependency inversion architecture | Pipeline imports only interfaces; concrete impls injected at run.py |
| 2026-07-24 | Rate limiting as decorator (`RateLimitedClient`) | Cross-cutting concern; not baked into business logic |
| 2026-07-24 | sync/async swappable via `HttpClient` interface | `AiohttpClient` for prod, `RequestsClient` for test/debug |
| 2026-07-24 | Recursive sitemap + optional HTML link discovery | Sitemap traversal supplies primary URLs; same-host HTML links extend coverage within an explicit depth limit |
| 2026-07-24 | Directory pages are traversal-only | Category/tag/author/search pages may yield article links but are never corpus deliverables |
| 2026-07-24 | Discovery-aware checkpoints | Persist sitemap branches, link queues, depths, and deferred URLs; reject incompatible discovery modes |
| 2026-07-24 | `--output-dir` as root container (v1.2) | `output_dir` is now `data/` (the root); markdown goes to `data/markdown/`, all other artifacts alongside. Simpler mental model than `data/markdown` + parent-derived paths. |
| 2026-07-24 | SimHash normalization (URLs, dates, markdown stripped) | Stripping superficial differences before fingerprinting ensures comment-pagination pages and cross-posted content are correctly identified as near-duplicates |
| 2026-07-24 | Depth increases are ineffective for this corpus | Deferred URLs are comment-pagination noise (`/comment-page/N/`); SimHash flags them as duplicates. Growing the corpus requires new sitemap seeds, not deeper traversal. |
