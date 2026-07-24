# Agent Progress Tracker

> Last updated: 2026-07-24

## Current State

| Layer | Status | Deliverable |
|-------|--------|-------------|
| KG Schema | ✅ Done | [docs/schema-design.md](docs/schema-design.md) v1.2 |
| Pipeline Design | ✅ Done | [docs/data-pipeline-design.md](docs/data-pipeline-design.md) v1.0 |
| Pipeline Implementation | 🔲 Pending | `src/pipeline/` |
| Data Collection | 🔲 Pending | 2500–3500 Markdown files |
| Bootstrap Labeling | 🔲 Pending | 500–1000 seed labels (Claude API) |
| Model Fine-Tuning v1 | 🔲 Pending | QLoRA adapter on Qwen2.5-3B |
| Auto-Labeling | 🔲 Pending | 2000–3000 additional labels |
| Model Fine-Tuning v2 | 🔲 Pending | Final extraction model |
| KG Import | 🔲 Pending | Neo4j populated graph |

## Immediate Next Task

Implement `src/pipeline/` following the architecture in [data-pipeline-design.md](docs/data-pipeline-design.md):

1. `interfaces.py` + `model.py` — abstract base classes and data models
2. `pipeline.py` — `Pipeline` orchestrator (depends only on interfaces)
3. `discovery/wiki.py` — `WikipediaCategoryDiscovery`
4. `http/aiohttp_client.py` + `http/rate_limited.py` — HTTP layer
5. `extractor/trafilatura_ext.py` — `TrafilaturaExtractor`
6. `quality/*` — filter chain + SimHash dedup
7. `run.py` — composition root, wire everything and execute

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
