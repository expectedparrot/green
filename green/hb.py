"""Hierarchical choice inference: NIW Gibbs updates and elliptical slice sampling.

beta_r | mu, Sigma ~ Normal(mu, Sigma)
Sigma ~ InvWishart(p + 2, I); mu | Sigma ~ Normal(0, Sigma / 0.1).
Sampling takes place in an orthonormal basis of identifiable utility contrasts.
See docs_content/statistical-methods.md for likelihoods, diagnostics, and limitations.
"""

from __future__ import annotations

import math

import numpy as np
from scipy.special import logsumexp
from scipy.stats import invwishart, norm, rankdata


def elliptical_slice(current, mean, chol, log_likelihood, rng):
    """Murray, Adams & MacKay (2010), with a nonzero Gaussian prior mean."""
    centered = current - mean
    direction = chol @ rng.normal(size=len(current))
    threshold = log_likelihood(current) + math.log(
        max(rng.random(), np.finfo(float).tiny)
    )
    angle = rng.uniform(0, 2 * math.pi)
    lower, upper = angle - 2 * math.pi, angle
    for _ in range(10000):
        proposal = mean + centered * math.cos(angle) + direction * math.sin(angle)
        if log_likelihood(proposal) >= threshold:
            return proposal
        if angle < 0:
            lower = angle
        else:
            upper = angle
        angle = rng.uniform(lower, upper)
    raise RuntimeError("Elliptical slice bracket did not converge; no model was saved.")


def _rhat(values):
    n = values.shape[1]
    within = values.var(axis=1, ddof=1).mean(axis=0)
    between = n * values.mean(axis=1).var(axis=0, ddof=1)
    variance = (n - 1) / n * within + between / n
    return np.sqrt(
        np.divide(variance, within, out=np.full_like(within, np.inf), where=within > 0)
    )


def _ess(values):
    """Multi-chain autocorrelation ESS with Geyer's positive, monotone pairs."""
    m, n, p = values.shape
    centered = values - values.mean(axis=1, keepdims=True)
    transformed = np.fft.rfft(centered, n=2 * n, axis=1)
    acov = (
        np.fft.irfft(transformed * transformed.conj(), n=2 * n, axis=1)[:, :n].real / n
    )
    within = values.var(axis=1, ddof=1).mean(axis=0)
    variance = (n - 1) / n * within + values.mean(axis=1).var(axis=0, ddof=1)
    rho = 1 - np.divide(
        within[None, :] - acov.mean(axis=0),
        variance[None, :],
        out=np.ones((n, p)),
        where=variance[None, :] > 0,
    )
    rho[0] = 1
    total = np.zeros(p)
    previous = np.full(p, np.inf)
    active = np.ones(p, dtype=bool)
    for lag in range(0, n - 1, 2):
        pair = rho[lag] + rho[lag + 1]
        active &= pair > 0
        pair = np.minimum(pair, previous)
        total += np.where(active, pair, 0)
        previous = pair
    return np.minimum(m * n, m * n / np.maximum(1, -1 + 2 * total))


def chain_diagnostics(values):
    """Rank-normalized split/folded R-hat, bulk and 5%/95% tail ESS."""
    values = np.asarray(values, dtype=float)
    chains, draws = values.shape[:2]
    if chains < 2 or draws < 8:
        return {
            "rhat_max": None,
            "ess_bulk_min": None,
            "ess_tail_min": None,
            "converged": False,
            "reason": "At least two chains and eight retained draws are required.",
        }
    values = values.reshape(chains, draws, -1)
    if values.shape[-1] > 32:
        blocks = [chain_diagnostics(values[..., start:start + 32])
                  for start in range(0, values.shape[-1], 32)]
        return {**blocks[0],
                "rhat_max": max(block["rhat_max"] for block in blocks) if all(block["rhat_max"] is not None for block in blocks) else None,
                "ess_bulk_min": min(block["ess_bulk_min"] for block in blocks),
                "ess_tail_min": min(block["ess_tail_min"] for block in blocks),
                "converged": all(block["converged"] for block in blocks)}
    half = draws // 2
    split = np.concatenate((values[:, :half], values[:, -half:]), axis=0)

    def normalize(x):
        flat = x.reshape(-1, x.shape[-1])
        ranks = rankdata(flat, axis=0)
        return norm.ppf((ranks - 0.375) / (len(flat) + 0.25)).reshape(x.shape)

    normalized = normalize(split)
    folded = normalize(np.abs(split - np.median(split, axis=(0, 1))))
    rhat = np.maximum(_rhat(normalized), _rhat(folded))
    bulk = _ess(normalized)
    lower, upper = np.quantile(split, [0.05, 0.95], axis=(0, 1))
    tail = np.minimum(
        _ess((split <= lower).astype(float)), _ess((split >= upper).astype(float))
    )
    maximum = float(rhat.max())
    return {
        "rhat_max": maximum if np.isfinite(maximum) else None,
        "ess_bulk_min": float(bulk.min()),
        "ess_tail_min": float(tail.min()),
        "converged": bool(
            np.isfinite(maximum)
            and maximum <= 1.01
            and bulk.min() >= 400
            and tail.min() >= 400
        ),
        "thresholds": {"rhat_max": 1.01, "ess_bulk_min": 400, "ess_tail_min": 400},
        "method": "rank-normalized split/folded R-hat; bulk and tail ESS",
    }


