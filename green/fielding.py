"""Native Expected Parrot artifact construction and Results normalization."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .codegen.edsl import DEFAULT_STUDY_DESCRIPTION, build_design_payload_for_codegen


class FieldingError(RuntimeError):
    """A native EDSL package could not be built or read."""


def _display_value(dimension: str, value: Any, metadata: dict[str, dict]) -> str:
    meta = metadata.get(dimension) or {}
    labels = meta.get("level_labels") or {}
    if value in labels:
        return str(labels[value])
    if str(value) in labels:
        return str(labels[str(value)])
    if meta.get("type") == "continuous":
        try:
            number = float(value)
        except (TypeError, ValueError):
            return str(value)
        unit = str(meta.get("unit") or "").strip()
        if unit.upper() == "USD":
            return f"${number:.2f}"
        return f"{number:g} {unit}".strip()
    return str(value)


def _option_label(alternative: dict, dimensions: list[str], metadata: dict[str, dict]) -> str:
    if alternative.get("is_none"):
        return "None of these"
    parts = []
    for dimension in dimensions:
        value = alternative.get(dimension)
        if value is None:
            continue
        label = (metadata.get(dimension) or {}).get("label") or dimension.replace("_", " ")
        parts.append(f"{label}: {_display_value(dimension, value, metadata)}")
    return "; ".join(parts) or f"Alternative {alternative['alternative_id']}"


def build_edsl_artifacts(
    *,
    design_payload: dict,
    dimension_meta: dict[str, dict],
    study_description: str | None,
    agents: list[dict] | None,
    directory: Path,
    design_name: str,
) -> dict[str, Any]:
    """Build git-backed Survey, AgentList, and Jobs packages."""
    try:
        from edsl import Agent, AgentList, Jobs, QuestionMultipleChoice, Survey
    except ImportError as error:
        raise FieldingError("EDSL is required; install Green with the `fielding` extra.") from error

    description = (study_description or DEFAULT_STUDY_DESCRIPTION).strip()
    questions = []
    question_map: dict[str, dict] = {}
    is_maxdiff = bool(design_payload.get("rows") and "item_id" in design_payload["rows"][0])
    if is_maxdiff:
        grouped: dict[tuple[int, int], list[dict]] = {}
        for row in design_payload["rows"]:
            grouped.setdefault((int(row["version"]), int(row["task_id"])), []).append(row)
        for (version, task_id), task_items in sorted(grouped.items()):
            task_items.sort(key=lambda row: int(row["item_position"]))
            options = [row["item_label"] for row in task_items]
            best_question = f"best_v{version}_t{task_id}"
            worst_question = f"worst_v{version}_t{task_id}"
            common_text = f"You are participating in a MaxDiff study about {description}."
            questions.append(
                QuestionMultipleChoice(
                    question_name=best_question,
                    question_text=f"{common_text}\n\nWhich item is best?",
                    question_options=options,
                )
            )
            questions.append(
                QuestionMultipleChoice(
                    question_name=worst_question,
                    question_text=(
                        f"{common_text}\n\n"
                        f"You selected {{{{ {best_question}.answer }}}} as best. "
                        "Which different item is worst? Do not select the item you chose as best."
                    ),
                    question_options=options,
                )
            )
            question_map[f"maxdiff_v{version}_t{task_id}"] = {
                "kind": "maxdiff",
                "version": version,
                "task_id": task_id,
                "best_question": best_question,
                "worst_question": worst_question,
                "options": [{"label": row["item_label"], "item_id": row["item_id"]} for row in task_items],
            }
    else:
        payload = build_design_payload_for_codegen(design_payload, dimension_meta=dimension_meta)
        for task in payload["tasks"]:
            question_name = f"choice_v{task['version']}_t{task['task_id']}"
            options = [
                _option_label(alternative, payload["dimensions"], dimension_meta)
                for alternative in task["alternatives"]
            ]
            questions.append(
                QuestionMultipleChoice(
                    question_name=question_name,
                    question_text=(
                        f"You are participating in a conjoint study about {description}.\n\n"
                        "Consider all attributes shown, including price where present, and select "
                        "the alternative you would be most likely to choose in a real decision."
                    ),
                    question_options=options,
                )
            )
            question_map[question_name] = {
                "kind": "cbc",
                "version": task["version"],
                "task_id": task["task_id"],
                "options": [
                    {
                        "label": label,
                        "alternative_id": int(alternative["alternative_id"]),
                        "profile_id": alternative.get("profile_id"),
                    }
                    for label, alternative in zip(options, task["alternatives"])
                ],
            }

    survey = Survey(questions)
    edsl_agents = None
    if agents:
        edsl_agents = AgentList(
            [
                Agent(
                    name=str(agent["id"]),
                    traits={
                        **dict(agent.get("traits") or {}),
                        "persona": agent.get("persona"),
                        "green_respondent_id": str(agent["id"]),
                    },
                )
                for agent in agents
            ]
        )
    jobs = Jobs(survey=survey, agents=edsl_agents) if edsl_agents is not None else Jobs(survey=survey)

    directory.mkdir(parents=True, exist_ok=True)
    objects = {"survey": survey, "jobs": jobs}
    if edsl_agents is not None:
        objects["agent_list"] = edsl_agents
    paths: dict[str, Path] = {}
    commits: dict[str, str | None] = {}
    for kind, value in objects.items():
        path = directory / f"{kind}.ep"
        info = value.git.save(path, message=f"Build Green fielding artifact {design_name}")
        paths[kind] = path
        commits[kind] = info.get("commit")

    schema = {
        "questions": {
            question.question_name: {"optional": False}
            for question in questions
        }
    }
    schema_path = directory / "humanize-schema.json"
    schema_path.write_text(json.dumps(schema, indent=2) + "\n", encoding="utf-8")
    mapping_path = directory / "question-map.json"
    mapping_path.write_text(json.dumps(question_map, indent=2) + "\n", encoding="utf-8")
    return {
        "paths": {kind: str(path) for kind, path in paths.items()},
        "commits": commits,
        "schema_path": str(schema_path),
        "mapping_path": str(mapping_path),
        "question_map": question_map,
    }


def load_results(path: Path):
    try:
        from edsl import Results
        from edsl.results import Results as ResultsClass
    except ImportError as error:
        raise FieldingError("EDSL is required to import a Results `.ep` package.") from error
    try:
        if path.suffix == ".ep" or path.is_dir():
            return Results.git.load(path)
        return Results.load(str(path))
    except Exception:
        try:
            return ResultsClass.from_dict(json.loads(path.read_text(encoding="utf-8")))
        except Exception as error:
            raise FieldingError(f"Cannot load EDSL Results from {path}: {error}") from error


def normalize_results(path: Path, question_map: dict[str, dict]) -> dict[str, Any]:
    """Convert a native Results package into Green's long choice-row contract."""
    results = load_results(path)
    responses = []
    agents: dict[str, dict] = {}
    for index, result in enumerate(results, start=1):
        item = result.to_dict(add_edsl_version=False)
        agent = item.get("agent") or {}
        traits = dict(agent.get("traits") or {})
        respondent_id = str(
            traits.get("green_respondent_id")
            or agent.get("name")
            or agent.get("agent_name")
            or f"respondent_{index:04d}"
        )
        agents[respondent_id] = {
            "id": respondent_id,
            "persona": traits.get("persona"),
            "traits": {key: value for key, value in traits.items() if key != "green_respondent_id"},
        }
        answers = item.get("answer") or {}
        for question_name, mapping in question_map.items():
            if mapping.get("kind") == "maxdiff":
                best_answer = answers.get(mapping["best_question"])
                worst_answer = answers.get(mapping["worst_question"])
                for option in mapping["options"]:
                    responses.append(
                        {
                            "respondent_id": respondent_id,
                            "version": mapping["version"],
                            "task_id": mapping["task_id"],
                            "item_id": option["item_id"],
                            "best": best_answer == option["label"],
                            "worst": worst_answer == option["label"],
                            "best_answer_text": best_answer,
                            "worst_answer_text": worst_answer,
                        }
                    )
                continue
            raw_answer = answers.get(question_name)
            selected_id = None
            for option_index, option in enumerate(mapping["options"]):
                if raw_answer == option["label"] or raw_answer == option_index:
                    selected_id = option["alternative_id"]
                    break
            for option in mapping["options"]:
                responses.append(
                    {
                        "respondent_id": respondent_id,
                        "version": mapping["version"],
                        "task_id": mapping["task_id"],
                        "alternative_id": option["alternative_id"],
                        "choice": selected_id == option["alternative_id"],
                        "profile_id": option.get("profile_id"),
                        "answer_text": raw_answer,
                    }
                )
    return {"responses": responses, "agents": list(agents.values())}
