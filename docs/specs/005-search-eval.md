# 005: Search eval harness and BM25 baseline

Depends on 002b (the `products` table loaded with WANDS). Ships as 005a, 005b and 005c (see Delivery).

## Problem

Retrieval is next: BM25, then vector, hybrid and rerank. Without a fixed way to score search we
can't tell whether a new retriever is better or just different, and every retriever would be judged
by eyeballing a few queries. WANDS ships 480 real queries with human relevance labels, and nothing
in the repo uses them yet.

This spec adds one harness that scores any retriever the same way, and a BM25 baseline as the
first number every later retriever has to beat.

What the files contain (profiled 2026-12-01). Both are **tab-separated** despite the `.csv` name:

- `query.csv`: 480 rows, columns `query_id, query, query_class`. Ids run 0 to 487 with gaps.
  Query texts are all unique. 189 distinct classes: 29 have 5 or more queries, 98 have one.
  6 queries have an empty class (e.g. `wand bunk beds`).
- `label.csv`: 233,448 rows, columns `id, query_id, product_id, label`. Labels are only `Exact`
  (25,614), `Partial` (146,633) and `Irrelevant` (61,201). Every query has at least one label.
- 1,467 (query, product) pairs appear more than once, 231,873 distinct pairs. 14 of them
  disagree (e.g. query 24, product 696: `Exact` and `Partial`).
- Labels per query: 1 to 4,329, median 216. Exact per query: 0 to 878, median 10.
  **101 queries have no Exact label.** One query (366, `drudge report`) has no Exact or Partial.
- Only `product.csv` is linked under `data/wands/` today. `query.csv` and `label.csv` must be
  linked next to it the same way (gitignored, never committed).

## Questions and answers

From the brief:

- **What are the gains?** `Exact` = 2, `Partial` = 1, `Irrelevant` = 0.
- **What about a retrieved product with no label?** It counts as 0. This is a known bias (see Open risks).
- **Which metrics?** nDCG@10 and recall@20, as the mean over queries and per `query_class`.
- **What does a retriever look like?** `search(query, k) -> list of product_ids`, nothing more, so
  retrievers can be swapped.

Confirmed in review:

- **What counts as relevant for recall?** `Exact` only. Partial is too broad: a median query has
  173 Exact+Partial products, so recall@20 over them can't separate retrievers.
- **Recall denominator?** `min(|Exact|, 20)` (capped recall). 213 queries have more than 20 Exact
  products, and plain recall would cap a perfect retriever below 1.0 on them.
- **Duplicate labels?** Keep the highest gain for the pair. It only affects 14 pairs.
- **Queries the metric can't score?** nDCG skips queries with no Exact or Partial label (1 query),
  recall skips queries with no Exact label (101). Both counts are printed, never hidden.
- **What does the harness read?** Only `query.csv` and `label.csv`. Products are not its concern:
  a retriever factory that needs the catalog (BM25) reads the `products` table through the engine
  it is given. Unit tests and the oracle run need no database. Only a real retriever run needs
  `DATABASE_URL` and a loaded table.
- **What gets committed?** Only `<retriever>.summary.json`. The per-query JSON is gitignored.
- **Where does the code live?** In `api.search_eval` for now, like `api.intent.eval`. It moves to
  `evals/` when that becomes a uv member. That move is out of scope here.

## Scope

What's in:

- Package `api.search_eval` in `apps/api/src/api/search_eval/`:
  - `data.py`: reads `query.csv` and `label.csv` into `Query(query_id, text, query_class)` and
    `labels: dict[query_id, dict[product_id, gain]]`.
  - `metrics.py`: `ndcg_at_k`, `recall_at_k`, and mean aggregation (overall and per class).
  - `retriever.py`: the `Retriever` protocol and the name → factory registry.
  - `harness.py`: `run_eval(retriever, queries, labels, out_dir)` scores every query and writes
    both result files. It never touches the database.
  - `__main__.py`: the CLI (see Command).
