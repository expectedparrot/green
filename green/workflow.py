from __future__ import annotations

import json
from pathlib import Path
import shlex

from .identifiability import design_identifiability
from .schemas import read_table_payload
from .store import Store, file_hash

SPECIAL = {"gabor-granger", "van-westendorp", "kano", "turf"}


def unused_name(base: str, collection: dict) -> str:
    candidate, number = base, 2
    while candidate in collection:
        candidate = f"{base}_{number}"
        number += 1
    return candidate


def active_resources(state: dict) -> dict:
    designs = state.get("designs", {})
    design_name = next(reversed(designs), None)
    design = designs.get(design_name, {})
    special = state.get("project", {}).get("study_type") in SPECIAL
    data = {
        name: item
        for name, item in state.get("data", {}).items()
        if special
        or (
            (item.get("design_ref") or {}).get("name") == design_name
            and (item.get("design_ref") or {}).get("hash")
            == design.get("artifact_hash")
        )
    }
    data_name = next(reversed(data), None)
    dataset = data.get(data_name, {})
    models = {
        name: item
        for name, item in state.get("models", {}).items()
        if data_name
        and (item.get("data_ref") or {}).get("name") == data_name
        and (item.get("data_ref") or {}).get("hash") == dataset.get("artifact_hash")
    }
    model_name = next(reversed(models), None)
    generated = {
        name: item
        for name, item in state.get("generated", {}).items()
        if special
        or (
            (item.get("params") or {}).get("design") == design_name
            and item.get("input_hash") == design.get("artifact_hash")
        )
    }
    return {
        "design_name": design_name,
        "design": design,
        "data_name": data_name,
        "data": dataset,
        "model_name": model_name,
        "model": models.get(model_name, {}),
        "generated": generated,
        "job_name": next(reversed(generated), None),
    }


def required_report_kinds(state: dict) -> list[str]:
    study_type = state.get("project", {}).get("study_type")
    if study_type == "maxdiff":
        return ["maxdiff"]
    if study_type in SPECIAL:
        return [study_type]
    required = ["partworths", "importance"]
    model = active_resources(state)["model"]
    dimensions = model.get("definition", {}).get(
        "dimensions", state.get("dimensions", {})
    )
    if any(
        item.get("role") == "price" and item.get("type") == "continuous"
        for item in dimensions.values()
    ):
        required.append("wtp")
    return required


def current_reports(state: dict, store: Store) -> set[str]:
    active = active_resources(state)
    special = state["project"]["study_type"] in SPECIAL
    source = active["data"] if special else active["model"]
    source_name = active["data_name"] if special else active["model_name"]
    kinds = set()
    for report in state.get("reports", {}).values():
        path = store.root / report["path"] / "data.json"
        if (
            report.get("input_ref") == source_name
            and report.get("input_hash") == source.get("artifact_hash")
            and path.is_file()
            and file_hash(path) == report.get("artifact_hash")
        ):
            kinds.add(report["kind"])
    return kinds


