from __future__ import annotations

from collections import defaultdict
import itertools
import math
from typing import Any

import numpy as np
from scipy.optimize import minimize
from scipy.special import softmax


def fit_maxdiff_mnl(design_payload: dict, responses_payload: dict) -> dict[str, Any]:
    """Fit pooled Bradley-Terry utilities from best/worst implied pairs."""
    labels = {str(row["item_id"]): str(row.get("item_label") or row["item_id"]) for row in design_payload.get("rows", [])}
    item_ids = sorted(labels)
    index = {item_id: position for position, item_id in enumerate(item_ids)}
    grouped: dict[tuple[str, int, int], list[dict]] = defaultdict(list)
    for row in responses_payload.get("responses", []):
        grouped[(str(row["respondent_id"]), int(row["version"]), int(row["task_id"]))].append(row)
    comparisons = []
    for rows in grouped.values():
        best = next(str(row["item_id"]) for row in rows if row.get("best") is True)
        worst = next(str(row["item_id"]) for row in rows if row.get("worst") is True)
        shown = [str(row["item_id"]) for row in rows]
        comparisons.extend((best, other) for other in shown if other != best)
        comparisons.extend((other, worst) for other in shown if other not in {best, worst})

    def unpack(theta):
        return np.concatenate(([0.0], np.asarray(theta, dtype=float)))

    def objective(theta):
        utility = unpack(theta)
        return sum(np.logaddexp(0.0, -(utility[index[winner]] - utility[index[loser]])) for winner, loser in comparisons)

    def gradient(theta):
        utility = unpack(theta)
        grad = np.zeros(len(item_ids))
        for winner, loser in comparisons:
            difference = utility[index[winner]] - utility[index[loser]]
            probability_error = 1.0 / (1.0 + math.exp(max(-700.0, min(700.0, difference))))
            grad[index[winner]] -= probability_error
            grad[index[loser]] += probability_error
        return grad[1:]

    result = minimize(objective, np.zeros(max(0, len(item_ids) - 1)), jac=gradient, method="BFGS")
    raw_utility = unpack(result.x)
    centering = np.eye(len(item_ids)) - np.ones((len(item_ids), len(item_ids))) / len(item_ids)
    utility = centering @ raw_utility
    raw_covariance = np.zeros((len(item_ids), len(item_ids)))
    if len(item_ids) > 1:
        raw_covariance[1:, 1:] = np.asarray(result.hess_inv)
    standard_errors = np.sqrt(np.maximum(0.0, np.diag(centering @ raw_covariance @ centering.T)))
    covariance = centering @ raw_covariance @ centering.T
    counts = {item_id: {"shown": 0, "best": 0, "worst": 0} for item_id in item_ids}
    for row in responses_payload.get("responses", []):
        stats = counts[str(row["item_id"])]
        stats["shown"] += 1
        stats["best"] += int(row.get("best") is True)
        stats["worst"] += int(row.get("worst") is True)
    coefficients = []
    for item_id in item_ids:
        stats = counts[item_id]
        coefficients.append({"dimension": "item", "level": item_id, "item_label": labels[item_id], "estimate": float(utility[index[item_id]]), "standard_error": float(standard_errors[index[item_id]]), **stats, "count_score": (stats["best"] - stats["worst"]) / stats["shown"] if stats["shown"] else 0.0})
    ranking = sorted(coefficients, key=lambda row: (-row["estimate"], row["level"]))
    share_denominator = sum(math.exp(row["estimate"]) for row in ranking)
    for rank, row in enumerate(ranking, start=1):
        row["rank"] = rank
        row["preference_share"] = math.exp(row["estimate"]) / share_denominator if share_denominator else 0.0
        row["best_minus_worst"] = row["best"] - row["worst"]
        row["ci_lower"] = row["estimate"] - 1.96 * row["standard_error"]
        row["ci_upper"] = row["estimate"] + 1.96 * row["standard_error"]
    rng = np.random.default_rng(0)
    draws = rng.multivariate_normal(utility, covariance + np.eye(len(item_ids)) * 1e-12, size=4000)
    draw_ranks = np.argsort(np.argsort(-draws, axis=1), axis=1) + 1
    for row in ranking:
        ranks = draw_ranks[:, index[row["level"]]]
        row["mean_rank"] = float(np.mean(ranks))
        row["rank_interval"] = [int(np.quantile(ranks, 0.025, method="nearest")), int(np.quantile(ranks, 0.975, method="nearest"))]
        row["probability_best"] = float(np.mean(ranks == 1))
    contrasts = []
    for left, right in itertools.combinations(item_ids, 2):
        left_index, right_index = index[left], index[right]
        difference = float(utility[left_index] - utility[right_index])
        variance = float(covariance[left_index, left_index] + covariance[right_index, right_index] - 2 * covariance[left_index, right_index])
        se = math.sqrt(max(0.0, variance))
        z = difference / se if se else (math.inf if difference > 0 else -math.inf if difference < 0 else 0.0)
        probability = 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))
        contrasts.append({"left": left, "left_label": labels[left], "right": right, "right_label": labels[right], "difference": difference, "standard_error": se, "ci_lower": difference - 1.96 * se, "ci_upper": difference + 1.96 * se, "probability_left_higher": probability})
    return {"method": "maxdiff-paired-mnl", "coefficients": coefficients, "ranking": ranking, "contrasts": contrasts, "covariance": covariance.tolist(), "importance": [], "dimensions": ["item"], "n_response_rows": len(responses_payload.get("responses", [])), "n_tasks": len(grouped), "n_comparisons": len(comparisons), "log_likelihood": float(-result.fun), "converged": bool(result.success), "optimizer_message": str(result.message)}


def _maxdiff_comparisons(responses_payload: dict) -> tuple[dict[str, list[tuple[str, str]]], int]:
    grouped: dict[tuple[str, int, int], list[dict]] = defaultdict(list)
    for row in responses_payload.get("responses", []):
        grouped[(str(row["respondent_id"]), int(row["version"]), int(row["task_id"]))].append(row)
    by_respondent: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for (respondent_id, _, _), rows in grouped.items():
        best = next(str(row["item_id"]) for row in rows if row.get("best") is True)
        worst = next(str(row["item_id"]) for row in rows if row.get("worst") is True)
        shown = [str(row["item_id"]) for row in rows]
        by_respondent[respondent_id].extend((best, other) for other in shown if other != best)
        by_respondent[respondent_id].extend((other, worst) for other in shown if other not in {best, worst})
    return dict(by_respondent), len(grouped)


