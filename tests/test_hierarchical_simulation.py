"""Statistical checks use synthetic data only; no external fielding."""

import json

import numpy as np
import pytest
from scipy.special import expit
from scipy.integrate import quad
from scipy.stats import t as student_t
from typer.testing import CliRunner

from green.analysis import fit_hb, fit_map, fit_maxdiff_hb, fit_mnl, simulate_market
from green.cli import app
from green.cli_core import calculate_wtp
from green.hb import chain_diagnostics, elliptical_slice, sample_hierarchy
from green.inference import add_wtp_uncertainty, load_model_payload
from green.store import Store


def binary_panel(n=12, tasks=12, seed=19):
    rng = np.random.default_rng(seed)
    design = {
        "rows": [
            {
                "version": 1,
                "task_id": t,
                "alternative_id": a,
                "brand": label,
                "is_none": False,
            }
            for t in range(1, tasks + 1)
            for a, label in ((1, "A"), (2, "B"))
        ]
    }
    betas = np.linspace(-1.5, 2.5, n)
    responses = []
    for r, beta in enumerate(betas):
        for t in range(1, tasks + 1):
            chosen = 1 if rng.random() < expit(beta) else 2
            responses.extend(
                {
                    "respondent_id": str(r),
                    "version": 1,
                    "task_id": t,
                    "alternative_id": a,
                    "choice": a == chosen,
                }
                for a in (1, 2)
            )
    return design, {"responses": responses}, betas


def coefficients(a, b):
    return [
        {"dimension": "brand", "level": "A", "estimate": a},
        {"dimension": "brand", "level": "B", "estimate": b},
    ]


MARKET = {"products": {"A": {"brand": "A"}, "B": {"brand": "B"}}}


def shares(result):
    return {row["product"]: row["share"] for row in result["products"]}


def test_elliptical_slice_matches_analytic_gaussian_posterior():
    # N(0,1) prior and observation 2 with N(beta,1) noise => N(1, .5).
    rng = np.random.default_rng(9)
    beta = np.array([0.0])
    draws = []
    for i in range(12000):
        beta = elliptical_slice(
            beta, np.zeros(1), np.eye(1), lambda b: -0.5 * (b[0] - 2) ** 2, rng
        )
        if i >= 1000:
            draws.append(beta[0])
    assert np.mean(draws) == pytest.approx(1, abs=0.04)
    assert np.var(draws) == pytest.approx(0.5, abs=0.04)


def test_diagnostics_detect_stuck_and_shifted_chains():
    rng = np.random.default_rng(4)
    draws = rng.normal(size=(4, 1500, 2))
    assert chain_diagnostics(draws)["converged"]
    draws[0] += 4
    assert not chain_diagnostics(draws)["converged"]
    assert not chain_diagnostics(np.zeros((4, 100, 1)))["converged"]
    assert not chain_diagnostics(np.zeros((2, 5, 1)))["converged"]


def test_full_hierarchy_matches_integrated_one_respondent_posterior():
    # Integrating the NIW hierarchy gives beta ~ t_3(0, sqrt(11/3)).
    # This checks the population Gibbs updates against independent quadrature.
    x = np.array([[1.0], [-1.0]])
    sampled = sample_hierarchy(
        [x] * 10,
        [0] * 7 + [1] * 3,
        ["r"] * 10,
        iterations=1500,
        warmup=500,
        chains=4,
        seed=27,
    )

    def density(beta):
        return (
            student_t.pdf(beta, df=3, scale=np.sqrt(11 / 3))
            * expit(2 * beta) ** 7
            * expit(-2 * beta) ** 3
        )

    normalizer = quad(density, -np.inf, np.inf)[0]
    expected_mean = quad(lambda b: b * density(b), -np.inf, np.inf)[0] / normalizer
    expected_second = (
        quad(lambda b: b * b * density(b), -np.inf, np.inf)[0] / normalizer
    )
    values = (sampled["beta_draws"] @ sampled["basis"].T).reshape(-1)
    assert values.mean() == pytest.approx(expected_mean, abs=0.04)
    assert values.var() == pytest.approx(expected_second - expected_mean**2, abs=0.035)


