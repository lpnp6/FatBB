# FatBB Content Pipeline

This pipeline crawls food-related web pages, converts accepted pages to Markdown, and
keeps enough state to resume an interrupted crawl safely.

It is deliberately split into two jobs:

1. Discover candidate URLs from Wikipedia categories or XML sitemaps.
2. Fetch, extract, filter, deduplicate, and save food-related article content.

The pipeline does not perform structured information extraction or model labeling.

## Installation

Install the project dependencies, then run the module from the repository root:

```bash
pip install -r requirements.txt
PYTHONPATH=src python -m pipeline.run --help
```

## Basic usage

### Wikipedia category discovery

```bash
PYTHONPATH=src python -m pipeline.run \
  --categories src/pipeline/seeds/wiki_categories.json \
  --output-dir data/markdown
```

### Sitemap discovery

Pass a text file containing one sitemap entry URL per line. Blank lines and lines
beginning with `#` are ignored.

```bash
PYTHONPATH=src python -m pipeline.run \
  --sitemap src/pipeline/seeds/sitemaps.txt \
  --output-dir data/markdown
```

The included [`seeds/sitemaps.txt`](seeds/sitemaps.txt) is an example list.

### Sitemap discovery with HTML link expansion

```bash
PYTHONPATH=src python -m pipeline.run \
  --sitemap src/pipeline/seeds/sitemaps.txt \
  --follow-links \
  --link-depth 2 \
  --output-dir data/markdown
```

`--link-depth` counts HTML hops from a URL obtained directly from a sitemap:

```text
sitemap URL (depth 0)
  -> HTML link (depth 1)
    -> HTML link (depth 2)
```

## Discovery behavior

### Sitemap recursion

Sitemap indexes are followed recursively until URL sets are reached. The crawler keeps
an in-memory and checkpointed set of completed sitemap files, so a restart continues
with unfinished sitemap branches instead of reparsing completed branches.

Known directory-style child sitemaps, such as `category`, `tag`, `author`, `page`,
`image`, and `video` sitemaps, are excluded from the sitemap traversal. Article-like
child sitemaps such as `post-sitemap.xml` remain eligible.

### HTML link expansion

When `--follow-links` is enabled, every fetched HTML page is inspected for `<a href>`
links. A link is added to the crawl queue only when it:

- uses HTTP or HTTPS;
- remains on the same host as the source page;
- is not already known at an equal or shallower depth;
- is not a static asset such as an image, stylesheet, script, archive, or PDF.

Category, tag, author, and search pages are allowed as intermediate link-expansion
pages. They are fetched to discover article links, but are never saved as corpus
Markdown files. Final article eligibility is still decided by the content filters.

URLs beyond `--link-depth` are not discarded. They are logged and stored as deferred
work in the checkpoint. A later run processes them only after `--link-depth` is raised
to at least their recorded depth.

## Content acceptance

For each fetched page, the pipeline:

1. saves the raw HTML;
2. extracts Markdown with the configured extractor chain;
3. applies minimum-length, language, food-relevance, and boilerplate filters;
4. removes near-duplicates with SimHash;
5. saves accepted Markdown and appends source metadata to `index.jsonl`.

Directory pages are observed for outgoing links before they are excluded from corpus
storage.

## Output layout

With `--output-dir data/markdown`, output files are placed beside that directory:

```text
data/
├── markdown/        # accepted Markdown documents
├── raw_html/        # fetched source pages
├── index.jsonl      # metadata for accepted documents
├── errors.jsonl     # fetch, extraction, and quality errors
├── checkpoint.json  # restart state
└── crawl.log        # operational log, unless --log-file is supplied
```

## Restart and checkpoint behavior

The checkpoint records completed page URLs, deduplication state, sitemap branch state,
HTML link queues, link depths, and depth-deferred URLs.

Re-run the same command to resume a stopped crawl. Completed pages are not fetched or
saved again. An interrupted sitemap file is reparsed so that URLs after the interruption
are not lost, while completed sitemap branches are skipped.

The checkpoint also records the discovery implementation type. Do not switch between
`--follow-links` and non-link-following mode while reusing the same output directory:
the program intentionally stops before crawling if the stored discovery type differs.
Use the original mode, choose a different `--output-dir`, or remove the incompatible
checkpoint only when a fresh crawl is intended.

## Command-line options

```text
--output-dir PATH    Directory for accepted Markdown (default: data/markdown)
--categories PATH    Wikipedia category seed JSON
--sitemap PATH       Sitemap seed list; also available as --sitemap-file
--follow-links       Enable bounded, same-host HTML link expansion
--link-depth N       Maximum HTML link hops from sitemap URLs (default: 2)
--log-file PATH      Persistent operation log location
```

## Notes

- Observe each target site's terms of service, robots policy, and rate limits.
- A sitemap root may be accessible while its child sitemap files are blocked by a
  website's anti-bot controls. Check `crawl.log` for HTTP errors before treating a
  sitemap as a usable source.
- Use a separate output directory for each crawl configuration to keep checkpoints and
  outputs isolated.
