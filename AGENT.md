# Agent Progress Tracker

> Last updated: 2026-07-24

## Current State

| Layer | Status | Deliverable |
|-------|--------|-------------|
| KG Schema | ✅ Done | [docs/schema-design.md](docs/schema-design.md) v1.2 |
| Pipeline Design | ✅ Done | [docs/data-pipeline-design.md](docs/data-pipeline-design.md) v1.1 |
| Pipeline Implementation | ✅ Done | `src/pipeline/` with sitemap, HTML-link, filter, and checkpoint support |
| Data Collection | 🟡 In progress | Sitemap crawl running; 2,400+ accepted Markdown files at last inspection |
| Bootstrap Labeling | 🔲 Pending | 500–1000 seed labels (Claude API) |
| Model Fine-Tuning v1 | 🔲 Pending | QLoRA adapter on Qwen2.5-3B |
| Auto-Labeling | 🔲 Pending | 2000–3000 additional labels |
| Model Fine-Tuning v2 | 🔲 Pending | Final extraction model |
| KG Import | 🔲 Pending | Neo4j populated graph |

## Immediate Next Task

Complete and assess the current crawl before beginning labeling:

1. Let the current sitemap crawl finish; review `index.jsonl`, `errors.jsonl`, and `crawl.log`.
2. Verify final accepted-document count, language mix, source mix, and duplicate rate against the 2500–3500 target.
3. Add or replace sitemap seeds only after verifying both the sitemap index and at least one child sitemap with the crawler User-Agent.
4. Decide whether the corpus needs more multilingual sources before bootstrap labeling.

## Pipeline Implementation Status

- `SitemapDiscovery` recursively resolves eligible sitemap indexes to URL sets and checkpoints completed/pending branches.
- `LinkFollowingDiscovery` optionally performs bounded, same-host HTML link expansion. Directory pages can expand links but are not saved as corpus content.
- URL candidates are normalized, deduplicated, limited to HTTP(S), and filtered for static assets; final corpus acceptance remains content-based.
- URLs beyond `--link-depth` are logged and persisted as deferred work. They resume only when a later run raises the depth limit.
- `Pipeline` saves raw HTML, appends accepted-document metadata to `index.jsonl`, records errors, restores checkpoints, and skips completed URLs.
- Checkpoints contain discovery type information; switching between `--follow-links` and normal sitemap mode with the same output directory is rejected rather than overwriting discovery state.

## Open Issues / Follow-up

1. **Crawl completion review** — Current collection is still active; do not treat intermediate file counts as the final corpus size.
2. **Source availability** — Website anti-bot behavior can allow a sitemap index but reject child sitemaps. Seeds require ongoing verification.
3. **Checkpoint migration** — Checkpoints created before discovery-state persistence do not contain link depths or deferred URLs. Resume them only for sitemap page completion, or use a fresh output directory for complete link-following recovery.
4. **Mode consistency** — A checkpoint is intentionally tied to its discovery composition. Use a separate output directory when changing `--follow-links` or discovery source strategy.
5. **Content scope** — URL rules reduce directory/static noise but do not semantically identify recipes; food relevance and deduplication remain the final corpus gate.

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
