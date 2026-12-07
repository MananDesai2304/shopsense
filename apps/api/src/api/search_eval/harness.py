"""Score a retriever on every query and write the two result files (spec 005). No database."""

import json
import subprocess
import time
from collections import Counter, defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple

from api.search_eval import metrics
from api.search_eval.data import Labels, Query
from api.search_eval.retriever import Retriever

K = 20  # ids asked of the retriever per query, and kept in the per-query file
METRICS = {
    "ndcg@10": partial(metrics.ndcg_at_k, k=10),
    "recall@20": partial(metrics.recall_at_k, k=20),
    "labelled@10": partial(metrics.labelled_at_k, k=10),
}


class ContractError(Exception):
    """A retriever returned more than k ids or a repeated id."""


class EvalResult(NamedTuple):
    rows: list[dict[str, Any]]  # what <name>.json holds
    summary: dict[str, Any]  # what <name>.summary.json holds
    search_ms: list[float]  # one search latency per query


def run_eval(
    retriever: Retriever, queries: Sequence[Query], labels: Labels, out_dir: Path
) -> EvalResult:
    """Search and score every query, then write <name>.json and <name>.summary.json.

    Nothing is written if the retriever breaks the contract.
    """
    rows, search_ms = [], []
    for q in queries:
        started = time.perf_counter()
        ranking = retriever.search(q.text, K)
        search_ms.append((time.perf_counter() - started) * 1000)
        where = f"retriever {retriever.name!r} on query {q.query_id} ({q.text!r})"
        if len(ranking) > K:
            raise ContractError(f"{where} returned {len(ranking)} ids, more than k={K}")
        if repeated := [pid for pid, n in Counter(ranking).items() if n > 1]:
            raise ContractError(f"{where} returned repeated ids: {repeated}")
        gains = labels.get(q.query_id, {})
        row = {"query_id": q.query_id, "query": q.text, "query_class": q.query_class}
        scores = {name: metric(ranking, gains) for name, metric in METRICS.items()}
        rows.append(row | scores | {"top_20": list(ranking)})
    summary = _summary(retriever, labels, rows)
    out_dir.mkdir(parents=True, exist_ok=True)
    for path, content in (
        (f"{retriever.name}.json", json.dumps(rows, indent=2) + "\n"),
        (f"{retriever.name}.summary.json", _summary_text(summary)),
    ):
        (out_dir / path).write_text(content, encoding="utf-8")
    return EvalResult(rows, summary, search_ms)


def _summary_text(summary: dict[str, Any]) -> str:
    """JSON with each top-level key indented and each entry under it on one line.

    One line per class (and per metric) keeps the committed file small and its diffs readable.
    """
    lines = []
    for key, value in summary.items():
        if isinstance(value, dict) and value:
            inner = [f"    {json.dumps(k)}: {json.dumps(v)}" for k, v in value.items()]
            value_text = "{\n" + ",\n".join(inner) + "\n  }"
        else:
            value_text = json.dumps(value)
        lines.append(f"  {json.dumps(key)}: {value_text}")
    return "{\n" + ",\n".join(lines) + "\n}\n"


def _summary(retriever: Retriever, labels: Labels, rows: list[dict]) -> dict[str, Any]:
    overall, per_class = {}, defaultdict(dict)
    for name in METRICS:
        total, by_class = metrics.aggregate((r["query_class"], r[name]) for r in rows)
        overall[name] = _mean(total)
        for query_class, value in by_class.items():
            per_class[query_class][name] = _mean(value)
    counts = Counter(r["query_class"] or metrics.NO_CLASS for r in rows)
    return {
        "retriever": retriever.name,
        "config": getattr(retriever, "config", {}),
        "git_commit": _git_commit(),
        "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
        "data": {
            "queries": len(rows),
            "labelled_pairs": sum(map(len, labels.values())),
        },
        "overall": overall,
        "per_class": {c: {"queries": counts[c]} | per_class[c] for c in sorted(counts)},
    }


def _mean(m: metrics.Mean) -> dict[str, Any]:
    return {"mean": None if m.value is None else round(m.value, 4), "n": m.n}


def _git_commit() -> str | None:
    here = Path(__file__).parent
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=here, capture_output=True, check=False
        )
    except OSError:  # git not installed
        return None
    return out.stdout.decode().strip() or None  # empty outside a git checkout
