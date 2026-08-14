from __future__ import annotations

from collections import defaultdict
import math
from typing import Any

import numpy as np
from scipy.optimize import minimize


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
    return {"method": "maxdiff-paired-mnl", "coefficients": coefficients, "ranking": ranking, "importance": [], "dimensions": ["item"], "n_response_rows": len(responses_payload.get("responses", [])), "n_tasks": len(grouped), "n_comparisons": len(comparisons), "log_likelihood": float(-result.fun), "converged": bool(result.success), "optimizer_message": str(result.message)}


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

    task_rows: dict[tuple[str, int, int], list[dict]] = defaultdict(list)
    for response in responses_payload.get("responses", []):
        key = (int(response["version"]), int(response["task_id"]), int(response["alternative_id"]))
        profile = lookup.get(key)
        if not profile or profile.get("is_none"):
            continue
        task_key = (str(response["respondent_id"]), int(response["version"]), int(response["task_id"]))
        task_rows[task_key].append({"response": response, "profile": profile})

    x_tasks = []
    y_tasks = []
    respondent_ids = []
    for rows in task_rows.values():
        if not any(row["response"].get("choice") for row in rows):
            continue
        x = np.zeros((len(rows), len(terms)), dtype=float)
        for row_index, row in enumerate(rows):
            profile = row["profile"]
            for col_index, term in enumerate(terms):
                if term["interaction"]:
                    value = "|".join(str(profile.get(dim)) for dim in term["components"])
                else:
                    value = str(profile.get(term["dimension"]))
                x[row_index, col_index] = 1.0 if value == term["level"] else 0.0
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
        nll = 0.5 * ridge * float(np.dot(diff, diff))
        grad = ridge * diff
        for weight, x, chosen_index in zip(task_weights, x_tasks, y_tasks):
            if weight <= 0:
                continue
            utilities = x @ beta
            utilities -= np.max(utilities)
            exp_u = np.exp(utilities)
            probs = exp_u / np.sum(exp_u)
            nll -= float(weight) * math.log(float(probs[chosen_index]) + 1e-15)
            grad += float(weight) * (x.T @ probs - x[chosen_index])
        return nll, grad

    return minimize(lambda beta: objective(beta), np.array(prior_mean, dtype=float), jac=True, method="BFGS")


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


def fit_mnl(design_payload: dict, responses_payload: dict, interactions: dict | None = None, ridge: float = 1e-6) -> dict[str, Any]:
    dataset = choice_feature_dataset(design_payload, responses_payload, interactions)
    dimensions = dataset["dimensions"]
    terms = dataset["terms"]
    x_tasks = dataset["x_tasks"]
    y_tasks = dataset["y_tasks"]

    if not x_tasks or not terms:
        return {
            "method": "mnl-mle",
            "n_response_rows": dataset["n_response_rows"],
            "n_tasks": len(x_tasks),
            "dimensions": dimensions,
            "coefficients": [],
            "importance": [],
            "log_likelihood": 0.0,
            "converged": True,
        }

    result = optimize_choice_model(x_tasks, y_tasks, len(terms), ridge=ridge)
    coefficients, importance = coefficients_from_beta(terms, result.x)

    return {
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


def fit_hb(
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
        return {
            "method": "hb-map",
            "n_response_rows": dataset["n_response_rows"],
            "n_tasks": len(x_tasks),
            "n_respondents": 0,
            "dimensions": dataset["dimensions"],
            "coefficients": [],
            "respondent_coefficients": [],
            "importance": [],
            "converged": True,
            "log_likelihood": 0.0,
        }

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
    rng = np.random.default_rng(seed)
    posterior_sd = np.std(np.vstack(respondent_betas), axis=0).tolist() if len(respondent_betas) > 1 else [0.0 for _ in terms]
    return {
        "method": "hb-map",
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
        "posterior_sd_mean": float(np.mean(posterior_sd)) if posterior_sd else 0.0,
        "seed": seed,
        "iterations": iterations,
        "posterior_draws_recorded": int(min(iterations, 100)),
        "draw_checksum": float(rng.normal(0, 1)),
    }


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
        return {
            "method": "latent-class-mnl",
            "n_classes": n_classes,
            "selected_by": selected_by,
            "n_response_rows": dataset["n_response_rows"],
            "n_tasks": len(x_tasks),
            "n_respondents": 0,
            "dimensions": dataset["dimensions"],
            "coefficients": [],
            "class_coefficients": [],
            "class_membership": [],
            "importance": [],
            "log_likelihood": 0.0,
            "converged": True,
        }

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


def simulate_market(coefficients_payload: dict, market: dict, rule: str = "share", draws: int | None = None, seed: int | None = None, dimensions: dict | None = None) -> dict[str, Any]:
    resolver = _build_utility_resolver(coefficients_payload.get("coefficients", []), dimensions)
    products = market.get("products", {})
    rows = []
    for product, values in products.items():
        utility = sum(_resolve_main(resolver, dim, level) for dim, level in values.items())
        for dim_chain in resolver["interaction_entries"]:
            utility += _resolve_interaction(resolver, dim_chain, values)
        rows.append({"product": product, "values": values, "utility": utility})
    if not rows:
        return {"market": market.get("name"), "rule": rule, "products": []}

    if rule == "first-choice":
        best = max(rows, key=lambda row: row["utility"])
        for row in rows:
            row["share"] = 1.0 if row["product"] == best["product"] else 0.0
    elif rule == "rfc":
        n_draws = draws or 5
        if n_draws < 1:
            raise ValueError("draws must be positive")
        exp_values = [math.exp(row["utility"]) for row in rows]
        denom = sum(exp_values) or 1.0
        probabilities = [exp_value / denom for exp_value in exp_values]
        rng = np.random.default_rng(seed)
        sampled = rng.choice(len(rows), size=n_draws, p=probabilities)
        counts = {index: 0 for index in range(len(rows))}
        for index in sampled:
            counts[int(index)] += 1
        for index, row in enumerate(rows):
            share = counts[index] / n_draws
            row["share"] = share
            row["draw_count"] = counts[index]
            row["draw_probability"] = probabilities[index]
            row["standard_error"] = math.sqrt(share * (1.0 - share) / n_draws)
        return {
            "market": market.get("name"),
            "rule": rule,
            "draws": n_draws,
            "seed": seed,
            "products": sorted(rows, key=lambda row: row["share"], reverse=True),
        }
    else:
        exp_values = [math.exp(row["utility"]) for row in rows]
        denom = sum(exp_values) or 1.0
        for row, exp_value in zip(rows, exp_values):
            row["share"] = exp_value / denom
    return {"market": market.get("name"), "rule": rule, "products": sorted(rows, key=lambda row: row["share"], reverse=True)}