def sample_hierarchy(
    x_tasks, y_tasks, respondent_ids, *, iterations=1000, warmup=500, chains=4, seed=1
):
    if iterations < 1 or warmup < 0 or chains < 2:
        raise ValueError(
            "HB requires positive retained iterations, nonnegative warmup, and at least two chains."
        )
    if not x_tasks or not x_tasks[0].shape[1]:
        raise ValueError("No estimable choice tasks remain.")
    # Avoid sampling unidentified attribute offsets or redundant interaction terms.
    contrasts = np.vstack([x - x[:1] for x in x_tasks])
    _, singular, vt = np.linalg.svd(contrasts, full_matrices=False)
    tolerance = singular[0] * max(contrasts.shape) * np.finfo(float).eps
    basis = vt[singular > tolerance].T
    p = basis.shape[1]
    if not p:
        raise ValueError("No estimable choice contrasts remain.")
    ids = sorted(set(respondent_ids))
    by_id = {rid: [] for rid in ids}
    for x, y, rid in zip(x_tasks, y_tasks, respondent_ids):
        by_id[rid].append((x @ basis, y))
    likelihoods = []
    for rid in ids:
        tasks = by_id[rid]
        max_alternatives = max(len(x) for x, _ in tasks)
        padded = np.zeros((len(tasks), max_alternatives, p))
        mask = np.full((len(tasks), max_alternatives), -np.inf)
        chosen = []
        for i, (x, y) in enumerate(tasks):
            padded[i, : len(x)] = x
            mask[i, : len(x)] = 0
            chosen.append(y)

        def likelihood(beta, x=padded, offset=mask, y=np.array(chosen)):
            utilities = x @ beta + offset
            return float(
                np.sum(utilities[np.arange(len(y)), y] - logsumexp(utilities, axis=1))
            )

        likelihoods.append(likelihood)
    n = len(ids)
    # Include posterior export and diagnostic copies, not just the raw chain.
    if chains * iterations * (4 * n * p + 3 * p * p + 3 * p + 2 * n * x_tasks[0].shape[1]) * 8 > 512 * 1024**2:
        raise ValueError(
            "Requested HB draws exceed the 512 MiB in-memory budget; reduce iterations/chains or study size."
        )
    beta_draws = np.empty((chains, iterations, n, p))
    mean_draws = np.empty((chains, iterations, p))
    covariance_draws = np.empty((chains, iterations, p, p))
    kappa, nu = 0.1, p + 2
    for chain, child_seed in enumerate(np.random.SeedSequence(seed).spawn(chains)):
        rng = np.random.default_rng(child_seed)
        mean = rng.normal(size=p)
        covariance = np.eye(p)
        betas = mean + rng.normal(size=(n, p))
        for iteration in range(warmup + iterations):
            chol = np.linalg.cholesky(covariance)
            for r, likelihood in enumerate(likelihoods):
                betas[r] = elliptical_slice(betas[r], mean, chol, likelihood, rng)
            average = betas.mean(axis=0)
            residuals = betas - average
            scale = (
                np.eye(p)
                + residuals.T @ residuals
                + kappa * n / (kappa + n) * np.outer(average, average)
            )
            covariance = np.atleast_2d(
                invwishart.rvs(df=nu + n, scale=scale, random_state=rng)
            )
            mean = n / (kappa + n) * average + np.linalg.cholesky(
                covariance / (kappa + n)
            ) @ rng.normal(size=p)
            if iteration >= warmup:
                index = iteration - warmup
                beta_draws[chain, index] = betas
                mean_draws[chain, index] = mean
                covariance_draws[chain, index] = covariance
    upper = np.triu_indices(p)
    monitored = np.concatenate(
        (
            mean_draws,
            covariance_draws[:, :, upper[0], upper[1]],
            beta_draws.reshape(chains, iterations, -1),
        ),
        axis=-1,
    )
    diagnostics = chain_diagnostics(monitored)
    diagnostics["monitored"] = (
        "population mean, upper-triangle covariance, and every respondent contrast"
    )
    return {
        "basis": basis,
        "respondent_ids": ids,
        "beta_draws": beta_draws,
        "population_mean_draws": mean_draws,
        "population_covariance_draws": covariance_draws,
        "diagnostics": diagnostics,
        "prior": {
            "family": "normal-inverse-Wishart",
            "mean": 0,
            "mean_precision": kappa,
            "covariance_df": nu,
            "covariance_scale": "identity",
            "coordinate_system": "orthonormal identifiable utility contrasts",
        },
    }


