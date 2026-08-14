from __future__ import annotations

from pathlib import Path
import shlex

from .identifiability import design_identifiability
from .schemas import read_table_payload
from .store import Store


def infer_phase(store: Store | None) -> str:
    if store is None or not store.exists():
        return "no-project"
    state = store.state()
    study_type = state["project"]["study_type"]
    is_maxdiff = study_type == "maxdiff"
    special = study_type in {"gabor-granger", "van-westendorp", "kano", "turf"}
    empty = {
        "gabor-granger": not state.get("product") or len(state.get("price_points", [])) < 2,
        "van-westendorp": not state.get("product"),
        "kano": not state.get("product") or not state.get("features"),
        "turf": not state.get("item_lists"),
    }.get(study_type, False)
    if (is_maxdiff and not state.get("item_lists")) or (special and empty) or (not is_maxdiff and not special and not state["dimensions"]):
        return "definition-empty"
    if store.validate_definition():
        return "definition-incomplete"
    if not state["designs"] and not special:
        if not state["agent_lists"]:
            return "agents-empty"
        if not any(item.get("agents") for item in state["agent_lists"].values()):
            return "agents-populate"
        return "design-ready"
    if special and not state["data"]:
        if not state["agent_lists"]:
            return "agents-empty"
        if not any(item.get("agents") for item in state["agent_lists"].values()):
            return "agents-populate"
        return "fielding-ready" if not state["generated"] else "awaiting-fielding"
    if not special:
        relevant_design_name = next(reversed(state["designs"]))
        if state["generated"]:
            generated_item = state["generated"][next(reversed(state["generated"]))]
            relevant_design_name = (generated_item.get("params") or {}).get("design") or relevant_design_name
        relevant_design = state["designs"][relevant_design_name]
        relevant_payload = read_table_payload(store.root / relevant_design["path"] / "design.parquet")
        if not is_maxdiff and not design_identifiability(relevant_payload, state.get("interactions", {}))["identifiable"]:
            return "invalid-design"
        if not state["data"]:
            if not state["generated"] and not state["plans"]:
                return "fielding-ready"
            return "awaiting-fielding"
    if state["data"]:
        data_name = next(reversed(state["data"]))
        data_event = state["data"][data_name]
        quality_path = store.root / data_event["path"] / "quality.json"
        if not quality_path.exists():
            return "data-quality"
        import json
        quality = json.loads(quality_path.read_text(encoding="utf-8"))
        covered_by_model = any(
            (model.get("data_ref") or {}).get("name") == data_name
            and (model.get("coverage") or {}).get("missing_choice_policy") == "drop-task"
            for model in state.get("models", {}).values()
        )
        if quality.get("data_hash") != data_event.get("artifact_hash") or (not quality.get("valid") and not covered_by_model):
            return "data-invalid"
    if special:
        required = required_report_kinds(state)
        saved_kinds = {report.get("kind") for report in state["reports"].values()}
        return "report-ready" if not set(required).issubset(saved_kinds) else "verification-ready"
    if not state["models"]:
        return "data-ready"
    required = required_report_kinds(state)
    saved_kinds = {report.get("kind") for report in state["reports"].values()}
    if not set(required).issubset(saved_kinds):
        return "report-ready"
    return "verification-ready"


def required_report_kinds(state: dict) -> list[str]:
    study_type = state.get("project", {}).get("study_type")
    if study_type == "maxdiff":
        return ["maxdiff"]
    if study_type in {"gabor-granger", "van-westendorp", "kano", "turf"}:
        return [study_type]
    required = ["partworths", "importance"]
    if any(item.get("type") == "continuous" for item in state.get("dimensions", {}).values()):
        required.append("wtp")
    return required


def counts(store: Store | None) -> dict:
    if store is None or not store.exists():
        return {"dimensions": 0, "designs": 0, "generated": 0, "fieldings": 0, "plans": 0, "agent_lists": 0, "data": 0, "models": 0, "markets": 0, "reports": 0}
    state = store.state()
    return {
        "dimensions": len(state["dimensions"]),
        "designs": len(state["designs"]),
        "generated": len(state["generated"]),
        "fieldings": len(state.get("fieldings", {})),
        "plans": len(state["plans"]),
        "agent_lists": len(state["agent_lists"]),
        "data": len(state["data"]),
        "models": len(state["models"]),
        "markets": len(state["markets"]),
        "reports": len(state["reports"]),
    }


def _step(label: str, command: str, reason: str, *, kind: str = "command", requires_user_approval: bool = False) -> dict:
    return {
        "label": label,
        "command": command,
        "reason": reason,
        "kind": kind,
        "requires_user_approval": requires_user_approval,
        "may_spend_money": requires_user_approval,
        "expected_state_transition": reason,
    }