def _fit_bt_map(item_ids: list[str], comparisons: list[tuple[str, str]], prior: np.ndarray | None = None, ridge: float = 0.0, weights: np.ndarray | None = None) -> Any:
    index = {item_id: position for position, item_id in enumerate(item_ids)}
    target = np.zeros(len(item_ids) - 1) if prior is None else np.asarray(prior[1:] - prior[0], dtype=float)
    observation_weights = np.ones(len(comparisons)) if weights is None else np.asarray(weights, dtype=float)

    def objective(theta):
        utility = np.concatenate(([0.0], theta))
        diff = theta - target
        value = 0.5 * ridge * float(diff @ diff)
        grad = ridge * diff
        full_grad = np.zeros(len(item_ids))
        for weight, (winner, loser) in zip(observation_weights, comparisons):
            delta = utility[index[winner]] - utility[index[loser]]
            value += float(weight) * np.logaddexp(0.0, -delta)
            error = float(weight) / (1.0 + math.exp(max(-700.0, min(700.0, delta))))
            full_grad[index[winner]] -= error
            full_grad[index[loser]] += error
        grad += full_grad[1:]
        return value, grad

    return minimize(lambda theta: objective(theta), target.copy(), jac=True, method="BFGS")


def _rank_item_utilities(item_ids: list[str], labels: dict[str, str], estimates: np.ndarray, standard_errors: np.ndarray | None = None) -> list[dict]:
    shares = np.exp(estimates - np.max(estimates)); shares /= shares.sum()
    rows = []
    for index, item_id in enumerate(item_ids):
        se = float(standard_errors[index]) if standard_errors is not None else None
        rows.append({"dimension": "item", "level": item_id, "item_label": labels[item_id], "estimate": float(estimates[index]), "standard_error": se, "preference_share": float(shares[index]), "ci_lower": float(estimates[index] - 1.96 * se) if se is not None else None, "ci_upper": float(estimates[index] + 1.96 * se) if se is not None else None})
    ranking = sorted(rows, key=lambda row: (-row["estimate"], row["level"]))
    for rank, row in enumerate(ranking, 1): row["rank"] = rank
    return ranking


def fit_maxdiff_map(design_payload: dict, responses_payload: dict, seed: int = 1, iterations: int = 1000) -> dict[str, Any]:
    labels = {str(row["item_id"]): str(row.get("item_label") or row["item_id"]) for row in design_payload.get("rows", [])}
    item_ids = sorted(labels)
    by_respondent, n_tasks = _maxdiff_comparisons(responses_payload)
    all_comparisons = [comparison for comparisons in by_respondent.values() for comparison in comparisons]
    pooled_result = _fit_bt_map(item_ids, all_comparisons)
    pooled_raw = np.concatenate(([0.0], pooled_result.x)); pooled = pooled_raw - pooled_raw.mean()
    respondent_rows, respondent_vectors, converged = [], [], 0
    # A unit normal prior on deviations gives stable respondent utilities for short MaxDiff batteries.
    for respondent_id, comparisons in sorted(by_respondent.items()):
        result = _fit_bt_map(item_ids, comparisons, prior=pooled, ridge=1.0)
        raw = np.concatenate(([0.0], result.x)); utility = raw - raw.mean()
        respondent_vectors.append(utility); converged += int(result.success)
        for index, item_id in enumerate(item_ids):
            respondent_rows.append({"respondent_id": respondent_id, "dimension": "item", "level": item_id, "item_label": labels[item_id], "estimate": float(utility[index])})
    matrix = np.vstack(respondent_vectors)
    mean = matrix.mean(axis=0); se = matrix.std(axis=0, ddof=1) / math.sqrt(len(matrix)) if len(matrix) > 1 else np.zeros(len(item_ids))
    ranking = _rank_item_utilities(item_ids, labels, mean, se)
    for row in ranking:
        row.update(standard_error=None, ci_lower=None, ci_upper=None)
    return {"method": "maxdiff-map", "coefficients": ranking, "ranking": ranking, "respondent_coefficients": respondent_rows, "importance": [], "n_response_rows": len(responses_payload.get("responses", [])), "n_tasks": n_tasks, "n_respondents": len(by_respondent), "log_likelihood": float(-pooled_result.fun), "converged": converged == len(by_respondent), "respondent_models_converged": converged, "respondent_sd_mean": float(matrix.std(axis=0).mean()), "posterior_draws_recorded": 0}


