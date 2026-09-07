from __future__ import annotations

from collections import defaultdict
from typing import Any

from .errors import ValidationFailed


def _evaluate(
    design_payload: dict,
    responses: list[dict],
    *,
    maxdiff: bool,
    assignments: dict | None,
) -> dict[str, Any]:
    item_key = "item_id" if maxdiff else "alternative_id"
    expected = defaultdict(set)
    for row in design_payload.get("rows", []):
        expected[(int(row["version"]), int(row["task_id"]))].add(str(row[item_key]))
    grouped = defaultdict(list)
    blocking, warnings = [], []
    invalid, respondents = set(), set()

    def issue(code, key=None, **context):
        if key is not None:
            invalid.add(key)
            context.update(respondent_id=key[0], version=key[1], task_id=key[2])
        blocking.append({"code": code, **context})

    if not responses:
        issue("NO_RESPONSES", message="No response rows found.")
    if not expected:
        issue("NO_DESIGN_TASKS", message="The design contains no tasks.")
    for row in responses:
        try:
            if (
                not isinstance(row, dict)
                or not isinstance(row.get("respondent_id"), str)
                or not row["respondent_id"].strip()
            ):
                raise ValueError("respondent_id must be a nonempty string")
            for field in ("version", "task_id") + (
                () if maxdiff else ("alternative_id",)
            ):
                if isinstance(row[field], bool) or str(int(row[field])) != str(
                    row[field]
                ):
                    raise ValueError(f"Invalid {field}")
            if row[item_key] is None or not str(row[item_key]).strip():
                raise ValueError("Missing item ID")
            key = (row["respondent_id"], int(row["version"]), int(row["task_id"]))
        except (KeyError, TypeError, ValueError, OverflowError):
            issue("MALFORMED_RESPONSE_ROW", row=row)
            continue
        respondents.add(key[0])
        grouped[key].append(row)
        if str(row[item_key]) not in expected.get(key[1:], set()):
            issue(
                "UNKNOWN_ITEM" if maxdiff else "UNKNOWN_ALTERNATIVE",
                key,
                **{item_key: row[item_key]},
            )
        for flag in ("best", "worst") if maxdiff else ("choice",):
            if type(row.get(flag)) is not bool:
                issue(
                    "INVALID_SELECTION_VALUE", key, field=flag, observed=row.get(flag)
                )
        if not maxdiff and "response_time" not in row and len(warnings) < 20:
            warnings.append(
                {
                    "code": "MISSING_RESPONSE_TIME",
                    "respondent_id": key[0],
                    "version": key[1],
                    "task_id": key[2],
                }
            )

    for key, rows in grouped.items():
        ids = [str(row[item_key]) for row in rows]
        if len(ids) != len(set(ids)):
            issue("DUPLICATE_RESPONSE_ROW", key)
        missing = expected.get(key[1:], set()) - set(ids)
        if missing:
            issue("CHOICE_SET_INCOMPLETE", key, missing=sorted(missing))
        if maxdiff:
            best = [row for row in rows if row.get("best") is True]
            worst = [row for row in rows if row.get("worst") is True]
            distinct = bool(best and worst and best[0][item_key] != worst[0][item_key])
            if len(best) != 1 or len(worst) != 1 or not distinct:
                issue(
                    "MAXDIFF_SELECTION_INVALID",
                    key,
                    best_count=len(best),
                    worst_count=len(worst),
                    distinct=distinct,
                )
        else:
            chosen = sum(row.get("choice") is True for row in rows)
            if chosen != 1:
                issue(
                    "TASK_CHOICE_COUNT_INVALID",
                    key,
                    expected=1,
                    observed=chosen,
                    message="Each task needs one selected alternative, including none; missing is not none.",
                )

    if assignments is None:
        assigned = {(rid, *task) for rid in respondents for task in expected}
    else:
        if not isinstance(assignments, dict):
            raise ValidationFailed(
                "Assignments must map respondent IDs to lists of version/task pairs."
            )
        assigned = set()
        for rid, tasks in assignments.items():
            if (
                not isinstance(rid, str)
                or not rid.strip()
                or not isinstance(tasks, list)
                or not tasks
            ):
                raise ValidationFailed(
                    "Invalid respondent assignments.", {"respondent_id": rid}
                )
            respondents.add(rid)
            for task in tasks:
                if (
                    not isinstance(task, (list, tuple))
                    or len(task) != 2
                    or tuple(task) not in expected
                ):
                    raise ValidationFailed(
                        "Assignment references an unknown design task.",
                        {"respondent_id": rid, "task": task},
                    )
                assigned.add((rid, *task))
        for key in grouped.keys() - assigned:
            issue("TASK_NOT_ASSIGNED", key)
    for key in sorted(assigned - grouped.keys()):
        issue("TASK_MISSING", key, message="Respondent is missing an assigned task.")
    counts = {
        "respondents": len(respondents),
        "tasks_expected": len(assigned),
        "tasks_observed": len(grouped),
        "tasks_complete": len((grouped.keys() & assigned) - invalid),
        "tasks_invalid": len(invalid),
        "rows": len(responses),
    }
    legacy = [
        {**item, "code": "INVALID_CHOICE_COUNT"}
        if item["code"] == "TASK_CHOICE_COUNT_INVALID"
        else item
        for item in blocking
    ]
    return {
        "valid": not blocking,
        "blocking_issues": blocking,
        "issues": legacy,
        "warnings": warnings,
        "counts": counts,
        "assignment_source": "declared"
        if assignments is not None
        else "all design tasks for observed respondents",
        "n_respondents": counts["respondents"],
        "n_response_rows": len(responses),
        "n_respondent_tasks": len(grouped),
        "n_choice_rows": sum(
            row.get(flag) is True
            for row in responses
            if isinstance(row, dict)
            for flag in (("best", "worst") if maxdiff else ("choice",))
        ),
        "invalid_task_keys": [list(key) for key in sorted(invalid)],
    }


