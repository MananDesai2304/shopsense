"""nDCG@k, recall@k, labelled@k and their means (spec 005). A score of None means "not scored"."""

import math
from collections import defaultdict
from collections.abc import Hashable, Iterable, Mapping, Sequence
from typing import NamedTuple

from api.search_eval.data import GAINS

EXACT = GAINS["Exact"]
NO_CLASS = "(none)"


class Mean(NamedTuple):
    value: float | None  # None when no query was scored
    n: int


def _dcg(gains: Iterable[int]) -> float:
    return sum(
        (2**gain - 1) / math.log2(rank + 1) for rank, gain in enumerate(gains, 1)
    )


def ndcg_at_k[T: Hashable](
    ranking: Sequence[T], labels: Mapping[T, int], k: int = 10
) -> float | None:
    """nDCG with gain 2^rel - 1. Unlabelled products count as 0; the ideal uses all labels."""
    ideal = _dcg(sorted(labels.values(), reverse=True)[:k])
    if ideal == 0:
        return None
    return _dcg(labels.get(product, 0) for product in ranking[:k]) / ideal


def recall_at_k[T: Hashable](
    ranking: Sequence[T], labels: Mapping[T, int], k: int = 20
) -> float | None:
    """Share of Exact products in the top k, over min(|Exact|, k)."""
    exact = {product for product, gain in labels.items() if gain == EXACT}
    if not exact:
        return None
    return len(exact.intersection(ranking[:k])) / min(len(exact), k)


def labelled_at_k[T: Hashable](
    ranking: Sequence[T], labels: Mapping[T, int], k: int = 10
) -> float | None:
    """Share of the top k with any label, Irrelevant included. Shows the unlabelled = 0 bias."""
    top = ranking[:k]
    if not top:
        return None
    return sum(product in labels for product in top) / len(top)


def mean(scores: Iterable[float | None]) -> Mean:
    """Mean over the scored values; None values are skipped and not counted in n."""
    scored = [score for score in scores if score is not None]
    return Mean(sum(scored) / len(scored) if scored else None, len(scored))


def aggregate(rows: Iterable[tuple[str, float | None]]) -> tuple[Mean, dict[str, Mean]]:
    """Overall and per-class means of (query_class, score) rows. Empty class is "(none)"."""
    rows = list(rows)
    by_class: dict[str, list[float | None]] = defaultdict(list)
    for query_class, score in rows:
        by_class[query_class or NO_CLASS].append(score)
    per_class = {name: mean(scores) for name, scores in sorted(by_class.items())}
    return mean(score for _, score in rows), per_class
