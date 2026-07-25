# Distributed Crawling Design

> Version: v1.0
> Date: 2026-07-25
> Scope: Extend the single-process pipeline to multi-worker distributed crawling.
> Status: **Design — not yet implemented**

---

## 1. Motivation

The current pipeline is single-process. With 2 domains and conservative rate limits (1 req/s per domain, 2 s delay), it completes in hours. Growing to 10–20 domains plus Wikipedia (zh/ja/en), a single process becomes the bottleneck:

| Bottleneck | Single Process | Distributed |
|---|---|---|
| Domain parallelism | Sequential — worker switches between domains, each with 2 s delay | N workers crawl N domains concurrently |
| Throughput ceiling | ~1,800 pages/hour (1 domain, 0.5 req/s) | ~1,800 × D pages/hour (D = worker count, domain-affinitized) |
| Fault isolation | One crash stops everything | Workers restart independently |
| Memory (SimHash) | ~800 KB for 100K fingerprints — not the bottleneck | Shared via Redis, local cache |

**Goal**: run the same pipeline across multiple processes/machines with minimal changes to existing interfaces and business logic.

---

## 2. Architecture Decision: Seed Partitioning + Shared Dedup

### 2.1 Rejected Alternatives

| Approach | Verdict | Reason |
|---|---|---|
| Centralized Redis URL queue | ❌ | Breaks `UrlDiscovery` async-generator model; queue is SPOF; sitemap hierarchy lost |
| Pure static partition, no shared state | ❌ | Cross-worker duplicates waste bandwidth and risk IP bans; post-crawl dedup pass required |
| Full coordinator-worker RPC | ❌ | Overengineered for 10–20 domains; gRPC/custom protocol adds maintenance burden |

### 2.2 Chosen Architecture

```
┌──────────────────────────────────────────────────────────────────┐
│                        Redis (coordination only)                  │
│  ┌─────────────────────┐  ┌──────────────────────────────────┐  │
│  │ dedup:fingerprints   │  │ workers:<id>:heartbeat (optional) │  │
│  │ (Set of 64-bit ints) │  │ (String, TTL 60s)                 │  │
│  └─────────────────────┘  └──────────────────────────────────┘  │
└──────────────────────────────────────────────────────────────────┘
          │                              │
    ┌─────┴─────────┐            ┌───────┴───────────┐
    │   Worker 0    │            │    Worker 1        │
    │                │            │                    │
    │ Sitemap seeds │            │ Sitemap seeds      │
    │ [domain-a,    │            │ [domain-c]          │
    │  domain-b]    │            │                    │
    │                │            │ Full Pipeline:     │
    │ Full Pipeline │            │ discover→fetch→    │
    │ discover→fetch│            │ extract→quality    │
    │ →extract→     │            │ →save              │
    │ quality→save  │            │                    │
    │                │            │ Local dedup cache  │
    │ Local dedup    │            │ ↕ periodic sync    │
    │ cache ↕ sync   │            │                    │
    └────────────────┘            └────────────────────┘
          │                              │
    data/worker-0/                 data/worker-1/
          │                              │
          └──────────┬───────────────────┘
                     ▼
            data/merged/   (post-crawl merge step)
```

**Key principle**: each worker runs the **exact same `Pipeline`** with the **exact same interfaces**. The only difference is:
1. Each worker receives a **subset of sitemap seeds** (or category seeds).
2. The dedup component (`SimHashDedup`) is swapped for a **Redis-backed version** that shares fingerprints globally.
3. Workers write to **separate output subdirectories**, merged after all workers finish.

This preserves every existing interface and requires **zero changes** to `Pipeline`, `UrlDiscovery`, `HttpClient`, `ContentExtractor`, or the quality filter chain.

---

## 3. Domain Affinity — Rate Limiting Without Coordination

### 3.1 The Problem

`RateLimitedClient` enforces per-domain delays (`{host: delay_seconds}`) and per-domain semaphores (`max_concurrency_per_domain`). If two workers crawl the same domain, they must coordinate or they'll exceed the site's rate limit.

