"""Heterogeneous choice simulation and explicitly labeled uncertainty."""

from collections import defaultdict

import numpy as np
from scipy.special import softmax


def utility_matrix(terms, products, dimensions):
    from .analysis import _build_utility_resolver, _resolve_interaction, _resolve_main

    matrix = np.zeros((len(products), len(terms)))
    for j, term in enumerate(terms):
        resolver = _build_utility_resolver(
            [{**row, "estimate": float(i == j)} for i, row in enumerate(terms)],
            dimensions,
        )
        for i, (name, values) in enumerate(products.items()):
            if name == "__none__":
                matrix[i, j] = float(term["dimension"] == "__none__")
            else:
                matrix[i, j] = sum(
                    _resolve_main(resolver, dim, value) for dim, value in values.items()
                )
                matrix[i, j] += sum(
                    _resolve_interaction(resolver, dim, values)
                    for dim in resolver["interaction_entries"]
                )
    return matrix


def coefficient_ensemble(payload):
    """Return aligned terms, vectors, weights and aggregation level."""
    terms = payload.get("coefficients", [])
    keys = [(row["dimension"], str(row["level"])) for row in terms]
    for field, id_field, aggregation in (
        ("respondent_coefficients", "respondent_id", "respondent"),
        ("class_coefficients", "class_id", "class"),
    ):
        rows = payload.get(field, [])
        if not rows:
            continue
        grouped = defaultdict(list)
        for row in rows:
            identifier = row.get(
                id_field, row.get("class") if aggregation == "class" else None
            )
            if identifier is None:
                raise ValueError(
                    "Simulation coefficients are missing a respondent/class ID."
                )
            grouped[str(identifier)].append(row)
        vectors, weights = [], []
        for rid, group in sorted(grouped.items()):
            mapping = {
                (row["dimension"], str(row["level"])): float(row["estimate"])
                for row in group
            }
            if len(mapping) != len(group) or set(mapping) != set(keys):
                raise ValueError(
                    "Individual/class coefficients do not match the aggregate terms."
                )
            vectors.append([mapping[key] for key in keys])
            if aggregation == "class":
                group_weights = [
                    row.get("class_share", row.get("class_weight")) for row in group
                ]
                if (
                    any(value is None for value in group_weights)
                    or len(set(group_weights)) != 1
                ):
                    raise ValueError(
                        "Each class must have one consistent, explicit weight."
                    )
                weights.append(float(group_weights[0]))
            else:
                weights.append(1.0)
        weights = np.asarray(weights)
        if not np.isfinite(weights).all() or np.any(weights < 0) or weights.sum() <= 0:
            raise ValueError(
                "Simulation weights must be finite, nonnegative, and have positive total."
            )
        return terms, np.asarray(vectors), weights / weights.sum(), aggregation
    return (
        terms,
        np.array([[float(row["estimate"]) for row in terms]]),
        np.ones(1),
        "aggregate",
    )


def posterior_samples(posterior, maximum=None):
    values = np.asarray(posterior["respondent_draws"], dtype=float)
    if values.ndim != 4 or not np.isfinite(values).all():
        raise ValueError(
            "Inference draws must have finite chain × draw × respondent × term values."
        )
    # Evenly spaced within each chain; never take only the first chain.
    if maximum is not None and maximum < values.shape[0] * values.shape[1]:
        if maximum < values.shape[0]:
            raise ValueError(
                "Uncertainty draws must include at least one draw from every chain."
            )
        per_chain = maximum // values.shape[0]
        indexes = np.linspace(0, values.shape[1] - 1, per_chain, dtype=int)
        values = values[:, indexes]
    return values.reshape(-1, *values.shape[2:])