def fit_maxdiff_hb(design_payload: dict, responses_payload: dict, seed: int = 1, iterations: int = 1000, *, warmup: int = 500, chains: int = 4) -> dict[str, Any]:
    """Full HB with the joint best-worst (ordered-pair multinomial) likelihood."""
    from .hb import fit_hierarchical

    labels = {str(row["item_id"]): str(row.get("item_label") or row["item_id"]) for row in design_payload.get("rows", [])}
    ids = sorted(labels)
    index = {item: i for i, item in enumerate(ids)}
    grouped = defaultdict(list)
    for row in responses_payload.get("responses", []):
        grouped[(str(row["respondent_id"]), int(row["version"]), int(row["task_id"]))].append(row)
    x_tasks, y_tasks, respondents = [], [], []
    for (rid, _, _), rows in grouped.items():
        best = [str(row["item_id"]) for row in rows if row.get("best") is True]
        worst = [str(row["item_id"]) for row in rows if row.get("worst") is True]
        if len(best) != 1 or len(worst) != 1 or best == worst:
            raise ValueError("Each MaxDiff task must have distinct best and worst choices.")
        pairs = list(itertools.permutations([str(row["item_id"]) for row in rows], 2))
        x = np.zeros((len(pairs), len(ids)))
        for i, (left, right) in enumerate(pairs):
            x[i, index[left]], x[i, index[right]] = 1, -1
        x_tasks.append(x)
        y_tasks.append(pairs.index((best[0], worst[0])))
        respondents.append(rid)
    result = fit_hierarchical({"terms": [{"dimension": "item", "level": item, "interaction": False} for item in ids],
                               "dimensions": ["item"], "x_tasks": x_tasks, "y_tasks": y_tasks,
                               "respondent_ids": respondents, "n_response_rows": len(responses_payload.get("responses", []))},
                              seed=seed, iterations=iterations, warmup=warmup, chains=chains, method="maxdiff-hb-mcmc")
    ranking = sorted(result["coefficients"], key=lambda row: -row["estimate"])
    utility_draws = result["posterior"]["respondent_draws"]
    share_draws = np.exp(utility_draws - utility_draws.max(axis=-1, keepdims=True))
    share_draws /= share_draws.sum(axis=-1, keepdims=True)
    share_draws = share_draws.mean(axis=2)
    aggregate_draws = utility_draws.mean(axis=2)
    rank_draws = np.argsort(np.argsort(-aggregate_draws, axis=-1), axis=-1) + 1
    for rank, row in enumerate(ranking, 1):
        i = index[row["level"]]
        shown = [r for r in responses_payload["responses"] if str(r["item_id"]) == row["level"]]
        ranks = rank_draws[..., i]
        row.update(rank=rank, item_label=labels[row["level"]], preference_share=float(share_draws[..., i].mean()),
                   preference_share_interval=np.quantile(share_draws[..., i], [.025, .975]).tolist(),
                   mean_rank=float(ranks.mean()), rank_interval=np.quantile(ranks, [.025, .975], method="nearest").astype(int).tolist(),
                   probability_best=float(np.mean(ranks == 1)), shown=len(shown),
                   best_minus_worst=sum(int(r.get("best") is True) - int(r.get("worst") is True) for r in shown))
    result.update(ranking=ranking, importance=[], likelihood="joint-best-worst-multinomial")
    return result


def fit_maxdiff_latent_class(design_payload: dict, responses_payload: dict, classes: int | str = "auto", seed: int = 1, iterations: int = 100) -> dict[str, Any]:
    labels = {str(row["item_id"]): str(row.get("item_label") or row["item_id"]) for row in design_payload.get("rows", [])}
    item_ids = sorted(labels); item_index = {item: index for index, item in enumerate(item_ids)}
    by_respondent, n_tasks = _maxdiff_comparisons(responses_payload); respondent_ids = sorted(by_respondent)

    def fit_k(k: int) -> dict:
        rng = np.random.default_rng(seed + k)
        utilities = rng.normal(0, 0.15, size=(k, len(item_ids))); utilities -= utilities.mean(axis=1, keepdims=True)
        shares = np.ones(k) / k; membership = np.ones((len(respondent_ids), k)) / k
        converged = False
        for _ in range(iterations):
            log_prob = np.zeros_like(membership)
            for r, respondent_id in enumerate(respondent_ids):
                for c in range(k):
                    log_prob[r, c] = math.log(shares[c] + 1e-15) - sum(np.logaddexp(0.0, -(utilities[c, item_index[w]] - utilities[c, item_index[l]])) for w, l in by_respondent[respondent_id])
            log_prob -= log_prob.max(axis=1, keepdims=True); membership_new = np.exp(log_prob); membership_new /= membership_new.sum(axis=1, keepdims=True)
            shares_new = membership_new.mean(axis=0)
            updated = []
            all_comparisons, all_weights = [], []
            for respondent_id in respondent_ids: all_comparisons.extend(by_respondent[respondent_id])
            for c in range(k):
                all_weights = np.concatenate([np.repeat(membership_new[r, c], len(by_respondent[respondent_id])) for r, respondent_id in enumerate(respondent_ids)])
                result = _fit_bt_map(item_ids, all_comparisons, prior=utilities[c], ridge=1e-4, weights=all_weights)
                raw = np.concatenate(([0.0], result.x)); updated.append(raw - raw.mean())
            utilities_new = np.vstack(updated)
            if np.max(np.abs(utilities_new - utilities)) < 1e-6 and np.max(np.abs(shares_new - shares)) < 1e-6: converged = True
            utilities, shares, membership = utilities_new, shares_new, membership_new
            if converged: break
        log_likelihood = 0.0
        for respondent_id in respondent_ids:
            values = [math.log(shares[c] + 1e-15) - sum(np.logaddexp(0.0, -(utilities[c, item_index[w]] - utilities[c, item_index[l]])) for w, l in by_respondent[respondent_id]) for c in range(k)]
            maximum = max(values); log_likelihood += maximum + math.log(sum(math.exp(value - maximum) for value in values))
        parameters = k * (len(item_ids) - 1) + (k - 1); bic = -2 * log_likelihood + parameters * math.log(max(1, len(respondent_ids)))
        return {"k": k, "utilities": utilities, "shares": shares, "membership": membership, "log_likelihood": log_likelihood, "bic": bic, "converged": converged}

    candidates = range(1, min(4, len(respondent_ids)) + 1) if classes == "auto" else [int(classes)]
    fits = [fit_k(k) for k in candidates]; chosen = min(fits, key=lambda fit: fit["bic"])
    average = chosen["shares"] @ chosen["utilities"]
    ranking = _rank_item_utilities(item_ids, labels, average)
    class_coefficients = [{"class_id": c + 1, "class_share": float(chosen["shares"][c]), "dimension": "item", "level": item_id, "item_label": labels[item_id], "estimate": float(chosen["utilities"][c, index])} for c in range(chosen["k"]) for index, item_id in enumerate(item_ids)]
    class_membership = [{"respondent_id": respondent_id, **{f"class_{c + 1}_probability": float(chosen["membership"][r, c]) for c in range(chosen["k"])}, "assigned_class": int(np.argmax(chosen["membership"][r])) + 1} for r, respondent_id in enumerate(respondent_ids)]
    return {"method": "maxdiff-latent-class", "coefficients": ranking, "ranking": ranking, "class_coefficients": class_coefficients, "class_membership": class_membership, "importance": [], "n_response_rows": len(responses_payload.get("responses", [])), "n_tasks": n_tasks, "n_respondents": len(respondent_ids), "n_classes": chosen["k"], "selected_by": "bic" if classes == "auto" else "requested", "class_weights": chosen["shares"].tolist(), "log_likelihood": float(chosen["log_likelihood"]), "bic": float(chosen["bic"]), "candidate_bic": [{"classes": fit["k"], "bic": float(fit["bic"])} for fit in fits], "converged": bool(chosen["converged"])}