def infer_phase(store: Store | None) -> str:
    if store is None or not store.exists():
        return "no-project"
    state = store.state()
    study_type = state["project"]["study_type"]
    special = study_type in SPECIAL
    empty = {
        "gabor-granger": not state.get("product")
        or len(state.get("price_points", [])) < 2,
        "van-westendorp": not state.get("product"),
        "kano": not state.get("product") or not state.get("features"),
        "turf": not state.get("item_lists"),
        "maxdiff": not state.get("item_lists"),
    }.get(study_type, not state["dimensions"])
    if empty:
        return "definition-empty"
    if store.validate_definition():
        return "definition-incomplete"
    active = active_resources(state)
    if not special and not active["design"]:
        if not state["agent_lists"]:
            return "agents-empty"
        if not any(item.get("agents") for item in state["agent_lists"].values()):
            return "agents-populate"
        return "design-ready"
    if not special and study_type != "maxdiff":
        payload = read_table_payload(
            store.root / active["design"]["path"] / "design.parquet"
        )
        if not design_identifiability(payload, state.get("interactions", {}))[
            "identifiable"
        ]:
            return "invalid-design"
    if not active["data"]:
        if special and not any(
            item.get("agents") for item in state["agent_lists"].values()
        ):
            return "agents-populate" if state["agent_lists"] else "agents-empty"
        return "awaiting-fielding" if active["generated"] else "fielding-ready"
    quality_path = store.root / active["data"]["path"] / "quality.json"
    if not quality_path.exists():
        return "data-quality"
    quality = json.loads(quality_path.read_text(encoding="utf-8"))
    covered = (
        active["model"].get("coverage", {}).get("missing_choice_policy") == "drop-task"
    )
    if quality.get("data_hash") != active["data"].get("artifact_hash") or (
        not quality.get("valid") and not covered
    ):
        return "data-invalid"
    if not special and not active["model"]:
        return "data-ready"
    if not set(required_report_kinds(state)).issubset(current_reports(state, store)):
        return "report-ready"
    if state.get("verification", {}).get("verified_head") == state["head_seq"] - 1:
        return "complete"
    return "verification-ready"


def counts(store: Store | None) -> dict:
    state = store.state() if store and store.exists() else {}
    return {
        key: len(state.get(key, {}))
        for key in (
            "dimensions",
            "designs",
            "generated",
            "fieldings",
            "plans",
            "agent_lists",
            "data",
            "models",
            "markets",
            "reports",
        )
    }


def _step(
    label: str,
    command: str | list[str],
    reason: str,
    *,
    kind: str = "command",
    requires_user_approval: bool = False,
) -> dict:
    argv = (
        shlex.split(command)
        if isinstance(command, str)
        else [str(arg) for arg in command]
    )
    return {
        "label": label,
        "command": shlex.join(argv),
        "argv": argv,
        "reason": reason,
        "kind": kind,
        "requires_user_approval": requires_user_approval,
        "may_spend_money": requires_user_approval,
        "expected_state_transition": reason,
    }


def _bind_step(step: dict, store: Store | None) -> dict:
    argv = step.get("argv") or shlex.split(step["command"])
    if store and argv[0] == "green" and "--project-dir" not in argv:
        argv = ["green", "--project-dir", str(store.root), *argv[1:]]
    return {
        **step,
        "argv": argv,
        "command": shlex.join(argv),
        "cwd": str(store.root if store else Path.cwd()),
    }