def simulate_market(
    payload,
    market,
    rule="share",
    draws=None,
    seed=None,
    dimensions=None,
    *,
    attribute_scale=1.0,
    product_scale=0.0,
    uncertainty_draws=200,
):
    if rule not in {"share", "first-choice", "rfc"}:
        raise ValueError("Unknown simulation rule; use share, first-choice, or rfc.")
    if draws is not None and draws < 1:
        raise ValueError("Draws must be positive.")
    if uncertainty_draws < 0:
        raise ValueError("Uncertainty draws cannot be negative.")
    if (
        not np.isfinite([attribute_scale, product_scale]).all()
        or min(attribute_scale, product_scale) < 0
    ):
        raise ValueError("RFC error scales must be finite and nonnegative.")
    terms, vectors, weights, aggregation = coefficient_ensemble(payload)
    if not terms or not np.isfinite(vectors).all():
        raise ValueError("Simulation requires finite model coefficients.")
    dimensions = dimensions or {}
    products = dict(sorted(market.get("products", {}).items()))
    if any(row["dimension"] == "__none__" for row in terms) and market.get(
        "include_none", True
    ):
        products["__none__"] = {}
    if not products:
        return {"market": market.get("name"), "rule": rule, "products": []}
    matrix = utility_matrix(terms, products, dimensions)
    posterior = payload.get("posterior")
    samples = None
    if posterior is not None and uncertainty_draws:
        samples = posterior_samples(posterior, uncertainty_draws)
        expected_keys = [(row["dimension"], str(row["level"])) for row in terms]
        sample_keys = [
            (row["dimension"], str(row["level"])) for row in posterior["terms"]
        ]
        if len(set(sample_keys)) != len(sample_keys) or set(expected_keys) != set(
            sample_keys
        ):
            raise ValueError("Inference draw terms do not match model coefficients.")
        samples = samples[..., [sample_keys.index(key) for key in expected_keys]]
        if samples.shape[1] != len(vectors):
            raise ValueError("Inference draws do not match the simulation population.")
        # The sampler and point ensemble both use sorted respondent IDs.
        if posterior.get("respondent_ids") and aggregation == "respondent":
            ids = sorted(
                {
                    str(row["respondent_id"])
                    for row in payload["respondent_coefficients"]
                }
            )
            sample_ids = posterior["respondent_ids"]
            if set(ids) != set(sample_ids):
                raise ValueError("Inference respondent IDs do not match the model.")
            samples = samples[:, [sample_ids.index(rid) for rid in ids]]
    utilities = vectors @ matrix.T
    n_draws = draws if draws is not None else 1000
    actual_seed = 0 if seed is None else seed

    def probabilities(u):
        if rule == "share":
            return softmax(u, axis=-1)
        winners = np.isclose(u, np.max(u, axis=-1, keepdims=True), rtol=0, atol=1e-12)
        return winners / winners.sum(axis=-1, keepdims=True)

    # Shared attribute-level normal errors implement similarity correction.
    # Continuous values interpolate the same level errors as their utilities.
    price_dimensions = {
        name for name, dim in dimensions.items() if dim.get("role") == "price"
    }
    price_dimensions |= {
        name for name in {row["dimension"] for row in terms} if name.lower() == "price"
    }
    shock_mask = np.array(
        [
            row["dimension"] != "__none__"
            and not row.get("interaction")
            and ":" not in row["dimension"]
            and row["dimension"] not in price_dimensions
            for row in terms
        ]
    )

    def simulate(u, return_batches=False):
        if rule != "rfc":
            return weights @ probabilities(u), None
        # Reset RNG for common random numbers across posterior/scenario evaluations.
        rng = np.random.default_rng(actual_seed)
        count = np.zeros(len(products))
        batch_values = []
        for start in range(0, n_draws, 64):
            size = min(64, n_draws - start)
            attribute_noise = (
                rng.normal(size=(size, len(vectors), len(terms)))
                * shock_mask
                * attribute_scale
            )
            noise = attribute_noise @ matrix.T
            if product_scale:
                noise += product_scale * rng.gumbel(size=noise.shape)
            votes = probabilities(u[None, :, :] + noise)
            batch = np.einsum("drp,r->dp", votes, weights)
            count += batch.sum(axis=0)
            if return_batches:
                batch_values.append(batch)
        return count / n_draws, np.concatenate(batch_values) if return_batches else None

    point, batches = simulate(utilities, return_batches=True)
    intervals = None
    interval_kind = None
    if samples is not None:
        simulated = np.array([simulate(sample @ matrix.T)[0] for sample in samples])
        if posterior.get("kind") == "posterior":
            point = simulated.mean(axis=0)
        interval_kind = (
            "credible"
            if posterior.get("kind") == "posterior"
            else "bootstrap-percentile"
        )
        intervals = np.quantile(simulated, [0.025, 0.975], axis=0)
    rows = []
    for i, (name, values) in enumerate(products.items()):
        row = {
            "product": name,
            "values": values,
            "utility": float(weights @ utilities[:, i]),
            "share": float(point[i]),
        }
        if name == "__none__":
            row["outside_option"] = True
        if rule == "rfc":
            # A weighted/tie-split count, not necessarily an integer.
            row["draw_count"] = float(point[i] * n_draws)
            row["monte_carlo_standard_error_at_point_estimate"] = (
                float(batches[:, i].std(ddof=1) / np.sqrt(n_draws))
                if n_draws > 1
                else None
            )
        if intervals is not None:
            row.update(
                ci_lower=float(intervals[0, i]),
                ci_upper=float(intervals[1, i]),
                interval_kind=interval_kind,
                interval_level=0.95,
            )
        rows.append(row)
    uncertainty = {
        "kind": interval_kind or "unavailable",
        "draws": len(samples) if samples is not None else 0,
        "estimand": "share of preference in the fitted respondent population",
        "includes": "parameter uncertainty"
        if intervals is not None
        else "point estimates only",
        "excludes": "population sampling uncertainty (HB), market calibration error, RFC integration error",
    }
    warnings = list(payload.get("inference_warnings", []))
    if (
        posterior is not None
        and posterior.get("kind") == "posterior"
        and posterior.get("converged", payload.get("converged")) is False
    ):
        warnings.append(
            "MCMC diagnostics did not pass; posterior summaries are provisional."
        )
    result = {
        "market": market.get("name"),
        "rule": rule,
        "aggregation": aggregation,
        "n_units": len(vectors),
        "uncertainty": uncertainty,
        "warnings": warnings,
        "products": sorted(rows, key=lambda row: row["share"], reverse=True),
    }
    if rule == "rfc":
        result.update(
            draws=n_draws,
            seed=actual_seed,
            rfc={
                "attribute_error": "normal",
                "attribute_scale": attribute_scale,
                "product_error": "Gumbel",
                "product_scale": product_scale,
                "price_similarity_correction": False,
                "price_dimensions": sorted(price_dimensions),
                "ties": "split equally",
                "implementation": "Green correlated-attribute RFC; not a Sawtooth numerical replica",
            },
        )
    return result
