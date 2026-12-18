"""Spec 005a/005b: eval data, metrics, harness and CLI. Criterion numbers refer to the spec.

No database: the harness runs on the fixtures with in-test retrievers.
"""

import json
from datetime import datetime
from pathlib import Path

import pytest

from api.search_eval.__main__ import main
from api.search_eval.data import (
    LABEL_HEADER,
    QUERY_HEADER,
    DataError,
    Query,
    load_labels,
    load_queries,
)
from api.search_eval.harness import ContractError, run_eval
from api.search_eval.metrics import (
    Mean,
    aggregate,
    labelled_at_k,
    ndcg_at_k,
    recall_at_k,
)
from api.search_eval.retriever import RETRIEVERS

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize(
    ("ranking", "labels", "expected"),
    [
        pytest.param(
            ["a", "b", "c"], {"a": 1, "b": 0, "c": 2}, 0.6885, id="worked_example"
        ),  # 1
        pytest.param(["a", "b", "c"], {"a": 2, "b": 1, "c": 0}, 1.0, id="perfect"),  # 2
        pytest.param(["x", "c"], {"c": 2}, 0.6309, id="unlabelled_is_zero"),  # 3
        pytest.param(["a"], {"a": 2, "b": 2}, 0.6131, id="ideal_uses_all_labels"),  # 4
        pytest.param(
            [f"x{i}" for i in range(10)] + ["c"], {"c": 2}, 0.0, id="cutoff"
        ),  # 5
        pytest.param(["a", "b"], {"a": 0, "b": 0}, None, id="no_relevant"),  # 6
    ],
)
def test_ndcg(ranking, labels, expected):
    result = ndcg_at_k(ranking, labels)
    if expected is None:
        assert result is None
    else:
        assert result == pytest.approx(expected, abs=1e-4)


@pytest.mark.parametrize(
    ("ranking", "labels", "expected"),
    [
        pytest.param(  # 7: the retrieved Partial product "p" does not count
            ["a", "x", "c", "p"],
            {"a": 2, "b": 2, "c": 2, "p": 1},
            2 / 3,
            id="partial_not_relevant",
        ),
        pytest.param(
            list(range(20)), dict.fromkeys(range(30), 2), 1.0, id="capped"
        ),  # 8
        pytest.param(["a", "b"], {"a": 1, "b": 0}, None, id="no_exact"),  # 9
    ],
)
def test_recall(ranking, labels, expected):
    result = recall_at_k(ranking, labels)
    if expected is None:
        assert result is None
    else:
        assert result == pytest.approx(expected)


def test_aggregate():  # 10
    rows = [("Sofas", 1.0), ("Sofas", None), ("Sofas", 0.5), ("", 0.0), ("Beds", None)]
    overall, per_class = aggregate(rows)
    assert overall == Mean(0.5, 3)
    assert per_class == {
        "(none)": Mean(0.0, 1),
        "Beds": Mean(None, 0),
        "Sofas": Mean(0.75, 2),
    }


def test_load_labels():  # 11
    assert load_queries(FIXTURES / "queries_sample.tsv") == [
        Query(0, "salon chair", "Massage Chairs"),
        Query(1, "blue velvet sofa", "Sofas"),
        Query(2, "wand bunk beds", ""),
    ]
    # Query 0 product 11 is Partial then Exact; query 1 product 20 is Partial then
    # Irrelevant. Both keep the higher gain, whatever the order.
    assert load_labels(FIXTURES / "labels_sample.tsv") == {
        0: {10: 2, 11: 2, 12: 0},
        1: {20: 1},
        2: {30: 0},
    }


def _write(tmp_path: Path, *lines: list[str]) -> Path:
    path = tmp_path / "file.tsv"
    path.write_text("".join("\t".join(line) + "\n" for line in lines), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("loader", "lines", "match"),
    [
        pytest.param(
            load_queries,
            [["id", "query", "class"]],
            "line 1: header",
            id="query_header",
        ),
        pytest.param(load_labels, [QUERY_HEADER], "line 1: header", id="label_header"),
        pytest.param(
            load_labels,
            [LABEL_HEADER, ["0", "0", "10", "Exact"], ["1", "0", "11", "Relevant"]],
            "line 3: unknown label: 'Relevant'",
            id="unknown_label",
        ),
    ],
)
def test_load_rejects_bad_files(tmp_path, loader, lines, match):  # 12
    with pytest.raises(DataError, match=match):
        loader(_write(tmp_path, *lines))


