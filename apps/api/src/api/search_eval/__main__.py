"""Score a retriever on the WANDS queries and labels (spec 005).

Run: uv run --env-file .env --package api python -m api.search_eval --retriever NAME [--data DIR]

Writes evals/results/search/<NAME>.json and <NAME>.summary.json. Exit 0 on a completed run,
1 on any error.
"""

import argparse
import csv
import math
import os
import sys
import time
from pathlib import Path

from sqlalchemy import create_engine

from api.search_eval.data import DataError, load_labels, load_queries
from api.search_eval.harness import ContractError, EvalResult, run_eval
from api.search_eval.retriever import RETRIEVERS

MIN_CLASS_QUERIES = 5  # smaller classes are in the summary file only, not on stdout


def main(argv: list[str] | None = None) -> int:
    root = next(p for p in Path(__file__).resolve().parents if (p / "uv.lock").exists())
    parser = argparse.ArgumentParser(prog="python -m api.search_eval")
    parser.add_argument("--retriever", required=True, help="registered retriever name")
    parser.add_argument("--data", type=Path, default=root / "data" / "wands")
    args = parser.parse_args(argv)

    if (factory := RETRIEVERS.get(args.retriever)) is None:
        known = ", ".join(sorted(RETRIEVERS)) or "(none)"
        return _fail(f"unknown retriever {args.retriever!r}; known: {known}")
    query_path, label_path = args.data / "query.csv", args.data / "label.csv"
    if missing := [str(p) for p in (query_path, label_path) if not p.is_file()]:
        return _fail(f"data file not found: {', '.join(missing)}")
    try:
        queries, labels = load_queries(query_path), load_labels(label_path)
    except (DataError, csv.Error, UnicodeDecodeError) as exc:
        return _fail(str(exc))
    if not (url := os.environ.get("DATABASE_URL")):
        return _fail("DATABASE_URL is not set; see .env.example")

    engine = create_engine(url)
    try:
        started = time.perf_counter()
        retriever = factory(engine)
        build_s = time.perf_counter() - started
        result = run_eval(retriever, queries, labels, root / "evals/results/search")
    except ContractError as exc:
        return _fail(str(exc))
    finally:
        engine.dispose()
    _report(result, build_s)
    return 0


def _report(result: EvalResult, build_s: float) -> None:
    s, ms = result.summary, sorted(result.search_ms)
    print(
        f"retriever  {s['retriever']}   queries {s['data']['queries']}   "
        f"build {build_s:.1f}s   search p50 {_pct(ms, 50):.0f}ms p95 {_pct(ms, 95):.0f}ms"
    )
    ndcg, recall = s["overall"]["ndcg@10"], s["overall"]["recall@20"]
    print(f"nDCG@10    {_fmt(ndcg['mean'])}  (n={ndcg['n']})")
    print(f"recall@20  {_fmt(recall['mean'])}  (n={recall['n']})")
    print(f"labelled@10 {_fmt(s['overall']['labelled@10']['mean'], 2)}")
    print(f"{'class (n >= 5)':<26}{'n':>3}   nDCG@10  recall@20")
    big = [
        (c, v) for c, v in s["per_class"].items() if v["queries"] >= MIN_CLASS_QUERIES
    ]
    for name, v in sorted(big, key=lambda item: (-item[1]["queries"], item[0])):
        ndcg, recall = _fmt(v["ndcg@10"]["mean"]), _fmt(v["recall@20"]["mean"])
        print(f"{name[:25]:<26}{v['queries']:>3}   {ndcg:<8} {recall}")


def _pct(sorted_ms: list[float], p: int) -> float:
    """Nearest-rank percentile; 0 when there are no queries."""
    return (
        sorted_ms[max(0, math.ceil(p / 100 * len(sorted_ms)) - 1)] if sorted_ms else 0.0
    )


def _fmt(value: float | None, digits: int = 3) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


def _fail(message: str) -> int:
    print(f"error: {message}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