def next_steps(phase: str, store: Store | None = None) -> list[dict]:
    state = store.state() if store and store.exists() else {}
    active = active_resources(state)
    study_type = state.get("project", {}).get("study_type")
    special = study_type in SPECIAL
    dimensions = state.get("dimensions", {})
    design = active["design_name"] or "main"
    data = active["data_name"] or unused_name("field_run_1", state.get("data", {}))
    model = active["model_name"] or unused_name(
        "maxdiff_mnl" if study_type == "maxdiff" else "mnl_main",
        state.get("models", {}),
    )
    agents = state.get("agent_lists", {})
    panel = next(
        (name for name, item in agents.items() if item.get("agents")),
        next(iter(agents), "panel"),
    )

    if phase == "awaiting-fielding":
        job = active["job_name"]
        generated = active["generated"][job]
        directory = Path(generated.get("copied_to") or generated["path"])
        results, jobs = directory / "results.ep", directory / "jobs.ep"
        design_flags = [] if special else ["--design", design]
        if store and (store.root / results).exists():
            step = _step(
                "Register completed fielding results",
                [
                    "green",
                    "data",
                    "import-edsl",
                    str(results),
                    *design_flags,
                    "--job-name",
                    job,
                    "--name",
                    unused_name("field_run_1", state.get("data", {})),
                ],
                "Register and normalize the native Results package in Green.",
            )
        else:
            matching = any(
                generated.get("artifact_hash")
                and plan.get("kind") == "field"
                and plan.get("params", {}).get("job_name") == job
                and plan.get("params", {}).get("generation_hash")
                == generated.get("artifact_hash")
                for plan in state.get("plans", {}).values()
            )
            if matching:
                step = _step(
                    "Run EDSL fielding job after approval",
                    [
                        "ep",
                        "run",
                        str(jobs),
                        "--model",
                        generated.get("params", {}).get("model") or "gpt-5.4-mini",
                        "--output",
                        str(results),
                    ],
                    "Review the matching fielding plan and obtain user approval before execution.",
                    kind="external_run",
                    requires_user_approval=True,
                )
            else:
                step = _step(
                    "Review fielding plan",
                    ["green", "plan", "field", *design_flags, "--job-name", job],
                    "Calculate calls, runtime risk, outputs, and the exact import command.",
                )
        return [_bind_step(step, store)]

    required = required_report_kinds(state)
    saved = current_reports(state, store) if store and store.exists() else set()
    missing = next((kind for kind in required if kind not in saved), None)
    input_name = data if special else model
    report_name = unused_name(f"{input_name}_{missing}", state.get("reports", {}))
    incomplete = next(
        (
            name
            for name, item in dimensions.items()
            if item.get("type") == "categorical" and len(item.get("levels", [])) < 2
        ),
        "attribute",
    )
    steps = {
        "no-project": _step(
            "Initialize project",
            ["green", "init", "--type", "generic-conjoint"],
            "Create .green project state.",
        ),
        "definition-empty": _step(
            "Add dimension",
            ["green", "dimension", "add", "brand", "--type", "categorical"],
            "Define the study attributes.",
            kind="user_input",
        ),
        "definition-incomplete": _step(
            "Add levels",
            ["green", "level", "add", incomplete, "level_a", "level_b"],
            "Replace suggested labels with real values.",
            kind="user_input",
        ),
        "agents-empty": _step(
            "Create agent list",
            ["green", "agent-list", "create", panel],
            "Create the respondent panel.",
        ),
        "agents-populate": _step(
            "Add first respondent",
            [
                "green",
                "agent",
                "add",
                panel,
                "--persona",
                "Target respondent",
                "--trait",
                "segment=general",
            ],
            "Customize persona and traits for the population.",
            kind="user_input",
        ),
        "design-ready": _step(
            "Generate efficient design",
            [
                "green",
                "design",
                "generate",
                "--name",
                design,
                "--method",
                "bayesian-d-optimal",
                "--tasks-per-respondent",
                "12",
                "--alternatives",
                "2",
                "--versions",
                "1",
                "--seed",
                "42",
            ],
            "Generate identifiable tasks.",
        ),
        "invalid-design": _step(
            "Regenerate identifiable design",
            [
                "green",
                "design",
                "generate",
                "--name",
                unused_name(f"{design}_redesign", state.get("designs", {})),
                "--method",
                "bayesian-d-optimal",
                "--tasks-per-respondent",
                "12",
                "--alternatives",
                "2",
                "--versions",
                "1",
                "--seed",
                "43",
            ],
            "Optimize a new deterministic design before fielding.",
        ),
        "fielding-ready": _step(
            "Build EDSL packages",
            [
                "green",
                "field",
                "build",
                *([] if special else ["--design", design]),
                "--job-name",
                unused_name(
                    study_type if special else design, state.get("generated", {})
                ),
                "--agent-list",
                panel,
            ],
            "Create inspectable fielding packages.",
        ),
        "data-quality": _step(
            "Validate imported choice data",
            ["green", "data", "quality", data],
            "Persist the quality gate before analysis.",
        ),
        "data-invalid": _step(
            "Re-check invalid choice data",
            ["green", "data", "quality", data],
            "Correct and re-import data, or explicitly choose --missing-choice-policy drop-task.",
            kind="blocked",
        ),
        "data-ready": _step(
            "Estimate MNL baseline",
            ["green", "estimate", "mnl", "--data", data, "--name", model],
            "Fit the current dataset after quality validation.",
        ),
        "report-ready": _step(
            "Save report",
            [
                "green",
                "report",
                "save",
                "--name",
                report_name,
                "--kind",
                missing or required[0],
                "--input",
                input_name,
            ],
            "Save the next required report for the current analysis.",
        ),
        "verification-ready": _step(
            "Verify completed analysis",
            [
                "green",
                "validate",
                *[arg for kind in required for arg in ("--require-report", kind)],
            ],
            "Verify current reports, quality, convergence and provenance.",
        ),
    }
    if study_type == "maxdiff":
        steps["definition-empty"] = _step(
            "Add MaxDiff items",
            "green item add items item_a item_b item_c item_d",
            "Define at least four items.",
            kind="user_input",
        )
        steps["definition-incomplete"] = _step(
            "Add more MaxDiff items",
            "green item add items item_e",
            "Define one list with at least four items.",
            kind="user_input",
        )
        steps["design-ready"] = _step(
            "Generate balanced MaxDiff design",
            [
                "green",
                "design",
                "generate",
                "--name",
                design,
                "--method",
                "balanced",
                "--tasks-per-respondent",
                "8",
                "--alternatives",
                "4",
                "--versions",
                "1",
                "--seed",
                "42",
            ],
            "Create balanced best/worst tasks.",
        )
    if special:
        definitions = {
            "gabor-granger": ["green", "price-point", "add", "10", "20", "30", "40"]
            if state.get("product")
            else [
                "green",
                "product",
                "describe",
                "product",
                "--description",
                "Product being priced",
            ],
            "van-westendorp": [
                "green",
                "product",
                "describe",
                "product",
                "--description",
                "Product being priced",
            ],
            "kano": ["green", "feature", "add", "feature_a", "--label", "Feature A"]
            if state.get("product")
            else [
                "green",
                "product",
                "describe",
                "product",
                "--description",
                "Product being evaluated",
            ],
            "turf": ["green", "item", "add", "items", "item_a", "item_b", "item_c"],
        }
        steps["definition-empty"] = _step(
            "Define study inputs",
            definitions[study_type],
            "Supply the method-specific study inputs.",
            kind="user_input",
        )
    return [_bind_step(steps[phase], store)] if phase in steps else []