### 3.2 The Solution: Domain Affinity

**Each domain is assigned to exactly one worker.**

The coordinator partitions sitemap seeds by domain before workers start:

```python
# seeds = {"recipetineats.com": ["https://...sitemap_index.xml"],
#          "wellplated.com":    ["https://...sitemap_index.xml"],
#          "xiachufang.com":    ["https://...sitemap.xml"],
#          "douguo.com":        ["https://...sitemap.xml"]}

def partition_seeds(seeds: dict[str, list[str]], worker_count: int) -> list[dict[str, list[str]]]:
    """Distribute domains across workers, one domain → one worker."""
    domains = sorted(seeds.keys())
    partitions = [{} for _ in range(worker_count)]
    for i, domain in enumerate(domains):
        partitions[i % worker_count][domain] = seeds[domain]
    return partitions
```

Result:
- Worker 0: `recipetineats.com`, `xiachufang.com` — RateLimitedClient enforces delays for these domains only
- Worker 1: `wellplated.com`, `douguo.com` — RateLimitedClient enforces delays for these domains only

**No cross-worker rate limit coordination is needed.** Each worker's `RateLimitedClient` operates independently because domain sets are disjoint.

### 3.3 Wikipedia Edge Case

Wikipedia category discovery spans 3 languages on the same domain (`wikipedia.org`). Options:
- Assign all Wikipedia work to one worker (simple, sufficient for 3 languages × ~2K pages each)
- Split by language and use `{lang}.wikipedia.org` subdomain affinity (worker 0: en.wikipedia.org, worker 1: zh.wikipedia.org, worker 2: ja.wikipedia.org)

The subdomain approach is preferred — each language subdomain is its own rate-limiting key.

---

## 4. Distributed Dedup: `RedisSimHashDedup`

### 4.1 Why Share Dedup?

SimHash fingerprints must be **globally unique** — the same recipe may appear on multiple domains (syndication). Without shared dedup, workers accept duplicates independently, wasting downstream labeling budget.

### 4.2 Design

`RedisSimHashDedup` implements the same `DedupFilter` interface:

```python
class RedisSimHashDedup(DedupFilter):
    """SimHash dedup backed by Redis for cross-worker fingerprint sharing."""

    def __init__(
        self,
        redis: Redis,
        threshold: int = 3,
        sync_interval: int = 50,     # sync local cache every N mark_seen calls
        key: str = "dedup:fingerprints",
    ) -> None:
        self._redis = redis
        self._threshold = threshold
        self._sync_interval = sync_interval
        self._key = key
        self._local: list[int] = []          # fast-path cache
        self._mark_count: int = 0
        self._pending: list[int] = []        # batch-push to Redis

    def is_duplicate(self, content: str) -> bool:
        fingerprint = self._fingerprint(content)
        # 1. Check local cache (fast path, 99% of queries)
        if any(
            (fingerprint ^ existing).bit_count() <= self._threshold
            for existing in self._local
        ):
            return True
        # 2. On cache miss, check Redis directly (rare — only fingerprints
        #    added by other workers since last sync)
        #    Redis stores fingerprints as strings; we fetch all and compare.
        #    For 100K fingerprints, this is ~800 KB over the wire.
        #    A Lua script could do the Hamming-distance check server-side
        #    for better performance at scale.
        return self._check_redis(fingerprint)

    def mark_seen(self, content: str) -> None:
        fingerprint = self._fingerprint(content)
        self._local.append(fingerprint)
        self._pending.append(fingerprint)
        self._mark_count += 1
        if self._mark_count % self._sync_interval == 0:
            self._flush()

    def _flush(self) -> None:
        """Push pending fingerprints to Redis and pull remote additions."""
        if self._pending:
            # Redis SADD with multiple members
            self._redis.sadd(self._key, *map(str, self._pending))
            self._pending.clear()
        # Pull all fingerprints from Redis to refresh local cache
        # (only new ones since last sync — tracked via a separate counter key)
        self._refresh_local()

    def _refresh_local(self) -> None:
        """Reload all fingerprints from Redis into local memory."""
        members = self._redis.smembers(self._key)
        self._local = [int(m) for m in members]

    def _check_redis(self, fingerprint: int) -> bool:
        """Check fingerprint against Redis set. Falls back to full scan."""
        members = self._redis.smembers(self._key)
        return any(
            (fingerprint ^ int(m)).bit_count() <= self._threshold
            for m in members
        )

    def checkpoint_state(self) -> dict[str, Any]:
        return {"fingerprints": self._local}

    def restore_state(self, state: dict[str, Any]) -> None:
        restored = [v for v in state.get("fingerprints", []) if isinstance(v, int)]
        self._local = restored
        # Push restored fingerprints to Redis so other workers know about them
        if restored:
            self._redis.sadd(self._key, *map(str, restored))

    @staticmethod
    def _fingerprint(content: str) -> int:
        # Identical to existing SimHashDedup._fingerprint
        ...
```

