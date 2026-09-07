from copy import deepcopy

import numpy as np

from green.manual import synthetic_responses, synthetic_utility
from green.manual_scenarios import reliability_contrasts


def test_interaction_bonus_changes_only_laundry_at_high_reliability():
    parameters = dict(
        intercept=1.2,
        chores=0.7,
        reliability=0.65,
        preparation=0.4,
        remote_help=-0.8,
        home_setup=-0.35,
        price=-0.004,
    )
    interaction = {**parameters, "laundry_reliability": 1.2}
    for chore in ("tidy", "dishes", "laundry"):
        for reliability in ("80_percent", "95_percent"):
            profile = dict(
                chores=chore,
                reliability=reliability,
                preparation="10_minutes",
                remote_help="never",
                home_setup="standard",
                monthly_price=499,
            )
            bonus = synthetic_utility(profile, interaction) - synthetic_utility(
                profile, parameters
            )
            assert np.isclose(
                bonus, 1.2 if (chore, reliability) == ("laundry", "95_percent") else 0
            )
    assert synthetic_utility({"is_none": True}, interaction) == 0


def test_interaction_truth_is_explicit_without_changing_original_generator():
    design = {
        "rows": [{"version": 1, "task_id": 1, "alternative_id": 1, "is_none": True}]
    }
    source, original = synthetic_responses(design, 24)
    same_source, repeated = synthetic_responses(design, 24, laundry_reliability=0)
    _, interacted = synthetic_responses(design, 24, laundry_reliability=1.2)
    assert (source, original) == (same_source, repeated)
    for before, after in zip(original, interacted):
        assert "laundry_reliability" not in before
        assert after == {**before, "laundry_reliability": 1.2}


def test_profile_contrasts_include_main_and_interaction_terms():
    terms = [
        {"dimension": "reliability", "level": "80_percent", "estimate": -0.3},
        {"dimension": "reliability", "level": "95_percent", "estimate": 0.3},
    ] + [
        {
            "dimension": "chores:reliability",
            "level": f"{chore}|{quality}",
            "estimate": 1.2 if (chore, quality) == ("laundry", "95_percent") else 0,
            "interaction": True,
        }
        for chore in ("tidy", "dishes", "laundry")
        for quality in ("80_percent", "95_percent")
    ]
    payload = {"coefficients": terms}
    before = deepcopy(payload)
    assert np.allclose(reliability_contrasts(payload, {}, {}), [0.6, 0.6, 1.8])
    assert payload == before
