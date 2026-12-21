# 006: Vector and hybrid retrieval

Depends on 005 (harness, registry, BM25 baseline). Ships as 006a to 006e (see Delivery).

## Problem

BM25 scores nDCG@10 0.691 and recall@20 0.612 on the 005 harness. It only finds products that
share words with the query. It is weakest where shoppers and the catalog use different words:

| Class (n ≥ 5) | nDCG@10 | recall@20 (n) |
| --- | --- | --- |
| Cabinet and Drawer Pulls | 0.305 | 0.063 (4) |
| Sofa & Console Tables | 0.483 | 0.100 (2) |

This spec adds dense retrieval with Gemini embeddings stored in pgvector, and a hybrid that fuses
BM25 and vector results with Reciprocal Rank Fusion. Both are scored on the same harness, against
the same baseline.

Text sizes (measured 2026-12-09 on `data/wands/`):

- Products: 42,994. The four BM25 fields joined come to 22.4M characters. Mean 522 characters,
  p99 1,709, max 4,297 (about 1,100 tokens).
- Queries: 480, 10,070 characters in total.

## Questions and answers

From the brief:

- **Which model?** `gemini-embedding-2` on Vertex AI (Agent Platform), project
  `shopsense-dev-516305`, Application Default Credentials. It is Google's latest embedding model
  ("Stable" since April 2026). We chose it over `gemini-embedding-001` (text-only, takes task
  types) so later work can add product images to the same embedding space.
- **Which text?** The same four fields as BM25: `name`, `product_class`, `category_hierarchy`,
  `description`. `features` stays out, as in 005.
- **Pay once?** Yes. Every vector is cached on disk, keyed by product_id and the hash of the
  exact text sent. A re-run only embeds new or changed text.
- **Batch calls?** Not possible on Vertex for this model: one text per request (see Pre-check).
  Calls run in parallel instead, and the cache commits in chunks of 100.
- **Storage?** A pgvector column added by an Alembic migration, with an HNSW index on cosine distance.
- **Hybrid?** RRF with k = 60, fusing BM25 top-100 and vector top-100.
- **Tests?** No network. A fake embedder in unit tests. In the full WANDS test, an embedder that
  only reads the cache.

Confirmed in review:

- **Dimensions?** 1536 in a `vector(1536)` column. pgvector's HNSW indexes at most 2,000
  dimensions on `vector`, so the full 3,072 would need `halfvec`. Google lists 768, 1536 and
  3072 as the recommended sizes.
- **Document vs query task types?** `gemini-embedding-2` rejects the `task_type` field. The
  documented replacement is a prompt prefix (see Embeddings).

Decided here (say so in review if wrong):

- **Cache format.** One SQLite file, `data/embeddings/cache.sqlite` (`data/` is already
  gitignored). It comes with Python, so no new dependency. It commits after every chunk, so a
  crashed run resumes, and it is one file to back up.
- **Online calls, not batch prediction.** Vertex batch prediction would halve a cost of about
  $1.20, but it needs a Cloud Storage bucket and JSONL staging. Not worth it at this size.
- **Field layout.** `name` is the document title in Google's documented format. The other three
  fields are the text.

## Scope

What's in:

- Package `api.embeddings` in `apps/api/src/api/embeddings/`:
  - `text.py`: `document_text(row)` and `query_text(query)`, which build the exact string sent.
  - `cache.py`: `VectorCache` over SQLite.
  - `embed.py`: the `Embedder` protocol, `embed_texts()` (cache lookup, chunking, normalising,
    cache write) and `CacheOnlyEmbedder`.
  - `vertex.py`: `VertexEmbedder`, the only code that talks to Google.
  - `embed_products.py`: the CLI that fills `products.embedding`.
- Migration `0002_add_product_embedding.py`.
- `api.retrieval.vector` and `api.retrieval.hybrid`, registered as `vector` and `hybrid`.
- New deps for api: `google-genai` and `pgvector`, added with `uv add --package api`.
- `.env.example`: `GOOGLE_CLOUD_PROJECT=shopsense-dev-516305` and `GOOGLE_CLOUD_LOCATION=us`.
  Neither is a secret, and there is no key: auth is ADC.