### 4.3 Sync Strategy

```
Worker 0                          Redis                     Worker 1
   │                                │                          │
   │ mark_seen(fp_a) ──────────────►│                          │
   │ mark_seen(fp_b) ──────────────►│                          │
   │ ... (50 calls later)           │                          │
   │ _flush() ──────────────────────►│ SADD fp_a..fp_az        │
   │ SMEMBERS ◄─────────────────────│                          │
   │                                │                          │
   │                                │     ◄─────────────────── │ mark_seen(fp_x)
   │                                │     ────────────────────►│ SADD fp_x
   │                                │                          │ _flush()
   │                                │     ◄─────────────────── │ SMEMBERS
   │                                │     (gets fp_a..fp_az)   │
```

- **Push**: every `sync_interval` (50) accepted documents, batch-push pending fingerprints to Redis
- **Pull**: on the same interval, pull all fingerprints from Redis to refresh local cache
- **Cache miss**: if `is_duplicate` finds no match locally but the fingerprint exists in Redis (added by another worker since last sync), a direct Redis check catches it

### 4.4 Performance Bounds

| Corpus Size | Fingerprint Store | SMEMBERS Payload | Sync Cost (every 50 docs) |
|---|---|---|---|
| 5,000 | 40 KB | 40 KB | ~1 ms |
| 50,000 | 400 KB | 400 KB | ~5 ms |
| 500,000 | 4 MB | 4 MB | ~50 ms |

At 500K documents, we'd switch to a **delta sync** (tracking a `sync:version` counter) to avoid pulling the full set each time. This is well beyond the current scale target.

### 4.5 Alternative: Server-Side Hamming Check (Lua)

For higher scale, a Redis Lua script can run the Hamming-distance check server-side, avoiding the full SMEMBERS transfer:

```lua
-- check_fingerprint.lua
local new_fp = tonumber(ARGV[1])
local threshold = tonumber(ARGV[2])
local members = redis.call('SMEMBERS', KEYS[1])
for _, m in ipairs(members) do
    local existing = tonumber(m)
    local diff = new_fp ~ existing  -- bitwise XOR in Lua 5.1+
    -- Count set bits (Hamming distance)
    local count = 0
    while diff ~= 0 do
        count = count + (diff & 1)
        diff = diff >> 1
    end
    if count <= threshold then
        return 1  -- duplicate
    end
end
return 0  -- unique
```

This avoids transferring the full fingerprint set on every `is_duplicate` call. **Defer to v1.1** — the simple SMEMBERS approach handles 100K fingerprints without issue.

---

## 5. Worker Lifecycle

### 5.1 Startup Sequence

```
1. Parse CLI: --distributed --worker-id N --worker-count M --redis redis://localhost:6379
2. Connect to Redis, verify connectivity
3. Load sitemap seeds from sitemaps.txt
4. Partition seeds by domain → determine this worker's assigned domains
5. Build RateLimitedClient with only assigned domains in RatePolicy
6. Build RedisSimHashDedup (loads existing fingerprints from Redis)
7. Build SitemapDiscovery with assigned seeds
8. Run Pipeline (identical to single-process mode)
9. On completion: flush remaining fingerprints, write done marker
```

