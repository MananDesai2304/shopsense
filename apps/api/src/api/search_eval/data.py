"""Read the WANDS eval files, query.csv and label.csv (spec 005). Both are tab-separated."""

import csv
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

QUERY_HEADER = ["query_id", "query", "query_class"]
LABEL_HEADER = ["id", "query_id", "product_id", "label"]
GAINS = {"Exact": 2, "Partial": 1, "Irrelevant": 0}

type Labels = dict[int, dict[int, int]]
"""query_id -> product_id -> gain."""


class DataError(Exception):
    """An eval file is malformed. The message names the file and line."""


class Query(NamedTuple):
    query_id: int
    text: str
    query_class: str  # "" when WANDS gives no class


def _rows(path: Path, header: list[str]) -> Iterator[tuple[int, list[str]]]:
    """Yield (line number, fields) for each data line after checking the header."""
    with path.open(encoding="utf-8", newline="") as f:
        reader = csv.reader(f, delimiter="\t")
        if (got := next(reader, None)) != header:
            raise DataError(f"{path.name} line 1: header is not {header}: {got}")
        for fields in reader:
            if len(fields) != len(header):
                raise DataError(
                    f"{path.name} line {reader.line_num}: expected "
                    f"{len(header)} columns, got {len(fields)}"
                )
            yield reader.line_num, fields


def _int(value: str, path: Path, line: int, column: str) -> int:
    if not (value.isascii() and value.isdigit()):
        raise DataError(f"{path.name} line {line}: bad {column}: {value!r}")
    return int(value)


def load_queries(path: Path) -> list[Query]:
    """Read query.csv into queries, in file order."""
    return [
        Query(_int(qid, path, line, "query_id"), text, query_class)
        for line, (qid, text, query_class) in _rows(path, QUERY_HEADER)
    ]


def load_labels(path: Path) -> Labels:
    """Read label.csv into gains. A repeated (query, product) pair keeps its highest gain."""
    labels: Labels = {}
    for line, (_, qid, pid, label) in _rows(path, LABEL_HEADER):
        if (gain := GAINS.get(label)) is None:
            raise DataError(f"{path.name} line {line}: unknown label: {label!r}")
        query = labels.setdefault(_int(qid, path, line, "query_id"), {})
        product = _int(pid, path, line, "product_id")
        query[product] = max(gain, query.get(product, gain))
    return labels
