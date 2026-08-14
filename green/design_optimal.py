from __future__ import annotations

import itertools
import json
import math
import random
from pathlib import Path
from typing import Any

import numpy as np

from .errors import InvalidInput


def _term_basis(profiles: list[dict], dimensions: dict[str, dict], interactions: dict[str, dict]) -> tuple[list[str], list[tuple]]:
    basis: list[tuple] = []
    names: list[str] = []
    levels: dict[str, list[str]] = {}
    for name, dimension in dimensions.items():
        if dimension.get("type") == "continuous" and dimension.get("utility", "linear") == "linear":
            basis.append(("linear", name))
            names.append(name)
            continue
        values = sorted({str(profile[name]) for profile in profiles})
        levels[name] = values
        for value in values[1:]:
            basis.append(("level", name, value))
            names.append(f"{name}={value}")
    for interaction in interactions.values():
        dims = list(interaction.get("dimensions") or [])
        if len(dims) != 2:
            continue
        left_values = levels.get(dims[0]) or sorted({str(profile[dims[0]]) for profile in profiles})
        right_values = levels.get(dims[1]) or sorted({str(profile[dims[1]]) for profile in profiles})
        for left, right in itertools.product(left_values[1:], right_values[1:]):
            basis.append(("interaction", dims[0], left, dims[1], right))
            names.append(f"{dims[0]}:{dims[1]}={left}|{right}")
    return names, basis


def _profile_vector(profile: dict, basis: list[tuple]) -> np.ndarray:
    values = []
    for term in basis:
        if term[0] == "linear":
            values.append(float(profile[term[1]]))
        elif term[0] == "level":
            values.append(float(str(profile[term[1]]) == term[2]))
        else:
            values.append(float(str(profile[term[1]]) == term[2] and str(profile[term[3]]) == term[4]))
    return np.asarray(values, dtype=float)


def _prior_draws(path: Path | None, names: list[str], seed: int) -> tuple[np.ndarray, dict[str, Any]]:
    means = np.zeros(len(names), dtype=float)
    sds = np.zeros(len(names), dtype=float)
    source = "flat-zero"
    if path is not None:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise InvalidInput("Priors file must be readable JSON.", {"path": str(path), "detail": str(exc)}) from exc
        terms = payload.get("terms", payload) if isinstance(payload, dict) else None
        if not isinstance(terms, dict):
            raise InvalidInput("Priors JSON must map coefficient names to numbers or {mean, sd} objects.", {"path": str(path)})
        unknown = sorted(set(terms) - set(names))
        if unknown:
            raise InvalidInput("Priors file contains unknown coefficient names.", {"unknown": unknown, "available": names})
        for index, name in enumerate(names):
            value = terms.get(name, 0.0)
            if isinstance(value, dict):
                means[index] = float(value.get("mean", 0.0))
                sds[index] = float(value.get("sd", 0.0))
            else:
                means[index] = float(value)
        if np.any(sds < 0):
            raise InvalidInput("Prior standard deviations must be non-negative.", {"path": str(path)})
        source = str(path)
    rng = np.random.default_rng(seed)
    count = 32 if np.any(sds > 0) else 1
    draws = rng.normal(means, sds, size=(count, len(names))) if len(names) else np.zeros((1, 0))
    return draws, {"source": source, "draws": count, "terms": {name: {"mean": float(means[i]), "sd": float(sds[i])} for i, name in enumerate(names)}}


def _candidate_sets(profiles: list[dict], alternatives: int, seed: int, limit: int = 2500) -> list[tuple[int, ...]]:
    total = math.comb(len(profiles), alternatives)
    if total <= limit:
        candidates = list(itertools.combinations(range(len(profiles)), alternatives))
    else:
        rng = random.Random(seed)
        found: set[tuple[int, ...]] = set()
        attempts = 0
        while len(found) < limit and attempts < limit * 20:
            found.add(tuple(sorted(rng.sample(range(len(profiles)), alternatives))))
            attempts += 1
        candidates = sorted(found)
    return [candidate for candidate in candidates if any(len({str(profiles[index][key]) for index in candidate}) > 1 for key in profiles[0])]


