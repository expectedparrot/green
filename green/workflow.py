from __future__ import annotations

from pathlib import Path

from .store import Store


def infer_phase(store: Store | None) -> str:
    if store is None or not store.exists():
        return "no-project"
    state = store.state()
    if not state["dimensions"]:
        return "definition-empty"
    if store.validate_generic_conjoint_definition():
        return "definition-incomplete"
    if not state["designs"]:
        return "design-ready"
    if not state["generated"] and not state["plans"]:
        return "fielding-ready"
    if not state["data"]:
        return "awaiting-fielding"
    if not state["models"]:
        return "data-ready"
    if not state["reports"]:
        return "report-ready"
    return "complete"


def counts(store: Store | None) -> dict:
    if store is None or not store.exists():
        return {"dimensions": 0, "designs": 0, "generated": 0, "plans": 0, "agent_lists": 0, "data": 0, "models": 0, "markets": 0, "reports": 0}
    state = store.state()
    return {
        "dimensions": len(state["dimensions"]),
        "designs": len(state["designs"]),
        "generated": len(state["generated"]),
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
    }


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
    design_name = next(iter(designs), "main")
    data_name = next(reversed(data), "field_run_1") if data else "field_run_1"
    model_name = next(reversed(models), "mnl_main") if models else "mnl_main"
    job_name = next(reversed(generated), design_name) if generated else design_name

    if phase == "awaiting-fielding" and generated:
        generated_item = generated[job_name]
        work_dir = generated_item.get("copied_to") or f"green_jobs/{job_name}"
        results_path = Path(work_dir) / "results" / "results.json"
        raw_results_path = Path(work_dir) / "results" / "edsl_results.json"
        jobs_path = Path(work_dir) / "jobs.json"
        if store and (store.root / results_path).exists():
            return [_step("Import completed fielding results", f"green data import-edsl {results_path} --design {design_name} --name field_run_1", "Bring the completed EDSL run back into Green.")]
        if store and (store.root / raw_results_path).exists():
            return [_step("Normalize EDSL results", f"python {work_dir}/run_survey.py --normalize-results {raw_results_path} --output {results_path}", "Convert the native EDSL Results artifact into Green's design-bound response contract.")]
        if plans:
            if store and not (store.root / jobs_path).exists():
                return [_step("Build EDSL job artifact", f"python {work_dir}/run_survey.py --build-job {jobs_path}", "Materialize the inspectable EDSL Jobs JSON without making model calls.")]
            return [_step("Run approved EDSL fielding job", f"ep run --jobs {jobs_path} --output {raw_results_path}", "Execute the inspected EDSL job described by the approved fielding plan.", kind="external_run", requires_user_approval=True)]
        return [_step("Review fielding plan", f"green plan field --design {design_name} --job-name {job_name}", "Calculate calls, runtime risk, outputs, and the exact import command.")]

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
            _step("Generate design", "green design generate --name main --method full-factorial --tasks-per-respondent 12 --alternatives 3 --versions 1 --seed 42", "The definition is valid and needs a fielding design.")
        ],
        "fielding-ready": [
            _step("Generate EDSL job", f"green design codegen {design_name} --job-name {design_name}", "Create an inspectable EDSL fielding job and handoff manifest.")
        ],
        "data-ready": [
            _step("Check estimation inputs", f"green estimate mnl --data {data_name} --name mnl_main --dry-run", "Validate model inputs before fitting the local baseline.")
        ],
        "report-ready": [
            _step("Save report", f"green report save --name importance_main --kind importance --input {model_name}", "Persist a report artifact.")
        ],
        "complete": [
            _step("Inspect completed study", "green status", "Review artifacts and possible iterations.")
        ],
    }
    return steps.get(phase, [])


def checklist(phase: str) -> list[str]:
    items = {
        "no-project": ["Run `green init`.", "Run `green status` inside the project."],
        "definition-empty": ["Add dimensions.", "Add levels for categorical dimensions.", "Run `green validate`."],
        "definition-incomplete": ["Resolve validation issues.", "Run `green validate`."],
        "design-ready": ["Generate a design.", "Inspect and validate the design.", "Generate fielding code."],
        "fielding-ready": ["Run `green design codegen`.", "Inspect generated files.", "Run `green plan field`."],
        "awaiting-fielding": ["Get user approval for the plan.", "Run generated fielding command.", "Import results."],
        "data-ready": ["Run data quality checks.", "Run estimation dry-run.", "Estimate a model."],
        "report-ready": ["Generate report data.", "Save a report artifact."],
        "complete": ["Inspect outputs.", "Export data or iterate on the study."],
    }
    return items.get(phase, [])


def phase_state(store: Store | None) -> dict:
    phase = infer_phase(store)
    state = store.state() if store and store.exists() else {}
    return {
        "phase": phase,
        "project_exists": bool(store and store.exists()),
        "counts": counts(store),
        "head_seq": state.get("head_seq", 0),
        "checklist": checklist(phase),
        "recommended_next_steps": next_steps(phase, store),
    }


def project_root(store: Store | None) -> Path | None:
    return store.root if store else None