def _bind_step(step: dict, store: Store | None) -> dict:
    if not store:
        return {**step, "argv": shlex.split(step["command"]), "cwd": str(Path.cwd())}
    argv = shlex.split(step["command"])
    if argv and argv[0] == "green" and "--project-dir" not in argv:
        argv = ["green", "--project-dir", str(store.root), *argv[1:]]
    return {**step, "argv": argv, "command": shlex.join(argv), "cwd": str(store.root)}


def next_steps(phase: str, store: Store | None = None) -> list[dict]:
    state = store.state() if store and store.exists() else {}
    dimensions = state.get("dimensions", {})
    designs = state.get("designs", {})
    generated = state.get("generated", {})
    plans = state.get("plans", {})
    data = state.get("data", {})
    models = state.get("models", {})

    incomplete_dimension = next(
        (name for name, item in dimensions.items() if item.get("type") == "categorical" and len(item.get("levels", [])) < 2),
        next(iter(dimensions), "attribute"),
    )
    design_name = next(reversed(designs), "main") if designs else "main"
    latest_design_name = design_name
    data_name = next(reversed(data), "field_run_1") if data else "field_run_1"
    model_name = next(reversed(models), "mnl_main") if models else "mnl_main"
    job_name = next(reversed(generated), design_name) if generated else design_name
    agent_list_name = next(reversed(state.get("agent_lists", {})), "panel") if state.get("agent_lists") else "panel"

    if phase == "awaiting-fielding" and generated:
        generated_item = generated[job_name]
        work_dir = generated_item.get("copied_to") or generated_item.get("path")
        results_path = Path(work_dir) / "results.ep"
        jobs_path = Path(work_dir) / "jobs.ep"
        suggested_model = (generated_item.get("params") or {}).get("model") or "gpt-5.4-mini"
        if store and (store.root / results_path).exists():
            return [_bind_step(_step("Register completed fielding results", f"green data import-edsl {results_path} --design {design_name} --job-name {job_name} --name field_run_1", "Register and normalize the native Results package in Green."), store)]
        special = state.get("project", {}).get("study_type") in {"gabor-granger", "van-westendorp", "kano", "turf"}
        design_flag = "" if special else f" --design {design_name}"
        if plans:
            return [_bind_step(_step("Run approved EDSL fielding job", f"ep run {jobs_path} --model {suggested_model} --output {results_path}", "Execute the inspected EDSL Jobs package described by the approved fielding plan.", kind="external_run", requires_user_approval=True), store)]
        return [_bind_step(_step("Review fielding plan", f"green plan field{design_flag} --job-name {job_name}", "Calculate calls, runtime risk, outputs, and the exact import command."), store)]

    required_reports = required_report_kinds(state)
    saved_kinds = {item.get("kind") for item in state.get("reports", {}).values()}
    missing_report = next((kind for kind in required_reports if kind not in saved_kinds), None)

    steps = {
        "no-project": [
            _step("Initialize project", "green init --type generic-conjoint", "Create .green project state.")
        ],
        "definition-empty": [
            _step("Add dimension", "green dimension add brand --type categorical", "Define the study attributes.")
        ],
        "definition-incomplete": [
            _step("Add levels", f"green level add {incomplete_dimension} level_a level_b", "Categorical dimensions need at least two levels; replace the suggested labels with real values.", kind="user_input")
        ],
        "design-ready": [
            _step("Generate efficient design", "green design generate --name main --method bayesian-d-optimal --tasks-per-respondent 12 --alternatives 2 --versions 1 --seed 42", "Optimize expected Fisher information under flat priors; two alternatives also support the smallest valid profile space.")
        ],
        "agents-empty": [
            _step("Create agent list", "green agent-list create panel", "Create the respondent panel before adding agents.")
        ],
        "agents-populate": [
            _step("Add first respondent", f"green agent add {agent_list_name} --persona 'Target respondent' --trait segment=general", "Populate the existing agent list; customize the persona and traits for the target population.", kind="user_input")
        ],
        "fielding-ready": [
            _step("Build EDSL packages", f"green field build --design {design_name} --job-name {design_name} --agent-list {agent_list_name}", "Create inspectable Survey, AgentList, and Jobs packages with a handoff manifest.")
        ],
        "invalid-design": [
            _step("Regenerate identifiable design", f"green design generate --name {latest_design_name}_redesign --method bayesian-d-optimal --tasks-per-respondent 12 --alternatives 3 --versions 1 --seed 43", "Current choice sets are rank deficient or lack within-task variation; optimize a new deterministic design before fielding.")
        ],
        "data-ready": [
            _step("Estimate MNL baseline", f"green estimate mnl --data {data_name} --name mnl_main", "Fit the local pooled baseline after the persisted quality gate passes.")
        ],
        "data-quality": [
            _step("Validate imported choice data", f"green data quality {data_name}", "Persist the blocking quality postcondition before estimation.")
        ],
        "data-invalid": [
            _step("Re-check invalid choice data", f"green data quality {data_name}", "Estimation is blocked. Correct and re-import results, or explicitly choose --missing-choice-policy drop-task.", kind="blocked")
        ],
        "report-ready": [
            _step("Save report", f"green report save --name {model_name}_{missing_report} --kind {missing_report} --input {model_name}", "Persist the next required analytic artifact with model provenance.")
        ],
        "verification-ready": [
            _step("Verify completed analysis", "green validate " + " ".join(f"--require-report {kind}" for kind in required_reports), "Assert report integrity, freshness, and required analytic coverage.")
        ],
    }
    if state.get("project", {}).get("study_type") == "maxdiff":
        steps["definition-empty"] = [_step("Add MaxDiff items", "green item add items item_a item_b item_c item_d", "Define at least four items using stable IDs; add display labels with --label id='Display label'.", kind="user_input")]
        steps["definition-incomplete"] = [_step("Add more MaxDiff items", "green item add items item_e", "MaxDiff needs exactly one list containing at least four items.", kind="user_input")]
        steps["design-ready"] = [_step("Generate balanced MaxDiff design", "green design generate --name main --method balanced --tasks-per-respondent 8 --alternatives 4 --versions 1 --seed 42", "Create balanced best/worst item sets.")]
        steps["data-ready"] = [_step("Estimate pooled MaxDiff MNL", f"green estimate mnl --data {data_name} --name maxdiff_mnl", "Fit pooled item utilities from best/worst implied pairs.")]
        steps["data-invalid"] = [_step("Exclude invalid MaxDiff tasks explicitly", f"green estimate mnl --data {data_name} --name maxdiff_mnl --missing-choice-policy drop-task", "Persist an auditable task-level exclusion policy, or correct and re-import the source results.", kind="blocked")]
        if phase == "verification-ready" and models:
            steps["verification-ready"] = [_step("View MaxDiff ranking", f"green report maxdiff {next(reversed(models))}", "Return the ranked item utilities and fit diagnostics.")]
    study_type = state.get("project", {}).get("study_type")
    if study_type in {"gabor-granger", "van-westendorp", "kano", "turf"}:
        definitions = {
            "gabor-granger": "green price-point add 10 20 30 40" if state.get("product") else "green product describe product --description 'Product being priced'",
            "van-westendorp": "green product describe product --description 'Product being priced'",
            "kano": "green feature add feature_a --label 'Feature A' --description 'What the feature does'" if state.get("product") else "green product describe product --description 'Product whose features respondents will evaluate'",
            "turf": "green item add items item_a item_b item_c",
        }
        steps["definition-empty"] = [_step("Define study inputs", definitions[study_type], "Provide the product, price points, features, or reach items required by this method.", kind="user_input")]
        steps["fielding-ready"] = [_step("Build EDSL packages", f"green field build --job-name {study_type} --agent-list {agent_list_name}", "Create the method-specific inspectable Survey, AgentList, and Jobs packages.")]
        if phase == "data-quality":
            steps["data-quality"] = [_step("Validate imported responses", f"green data quality {data_name}", "Persist the method-specific quality gate.")]
        if phase == "report-ready":
            steps["report-ready"] = [_step("Analyze study", f"green report {study_type} {data_name}", "Compute the decision-ready method-specific summary.")]
    return [_bind_step(step, store) for step in steps.get(phase, [])]