def design_lookup(design_payload: dict) -> dict[tuple[int, int, int], dict]:
    lookup = {}
    for row in design_payload.get("rows", []):
        key = (int(row["version"]), int(row["task_id"]), int(row["alternative_id"]))
        lookup[key] = row
    return lookup


def estimate_choice_counts(design_payload: dict, responses_payload: dict, interactions: dict | None = None) -> dict[str, Any]:
    lookup = design_lookup(design_payload)
    reserved = {"design_id", "version", "task_id", "alternative_id", "profile_id", "is_none"}
    dimensions = [key for key in design_payload.get("rows", [{}])[0] if key not in reserved]
    stats: dict[tuple[str, str], dict[str, float]] = defaultdict(lambda: {"shown": 0, "chosen": 0})
    interaction_stats: dict[tuple[str, str], dict[str, float]] = defaultdict(lambda: {"shown": 0, "chosen": 0})
    interaction_defs = list((interactions or {}).values())
    response_rows = responses_payload.get("responses", [])
    for response in response_rows:
        key = (int(response["version"]), int(response["task_id"]), int(response["alternative_id"]))
        profile = lookup.get(key)
        if not profile:
            continue
        if profile.get("is_none"):
            continue
        for dim in dimensions:
            level = str(profile.get(dim))
            stats[(dim, level)]["shown"] += 1
            if response.get("choice"):
                stats[(dim, level)]["chosen"] += 1
        for interaction in interaction_defs:
            dims = interaction.get("dimensions", [])
            if len(dims) != 2:
                continue
            term_name = ":".join(dims)
            term_level = "|".join(str(profile.get(dim)) for dim in dims)
            interaction_stats[(term_name, term_level)]["shown"] += 1
            if response.get("choice"):
                interaction_stats[(term_name, term_level)]["chosen"] += 1

    by_dimension: dict[str, list[dict]] = defaultdict(list)
    for (dim, level), values in sorted(stats.items()):
        shown = int(values["shown"])
        chosen = int(values["chosen"])
        rate = chosen / shown if shown else 0.0
        by_dimension[dim].append({"dimension": dim, "level": level, "shown": shown, "chosen": chosen, "choice_rate": rate})

    coefficients = []
    importance = []
    for dim, rows in by_dimension.items():
        mean_rate = sum(row["choice_rate"] for row in rows) / len(rows) if rows else 0.0
        for row in rows:
            row["utility"] = row["choice_rate"] - mean_rate
            coefficients.append({
                "term": f"{dim}:{row['level']}",
                "dimension": dim,
                "level": row["level"],
                "estimate": row["utility"],
                "shown": row["shown"],
                "chosen": row["chosen"],
                "choice_rate": row["choice_rate"],
            })
        utilities = [row["utility"] for row in rows]
        importance.append({
            "dimension": dim,
            "range": (max(utilities) - min(utilities)) if utilities else 0.0,
        })

    interaction_coefficients = []
    interaction_by_term: dict[str, list[dict]] = defaultdict(list)
    for (term, level), values in sorted(interaction_stats.items()):
        shown = int(values["shown"])
        chosen = int(values["chosen"])
        rate = chosen / shown if shown else 0.0
        interaction_by_term[term].append({"term": term, "level": level, "shown": shown, "chosen": chosen, "choice_rate": rate})
    for term, rows in interaction_by_term.items():
        mean_rate = sum(row["choice_rate"] for row in rows) / len(rows) if rows else 0.0
        for row in rows:
            interaction_coefficients.append({
                "term": f"{term}:{row['level']}",
                "dimension": term,
                "level": row["level"],
                "estimate": row["choice_rate"] - mean_rate,
                "shown": row["shown"],
                "chosen": row["chosen"],
                "choice_rate": row["choice_rate"],
                "interaction": True,
            })

    total_range = sum(item["range"] for item in importance)
    for item in importance:
        item["importance"] = item["range"] / total_range if total_range else 0.0

    return {
        "method": "choice-counts",
        "n_response_rows": len(response_rows),
        "dimensions": dimensions,
        "coefficients": sorted(coefficients + interaction_coefficients, key=lambda item: (item["dimension"], item["level"])),
        "importance": sorted(importance, key=lambda item: item["importance"], reverse=True),
    }


def dimensions_from_design(design_payload: dict) -> list[str]:
    reserved = {"design_id", "version", "task_id", "alternative_id", "profile_id", "is_none"}
    for row in design_payload.get("rows", []):
        if row.get("is_none"):
            continue
        return [key for key in row if key not in reserved]
    return []


def design_levels(design_payload: dict, dimensions: list[str]) -> dict[str, list[str]]:
    levels: dict[str, set[str]] = {dim: set() for dim in dimensions}
    for row in design_payload.get("rows", []):
        if row.get("is_none"):
            continue
        for dim in dimensions:
            levels[dim].add(str(row.get(dim)))
    return {dim: sorted(values) for dim, values in levels.items()}