def test_full_covariance_learns_correlated_preferences():
    rng = np.random.default_rng(8)
    truth = rng.multivariate_normal([0.3, -0.2], [[1, 0.8], [0.8, 1]], size=24)
    x_tasks, choices, ids = [], [], []
    for r, beta in enumerate(truth):
        for _ in range(15):
            for dim in (0, 1):
                x = np.zeros((2, 2))
                x[0, dim], x[1, dim] = 1, -1
                x_tasks.append(x)
                choices.append(0 if rng.random() < expit(2 * beta[dim]) else 1)
                ids.append(str(r))
    sampled = sample_hierarchy(
        x_tasks, choices, ids, iterations=200, warmup=200, chains=2, seed=5
    )
    basis = sampled["basis"]
    covariances = basis @ sampled["population_covariance_draws"] @ basis.T
    assert covariances[..., 0, 1].mean() > 0.2
    assert np.linalg.eigvalsh(covariances).min() > 0


def test_hb_retains_real_joint_draws_and_recovers_heterogeneity():
    design, responses, truth = binary_panel(tasks=30)
    fit = fit_hb(design, responses, seed=42, iterations=150, warmup=150, chains=2)
    assert fit["method"] == "hb-mcmc"
    assert fit["posterior_draws_recorded"] == 300
    posterior = fit["posterior"]
    assert posterior["respondent_draws"].shape == (2, 150, 12, 2)
    assert np.max(np.abs(posterior["respondent_draws"].sum(axis=-1))) < 1e-10
    covariance = posterior["population_covariance_draws"]
    assert np.all(np.linalg.eigvalsh(covariance) > 0)
    assert covariance.std() > 0.01
    ordered_truth = np.array([truth[int(r)] for r in posterior["respondent_ids"]])
    estimates = posterior["respondent_draws"].mean(axis=(0, 1))
    assert np.corrcoef(estimates[:, 0] - estimates[:, 1], ordered_truth)[0, 1] > 0.8
    assert all(row["ci_lower"] < row["ci_upper"] for row in fit["coefficients"])
    assert fit["uncertainty"]["kind"] == "posterior"
    result = simulate_market(fit, MARKET, uncertainty_draws=100)
    assert result["aggregation"] == "respondent"
    assert result["uncertainty"]["kind"] == "credible"
    assert all(
        0 <= row["ci_lower"] <= row["ci_upper"] <= 1 for row in result["products"]
    )


def test_hb_reproducibility_map_label_and_invalid_controls():
    design, responses, _ = binary_panel(n=3, tasks=3)
    first = fit_hb(design, responses, iterations=10, warmup=10, chains=2, seed=1)
    same = fit_hb(design, responses, iterations=10, warmup=10, chains=2, seed=1)
    different = fit_hb(design, responses, iterations=10, warmup=10, chains=2, seed=2)
    assert np.array_equal(
        first["posterior"]["respondent_draws"], same["posterior"]["respondent_draws"]
    )
    assert not np.array_equal(
        first["posterior"]["respondent_draws"],
        different["posterior"]["respondent_draws"],
    )
    mapped = fit_map(design, responses)
    assert mapped["method"] == "respondent-map"
    assert "posterior_sd_mean" not in mapped and "posterior" not in mapped
    with pytest.raises(ValueError, match="at least two"):
        fit_hb(design, responses, chains=1)


def test_simulation_averages_probabilities_not_coefficients_and_splits_ties():
    payload = {
        "coefficients": coefficients(1, -1),
        "respondent_coefficients": [
            {**row, "respondent_id": rid}
            for rid, pair in (("1", (2, -2)), ("2", (0, 0)))
            for row in coefficients(*pair)
        ],
    }
    result = simulate_market(payload, MARKET)
    assert shares(result)["A"] == pytest.approx((expit(4) + 0.5) / 2)
    assert shares(simulate_market(payload, MARKET, "first-choice"))[
        "A"
    ] == pytest.approx(0.75)
    payload = {
        "coefficients": coefficients(1, -1),
        "class_coefficients": [
            {**row, "class_id": c, "class_share": weight}
            for c, pair, weight in ((1, (2, -2), 0.2), (2, (0, 0), 0.8))
            for row in coefficients(*pair)
        ],
    }
    assert shares(simulate_market(payload, MARKET))["A"] == pytest.approx(
        0.2 * expit(4) + 0.8 * 0.5
    )
    for row in payload["class_coefficients"]:
        row["class"] = row.pop("class_id")
        row["class_weight"] = row.pop("class_share")
    assert shares(simulate_market(payload, MARKET))["A"] == pytest.approx(
        0.2 * expit(4) + 0.8 * 0.5
    )