- `conftest.py`: an autouse guard that makes `google.genai.Client` raise, like `no_openai`.
- Results: `vector.summary.json` and `hybrid.summary.json`, the table below, rows added to 005's
  Baseline table, and decision record `docs/decisions/0001-retriever.md` (promised in 005).

What's out:

- Reranking (cross-encoder or LLM). That is the next spec, scored against the winner here.
- Postgres full-text search as the lexical leg. Hybrid uses the in-memory `bm25s` index.
- Tuning RRF k, the depth of 100, field weights or HNSW parameters. One configuration, measured.
  Tuning is a later spec.
- Product images and multimodal embeddings.
- An API endpoint or MCP `search_catalog` tool.
- `gemini-embedding-001` as a second retriever.

## Embeddings

Model facts, from Google's docs (read 2026-12-09):

| | `gemini-embedding-2` |
| --- | --- |
| Output size | 3072 by default. 128 to 3072 through `output_dimensionality`, which truncates (Matryoshka). Recommended: 768, 1536 or 3072. |
| Normalised at 1536 | Yes ("auto-normalizes truncated dimensions"). **Pre-check: L2 norm 1.000000 on all 3.** We normalise again anyway: it is cheap, and cosine on unit vectors is then exact. |
| Input limit | 8,192 tokens per request context. Excess is silently truncated. Our longest product is about 1,100 tokens. |
| Task types | Not supported: "You cannot use the `task_type` field". Use prompt prefixes. |
| Several texts in one call | **Not on Vertex.** The SDK sends this model to the `embedContent` API, which takes one `content` per request. Passing 3 `Content`s raised `ValueError: The embedContent API for this model only supports one content at a time` (pre-check). On the Gemini Developer API, a list of plain strings returns one combined vector. Either way: **one text per call.** |
| Quota | Global: 60,000 requests/min, 200M input tokens/min. |
| Locations | `global`, `us`, `eu` documented. **Pre-check: `us` works** (no 404), so `global` was not tried. |
| Output | **Pre-check: 3 calls → 3 vectors, each of length 1536.** |
| SDK | `genai.Client(vertexai=True, project=..., location="us")`, then `client.models.embed_content(model="gemini-embedding-2", contents=Content(...), config=EmbedContentConfig(output_dimensionality=1536))`, one `Content` per call. |

Sources: the Vertex text embeddings API reference, task types, multimodal embeddings and quotas
pages under `docs.cloud.google.com/gemini-enterprise-agent-platform/`, and
`aistudio.google.com/docs/embeddings`.

**Text sent** (the documented retrieval prefixes):

```
document: "title: {name} | text: {product_class} {category_hierarchy} {description}"
query:    "task: search result | query: {query}"
```

NULL fields are skipped and the rest joined with one space. An empty `name` becomes `title: none`,
as the docs specify. The full string, prefix included, is what gets hashed and embedded.

**Calls and chunks.** Vertex takes one text per request (see the table), so the catalog is 42,994
requests, and throughput comes from running them in parallel. `embed_texts` hands the embedder
chunks of at most 100 texts and commits each finished chunk to the cache. `VertexEmbedder.embed`
sends a chunk's texts as separate `embed_content` calls from a thread pool (8 workers), each call
with one `Content`, and returns the vectors in input order. 8 workers stay far below the
60,000 requests/min quota. 006c's first run took 3,467.9 s for 42,994 calls (see Storage).
Errors 429 and 5xx retry per call with exponential backoff, 5 attempts at most, then the run
stops. Every finished chunk is already in the cache.

**Cache.** Table `vectors(model, dims, key, text_sha256, vector BLOB, created_at)`, primary key
`(model, dims, key, text_sha256)`. `key` is `product:<product_id>` or `query`. The vector is
1536 float32 values after normalising (6 KB each, about 265 MB for the catalog). A change to the
model, the size, the prefix or any field changes the key, so that text is embedded again. Rows
under old keys are left in place.

**Normalising and checks.** `embed_texts` divides each vector by its L2 norm. It raises if a
vector has the wrong length, is all zeros, or contains NaN, and it raises if the embedder returns
a different number of vectors than texts it was sent. So a misread response fails loudly.