### 5.2 Checkpoint & Restart

Each worker maintains its **own** `checkpoint.json` in its output subdirectory. The checkpoint format is identical to the single-process version — no changes needed.

```python
# Worker output layout
data/
├── worker-0/
│   ├── markdown/
│   ├── raw_html/
│   ├── index.jsonl
│   ├── errors.jsonl
│   ├── checkpoint.json
│   └── crawl.log
├── worker-1/
│   ├── ...
└── merged/               # created by merge step
    ├── markdown/
    ├── raw_html/
    ├── index.jsonl
    └── errors.jsonl
```

On restart, a worker:
1. Restores its own `checkpoint.json` (completed URLs, discovery state)
2. Restores dedup state from Redis (global) + checkpoint (local)
3. Resumes crawling from where it left off

### 5.3 Graceful Shutdown

- SIGINT/SIGTERM → flush pending fingerprints to Redis, write checkpoint, exit
- The checkpoint ensures no completed URLs are re-fetched on restart
- Pending fingerprints that weren't flushed are re-derived on restart (dedup is idempotent)

---

## 6. Output Merging

### 6.1 Merge Script

After all workers finish, a simple merge step consolidates outputs:

```python
# distributed/merge.py
async def merge(output_dir: Path, worker_count: int) -> None:
    merged = output_dir / "merged"
    merged.mkdir(parents=True, exist_ok=True)

    for subdir in ["markdown", "raw_html"]:
        (merged / subdir).mkdir(exist_ok=True)

    with (merged / "index.jsonl").open("w", encoding="utf-8") as index_out, \
         (merged / "errors.jsonl").open("w", encoding="utf-8") as errors_out:

        for worker_id in range(worker_count):
            worker_dir = output_dir / f"worker-{worker_id}"

            # Hardlink markdown files (same filesystem, zero copy)
            for md_file in (worker_dir / "markdown").glob("*.md"):
                dest = merged / "markdown" / md_file.name
                if not dest.exists():
                    os.link(md_file, dest)  # hardlink

            # Hardlink raw HTML files
            for html_file in (worker_dir / "raw_html").glob("*.html"):
                dest = merged / "raw_html" / html_file.name
                if not dest.exists():
                    os.link(html_file, dest)

            # Concatenate index lines
            index_path = worker_dir / "index.jsonl"
            if index_path.exists():
                index_out.write(index_path.read_text(encoding="utf-8"))

            # Concatenate error lines
            errors_path = worker_dir / "errors.jsonl"
            if errors_path.exists():
                errors_out.write(errors_path.read_text(encoding="utf-8"))
```

Since filenames embed a 12-char URL hash (`url_to_filename`), collisions between workers are effectively impossible. Hardlinks avoid copying ~58 MB of Markdown.

### 6.2 Global Dedup Pass (Optional)

After merging, run a final dedup pass over the merged `index.jsonl` to catch any duplicates that slipped through due to sync timing:

```bash
PYTHONPATH=src python -m pipeline.distributed.dedup_pass --input data/merged
```

This reads all merged markdown files, recomputes SimHash fingerprints with the full set, and removes any near-duplicates. Expected to catch < 1% of documents (only those where two workers accepted similar content within the same sync window).

---

## 7. CLI & Configuration

### 7.1 New CLI Flags

```bash
# Coordinator mode — splits seeds, prints partition plan, optionally launches workers
PYTHONPATH=src python -m pipeline.run \
  --sitemap src/pipeline/seeds/sitemaps.txt \
  --distributed \
  --redis redis://localhost:6379 \
  --worker-count 4
  # If --worker-id is omitted, acts as coordinator (prints partition plan)

# Worker mode — runs one partition
PYTHONPATH=src python -m pipeline.run \
  --sitemap src/pipeline/seeds/sitemaps.txt \
  --distributed \
  --redis redis://localhost:6379 \
  --worker-id 0 \
  --worker-count 4
  # Each worker determines its own seed subset from worker-id and worker-count

# Standalone mode (backward compatible, no changes)
PYTHONPATH=src python -m pipeline.run \
  --sitemap src/pipeline/seeds/sitemaps.txt
```