def choice_feature_dataset(design_payload: dict, responses_payload: dict, interactions: dict | None = None) -> dict[str, Any]:
    lookup = design_lookup(design_payload)
    dimensions = dimensions_from_design(design_payload)
    levels_by_dim = design_levels(design_payload, dimensions)
    main_terms = [{"dimension": dim, "level": level, "interaction": False} for dim in dimensions for level in levels_by_dim[dim]]
    interaction_terms = []
    for interaction in (interactions or {}).values():
        dims = interaction.get("dimensions", [])
        if len(dims) != 2:
            continue
        term_dim = ":".join(dims)
        levels = sorted({
            "|".join(str(row.get(dim)) for dim in dims)
            for row in design_payload.get("rows", [])
            if not row.get("is_none")
        })
        interaction_terms.extend({"dimension": term_dim, "level": level, "interaction": True, "components": dims} for level in levels)
    terms = main_terms + interaction_terms
    has_none = any(row.get("is_none") for row in design_payload.get("rows", []))
    if has_none:
        terms.append({"dimension": "__none__", "level": "none", "interaction": False})
    term_counts = {term["dimension"]: sum(t["dimension"] == term["dimension"] for t in terms) for term in terms}

    task_rows: dict[tuple[str, int, int], list[dict]] = defaultdict(list)
    for response in responses_payload.get("responses", []):
        key = (int(response["version"]), int(response["task_id"]), int(response["alternative_id"]))
        profile = lookup.get(key)
        if not profile:
            raise ValueError("Response references an alternative outside the design.")
        task_key = (str(response["respondent_id"]), int(response["version"]), int(response["task_id"]))
        task_rows[task_key].append({"response": response, "profile": profile})

    x_tasks = []
    y_tasks = []
    respondent_ids = []
    for rows in task_rows.values():
        if sum(row["response"].get("choice") is True for row in rows) != 1:
            raise ValueError("Each fitted task must have exactly one choice.")
        x = np.zeros((len(rows), len(terms)), dtype=float)
        for row_index, row in enumerate(rows):
            profile = row["profile"]
            for col_index, term in enumerate(terms):
                if term["dimension"] == "__none__":
                    x[row_index, col_index] = float(bool(profile.get("is_none")))
                    continue
                if profile.get("is_none"):
                    continue
                if term["interaction"]:
                    value = "|".join(str(profile.get(dim)) for dim in term["components"])
                else:
                    value = str(profile.get(term["dimension"]))
                x[row_index, col_index] = 1.0 if value == term["level"] else 0.0
                # Sum-to-zero coding makes the outside-option intercept
                # relative to the average real profile, including interactions.
                if has_none:
                    x[row_index, col_index] -= 1.0 / term_counts[term["dimension"]]
        chosen_index = next(index for index, row in enumerate(rows) if row["response"].get("choice"))
        x_tasks.append(x)
        y_tasks.append(chosen_index)
        respondent_ids.append(str(rows[0]["response"]["respondent_id"]))

    return {
        "dimensions": dimensions,
        "terms": terms,
        "x_tasks": x_tasks,
        "y_tasks": y_tasks,
        "respondent_ids": respondent_ids,
        "n_response_rows": len(responses_payload.get("responses", [])),
    }


def optimize_choice_model(
    x_tasks: list[np.ndarray],
    y_tasks: list[int],
    n_terms: int,
    ridge: float = 1e-6,
    prior_mean: np.ndarray | None = None,
    task_weights: np.ndarray | None = None,
) -> Any:
    if prior_mean is None:
        prior_mean = np.zeros(n_terms)
    if task_weights is None:
        task_weights = np.ones(len(x_tasks))

    def objective(beta: np.ndarray) -> tuple[float, np.ndarray]:
        diff = beta - prior_mean
        losses = [0.5 * ridge * float(np.dot(diff, diff))]
        grad = ridge * diff
        for weight, x, chosen_index in zip(task_weights, x_tasks, y_tasks):
            if weight <= 0:
                continue
            utilities = x @ beta
            utilities -= np.max(utilities)
            exp_u = np.exp(utilities)
            probs = exp_u / np.sum(exp_u)
            losses.append(float(weight) * (math.log(float(np.sum(exp_u))) - float(utilities[chosen_index])))
            grad += float(weight) * (x.T @ probs - x[chosen_index])
        return math.fsum(losses), grad

    result = minimize(lambda beta: objective(beta), np.array(prior_mean, dtype=float), jac=True, method="BFGS")
    if result.success or not np.isfinite(result.x).all():
        return result

    # Retry the identical objective/sample using its analytic curvature. BFGS
    # can lose line-search precision just above its absolute gradient tolerance.
    # Never drop/resample a bootstrap replicate or relax that tolerance.
    def hessian(beta):
        value = ridge * np.eye(n_terms)
        for weight, x in zip(task_weights, x_tasks):
            if weight <= 0:
                continue
            probs = softmax(x @ beta)
            mean = probs @ x
            value += float(weight) * (x.T @ (probs[:, None] * x) - np.outer(mean, mean))
        return value

    retry = minimize(objective, result.x, jac=True, hess=hessian,
                     method="trust-exact", options={"gtol": 1e-5, "maxiter": 200})
    retry.success = bool(retry.success and np.isfinite(retry.x).all()
                         and np.max(np.abs(retry.jac)) <= 1e-5)
    retry.message = f"BFGS: {result.message}; trust-exact retry: {retry.message}"
    if not retry.success and np.max(np.abs(retry.jac)) < 1e-3:
        # Close to a stationary point, loss changes can be below floating-point
        # resolution. An analytic Newton step can still satisfy the *original*
        # gradient criterion. Require gradient reduction and no resolved loss rise.
        for _ in range(3):
            try:
                step = np.linalg.solve(hessian(retry.x), retry.jac)
            except np.linalg.LinAlgError:
                break
            candidate = retry.x - step
            value, gradient = objective(candidate)
            tolerance = 64 * np.finfo(float).eps * max(1., abs(retry.fun))
            if (not np.isfinite(candidate).all() or not np.isfinite(value)
                    or value > retry.fun + tolerance
                    or np.max(np.abs(gradient)) >= np.max(np.abs(retry.jac))):
                break
            retry.x, retry.fun, retry.jac = candidate, value, gradient
            if np.max(np.abs(gradient)) <= 1e-5:
                retry.success = True
                retry.message += "; analytic Newton polish met original gradient tolerance."
                break
    return retry


def task_log_likelihood(x: np.ndarray, chosen_index: int, beta: np.ndarray) -> float:
    utilities = x @ beta
    utilities -= np.max(utilities)
    exp_u = np.exp(utilities)
    probs = exp_u / np.sum(exp_u)
    return math.log(float(probs[chosen_index]) + 1e-15)