def _information(x: np.ndarray, beta: np.ndarray) -> np.ndarray:
    utilities = x @ beta
    utilities -= np.max(utilities)
    probabilities = np.exp(utilities)
    probabilities /= probabilities.sum()
    weights = np.diag(probabilities) - np.outer(probabilities, probabilities)
    return x.T @ weights @ x


def build_bayesian_d_optimal_rows(
    *,
    profiles: list[dict],
    dimensions: dict[str, dict],
    interactions: dict[str, dict],
    alternatives: int,
    tasks_per_respondent: int,
    versions: int,
    seed: int,
    priors_path: Path | None,
    option_none: bool,
) -> tuple[list[dict], dict[str, Any]]:
    if alternatives < 2:
        raise InvalidInput("D-optimal CBC requires at least two alternatives.", {"alternatives": alternatives})
    if len(profiles) < alternatives:
        raise InvalidInput("Not enough valid profiles for the requested alternatives.", {"profiles": len(profiles), "alternatives": alternatives})
    names, basis = _term_basis(profiles, dimensions, interactions)
    if not names:
        raise InvalidInput("D-optimal design has no estimable coefficient terms.", {})
    vectors = np.vstack([_profile_vector(profile, basis) for profile in profiles])
    # Center linear columns to improve numerical conditioning without changing within-task contrasts.
    for index, term in enumerate(basis):
        if term[0] == "linear":
            mean = float(vectors[:, index].mean())
            scale = float(vectors[:, index].std()) or 1.0
            vectors[:, index] = (vectors[:, index] - mean) / scale
    draws, prior_diagnostics = _prior_draws(priors_path, names, seed)
    candidates = _candidate_sets(profiles, alternatives, seed)
    if not candidates:
        raise InvalidInput("No varying candidate choice sets remain after constraints.", {})
    candidate_information = [np.stack([_information(vectors[list(candidate)], draw) for draw in draws]) for candidate in candidates]
    ridge = 1e-8
    accumulated = np.repeat((ridge * np.eye(len(names)))[None, :, :], len(draws), axis=0)
    selected: list[int] = []
    available = set(range(len(candidates)))
    total_tasks = tasks_per_respondent * versions
    for _ in range(total_tasks):
        pool = available or set(range(len(candidates)))
        best_index = None
        best_score = -math.inf
        for candidate_index in sorted(pool):
            score = float(np.mean([np.linalg.slogdet(accumulated[d] + candidate_information[candidate_index][d])[1] for d in range(len(draws))]))
            if score > best_score + 1e-12:
                best_score = score
                best_index = candidate_index
        assert best_index is not None
        selected.append(best_index)
        available.discard(best_index)
        accumulated += candidate_information[best_index]
    mean_log_determinant = float(np.mean([np.linalg.slogdet(matrix)[1] for matrix in accumulated]))
    d_error = float(math.exp(-mean_log_determinant / len(names)))
    rows = []
    profile_sequence = 0
    for selection_index, candidate_index in enumerate(selected):
        version = selection_index // tasks_per_respondent + 1
        task_id = selection_index % tasks_per_respondent + 1
        candidate = list(candidates[candidate_index])
        random.Random(seed + selection_index * 104729).shuffle(candidate)
        for alternative_id, profile_index in enumerate(candidate, start=1):
            rows.append({"design_id": "main", "version": version, "task_id": task_id, "alternative_id": alternative_id, "profile_id": f"p{profile_sequence + 1:04d}", "is_none": False, **profiles[profile_index]})
            profile_sequence += 1
        if option_none:
            rows.append({"design_id": "main", "version": version, "task_id": task_id, "alternative_id": alternatives + 1, "profile_id": f"none_v{version}_t{task_id}", "is_none": True, **{name: None for name in dimensions}})
    diagnostics = {
        "criterion": "mean-log-determinant",
        "mean_log_determinant": mean_log_determinant,
        "d_error": d_error,
        "parameters": len(names),
        "parameter_names": names,
        "candidate_profiles": len(profiles),
        "candidate_sets_evaluated": len(candidates),
        "selected_sets": len(selected),
        "prior": prior_diagnostics,
    }
    return rows, {"actual_tasks_per_respondent": tasks_per_respondent, "profiles_available": len(profiles), "optimality": diagnostics}