### 7.2 Worker Seed Partitioning Logic

```python
def partition_for_worker(
    sitemap_urls: list[str],
    worker_id: int,
    worker_count: int,
) -> list[str]:
    """Each worker gets a disjoint subset of domains from the sitemap list."""
    # Group sitemap URLs by domain
    by_domain: dict[str, list[str]] = {}
    for url in sitemap_urls:
        domain = urlparse(url).hostname or url
        by_domain.setdefault(domain, []).append(url)

    # Assign domains round-robin to workers
    domains = sorted(by_domain.keys())
    assigned = [
        url
        for i, domain in enumerate(domains)
        if i % worker_count == worker_id
        for url in by_domain[domain]
    ]
    return assigned
```

---

## 8. Deployment

### 8.1 Single Machine (Multiple Processes)

```bash
# Start Redis (if not already running)
docker run -d --name redis-crawl -p 6379:6379 redis:7-alpine

# Launch workers as background processes
for i in 0 1 2 3; do
    PYTHONPATH=src python -m pipeline.run \
        --sitemap src/pipeline/seeds/sitemaps.txt \
        --distributed --redis redis://localhost:6379 \
        --worker-id $i --worker-count 4 \
        --output-dir data \
        &
done
wait

# Merge outputs
PYTHONPATH=src python -m pipeline.distributed.merge --output-dir data --worker-count 4
```

### 8.2 Docker Compose

```yaml
# docker-compose.yml
version: "3.8"
services:
  redis:
    image: redis:7-alpine
    volumes:
      - redis_data:/data

  worker:
    build: .
    command: >
      python -m pipeline.run
      --sitemap /app/src/pipeline/seeds/sitemaps.txt
      --distributed
      --redis redis://redis:6379
      --worker-id ${WORKER_ID}
      --worker-count ${WORKER_COUNT}
      --output-dir /data
    volumes:
      - ./data:/data
    depends_on:
      - redis
    deploy:
      replicas: 4
    environment:
      - WORKER_ID={{.Task.Slot}}
      - WORKER_COUNT=4

volumes:
  redis_data:
```

### 8.3 Kubernetes (Future)

For very large crawls (100+ domains), a Kubernetes Job with indexed completion:

```yaml
apiVersion: batch/v1
kind: Job
spec:
  completions: 4
  parallelism: 4
  completionMode: Indexed
  template:
    spec:
      containers:
        - name: worker
          env:
            - name: WORKER_ID
              valueFrom:
                fieldRef:
                  fieldPath: metadata.annotations['batch.kubernetes.io/job-completion-index']
            - name: WORKER_COUNT
              value: "4"
```

---

## 9. File Layout Changes

```
src/pipeline/
├── interfaces.py                    # Unchanged
├── model.py                         # Unchanged
├── pipeline.py                      # Unchanged
├── run.py                           # + distributed mode flags
│
├── distributed/                     # NEW
│   ├── __init__.py
│   ├── redis_dedup.py               # RedisSimHashDedup
│   ├── partition.py                 # Seed partitioning logic
│   ├── merge.py                     # Post-crawl output merger
│   └── dedup_pass.py               # Optional global dedup pass
│
├── discovery/                       # Unchanged
├── http/                            # Unchanged
├── extractor/                       # Unchanged
├── quality/                         # Unchanged
│   └── simhash_dedup.py            # Unchanged (local-only, kept for standalone mode)
│
└── seeds/                           # Unchanged
```

**Zero changes** to existing modules except `run.py` (new CLI flags).

---

## 10. Dependency Changes

```
redis[hiredis]>=5.0       # Async Redis client; hiredis for parsing performance
```

`hiredis` is optional but recommended — it's a C extension that speeds up Redis protocol parsing by ~10×.

---

## 11. Failure Modes & Recovery