- Package `api.retrieval` in `apps/api/src/api/retrieval/`: `bm25.py` (005c).
- `.gitignore`: `evals/results/search/*.json` ignored, `!evals/results/search/*.summary.json` kept.
- Tests in `apps/api/tests/test_search_eval.py` and `apps/api/tests/test_bm25.py`, with fixtures
  `apps/api/tests/fixtures/queries_sample.tsv` and `labels_sample.tsv`.

What's out (each gets its own spec):

- Vector, hybrid and rerank retrievers, and Postgres full-text search as a retriever.
- Any API endpoint or MCP `search_catalog` tool.
- Query understanding (filters from the intent engine). The eval sends raw query text.
- A CI job for the search eval, and a pass bar. No bar until there is a baseline to hold.
- Making `evals/` a uv workspace member.

## Metrics

Each query's labels are a map `product_id → gain`. A product not in the map has gain 0.

**nDCG@10.** Gain at a rank is `2^rel − 1` (Exact 3, Partial 1, Irrelevant 0). Discount is `log2(rank + 1)`, ranks from 1.

```
DCG@10  = Σ_{i=1..10} (2^rel_i − 1) / log2(i + 1)
IDCG@10 = DCG@10 of all the query's labelled products sorted by gain, highest first
nDCG@10 = DCG@10 / IDCG@10, or "not scored" when IDCG@10 = 0
```

The ideal ranking uses every labelled product for the query, retrieved or not. Worked example:
labels `{a: 1, b: 0, c: 2}`, ranking `[a, b, c]`. DCG = 1/1 + 0 + 3/2 = 2.5. Ideal `[c, a, b]`
gives 3 + 1/log2(3) = 3.631. nDCG = **0.69** (0.6885).

**Recall@20.** Relevant means `Exact`.

```
recall@20 = |top 20 ∩ Exact| / min(|Exact|, 20), or "not scored" when there is no Exact label
```

**Aggregation.** The mean over scored queries, overall and per `query_class` (empty class shown
as `(none)`). Every mean is reported with its query count `n`.

**Diagnostic.** `labelled@10`, the share of the results returned (up to 10) with any label, shows the
"unlabelled = 0" bias. The denominator is the number of results returned, not 10; an empty result
is "not scored".

## Retriever interface

```python
class Retriever(Protocol):
    name: str

    def search(self, query: str, k: int) -> list[int]: ...  # product_ids, best first
```

- It returns at most `k` distinct ids. The harness raises if a result has more than `k` ids or a
  repeated id, so a broken retriever fails loudly instead of scoring oddly.
- The registry maps a name to `factory(engine) -> Retriever`. The factory loads whatever it needs
  (BM25 reads `products` through the engine). Each later retriever spec adds one entry and
  nothing else in the harness changes.
- The CLI checks the data files and retriever name before it builds the engine from `DATABASE_URL`.

## BM25 baseline (005c)

Options compared:

| | `rank_bm25` | `bm25s` | Postgres full-text |
| --- | --- | --- | --- |
| Real BM25 (IDF + length norm) | yes | yes (Lucene variant) | no: `ts_rank` has no corpus IDF |
| Speed on 43k docs × 480 queries | slow (Python loop per query) | fast (precomputed sparse scores) | fast with a GIN index |
| Maintained | last release 2022 | active | yes |
| New infra | none | none | migration: `tsvector` column + GIN |
| Multi-word queries | OR semantics | OR semantics | `plainto_tsquery` ANDs terms, so many queries return nothing unless rewritten |

**Recommendation: `bm25s`.** A baseline should be textbook BM25 so it means the same thing as
BM25 anywhere else, and `bm25s` gives that in process with no migration. Postgres full-text is a
likely piece of the production hybrid path, and the harness exists so it can be scored as its
own retriever later, against this number.

Configuration:

- **Indexed fields**: `name`, `product_class`, `category_hierarchy`, `description`, joined with
  spaces, NULLs skipped, no field weighting. `features` is left out of the baseline: it is up to
  11 KB of variant-heavy `key: value` text that would dominate document length. Adding feature
  values is the first experiment to score against the baseline.
