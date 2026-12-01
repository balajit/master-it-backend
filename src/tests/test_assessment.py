from __future__ import annotations

import pytest

from services.assessment import evaluate_answers


def test_evaluate_answers_returns_server_calculated_percentage() -> None:
    assert evaluate_answers([1, 0, 2, 1], [1, 2, 2, 1]) == 75.0


def test_evaluate_answers_rejects_wrong_cardinality() -> None:
    with pytest.raises(ValueError, match="Answer count"):
        evaluate_answers([1], [1, 2])


def test_evaluate_answers_rejects_negative_choice() -> None:
    with pytest.raises(ValueError, match="non-negative"):
        evaluate_answers([-1], [1])