def checklist(phase: str) -> list[str]:
    items = {
        "no-project": ["Run `green init`.", "Run `green status` inside the project."],
        "definition-empty": ["Add dimensions.", "Add levels for categorical dimensions.", "Run `green validate`."],
        "definition-incomplete": ["Resolve validation issues.", "Run `green validate`."],
        "agents-empty": ["Create the respondent agent list before adding agents."],
        "agents-populate": ["Add target respondent personas and traits to the existing list."],
        "design-ready": ["Generate a design.", "Inspect and validate the design.", "Build native fielding packages."],
        "fielding-ready": ["Run `green field build`.", "Inspect the generated `.ep` packages.", "Run `green plan field`."],
        "invalid-design": ["Do not field or estimate this design.", "Regenerate choice sets and inspect identifiability diagnostics."],
        "awaiting-fielding": ["Get user approval for the plan.", "Run generated fielding command.", "Import results."],
        "data-quality": ["Run the canonical data-quality gate.", "Do not estimate until it passes."],
        "data-invalid": ["Estimation is blocked.", "Correct and re-import results or explicitly record a missing-choice policy."],
        "data-ready": ["Run data quality checks.", "Run estimation dry-run.", "Estimate a model."],
        "report-ready": ["Generate report data.", "Save a report artifact."],
        "verification-ready": ["Verify required saved reports.", "Hand off the validated artifacts."],
    }
    return items.get(phase, [])


def phase_state(store: Store | None) -> dict:
    phase = infer_phase(store)
    state = store.state() if store and store.exists() else {}
    blockers = []
    if phase == "data-invalid" and store:
        data_name = next(reversed(state["data"]))
        data_event = state["data"][data_name]
        import json
        quality = json.loads((store.root / data_event["path"] / "quality.json").read_text(encoding="utf-8"))
        blockers = quality.get("blocking_issues", [])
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