- **Tokenizer**: lowercase, `bm25s` English stopwords, English Snowball stemming (`PyStemmer`).
- **Parameters**: `bm25s` defaults (`method="lucene"`, `k1=1.5`, `b=0.75`).
- **Ties**: score descending, then `product_id` ascending, so runs are deterministic.
- New deps for api: `bm25s` and `PyStemmer`, added with `uv add --package api`.

## Command and output

```
uv run --env-file .env --package api python -m api.search_eval --retriever bm25 [--data DIR]
```

`--data` defaults to `data/wands/` resolved from the repo root. Exit 0 on a completed run and 1 on
any error (missing file, bad header, unknown retriever, retriever contract broken). A missing
`--retriever` exits 2 (argparse usage error). No pass bar.

Stdout:

```
retriever  bm25   queries 480   build 4.1s   search p50 3ms p95 9ms
nDCG@10    0.xxx  (n=479)
recall@20  0.xxx  (n=379)
labelled@10 0.xx
class (n >= 5)              n   nDCG@10  recall@20
Wall Art                   20   0.xxx    0.xxx
...
```

The stdout class table shows only classes with 5 or more queries (29 classes). The results file has all of them.

Each run writes two files to `evals/results/search/`, overwriting the previous run:

- `<retriever>.summary.json` (**committed**): retriever name and config, git commit, UTC
  timestamp, data counts, and overall and per-class means of `ndcg@10`, `recall@20` and
  `labelled@10`, each with `n`. Each top-level key is indented and each entry under it (a class,
  a metric) is one line, so the file stays small (about 215 lines). Commit it only when a score
  changes (the timestamp and git commit change on every run).
- `<retriever>.json` (**gitignored**): one row per query with `query_id`, `query`, `query_class`,
  `ndcg@10`, `recall@20`, `labelled@10` and the top-20 ids. Use it to diff two runs locally.

## Baseline

| Retriever | nDCG@10 | recall@20 | labelled@10 | Measured |
| --- | --- | --- | --- | --- |
| bm25 (`bm25s`, 4 fields) | 0.691 | 0.612 | 0.83 | 2026-12-07 (005c) |
| vector (`gemini-embedding-2`, 1536) | 0.738 | 0.676 | 0.84 | 2026-12-21 (006d, re-measured) |
| hybrid (RRF k=60, depth 100) | 0.748 | 0.672 | 0.86 | 2026-12-21 (006e) |

Each new retriever adds a row here. The comparison and the decision go in decision record 0001
(2026-12-03).

## Acceptance criteria

Metric tests use tiny hand-made rankings with answers worked out by hand. Data tests use the
fixtures. Unit tests need no database.