def test_rfc_duplicate_product_similarity_and_separate_integration_error():
    payload = {"coefficients": coefficients(0, 0)}
    market = {"products": {**MARKET["products"], "A_copy": {"brand": "A"}}}
    base = simulate_market(payload, MARKET, "rfc", draws=2000, seed=12)
    duplicate = simulate_market(payload, market, "rfc", draws=2000, seed=12)
    assert shares(duplicate)["A"] + shares(duplicate)["A_copy"] == pytest.approx(
        shares(base)["A"]
    )
    assert shares(duplicate)["B"] == pytest.approx(shares(base)["B"])
    assert duplicate == simulate_market(payload, market, "rfc", draws=2000, seed=12)
    assert duplicate["uncertainty"]["kind"] == "unavailable"
    assert "standard_error" not in duplicate["products"][0]
    assert "monte_carlo_standard_error_at_point_estimate" in duplicate["products"][0]
    assert all("ci_lower" not in row for row in duplicate["products"])


def test_rfc_price_correction_disabled_and_zero_noise_first_choice():
    payload = {
        "coefficients": [
            {"dimension": "price", "level": "10", "estimate": 0},
            {"dimension": "price", "level": "20", "estimate": 0},
        ]
    }
    market = {"products": {"cheap": {"price": 10}, "expensive": {"price": 20}}}
    assert shares(simulate_market(payload, market, "rfc", draws=100)) == {
        "cheap": 0.5,
        "expensive": 0.5,
    }
    payload = {"coefficients": coefficients(2, -2)}
    assert shares(simulate_market(payload, MARKET, "rfc", attribute_scale=0)) == shares(
        simulate_market(payload, MARKET, "first-choice")
    )
    with pytest.raises(ValueError, match="Unknown"):
        simulate_market(payload, MARKET, "typo")


def test_joint_draw_uncertainty_and_respondent_bootstrap():
    design, responses, _ = binary_panel(n=15, tasks=5)
    fit = fit_mnl(design, responses, bootstrap=20, seed=4)
    result = simulate_market(fit, MARKET)
    assert result["uncertainty"]["kind"] == "bootstrap-percentile"
    assert all(row["ci_upper"] > row["ci_lower"] for row in result["products"])
    assert fit["uncertainty"]["resampling_unit"] == "respondent"


def test_wtp_joint_ratios_and_wrong_sign_slope_warning():
    terms = coefficients(0.5, -0.5) + [
        {"dimension": "price", "level": "10", "estimate": 1},
        {"dimension": "price", "level": "20", "estimate": -1},
    ]
    dims = {
        "brand": {"type": "categorical"},
        "price": {"type": "continuous", "role": "price", "unit": "USD"},
    }
    draws = np.array([[0.4, -0.4, 1, -1], [0.6, -0.6, 1, -1]])[None, :, None, :]
    posterior = {"kind": "posterior", "terms": terms, "respondent_draws": draws}
    result = add_wtp_uncertainty(
        calculate_wtp(terms, dims, "price"), posterior, "price"
    )
    assert result["wtp"][0]["ci_lower"] == pytest.approx(2.025)
    draws[0, 1, 0, 2:] = [-1, 1]
    result = add_wtp_uncertainty(
        calculate_wtp(terms, dims, "price"), posterior, "price"
    )
    assert not result["uncertainty"]["wtp_interval_available"]
    assert result["wtp"][0]["ci_lower"] is None


def test_maxdiff_hb_uses_joint_likelihood():
    design = {"rows": [{"item_id": item, "version": 1, "task_id": 1} for item in "abc"]}
    responses = {
        "responses": [
            {
                "respondent_id": str(r),
                "item_id": item,
                "version": 1,
                "task_id": 1,
                "best": item == "a",
                "worst": item == "c",
            }
            for r in range(5)
            for item in "abc"
        ]
    }
    fit = fit_maxdiff_hb(design, responses, iterations=30, warmup=30, chains=2)
    assert fit["method"] == "maxdiff-hb-mcmc"
    assert fit["likelihood"] == "joint-best-worst-multinomial"
    assert fit["ranking"][0]["level"] == "a"
    assert fit["posterior_draws_recorded"] == 60