**Cost estimate.** Prices are from Google's Gemini API pricing page. The Vertex pricing page could
not be read on 2026-12-09. Check the real charge in Cloud Billing after the first run.

| | Texts | Tokens (est.) | Price per 1M | Cost |
| --- | --- | --- | --- | --- |
| Products | 42,994 | ~5.9M | $0.20 | ~$1.18 |
| Queries | 480 | ~6k | $0.20 | < $0.01 |
| **Total, paid once** | | | | **~$1.20** |

Token estimate: 22.4M characters ÷ 4 ≈ 5.6M, plus about 8 prefix tokens × 42,994 ≈ 0.35M. Queries:
10,070 ÷ 4 + 480 × 8 ≈ 6k. Even at 3 times the estimate it stays under $4. One request per text
changes the request count, not the token count, so the cost stays the same.
`embed_products --dry-run` prints the live count, the estimated tokens and the estimated cost
without calling Google.

## Pre-check (before 006b)

A throwaway script, not in the repo: `~/scratch/gcp/precheck_embedding.py`. It embeds 3 product
texts in the document format with `gemini-embedding-2`, `output_dimensionality=1536`, each as its
own `Content`. It tries location `us` first and `global` on a 404, then prints the vector count,
each length and each L2 norm. It needs ADC (`gcloud auth application-default login`).

```
python3.10 ~/scratch/gcp/precheck_embedding.py     # any Python with google-genai and numpy
```

Result, 2026-12-09, google-genai 2.33.0:

```
location us ...
  3 contents in one call: refused by SDK (The embedContent API for this model only supports one content at a time.)
  works at location: us
  vector count: 3 (must be 3)
  [0] length 1536 (must be 1536)  L2 norm 1.000000
  [1] length 1536 (must be 1536)  L2 norm 1.000000
  [2] length 1536 (must be 1536)  L2 norm 1.000000
  PASS
```

What it changed in this spec: one text per call with a thread pool, not 100 texts per call. It
also confirmed `GOOGLE_CLOUD_LOCATION=us`. The repo will lock a newer google-genai than 2.33.0.
006b re-runs this script with the repo's version (`uv run --package api python ...`) and updates
this section if the behaviour differs.

**Re-run, 2026-12-10, google-genai 3.9.0 (the locked version).** PASS at `us`, 3 vectors of 1536,
L2 norms 1.000000 / 1.000001 / 1.000000. One difference: 3.9.0 accepts several `Content`s per
`embed_content` call and returns one vector per text (cosine 1.0 / 0.9993 / 1.0 against single
calls); 2.33.0 refused. Decision: keep one text per call (criterion 28). Batching is a later
optimisation and needs a measured request count first, since we do not know if 3.9.0 sends one
request or loops on the client.

## Storage

Migration `0002`:

```sql
CREATE EXTENSION IF NOT EXISTS vector;
ALTER TABLE products ADD COLUMN embedding vector(1536);        -- nullable until embedded
CREATE INDEX products_embedding_hnsw ON products
  USING hnsw (embedding vector_cosine_ops);                    -- m=16, ef_construction=64 (defaults)
```

The downgrade drops the index and the column. It leaves the extension in place, because other
objects may use it. `test_migrations.py`'s `EXPECTED_COLUMNS` gains `("embedding", "vector", "YES")`.

`embed_products` reads `product_id` and the four fields, embeds whatever is missing from the cache
through `embed_texts`, then writes every product's vector with batched `UPDATE`s in one
transaction. It is idempotent: a second run makes no embedding calls and writes the same values.

```
uv run --env-file .env --package api python -m api.embeddings.embed_products [--dry-run] [--cache PATH]
```

Stdout: `products 42994   cached 0   embedded 42994   calls 42994   est. tokens 5.9M   <wall time>`.
Exit 0 on success. Exit 1 on any error: no `DATABASE_URL`, no ADC, `GOOGLE_CLOUD_PROJECT` unset,
retries exhausted, or a vector check failed.

**First run (006c):** 42,994 products, 42,994 calls, 3,467.9 s wall time, est. $1.15.

## Retrievers

**`vector`.** The factory builds `VertexEmbedder` (ADC, `GOOGLE_CLOUD_PROJECT`,
`GOOGLE_CLOUD_LOCATION`) and the cache, then checks that no product has a NULL `embedding`. If
any do, it raises with the count and the `embed_products` command to run. `search(query, k)`:

1. Embed `query_text(query)` through `embed_texts`. A query seen before is a cache hit.
2. In one transaction: `SET LOCAL hnsw.ef_search = 200`, then
   `SELECT product_id, embedding <=> :q AS d FROM products ORDER BY embedding <=> :q LIMIT :k`.
   pgvector's HNSW returns at most `ef_search` rows, 40 by default. Without this setting, hybrid's
   top-100 would silently come back as 40.
3. Sort by `(d, product_id)` in Python. Adding `product_id` to the SQL `ORDER BY` would stop
   Postgres from using the index.

Config copied into the summary: model, dims, prefixes, `ef_search`, HNSW `m` and
`ef_construction`, distance `cosine`.

**`hybrid`.** The factory builds `bm25_factory(engine)` and the vector retriever above.
`search(query, k)`:

```
for each leg in (bm25, vector):  ranking = leg.search(query, 100)
score(p) = Σ over legs containing p of 1 / (60 + rank_leg(p))      # ranks from 1
return the top k by score descending, then product_id ascending
```

A product found by only one leg still scores. BM25 can return fewer than 100, because it drops
zero scores; the vector leg always returns 100. Config: `rrf_k: 60`, `depth: 100`, and both legs'
configs.

Registry after 006: `{"bm25": ..., "vector": vector_factory, "hybrid": hybrid_factory}`. Nothing
else in the harness changes.

Setup, once per machine: `gcloud auth application-default login`. The Vertex AI API must be
enabled on `shopsense-dev-516305`, and the user needs `roles/aiplatform.user`.

## Results

Run order: migrate, then `embed_products` (pays for products), then
`python -m api.search_eval --retriever vector` (pays for the 480 queries), then
`--retriever hybrid` (all cache hits).

| Retriever | nDCG@10 | recall@20 | labelled@10 | Cabinet and Drawer Pulls nDCG / recall | Sofa & Console Tables nDCG / recall | Measured |
| --- | --- | --- | --- | --- | --- | --- |
| bm25 | 0.691 | 0.612 | 0.83 | 0.305 / 0.063 | 0.483 / 0.100 | 2026-12-07 (005c) |
| vector | 0.738 | 0.676 | 0.84 | 0.544 / 0.725 | 0.812 / 0.650 | 2026-12-21 (re-measure) |
| hybrid | 0.748 | 0.672 | 0.86 | 0.495 / 0.537 | 0.782 / 0.500 | 2026-12-21 (006e) |

n for every row: nDCG 479, recall 379. Pulls: 5 and 4. Sofa & Console: 5 and 2.

The vector row is a re-measure on the rebuilt dev database (pgvector 0.8.7). The 2026-12-10 run
on the old machine gave 0.741 / 0.683. The small drift is HNSW approximation on a rebuilt index.

`vector` sets `hnsw.iterative_scan = off` explicitly, because pgvector 1.0.0 turned it on by
default. The test image and `compose.yaml` pin pgvector 0.8.7-pg16.

Search latency, vector, 2026-12-21: p50 525 ms / p95 811 ms. Query embeddings were not cached on
this machine, so this includes one Vertex call per query. Hybrid: p50 23 ms / p95 78 ms, build
8.1 s. Every query embedding was a cache hit, so hybrid's figure leaves out the Vertex call and
is not comparable to vector's. Earlier vector runs, 2026-12-10: first run p50 589 ms / p95 701 ms
(includes embedding each query through Vertex); cached run p50 9 ms / p95 22 ms (pgvector search
alone).

Per-query comparison on nDCG@10 (n = 479, paired bootstrap, 10,000 resamples, seed 0):

| Pair | Hybrid wins / losses / ties | Mean difference | 95% CI |
| --- | --- | --- | --- |
| hybrid − bm25 | 246 / 96 / 137 | +0.057 | [+0.042, +0.073] |
| hybrid − vector | 166 / 150 / 163 | +0.011 | [−0.002, +0.023] |

Hybrid beats bm25 clearly. Against vector the interval includes 0, so quality is a tie.
Decision: [0001](../decisions/0001-retriever.md).

