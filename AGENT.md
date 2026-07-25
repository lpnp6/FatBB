# Agent Progress Tracker

> Last updated: 2026-07-25

## Current State

| Layer | Status | Deliverable |
|-------|--------|-------------|
| KG Schema | ✅ Done | [docs/schema-design.md](docs/schema-design.md) v1.2 |
| Pipeline Design | ✅ Done | [docs/data-pipeline-design.md](docs/data-pipeline-design.md) v1.1 |
| Pipeline Implementation | ✅ Done | `src/pipeline/` with sitemap, HTML-link, filter, checkpoint, gzip support |
| Data Collection | ✅ Done | 5,564 accepted Markdown files, English recipe corpus |
| Bootstrap Labeling | 🔲 Pending | 500–1000 seed labels (Claude API) |
| Model Fine-Tuning v1 | 🔲 Pending | QLoRA adapter on Qwen2.5-3B |
| Auto-Labeling | 🔲 Pending | 2000–3000 additional labels |
| Model Fine-Tuning v2 | 🔲 Pending | Final extraction model |
| KG Import | 🔲 Pending | Neo4j populated graph |

## Immediate Next Task

English corpus is complete. **Proceed to Phase 2: Bootstrap Labeling.**

1. Design labeling prompt and JSON output schema (aligned with [schema-design.md](docs/schema-design.md) §7).
2. Run Claude API on 500–1000 seed documents; review and correct labels.
3. Prepare QLoRA fine-tuning dataset.

## Strategy Pivot (2026-07-25)

**English-first.** Chinese expansion attempted but blocked:

| Site | Status | Blocker |
|------|--------|---------|
| 下厨房 xiachufang.com | ❌ | 302 → CAPTCHA human verification |
| 豆果美食 douguo.com | ❌ | 403 on all content pages |

Both sites serve sitemaps but block content-page access regardless of User-Agent or crawl delay. Chinese Wikipedia remains an option for later but is deprioritized until the English pipeline is proven end-to-end.

## Crawl Summary (2026-07-25)

Final corpus from 2 English recipe sites + 1 redirect alias:

| Metric | Value |
|--------|-------|
| URLs discovered | 8,512 |
| Saved (accepted Markdown) | **5,564** |
| Filtered out (nav + quality) | 2,027 |
| Near-duplicates (SimHash) | ~1,000 |
| Extraction failures | 0 |
| Permanent HTTP errors | 58 |
| Source domains | recipetineats.com, wellplated.com (+ recipetinmeals.org.au) |

### Pipeline improvements applied

- **robots.txt delay auto-detection:** `_resolve_robots_delays()` reads each host's `Crawl-delay` before constructing the rate limiter.
- **Sitemap gzip support:** `.xml.gz` child sitemaps are auto-decompressed (gzip magic-byte detection).
- **Pagination depth flattening:** `/page/N/` pagination links keep the same crawl depth; `comment-page-N` chains still count against the depth budget.
- **Seed re-injection:** new sitemap URLs added to `sitemaps.txt` are merged into pending on checkpoint restore.
- **Checkpoint cleanup utilities:** pending/deferred queues can be inspected and purged per-domain.
