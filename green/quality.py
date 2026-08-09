from __future__ import annotations

from typing import Any


def evaluate_choice_quality(design_payload: dict, responses: list[dict]) -> dict[str, Any]:
    """Return the blocking quality contract shared by next and estimators."""
    expected_design_keys = {
        (int(row["version"]), int(row["task_id"]), int(row["alternative_id"]))
        for row in design_payload.get("rows", [])
    }
    expected_tasks = {(version, task) for version, task, _ in expected_design_keys}
    respondents = sorted({str(row.get("respondent_id")) for row in responses if isinstance(row, dict) and row.get("respondent_id")})
    blocking: list[dict] = []
    warnings: list[dict] = []
    grouped: dict[tuple[str, int, int], list[dict]] = {}
    seen_rows: set[tuple[str, int, int, int]] = set()

    if not responses:
        blocking.append({"code": "NO_RESPONSES", "message": "No response rows found."})

    for row in responses:
        try:
            respondent_id = str(row["respondent_id"])
            version = int(row["version"])
            task_id = int(row["task_id"])
            alternative_id = int(row["alternative_id"])
        except (KeyError, TypeError, ValueError):
            blocking.append({"code": "MALFORMED_RESPONSE_ROW", "message": "Response row is missing a valid respondent_id, version, task_id, or alternative_id.", "row": row})
            continue
        design_key = (version, task_id, alternative_id)
        if expected_design_keys and design_key not in expected_design_keys:
            blocking.append({"code": "UNKNOWN_ALTERNATIVE", "message": "Response references an alternative outside the design.", "respondent_id": respondent_id, "version": version, "task_id": task_id, "alternative_id": alternative_id})
        response_key = (respondent_id, version, task_id, alternative_id)
        if response_key in seen_rows:
            blocking.append({"code": "DUPLICATE_RESPONSE_ROW", "message": "Duplicate respondent/task/alternative response row.", "respondent_id": respondent_id, "version": version, "task_id": task_id, "alternative_id": alternative_id})
        seen_rows.add(response_key)
        grouped.setdefault((respondent_id, version, task_id), []).append(row)
        if "response_time" not in row:
            warnings.append({"code": "MISSING_RESPONSE_TIME", "respondent_id": respondent_id, "version": version, "task_id": task_id, "alternative_id": alternative_id})

    invalid_task_keys: set[tuple[str, int, int]] = set()
    for (respondent_id, version, task_id), rows in sorted(grouped.items()):
        chosen_count = sum(1 for row in rows if row.get("choice") is True)
        if chosen_count != 1:
            invalid_task_keys.add((respondent_id, version, task_id))
            blocking.append({
                "code": "TASK_CHOICE_COUNT_INVALID",
                "message": "Each respondent task must have exactly one selected alternative; a none choice is one selected none row, while a null answer is zero.",
                "respondent_id": respondent_id,
                "version": version,
                "task_id": task_id,
                "expected": 1,
                "observed": chosen_count,
            })

    for respondent_id in respondents:
        observed = {(version, task_id) for rid, version, task_id in grouped if rid == respondent_id}
        for version, task_id in sorted(expected_tasks - observed):
            invalid_task_keys.add((respondent_id, version, task_id))
            blocking.append({"code": "TASK_MISSING", "message": "Respondent is missing a design task.", "respondent_id": respondent_id, "version": version, "task_id": task_id})

    tasks_expected = len(respondents) * len(expected_tasks)
    tasks_observed = len(grouped)
    tasks_invalid = len(invalid_task_keys)
    legacy_issues = [
        ({**issue, "code": "INVALID_CHOICE_COUNT"} if issue["code"] == "TASK_CHOICE_COUNT_INVALID" else issue)
        for issue in blocking
    ]
    counts = {
        "respondents": len(respondents),
        "tasks_expected": tasks_expected,
        "tasks_observed": tasks_observed,
        "tasks_complete": max(0, tasks_expected - tasks_invalid),
        "tasks_invalid": tasks_invalid,
        "rows": len(responses),
    }
    return {
        "valid": not blocking,
        "blocking_issues": blocking,
        "issues": legacy_issues,
        "warnings": warnings[:20],
        "counts": counts,
        "n_respondents": counts["respondents"],
        "n_response_rows": counts["rows"],
        "n_respondent_tasks": counts["tasks_observed"],
        "n_choice_rows": sum(1 for row in responses if row.get("choice") is True),
        "invalid_task_keys": [list(key) for key in sorted(invalid_task_keys)],
    }


def apply_missing_choice_policy(responses: list[dict], quality: dict, policy: str | None) -> tuple[list[dict], dict]:
    if quality["valid"]:
        coverage = {**quality["counts"], "tasks_used": quality["counts"]["tasks_complete"], "tasks_excluded": 0, "missing_choice_policy": "fail", "quality_valid_before_fit": True}
        return responses, coverage
    if policy != "drop-task":
        from .errors import ValidationFailed

        raise ValidationFailed(
            "Choice data has blocking quality issues; estimation is disabled.",
            {"blocking_issues": quality["blocking_issues"], "counts": quality["counts"]},
            "Correct and re-import the results, or explicitly pass `--missing-choice-policy drop-task` to record task exclusion.",
        )
    unsupported = [issue for issue in quality["blocking_issues"] if issue["code"] not in {"TASK_CHOICE_COUNT_INVALID", "TASK_MISSING"}]
    if unsupported:
        from .errors import ValidationFailed

        raise ValidationFailed(
            "The drop-task policy cannot override structural data errors.",
            {"blocking_issues": unsupported},
            "Correct duplicate, malformed, or unknown-alternative rows and re-import the data.",
        )
    invalid = {tuple(key) for key in quality.get("invalid_task_keys", [])}
    filtered = [row for row in responses if (str(row.get("respondent_id")), int(row.get("version", -1)), int(row.get("task_id", -1))) not in invalid]
    coverage = {**quality["counts"], "tasks_used": quality["counts"]["tasks_complete"], "tasks_excluded": quality["counts"]["tasks_invalid"], "missing_choice_policy": "drop-task", "quality_valid_before_fit": False, "exclusions": quality["blocking_issues"]}
    return filtered, coverage
