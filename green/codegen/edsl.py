from __future__ import annotations

import json
import inspect
import textwrap
from pathlib import Path
from typing import Any

from .presentation import conjoint_presentation


def _py(value: Any) -> str:
    return repr(value)


def _group_tasks(design_payload: dict) -> list[dict]:
    grouped: dict[tuple[int, int], list[dict]] = {}
    for row in design_payload.get("rows", []):
        key = (int(row["version"]), int(row["task_id"]))
        grouped.setdefault(key, []).append(row)
    tasks = []
    for (version, task_id), alternatives in sorted(grouped.items()):
        alternatives = sorted(alternatives, key=lambda item: int(item["alternative_id"]))
        tasks.append({"version": version, "task_id": task_id, "alternatives": alternatives})
    return tasks


def _dimensions_from_tasks(tasks: list[dict]) -> list[str]:
    reserved = {"design_id", "version", "task_id", "alternative_id", "profile_id", "is_none"}
    dims: list[str] = []
    for task in tasks:
        for alt in task["alternatives"]:
            for key in alt:
                if key not in reserved and key not in dims:
                    dims.append(key)
    return dims


def build_design_payload_for_codegen(design_payload: dict, dimension_meta: dict | None = None) -> dict:
    tasks = _group_tasks(design_payload)
    dimensions = _dimensions_from_tasks(tasks)
    payload = {
        "schema": design_payload.get("schema", "cbc-design-v1-json-milestone"),
        "dimensions": dimensions,
        "tasks": tasks,
    }
    if dimension_meta:
        payload["dimension_meta"] = {
            dim: {
                "label": (dimension_meta.get(dim) or {}).get("label"),
                "level_labels": (dimension_meta.get(dim) or {}).get("level_labels") or {},
                "unit": (dimension_meta.get(dim) or {}).get("unit"),
                "type": (dimension_meta.get(dim) or {}).get("type"),
            }
            for dim in dimensions
        }
    return payload


DEFAULT_STUDY_DESCRIPTION = "a product, service, or policy decision"