def test_cli_hb_persistence_market_and_integrity(tmp_path):
    runner = CliRunner()

    def run(*args):
        result = runner.invoke(app, ["--project-dir", str(tmp_path), *args])
        assert result.exit_code == 0, result.output
        return json.loads(result.output)

    run("init")
    run("dimension", "add", "brand", "--type", "categorical")
    run("level", "add", "brand", "A", "B")
    run(
        "design",
        "generate",
        "--name",
        "main",
        "--method",
        "full-factorial",
        "--alternatives",
        "2",
        "--seed",
        "1",
    )
    # The full-factorial binary design contains one task.
    _, responses, _ = binary_panel(n=6, tasks=1)
    source = tmp_path / "responses.json"
    source.write_text(json.dumps(responses))
    run("data", "import", str(source), "--name", "observed", "--design", "main")
    result = run(
        "estimate",
        "hb",
        "--data",
        "observed",
        "--name",
        "hb",
        "--iterations",
        "10",
        "--warmup",
        "10",
        "--chains",
        "2",
    )
    assert result["data"]["model"]["method"] == "hb-mcmc"
    assert result["warnings"][0]["code"] == "MCMC_NOT_CONVERGED"
    event = Store(tmp_path).state()["models"]["hb"]
    payload = load_model_payload(Store(tmp_path), event)
    assert payload["posterior"]["respondent_draws"].shape == (2, 10, 6, 2)
    assert simulate_market(payload, MARKET)["warnings"]
    run("market", "create", "competition")
    run("market", "add-product", "competition", "A", "brand=A")
    run("market", "add-product", "competition", "B", "brand=B")
    simulation = run("market", "simulate", "hb", "--market", "competition")
    assert simulation["data"]["simulation"]["aggregation"] == "respondent"
    assert simulation["data"]["simulation"]["uncertainty"]["kind"] == "credible"
    sweep = run(
        "market",
        "sensitivity",
        "hb",
        "--market",
        "competition",
        "--vary",
        "A.brand",
        "--values",
        "A,B",
        "--rule",
        "rfc",
        "--draws",
        "20",
        "--uncertainty-draws",
        "20",
    )
    assert all(
        row["simulation"]["rule"] == "rfc"
        for row in sweep["data"]["sensitivity"]["values"]
    )
    run(
        "report",
        "save",
        "--name",
        "hb_partworths",
        "--kind",
        "partworths",
        "--input",
        "hb",
    )
    report_directory = tmp_path / ".green" / "reports" / "hb_partworths"
    assert "credible" in (report_directory / "report.md").read_text()
    assert "provisional" in (report_directory / "report.html").read_text()
    mapped = run(
        "estimate", "hb", "--data", "observed", "--name", "map", "--method", "map"
    )
    assert mapped["data"]["model"]["method"] == "respondent-map"
    assert "posterior" not in load_model_payload(
        Store(tmp_path), Store(tmp_path).state()["models"]["map"]
    )
    path = tmp_path / event["path"] / "inference.json"
    path.write_text("{}")
    with pytest.raises(Exception, match="missing or changed"):
        load_model_payload(Store(tmp_path), event)


def test_individual_interpolation_and_none_option():
    terms = [
        {"dimension": "price", "level": "10", "estimate": 0},
        {"dimension": "price", "level": "20", "estimate": 0},
        {"dimension": "__none__", "level": "none", "estimate": 0},
    ]
    payload = {
        "coefficients": terms,
        "respondent_coefficients": [
            {**term, "respondent_id": rid, "estimate": value}
            for rid, values in (("1", (2, -2, 1)), ("2", (0, 0, -1)))
            for term, value in zip(terms, values)
        ],
    }
    market = {"products": {"middle": {"price": 15}}}
    result = simulate_market(
        payload, market, dimensions={"price": {"type": "continuous", "role": "price"}}
    )
    assert shares(result) == pytest.approx({"middle": 0.5, "__none__": 0.5})
    market["include_none"] = False
    assert shares(simulate_market(payload, market)) == {"middle": 1}