def coefficients_from_beta(terms: list[dict], beta: np.ndarray, include_none_stats: bool = True) -> tuple[list[dict], list[dict]]:
    raw_by_dim: dict[str, list[dict]] = defaultdict(list)
    for term, estimate in zip(terms, beta):
        raw_by_dim[term["dimension"]].append({"dimension": term["dimension"], "level": term["level"], "estimate": float(estimate), "interaction": term["interaction"]})

    coefficients = []
    importance = []
    for dim, rows in raw_by_dim.items():
        if dim == "__none__":
            coefficients.append({"term": "__none__:none", "dimension": dim, "level": "none", "estimate": rows[0]["estimate"], "outside_option": True})
            continue
        mean_estimate = sum(row["estimate"] for row in rows) / len(rows)
        centered = []
        for row in rows:
            estimate = row["estimate"] - mean_estimate
            centered.append(estimate)
            coefficients.append({
                "term": f"{dim}:{row['level']}",
                "dimension": dim,
                "level": row["level"],
                "estimate": estimate,
                **({"shown": None, "chosen": None, "choice_rate": None} if include_none_stats else {}),
                **({"interaction": True} if row.get("interaction") else {}),
            })
        importance.append({"dimension": dim, "range": max(centered) - min(centered) if centered else 0.0})

    total_range = sum(row["range"] for row in importance)
    for row in importance:
        row["importance"] = row["range"] / total_range if total_range else 0.0

    return sorted(coefficients, key=lambda item: (item["dimension"], item["level"])), sorted(importance, key=lambda item: item["importance"], reverse=True)


def fit_mnl(design_payload: dict, responses_payload: dict, interactions: dict | None = None, ridge: float = 1e-6,
            *, bootstrap: int = 0, seed: int = 1) -> dict[str, Any]:
    if bootstrap != 0 and bootstrap < 20:
        raise ValueError("Use zero or at least 20 respondent bootstrap replicates (200+ recommended).")
    dataset = choice_feature_dataset(design_payload, responses_payload, interactions)
    dimensions = dataset["dimensions"]
    terms = dataset["terms"]
    x_tasks = dataset["x_tasks"]
    y_tasks = dataset["y_tasks"]

    if not x_tasks or not terms:
        raise ValueError("No estimable choice tasks remain.")

    result = optimize_choice_model(x_tasks, y_tasks, len(terms), ridge=ridge)
    coefficients, importance = coefficients_from_beta(terms, result.x)

    analysis = {
        "method": "mnl-mle",
        "n_response_rows": dataset["n_response_rows"],
        "n_tasks": len(x_tasks),
        "dimensions": dimensions,
        "coefficients": coefficients,
        "importance": importance,
        "log_likelihood": -float(result.fun),
        "converged": bool(result.success),
        "optimizer_message": str(result.message),
    }
    if bootstrap:
        groups = defaultdict(list)
        for i, rid in enumerate(dataset["respondent_ids"]):
            groups[rid].append(i)
        ids = sorted(groups)
        if len(ids) < 2:
            raise ValueError("Respondent bootstrap requires at least two respondents.")
        rng = np.random.default_rng(seed)
        samples = []
        for _ in range(bootstrap):
            indexes = [i for rid in rng.choice(ids, size=len(ids), replace=True) for i in groups[rid]]
            fitted = optimize_choice_model([x_tasks[i] for i in indexes], [y_tasks[i] for i in indexes], len(terms), ridge=ridge)
            if not fitted.success or not np.isfinite(fitted.x).all():
                raise ValueError("A respondent bootstrap fit failed; no partial interval was produced.")
            rows, _ = coefficients_from_beta(terms, fitted.x)
            samples.append([row["estimate"] for row in rows])
        samples = np.asarray(samples)
        for i, row in enumerate(coefficients):
            row.update(standard_error=float(samples[:, i].std(ddof=1)),
                       ci_lower=float(np.quantile(samples[:, i], .025)), ci_upper=float(np.quantile(samples[:, i], .975)),
                       interval_kind="bootstrap-percentile", interval_level=.95)
        analysis["posterior"] = {"kind": "respondent-bootstrap", "terms": coefficients,
                                  "respondent_ids": [], "respondent_draws": samples[None, :, None, :]}
        analysis["uncertainty"] = {"kind": "respondent-bootstrap", "replicates": bootstrap, "seed": seed,
                                   "level": .95, "resampling_unit": "respondent"}
    return analysis


def fit_map(
    design_payload: dict,
    responses_payload: dict,
    interactions: dict | None = None,
    seed: int = 1,
    iterations: int = 1000,
    prior_precision: float = 0.5,
) -> dict[str, Any]:
    dataset = choice_feature_dataset(design_payload, responses_payload, interactions)
    terms = dataset["terms"]
    x_tasks = dataset["x_tasks"]
    y_tasks = dataset["y_tasks"]
    respondent_ids = dataset["respondent_ids"]
    if not x_tasks or not terms:
        raise ValueError("No estimable choice tasks remain.")

    pooled_result = optimize_choice_model(x_tasks, y_tasks, len(terms), ridge=1e-6)
    respondent_tasks: dict[str, tuple[list[np.ndarray], list[int]]] = defaultdict(lambda: ([], []))
    for respondent_id, x, y in zip(respondent_ids, x_tasks, y_tasks):
        respondent_tasks[respondent_id][0].append(x)
        respondent_tasks[respondent_id][1].append(y)

    respondent_betas = []
    respondent_coefficients = []
    converged_count = 0
    for respondent_id in sorted(respondent_tasks):
        rx, ry = respondent_tasks[respondent_id]
        result = optimize_choice_model(rx, ry, len(terms), ridge=prior_precision, prior_mean=pooled_result.x)
        converged_count += int(bool(result.success))
        respondent_betas.append(result.x)
        coeffs, _ = coefficients_from_beta(terms, result.x)
        for row in coeffs:
            respondent_coefficients.append({
                "respondent_id": respondent_id,
                "term": row["term"],
                "dimension": row["dimension"],
                "level": row["level"],
                "estimate": row["estimate"],
                **({"interaction": True} if row.get("interaction") else {}),
            })

    aggregate_beta = np.mean(np.vstack(respondent_betas), axis=0) if respondent_betas else pooled_result.x
    coefficients, importance = coefficients_from_beta(terms, aggregate_beta)
    posterior_sd = np.std(np.vstack(respondent_betas), axis=0).tolist() if len(respondent_betas) > 1 else [0.0 for _ in terms]
    return {
        "method": "respondent-map",
        "n_response_rows": dataset["n_response_rows"],
        "n_tasks": len(x_tasks),
        "n_respondents": len(respondent_tasks),
        "dimensions": dataset["dimensions"],
        "coefficients": coefficients,
        "respondent_coefficients": sorted(respondent_coefficients, key=lambda item: (item["respondent_id"], item["dimension"], item["level"])),
        "importance": importance,
        "log_likelihood": -float(pooled_result.fun),
        "converged": converged_count == len(respondent_tasks),
        "respondent_models_converged": converged_count,
        "respondent_sd_mean": float(np.mean(posterior_sd)) if posterior_sd else 0.0,
        "seed": seed,
        "iterations": iterations,
        "posterior_draws_recorded": 0,
    }


