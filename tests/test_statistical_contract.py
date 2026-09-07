import numpy as np
import pytest

from green.analysis import (
    choice_feature_dataset,
    fit_hb,
    fit_latent_class,
    fit_mnl,
    simulate_market,
)
from green.errors import ValidationFailed
from green.quality import (
    apply_missing_choice_policy,
    evaluate_choice_quality,
    evaluate_maxdiff_quality,
)


def choice_fixture(counts=(300, 100, 600)):
    design = {
        "rows": [
            {
                "version": 1,
                "task_id": 1,
                "alternative_id": i + 1,
                "brand": brand,
                "is_none": brand is None,
            }
            for i, brand in enumerate(("A", "B", None))
        ]
    }
    responses = []
    for chosen, count in enumerate(counts, 1):
        for _ in range(count):
            rid = str(len(responses) // 3)
            responses.extend(
                {
                    "respondent_id": rid,
                    "version": 1,
                    "task_id": 1,
                    "alternative_id": i,
                    "choice": i == chosen,
                }
                for i in (1, 2, 3)
            )
    return design, {"responses": responses}


def test_opt_out_utility_and_shares_recover_known_choice_frequencies():
    design, responses = choice_fixture()
    fitted = fit_mnl(design, responses)
    assert fitted["converged"]
    assert fitted["n_tasks"] == 1000
    beta = {(r["dimension"], r["level"]): r["estimate"] for r in fitted["coefficients"]}
    assert beta["brand", "A"] - beta["brand", "B"] == pytest.approx(np.log(3), abs=0.01)
    predicted = simulate_market(
        fitted, {"products": {"A": {"brand": "A"}, "B": {"brand": "B"}}}
    )
    shares = {r["product"]: r["share"] for r in predicted["products"]}
    assert shares == pytest.approx({"A": 0.3, "B": 0.1, "__none__": 0.6}, abs=0.001)
    assert {r["dimension"] for r in fitted["importance"]} == {"brand"}


@pytest.mark.parametrize("estimator", [fit_mnl, fit_hb, fit_latent_class])
def test_all_estimators_use_complete_opt_out_tasks(estimator):
    design, responses = choice_fixture((3, 2, 5))
    fitted = estimator(design, responses)
    assert fitted["n_tasks"] == 10
    assert any(row["dimension"] == "__none__" for row in fitted["coefficients"])


def test_none_is_a_choice_and_empty_fit_is_not_success():
    design, responses = choice_fixture((0, 0, 1))
    assert len(choice_feature_dataset(design, responses)["x_tasks"]) == 1
    with pytest.raises(ValueError, match="No estimable"):
        fit_mnl(design, {"responses": []})


def test_complete_sets_and_declared_assignments_are_required():
    design, responses = choice_fixture((1, 0, 0))
    rows = responses["responses"]
    assert not evaluate_choice_quality(design, rows[:1])["valid"]
    quality = evaluate_choice_quality(
        design, rows, {"0": [[1, 1]], "missing": [[1, 1]]}
    )
    assert quality["counts"]["tasks_expected"] == 2
    assert quality["counts"]["tasks_complete"] == 1
    assert quality["counts"]["tasks_invalid"] == 1
    assert quality["blocking_issues"][0]["respondent_id"] == "missing"
    duplicate = evaluate_choice_quality(design, rows + [rows[1]])
    assert duplicate["counts"]["tasks_complete"] == 0
    with pytest.raises(ValidationFailed, match="structural"):
        apply_missing_choice_policy(rows, duplicate, "drop-task")


def test_version_assignments_do_not_require_unassigned_tasks():
    design, responses = choice_fixture((1, 0, 0))
    design["rows"] += [{**row, "version": 2} for row in design["rows"]]
    assert evaluate_choice_quality(design, responses["responses"], {"0": [[1, 1]]})[
        "valid"
    ]


def test_maxdiff_rejects_empty_incomplete_duplicate_and_malformed_rows():
    design = {
        "rows": [{"version": 1, "task_id": 1, "item_id": item} for item in "abcd"]
    }
    rows = [
        {
            "respondent_id": "r1",
            "version": 1,
            "task_id": 1,
            "item_id": item,
            "best": item == "a",
            "worst": item == "d",
        }
        for item in "abcd"
    ]
    assert evaluate_maxdiff_quality(design, rows)["valid"]
    for bad in (
        [],
        [rows[0], rows[3]],
        rows + [rows[1]],
        [None],
        [{**rows[0], "respondent_id": None}],
    ):
        assert not evaluate_maxdiff_quality(design, bad)["valid"]


def test_quality_uses_strict_boolean_choices():
    design, responses = choice_fixture((1, 0, 0))
    responses["responses"][0]["choice"] = "false"
    assert not evaluate_choice_quality(design, responses["responses"])["valid"]