def evaluate_choice_quality(
    design_payload: dict, responses: list[dict], assignments: dict | None = None
) -> dict[str, Any]:
    return _evaluate(design_payload, responses, maxdiff=False, assignments=assignments)


def evaluate_maxdiff_quality(
    design_payload: dict, responses: list[dict], assignments: dict | None = None
) -> dict[str, Any]:
    return _evaluate(design_payload, responses, maxdiff=True, assignments=assignments)


def apply_missing_choice_policy(
    responses: list[dict], quality: dict, policy: str | None
) -> tuple[list[dict], dict]:
    if policy not in {None, "fail", "drop-task"}:
        raise ValidationFailed(
            "Unknown missing-choice policy.",
            {"policy": policy},
            "Use fail or drop-task.",
        )
    if quality["valid"]:
        return responses, {
            **quality["counts"],
            "tasks_used": quality["counts"]["tasks_complete"],
            "tasks_excluded": 0,
            "missing_choice_policy": policy or "fail",
            "quality_valid_before_fit": True,
        }
    if policy != "drop-task":
        raise ValidationFailed(
            "Choice data has blocking quality issues; estimation is disabled.",
            {
                "blocking_issues": quality["blocking_issues"],
                "counts": quality["counts"],
            },
            "Correct and re-import results, or pass --missing-choice-policy drop-task for explicit exclusions.",
        )
    unsupported = [
        item
        for item in quality["blocking_issues"]
        if item["code"]
        not in {
            "TASK_CHOICE_COUNT_INVALID",
            "MAXDIFF_SELECTION_INVALID",
            "TASK_MISSING",
        }
    ]
    if unsupported:
        raise ValidationFailed(
            "The drop-task policy cannot override structural data errors.",
            {"blocking_issues": unsupported},
        )
    invalid = {tuple(key) for key in quality["invalid_task_keys"]}
    filtered = [
        row
        for row in responses
        if (row["respondent_id"], int(row["version"]), int(row["task_id"]))
        not in invalid
    ]
    if not filtered:
        raise ValidationFailed(
            "No complete tasks remain after exclusions.", {"counts": quality["counts"]}
        )
    return filtered, {
        **quality["counts"],
        "tasks_used": quality["counts"]["tasks_complete"],
        "tasks_excluded": quality["counts"]["tasks_invalid"],
        "missing_choice_policy": "drop-task",
        "quality_valid_before_fit": False,
        "exclusions": quality["blocking_issues"],
    }