def fit_hb(design_payload: dict, responses_payload: dict, interactions: dict | None = None,
           seed: int = 1, iterations: int = 1000, *, warmup: int = 500, chains: int = 4) -> dict[str, Any]:
    from .hb import fit_hierarchical

    return fit_hierarchical(choice_feature_dataset(design_payload, responses_payload, interactions),
                            seed=seed, iterations=iterations, warmup=warmup, chains=chains)


def fit_latent_class(
    design_payload: dict,
    responses_payload: dict,
    interactions: dict | None = None,
    classes: int | str = 2,
    seed: int = 1,
    iterations: int = 100,
    ridge: float = 1e-6,
) -> dict[str, Any]:
    dataset = choice_feature_dataset(design_payload, responses_payload, interactions)
    terms = dataset["terms"]
    x_tasks = dataset["x_tasks"]
    y_tasks = dataset["y_tasks"]
    respondent_ids = dataset["respondent_ids"]
    respondent_order = sorted(set(respondent_ids))
    respondent_index = {respondent_id: index for index, respondent_id in enumerate(respondent_order)}
    if classes == "auto":
        n_classes = min(4, max(2, int(math.sqrt(max(1, len(respondent_order))))))
        selected_by = "auto"
    else:
        n_classes = int(classes)
        selected_by = "fixed"
    if n_classes < 1:
        raise ValueError("classes must be positive")
    if not x_tasks or not terms:
        raise ValueError("No estimable choice tasks remain.")

    rng = np.random.default_rng(seed)
    pooled = optimize_choice_model(x_tasks, y_tasks, len(terms), ridge=ridge).x
    betas = np.vstack([pooled + rng.normal(0, 0.1, len(terms)) for _ in range(n_classes)])
    weights = np.ones(n_classes) / n_classes
    memberships = np.ones((len(respondent_order), n_classes)) / n_classes
    previous_ll = -math.inf
    converged = False
    task_respondent_indices = np.array([respondent_index[respondent_id] for respondent_id in respondent_ids])

    for _ in range(iterations):
        log_memberships = np.zeros((len(respondent_order), n_classes), dtype=float)
        for class_index in range(n_classes):
            log_memberships[:, class_index] = math.log(float(weights[class_index]) + 1e-15)
        for task_index, (x, y) in enumerate(zip(x_tasks, y_tasks)):
            ridx = task_respondent_indices[task_index]
            for class_index in range(n_classes):
                log_memberships[ridx, class_index] += task_log_likelihood(x, y, betas[class_index])
        row_max = np.max(log_memberships, axis=1, keepdims=True)
        exp_memberships = np.exp(log_memberships - row_max)
        row_sums = np.sum(exp_memberships, axis=1, keepdims=True)
        memberships = exp_memberships / row_sums
        ll = float(np.sum(row_max + np.log(row_sums + 1e-15)))
        weights = np.mean(memberships, axis=0)
        for class_index in range(n_classes):
            task_weights = np.array([memberships[ridx, class_index] for ridx in task_respondent_indices])
            result = optimize_choice_model(x_tasks, y_tasks, len(terms), ridge=ridge, prior_mean=betas[class_index], task_weights=task_weights)
            betas[class_index] = result.x
        if abs(ll - previous_ll) < 1e-6:
            converged = True
            previous_ll = ll
            break
        previous_ll = ll

    aggregate_beta = weights @ betas
    coefficients, importance = coefficients_from_beta(terms, aggregate_beta)
    class_coefficients = []
    for class_index, beta in enumerate(betas):
        coeffs, _ = coefficients_from_beta(terms, beta)
        for row in coeffs:
            class_coefficients.append({
                "class": class_index + 1,
                "class_weight": float(weights[class_index]),
                "term": row["term"],
                "dimension": row["dimension"],
                "level": row["level"],
                "estimate": row["estimate"],
                **({"interaction": True} if row.get("interaction") else {}),
            })
    class_membership = []
    for respondent_id, probs in zip(respondent_order, memberships):
        assigned = int(np.argmax(probs)) + 1
        for class_index, probability in enumerate(probs):
            class_membership.append({
                "respondent_id": respondent_id,
                "class": class_index + 1,
                "probability": float(probability),
                "assigned": assigned == class_index + 1,
            })

    return {
        "method": "latent-class-mnl",
        "n_classes": n_classes,
        "selected_by": selected_by,
        "n_response_rows": dataset["n_response_rows"],
        "n_tasks": len(x_tasks),
        "n_respondents": len(respondent_order),
        "dimensions": dataset["dimensions"],
        "coefficients": coefficients,
        "class_coefficients": sorted(class_coefficients, key=lambda item: (item["class"], item["dimension"], item["level"])),
        "class_membership": sorted(class_membership, key=lambda item: (item["respondent_id"], item["class"])),
        "importance": importance,
        "log_likelihood": previous_ll,
        "converged": converged,
        "iterations": iterations,
        "seed": seed,
        "class_weights": [float(weight) for weight in weights],
    }


CONSTRAINT_VIOLATION_TOLERANCE = 1e-6