def checklist(phase: str) -> list[str]:
    return {
        "complete": ["Required reports were saved and verified."],
        "invalid-design": [
            "Do not field or estimate this design.",
            "Regenerate choice sets and inspect identifiability diagnostics.",
        ],
        "data-invalid": [
            "Correct and re-import responses or explicitly exclude incomplete tasks."
        ],
        "awaiting-fielding": [
            "Inspect the fielding plan and obtain user approval before paid execution."
        ],
    }.get(phase, ["Follow the returned action, then run green next."])


def phase_state(store: Store | None) -> dict:
    phase = infer_phase(store)
    state = store.state() if store and store.exists() else {}
    active = active_resources(state)
    blockers = []
    if phase == "data-invalid" and store:
        quality = json.loads(
            (store.root / active["data"]["path"] / "quality.json").read_text(
                encoding="utf-8"
            )
        )
        blockers = quality.get("blocking_issues", [])
    elif phase == "invalid-design" and store:
        payload = read_table_payload(
            store.root / active["design"]["path"] / "design.parquet"
        )
        blockers = design_identifiability(payload, state.get("interactions", {}))[
            "blocking_issues"
        ]
    return {
        "phase": phase,
        "project_exists": bool(store and store.exists()),
        "counts": counts(store),
        "head_seq": state.get("head_seq", 0),
        "checklist": checklist(phase),
        "blockers": blockers,
        "recommended_next_steps": next_steps(phase, store),
    }


def project_root(store: Store | None) -> Path | None:
    return store.root if store else None
