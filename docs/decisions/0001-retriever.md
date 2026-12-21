# 0001: Default retriever is hybrid (BM25 + vector, RRF)

Status: accepted, 2026-12-21. Spec: [006](../specs/006-vector-hybrid.md). Harness: [005](../specs/005-search-eval.md).

## Context

005 gave us a fixed way to score search and a BM25 baseline. 006 added dense retrieval and a
hybrid. We need one default retriever for the catalog search that the engines will call, and a
known list of where it is weak, so the reranking spec has a target.

## Options

| Retriever | What it is |
| --- | --- |
| bm25 | `bm25s`, 4 fields, in-memory. Exact-term matching. |
| vector | `gemini-embedding-2`, 1536 dims, pgvector HNSW, cosine, `ef_search` 200. |
| hybrid | RRF (k = 60) over the top 100 of bm25 and vector. |

## Numbers

All on the 480 WANDS queries, measured 2026-12-21 on the rebuilt dev database (pgvector 0.8.7).
nDCG n = 479, recall n = 379.

| Retriever | nDCG@10 | recall@20 | labelled@10 | p50 / p95 |
| --- | --- | --- | --- | --- |
| bm25 | 0.691 | 0.612 | 0.83 | 1 ms / 3 ms |
| vector | 0.738 | 0.676 | 0.84 | 525 ms / 811 ms (Vertex call per query) |
| hybrid | 0.748 | 0.672 | 0.86 | 23 ms / 78 ms (query embeddings cached) |

Per-query nDCG@10, paired bootstrap of the mean difference (10,000 resamples, seed 0):

| Pair | Hybrid wins / losses / ties | Mean difference | 95% CI |
| --- | --- | --- | --- |
| hybrid − bm25 | 246 / 96 / 137 | +0.057 | [+0.042, +0.073] |
| hybrid − vector | 166 / 150 / 163 | +0.011 | [−0.002, +0.023] |

Only nDCG@10 was bootstrapped. Recall@20 is within 0.004 between hybrid and vector.

Where hybrid loses to vector (classes with n ≥ 5):

| Class | vector nDCG / recall | hybrid nDCG / recall |
| --- | --- | --- |
| Cabinet and Drawer Pulls | 0.544 / 0.725 | 0.495 / 0.537 |
| Sofa & Console Tables | 0.812 / 0.650 | 0.782 / 0.500 |

## Decision

**Hybrid is the default retriever.**

- The 006 target is met: hybrid beats bm25 on both nDCG@10 (+0.057, CI above 0) and recall@20
  (0.672 against 0.612).
- Against vector the CI includes 0, so we call quality a tie. The tie-break is on the other
  properties: hybrid keeps exact-term matching (model numbers, sizes, brand names that embeddings
  blur), has the highest labelled@10 (0.86), and costs the same query embedding as vector.
- Vector alone is not chosen: it gives up exact-term matching for no measured gain.

## Consequences

- Every search needs one query embedding. Uncached, that is a Vertex call (vector's p50 of
  525 ms is mostly that call), so production latency is closer to vector's figure than to
  hybrid's 23 ms. Hybrid adds an in-memory BM25 index (about 8 s to build) to the vector path.
- Hybrid is worse than vector in two classes: **Cabinet and Drawer Pulls** and **Sofa & Console
  Tables**. BM25 was the weakest there (0.305 / 0.063 and 0.483 / 0.100), and fusion lets its
  poor ranking pull down vector's. Both classes have few queries (5 and 5; recall n 4 and 2), so
  this is a lead, not a finding. These two classes are the input to the reranking spec: score a
  reranker on them first, and check whether it recovers vector's recall there.
- RRF k, depth, field weights and HNSW parameters were not tuned. A later gain from tuning would
  change the margin over vector, not this decision.
- labelled@10 rises with hybrid (0.83, 0.84, 0.86), so the WANDS "unlabelled = 0" bias does not
  explain the gain.
- The vector leg sets `hnsw.iterative_scan = off` explicitly. The numbers here depend on it,
  and on pgvector 0.8.7 (pinned in the test image and `compose.yaml`).
- Managed baseline, measured 2026-12-21 outside this spec: Vertex AI Search (Agent Search),
  Standard edition, untuned, on the same 479 queries scored nDCG@10 0.775 and labelled@10 0.88
  (hybrid 0.748 / 0.86). The reranking spec must beat 0.775, not just 0.748.
