"""Spec 005a: eval data loaders and metrics. Criterion numbers refer to the spec. No database."""

from pathlib import Path

import pytest

from api.search_eval.data import (
    LABEL_HEADER,
    QUERY_HEADER,
    DataError,
    Query,
    load_labels,
    load_queries,
)
from api.search_eval.metrics import Mean, aggregate, ndcg_at_k, recall_at_k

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