def fit_hierarchical(
    dataset, *, seed=1, iterations=1000, warmup=500, chains=4, method="hb-mcmc"
):
    from .analysis import coefficients_from_beta

    sampled = sample_hierarchy(
        dataset["x_tasks"],
        dataset["y_tasks"],
        dataset["respondent_ids"],
        seed=seed,
        iterations=iterations,
        warmup=warmup,
        chains=chains,
    )
    terms = dataset["terms"]
    # Convert back to the same centered coefficients used by reports/simulators.
    basis = sampled["basis"].copy()
    for dimension in {term["dimension"] for term in terms} - {"__none__"}:
        indexes = [i for i, term in enumerate(terms) if term["dimension"] == dimension]
        basis[indexes] -= basis[indexes].mean(axis=0)
    draws = sampled["beta_draws"] @ basis.T
    aggregate_draws = draws.mean(axis=2)
    aggregate = aggregate_draws.mean(axis=(0, 1))
    coefficients, importance = coefficients_from_beta(terms, aggregate)
    key_index = {(term["dimension"], term["level"]): i for i, term in enumerate(terms)}

    def add_intervals(rows, samples):
        for row in rows:
            values = samples[..., key_index[row["dimension"], row["level"]]].reshape(-1)
            row.update(
                posterior_sd=float(values.std(ddof=1)),
                ci_lower=float(np.quantile(values, 0.025)),
                ci_upper=float(np.quantile(values, 0.975)),
                interval_kind="credible",
                interval_level=0.95,
            )

    add_intervals(coefficients, aggregate_draws)
    respondent_rows = []
    for r, rid in enumerate(sampled["respondent_ids"]):
        rows, _ = coefficients_from_beta(terms, draws[:, :, r].mean(axis=(0, 1)))
        add_intervals(rows, draws[:, :, r])
        respondent_rows.extend({**row, "respondent_id": rid} for row in rows)
    for row in importance:
        ranges = {
            dim: np.ptp(
                aggregate_draws[
                    ..., [i for i, term in enumerate(terms) if term["dimension"] == dim]
                ],
                axis=-1,
            )
            for dim in {term["dimension"] for term in terms} - {"__none__"}
        }
        total = sum(ranges.values())
        values = np.divide(
            ranges[row["dimension"]], total, out=np.zeros_like(total), where=total > 0
        )
        row.update(
            importance=float(values.mean()),
            ci_lower=float(np.quantile(values, 0.025)),
            ci_upper=float(np.quantile(values, 0.975)),
            interval_kind="credible",
            interval_level=0.95,
        )
    posterior = {
        "kind": "posterior",
        "terms": terms,
        "respondent_ids": sampled["respondent_ids"],
        "respondent_draws": draws,
        "population_mean_draws": sampled["population_mean_draws"],
        "population_covariance_draws": sampled["population_covariance_draws"],
        "basis": basis,
        "converged": sampled["diagnostics"]["converged"],
    }
    return {
        "method": method,
        "coefficients": coefficients,
        "respondent_coefficients": respondent_rows,
        "importance": importance,
        "dimensions": dataset["dimensions"],
        "n_response_rows": dataset["n_response_rows"],
        "n_tasks": len(dataset["x_tasks"]),
        "n_respondents": len(sampled["respondent_ids"]),
        "seed": seed,
        "iterations": iterations,
        "warmup": warmup,
        "chains": chains,
        "posterior_draws_recorded": chains * iterations,
        "posterior": posterior,
        "sampling_diagnostics": sampled["diagnostics"],
        "prior": sampled["prior"],
        "converged": sampled["diagnostics"]["converged"],
        "uncertainty": {
            "kind": "posterior",
            "level": 0.95,
            "estimand": "finite-sample mean respondent utility",
            "converged": sampled["diagnostics"]["converged"],
        },
    }