| Failure | Impact | Recovery |
|---|---|---|
| Worker process crashes | Lost progress since last checkpoint | Restart worker; checkpoint + Redis state restore |
| Redis crashes | Workers can't sync dedup; local cache still works | Restart Redis; workers reconnect and re-sync on next flush |
| Redis data loss (no persistence) | All dedup state lost | Workers' local caches diverge; post-crawl global dedup pass fixes |
| Network partition (worker ↔ Redis) | `RedisSimHashDedup` falls back to local-only mode | Log warning; post-crawl dedup pass catches duplicates |
| Domain reassigned (worker count change mid-crawl) | Two workers crawl same domain | **Prevented**: worker count is immutable for a crawl session; change requires fresh output dir |
| Disk full on one worker | That worker fails; others continue | Free space, restart worker from checkpoint |

### 11.1 Redis Unavailability Grace Period

`RedisSimHashDedup` should degrade gracefully:

```python
def _flush(self) -> None:
    try:
        self._redis.sadd(self._key, *map(str, self._pending))
        self._pending.clear()
        self._refresh_local()
    except redis.RedisError:
        logger.warning("Redis unavailable; dedup operating in local-only mode")
        # Keep pending fingerprints — they'll be pushed on next successful flush
```

---

## 12. Implementation Sequence

| Phase | Step | Effort | Files |
|---|---|---|---|
| **1. Foundation** | Add `redis[hiredis]` dependency | 5 min | `requirements.txt` |
| **2. RedisDedup** | Implement `RedisSimHashDedup` | 1–2 h | `distributed/redis_dedup.py` |
| **3. Partition** | Implement seed partitioning logic | 30 min | `distributed/partition.py` |
| **4. CLI** | Add `--distributed`, `--redis`, `--worker-id`, `--worker-count` to `run.py` | 1 h | `run.py` |
| **5. Worker wiring** | Wire `RedisSimHashDedup` into the composition root when `--distributed` | 30 min | `run.py` |
| **6. Merge** | Implement post-crawl merge script | 30 min | `distributed/merge.py` |
| **7. Dedup pass** | Implement optional global dedup pass | 30 min | `distributed/dedup_pass.py` |
| **8. Docker** | Dockerfile + docker-compose.yml | 30 min | Root |
| **9. Test** | Integration test with 2 workers, 2 domains | 1 h | `tests/` |
| **Total** | | **~5–6 h** | |

---

## 13. Design Decisions Summary

| Decision | Choice | Rationale |
|---|---|---|
| Coordination model | Seed partition + shared dedup | Preserves existing interfaces; no Pipeline changes |
| URL distribution | Domain affinity (one domain → one worker) | Eliminates cross-worker rate limit coordination |
| Dedup sharing | Redis Set of 64-bit ints, periodic batch sync | Sufficient for 100K docs; simple; O(1) push, O(n) pull |
| Rate limiting | Each worker's `RateLimitedClient` handles only its assigned domains | No distributed rate limiter needed |
| Output | Per-worker subdirectory → post-crawl merge | No file locking; hardlinks avoid copy cost |
| Degradation | Local-only dedup fallback when Redis unavailable | Crawl continues; post-crawl dedup pass catches duplicates |
| Backward compatibility | `--distributed` flag is opt-in; standalone mode unchanged | Existing workflows continue unchanged |
| Interface changes | None | `RedisSimHashDedup` implements existing `DedupFilter` |

---

## 14. Open Questions

1. **Wikipedia partitioning**: should zh/ja/en Wikipedia run on separate workers (subdomain affinity) or one worker (simpler, sufficient throughput)? → **Recommend subdomain split** for parallelism.

2. **Sync interval tuning**: `sync_interval=50` is a starting point. Benchmark with real Redis latency to find optimal batch size.

3. **Redis persistence**: RDB snapshots every 5 min or AOF? → **RDB is sufficient** — dedup state is reconstructible from worker checkpoints if lost.

4. **Maximum worker count**: bounded by number of unique domains in seed list. With 4 configured domains, 4 workers max. Adding more seeds increases worker headroom.

5. **Monitoring**: expose Prometheus metrics (URLs crawled, errors, dedup hits) from each worker? → **Defer to v1.1**; crawl.log per worker is sufficient initially.
