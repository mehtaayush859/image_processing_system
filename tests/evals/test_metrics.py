"""Metric functions against hand-computed values, and their edge cases."""

from __future__ import annotations

import math

import pytest

from sightguard.evals.metrics import (
    Confusion,
    mean,
    ndcg_at_k,
    ratio,
    recall_at_k,
    reciprocal_rank,
)


def test_ratio_and_mean() -> None:
    assert ratio(1, 4) == 0.25
    assert ratio(0, 0) is None  # nothing measured is not "perfect"
    assert mean([1.0, 0.0, 0.5]) == 0.5
    assert mean([]) is None
    with pytest.raises(ValueError, match="numerator"):
        ratio(3, 2)


def test_confusion_matrix() -> None:
    outcomes = [(True, True), (True, True), (True, False), (False, False), (False, True)]
    matrix = Confusion()
    for predicted, actual in outcomes:
        matrix = matrix.add(predicted=predicted, actual=actual)
    assert matrix == Confusion(tp=2, fp=1, tn=1, fn=1)
    assert matrix.precision == pytest.approx(2 / 3)
    assert matrix.recall == pytest.approx(2 / 3)
    assert matrix.false_positive_rate == 0.5
    assert Confusion().precision is None


def test_recall_at_k() -> None:
    ranked = ["a", "x", "b", "y"]
    assert recall_at_k(ranked, {"a", "b"}, 1) == 0.5
    assert recall_at_k(ranked, {"a", "b"}, 3) == 1.0
    assert recall_at_k([], {"a"}, 5) == 0.0


def test_reciprocal_rank() -> None:
    assert reciprocal_rank(["x", "a"], {"a"}) == 0.5
    assert reciprocal_rank(["x"], {"a"}) == 0.0


def test_ndcg_at_k() -> None:
    assert ndcg_at_k(["a", "b"], {"a", "b"}, 10) == 1.0
    # One relevant item at rank 2 of two relevant: (1/log2 3) / (1 + 1/log2 3).
    expected = (1 / math.log2(3)) / (1 + 1 / math.log2(3))
    assert ndcg_at_k(["x", "a"], {"a", "b"}, 10) == pytest.approx(expected)
    assert ndcg_at_k(["x", "a"], {"a"}, 1) == 0.0


@pytest.mark.parametrize(
    ("ranked", "relevant", "k", "message"),
    [
        (["a", "a"], {"a"}, 1, "repeat"),
        (["a"], {"a"}, 0, "k must"),
        (["a"], set(), 1, "relevant"),
    ],
)
def test_bad_rankings_are_refused(
    ranked: list[str], relevant: set[str], k: int, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        recall_at_k(ranked, relevant, k)
