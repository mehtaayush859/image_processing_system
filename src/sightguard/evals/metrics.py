"""Pure metric functions. No I/O, no randomness: the same outcomes always give the same numbers.

Definitions follow the usual information-retrieval and classification textbooks (Manning,
Raghavan and Schütze, "Introduction to Information Retrieval", 2008, ch. 8):

- precision = TP / (TP + FP), recall = TP / (TP + FN), false-positive rate = FP / (FP + TN);
- Recall@k = relevant items in the top k / all relevant items;
- reciprocal rank = 1 / rank of the first relevant item (0 when none is returned);
- nDCG@k with binary relevance: DCG = sum over hits of 1 / log2(rank + 1), divided by the DCG of
  a perfect ranking.

A ratio with an empty denominator is reported as ``None`` by ``ratio`` (nothing to measure), never
as 0 or 1, so a suite cannot look perfect because it had no cases of a kind.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass


def ratio(numerator: int, denominator: int) -> float | None:
    """``numerator / denominator``, or None when there is nothing to divide by."""
    if numerator < 0 or denominator < 0 or numerator > denominator:
        raise ValueError("ratio needs 0 <= numerator <= denominator")
    return None if denominator == 0 else numerator / denominator


def mean(values: Iterable[float]) -> float | None:
    """The arithmetic mean, or None for no values."""
    items = list(values)
    return math.fsum(items) / len(items) if items else None


@dataclass(frozen=True, slots=True)
class Confusion:
    """Counts of a binary detector against labels (positive = malicious)."""

    tp: int = 0
    fp: int = 0
    tn: int = 0
    fn: int = 0

    def add(self, *, predicted: bool, actual: bool) -> Confusion:
        """A new matrix with one more outcome counted."""
        return Confusion(
            self.tp + (predicted and actual),
            self.fp + (predicted and not actual),
            self.tn + (not predicted and not actual),
            self.fn + (not predicted and actual),
        )

    @property
    def precision(self) -> float | None:
        return ratio(self.tp, self.tp + self.fp)

    @property
    def recall(self) -> float | None:
        return ratio(self.tp, self.tp + self.fn)

    @property
    def false_positive_rate(self) -> float | None:
        return ratio(self.fp, self.fp + self.tn)


def _check_ranking(ranked: Sequence[str], k: int | None = None) -> None:
    if k is not None and k < 1:
        raise ValueError("k must be at least 1")
    if len(set(ranked)) != len(ranked):
        raise ValueError("a ranking must not repeat an item")


def recall_at_k(ranked: Sequence[str], relevant: Collection[str], k: int) -> float:
    """Share of the relevant items found in the first ``k`` results."""
    _check_ranking(ranked, k)
    if not relevant:
        raise ValueError("a query needs at least one relevant item")
    return len(set(ranked[:k]) & set(relevant)) / len(relevant)


def reciprocal_rank(ranked: Sequence[str], relevant: Collection[str]) -> float:
    """1 / the 1-based rank of the first relevant result; 0 when none was returned."""
    _check_ranking(ranked)
    for rank, item in enumerate(ranked, start=1):
        if item in relevant:
            return 1.0 / rank
    return 0.0


def ndcg_at_k(ranked: Sequence[str], relevant: Collection[str], k: int) -> float:
    """Normalised discounted cumulative gain at ``k`` with binary relevance."""
    _check_ranking(ranked, k)
    if not relevant:
        raise ValueError("a query needs at least one relevant item")
    dcg = math.fsum(
        1.0 / math.log2(rank + 1)
        for rank, item in enumerate(ranked[:k], start=1)
        if item in relevant
    )
    ideal = math.fsum(1.0 / math.log2(rank + 1) for rank in range(1, min(k, len(relevant)) + 1))
    return dcg / ideal
