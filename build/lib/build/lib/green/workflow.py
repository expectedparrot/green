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


def next_steps(phase: str) -> list[dict]:
    steps = {
        "no-project": [
            {"label": "Initialize project", "command": "green init", "reason": "Create .green project state."}
        ],
        "definition-empty": [
            {"label": "Add dimension", "command": "green dimension add brand --type categorical", "reason": "Define the study attributes."}
        ],
        "definition-incomplete": [
            {"label": "Add levels", "command": "green level add <dimension> <level1> <level2>", "reason": "Categorical dimensions need at least two levels."}
        ],
        "design-ready": [
            {"label": "Generate design", "command": "green design generate --name main --method full-factorial --tasks-per-respondent 12 --alternatives 3 --versions 1 --seed 42", "reason": "The definition is valid and needs a fielding design."}
        ],
        "fielding-ready": [
            {"label": "Generate EDSL job", "command": "green design codegen main --job-name main", "reason": "Create inspectable fielding code."}
        ],
        "awaiting-fielding": [
            {"label": "Plan fielding run", "command": "green plan field --design main --job-name main", "reason": "Get the exact external command and import follow-up."}
        ],
        "data-ready": [
            {"label": "Estimate model", "command": "green estimate mnl --data <data> --name mnl_main --dry-run", "reason": "Check estimation inputs before running."}
        ],
        "report-ready": [
            {"label": "Save report", "command": "green report save --name importance_main --kind importance --input <model>", "reason": "Persist a report artifact."}
        ],
        "complete": [
            {"label": "Inspect status", "command": "green status", "reason": "Review artifacts and possible iterations."}
        ],
    }
    return steps.get(phase, [])


def checklist(phase: str) -> list[str]:
    items = {
        "no-project": ["Run `green init`.", "Run `green agent-start` again inside the project."],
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
        "recommended_next_steps": next_steps(phase),
    }


def project_root(store: Store | None) -> Path | None:
    return store.root if store else None