**Target:** hybrid beats bm25 on both nDCG@10 and recall@20. No test enforces this, because the
numbers can't be known before the run. If hybrid misses, the retrievers still merge, the table
records the miss, and decision record 0001 keeps bm25. Read any change smaller than about 0.01
with care: compare per-query files (`bm25.json` against `hybrid.json`) before calling it a win.

## Acceptance criteria

Numbering continues from 005. Unit tests use `FakeEmbedder` (in `tests/fakes.py`). It is a
deterministic bag-of-words hash into 1536 dimensions, so texts that share words get close vectors.
It returns vectors that are not normalised, and it counts calls. No test reaches Google.

| # | Criterion | Test |
| --- | --- | --- |
| 22 | `document_text` gives `title: Sofa \| text: Sofas Furniture / Living a blue sofa` for a full row, skips NULL fields, and gives `title: none` for an empty name. `query_text("sofa")` gives `task: search result \| query: sofa`. | `test_embedding_text` |
| 23 | `embed_texts` with an empty cache calls the embedder for every text. A second call with the same keys and texts makes no call and returns identical vectors. Changing one product's text re-embeds only that product. | `test_cache_hits_and_misses` |
| 24 | 250 texts reach the embedder as 3 chunks (100, 100, 50), and each chunk is in the cache before the next one starts. | `test_chunking` |
| 25 | Returned and cached vectors have 1536 float32 values with an L2 norm of 1 (±1e-6). A wrong-length, all-zero or NaN vector, or a count mismatch, raises naming the text's key. | `test_vectors_checked_and_normalised` |
| 26 | If the embedder fails on the 3rd of 5 chunks, the first 2 chunks are already cached, and a re-run embeds only the remaining 3 chunks. | `test_cache_resume` |
| 27 | In tests, constructing `VertexEmbedder` raises the guard's error (the autouse `no_google` fixture). | `test_no_google_guard` |
| 28 | With an injected stub client, `VertexEmbedder.embed(["a", "b", "c"])` makes 3 `embed_content` calls, each with `model="gemini-embedding-2"`, exactly one `Content`, `output_dimensionality=1536` and no `task_type`. It returns 3 vectors in input order, even when the stub answers out of order. A 429 on one call is retried, and that call alone is sent again. | `test_vertex_request_shape` |
| 29 | After `upgrade head`: the `vector` extension exists, `products.embedding` is a nullable `vector(1536)`, and `products_embedding_hnsw` is an HNSW index using `vector_cosine_ops`. Downgrading to `0001` removes the index and the column. | `test_migration_adds_embedding` |
| 30 | `embed_products` on the 8-row fixture (`products_sample.tsv`) with `FakeEmbedder` fills every row with a unit vector. A second run makes 0 embedder calls. `--dry-run` prints the count and estimated tokens, makes no calls and writes nothing. | `test_embed_products` |
| 31 | `vector` on the 8-row fixture (`products_sample.tsv`) ranks the blue velvet sofa first for `blue velvet sofa`, honours `k`, and returns distinct ids. | `test_vector_ranks` |
| 32 | With 150 embedded products, `search(q, 100)` returns 100 ids (`ef_search` is raised above pgvector's default of 40). | `test_vector_depth` |
| 33 | The factory raises when any product has a NULL embedding, and the message names the count and the `embed_products` command. | `test_vector_requires_embeddings` |
| 34 | Equal distances order by `product_id` ascending, and two runs give identical results. | `test_vector_deterministic` |
| 35 | RRF: BM25 `[a, b, c]` and vector `[c, a, d]` with k = 60 give `[a, c, b, d]` (a = 1/61 + 1/62, c = 1/61 + 1/63). | `test_rrf[worked_example]` |
| 36 | RRF: a product in one list only is still ranked, equal scores order by `product_id`, and an empty BM25 list returns the vector order. | `test_rrf[one_leg]`, `test_rrf[ties]`, `test_rrf[empty_leg]` |
| 37 | `hybrid.search(q, 20)` asks each leg for 100 and returns at most 20 distinct ids. | `test_hybrid_depth` |
| 38 | The registry has exactly `bm25`, `vector` and `hybrid`, and the CLI accepts each name. | `test_registry_names` |
| 39 | On full WANDS (marker `wands`), with the real cache and `CacheOnlyEmbedder` (no network; a cache miss fails and names the command to run): `vector` and `hybrid` score n = 479 and n = 379, and each writes `<name>.json` and `<name>.summary.json`. `git check-ignore` ignores the first and not the second. | `test_full_wands_vector_hybrid` |

Criterion 21 from 005 (pytest and ruff pass) applies to every PR.

## Delivery

Five PRs, each under 300 changed lines (lockfile excluded). Estimates include tests.

| PR | Contents | Criteria | Est. lines |
| --- | --- | --- | --- |
| 006a | `embeddings/text.py`, `cache.py`, `embed.py` (protocol, `embed_texts`, `CacheOnlyEmbedder`), `tests/fakes.py`, `test_embeddings.py` | 22-26 | ~260 |
| 006b | `embeddings/vertex.py`, the `google-genai` dep, the `no_google` guard in `conftest.py`, `.env.example` | 27-28 | ~120 |
| 006c | Migration `0002`, the `pgvector` dep, `embed_products.py`, the `test_migrations.py` update, `test_embed_products.py`. After merge: run `embed_products` once against the dev database (about $1.20). | 29-30 | ~250 |
| 006d | `retrieval/vector.py` and its registry entry, `test_vector.py`, the first `vector.summary.json`, the vector row of the table | 31-34 | ~230 |
| 006e | `retrieval/hybrid.py` and its registry entry, `test_hybrid.py`, the full WANDS test, `hybrid.summary.json`, the hybrid row here and in 005's Baseline, `docs/decisions/0001-retriever.md` | 35-39 | ~280 |

006b depends on 006a. 006c depends on 006b. 006d depends on 006c and on the embedded dev
database. 006e depends on 006d.

## Open risks

- **The unlabelled = 0 bias hurts vector search most.** WANDS labels were pooled from lexical-era
  systems. Dense retrieval will surface relevant products nobody labelled, and they score 0.
  Watch `labelled@10`. If vector drops well below bm25's 0.83, the nDCG gap partly measures the
  labels, not the retriever. Label a sample by hand before concluding.
- **Pricing is unconfirmed for Vertex.** The estimate uses Gemini API prices. Check Cloud Billing
  after `embed_products`. The cache means the charge happens once.
- **42,994 requests, not 430.** One text per call makes the run's wall time depend on per-call
  latency and the worker count. Measured in 006c: 3,467.9 s (about 58 min) with 8 workers, so
  about 0.65 s per call (derived: wall time ÷ calls × 8 workers, assuming all workers stayed
  busy); query latency is in the Results note. If 8 workers is slow, raise the count: quota
  allows far more. If it is still slow, Vertex batch prediction (a JSONL in Cloud Storage, up to
  1M rows per job) is the fallback. That needs its own small spec for the bucket.
- **SDK behaviour can change.** The pre-check ran google-genai 2.33.0. A newer SDK could start
  accepting several contents per call, or send a plain list of strings as one combined vector
  (what the Gemini Developer API does). Criterion 25's count check fails loudly if a call ever
  returns the wrong number of vectors. Criterion 28 pins one `Content` per call.
- **HNSW is approximate.** Some true top-100 neighbours can be missed. With `ef_search = 200` at
  43k rows, the loss should be small, but it is not measured here. An exact-scan comparison is a
  cheap follow-up if vector numbers look odd.
- **First-run latency.** The first `vector` run embeds each query over the network, so its p50
  and p95 include a Vertex call. Later runs hit the cache and measure only Postgres. Production
  can't cache arbitrary queries, so the real latency is the first run's.
- **The index builds row by row.** The HNSW index exists before `embed_products` writes 43k rows,
  which is slower than building it after the load. At this size it is minutes, not hours. If it
  hurts, drop and recreate the index inside the CLI.
- **The `embedding` column does not record its model.** If the model or size changes, the column
  must be re-filled. Each summary's config records the model and size, and the cache key includes
  both, so a re-fill costs only new calls.
- **The model choice locks the vector space.** `gemini-embedding-2` and `-001` vectors are not
  compatible. Switching later means embedding everything again (about $1, plus a new column or a
  re-fill).