def generate_edsl_script(
    *,
    project_root: Path,
    generation_id: str,
    design_name: str,
    design_hash: str,
    design_payload_hash: str,
    design_payload: dict,
    output_path: Path,
    model_name: str,
    agents: list[dict] | None = None,
    study_description: str | None = None,
    dimension_meta: dict | None = None,
) -> str:
    payload = build_design_payload_for_codegen(design_payload, dimension_meta=dimension_meta)
    study_description_text = (study_description or DEFAULT_STUDY_DESCRIPTION).strip()
    default_agents = agents or [
        {
            "id": "budget_conscious",
            "traits": {
                "persona": "A price-sensitive decision maker who weighs cost heavily against features.",
                "segment": "budget",
            },
        },
        {
            "id": "feature_seeker",
            "traits": {
                "persona": "A decision maker who prioritizes depth of features and capability over price.",
                "segment": "performance",
            },
        },
        {
            "id": "pragmatic_middle",
            "traits": {
                "persona": "A decision maker balancing price, quality, and convenience pragmatically.",
                "segment": "balanced",
            },
        },
    ]
    return f'''"""Generated EDSL fielding job for green design '{design_name}'.

This script asks one choice question per conjoint task and writes normalized
responses to:
  {output_path}

After a successful run:
  green data import-edsl {output_path} --design {design_name} --name field_run_1

The script is intentionally standalone and editable. Do not edit DESIGN_PAYLOAD
unless you intend to invalidate green's design hash verification.
"""

from __future__ import annotations

import argparse
import json
import textwrap
from datetime import datetime, timezone
from pathlib import Path


GREEN_GENERATION_ID = {_py(generation_id)}
PROJECT_ROOT = Path({_py(str(project_root))})
DESIGN_NAME = {_py(design_name)}
DESIGN_HASH = {_py(design_hash)}
DESIGN_PAYLOAD_HASH = {_py(design_payload_hash)}
MODEL_NAME = {_py(model_name)}
DEFAULT_OUTPUT_PATH = Path({_py(str(output_path))})
DEFAULT_JOB_PATH = Path("jobs.json")
DEFAULT_EDSL_RESULTS_PATH = Path("results") / "edsl_results.json"
DEFAULT_HUMANIZE_OUTPUT_PATH = Path("results") / "human_survey.json"
DESIGN_PAYLOAD = {_py(payload)}


DEFAULT_AGENTS = {_py(default_agents)}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _format_value(dim: str, value):
    meta = (DESIGN_PAYLOAD.get("dimension_meta") or {{}}).get(dim) or {{}}
    labels = meta.get("level_labels") or {{}}
    if value in labels:
        return labels[value]
    key = str(value)
    if key in labels:
        return labels[key]
    if meta.get("type") == "continuous":
        unit = (meta.get("unit") or "").strip()
        try:
            fvalue = float(value)
        except (TypeError, ValueError):
            return str(value)
        if unit.upper() == "USD":
            return f"${{fvalue:.2f}}"
        if unit:
            return f"{{fvalue:g}} {{unit}}"
        return f"{{fvalue:g}}"
    return str(value)


def _format_dim(dim: str) -> str:
    meta = (DESIGN_PAYLOAD.get("dimension_meta") or {{}}).get(dim) or {{}}
    return meta.get("label") or dim.replace("_", " ")


def option_label(alternative: dict) -> str:
    if alternative.get("is_none"):
        return "None of these"
    parts = []
    for dim in DESIGN_PAYLOAD["dimensions"]:
        value = alternative.get(dim)
        if value is not None:
            parts.append(f"{{_format_dim(dim)}}: {{_format_value(dim, value)}}")
    return "; ".join(parts) or f"Alternative {{alternative['alternative_id']}}"


{inspect.getsource(conjoint_presentation)}

def task_presentation(task: dict):
    return conjoint_presentation(task["alternatives"], DESIGN_PAYLOAD["dimensions"], DESIGN_PAYLOAD.get("dimension_meta") or {{}})


def build_option_maps(task: dict) -> tuple[list[str], dict[str, int]]:
    labels, _ = task_presentation(task)
    label_to_alt = {{label: int(alt["alternative_id"]) for label, alt in zip(labels, task["alternatives"])}}
    return labels, label_to_alt


def build_agents():
    from edsl import Agent, AgentList

    return AgentList([
        Agent(name=agent["id"], traits=agent.get("traits", {{}}))
        for agent in DEFAULT_AGENTS
    ])


def build_survey():
    from edsl import QuestionMultipleChoice, Survey

    questions = []
    for task in DESIGN_PAYLOAD["tasks"]:
        labels, _ = build_option_maps(task)
        question_name = f"choice_v{{task['version']}}_t{{task['task_id']}}"
        question_text = textwrap.dedent(f"""
        You are participating in a conjoint study about {study_description_text}.

        Consider all attributes shown — including price where present — and select
        the one alternative you would be most likely to choose in a real decision.

        Version: {{task['version']}}
        Task: {{task['task_id']}}
        """).strip()
        questions.append(
            QuestionMultipleChoice(
                question_name=question_name,
                question_text=question_text + "\\n\\n" + task_presentation(task)[1] + "\\n\\nWhich option would you choose?",
                question_options=labels,
            )
        )
    return Survey(questions=questions)


def human_task_text(task: dict) -> str:
    return textwrap.dedent(f"""
    You are participating in a conjoint study about {study_description_text}.

    Consider all attributes shown — including price where present — and select
    the one alternative you would be most likely to choose in a real decision.

    Version: {{task['version']}}
    Task: {{task['task_id']}}
    """).strip() + "\\n\\n" + task_presentation(task)[1] + "\\n\\nWhich option would you choose?"


def build_human_scenarios():
    from edsl import Scenario, ScenarioList

    scenarios = []
    for task in DESIGN_PAYLOAD["tasks"]:
        labels, label_to_alt = build_option_maps(task)
        scenarios.append(
            Scenario({{
                "version": task["version"],
                "task_id": task["task_id"],
                "question_text": human_task_text(task),
                "question_options": labels,
                "label_to_alternative_id": label_to_alt,
            }})
        )
    return ScenarioList(scenarios)


def build_human_survey():
    from edsl import QuestionMultipleChoice, Survey

    return Survey(questions=[
        QuestionMultipleChoice(
            question_name="choice",
            question_text="{{{{ scenario.question_text }}}}",
            question_options="{{{{ scenario.question_options }}}}",
        )
    ])


def normalize_answer(raw_answer, labels: list[str], label_to_alt: dict[str, int]) -> int | None:
    if isinstance(raw_answer, int):
        if 0 <= raw_answer < len(labels):
            return label_to_alt[labels[raw_answer]]
        if raw_answer in label_to_alt.values():
            return raw_answer
    if isinstance(raw_answer, str):
        if raw_answer in label_to_alt:
            return label_to_alt[raw_answer]
        for label, alt_id in label_to_alt.items():
            if raw_answer.strip() == label.strip():
                return alt_id
    return None


def rows_from_raw(raw: list[dict]) -> list[dict]:
    rows = []
    for item in raw:
        respondent_id = item.get("agent_name") or item.get("agent.agent_name") or item.get("agent_id") or "respondent"
        for task in DESIGN_PAYLOAD["tasks"]:
            qname = f"choice_v{{task['version']}}_t{{task['task_id']}}"
            raw_answer = item.get(qname)
            labels, label_to_alt = build_option_maps(task)
            chosen_alt = normalize_answer(raw_answer, labels, label_to_alt)
            for alt in task["alternatives"]:
                rows.append({{
                    "respondent_id": respondent_id,
                    "version": task["version"],
                    "task_id": task["task_id"],
                    "alternative_id": int(alt["alternative_id"]),
                    "choice": chosen_alt == int(alt["alternative_id"]),
                    "profile_id": alt.get("profile_id"),
                    "answer_text": raw_answer,
                }})
    return rows


def dry_run_rows() -> list[dict]:
    rows = []
    for agent in DEFAULT_AGENTS:
        for task in DESIGN_PAYLOAD["tasks"]:
            chosen_alt = int(task["alternatives"][0]["alternative_id"])
            for alt in task["alternatives"]:
                rows.append({{
                    "respondent_id": agent["id"],
                    "version": task["version"],
                    "task_id": task["task_id"],
                    "alternative_id": int(alt["alternative_id"]),
                    "choice": chosen_alt == int(alt["alternative_id"]),
                    "profile_id": alt.get("profile_id"),
                    "answer_text": option_label(task["alternatives"][0]),
                }})
    return rows


def write_results(output_path: Path, rows: list[dict], *, dry_run: bool, model_name: str) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    envelope = {{
        "green_version": "0.1.0",
        "green_generation_id": GREEN_GENERATION_ID,
        "design_name": DESIGN_NAME,
        "design_hash": DESIGN_HASH,
        "design_payload_hash": DESIGN_PAYLOAD_HASH,
        "model": model_name,
        "agents": DEFAULT_AGENTS,
        "dry_run": dry_run,
        "generated_at": now_iso(),
        "responses": rows,
    }}
    output_path.write_text(json.dumps(envelope, indent=2) + "\\n", encoding="utf-8")
    print(f"Wrote {{len(rows)}} response rows to {{output_path}}")
    print(f"Next: green data import-edsl {{output_path}} --design {{DESIGN_NAME}} --name field_run_1")


def selected_result_rows(results) -> list[dict]:
    select_cols = ["agent.agent_name"] + [
        f"answer.choice_v{{task['version']}}_t{{task['task_id']}}"
        for task in DESIGN_PAYLOAD["tasks"]
    ]
    return results.select(*select_cols).to_dicts(remove_prefix=True)


def build_job(path: Path, model_name: str) -> None:
    try:
        from edsl import Model
    except ImportError as exc:
        raise SystemExit("EDSL is not installed; install it before building the job artifact.") from exc
    jobs = build_survey().by(build_agents()).by(Model(model_name))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(jobs.to_dict(), indent=2) + "\\n", encoding="utf-8")
    print(f"Wrote inspectable EDSL Jobs JSON to {{path}}")
    print(f"Next: ep run --jobs {{path}} --output {{DEFAULT_EDSL_RESULTS_PATH}}")


def normalize_results(path: Path, output_path: Path, model_name: str) -> None:
    try:
        from edsl import Results
    except ImportError as exc:
        raise SystemExit("EDSL is not installed; install it before normalizing Results.") from exc
    parsed = json.loads(path.read_text(encoding="utf-8"))
    results = Results.from_dict(parsed)
    write_results(output_path, rows_from_raw(selected_result_rows(results)), dry_run=False, model_name=model_name)


def humanize_details_to_dict(details) -> dict:
    if isinstance(details, dict):
        return details
    if hasattr(details, "data") and isinstance(details.data, dict):
        return dict(details.data)
    if hasattr(details, "to_dict"):
        raw = details.to_dict()
        if isinstance(raw, dict):
            return raw
    return {{"value": repr(details)}}


def write_humanize_details(output_path: Path, details: dict, *, scenario_list_method: str, dry_run: bool) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    envelope = {{
        "green_version": "0.1.0",
        "green_generation_id": GREEN_GENERATION_ID,
        "design_name": DESIGN_NAME,
        "design_hash": DESIGN_HASH,
        "design_payload_hash": DESIGN_PAYLOAD_HASH,
        "dry_run": dry_run,
        "generated_at": now_iso(),
        "scenario_list_method": scenario_list_method,
        "n_scenarios": len(DESIGN_PAYLOAD["tasks"]),
        "human_survey": details,
    }}
    output_path.write_text(json.dumps(envelope, indent=2) + "\\n", encoding="utf-8")
    respondent_url = details.get("respondent_url") or details.get("url")
    print(f"Wrote human survey details to {{output_path}}")
    if respondent_url:
        print(f"Respondent URL: {{respondent_url}}")


def humanize_survey(args) -> None:
    if args.humanize_dry_run:
        details = {{
            "name": args.human_survey_name,
            "uuid": "dry-run",
            "admin_url": "https://example.invalid/human-surveys/dry-run",
            "respondent_url": "https://example.invalid/respond/human-surveys/dry-run",
            "survey_uuid": "dry-run-survey",
            "scenario_list_uuid": "dry-run-scenarios",
            "n_responses": 0,
        }}
        write_humanize_details(args.humanize_output, details, scenario_list_method=args.human_scenario_method, dry_run=True)
        return

    try:
        build_human_survey()
    except ImportError as exc:
        raise SystemExit("EDSL is not installed. Install `edsl` or run this script with --humanize-dry-run.") from exc

    survey = build_human_survey()
    scenarios = build_human_scenarios()
    details = survey.by(scenarios).humanize(
        human_survey_name=args.human_survey_name,
        scenario_list_method=args.human_scenario_method,
        survey_description=args.human_survey_description,
        survey_alias=args.human_survey_alias,
        survey_visibility=args.human_survey_visibility,
        scenario_list_description=args.human_scenario_description,
        scenario_list_alias=args.human_scenario_alias,
        scenario_list_visibility=args.human_scenario_visibility,
    )
    write_humanize_details(args.humanize_output, humanize_details_to_dict(details), scenario_list_method=args.human_scenario_method, dry_run=False)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a generated green EDSL conjoint survey.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    parser.add_argument("--model", default=MODEL_NAME)
    parser.add_argument("--build-job", type=Path, nargs="?", const=DEFAULT_JOB_PATH, help="Build inspectable EDSL Jobs JSON without running it.")
    parser.add_argument("--normalize-results", type=Path, help="Normalize a native EDSL Results JSON file for green import.")
    parser.add_argument("--dry-run", action="store_true", help="Write deterministic local responses without importing EDSL.")
    parser.add_argument("--humanize", action="store_true", help="Create a Coop human survey URL instead of running model agents.")
    parser.add_argument("--humanize-dry-run", action="store_true", help="Write deterministic human survey metadata without contacting Coop.")
    parser.add_argument("--humanize-output", type=Path, default=DEFAULT_HUMANIZE_OUTPUT_PATH)
    parser.add_argument("--human-survey-name", default=f"green {{DESIGN_NAME}}")
    parser.add_argument("--human-survey-description", default=None)
    parser.add_argument("--human-survey-alias", default=None)
    parser.add_argument("--human-survey-visibility", default="private", choices=["private", "public", "unlisted"])
    parser.add_argument("--human-scenario-method", default="ordered", choices=["randomize", "loop", "single_scenario", "ordered"])
    parser.add_argument("--human-scenario-description", default=None)
    parser.add_argument("--human-scenario-alias", default=None)
    parser.add_argument("--human-scenario-visibility", default="private", choices=["private", "public", "unlisted"])
    args = parser.parse_args()

    if args.build_job:
        build_job(args.build_job, args.model)
        return

    if args.normalize_results:
        normalize_results(args.normalize_results, args.output, args.model)
        return

    if args.humanize or args.humanize_dry_run:
        humanize_survey(args)
        return

    if args.dry_run:
        write_results(args.output, dry_run_rows(), dry_run=True, model_name=args.model)
        return

    try:
        from edsl import Model
    except ImportError as exc:
        raise SystemExit("EDSL is not installed. Install `edsl` or run this script with --dry-run.") from exc

    survey = build_survey()
    agents = build_agents()
    results = survey.by(agents).by(Model(args.model)).run()
    raw = selected_result_rows(results)
    write_results(args.output, rows_from_raw(raw), dry_run=False, model_name=args.model)


if __name__ == "__main__":
    main()
'''