def constraint_diagnostics(coefficients: list[dict], constraints: dict, dimensions: dict) -> list[dict]:
    by_dimension: dict[str, list[dict]] = defaultdict(list)
    for row in coefficients:
        by_dimension[row["dimension"]].append(row)

    diagnostics = []
    for dim, constraint in sorted(constraints.items()):
        rows = by_dimension.get(dim, [])
        if not rows:
            diagnostics.append({"dimension": dim, "kind": constraint.get("kind"), "valid": True, "violations": []})
            continue
        direction = constraint.get("kind")
        dimension = dimensions.get(dim, {})
        if dimension.get("type") == "continuous":
            ordered = sorted(rows, key=lambda row: float(row["level"]))
        else:
            level_order = {str(level): index for index, level in enumerate(dimension.get("levels", []))}
            ordered = sorted(rows, key=lambda row: level_order.get(str(row["level"]), 10_000))
        violations = []
        for left, right in zip(ordered, ordered[1:]):
            left_estimate = float(left["estimate"])
            right_estimate = float(right["estimate"])
            delta = right_estimate - left_estimate
            if direction == "increasing" and delta < -CONSTRAINT_VIOLATION_TOLERANCE:
                violations.append({"from": left["level"], "to": right["level"], "from_estimate": left_estimate, "to_estimate": right_estimate})
            if direction == "decreasing" and delta > CONSTRAINT_VIOLATION_TOLERANCE:
                violations.append({"from": left["level"], "to": right["level"], "from_estimate": left_estimate, "to_estimate": right_estimate})
        diagnostics.append({"dimension": dim, "kind": direction, "valid": not violations, "violations": violations})
    return diagnostics


def level_key(value: Any) -> str:
    if isinstance(value, (int, float)):
        return str(float(value))
    if isinstance(value, str):
        try:
            return str(float(value))
        except ValueError:
            return value
    return str(value)


def utility_lookup(coefficients_payload: dict) -> dict[tuple[str, str], float]:
    utilities = {}
    for row in coefficients_payload.get("coefficients", []):
        utilities[(row["dimension"], str(row["level"]))] = float(row["estimate"])
        utilities[(row["dimension"], level_key(row["level"]))] = float(row["estimate"])
    return utilities


def _interpolate_levels(sorted_pairs: list[tuple[float, float]], value: float) -> float:
    if not sorted_pairs:
        return 0.0
    if value <= sorted_pairs[0][0]:
        return sorted_pairs[0][1]
    if value >= sorted_pairs[-1][0]:
        return sorted_pairs[-1][1]
    for (x0, y0), (x1, y1) in zip(sorted_pairs, sorted_pairs[1:]):
        if x0 <= value <= x1:
            if x1 == x0:
                return y0
            return y0 + (y1 - y0) * (value - x0) / (x1 - x0)
    return 0.0


def _build_utility_resolver(coefficients: list[dict], dimensions: dict | None) -> dict:
    dimensions = dimensions or {}
    main_pairs: dict[str, list[tuple[Any, float]]] = defaultdict(list)
    interaction_entries: dict[str, list[tuple[list[str], float]]] = defaultdict(list)
    for row in coefficients:
        dim = row.get("dimension")
        level = row.get("level")
        try:
            estimate = float(row.get("estimate", 0.0))
        except (TypeError, ValueError):
            continue
        if dim is None:
            continue
        if ":" in dim:
            interaction_entries[dim].append((str(level).split("|"), estimate))
        else:
            main_pairs[dim].append((level, estimate))
    dim_types = {name: dim.get("type", "categorical") for name, dim in dimensions.items()}
    main_continuous: dict[str, list[tuple[float, float]]] = {}
    for dim, pairs in main_pairs.items():
        if dim_types.get(dim) == "continuous":
            numeric = []
            for level, estimate in pairs:
                try:
                    numeric.append((float(level), estimate))
                except (TypeError, ValueError):
                    continue
            numeric.sort(key=lambda pair: pair[0])
            main_continuous[dim] = numeric
    return {
        "main_pairs": dict(main_pairs),
        "main_continuous": main_continuous,
        "interaction_entries": dict(interaction_entries),
        "dim_types": dim_types,
    }


def _resolve_main(resolver: dict, dim: str, value: Any) -> float:
    if dim not in resolver["main_pairs"]:
        return 0.0
    if resolver["dim_types"].get(dim) == "continuous":
        pairs = resolver["main_continuous"].get(dim, [])
        try:
            return _interpolate_levels(pairs, float(value))
        except (TypeError, ValueError):
            return 0.0
    wanted = level_key(value)
    for level, estimate in resolver["main_pairs"][dim]:
        if level_key(level) == wanted or str(level) == str(value):
            return estimate
    return 0.0


def _resolve_interaction(resolver: dict, dim_chain: str, product_values: dict) -> float:
    components = dim_chain.split(":")
    if not all(component in product_values for component in components):
        return 0.0
    entries = resolver["interaction_entries"].get(dim_chain, [])
    if not entries:
        return 0.0
    dim_types = resolver["dim_types"]
    continuous_index = None
    for idx, component in enumerate(components):
        if dim_types.get(component) == "continuous":
            if continuous_index is not None:
                return 0.0  # two continuous components in interaction — unsupported
            continuous_index = idx
    if continuous_index is None:
        wanted = [level_key(product_values[c]) for c in components]
        for parts, estimate in entries:
            if [level_key(p) for p in parts] == wanted:
                return estimate
        return 0.0
    categorical_wanted = [
        (idx, level_key(product_values[components[idx]]))
        for idx in range(len(components))
        if idx != continuous_index
    ]
    sub_pairs: list[tuple[float, float]] = []
    for parts, estimate in entries:
        matches = all(level_key(parts[idx]) == wanted for idx, wanted in categorical_wanted)
        if not matches:
            continue
        try:
            sub_pairs.append((float(parts[continuous_index]), estimate))
        except (TypeError, ValueError):
            continue
    sub_pairs.sort(key=lambda pair: pair[0])
    try:
        value = float(product_values[components[continuous_index]])
    except (TypeError, ValueError):
        return 0.0
    return _interpolate_levels(sub_pairs, value)


def simulate_market(coefficients_payload: dict, market: dict, rule: str = "share", draws: int | None = None, seed: int | None = None, dimensions: dict | None = None, **kwargs) -> dict[str, Any]:
    from .simulation import simulate_market as simulate

    return simulate(coefficients_payload, market, rule, draws, seed, dimensions, **kwargs)
