from __future__ import annotations

from collections import defaultdict
from typing import Any

import numpy as np


RESERVED = {"design_id", "version", "task_id", "alternative_id", "profile_id", "is_none"}


def _term_specs(rows: list[dict], interactions: dict | None) -> list[dict]:
    dimensions = [key for key in rows[0] if key not in RESERVED] if rows else []
    specs = [{"term": dim, "dimensions": [dim], "interaction": False} for dim in dimensions]
    for item in (interactions or {}).values():
        dims = item.get("dimensions", [])
        if len(dims) == 2:
            specs.append({"term": ":".join(dims), "dimensions": dims, "interaction": True})
    return specs


def _value(row: dict, dimensions: list[str]) -> str:
    return "|".join(str(row.get(dim)) for dim in dimensions)


def _matrix(tasks: list[list[dict]], specs: list[dict], include_none: bool) -> tuple[np.ndarray, list[str]]:
    columns = []
    for spec in specs:
        if spec.get("interaction"):
            component_levels = [sorted({str(row.get(dim)) for task in tasks for row in task if not row.get("is_none")}) for dim in spec["dimensions"]]
            import itertools
            levels = ["|".join(values) for values in itertools.product(*(items[1:] for items in component_levels))]
        else:
            levels = sorted({_value(row, spec["dimensions"]) for task in tasks for row in task if not row.get("is_none")})[1:]
        columns.extend((spec, level) for level in levels)
    names = [f"{spec['term']}={level}" for spec, level in columns]
    if include_none and any(row.get("is_none") for task in tasks for row in task):
        names.append("__none__")
    blocks = []
    for task in tasks:
        task_rows = task if include_none else [row for row in task if not row.get("is_none")]
        if len(task_rows) < 2:
            continue
        x = np.zeros((len(task_rows), len(names)), dtype=float)
        for row_index, row in enumerate(task_rows):
            for col_index, (spec, level) in enumerate(columns):
                if not row.get("is_none") and _value(row, spec["dimensions"]) == level:
                    x[row_index, col_index] = 1.0
            if include_none and names and names[-1] == "__none__":
                x[row_index, -1] = 1.0 if row.get("is_none") else 0.0
        blocks.append(x - x.mean(axis=0, keepdims=True))
    return (np.vstack(blocks) if blocks else np.zeros((0, len(names))), names)


def _rank_details(matrix: np.ndarray, names: list[str]) -> dict[str, Any]:
    rank = int(np.linalg.matrix_rank(matrix)) if matrix.size else 0
    independent: list[int] = []
    current_rank = 0
    for index in range(matrix.shape[1]):
        candidate = matrix[:, [*independent, index]]
        candidate_rank = int(np.linalg.matrix_rank(candidate)) if candidate.size else 0
        if candidate_rank > current_rank:
            independent.append(index)
            current_rank = candidate_rank
    aliased = [name for index, name in enumerate(names) if index not in independent]
    return {"columns": len(names), "rank": rank, "full_rank": rank == len(names), "column_names": names, "aliased_terms": aliased}


def design_identifiability(design_payload: dict, interactions: dict | None = None, realized_task_keys: set[tuple[int, int]] | None = None) -> dict[str, Any]:
    grouped: dict[tuple[int, int], list[dict]] = defaultdict(list)
    for row in design_payload.get("rows", []):
        key = (int(row["version"]), int(row["task_id"]))
        if realized_task_keys is None or key in realized_task_keys:
            grouped[key].append(row)
    tasks = [sorted(rows, key=lambda row: int(row["alternative_id"])) for _, rows in sorted(grouped.items())]
    real_rows = [row for task in tasks for row in task if not row.get("is_none")]
    specs = _term_specs(real_rows, interactions)
    term_diagnostics = []
    blocking = []
    for spec in specs:
        varying = 0
        contrasts: set[tuple[str, str]] = set()
        for task in tasks:
            values = sorted({_value(row, spec["dimensions"]) for row in task if not row.get("is_none")})
            if len(values) > 1:
                varying += 1
            contrasts.update((left, right) for index, left in enumerate(values) for right in values[index + 1 :])
        item = {
            "term": spec["term"],
            "tasks_with_variation": varying,
            "tasks_total": len(tasks),
            "share_with_variation": varying / len(tasks) if tasks else 0.0,
            "distinct_within_task_contrasts": len(contrasts),
            "constant_within_every_task": varying == 0,
        }
        term_diagnostics.append(item)
        if varying == 0:
            blocking.append({"code": "NO_WITHIN_TASK_VARIATION", **item})
    matrix, names = _matrix(tasks, specs, include_none=False)
    without_none = _rank_details(matrix, names)
    with_none_matrix, with_none_names = _matrix(tasks, specs, include_none=True)
    with_none = _rank_details(with_none_matrix, with_none_names)
    if not without_none["full_rank"]:
        blocking.append({"code": "DESIGN_MATRIX_RANK_DEFICIENT", **without_none})
    return {
        "identifiable": not blocking,
        "blocking_issues": blocking,
        "terms": term_diagnostics,
        "design_matrix": without_none,
        "none_option_comparison": {"without_none": without_none, "with_none": with_none, "changes_rank": with_none["rank"] != without_none["rank"]},
    }