@pytest.mark.parametrize(
    ("ranking", "labels", "expected"),
    [
        pytest.param(["a", "x", "c"], {"a": 0, "c": 2}, 2 / 3, id="irrelevant_counts"),
        pytest.param(["a"], {"a": 1, "b": 2}, 1.0, id="short_ranking"),
        pytest.param(["x"] * 10 + ["a"], {"a": 2}, 0.0, id="cutoff"),
        pytest.param([], {"a": 2}, None, id="empty_ranking"),
    ],
)
def test_labelled(
    ranking, labels, expected
):  # labelled@10, share of the returned top 10
    result = labelled_at_k(ranking, labels)
    assert result == (None if expected is None else pytest.approx(expected))


QUERIES = load_queries(FIXTURES / "queries_sample.tsv")
LABELS = load_labels(FIXTURES / "labels_sample.tsv")


class Fixed:
    name = "fixed"

    def __init__(self, ids: list[int]):
        self.search = lambda query, k: ids


class Oracle:
    """Returns each query's labelled products by gain, highest first."""

    name = "oracle"

    def __init__(self):
        self.config = {"source": "labels"}
        self.gains = {q.text: LABELS[q.query_id] for q in QUERIES}

    def search(self, query: str, k: int) -> list[int]:
        gains = self.gains[query]
        return sorted(gains, key=lambda pid: (-gains[pid], pid))[:k]


@pytest.mark.parametrize(
    ("ids", "match"),
    [
        (list(range(21)), "returned 21 ids, more than k=20"),
        ([7, 8, 7], r"repeated ids: \[7\]"),
    ],
)
def test_harness_enforces_contract(tmp_path, ids, match):  # 13
    with pytest.raises(ContractError, match=match):
        run_eval(Fixed(ids), QUERIES, LABELS, tmp_path)
    assert list(tmp_path.iterdir()) == []  # nothing written


def test_run_with_oracle(tmp_path):  # 14
    result = run_eval(Oracle(), QUERIES, LABELS, tmp_path / "out")
    files = sorted((tmp_path / "out").iterdir())
    assert [p.name for p in files] == ["oracle.json", "oracle.summary.json"]
    rows, text = json.loads(files[0].read_text()), files[1].read_text()
    summary = json.loads(text)
    assert (rows, summary) == (result.rows, result.summary)

    assert [row["query_id"] for row in rows] == [0, 1, 2]
    assert list(rows[0]) == [
        "query_id",
        "query",
        "query_class",
        "ndcg@10",
        "recall@20",
        "labelled@10",
        "top_20",
    ]
    assert rows[0]["top_20"] == [10, 11, 12]

    assert list(summary) == [
        "retriever",
        "config",
        "git_commit",
        "timestamp",
        "data",
        "overall",
        "per_class",
    ]
    assert (summary["retriever"], summary["config"]) == ("oracle", {"source": "labels"})
    assert datetime.fromisoformat(summary["timestamp"]).utcoffset().total_seconds() == 0
    assert summary["data"] == {"queries": 3, "labelled_pairs": 5}
    # Query 1 has no Exact label and query 2 only Irrelevant, so they are not scored.
    assert summary["overall"] == {
        "ndcg@10": {"mean": 1.0, "n": 2},
        "recall@20": {"mean": 1.0, "n": 1},
        "labelled@10": {"mean": 1.0, "n": 3},
    }
    assert list(summary["per_class"]) == ["(none)", "Massage Chairs", "Sofas"]
    assert summary["per_class"]["Sofas"] == {
        "queries": 1,
        "ndcg@10": {"mean": 1.0, "n": 1},
        "recall@20": {"mean": None, "n": 0},
        "labelled@10": {"mean": 1.0, "n": 1},
    }
    assert "top_20" not in text and "query_id" not in text  # no per-query rows
    lines = text.splitlines()  # top-level keys indented, then one line per class
    assert lines[1] == '  "retriever": "oracle",'
    start = lines.index('  "per_class": {')
    class_lines = lines[start + 1 : lines.index("  }", start)]
    parsed = [json.loads("{" + line.rstrip(",") + "}") for line in class_lines]
    assert [next(iter(p)) for p in parsed] == list(summary["per_class"])


@pytest.mark.parametrize(
    ("retriever", "files", "message"),
    [
        ("nope", [], "unknown retriever 'nope'; known: bm25, hybrid, stub, vector"),
        ("stub", [], "data file not found: {query}, {label}"),
        ("stub", ["query.csv"], "data file not found: {label}"),
    ],
)
def test_cli_errors(tmp_path, monkeypatch, capsys, retriever, files, message):  # 15
    monkeypatch.setitem(RETRIEVERS, "stub", lambda engine: pytest.fail("built"))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    for name in files:
        (tmp_path / name).write_text("\t".join(QUERY_HEADER) + "\n")
    assert main(["--retriever", retriever, "--data", str(tmp_path)]) == 1
    expected = message.format(
        query=tmp_path / "query.csv", label=tmp_path / "label.csv"
    )
    assert capsys.readouterr().err == f"error: {expected}\n"