| # | Criterion | Test |
| --- | --- | --- |
| 1 | Labels `{a:1, b:0, c:2}` and ranking `[a, b, c]` give nDCG@10 = 0.6885 (±1e-4). | `test_ndcg[worked_example]` |
| 2 | A ranking in ideal order gives nDCG@10 = 1.0. | `test_ndcg[perfect]` |
| 3 | An unlabelled product counts as 0: labels `{c:2}`, ranking `[x, c]` gives 0.6309. | `test_ndcg[unlabelled_is_zero]` |
| 4 | The ideal uses unretrieved labels: labels `{a:2, b:2}`, ranking `[a]` gives 0.6131. | `test_ndcg[ideal_uses_all_labels]` |
| 5 | Only the top 10 count: labels `{c:2}` with `c` at rank 11 gives 0.0. | `test_ndcg[cutoff]` |
| 6 | Labels with no Exact or Partial give "not scored" (`None`), not 0. | `test_ndcg[no_relevant]` |
| 7 | Exact `{a, b, c}`, ranking `[a, x, c]` gives recall@20 = 2/3. Partial products don't count. | `test_recall[partial_not_relevant]` |
| 8 | 30 Exact products with all of the top 20 Exact gives recall@20 = 1.0 (capped denominator). | `test_recall[capped]` |
| 9 | No Exact label gives `None`. | `test_recall[no_exact]` |
| 10 | Means skip `None` and report `n`. Per-class means group correctly, and an empty class is `(none)`. | `test_aggregate` |
| 11 | The loaders read the tab-separated fixtures, map Exact/Partial/Irrelevant to 2/1/0, and keep the highest gain for a duplicate pair. | `test_load_labels` |
| 12 | A wrong header or an unknown label value raises an error naming the line. | `test_load_rejects_bad_files` |
| 13 | The harness raises when a retriever returns more than `k` ids or a repeated id. | `test_harness_enforces_contract` |
| 14 | `run_eval` with an oracle retriever (returns each query's labels by gain) on the fixtures, with no database, scores nDCG@10 = 1.0 and recall@20 = 1.0. It writes `oracle.json` and `oracle.summary.json` to `out_dir`, each with every field listed in Command and output, and the summary has no per-query rows. | `test_run_with_oracle` |
| 15 | The CLI exits 1 with a clear stderr message for a missing data file or an unknown retriever. | `test_cli_errors` |
| 16 | BM25 on a 5-product corpus: `blue velvet sofa` ranks the blue velvet sofa first, `k` is honoured, and a query with no matching term returns `[]`. | `test_bm25_ranks` |
| 17 | Stemming: `chairs` finds a product named `chair`. | `test_bm25_stems` |
| 18 | Fields: a term only in `description` is found, and a term only in `features` is not. | `test_bm25_fields` |
| 19 | Equal scores are ordered by `product_id` ascending, and two runs give identical results. | `test_bm25_deterministic` |
| 20 | On full WANDS (marker `wands`): 480 queries, 231,873 distinct labelled pairs, nDCG scores n = 479 and recall n = 379. The bm25 run writes `bm25.json` and `bm25.summary.json`, and `git check-ignore` ignores the first and not the second. | `test_full_wands_eval` |
| 21 | `uv run --package api pytest` and `uv run ruff check .` pass. | pre-PR check |

## Delivery

The whole spec comes to more than 400 changed lines, so it ships as three PRs, each under 300.
Criterion 21 applies to every PR.

| PR | Contents | Criteria |
| --- | --- | --- |
| 005a | `data.py`, `metrics.py`, the two fixtures, their tests in `test_search_eval.py` | 1-12 |
| 005b | `retriever.py` (protocol + registry), `harness.py`, `__main__.py` (CLI), the `.gitignore` rule, their tests | 13-15 |
| 005c | `api.retrieval.bm25`, its registry entry, `bm25s` + `PyStemmer` deps, `test_bm25.py`, the full WANDS test, the first `bm25.summary.json`, the baseline row filled in | 16-20 |

005b depends on 005a, and 005c depends on 005b.

## Open risks

- **Unlabelled = 0 favours the old system.** The WANDS labels were pooled from the results of
  existing search systems. A new retriever that surfaces relevant but unlabelled products is
  scored down. `labelled@10` makes this visible. If it drops well below the baseline's, read the
  nDCG drop with care, or label a sample by hand.
- **Recall skips 21% of queries.** The 101 queries with no Exact label are not in recall@20. They
  are often the hard ones (typos like `trinaic towel rod`).
- **Per-class means are noisy.** 98 of 189 classes have one query. Only the 29 classes with
  `n ≥ 5` are worth reading, and those still move a lot on a single query.
- **Real runs need Postgres.** The harness and its tests don't, but every real retriever reads
  `products`, so a scored run (and criterion 20) needs Docker and a loaded table.
- **Field choice is a guess.** Leaving out `features` may hurt colour and material queries
  (`turquoise pillows`). It is the first variant to score.
- **In-memory index.** `bm25s` holds the whole index in the process. That's fine for 43k
  products, but it is not the production path. Hybrid search will probably need Postgres-side
  lexical search, which this harness can score when it arrives.
