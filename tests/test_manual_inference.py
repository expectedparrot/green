import numpy as np
import pytest

from green.manual_inference import paired_price_uncertainty, wtp_upgrade_intervals
from green.analysis import optimize_choice_model
from green.manual_inference import verify_extended_reports
from green.errors import ValidationFailed


def inference_payload():
    terms = []
    for dim, levels in {
        "monthly_price": ("199.0", "499.0", "799.0"),
        "chores": ("tidy", "dishes", "laundry"),
        "reliability": ("80_percent", "95_percent"),
        "preparation": ("30_minutes", "10_minutes"),
        "remote_help": ("with_permission", "never"),
        "__none__": ("none",),
    }.items():
        for i, level in enumerate(levels):
            value = -0.004 * (float(level) - 499) if dim == "monthly_price" else i - 0.5
            terms.append({"dimension": dim, "level": level, "estimate": value})
    vector = np.array([row["estimate"] for row in terms])
    scales = np.linspace(0.8, 1.2, 20)
    return {
        "coefficients": terms,
        "posterior": {
            "terms": terms,
            "kind": "respondent-bootstrap",
            "respondent_draws": (scales[:, None] * vector)[None, :, None, :],
        },
    }


def test_wtp_upgrade_uses_joint_draws_not_marginal_endpoints():
    payload = inference_payload()
    report = wtp_upgrade_intervals(payload)
    assert report["available"]
    # Scaling numerator and denominator together leaves the WTP ratio constant.
    for row in report["rows"]:
        assert row["lower"] == pytest.approx(row["estimate"])
        assert row["upper"] == pytest.approx(row["estimate"])
    assert report["rows"][-1]["estimate"] == pytest.approx(250)
    payload["posterior"]["respondent_draws"][:, :10] *= -1
    assert not wtp_upgrade_intervals(payload)["available"]
    assert all(row["lower"] is None for row in wtp_upgrade_intervals(payload)["rows"])


def test_price_difference_is_paired_and_winner_frequencies_sum_to_one():
    payload = inference_payload()
    offers = {"Private": {"monthly_price": 499}, "Other": {"monthly_price": 399}}
    data = paired_price_uncertainty(
        payload,
        offers,
        {"monthly_price": {"utility": "partworth"}},
        [199, 499, 599, 799],
    )
    draws = np.asarray(data["revenue_draws"])
    assert draws.shape == (20, 4)
    assert data["difference_interval"] == pytest.approx(
        np.quantile(draws[:, 2] - draws[:, 1], [0.025, 0.975])
    )
    assert data["fraction_599_better"] == np.mean(draws[:, 2] > draws[:, 1])
    assert sum(row["fraction"] for row in data["winner_frequencies"]) == pytest.approx(
        1
    )


def test_precision_loss_retry_meets_original_gradient_tolerance(monkeypatch):
    import green.analysis as analysis

    minimize = analysis.minimize
    calls = []

    def simulate_precision_loss(fun, *args, **kwargs):
        result = minimize(fun, *args, **kwargs)
        calls.append(kwargs["method"])
        # Put the result just above the gradient tolerance and emulate a
        # line-search/trust-region precision stop at that real parameter vector.
        result.x = result.x + np.array([1e-5, -1e-5])
        result.fun, result.jac = fun(result.x)
        result.success = False
        result.message = "simulated precision loss"
        return result

    monkeypatch.setattr(analysis, "minimize", simulate_precision_loss)
    x = np.eye(2)
    result = optimize_choice_model([x] * 8, [0, 0, 0, 0, 0, 1, 1, 1], 2)
    assert calls == ["BFGS", "trust-exact"]
    assert result.success
    assert np.max(np.abs(result.jac)) <= 1e-5
    assert "original gradient tolerance" in result.message
    assert np.exp(result.x[0] - result.x[1]) == pytest.approx(5 / 3, rel=1e-5)


@pytest.mark.parametrize("issue", [None, "REPORT_MODEL_NOT_CONVERGED", "HASH_MISMATCH"])
def test_extended_verification_only_allows_explicit_convergence_failures(issue):
    class Run:
        records = []
        followed = False

        def command(self, *args):
            if issue is None:
                return {"data": {"valid": True}}
            self.records = [
                {"envelope": {"errors": [{"context": {"issues": [{"code": issue}]}}]}}
            ]
            raise ValidationFailed("verification failed", {})

        def next(self):
            self.followed = True

    run = Run()
    if issue == "HASH_MISMATCH":
        with pytest.raises(ValidationFailed):
            verify_extended_reports(run)
    else:
        result = verify_extended_reports(run)
        assert result["passed"] is (issue is None)
        assert run.followed is (issue is None)
