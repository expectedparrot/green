from copy import deepcopy

import numpy as np
import pytest
from scipy.special import softmax

from green.errors import InvalidInput, ValidationFailed
from green.manual_validation import score_choices, validation_plan


def fixture_choices():
    design = {
        "rows": [
            {
                "version": 1,
                "task_id": 1,
                "alternative_id": i,
                "reliability": "80_percent" if i == 1 else "95_percent",
                "is_none": i == 4,
            }
            for i in range(1, 5)
        ]
    }
    responses = [
        {
            "respondent_id": "test",
            "version": 1,
            "task_id": 1,
            "alternative_id": i,
            "choice": i == 2,
        }
        for i in range(1, 5)
    ]
    terms = [
        {"dimension": "reliability", "level": "80_percent", "estimate": -0.5},
        {"dimension": "reliability", "level": "95_percent", "estimate": 0.5},
        {"dimension": "__none__", "level": "none", "estimate": 0},
    ]
    return design, responses, {"coefficients": terms}


def score(payload, design, responses, train_ids=("train",)):
    return score_choices(
        payload, {"reliability": {}}, design, responses, {"test": [[1, 1]]}, train_ids
    )


def test_plan_is_deterministic_household_disjoint_and_answer_independent():
    assignments = {f"r{i:03d}": [[1, t] for t in range(1, 13)] for i in range(120)}
    plan = validation_plan(assignments)
    assert plan == validation_plan(dict(reversed(list(assignments.items()))))
    assert len(plan["train_ids"]) == 90 and len(plan["test_ids"]) == 30
    assert not set(plan["train_ids"]) & set(plan["test_ids"])
    assert set(plan["train_ids"]) | set(plan["test_ids"]) == set(assignments)
    assert len(plan["fast_ids"]) == len(plan["missing_ids"]) == 12
    assert plan != validation_plan(assignments, seed=1)
    with pytest.raises(InvalidInput):
        validation_plan({"only_one": [[1, 1]]})


def test_uniform_scores_and_fractional_tie_credit():
    design, responses, _ = fixture_choices()
    result = score(None, design, responses)
    assert np.isclose(result["log_loss"], np.log(4))
    assert result["accuracy"] == 0.25 and result["brier"] == 0.75
    assert sum(row["tasks"] for row in result["calibration"]) == result["tasks"] == 1


def test_scoring_uses_complete_choice_probabilities_and_includes_none():
    design, responses, payload = fixture_choices()
    result = score(payload, design, responses)
    expected = softmax([-0.5, 0.5, 0.5, 0])
    assert np.allclose(result["predictions"][0]["probabilities"], expected)
    assert np.isclose(result["log_loss"], -np.log(expected[1]))
    assert np.isclose(result["brier"], np.sum((expected - [0, 1, 0, 0]) ** 2))
    assert result["accuracy"] == 0.5


def test_new_household_class_prediction_uses_population_probability_mixture():
    design, responses, payload = fixture_choices()
    payload["class_coefficients"] = [
        {
            **term,
            "estimate": scale * term["estimate"],
            "class": cls,
            "class_weight": weight,
        }
        for cls, weight, scale in ((1, 0.25, 1), (2, 0.75, -2))
        for term in payload["coefficients"]
    ]
    before = deepcopy(payload)
    result = score(payload, design, responses)
    expected = 0.25 * softmax([-0.5, 0.5, 0.5, 0]) + 0.75 * softmax([1, -1, -1, 0])
    assert np.allclose(result["predictions"][0]["probabilities"], expected)
    assert not np.allclose(
        expected,
        softmax(0.25 * np.array([-0.5, 0.5, 0.5, 0]) + 0.75 * np.array([1, -1, -1, 0])),
    )
    assert payload == before


def test_no_probability_floor_hides_confident_mistakes():
    design, responses, payload = fixture_choices()
    for row in payload["coefficients"]:
        row["estimate"] *= -2000
    result = score(payload, design, responses)
    assert np.isfinite(result["log_loss"]) and result["log_loss"] > 1000
    assert sum(row["tasks"] for row in result["calibration"]) == 1


def test_scoring_rejects_leakage_invalid_choice_sets_and_individual_coefficients():
    design, responses, payload = fixture_choices()
    with pytest.raises(ValidationFailed, match="overlap"):
        score(payload, design, responses, train_ids=["test"])
    with pytest.raises(ValidationFailed, match="structurally complete"):
        score(payload, design, responses + [responses[0]])
    with pytest.raises(ValidationFailed, match="structurally complete"):
        score(payload, design, [{**row, "choice": False} for row in responses])
    payload["respondent_coefficients"] = [
        {**row, "respondent_id": "train"} for row in payload["coefficients"]
    ]
    with pytest.raises(InvalidInput, match="cannot reuse"):
        score(payload, design, responses)
