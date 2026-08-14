from __future__ import annotations

import csv
import html
import itertools
import io
import json
import random
import shutil
import sys
from pathlib import Path

import typer
import yaml

from . import __version__
from .analysis import constraint_diagnostics, estimate_choice_counts, fit_hb, fit_latent_class, fit_maxdiff_hb, fit_maxdiff_latent_class, fit_maxdiff_mnl, fit_mnl, simulate_market
from .codegen.edsl import build_design_payload_for_codegen
from .design_optimal import build_bayesian_d_optimal_rows
from .docs import DOCS, load_doc, search_docs
from .errors import AlreadyExists, GreenError, InvalidInput, NotFound, ValidationFailed
from .fielding import build_edsl_artifacts, build_special_edsl_artifacts, normalize_results
from .identifiability import design_identifiability
from .output import fail, finish
from .quality import apply_missing_choice_policy, evaluate_choice_quality, evaluate_maxdiff_quality
from .schemas import read_table_payload, write_table_payload
from .store import Store, file_hash, sha256_bytes, utc_now, validate_name, write_json
from .special_studies import analyze_gabor_granger, analyze_kano, analyze_turf, analyze_van_westendorp
from .workflow import phase_state, required_report_kinds

app = typer.Typer(no_args_is_help=True, add_completion=False)
dimension_app = typer.Typer(no_args_is_help=True)
level_app = typer.Typer(no_args_is_help=True)
option_app = typer.Typer(no_args_is_help=True)
prohibit_app = typer.Typer(no_args_is_help=True)
constraint_app = typer.Typer(no_args_is_help=True)
interaction_app = typer.Typer(no_args_is_help=True)
reference_levels_app = typer.Typer(no_args_is_help=True)
design_app = typer.Typer(no_args_is_help=True)
docs_app = typer.Typer(no_args_is_help=True)
workflow_app = typer.Typer(no_args_is_help=True)
plan_app = typer.Typer(no_args_is_help=True)
simulate_app = typer.Typer(no_args_is_help=True)
data_app = typer.Typer(no_args_is_help=True)
estimate_app = typer.Typer(no_args_is_help=True)
report_app = typer.Typer(no_args_is_help=True)
market_app = typer.Typer(no_args_is_help=True)
agent_list_app = typer.Typer(no_args_is_help=True)
agent_app = typer.Typer(no_args_is_help=False)
project_app = typer.Typer(no_args_is_help=True)
field_app = typer.Typer(no_args_is_help=True)
item_app = typer.Typer(no_args_is_help=True)
defaults_app = typer.Typer(no_args_is_help=True)
product_app = typer.Typer(no_args_is_help=True)
price_point_app = typer.Typer(no_args_is_help=True)
feature_app = typer.Typer(no_args_is_help=True)

METHOD_DEFAULTS = {
    "design.method": {"value": "bayesian-d-optimal", "reason": "Maximizes expected Fisher information; zero coefficient means are used when no priors file is supplied."},
    "design.tasks_per_respondent": {"value": 12, "reason": "A practical CBC burden that usually identifies main effects without exhausting respondents."},
    "design.alternatives": {"value": 3, "reason": "Three alternatives create useful contrasts while remaining readable."},
    "design.versions": {"value": 1, "reason": "One version is sufficient for small studies; add versions to broaden coverage."},
    "estimate.hb.iterations": {"value": 1000, "reason": "Milestone empirical-Bayes MAP iteration budget."},
    "estimate.latent_class.classes": {"value": "auto", "reason": "Select one to four classes by BIC."},
    "maxdiff.items_per_task": {"value": 4, "reason": "Four-item best/worst tasks balance information and respondent burden."},
}


class CliContext:
    def __init__(self, project_dir: Path | None, human: bool, quiet: bool, jsonl_progress: bool, config: Path | None = None):
        self.project_dir = project_dir
        self.human = human
        self.quiet = quiet
        self.jsonl_progress = jsonl_progress
        self.config = config


@app.callback()
def callback(
    ctx: typer.Context,
    project_dir: Path | None = typer.Option(None, "--project-dir", help="Override project directory."),
    human: bool = typer.Option(False, "--human", help="Use human-readable output instead of JSON."),
    quiet: bool = typer.Option(False, "--quiet", help="Suppress successful human output."),
    jsonl_progress: bool = typer.Option(False, "--jsonl-progress", help="Emit progress events as JSON Lines on stderr."),
    config: Path | None = typer.Option(None, "--config", help="YAML/JSON command defaults; explicit flags override config values."),
) -> None:
    if config is not None:
        try:
            loaded = yaml.safe_load(config.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            raise typer.BadParameter(f"Cannot read config {config}: {exc}") from exc
        if not isinstance(loaded, dict):
            raise typer.BadParameter("Config must be a mapping of command names to option defaults.")
        ctx.default_map = loaded.get("commands", loaded)
    ctx.obj = CliContext(project_dir, human, quiet, jsonl_progress, config)


def ctx_opts(ctx: typer.Context) -> CliContext:
    return ctx.obj or CliContext(None, False, False, False)


def store_from_ctx(ctx: typer.Context, require: bool = True) -> Store | None:
    return Store.discover(ctx_opts(ctx).project_dir, require=require)


def command_name(ctx: typer.Context) -> str:
    return "green " + ctx.command_path.replace(ctx.find_root().info_name or "green", "").strip()


def progress(opts: CliContext, command: str, stage: str, message: str, **data: object) -> None:
    if not opts.jsonl_progress:
        return
    print(json.dumps({"command": command, "stage": stage, "message": message, **data}, sort_keys=True), file=sys.stderr)


def parse_seq_ref(value: str | None) -> int | None:
    if value is None:
        return None
    raw = value[4:] if value.startswith("seq:") else value
    try:
        seq = int(raw)
    except ValueError as exc:
        raise InvalidInput("Sequence references must be integers or seq:N.", {"value": value}, "Use e.g. --at seq:4.") from exc
    if seq < 0:
        raise InvalidInput("Sequence references cannot be negative.", {"value": value}, "Use seq:0 or a later event sequence.")
    return seq


def find_entity(state: dict, name: str) -> dict:
    collections = {
        "dimension": "dimensions",
        "prohibition": "prohibitions",
        "constraint": "constraints",
        "interaction": "interactions",
        "reference_levels": "reference_levels",
        "design": "designs",
        "generated": "generated",
        "fielding": "fieldings",
        "plan": "plans",
        "agent_list": "agent_lists",
        "data": "data",
        "model": "models",
        "market": "markets",
        "report": "reports",
    }
    matches = []
    for kind, collection in collections.items():
        value = state.get(collection, {}).get(name)
        if value is not None:
            matches.append({"kind": kind, "name": name, "value": value})
    if not matches:
        raise NotFound("entity", name)
    return {"name": name, "matches": matches}


def state_summary(state: dict) -> dict:
    return {
        "head_seq": state.get("head_seq"),
        "head_hash": state.get("head_hash"),
        "counts": {
            "dimensions": len(state.get("dimensions", {})),
            "prohibitions": len(state.get("prohibitions", {})),
            "constraints": len(state.get("constraints", {})),
            "interactions": len(state.get("interactions", {})),
            "designs": len(state.get("designs", {})),
            "generated": len(state.get("generated", {})),
            "fieldings": len(state.get("fieldings", {})),
            "plans": len(state.get("plans", {})),
            "agent_lists": len(state.get("agent_lists", {})),
            "data": len(state.get("data", {})),
            "models": len(state.get("models", {})),
            "markets": len(state.get("markets", {})),
            "reports": len(state.get("reports", {})),
        },
    }


def collection_changes(before: dict, after: dict, collection: str) -> dict:
    before_items = before.get(collection, {})
    after_items = after.get(collection, {})
    added = sorted(name for name in after_items if name not in before_items)
    removed = sorted(name for name in before_items if name not in after_items)
    changed = sorted(
        name for name in before_items.keys() & after_items.keys()
        if before_items[name] != after_items[name]
    )
    return {"added": added, "removed": removed, "changed": changed}


ARTIFACT_PRIMARY_FILES = {
    "design.generated": "design.parquet",
    "code.generated": "manifest.json",
    "data.imported": "responses.parquet",
    "data.simulated": "responses.parquet",
    "model.estimated": "coefficients.parquet",
    "report.generated": "data.json",
}


def artifact_file_for_event(store: Store, event: dict) -> Path | None:
    payload = event.get("payload", {})
    rel_path = payload.get("path")
    if not rel_path:
        return None
    artifact_path = store.root / rel_path
    primary = ARTIFACT_PRIMARY_FILES.get(event.get("type"))
    if primary:
        return artifact_path / primary
    if event.get("type") == "plan.created":
        return artifact_path
    return None


def validate_artifact_events(store: Store) -> tuple[list[dict], list[dict]]:
    issues = []
    warnings = []
    for event in store.read_events():
        payload = event.get("payload", {})
        if "artifact_hash" not in payload:
            continue
        artifact_file = artifact_file_for_event(store, event)
        if artifact_file is None:
            continue
        if not artifact_file.exists():
            issues.append({
                "code": "MISSING_ARTIFACT",
                "message": f"Artifact for event {event['seq']} is missing.",
                "event_seq": event["seq"],
                "path": str(artifact_file),
            })
            continue
        observed = file_hash(artifact_file)
        expected = payload["artifact_hash"]
        if observed != expected:
            issues.append({
                "code": "ARTIFACT_HASH_MISMATCH",
                "message": f"Artifact hash mismatch for event {event['seq']}.",
                "event_seq": event["seq"],
                "path": str(artifact_file),
                "expected": expected,
                "observed": observed,
            })
        if event.get("type") == "code.generated":
            warnings.extend(validate_generated_manifest(store, event))
    return issues, warnings


def validate_generated_manifest(store: Store, event: dict) -> list[dict]:
    warnings = []
    payload = event.get("payload", {})
    manifest_path = store.root / payload.get("path", "") / "manifest.json"
    if not manifest_path.exists():
        return warnings
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return [{"code": "GENERATED_MANIFEST_INVALID", "message": "Generated manifest is not valid JSON.", "path": str(manifest_path)}]
    generated_root = manifest_path.parent
    for file_entry in manifest.get("files", []):
        rel_file = file_entry.get("path")
        if not rel_file:
            continue
        generated_file = generated_root / rel_file
        expected_hash = file_entry.get("sha256")
        if not generated_file.exists():
            warnings.append({"code": "GENERATED_FILE_MISSING", "message": "Generated file listed in manifest is missing.", "path": str(generated_file)})
        elif expected_hash and file_hash(generated_file) != expected_hash:
            warnings.append({"code": "GENERATED_FILE_DRIFT", "message": "Generated file no longer matches manifest.", "path": str(generated_file)})
        copied_to = file_entry.get("copied_to")
        if copied_to:
            copied_file = store.root / copied_to
            if not copied_file.exists():
                warnings.append({"code": "WORKING_COPY_MISSING", "message": "Generated working copy is missing.", "path": str(copied_file)})
            elif expected_hash and file_hash(copied_file) != expected_hash:
                warnings.append({"code": "WORKING_COPY_DRIFT", "message": "Generated working copy differs from the manifest.", "path": str(copied_file)})
    return warnings


def parse_key_values(values: list[str], hint: str) -> dict[str, str]:
    parsed = {}
    for item in values:
        if "=" not in item:
            raise InvalidInput("Values must be key=value pairs.", {"value": item}, hint)
        key, value = item.split("=", 1)
        parsed[key] = value
    return parsed


def parse_csv_values(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


def parse_numeric_range(value: str, dim: str) -> tuple[float, float]:
    if ":" not in value:
        raise InvalidInput("Continuous ranges must use A:B.", {"dimension": dim, "range": value})
    start_raw, end_raw = value.split(":", 1)
    try:
        start = float(start_raw)
        end = float(end_raw)
    except ValueError as exc:
        raise InvalidInput("Continuous range endpoints must be numeric.", {"dimension": dim, "range": value}) from exc
    if start == end:
        raise InvalidInput("Continuous range endpoints must differ.", {"dimension": dim, "range": value})
    return start, end


def continuous_candidates(dim: dict) -> list[float]:
    if dim.get("candidate_values"):
        return [float(value) for value in dim["candidate_values"]]
    start, end = parse_numeric_range(dim["range"], dim["name"])
    count = int(dim.get("grid_count") or 5)
    if count < 2:
        raise InvalidInput("Continuous dimensions require grid-count >= 2.", {"dimension": dim["name"], "grid_count": count})
    step = (end - start) / (count - 1)
    return [round(start + step * idx, 10) for idx in range(count)]


def normalized_match(left: object, right: object) -> bool:
    if left == right:
        return True
    return str(left) == str(right)


def violates_prohibition(combo: dict, prohibition: dict) -> bool:
    conditions = prohibition.get("when", {})
    return bool(conditions) and all(normalized_match(combo.get(key), value) for key, value in conditions.items())


def require_force(force: bool, action: str) -> None:
    if not force:
        raise InvalidInput(f"{action} requires --force.", {"force": force}, "Pass --force only after confirming this tombstone operation is intended.")


def _init_directory_warnings(root: Path) -> list[dict]:
    warnings = []
    if not root.exists():
        return warnings
    code_suffixes = {".py", ".js", ".ts", ".tsx", ".jsx", ".go", ".rs", ".rb", ".java", ".c", ".cpp", ".h", ".sh"}
    code_files = []
    for entry in root.iterdir():
        if entry.name.startswith(".") or entry.name == "__pycache__":
            continue
        if entry.is_file() and entry.suffix in code_suffixes:
            code_files.append(entry.name)
    if code_files:
        warnings.append({
            "code": "INIT_IN_CODE_DIR",
            "message": f"Directory contains source files ({len(code_files)} found); `.green` will be created here anyway.",
            "hint": "If this is the wrong place, `rm -rf .green` and re-run `green init` in a trial-run subdirectory.",
            "sample_files": sorted(code_files)[:5],
        })
    return warnings


@app.command("init")
def init(
    ctx: typer.Context,
    directory: Path | None = typer.Argument(None),
    study_type: str = typer.Option("generic-conjoint", "--type"),
    description: str | None = typer.Option(None, "--description", help="One-line description of the study subject (used in fielding prompts)."),
) -> None:
    opts = ctx_opts(ctx)
    root = (directory or opts.project_dir or Path.cwd()).resolve()
    store = Store(root)
    try:
        warnings = _init_directory_warnings(root)
        project = store.init(study_type, description=description)
        finish(
            "green init",
            store.root,
            {"project": project},
            artifacts={"project": str(store.path("project.json"))},
            warnings=warnings,
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
            human_text=f"Initialized green project at {store.root}",
        )
    except Exception as exc:
        fail("green init", root, exc, opts.human)


@project_app.command("describe")
def project_describe(
    ctx: typer.Context,
    description: str = typer.Argument(..., help="One-line description of the study subject."),
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        project_path = store.path("project.json")
        project = store.project()
        previous = project.get("description")
        project["description"] = description
        write_json(project_path, project)
        event = store.append_event("green project describe", "project.described", {"description": description, "previous": previous})
        finish(
            "green project describe",
            store.root,
            {"event": event, "project": project},
            artifacts={"project": str(project_path)},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green project describe", None, exc, opts.human)


@project_app.command("show")
def project_show(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        finish("green project show", store.root, {"project": store.project()}, human=opts.human)
    except Exception as exc:
        fail("green project show", None, exc, opts.human)


@app.command("status")
def status(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        state = store.state()
        ps = phase_state(store)
        finish(
            "green status",
            store.root,
            {"workflow": ps, "state": state},
            next_steps=ps["recommended_next_steps"],
            human=opts.human,
            human_text=f"Phase: {ps['phase']}",
        )
    except Exception as exc:
        fail("green status", None, exc, opts.human)


@app.command("guide")
def guide(ctx: typer.Context) -> None:
    """Return the authoritative agent workflow contract and current state."""
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx, require=False)
        workflow = phase_state(store)
        finish(
            "green guide",
            store.root if store else None,
            {
                "authority": "Run `green next` after every completed stage and follow its returned action.",
                "agent_contract": {
                    "output": "Exactly one schema-versioned JSON envelope is written to stdout unless --human is used.",
                    "state": "Durable project state and provenance live under .green/.",
                    "execution_boundary": "Green builds and validates fielding jobs; external model execution requires an inspectable plan and user approval.",
                    "resume": "After external execution, import the declared result artifact and run green next again.",
                },
                "workflow": workflow,
                "documentation": {"tutorial": "docs/index.html", "topics_command": "green docs list"},
            },
            next_steps=workflow["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green guide", None, exc, opts.human)


@app.command("next")
def next_command(ctx: typer.Context) -> None:
    """Return the single state-aware action an agent should take next."""
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx, require=False)
        workflow = phase_state(store)
        actions = workflow["recommended_next_steps"]
        finish(
            "green next",
            store.root if store else None,
            {"phase": workflow["phase"], "blockers": workflow.get("blockers", []), "recommended": actions[0] if actions else None, "action": actions[0] if actions else None, "checklist": workflow["checklist"]},
            next_steps=actions[:1],
            human=opts.human,
        )
    except Exception as exc:
        fail("green next", None, exc, opts.human)


@app.command("show")
def show(ctx: typer.Context, name: str | None = typer.Argument(None), at: str | None = typer.Option(None, "--at")) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        seq = parse_seq_ref(at)
        state = store.state(until_seq=seq)
        data = {"state": state, "as_of": seq}
        if name:
            data = {"entity": find_entity(state, name), "as_of": seq}
        finish("green show", store.root, data, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green show", None, exc, opts.human)


@app.command("validate")
def validate(ctx: typer.Context, require_report: list[str] = typer.Option(None, "--require-report")) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        chain_issues = store.validate_event_chain()
        definition_issues = store.validate_definition()
        artifact_issues, artifact_warnings = validate_artifact_events(store)
        design_identifiability_checks = {}
        design_identifiability_issues = []
        if store.project()["study_type"] == "generic-conjoint":
            for design_name in store.state().get("designs", {}):
                diagnostics = design_identifiability_for(store, design_name)
                design_identifiability_checks[design_name] = diagnostics
                design_identifiability_issues.extend({**issue, "design": design_name} for issue in diagnostics["blocking_issues"])
        report_check = report_inventory(store, required=require_report or []) if require_report else None
        report_issues = report_check["issues"] if report_check else []
        issues = chain_issues + definition_issues + artifact_issues + design_identifiability_issues + report_issues
        warnings = []
        for name, design in store.state()["designs"].items():
            meta_path = store.root / design["path"] / "meta.json"
            if not meta_path.exists():
                warnings.append({"code": "MISSING_DESIGN_META", "message": f"Missing meta for design {name}."})
        warnings.extend(artifact_warnings)
        if design_identifiability_issues:
            raise ValidationFailed(
                "One or more designs are not identifiable.",
                {"designs": design_identifiability_checks, "blocking_issues": design_identifiability_issues},
                "Regenerate choice sets before fielding or estimation.",
            )
        if report_issues:
            raise ValidationFailed(
                "Required report verification failed.",
                {"reports": report_check, "issues": report_issues},
                "Run `green report list`, regenerate missing or stale reports, and retry validation.",
            )
        finish(
            "green validate",
            store.root,
            {
                "valid": not issues,
                "issues": issues,
                "checks": {
                    "event_chain": {"valid": not chain_issues, "issues": chain_issues},
                    "definition": {"valid": not definition_issues, "issues": definition_issues},
                    "artifacts": {"valid": not artifact_issues, "issues": artifact_issues},
                    "design_identifiability": {"valid": not design_identifiability_issues, "issues": design_identifiability_issues, "designs": design_identifiability_checks},
                    "reports": report_check or {"valid": True, "issues": [], "required": []},
                },
            },
            warnings=warnings,
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green validate", None, exc, opts.human)


@workflow_app.command("phase")
def workflow_phase(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx, require=False)
        data = phase_state(store)
        finish("green workflow phase", store.root if store else None, data, next_steps=data["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green workflow phase", None, exc, opts.human)


@workflow_app.command("checklist")
def workflow_checklist(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx, require=False)
        data = phase_state(store)
        finish("green workflow checklist", store.root if store else None, {"checklist": data["checklist"], "phase": data["phase"]}, next_steps=data["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green workflow checklist", None, exc, opts.human)


@dimension_app.command("add")
def dimension_add(
    ctx: typer.Context,
    name: str,
    dim_type: str = typer.Option(..., "--type"),
    ordered: bool = typer.Option(False, "--ordered"),
    role: str | None = typer.Option(None, "--role"),
    range_: str | None = typer.Option(None, "--range"),
    unit: str | None = typer.Option(None, "--unit"),
    utility: str | None = typer.Option(None, "--utility"),
    candidate_values: str | None = typer.Option(None, "--candidate-values"),
    grid_count: int | None = typer.Option(None, "--grid-count"),
    label: str | None = typer.Option(None, "--label", help="Human-readable display label used in fielding prompts."),
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        validate_name(name, "dimension")
        state = store.state()
        if name in state["dimensions"]:
            raise AlreadyExists("dimension", name)
        if dim_type not in {"categorical", "continuous"}:
            raise InvalidInput("Dimension type must be categorical or continuous.", {"type": dim_type})
        if dim_type == "continuous" and not range_:
            raise InvalidInput("Continuous dimensions require --range A:B.", {"dimension": name})
        if utility and utility not in {"linear", "partworth"}:
            raise InvalidInput("Utility must be linear or partworth.", {"utility": utility})
        if range_:
            parse_numeric_range(range_, name)
        payload = {"name": name, "type": dim_type, "ordered": ordered}
        if role:
            payload["role"] = role
        if range_:
            payload["range"] = range_
        if unit:
            payload["unit"] = unit
        if utility:
            payload["utility"] = utility
        if candidate_values:
            payload["candidate_values"] = parse_csv_values(candidate_values)
        if grid_count is not None:
            if grid_count < 2:
                raise InvalidInput("--grid-count must be at least 2.", {"grid_count": grid_count})
            payload["grid_count"] = grid_count
        if label:
            payload["label"] = label
        event = store.append_event(f"green dimension add {name}", "dimension.added", payload)
        finish("green dimension add", store.root, {"event": event, "dimension": payload}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green dimension add", None, exc, opts.human)


@dimension_app.command("list")
def dimension_list(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        finish("green dimension list", store.root, {"dimensions": store.state()["dimensions"]}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green dimension list", None, exc, opts.human)


@dimension_app.command("label")
def dimension_label(
    ctx: typer.Context,
    name: str,
    label: str = typer.Argument(..., help="Human-readable label used in fielding prompts."),
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        dimension = store.require_dimension(name)
        previous = dimension.get("label")
        event = store.append_event(
            f"green dimension label {name}",
            "dimension.labeled",
            {"name": name, "label": label, "previous": previous},
        )
        finish(
            "green dimension label",
            store.root,
            {"event": event, "dimension": name, "label": label},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green dimension label", None, exc, opts.human)


@level_app.command("label")
def level_label(
    ctx: typer.Context,
    dim: str,
    level: str,
    label: str = typer.Argument(..., help="Human-readable label for this level."),
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        dimension = store.require_dimension(dim)
        if level not in dimension.get("levels", []):
            raise NotFound("level", level)
        previous = dimension.get("level_labels", {}).get(str(level))
        event = store.append_event(
            f"green level label {dim} {level}",
            "level.labeled",
            {"dimension": dim, "level": level, "label": label, "previous": previous},
        )
        finish(
            "green level label",
            store.root,
            {"event": event, "dimension": dim, "level": level, "label": label},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green level label", None, exc, opts.human)


@dimension_app.command("set-ordered")
def dimension_set_ordered(
    ctx: typer.Context,
    name: str,
    ordered: bool = typer.Option(True, "--ordered/--unordered", help="Whether levels have a meaningful order."),
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        dimension = store.require_dimension(name)
        if dimension.get("type") != "categorical":
            raise InvalidInput("Only categorical dimensions have an order setting.", {"dimension": name, "type": dimension.get("type")})
        previous = bool(dimension.get("ordered"))
        if previous == ordered:
            finish(
                "green dimension set-ordered",
                store.root,
                {"dimension": name, "ordered": ordered},
                warnings=[{"code": "NO_OP", "message": f"Dimension '{name}' is already ordered={ordered}."}],
                next_steps=phase_state(store)["recommended_next_steps"],
                human=opts.human,
            )
            return
        event = store.append_event(
            f"green dimension set-ordered {name}",
            "dimension.ordered.set",
            {"name": name, "ordered": ordered, "previous": previous},
        )
        finish(
            "green dimension set-ordered",
            store.root,
            {"event": event, "dimension": name, "ordered": ordered},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green dimension set-ordered", None, exc, opts.human)


@dimension_app.command("remove")
def dimension_remove(ctx: typer.Context, name: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        previous = store.require_dimension(name)
        event = store.append_event("green dimension remove", "dimension.removed", {"name": name, "previous": previous})
        finish("green dimension remove", store.root, {"event": event, "removed": name}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green dimension remove", None, exc, opts.human)


@level_app.command("add")
def level_add(ctx: typer.Context, dim: str, levels: list[str]) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        dimension = store.require_dimension(dim)
        event_type = "level.added"
        if dimension.get("type") == "continuous":
            if dimension.get("utility") != "partworth":
                raise InvalidInput("`level add` is valid for continuous dimensions only when --utility partworth.", {"dimension": dim})
            event_type = "level.added"
        events = []
        warnings = []
        existing = set(dimension.get("levels", []))
        for level in levels:
            if level in existing:
                warnings.append({"code": "NO_OP", "message": f"Level already exists: {level}"})
                continue
            events.append(store.append_event(f"green level add {dim} {level}", event_type, {"dimension": dim, "level": level}))
            existing.add(level)
        finish("green level add", store.root, {"events": events}, warnings=warnings, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green level add", None, exc, opts.human)


@level_app.command("remove")
def level_remove(ctx: typer.Context, dim: str, level: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        dimension = store.require_dimension(dim)
        if level not in dimension.get("levels", []):
            raise NotFound("level", level)
        event = store.append_event("green level remove", "level.removed", {"dimension": dim, "level": level})
        finish("green level remove", store.root, {"event": event, "dimension": dim, "removed": level}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green level remove", None, exc, opts.human)


@level_app.command("rename")
def level_rename(ctx: typer.Context, dim: str, from_level: str, to_level: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        dimension = store.require_dimension(dim)
        levels = dimension.get("levels", [])
        if from_level not in levels:
            raise NotFound("level", from_level)
        if to_level in levels:
            raise AlreadyExists("level", to_level)
        event = store.append_event("green level rename", "level.renamed", {"dimension": dim, "from": from_level, "to": to_level})
        finish("green level rename", store.root, {"event": event, "dimension": dim, "from": from_level, "to": to_level}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green level rename", None, exc, opts.human)


@level_app.command("list")
def level_list(ctx: typer.Context, dim: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        dimension = store.require_dimension(dim)
        finish("green level list", store.root, {"dimension": dim, "levels": dimension.get("levels", [])}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green level list", None, exc, opts.human)


@option_app.command("none")
def option_none(ctx: typer.Context, enable: bool = typer.Option(False, "--enable"), disable: bool = typer.Option(False, "--disable")) -> None:
    opts = ctx_opts(ctx)
    try:
        if enable == disable:
            raise InvalidInput("Specify exactly one of --enable or --disable.", {"enable": enable, "disable": disable})
        store = store_from_ctx(ctx)
        state = store.state()
        enabled = enable and not disable
        previous = bool(state.get("option_none"))
        if previous == enabled:
            finish("green option none", store.root, {"enabled": enabled}, warnings=[{"code": "NO_OP", "message": "Option-none setting is already in the requested state."}], next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
            return
        event = store.append_event("green option none", "option.none.set", {"enabled": enabled, "previous": previous})
        finish("green option none", store.root, {"event": event, "enabled": enabled}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green option none", None, exc, opts.human)


@prohibit_app.command("add")
def prohibit_add(ctx: typer.Context, when: list[str] = typer.Option(..., "--when")) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        parsed = parse_key_values(when, "Use --when key=value for each condition.")
        state = store.state()
        for key in parsed:
            if key not in state["dimensions"]:
                raise NotFound("dimension", key)
        next_id = f"p{len(state.get('prohibitions', {})) + 1:03d}"
        event = store.append_event("green prohibit add", "prohibition.added", {"id": next_id, "when": parsed})
        finish("green prohibit add", store.root, {"event": event, "prohibition": {"id": next_id, "when": parsed}}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green prohibit add", None, exc, opts.human)


@prohibit_app.command("list")
def prohibit_list(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        prohibitions = sorted(store.state().get("prohibitions", {}).values(), key=lambda item: item["id"])
        finish("green prohibit list", store.root, {"prohibitions": prohibitions}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green prohibit list", None, exc, opts.human)


@prohibit_app.command("remove")
def prohibit_remove(ctx: typer.Context, prohibition_id: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        state = store.state()
        if prohibition_id not in state.get("prohibitions", {}):
            raise NotFound("prohibition", prohibition_id)
        previous = state["prohibitions"][prohibition_id]
        event = store.append_event("green prohibit remove", "prohibition.removed", {"id": prohibition_id, "previous": previous})
        finish("green prohibit remove", store.root, {"event": event, "removed": prohibition_id}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green prohibit remove", None, exc, opts.human)


@constraint_app.command("add")
def constraint_add(ctx: typer.Context, dim: str, monotone: str = typer.Option(..., "--monotone")) -> None:
    opts = ctx_opts(ctx)
    try:
        if monotone not in {"increasing", "decreasing"}:
            raise InvalidInput("--monotone must be increasing or decreasing.", {"monotone": monotone})
        store = store_from_ctx(ctx)
        dimension = store.require_dimension(dim)
        if dimension.get("type") != "continuous" and not dimension.get("ordered"):
            raise InvalidInput("Monotone constraints require a continuous or ordered categorical dimension.", {"dimension": dim})
        previous = store.state().get("constraints", {}).get(dim)
        event = store.append_event("green constraint add", "constraint.added", {"dimension": dim, "kind": monotone, "previous": previous})
        finish("green constraint add", store.root, {"event": event, "constraint": {"dimension": dim, "kind": monotone}}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green constraint add", None, exc, opts.human)


@constraint_app.command("list")
def constraint_list(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        constraints = sorted(store.state().get("constraints", {}).values(), key=lambda item: item["dimension"])
        finish("green constraint list", store.root, {"constraints": constraints}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green constraint list", None, exc, opts.human)


@constraint_app.command("remove")
def constraint_remove(ctx: typer.Context, dim: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        previous = store.state().get("constraints", {}).get(dim)
        if not previous:
            raise NotFound("constraint", dim)
        event = store.append_event("green constraint remove", "constraint.removed", {"dimension": dim, "previous": previous})
        finish("green constraint remove", store.root, {"event": event, "removed": dim}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green constraint remove", None, exc, opts.human)


@interaction_app.command("add")
def interaction_add(ctx: typer.Context, dim_a: str, dim_b: str) -> None:
    opts = ctx_opts(ctx)
    try:
        if dim_a == dim_b:
            raise InvalidInput("Interaction dimensions must differ.", {"dimensions": [dim_a, dim_b]})
        store = store_from_ctx(ctx)
        store.require_dimension(dim_a)
        store.require_dimension(dim_b)
        dims = sorted([dim_a, dim_b])
        key = ":".join(dims)
        if key in store.state().get("interactions", {}):
            raise AlreadyExists("interaction", key)
        event = store.append_event("green interaction add", "interaction.added", {"dimensions": dims})
        finish("green interaction add", store.root, {"event": event, "interaction": {"dimensions": dims}}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green interaction add", None, exc, opts.human)


@interaction_app.command("list")
def interaction_list(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        interactions = sorted(store.state().get("interactions", {}).values(), key=lambda item: item["dimensions"])
        finish("green interaction list", store.root, {"interactions": interactions}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green interaction list", None, exc, opts.human)


@interaction_app.command("remove")
def interaction_remove(ctx: typer.Context, dim_a: str, dim_b: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        dims = sorted([dim_a, dim_b])
        key = ":".join(dims)
        previous = store.state().get("interactions", {}).get(key)
        if not previous:
            raise NotFound("interaction", key)
        event = store.append_event("green interaction remove", "interaction.removed", {"dimensions": dims, "previous": previous})
        finish("green interaction remove", store.root, {"event": event, "removed": previous}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green interaction remove", None, exc, opts.human)


@reference_levels_app.command("set")
def reference_levels_set(ctx: typer.Context, dim: str, values: list[str]) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        dimension = store.require_dimension(dim)
        available = {str(level) for level in dimension.get("levels", [])}
        for value in values:
            if available and str(value) not in available:
                raise NotFound("level", value)
        previous = store.state().get("reference_levels", {}).get(dim)
        event = store.append_event("green reference-levels set", "reference-levels.set", {"dimension": dim, "values": values, "previous": previous})
        finish("green reference-levels set", store.root, {"event": event, "dimension": dim, "values": values}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green reference-levels set", None, exc, opts.human)


def require_agent_list_state(store: Store, name: str) -> dict:
    state = store.state()
    if name not in state["agent_lists"]:
        raise NotFound("agent-list", name)
    return state["agent_lists"][name]


def agent_list_definition(agent_list: dict) -> dict:
    agents = []
    for persona, record in sorted(agent_list.get("agents", {}).items()):
        if isinstance(record, dict) and ("id" in record or "traits" in record):
            short_id = record.get("id") or persona
            traits = dict(record.get("traits") or {})
        else:
            short_id = persona
            traits = dict(record or {})
        traits.pop("persona", None)
        agents.append({"id": short_id, "persona": persona, "traits": traits})
    return {"name": agent_list["name"], "agents": agents}


def require_maxdiff(store: Store) -> None:
    if store.project()["study_type"] not in {"maxdiff", "turf"}:
        raise ValidationFailed("Item commands require a MaxDiff or TURF study.", {"study_type": store.project()["study_type"]}, "Initialize with `green init --type maxdiff` or `--type turf`.")


@product_app.command("describe")
def product_describe(ctx: typer.Context, name: str, description: str = typer.Option(..., "--description"), unit: str | None = typer.Option(None, "--unit")) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx); study_type = store.project()["study_type"]
        if study_type not in {"gabor-granger", "van-westendorp", "kano"}:
            raise ValidationFailed("Product commands require a pricing or Kano study.", {"study_type": study_type})
        validate_name(name, "product")
        event = store.append_event("green product describe", "product.described", {"name": name, "description": description, "unit": unit or "USD"})
        finish("green product describe", store.root, {"product": event["payload"], "event": event}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc: fail("green product describe", None, exc, opts.human)


@product_app.command("show")
def product_show(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        product = store.state().get("product")
        if not product:
            raise NotFound("product", "current")
        finish("green product show", store.root, {"product": product, "study_context": store.project().get("description")}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green product show", None, exc, opts.human)


@price_point_app.command("add")
def price_point_add(ctx: typer.Context, prices: list[float] = typer.Argument(...)) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        if store.project()["study_type"] != "gabor-granger": raise ValidationFailed("Price points require a Gabor-Granger study.", {})
        if any(price <= 0 for price in prices): raise InvalidInput("Price points must be positive.", {"prices": prices})
        for price in prices: store.append_event("green price-point add", "price-point.added", {"price": float(price)})
        finish("green price-point add", store.root, {"price_points": store.state()["price_points"]}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc: fail("green price-point add", None, exc, opts.human)


@price_point_app.command("list")
def price_point_list(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx); finish("green price-point list", store.root, {"price_points": store.state()["price_points"]}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc: fail("green price-point list", None, exc, opts.human)


@feature_app.command("add")
def feature_add(ctx: typer.Context, feature_id: str, label: str = typer.Option(..., "--label"), description: str | None = typer.Option(None, "--description")) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        if store.project()["study_type"] != "kano": raise ValidationFailed("Feature commands require a Kano study.", {})
        validate_name(feature_id, "feature")
        if feature_id in store.state()["features"]: raise AlreadyExists("feature", feature_id)
        event = store.append_event("green feature add", "feature.added", {"id": feature_id, "label": label, "description": description})
        finish("green feature add", store.root, {"feature": event["payload"]}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc: fail("green feature add", None, exc, opts.human)


@feature_app.command("list")
def feature_list(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx); finish("green feature list", store.root, {"features": list(store.state()["features"].values())}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc: fail("green feature list", None, exc, opts.human)


@item_app.command("add")
def item_add(
    ctx: typer.Context,
    list_name: str,
    items: list[str] = typer.Argument(...),
    label: list[str] = typer.Option(None, "--label", help="Optional item_id=Display label."),
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        require_maxdiff(store)
        labels = parse_key_values(label or [], "Use --label item_id='Display label'.")
        existing = store.state().get("item_lists", {}).get(list_name, {})
        duplicates = [item for item in items if item in existing]
        if duplicates:
            raise AlreadyExists("item", duplicates[0])
        events = [store.append_event("green item add", "item.added", {"list": list_name, "item": item, "label": labels.get(item) or item}) for item in items]
        finish("green item add", store.root, {"list": list_name, "items": list(store.state()["item_lists"][list_name].values()), "events": events}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green item add", None, exc, opts.human)


@item_app.command("remove")
def item_remove(ctx: typer.Context, list_name: str, item: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        require_maxdiff(store)
        existing = store.state().get("item_lists", {}).get(list_name, {})
        if item not in existing:
            raise NotFound("item", item)
        event = store.append_event("green item remove", "item.removed", {"list": list_name, "item": item, "previous": existing[item]})
        finish("green item remove", store.root, {"event": event}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green item remove", None, exc, opts.human)


@item_app.command("list")
def item_list(ctx: typer.Context, list_name: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        require_maxdiff(store)
        items = list(store.state().get("item_lists", {}).get(list_name, {}).values())
        finish("green item list", store.root, {"list": list_name, "items": items, "count": len(items)}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green item list", None, exc, opts.human)


def _next_agent_id(agent_list: dict) -> str:
    count = len(agent_list.get("agents", {}))
    return f"r{count + 1:03d}"


@agent_list_app.command("create")
def agent_list_create(ctx: typer.Context, name: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        validate_name(name, "agent-list")
        if name in store.state()["agent_lists"]:
            raise AlreadyExists("agent-list", name)
        rel_dir = Path(".green") / "agents" / name
        abs_dir = store.root / rel_dir
        abs_dir.mkdir(parents=True, exist_ok=True)
        definition = {"name": name, "agents": []}
        write_json(abs_dir / "definition.json", definition)
        event = store.append_event("green agent-list create", "agent-list.created", {"name": name})
        finish("green agent-list create", store.root, {"agent_list": definition, "event": event}, artifacts={"agent_list": str(abs_dir / "definition.json")}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green agent-list create", None, exc, opts.human)


@agent_list_app.command("list")
def agent_list_list(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        lists = [agent_list_definition(value) for value in store.state()["agent_lists"].values()]
        finish("green agent-list list", store.root, {"agent_lists": lists}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green agent-list list", None, exc, opts.human)


@agent_list_app.command("show")
def agent_list_show(ctx: typer.Context, name: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        finish("green agent-list show", store.root, {"agent_list": agent_list_definition(require_agent_list_state(store, name))}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green agent-list show", None, exc, opts.human)


@agent_list_app.command("clone")
def agent_list_clone(ctx: typer.Context, from_name: str, to_name: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        source = require_agent_list_state(store, from_name)
        validate_name(to_name, "agent-list")
        if to_name in store.state()["agent_lists"]:
            raise AlreadyExists("agent-list", to_name)
        event = store.append_event("green agent-list clone", "agent-list.cloned", {"from": from_name, "to": to_name, "agents": source.get("agents", {})})
        rel_dir = Path(".green") / "agents" / to_name
        write_json(store.root / rel_dir / "definition.json", agent_list_definition(require_agent_list_state(store, to_name)))
        finish("green agent-list clone", store.root, {"event": event, "agent_list": agent_list_definition(require_agent_list_state(store, to_name))}, artifacts={"agent_list": str(store.root / rel_dir / "definition.json")}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green agent-list clone", None, exc, opts.human)


@agent_list_app.command("delete")
def agent_list_delete(ctx: typer.Context, name: str, force: bool = typer.Option(False, "--force")) -> None:
    opts = ctx_opts(ctx)
    try:
        require_force(force, "Deleting an agent list")
        store = store_from_ctx(ctx)
        previous = require_agent_list_state(store, name)
        event = store.append_event("green agent-list delete", "agent-list.deleted", {"name": name, "previous": previous})
        finish("green agent-list delete", store.root, {"event": event, "deleted": name}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green agent-list delete", None, exc, opts.human)


@agent_list_app.command("import")
def agent_list_import(ctx: typer.Context, name: str, from_json: Path = typer.Option(..., "--from-json")) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        validate_name(name, "agent-list")
        if name in store.state()["agent_lists"]:
            raise AlreadyExists("agent-list", name)
        try:
            raw = json.loads(from_json.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise InvalidInput("AgentList import must be a readable JSON list.", {"path": str(from_json), "detail": str(exc)}) from exc
        if not isinstance(raw, list) or any(not isinstance(item, dict) or not item.get("persona") for item in raw):
            raise InvalidInput("AgentList import must contain a list of {persona, id?, traits?} objects.", {"path": str(from_json)})
        store.append_event("green agent-list import", "agent-list.created", {"name": name})
        seen_personas, seen_ids = set(), set()
        for index, item in enumerate(raw, 1):
            persona = str(item["persona"])
            agent_id = str(item.get("id") or f"r{index:03d}")
            if persona in seen_personas or agent_id in seen_ids:
                raise InvalidInput("Imported personas and agent ids must be unique.", {"persona": persona, "id": agent_id})
            seen_personas.add(persona); seen_ids.add(agent_id)
            traits = dict(item.get("traits") or {}); traits.pop("persona", None)
            store.append_event("green agent-list import", "agent.added", {"list": name, "persona": persona, "id": agent_id, "traits": traits})
        definition = agent_list_definition(require_agent_list_state(store, name))
        rel_dir = Path(".green") / "agents" / name
        write_json(store.root / rel_dir / "definition.json", definition)
        finish("green agent-list import", store.root, {"agent_list": definition, "n_imported": len(raw), "source": str(from_json)}, artifacts={"agent_list": str(store.root / rel_dir / "definition.json")}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green agent-list import", None, exc, opts.human)


@defaults_app.command("show")
def defaults_show(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    finish("green defaults show", None, {"defaults": {name: item["value"] for name, item in METHOD_DEFAULTS.items()}, "config": str(opts.config) if opts.config else None}, human=opts.human)


@defaults_app.command("explain")
def defaults_explain(ctx: typer.Context, name: str) -> None:
    opts = ctx_opts(ctx)
    try:
        if name not in METHOD_DEFAULTS:
            raise NotFound("default", name)
        finish("green defaults explain", None, {"name": name, **METHOD_DEFAULTS[name]}, human=opts.human)
    except Exception as exc:
        fail("green defaults explain", None, exc, opts.human)


@agent_app.command("add")
def agent_add(
    ctx: typer.Context,
    list_name: str,
    persona: str = typer.Option(..., "--persona"),
    traits: list[str] = typer.Option(None, "--trait"),
    agent_id: str | None = typer.Option(None, "--id", help="Short respondent id (default: auto r001, r002, …)."),
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        agent_list = require_agent_list_state(store, list_name)
        if persona in agent_list["agents"]:
            raise AlreadyExists("agent", persona)
        parsed_traits = {}
        for item in traits or []:
            if "=" not in item:
                raise InvalidInput("Agent traits must be key=value pairs.", {"trait": item}, "Use e.g. --trait segment=budget.")
            key, value = item.split("=", 1)
            parsed_traits[key] = value
        parsed_traits.pop("persona", None)
        short_id = agent_id or _next_agent_id(agent_list)
        store.append_event("green agent add", "agent.added", {"list": list_name, "persona": persona, "id": short_id, "traits": parsed_traits})
        updated = agent_list_definition(require_agent_list_state(store, list_name))
        rel_dir = Path(".green") / "agents" / list_name
        write_json(store.root / rel_dir / "definition.json", updated)
        finish("green agent add", store.root, {"agent_list": updated}, artifacts={"agent_list": str(store.root / rel_dir / "definition.json")}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green agent add", None, exc, opts.human)


@agent_app.command("add-batch")
def agent_add_batch(
    ctx: typer.Context,
    list_name: str,
    from_json: Path = typer.Option(..., "--from-json", help="Path to a JSON file containing a list of {persona, traits}."),
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        agent_list = require_agent_list_state(store, list_name)
        try:
            raw = json.loads(from_json.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise InvalidInput(f"File not found: {from_json}", {"path": str(from_json)}) from exc
        except json.JSONDecodeError as exc:
            raise InvalidInput(f"File is not valid JSON: {from_json}", {"path": str(from_json), "detail": str(exc)}) from exc
        if not isinstance(raw, list):
            raise InvalidInput("Batch file must be a JSON list of agents.", {"path": str(from_json)}, 'Each item should be {"persona": "...", "traits": {"key": "value"}}.')
        added = []
        warnings = []
        for index, item in enumerate(raw):
            if not isinstance(item, dict) or "persona" not in item:
                raise InvalidInput(f"Batch entry #{index} is missing 'persona'.", {"index": index, "item": item})
            persona = str(item["persona"])
            traits = dict(item.get("traits") or {})
            traits.pop("persona", None)
            if persona in agent_list["agents"]:
                warnings.append({"code": "NO_OP", "message": f"Agent already exists: {persona}", "index": index})
                continue
            short_id = str(item.get("id") or _next_agent_id(agent_list))
            store.append_event("green agent add-batch", "agent.added", {"list": list_name, "persona": persona, "id": short_id, "traits": traits})
            agent_list["agents"][persona] = {"id": short_id, "traits": traits}
            added.append({"id": short_id, "persona": persona})
        updated = agent_list_definition(require_agent_list_state(store, list_name))
        rel_dir = Path(".green") / "agents" / list_name
        write_json(store.root / rel_dir / "definition.json", updated)
        finish(
            "green agent add-batch",
            store.root,
            {"agent_list": updated, "added": added, "n_added": len(added)},
            artifacts={"agent_list": str(store.root / rel_dir / "definition.json")},
            warnings=warnings,
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green agent add-batch", None, exc, opts.human)


@agent_app.command("remove")
def agent_remove(ctx: typer.Context, list_name: str, persona: str = typer.Option(..., "--persona")) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        agent_list = require_agent_list_state(store, list_name)
        if persona not in agent_list["agents"]:
            raise NotFound("agent", persona)
        previous = agent_list["agents"][persona]
        store.append_event("green agent remove", "agent.removed", {"list": list_name, "persona": persona, "previous": previous})
        updated = agent_list_definition(require_agent_list_state(store, list_name))
        rel_dir = Path(".green") / "agents" / list_name
        write_json(store.root / rel_dir / "definition.json", updated)
        finish("green agent remove", store.root, {"agent_list": updated}, artifacts={"agent_list": str(store.root / rel_dir / "definition.json")}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green agent remove", None, exc, opts.human)


def _partition_profiles(combos: list[dict], alternatives: int, seed: int) -> list[list[dict]]:
    """Deterministically search for choice sets with broad within-task variation."""
    if not combos:
        return []
    names = list(combos[0])
    attempts = 256 if len(combos) <= 100 else 48
    best_groups = None
    best_score = None
    for attempt in range(attempts):
        shuffled = combos[:]
        random.Random(seed + attempt * 104729).shuffle(shuffled)
        groups = [shuffled[index : index + alternatives] for index in range(0, len(shuffled), alternatives)]
        if groups and len(groups[-1]) < alternatives:
            used = {tuple(sorted(item.items())) for item in groups[-1]}
            fillers = [item for item in shuffled if tuple(sorted(item.items())) not in used]
            groups[-1].extend(fillers[: alternatives - len(groups[-1])])
        varying_counts = [sum(len({str(row.get(name)) for row in group}) > 1 for name in names) for group in groups]
        distinct_contrasts = sum(sum(len({str(row.get(name)) for row in group}) - 1 for name in names) for group in groups)
        duplicate_penalty = sum(len(group) - len({tuple(sorted(row.items())) for row in group}) for group in groups)
        score = (min(varying_counts, default=0), sum(varying_counts), distinct_contrasts, -duplicate_penalty)
        if best_score is None or score > best_score:
            best_score = score
            best_groups = groups
    return best_groups or []


def candidate_profiles(state: dict) -> list[dict]:
    dims = list(state["dimensions"].values())
    names = [dim["name"] for dim in dims]
    candidate_sets = []
    for dim in dims:
        if dim.get("type") == "continuous":
            if dim.get("levels"):
                candidate_sets.append([float(value) for value in dim.get("levels", [])])
            else:
                candidate_sets.append(continuous_candidates(dim))
        else:
            candidate_sets.append(dim.get("levels", []))
    prohibitions = list(state.get("prohibitions", {}).values())
    return [
        combo for combo in (dict(zip(names, values)) for values in itertools.product(*candidate_sets))
        if not any(violates_prohibition(combo, prohibition) for prohibition in prohibitions)
    ]


def build_design_rows(state: dict, alternatives: int, versions: int, tasks_per_respondent: int | None = None, seed: int | None = None) -> tuple[list[dict], dict]:
    dims = list(state["dimensions"].values())
    names = [dim["name"] for dim in dims]
    combos = candidate_profiles(state)
    full_factorial_tasks = max(1, (len(combos) + alternatives - 1) // alternatives) if combos else 0
    info = {"full_factorial_tasks": full_factorial_tasks, "profiles_available": len(combos)}
    if not combos:
        info["actual_tasks_per_respondent"] = 0
        return [], info
    if tasks_per_respondent is not None and tasks_per_respondent > 0 and tasks_per_respondent < full_factorial_tasks:
        rng = random.Random(seed if seed is not None else 0)
        shuffled = combos[:]
        rng.shuffle(shuffled)
        keep = tasks_per_respondent * alternatives
        combos = shuffled[:keep]
        info["sampled"] = True
        info["sampled_seed"] = seed
    task_count = max(1, (len(combos) + alternatives - 1) // alternatives)
    info["actual_tasks_per_respondent"] = task_count
    rows = []
    for version in range(1, versions + 1):
        groups = _partition_profiles(combos, alternatives, (seed or 0) + version * 1009)
        profile_seq = 0
        for task_id, group in enumerate(groups, start=1):
            for alt, combo in enumerate(group, start=1):
                rows.append({
                    "design_id": "main",
                    "version": version,
                    "task_id": task_id,
                    "alternative_id": alt,
                    "profile_id": f"p{profile_seq + 1:04d}",
                    "is_none": False,
                    **combo,
                })
                profile_seq += 1
            if state.get("option_none"):
                rows.append({
                    "design_id": "main",
                    "version": version,
                    "task_id": task_id,
                    "alternative_id": alternatives + 1,
                    "profile_id": f"none_v{version}_t{task_id}",
                    "is_none": True,
                    **{name: None for name in names},
                })
    return rows, info


def build_maxdiff_design_rows(state: dict, items_per_task: int, versions: int, tasks_per_respondent: int, seed: int) -> tuple[list[dict], dict]:
    lists = state.get("item_lists", {})
    items = list(next(iter(lists.values())).values()) if len(lists) == 1 else []
    if items_per_task < 3 or items_per_task > len(items):
        raise InvalidInput("MaxDiff items per task must be between 3 and the item count.", {"items_per_task": items_per_task, "item_count": len(items)})
    rng = random.Random(seed)
    rows = []
    exposure = {item["id"]: 0 for item in items}
    pairs = {tuple(sorted((a["id"], b["id"]))): 0 for a, b in itertools.combinations(items, 2)}
    candidates = list(itertools.combinations(items, items_per_task))
    for version in range(1, versions + 1):
        for task_id in range(1, tasks_per_respondent + 1):
            scored = []
            for candidate in candidates:
                ids = [item["id"] for item in candidate]
                score = (sum(exposure[item_id] for item_id in ids), sum(pairs[tuple(sorted(pair))] for pair in itertools.combinations(ids, 2)), rng.random())
                scored.append((score, candidate))
            _, selected = min(scored, key=lambda value: value[0])
            selected = list(selected)
            rng.shuffle(selected)
            for position, item in enumerate(selected, start=1):
                rows.append({"design_id": "main", "version": version, "task_id": task_id, "item_position": position, "item_id": item["id"], "item_label": item["label"]})
                exposure[item["id"]] += 1
            for pair in itertools.combinations([item["id"] for item in selected], 2):
                pairs[tuple(sorted(pair))] += 1
    exposure_values = list(exposure.values())
    pair_values = list(pairs.values())
    diagnostics = {
        "valid": max(exposure_values) - min(exposure_values) <= 1,
        "item_exposure": exposure,
        "exposure_range": [min(exposure_values), max(exposure_values)],
        "pair_frequency_range": [min(pair_values), max(pair_values)],
    }
    return rows, {"actual_tasks_per_respondent": tasks_per_respondent, "items_per_task": items_per_task, "item_count": len(items), "balance": diagnostics}


@design_app.command("generate")
def design_generate(
    ctx: typer.Context,
    name: str = typer.Option(..., "--name"),
    method: str = typer.Option("bayesian-d-optimal", "--method"),
    tasks_per_respondent: int = typer.Option(12, "--tasks-per-respondent"),
    alternatives: int = typer.Option(3, "--alternatives"),
    versions: int = typer.Option(1, "--versions"),
    seed: int = typer.Option(..., "--seed"),
    priors: Path | None = typer.Option(None, "--priors", help="JSON coefficient priors for Bayesian D-optimal design."),
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        validate_name(name, "design")
        if name in store.state()["designs"]:
            raise AlreadyExists("design", name)
        store.ensure_definition_ready()
        state = store.state()
        if state["project"]["study_type"] not in {"generic-conjoint", "maxdiff"}:
            raise InvalidInput("This study type does not use generated choice designs.", {"study_type": state["project"]["study_type"]}, "Run `green next` to build its method-specific fielding package.")
        is_maxdiff = state["project"]["study_type"] == "maxdiff"
        if is_maxdiff and method != "balanced":
            raise InvalidInput("MaxDiff design method must be balanced.", {"method": method}, "Use `--method balanced`.")
        if not is_maxdiff and method not in {"full-factorial", "bayesian-d-optimal"}:
            raise InvalidInput("CBC design method must be bayesian-d-optimal or full-factorial.", {"method": method})
        if priors is not None and (is_maxdiff or method != "bayesian-d-optimal"):
            raise InvalidInput("--priors is supported only with --method bayesian-d-optimal.", {"method": method})
        if is_maxdiff:
            rows, design_info = build_maxdiff_design_rows(state, alternatives, versions, tasks_per_respondent, seed)
        elif method == "bayesian-d-optimal":
            rows, design_info = build_bayesian_d_optimal_rows(
                profiles=candidate_profiles(state),
                dimensions=state["dimensions"],
                interactions=state.get("interactions", {}),
                alternatives=alternatives,
                tasks_per_respondent=tasks_per_respondent,
                versions=versions,
                seed=seed,
                priors_path=priors,
                option_none=bool(state.get("option_none")),
            )
        else:
            rows, design_info = build_design_rows(state, alternatives, versions, tasks_per_respondent=tasks_per_respondent, seed=seed)
        identifiability = ({"identifiable": design_info["balance"]["valid"], "blocking_issues": [] if design_info["balance"]["valid"] else [{"code": "MAXDIFF_EXPOSURE_IMBALANCE", "message": "Item exposure differs by more than one."}], "balance": design_info["balance"]} if is_maxdiff else design_identifiability({"rows": rows}, state.get("interactions", {})))
        warnings = []
        actual_tasks = design_info.get("actual_tasks_per_respondent", 0)
        full_factorial = design_info.get("full_factorial_tasks", 0)
        if not is_maxdiff and actual_tasks < tasks_per_respondent:
            warnings.append({
                "code": "TASKS_CAPPED",
                "message": f"Profile space has only {design_info['profiles_available']} combos; generated {actual_tasks} tasks (requested {tasks_per_respondent}).",
                "full_factorial_tasks": full_factorial,
                "actual_tasks_per_respondent": actual_tasks,
            })
        elif not is_maxdiff and design_info.get("sampled"):
            warnings.append({
                "code": "TASKS_SUBSAMPLED",
                "message": f"Full-factorial would require {full_factorial} tasks; sampled {actual_tasks} as requested (seed={seed}).",
                "full_factorial_tasks": full_factorial,
                "actual_tasks_per_respondent": actual_tasks,
            })
        if not identifiability["identifiable"]:
            warnings.append({"code": "DESIGN_NOT_IDENTIFIABLE", "message": "Generated choice sets do not identify every requested effect; fielding and estimation will be blocked.", "blocking_issues": identifiability["blocking_issues"]})
        rel_dir = Path(".green") / "designs" / name
        abs_dir = store.root / rel_dir
        abs_dir.mkdir(parents=True, exist_ok=True)
        design_path = abs_dir / "design.parquet"
        design_schema = "maxdiff-design-v1" if is_maxdiff else "cbc-design-v1"
        write_table_payload(design_path, rows, artifact_kind="design", project=state["project"], schema=design_schema, row_key="rows")
        artifact_hash = file_hash(design_path)
        meta = {
            "name": name,
            "kind": "design",
            "study_type": state["project"]["study_type"],
            "created_at": utc_now(),
            "artifact_hash": artifact_hash,
            "method": method,
            "params": {
                "tasks_per_respondent": tasks_per_respondent,
                "actual_tasks_per_respondent": actual_tasks,
                "full_factorial_tasks": full_factorial,
                "alternatives": alternatives,
                "items_per_task": alternatives if is_maxdiff else None,
                "versions": versions,
                "priors": str(priors) if priors else None,
            },
            "seed": seed,
            "schema": design_schema,
            "identifiability": identifiability,
            "optimality": design_info.get("optimality"),
        }
        write_json(abs_dir / "meta.json", meta)
        event = store.append_event(
            f"green design generate --name {name}",
            "design.generated",
            {"name": name, "method": method, "params": meta["params"], "seed": seed, "input_hash": state["head_hash"], "identifiable": identifiability["identifiable"], "artifact_hash": artifact_hash, "path": str(rel_dir)},
        )
        meta["created_by_event"] = event["seq"]
        write_json(abs_dir / "meta.json", meta)
        finish("green design generate", store.root, {"design": meta, "n_rows": len(rows), "identifiability": identifiability}, artifacts={"design": str(design_path), "meta": str(abs_dir / "meta.json")}, warnings=warnings, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green design generate", None, exc, opts.human)


@design_app.command("inspect")
def design_inspect(ctx: typer.Context, name: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        design = store.require_design(name)
        meta = json.loads((store.root / design["path"] / "meta.json").read_text(encoding="utf-8"))
        payload = read_artifact_json(store, design["path"], "design.parquet")
        diagnostics = meta.get("identifiability") if store.project()["study_type"] == "maxdiff" else design_identifiability(payload, store.state().get("interactions", {}))
        finish("green design inspect", store.root, {"meta": meta, "preview": payload["rows"][:10], "n_rows": len(payload["rows"]), "identifiability": diagnostics}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green design inspect", None, exc, opts.human)


@design_app.command("validate")
def design_validate(ctx: typer.Context, name: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        design = store.require_design(name)
        path = store.root / design["path"] / "design.parquet"
        integrity_ok = path.exists() and file_hash(path) == design["artifact_hash"]
        if path.exists() and store.project()["study_type"] == "maxdiff":
            diagnostics = json.loads((store.root / design["path"] / "meta.json").read_text(encoding="utf-8")).get("identifiability")
        else:
            diagnostics = design_identifiability(read_artifact_json(store, design["path"], "design.parquet"), store.state().get("interactions", {})) if path.exists() else None
        issues = [] if integrity_ok else [{"code": "HASH_MISMATCH", "message": "Design artifact hash does not match event payload."}]
        if diagnostics:
            issues.extend(diagnostics["blocking_issues"])
        finish("green design validate", store.root, {"valid": integrity_ok and bool(diagnostics and diagnostics["identifiable"]), "issues": issues, "identifiability": diagnostics}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green design validate", None, exc, opts.human)


def design_identifiability_for(store: Store, name: str, realized_task_keys: set[tuple[int, int]] | None = None) -> dict:
    design = store.require_design(name)
    if store.project()["study_type"] == "maxdiff":
        meta = json.loads((store.root / design["path"] / "meta.json").read_text(encoding="utf-8"))
        return meta["identifiability"]
    payload = read_artifact_json(store, design["path"], "design.parquet")
    return design_identifiability(payload, store.state().get("interactions", {}), realized_task_keys=realized_task_keys)


def require_identifiable_design(store: Store, name: str, *, stage: str, realized_task_keys: set[tuple[int, int]] | None = None) -> dict:
    diagnostics = design_identifiability_for(store, name, realized_task_keys)
    if not diagnostics["identifiable"]:
        raise ValidationFailed(
            f"Design `{name}` is not identifiable for {stage}.",
            {"design": name, "stage": stage, "identifiability": diagnostics},
            "Regenerate choice sets so every requested term varies within tasks and the conditional design matrix is full rank.",
        )
    return diagnostics


@design_app.command("delete")
def design_delete(ctx: typer.Context, name: str, force: bool = typer.Option(False, "--force")) -> None:
    opts = ctx_opts(ctx)
    try:
        require_force(force, "Deleting a design")
        store = store_from_ctx(ctx)
        previous = store.require_design(name)
        event = store.append_event("green design delete", "artifact.deleted", {"kind": "design", "name": name, "previous": previous})
        finish("green design delete", store.root, {"event": event, "deleted": name}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green design delete", None, exc, opts.human)


@design_app.command("codegen")
def design_codegen(
    ctx: typer.Context,
    name: str,
    agent_list: str | None = typer.Option(None, "--agent-list"),
    job_name: str | None = typer.Option(None, "--job-name"),
    model: str = typer.Option("gpt-5.4-mini", "--model"),
    output_dir: Path = typer.Option(Path("."), "--output-dir", help="Public artifact directory; defaults to the current working directory."),
    copy_working: bool = typer.Option(True, "--copy-working/--no-copy-working"),
    replace_generated: bool = typer.Option(False, "--replace", "--replace-generated", help="Replace existing files in the selected output directory."),
    dry_run: bool = typer.Option(False, "--dry-run"),
) -> None:
    """Compatibility alias for ``green field build``."""
    _field_build(
        ctx,
        design=name,
        agent_list=agent_list,
        job_name=job_name,
        model=model,
        output_dir=output_dir,
        copy_working=copy_working,
        replace_generated=replace_generated,
        dry_run=dry_run,
        command="green design codegen",
    )


@field_app.command("build")
def field_build(
    ctx: typer.Context,
    design: str | None = typer.Option(None, "--design"),
    agent_list: str | None = typer.Option(None, "--agent-list"),
    job_name: str | None = typer.Option(None, "--job-name"),
    model: str = typer.Option("gpt-5.4-mini", "--model"),
    output_dir: Path = typer.Option(Path("."), "--output-dir", help="Public artifact directory; defaults to the current working directory."),
    replace_generated: bool = typer.Option(False, "--replace", "--replace-generated", help="Replace existing files in the selected output directory."),
    dry_run: bool = typer.Option(False, "--dry-run"),
) -> None:
    _field_build(
        ctx,
        design=design,
        agent_list=agent_list,
        job_name=job_name,
        model=model,
        output_dir=output_dir,
        copy_working=True,
        replace_generated=replace_generated,
        dry_run=dry_run,
        command="green field build",
    )


def _field_build(
    ctx: typer.Context,
    *,
    design: str | None,
    agent_list: str | None,
    job_name: str | None,
    model: str,
    output_dir: Path,
    copy_working: bool,
    replace_generated: bool,
    dry_run: bool,
    command: str,
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        study_type = store.project()["study_type"]
        special = study_type in {"gabor-granger", "van-westendorp", "kano", "turf"}
        if not special and not design:
            raise InvalidInput("Choice-based fielding requires --design.", {"study_type": study_type})
        design_event = store.require_design(design) if design else None
        if design:
            require_identifiable_design(store, design, stage="fielding artifact construction")
        agents = None
        agent_list_hash = None
        if agent_list:
            agent_definition = agent_list_definition(require_agent_list_state(store, agent_list))
            agents = agent_definition["agents"]
            agent_list_hash = sha256_bytes(json.dumps(agent_definition, sort_keys=True).encode("utf-8"))
        job = validate_name(job_name or design or study_type, "job_name")
        generation_id = "gen_" + utc_now().replace("-", "").replace(":", "").replace(".", "")
        gen_rel = Path(".green") / "generated" / generation_id
        gen_abs = store.root / gen_rel
        work_abs = output_dir.resolve() if output_dir.is_absolute() else (Path.cwd() / output_dir).resolve()
        try:
            work_ref = work_abs.relative_to(store.root)
        except ValueError:
            work_ref = work_abs
        public = lambda name: str((output_dir / name) if output_dir != Path(".") else Path(name))
        design_payload = read_artifact_json(store, design_event["path"], "design.parquet") if design_event else {"study_type": study_type, "state": store.state()}
        codegen_payload = design_payload if special or store.project()["study_type"] == "maxdiff" else build_design_payload_for_codegen(design_payload)
        payload_bytes = json.dumps(codegen_payload, sort_keys=True).encode("utf-8")
        payload_hash = sha256_bytes(payload_bytes)
        project = store.project()
        study_description = project.get("description")
        dimensions_state = store.state()["dimensions"]
        dimension_meta = {
            dim_name: {
                "label": dim.get("label"),
                "level_labels": dim.get("level_labels", {}),
                "unit": dim.get("unit"),
                "type": dim.get("type"),
            }
            for dim_name, dim in dimensions_state.items()
        }
        jobs_rel = public("jobs.ep")
        survey_rel = public("survey.ep")
        results_rel = public("results.ep")
        schema_rel = public("humanize-schema.json")
        manifest = {
            "schema_version": "2.0",
            "generation_id": generation_id,
            "kind": "edsl-fielding-packages",
            "created_at": utc_now(),
            "design": {"name": design, "artifact_hash": design_event["artifact_hash"] if design_event else None, "payload_hash": payload_hash},
            "agent_list": {"name": agent_list, "hash": agent_list_hash} if agent_list else None,
            "suggested_model": model,
            "files": [],
            "handoff": {
                "protocol": "green-edsl-handoff-v2",
                "inspect": {"argv": ["ep", "inspect", jobs_rel], "requires_user_approval": False},
                "cost": {"argv": ["ep", "jobs", "cost", jobs_rel], "requires_user_approval": False, "may_spend_money": False},
                "execute": {"argv": ["ep", "run", jobs_rel, "--model", model, "--output", results_rel], "expected_outputs": [results_rel], "requires_user_approval": True},
                "import": {"argv": ["green", "--project-dir", str(store.root), "data", "import-edsl", results_rel, *( ["--design", design] if design else []), "--job-name", job, "--name", "field_run_1"], "expected_event": "data.imported"},
            },
            "humanize": {
                "preview": {"argv": ["ep", "humanize", "preview", "--survey", survey_rel]},
                "create": {"argv": ["ep", "humanize", "create", "--survey", survey_rel, "--schema", schema_rel, "--name", f"Green {study_type} — {job}"], "requires_user_approval": True},
                "register": {"argv": ["green", "--project-dir", str(store.root), "field", "register", job, "--human-survey", "<uuid>"]},
                "responses": {"argv": ["ep", "humanize", "responses", "<uuid>", "--output", results_rel]},
            },
            "record_after": {"command": f"green data import-edsl {results_rel}{f' --design {design}' if design else ''} --job-name {job} --name field_run_1"},
        }
        if dry_run:
            finish(command, store.root, {"dry_run": True, "manifest": manifest}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
            return
        gen_abs.mkdir(parents=True, exist_ok=True)
        write_json(gen_abs / "design_payload.json", codegen_payload)
        built = build_special_edsl_artifacts(study_type=study_type, state=store.state(), agents=agents, directory=gen_abs, job_name=job) if special else build_edsl_artifacts(
            design_payload=design_payload,
            dimension_meta=dimension_meta,
            study_description=study_description,
            agents=agents,
            directory=gen_abs,
            design_name=str(design),
        )
        manifest["edsl"] = {"commits": built["commits"], "question_map": built["question_map"]}
        manifest["files"] = [
            {"path": name, "kind": kind, "copied_to": str(work_ref / name) if copy_working else None}
            for kind, name in (("survey", "survey.ep"), ("jobs", "jobs.ep"), ("schema", "humanize-schema.json"), ("mapping", "question-map.json"), ("design", "design_payload.json"))
            if (gen_abs / name).exists()
        ]
        if (gen_abs / "agent_list.ep").exists():
            manifest["files"].append({"path": "agent_list.ep", "kind": "agent_list"})
        write_json(gen_abs / "manifest.json", manifest)
        if copy_working:
            public_names = [entry["path"] for entry in manifest["files"]] + ["manifest.json"]
            existing = [str(work_abs / name) for name in public_names if (work_abs / name).exists()]
            if existing and not replace_generated:
                raise AlreadyExists("fielding artifact", existing[0])
            work_abs.mkdir(parents=True, exist_ok=True)
            for name in public_names:
                shutil.copy2(gen_abs / name, work_abs / name)
        artifact_hash = file_hash(gen_abs / "manifest.json")
        store.append_event(
            command,
            "code.generated",
            {"name": job, "kind": "edsl-fielding-packages", "params": {"model": model, "design": design, "agent_list": agent_list, "output_dir": str(work_ref)}, "input_hash": design_event["artifact_hash"] if design_event else store.state()["head_hash"], "artifact_hash": artifact_hash, "path": str(gen_rel), "copied_to": str(work_ref) if copy_working else None},
        )
        warnings = [{"code": "DEPRECATED_COMMAND", "message": "Use `green field build` for new workflows."}] if command == "green design codegen" else []
        artifact_root = work_abs if copy_working else gen_abs
        artifacts = {
            "generated": str(gen_abs),
            "output_dir": str(work_abs) if copy_working else None,
            "jobs": str(artifact_root / "jobs.ep"),
            "survey": str(artifact_root / "survey.ep"),
            "mapping": str(artifact_root / "question-map.json"),
            "schema": str(artifact_root / "humanize-schema.json"),
            "manifest": str(artifact_root / "manifest.json"),
        }
        if (artifact_root / "agent_list.ep").exists():
            artifacts["agent_list"] = str(artifact_root / "agent_list.ep")
        finish(command, store.root, {"manifest": manifest}, artifacts=artifacts, warnings=warnings, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail(command, None, exc, opts.human)


def plan_timestamp() -> str:
    return utc_now().replace("-", "").replace(":", "").replace(".", "")


@field_app.command("register")
def field_register(
    ctx: typer.Context,
    job_name: str,
    human_survey: str = typer.Option(..., "--human-survey"),
) -> None:
    """Register the remote Humanize survey created from a Green Jobs package."""
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        generated = store.state()["generated"].get(job_name)
        if not generated:
            raise NotFound("fielding job", job_name)
        work_rel = Path(generated.get("copied_to") or generated["path"])
        manifest_path = store.root / work_rel / "manifest.json"
        if not manifest_path.exists():
            raise NotFound("fielding manifest", str(manifest_path))
        remote = {
            "job_name": job_name,
            "human_survey_uuid": human_survey,
            "registered_at": utc_now(),
            "manifest_hash": file_hash(manifest_path),
        }
        remote_path = store.root / work_rel / "remote.json"
        write_json(remote_path, remote)
        event = store.append_event("green field register", "fielding.registered", remote)
        finish("green field register", store.root, {"remote": remote, "event": event}, artifacts={"remote": str(remote_path)}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green field register", None, exc, opts.human)


def write_plan_artifact(store: Store, command: str, name: str, kind: str, params: dict, plan: dict) -> tuple[dict, Path]:
    rel_path = Path(".green") / "plans" / f"plan_{plan_timestamp()}_{kind}_{name}.json"
    abs_path = store.root / rel_path
    write_json(abs_path, plan)
    artifact_hash = file_hash(abs_path)
    event = store.append_event(
        command,
        "plan.created",
        {
            "name": name,
            "kind": kind,
            "params": params,
            "artifact_hash": artifact_hash,
            "path": str(rel_path),
            "requires_user_approval": bool(plan.get("requires_user_approval")),
        },
    )
    return event, abs_path


def design_task_summary(store: Store, design_name: str) -> dict:
    design = store.require_design(design_name)
    payload = read_artifact_json(store, design["path"], "design.parquet")
    rows = payload.get("rows", [])
    task_keys = {(row["version"], row["task_id"]) for row in rows}
    alternatives = {}
    for row in rows:
        alternatives.setdefault((row["version"], row["task_id"]), 0)
        alternatives[(row["version"], row["task_id"])] += 1
    return {
        "design": design,
        "n_rows": len(rows),
        "n_tasks": len(task_keys),
        "avg_alternatives": (sum(alternatives.values()) / len(alternatives)) if alternatives else 0,
    }


@plan_app.command("field")
def plan_field(ctx: typer.Context, design: str | None = typer.Option(None, "--design"), job_name: str | None = typer.Option(None, "--job-name")) -> None:
    opts = ctx_opts(ctx)
    try:
        progress(opts, "green plan field", "start", "Preparing fielding plan.", design=design, job_name=job_name or design)
        store = store_from_ctx(ctx)
        special = store.project()["study_type"] in {"gabor-granger", "van-westendorp", "kano", "turf"}
        if not special and not design:
            raise InvalidInput("Choice-based fielding plans require --design.", {"study_type": store.project()["study_type"]})
        if design:
            require_identifiable_design(store, design, stage="fielding planning")
        job = job_name or design or store.project()["study_type"]
        if design:
            summary = design_task_summary(store, design)
        else:
            generated_item = store.state()["generated"].get(job)
            if not generated_item:
                raise NotFound("fielding job", job)
            package_root = store.root / Path(generated_item.get("copied_to") or generated_item["path"])
            question_map = json.loads((package_root / "question-map.json").read_text(encoding="utf-8"))
            summary = {"n_tasks": len(question_map), "n_rows": len(question_map)}
        name = f"field_{job}"
        generated_params = store.state()["generated"].get(job, {}).get("params", {})
        generated_item = store.state()["generated"].get(job, {})
        package_ref = Path(generated_item.get("copied_to") or generated_item.get("path", "."))
        jobs_path = str(package_ref / "jobs.ep")
        results_path = str(package_ref / "results.ep")
        expected_interviews = len(agent_list_definition(require_agent_list_state(store, generated_params.get("agent_list")))["agents"]) if generated_params.get("agent_list") else 3
        suggested_model = generated_params.get("model") or "gpt-5.4-mini"
        questions_per_task = 2 if store.project()["study_type"] == "maxdiff" else 1
        total_calls = expected_interviews * summary["n_tasks"] * questions_per_task
        runtime_lower = max(30, int(total_calls * 0.1))
        runtime_upper = max(60, int(total_calls * 5))
        plan = {
            "name": name,
            "kind": "field",
            "requires_user_approval": True,
            "approval_reason": "EDSL fielding may make external model calls and incur cost.",
            "estimates": {
                "respondents": expected_interviews,
                "tasks": summary["n_tasks"],
                "questions_per_task": questions_per_task,
                "response_rows": int(expected_interviews * summary["n_rows"]),
                "external_model_calls": total_calls,
                "runtime_seconds": {
                    "lower": runtime_lower,
                    "upper": runtime_upper,
                    "note": "EDSL parallelizes calls and caches hits; wall time usually lands near the lower end.",
                },
                "cost_note": "Provider cost depends on the selected EDSL model and cache status.",
            },
            "commands": [
                {"stage": "inspect", "cwd": ".", "argv": ["ep", "inspect", jobs_path], "expected_outputs": [], "requires_user_approval": False},
                {"stage": "cost", "cwd": ".", "argv": ["ep", "jobs", "cost", jobs_path], "expected_outputs": [], "requires_user_approval": False, "may_spend_money": False},
                {"stage": "execute", "cwd": ".", "argv": ["ep", "run", jobs_path, "--model", suggested_model, "--output", results_path], "expected_outputs": [results_path], "requires_user_approval": True},
                {"stage": "import", "cwd": ".", "argv": ["green", "--project-dir", str(store.root), "data", "import-edsl", results_path, *(["--design", design] if design else []), "--job-name", job, "--name", "field_run_1"], "expected_event": "data.imported", "requires_user_approval": False},
            ],
            "record_after": {"command": f"green data import-edsl {results_path}{f' --design {design}' if design else ''} --job-name {job} --name field_run_1"},
        }
        progress(opts, "green plan field", "write", "Writing durable plan artifact.", name=name)
        event, abs_path = write_plan_artifact(store, "green plan field", name, "field", {"design": design, "job_name": job}, plan)
        progress(opts, "green plan field", "complete", "Plan created.", path=str(abs_path), event_seq=event["seq"])
        finish("green plan field", store.root, {"plan": plan, "event": event}, artifacts={"plan": str(abs_path)}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green plan field", None, exc, opts.human)


@plan_app.command("estimate")
def plan_estimate(ctx: typer.Context, data: str = typer.Option(..., "--data"), method: str = typer.Option(..., "--method"), name: str = typer.Option(..., "--name"), missing_choice_policy: str | None = typer.Option(None, "--missing-choice-policy")) -> None:
    opts = ctx_opts(ctx)
    try:
        progress(opts, "green plan estimate", "start", "Preparing estimation plan.", data=data, method=method, name=name)
        if method not in {"mnl", "hb", "latent-class"}:
            raise InvalidInput("Estimate method must be mnl, hb, or latent-class.", {"method": method})
        store = store_from_ctx(ctx)
        validate_name(name, "model")
        data_event = require_data_event(store, data)
        quality = quality_for_data(store, data_event)
        if not quality["valid"] and missing_choice_policy != "drop-task":
            raise ValidationFailed("Cannot plan estimation for data with blocking quality issues.", {"blocking_issues": quality["blocking_issues"]}, "Correct the data or invoke an estimator with an explicit missing-choice policy.")
        if missing_choice_policy not in {None, "drop-task"}:
            raise InvalidInput("Missing-choice policy must be drop-task when provided.", {"missing_choice_policy": missing_choice_policy})
        responses = read_artifact_json(store, data_event["path"], "responses.parquet").get("responses", [])
        respondent_ids = respondent_ids_from_responses(responses)
        task_keys = {(row.get("respondent_id"), row.get("version"), row.get("task_id")) for row in responses}
        design_ref = data_event.get("design_ref", {})
        n_parameters = (sum(len(items) for items in store.state().get("item_lists", {}).values()) - 1) if store.project()["study_type"] == "maxdiff" else len(store.state().get("dimensions", {}))
        requires_approval = method in {"hb", "latent-class"}
        command = f"green estimate {method} --data {data} --name {name}"
        if missing_choice_policy:
            command += f" --missing-choice-policy {missing_choice_policy}"
        if method == "mnl":
            command += " --dry-run"
        plan = {
            "name": f"estimate_{name}",
            "kind": "estimate",
            "requires_user_approval": requires_approval,
            "approval_reason": "Expensive or long-running estimation should be reviewed before execution." if requires_approval else "MNL milestone estimation is local and inexpensive.",
            "method": method,
            "inputs": {"data": data, "design": design_ref, "missing_choice_policy": missing_choice_policy},
            "estimates": {
                "respondents": len(respondent_ids),
                "respondent_tasks": len(task_keys),
                "response_rows": len(responses),
                "parameters_lower_bound": n_parameters,
                "rough_runtime_seconds": max(1, len(responses) // 100) if method == "mnl" else max(60, len(responses) * 2),
                "checkpoint_path": str(Path(".green") / "models" / name / "checkpoint.json") if method in {"hb", "latent-class"} else None,
            },
            "commands": [{"cwd": ".", "argv": command.split()}],
            "record_after": {"command": "green estimate diagnose " + name},
        }
        progress(opts, "green plan estimate", "write", "Writing durable plan artifact.", name=plan["name"])
        event, abs_path = write_plan_artifact(store, "green plan estimate", plan["name"], "estimate", {"data": data, "method": method, "name": name}, plan)
        progress(opts, "green plan estimate", "complete", "Plan created.", path=str(abs_path), event_seq=event["seq"])
        finish("green plan estimate", store.root, {"plan": plan, "event": event}, artifacts={"plan": str(abs_path)}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green plan estimate", None, exc, opts.human)


def require_data_event(store: Store, name: str) -> dict:
    state = store.state()
    if name not in state["data"]:
        raise NotFound("data", name)
    return state["data"][name]


def require_model_event(store: Store, name: str) -> dict:
    state = store.state()
    if name not in state["models"]:
        raise NotFound("model", name)
    return state["models"][name]


def require_market_state(store: Store, name: str) -> dict:
    state = store.state()
    if name not in state["markets"]:
        raise NotFound("market", name)
    return state["markets"][name]


def read_artifact_json(store: Store, rel_path: str | Path, filename: str) -> dict:
    path = store.root / rel_path / filename
    if filename.endswith(".parquet"):
        return read_table_payload(path)
    return json.loads(path.read_text(encoding="utf-8"))


def respondent_ids_from_responses(responses: list[dict]) -> list[str]:
    return sorted({str(row.get("respondent_id")) for row in responses if isinstance(row, dict) and row.get("respondent_id")})


def quality_for_data(store: Store, data_event: dict) -> dict:
    study_type = store.project()["study_type"]
    if study_type in {"gabor-granger", "van-westendorp", "kano", "turf"}:
        rows = read_artifact_json(store, data_event["path"], "responses.parquet").get("responses", [])
        issues = []
        warnings = []
        metrics = {}
        if not rows:
            issues.append({"code": "NO_RESPONSES", "message": "The data set contains no responses."})
        if study_type == "van-westendorp":
            inversions = sum(not (float(r["too_cheap"]) <= float(r["bargain"]) <= float(r["expensive"]) <= float(r["too_expensive"])) for r in rows)
            metrics = {"inversions": inversions, "inversion_rate": inversions / len(rows) if rows else None}
            if inversions:
                warnings.append({"code": "PRICE_ORDER_INVERSIONS", "message": f"{inversions} respondents gave price thresholds out of order."})
        return {"valid": not issues, "blocking_issues": issues, "warnings": warnings, "n_response_rows": len(rows), **metrics}
    design_name = (data_event.get("design_ref") or {}).get("name")
    if not design_name:
        raise ValidationFailed("Data set has no design reference.", {"data": data_event.get("name")})
    design_event = store.require_design(design_name)
    design_payload = read_artifact_json(store, design_event["path"], "design.parquet")
    responses = read_artifact_json(store, data_event["path"], "responses.parquet").get("responses", [])
    return evaluate_maxdiff_quality(design_payload, responses) if store.project()["study_type"] == "maxdiff" else evaluate_choice_quality(design_payload, responses)


def estimation_responses(store: Store, data_event: dict, responses_payload: dict, policy: str | None) -> tuple[dict, dict]:
    quality = quality_for_data(store, data_event)
    filtered, coverage = apply_missing_choice_policy(responses_payload.get("responses", []), quality, policy)
    return {**responses_payload, "responses": filtered}, coverage


def write_response_data_artifact(store: Store, name: str, responses: list[dict], source: str, source_hash: str, design: str, design_hash: str, command: str, event_type: str, extra_meta: dict | None = None) -> dict:
    rel_dir = Path(".green") / "data" / name
    abs_dir = store.root / rel_dir
    abs_dir.mkdir(parents=True, exist_ok=True)
    write_table_payload(abs_dir / "responses.parquet", responses, artifact_kind="data", project=store.project(), schema="edsl-responses-v1", row_key="responses")
    (abs_dir / "raw.jsonl").write_text(json.dumps({"responses": responses}, sort_keys=True) + "\n", encoding="utf-8")
    artifact_hash = file_hash(abs_dir / "responses.parquet")
    respondent_ids = respondent_ids_from_responses(responses)
    meta = {
        "name": name,
        "kind": "data",
        "source": source,
        "source_hash": source_hash,
        "design_ref": {"name": design, "hash": design_hash},
        "n_respondents": len(respondent_ids),
        "n_response_rows": len(responses),
        "imported_at": utc_now(),
        "schema": "edsl-responses-v1",
        "artifact_hash": artifact_hash,
        **(extra_meta or {}),
    }
    write_json(abs_dir / "meta.json", meta)
    event = store.append_event(
        command,
        event_type,
        {
            "name": name,
            "source": source,
            "n_respondents": len(respondent_ids),
            "design_ref": meta["design_ref"],
            "source_hash": source_hash,
            "artifact_hash": artifact_hash,
            "path": str(rel_dir),
        },
    )
    meta["created_by_event"] = event["seq"]
    write_json(abs_dir / "meta.json", meta)
    return {"meta": meta, "event": event, "path": abs_dir}


@simulate_app.command("stub")
def simulate_stub(ctx: typer.Context, design: str = typer.Option(..., "--design"), name: str = typer.Option(..., "--name"), seed: int = typer.Option(..., "--seed"), respondents: int = typer.Option(3, "--respondents")) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        validate_name(name, "data")
        if name in store.state()["data"]:
            raise AlreadyExists("data", name)
        design_event = store.require_design(design)
        design_payload = read_artifact_json(store, design_event["path"], "design.parquet")
        rows_by_task: dict[tuple[int, int], list[dict]] = {}
        for row in design_payload.get("rows", []):
            rows_by_task.setdefault((int(row["version"]), int(row["task_id"])), []).append(row)
        rng = random.Random(seed)
        responses = []
        for respondent_index in range(1, respondents + 1):
            respondent_id = f"stub_{respondent_index:04d}"
            for (version, task_id), alternatives in sorted(rows_by_task.items()):
                if store.project()["study_type"] == "maxdiff":
                    best, worst = rng.sample(alternatives, 2)
                    for item in sorted(alternatives, key=lambda value: int(value["item_position"])):
                        responses.append({"respondent_id": respondent_id, "version": version, "task_id": task_id, "item_id": item["item_id"], "best": item["item_id"] == best["item_id"], "worst": item["item_id"] == worst["item_id"]})
                    continue
                chosen = rng.choice(alternatives)
                for alternative in sorted(alternatives, key=lambda item: int(item["alternative_id"])):
                    responses.append({
                        "respondent_id": respondent_id,
                        "version": version,
                        "task_id": task_id,
                        "alternative_id": int(alternative["alternative_id"]),
                        "choice": alternative["alternative_id"] == chosen["alternative_id"],
                    })
        source_payload = {"design_hash": design_event["artifact_hash"], "responses": responses, "seed": seed, "stub": True}
        source_hash = sha256_bytes(json.dumps(source_payload, sort_keys=True).encode("utf-8"))
        written = write_response_data_artifact(
            store,
            name,
            responses,
            "simulate:stub",
            source_hash,
            design,
            design_event["artifact_hash"],
            "green simulate stub",
            "data.simulated",
            {"simulated": True, "seed": seed, "n_agent_traits": 0},
        )
        finish("green simulate stub", store.root, {"data": written["meta"]}, artifacts={"data": str(written["path"])}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green simulate stub", None, exc, opts.human)


@data_app.command("import")
def data_import(ctx: typer.Context, file: Path, design: str = typer.Option(..., "--design"), name: str = typer.Option(..., "--name")) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        validate_name(name, "data")
        design_event = store.require_design(design)
        if name in store.state()["data"]:
            raise AlreadyExists("data", name)
        if not file.is_absolute():
            candidate = store.root / file
            file = candidate if candidate.exists() else file
        if not file.exists():
            raise NotFound("data file", str(file))
        raw = file.read_text(encoding="utf-8")
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise InvalidInput("Data import expects JSON for this milestone.", {"path": str(file)}) from exc
        observed_hash = parsed.get("design_hash")
        if observed_hash and observed_hash != design_event["artifact_hash"]:
            raise ValidationFailed("Imported data does not match the referenced design.", {"expected": design_event["artifact_hash"], "observed": observed_hash}, "Import data with the design that generated it.")
        responses = parsed.get("responses")
        if not isinstance(responses, list):
            raise InvalidInput("Data import JSON must contain a responses list.", {"path": str(file)})
        written = write_response_data_artifact(
            store,
            name,
            responses,
            str(file),
            file_hash(file),
            design,
            design_event["artifact_hash"],
            "green data import",
            "data.imported",
            {"n_agent_traits": 0},
        )
        finish("green data import", store.root, {"data": written["meta"]}, artifacts={"data": str(written["path"])}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green data import", None, exc, opts.human)


@data_app.command("import-edsl")
def data_import_edsl(
    ctx: typer.Context,
    results_file: Path,
    design: str | None = typer.Option(None, "--design"),
    name: str = typer.Option(..., "--name"),
    job_name: str | None = typer.Option(None, "--job-name"),
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        study_type = store.project()["study_type"]
        special = study_type in {"gabor-granger", "van-westendorp", "kano", "turf"}
        if not special and not design:
            raise InvalidInput("Choice-based results require --design.", {"study_type": study_type})
        design_event = store.require_design(design) if design else None
        if name in store.state()["data"]:
            raise AlreadyExists("data", name)
        if not results_file.is_absolute():
            candidate = store.root / results_file
            results_file = candidate if candidate.exists() else results_file
        if not results_file.exists():
            raise NotFound("results file", str(results_file))
        native_ep = results_file.suffix == ".ep" or results_file.is_dir()
        if native_ep:
            resolved_job = job_name or design or study_type
            generated = store.state()["generated"].get(resolved_job)
            if not generated:
                raise NotFound("fielding job", resolved_job)
            package_root = store.root / Path(generated.get("copied_to") or generated["path"])
            mapping_path = package_root / "question-map.json"
            if not mapping_path.exists():
                raise NotFound("fielding question map", str(mapping_path))
            parsed = normalize_results(results_file, json.loads(mapping_path.read_text(encoding="utf-8")))
            parsed.update({"design_hash": design_event["artifact_hash"] if design_event else None, "source_results": str(results_file)})
            raw = json.dumps(parsed, indent=2) + "\n"
        else:
            raw = results_file.read_text(encoding="utf-8")
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise InvalidInput("EDSL results must be a Results `.ep` package or legacy normalized JSON.", {"path": str(results_file)}) from exc
        observed_hash = parsed.get("design_hash")
        if observed_hash and design_event and observed_hash != design_event["artifact_hash"]:
            raise ValidationFailed(
                "The EDSL results do not match the referenced design.",
                {"expected": design_event["artifact_hash"], "observed": observed_hash},
                "Import with the design used to build the fielding Jobs package.",
            )
        rel_dir = Path(".green") / "data" / name
        abs_dir = store.root / rel_dir
        abs_dir.mkdir(parents=True, exist_ok=True)
        (abs_dir / "normalized-source.json").write_text(raw.rstrip() + "\n", encoding="utf-8")
        responses = parsed.get("responses", [])
        respondent_ids = sorted({str(row.get("respondent_id")) for row in responses if isinstance(row, dict) and row.get("respondent_id")})
        write_table_payload(abs_dir / "responses.parquet", responses, artifact_kind="data", project=store.project(), schema="edsl-responses-v1", row_key="responses")
        agent_traits = []
        for agent in parsed.get("agents", []):
            respondent_id = str(agent.get("id"))
            trait_rows = dict(agent.get("traits") or {})
            persona_text = agent.get("persona")
            if persona_text and "persona" not in trait_rows:
                trait_rows["persona"] = persona_text
            for trait_name, trait_value in trait_rows.items():
                agent_traits.append({
                    "respondent_id": respondent_id,
                    "trait_name": trait_name,
                    "trait_value": str(trait_value),
                    "trait_type": type(trait_value).__name__,
                })
        if agent_traits:
            write_table_payload(abs_dir / "agent_traits.parquet", agent_traits, artifact_kind="agent-traits", project=store.project(), schema="agent-traits-v1", row_key="traits")
        source_hash = file_hash(results_file)
        artifact_hash = file_hash(abs_dir / "responses.parquet")
        meta = {
            "name": name,
            "kind": "data",
            "source": str(results_file),
            "source_hash": source_hash,
            "design_ref": {"name": design, "hash": design_event["artifact_hash"] if design_event else None},
            "n_respondents": len(respondent_ids),
            "n_response_rows": len(responses),
            "n_agent_traits": len(agent_traits),
            "imported_at": utc_now(),
            "schema": "edsl-responses-v1",
            "source_format": "results.ep" if native_ep else "legacy-json",
            "fielding_job": job_name or design if native_ep else job_name,
            "artifact_hash": artifact_hash,
        }
        write_json(abs_dir / "meta.json", meta)
        event = store.append_event(
            "green data import-edsl",
            "data.imported",
            {"name": name, "source": str(results_file), "n_respondents": len(respondent_ids), "design_ref": meta["design_ref"], "source_hash": source_hash, "artifact_hash": artifact_hash, "path": str(rel_dir)},
        )
        meta["created_by_event"] = event["seq"]
        write_json(abs_dir / "meta.json", meta)
        artifacts = {"data": str(abs_dir)}
        if agent_traits:
            artifacts["agent_traits"] = str(abs_dir / "agent_traits.parquet")
        finish("green data import-edsl", store.root, {"data": meta}, artifacts=artifacts, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green data import-edsl", None, exc, opts.human)


def _import_special_rows(ctx: typer.Context, file: Path, name: str, expected_type: str, required: set[str], command: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        actual_type = store.project()["study_type"]
        if actual_type != expected_type:
            raise InvalidInput(f"This command requires a {expected_type} project.", {"study_type": actual_type})
        validate_name(name, "data")
        if name in store.state()["data"]:
            raise AlreadyExists("data", name)
        if not file.is_absolute() and (store.root / file).exists():
            file = store.root / file
        if not file.exists():
            raise NotFound("data file", str(file))
        if file.suffix.lower() == ".csv":
            with file.open(newline="", encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
        else:
            parsed = json.loads(file.read_text(encoding="utf-8"))
            rows = parsed.get("responses", parsed) if isinstance(parsed, dict) else parsed
        if not isinstance(rows, list):
            raise InvalidInput("Import data must be a CSV or a JSON response list.", {"path": str(file)})
        missing = sorted(required - set(rows[0] if rows else {}))
        if missing:
            raise InvalidInput("Import data is missing required columns.", {"missing": missing, "required": sorted(required)})
        written = write_response_data_artifact(store, name, rows, str(file), file_hash(file), "", "", command, "data.imported", {"study_type": expected_type, "schema": f"{expected_type}-responses-v1"})
        finish(command, store.root, {"data": written["meta"]}, artifacts={"data": str(written["path"])}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail(command, None, exc, opts.human)


@data_app.command("import-gg")
def data_import_gg(ctx: typer.Context, file: Path, name: str = typer.Option(..., "--name")) -> None:
    _import_special_rows(ctx, file, name, "gabor-granger", {"respondent_id", "price", "purchase"}, "green data import-gg")


@data_app.command("import-vw")
def data_import_vw(ctx: typer.Context, file: Path, name: str = typer.Option(..., "--name")) -> None:
    _import_special_rows(ctx, file, name, "van-westendorp", {"respondent_id", "too_cheap", "bargain", "expensive", "too_expensive"}, "green data import-vw")


@data_app.command("import-kano")
def data_import_kano(ctx: typer.Context, file: Path, name: str = typer.Option(..., "--name")) -> None:
    _import_special_rows(ctx, file, name, "kano", {"respondent_id", "feature_id", "functional", "dysfunctional"}, "green data import-kano")


@data_app.command("import-turf")
def data_import_turf(ctx: typer.Context, file: Path, name: str = typer.Option(..., "--name")) -> None:
    _import_special_rows(ctx, file, name, "turf", {"respondent_id", "item_id", "selected"}, "green data import-turf")


@data_app.command("quality")
def data_quality(ctx: typer.Context, name: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        data_event = require_data_event(store, name)
        summary = quality_for_data(store, data_event)
        quality_path = store.root / data_event["path"] / "quality.json"
        write_json(quality_path, {**summary, "data_hash": data_event["artifact_hash"], "checked_at": utc_now()})
        finish("green data quality", store.root, summary, artifacts={"quality": str(quality_path)}, warnings=summary["warnings"], next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green data quality", None, exc, opts.human)


@data_app.command("export")
def data_export(ctx: typer.Context, name: str, format_: str = typer.Option("csv", "--format")) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        data_event = require_data_event(store, name)
        payload = read_artifact_json(store, data_event["path"], "responses.parquet")
        responses = payload.get("responses", [])
        if format_ == "csv":
            fieldnames = sorted({key for row in responses if isinstance(row, dict) for key in row})
            buffer = io.StringIO()
            writer = csv.DictWriter(buffer, fieldnames=fieldnames)
            writer.writeheader()
            for row in responses:
                writer.writerow(row)
            data = {"name": name, "format": "csv", "content": buffer.getvalue(), "n_response_rows": len(responses)}
        elif format_ == "parquet":
            data = {"name": name, "format": "parquet", "milestone": True, "payload": payload, "n_response_rows": len(responses)}
        else:
            raise InvalidInput("Unsupported export format.", {"format": format_}, "Use csv or parquet.")
        finish("green data export", store.root, data, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green data export", None, exc, opts.human)


@data_app.command("delete")
def data_delete(ctx: typer.Context, name: str, force: bool = typer.Option(False, "--force")) -> None:
    opts = ctx_opts(ctx)
    try:
        require_force(force, "Deleting a data set")
        store = store_from_ctx(ctx)
        previous = require_data_event(store, name)
        event = store.append_event("green data delete", "artifact.deleted", {"kind": "data", "name": name, "previous": previous})
        finish("green data delete", store.root, {"event": event, "deleted": name}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green data delete", None, exc, opts.human)


@estimate_app.command("mnl")
def estimate_mnl(
    ctx: typer.Context,
    data: str = typer.Option(..., "--data"),
    name: str = typer.Option(..., "--name"),
    dry_run: bool = typer.Option(False, "--dry-run"),
    method: str = typer.Option("mle", "--method"),
    missing_choice_policy: str | None = typer.Option(None, "--missing-choice-policy"),
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        validate_name(name, "model")
        if method not in {"mle", "choice-counts"}:
            raise InvalidInput("MNL method must be mle or choice-counts.", {"method": method})
        state = store.state()
        if name in state["models"]:
            raise AlreadyExists("model", name)
        data_event = require_data_event(store, data)
        design_ref = data_event.get("design_ref") or {}
        design_name = design_ref.get("name")
        if not design_name:
            raise ValidationFailed("Data set has no design reference.", {"data": data}, "Import conjoint data with `--design`.")
        design_event = store.require_design(design_name)
        design_payload = read_artifact_json(store, design_event["path"], "design.parquet")
        responses_payload = read_artifact_json(store, data_event["path"], "responses.parquet")
        is_maxdiff = store.project()["study_type"] == "maxdiff"
        if is_maxdiff:
            responses_payload, coverage = estimation_responses(store, data_event, responses_payload, missing_choice_policy)
        else:
            responses_payload, coverage = estimation_responses(store, data_event, responses_payload, missing_choice_policy)
        realized_task_keys = {(int(row["version"]), int(row["task_id"])) for row in responses_payload.get("responses", [])}
        identifiability = require_identifiable_design(store, design_name, stage="MNL estimation", realized_task_keys=realized_task_keys)
        current_state = store.state()
        analysis = fit_maxdiff_mnl(design_payload, responses_payload) if is_maxdiff else (fit_mnl(design_payload, responses_payload, current_state.get("interactions", {})) if method == "mle" else estimate_choice_counts(design_payload, responses_payload, current_state.get("interactions", {})))
        if dry_run:
            finish(
                "green estimate mnl",
                store.root,
                {"dry_run": True, "method": analysis["method"], "would_create": name, "summary": {**{k: analysis[k] for k in ["n_response_rows", "dimensions"]}, "coverage": coverage, "identifiability": identifiability}},
                next_steps=phase_state(store)["recommended_next_steps"],
                human=opts.human,
            )
            return
        rel_dir = Path(".green") / "models" / name
        abs_dir = store.root / rel_dir
        abs_dir.mkdir(parents=True, exist_ok=True)
        write_table_payload(abs_dir / "coefficients.parquet", analysis["coefficients"], artifact_kind="model-coefficients", project=store.project(), schema="choice-counts-coefficients-v1", row_key="coefficients")
        constraints = current_state.get("constraints", {})
        constraint_checks = [] if is_maxdiff else constraint_diagnostics(analysis["coefficients"], constraints, current_state.get("dimensions", {}))
        diagnostics = {
            "method": analysis["method"],
            "note": "Paired Bradley-Terry MNL from best/worst implied comparisons." if is_maxdiff else ("Maximum-likelihood MNL." if analysis["method"] == "mnl-mle" else "Diagnostic estimator: centered chosen rates by attribute level."),
            "n_response_rows": analysis["n_response_rows"],
            "n_tasks": analysis.get("n_tasks"),
            "log_likelihood": analysis.get("log_likelihood"),
            "converged": analysis.get("converged"),
            "optimizer_message": analysis.get("optimizer_message"),
            "ranking": analysis.get("ranking"),
            "contrasts": analysis.get("contrasts"),
            "covariance": analysis.get("covariance"),
            "n_comparisons": analysis.get("n_comparisons"),
            "importance": analysis["importance"],
            "constraints": constraint_checks,
            "interactions": sorted(current_state.get("interactions", {}).values(), key=lambda item: item["dimensions"]),
            "reference_levels": current_state.get("reference_levels", {}),
            "coverage": coverage,
            "identifiability": identifiability,
        }
        write_json(abs_dir / "diagnostics.json", diagnostics)
        artifact_hash = file_hash(abs_dir / "coefficients.parquet")
        meta = {
            "name": name,
            "kind": "model",
            "method": analysis["method"],
            "data_ref": {"name": data, "hash": data_event["artifact_hash"]},
            "design_ref": design_ref,
            "created_at": utc_now(),
            "artifact_hash": artifact_hash,
            "path": str(rel_dir),
            "coverage": coverage,
        }
        write_json(abs_dir / "meta.json", meta)
        event = store.append_event(
            "green estimate mnl",
            "model.estimated",
            {"name": name, "method": analysis["method"], "params": {"method": method, "missing_choice_policy": coverage["missing_choice_policy"]}, "data_ref": meta["data_ref"], "design_ref": design_ref, "coverage": coverage, "artifact_hash": artifact_hash, "path": str(rel_dir)},
        )
        meta["created_by_event"] = event["seq"]
        write_json(abs_dir / "meta.json", meta)
        finish("green estimate mnl", store.root, {"model": meta, "diagnostics": diagnostics}, artifacts={"model": str(abs_dir)}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green estimate mnl", None, exc, opts.human)


@estimate_app.command("hb")
def estimate_hb(
    ctx: typer.Context,
    data: str = typer.Option(..., "--data"),
    name: str = typer.Option(..., "--name"),
    iterations: int = typer.Option(1000, "--iterations"),
    seed: int = typer.Option(1, "--seed"),
    dry_run: bool = typer.Option(False, "--dry-run"),
    resume: bool = typer.Option(False, "--resume"),
    missing_choice_policy: str | None = typer.Option(None, "--missing-choice-policy"),
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        is_maxdiff = store.project()["study_type"] == "maxdiff"
        validate_name(name, "model")
        if iterations < 1:
            raise InvalidInput("Iterations must be positive.", {"iterations": iterations})
        state = store.state()
        if name in state["models"]:
            raise AlreadyExists("model", name)
        data_event = require_data_event(store, data)
        design_ref = data_event.get("design_ref") or {}
        design_name = design_ref.get("name")
        if not design_name:
            raise ValidationFailed("Data set has no design reference.", {"data": data}, "Import conjoint data with `--design`.")
        design_event = store.require_design(design_name)
        design_payload = read_artifact_json(store, design_event["path"], "design.parquet")
        responses_payload = read_artifact_json(store, data_event["path"], "responses.parquet")
        responses_payload, coverage = estimation_responses(store, data_event, responses_payload, missing_choice_policy)
        realized_task_keys = {(int(row["version"]), int(row["task_id"])) for row in responses_payload.get("responses", [])}
        identifiability = require_identifiable_design(store, design_name, stage="HB estimation", realized_task_keys=realized_task_keys)
        respondents = respondent_ids_from_responses(responses_payload.get("responses", []))
        checkpoint_path = store.root / ".green" / "models" / name / "checkpoint.json"
        if dry_run:
            finish(
                "green estimate hb",
                store.root,
                {
                    "dry_run": True,
                    "method": "hb-map",
                    "would_create": name,
                    "summary": {
                        "n_response_rows": len(responses_payload.get("responses", [])),
                        "n_respondents": len(respondents),
                        "iterations": iterations,
                        "seed": seed,
                        "checkpoint_path": str(Path(".green") / "models" / name / "checkpoint.json"),
                        "coverage": coverage,
                        "identifiability": identifiability,
                    },
                },
                next_steps=phase_state(store)["recommended_next_steps"],
                human=opts.human,
            )
            return
        if resume and not checkpoint_path.exists():
            raise NotFound("checkpoint", str(checkpoint_path.relative_to(store.root)))
        checkpoint = {}
        if resume and checkpoint_path.exists():
            checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        progress(opts, "green estimate hb", "start", "Fitting HB MAP estimator.", data=data, name=name, iterations=iterations, seed=seed)
        rel_dir = Path(".green") / "models" / name
        abs_dir = store.root / rel_dir
        abs_dir.mkdir(parents=True, exist_ok=True)
        write_json(abs_dir / "checkpoint.json", {
            "name": name,
            "method": "hb-map",
            "data": data,
            "seed": seed,
            "requested_iterations": iterations,
            "completed_iterations": int(checkpoint.get("completed_iterations", 0)),
            "status": "running",
            "resumed_from": checkpoint or None,
            "updated_at": utc_now(),
        })
        current_state = store.state()
        analysis = fit_maxdiff_hb(design_payload, responses_payload, seed=seed, iterations=iterations) if is_maxdiff else fit_hb(design_payload, responses_payload, current_state.get("interactions", {}), seed=seed, iterations=iterations)
        progress(opts, "green estimate hb", "write", "Writing model artifacts.", respondents=analysis["n_respondents"])
        write_table_payload(abs_dir / "coefficients.parquet", analysis["coefficients"], artifact_kind="model-coefficients", project=store.project(), schema="choice-counts-coefficients-v1", row_key="coefficients")
        write_table_payload(abs_dir / "respondent_coefficients.parquet", analysis["respondent_coefficients"], artifact_kind="respondent-coefficients", project=store.project(), schema="respondent-coefficients-v1", row_key="respondent_coefficients")
        constraints = current_state.get("constraints", {})
        constraint_checks = [] if is_maxdiff else constraint_diagnostics(analysis["coefficients"], constraints, current_state.get("dimensions", {}))
        diagnostics = {
            "method": analysis["method"],
            "note": "Empirical-Bayes MaxDiff MAP: respondent item utilities are shrunk toward pooled Bradley-Terry utilities." if is_maxdiff else "Empirical-Bayes HB MAP estimator: respondent utilities are shrunk toward pooled MNL utilities.",
            "n_response_rows": analysis["n_response_rows"],
            "n_tasks": analysis["n_tasks"],
            "n_respondents": analysis["n_respondents"],
            "iterations": iterations,
            "seed": seed,
            "log_likelihood": analysis.get("log_likelihood"),
            "converged": analysis.get("converged"),
            "respondent_models_converged": analysis.get("respondent_models_converged"),
            "posterior_sd_mean": analysis.get("posterior_sd_mean"),
            "posterior_draws_recorded": analysis.get("posterior_draws_recorded"),
            "importance": analysis["importance"],
            "ranking": analysis.get("ranking"),
            "constraints": constraint_checks,
            "interactions": sorted(current_state.get("interactions", {}).values(), key=lambda item: item["dimensions"]),
            "reference_levels": current_state.get("reference_levels", {}),
            "resumed": bool(resume),
            "coverage": coverage,
            "identifiability": identifiability,
        }
        write_json(abs_dir / "diagnostics.json", diagnostics)
        artifact_hash = file_hash(abs_dir / "coefficients.parquet")
        write_json(abs_dir / "checkpoint.json", {
            "name": name,
            "method": "hb-map",
            "data": data,
            "seed": seed,
            "requested_iterations": iterations,
            "completed_iterations": iterations,
            "status": "complete",
            "artifact_hash": artifact_hash,
            "updated_at": utc_now(),
        })
        meta = {
            "name": name,
            "kind": "model",
            "method": analysis["method"],
            "data_ref": {"name": data, "hash": data_event["artifact_hash"]},
            "design_ref": design_ref,
            "seed": seed,
            "created_at": utc_now(),
            "artifact_hash": artifact_hash,
            "path": str(rel_dir),
            "coverage": coverage,
        }
        write_json(abs_dir / "meta.json", meta)
        event = store.append_event(
            "green estimate hb",
            "model.estimated",
            {"name": name, "method": analysis["method"], "params": {"iterations": iterations, "seed": seed, "resume": resume, "missing_choice_policy": coverage["missing_choice_policy"]}, "data_ref": meta["data_ref"], "design_ref": design_ref, "coverage": coverage, "seed": seed, "artifact_hash": artifact_hash, "path": str(rel_dir)},
        )
        meta["created_by_event"] = event["seq"]
        write_json(abs_dir / "meta.json", meta)
        progress(opts, "green estimate hb", "complete", "HB model estimated.", event_seq=event["seq"])
        finish("green estimate hb", store.root, {"model": meta, "diagnostics": diagnostics}, artifacts={"model": str(abs_dir), "checkpoint": str(abs_dir / "checkpoint.json")}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green estimate hb", None, exc, opts.human)


@estimate_app.command("latent-class")
def estimate_latent_class(
    ctx: typer.Context,
    data: str = typer.Option(..., "--data"),
    name: str = typer.Option(..., "--name"),
    classes: str = typer.Option("auto", "--classes"),
    covariates: str | None = typer.Option(None, "--covariates"),
    iterations: int = typer.Option(100, "--iterations"),
    seed: int = typer.Option(1, "--seed"),
    dry_run: bool = typer.Option(False, "--dry-run"),
    missing_choice_policy: str | None = typer.Option(None, "--missing-choice-policy"),
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        is_maxdiff = store.project()["study_type"] == "maxdiff"
        validate_name(name, "model")
        if iterations < 1:
            raise InvalidInput("Iterations must be positive.", {"iterations": iterations})
        class_value: int | str
        if classes == "auto":
            class_value = "auto"
        else:
            try:
                class_value = int(classes)
            except ValueError as exc:
                raise InvalidInput("Classes must be a positive integer or auto.", {"classes": classes}) from exc
            if class_value < 1:
                raise InvalidInput("Classes must be positive.", {"classes": classes})
        state = store.state()
        if name in state["models"]:
            raise AlreadyExists("model", name)
        data_event = require_data_event(store, data)
        design_ref = data_event.get("design_ref") or {}
        design_name = design_ref.get("name")
        if not design_name:
            raise ValidationFailed("Data set has no design reference.", {"data": data}, "Import conjoint data with `--design`.")
        design_event = store.require_design(design_name)
        design_payload = read_artifact_json(store, design_event["path"], "design.parquet")
        responses_payload = read_artifact_json(store, data_event["path"], "responses.parquet")
        responses_payload, coverage = estimation_responses(store, data_event, responses_payload, missing_choice_policy)
        realized_task_keys = {(int(row["version"]), int(row["task_id"])) for row in responses_payload.get("responses", [])}
        identifiability = require_identifiable_design(store, design_name, stage="latent-class estimation", realized_task_keys=realized_task_keys)
        respondents = respondent_ids_from_responses(responses_payload.get("responses", []))
        covariate_names = [item.strip() for item in (covariates or "").split(",") if item.strip()]
        traits_payload = {}
        traits_path = store.root / data_event["path"] / "agent_traits.parquet"
        if covariate_names and traits_path.exists():
            traits_payload = read_table_payload(traits_path, row_key="traits")
        covariate_summary = {
            "requested": covariate_names,
            "available_rows": len(traits_payload.get("traits", [])),
            "note": "Covariates are recorded for diagnostics in this milestone; class assignment is based on choices.",
        }
        if dry_run:
            finish(
                "green estimate latent-class",
                store.root,
                {
                    "dry_run": True,
                    "method": "latent-class-mnl",
                    "would_create": name,
                    "summary": {
                        "n_response_rows": len(responses_payload.get("responses", [])),
                        "n_respondents": len(respondents),
                        "classes": classes,
                        "iterations": iterations,
                        "seed": seed,
                        "covariates": covariate_summary,
                        "coverage": coverage,
                        "identifiability": identifiability,
                    },
                },
                next_steps=phase_state(store)["recommended_next_steps"],
                human=opts.human,
            )
            return
        progress(opts, "green estimate latent-class", "start", "Fitting latent-class MNL.", data=data, name=name, classes=classes, iterations=iterations, seed=seed)
        current_state = store.state()
        analysis = fit_maxdiff_latent_class(design_payload, responses_payload, classes=class_value, seed=seed, iterations=iterations) if is_maxdiff else fit_latent_class(design_payload, responses_payload, current_state.get("interactions", {}), classes=class_value, seed=seed, iterations=iterations)
        rel_dir = Path(".green") / "models" / name
        abs_dir = store.root / rel_dir
        abs_dir.mkdir(parents=True, exist_ok=True)
        write_table_payload(abs_dir / "coefficients.parquet", analysis["coefficients"], artifact_kind="model-coefficients", project=store.project(), schema="choice-counts-coefficients-v1", row_key="coefficients")
        write_table_payload(abs_dir / "class_coefficients.parquet", analysis["class_coefficients"], artifact_kind="class-coefficients", project=store.project(), schema="class-coefficients-v1", row_key="class_coefficients")
        write_table_payload(abs_dir / "class_membership.parquet", analysis["class_membership"], artifact_kind="class-membership", project=store.project(), schema="class-membership-v1", row_key="class_membership")
        constraint_checks = [] if is_maxdiff else constraint_diagnostics(analysis["coefficients"], current_state.get("constraints", {}), current_state.get("dimensions", {}))
        diagnostics = {
            "method": analysis["method"],
            "note": "Latent-class Bradley-Terry model fitted with EM over respondent-level membership." if is_maxdiff else "Latent-class MNL fitted with EM over respondent-level class membership.",
            "n_response_rows": analysis["n_response_rows"],
            "n_tasks": analysis["n_tasks"],
            "n_respondents": analysis["n_respondents"],
            "n_classes": analysis["n_classes"],
            "selected_by": analysis["selected_by"],
            "class_weights": analysis["class_weights"],
            "ranking": analysis.get("ranking"),
            "bic": analysis.get("bic"),
            "candidate_bic": analysis.get("candidate_bic"),
            "iterations": iterations,
            "seed": seed,
            "log_likelihood": analysis["log_likelihood"],
            "converged": analysis["converged"],
            "importance": analysis["importance"],
            "constraints": constraint_checks,
            "interactions": sorted(current_state.get("interactions", {}).values(), key=lambda item: item["dimensions"]),
            "reference_levels": current_state.get("reference_levels", {}),
            "covariates": covariate_summary,
            "coverage": coverage,
            "identifiability": identifiability,
        }
        write_json(abs_dir / "diagnostics.json", diagnostics)
        artifact_hash = file_hash(abs_dir / "coefficients.parquet")
        meta = {
            "name": name,
            "kind": "model",
            "method": analysis["method"],
            "data_ref": {"name": data, "hash": data_event["artifact_hash"]},
            "design_ref": design_ref,
            "seed": seed,
            "created_at": utc_now(),
            "artifact_hash": artifact_hash,
            "path": str(rel_dir),
            "coverage": coverage,
        }
        write_json(abs_dir / "meta.json", meta)
        event = store.append_event(
            "green estimate latent-class",
            "model.estimated",
            {"name": name, "method": analysis["method"], "params": {"classes": classes, "iterations": iterations, "seed": seed, "covariates": covariate_names, "missing_choice_policy": coverage["missing_choice_policy"]}, "data_ref": meta["data_ref"], "design_ref": design_ref, "coverage": coverage, "seed": seed, "artifact_hash": artifact_hash, "path": str(rel_dir)},
        )
        meta["created_by_event"] = event["seq"]
        write_json(abs_dir / "meta.json", meta)
        progress(opts, "green estimate latent-class", "complete", "Latent-class model estimated.", event_seq=event["seq"], classes=analysis["n_classes"])
        finish("green estimate latent-class", store.root, {"model": meta, "diagnostics": diagnostics}, artifacts={"model": str(abs_dir)}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green estimate latent-class", None, exc, opts.human)


@estimate_app.command("diagnose")
def estimate_diagnose(ctx: typer.Context, model: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        model_event = require_model_event(store, model)
        diagnostics = read_artifact_json(store, model_event["path"], "diagnostics.json")
        finish("green estimate diagnose", store.root, {"model": model, "diagnostics": diagnostics}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green estimate diagnose", None, exc, opts.human)


@estimate_app.command("delete")
def estimate_delete(ctx: typer.Context, name: str, force: bool = typer.Option(False, "--force")) -> None:
    opts = ctx_opts(ctx)
    try:
        require_force(force, "Deleting a model")
        store = store_from_ctx(ctx)
        previous = require_model_event(store, name)
        event = store.append_event("green estimate delete", "artifact.deleted", {"kind": "model", "name": name, "previous": previous})
        finish("green estimate delete", store.root, {"event": event, "deleted": name}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green estimate delete", None, exc, opts.human)


@report_app.command("partworths")
def report_partworths(ctx: typer.Context, model: str, attribute: str | None = typer.Option(None, "--attribute")) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        model_event = require_model_event(store, model)
        coeffs = read_artifact_json(store, model_event["path"], "coefficients.parquet")["coefficients"]
        if attribute:
            coeffs = [row for row in coeffs if row["dimension"] == attribute]
        diagnostics = read_artifact_json(store, model_event["path"], "diagnostics.json")
        finish("green report partworths", store.root, {"model": model, "coverage": diagnostics.get("coverage"), "identifiability": diagnostics.get("identifiability"), "terms_omitted": [], "partworths": coeffs}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green report partworths", None, exc, opts.human)


@report_app.command("maxdiff")
def report_maxdiff(ctx: typer.Context, model: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        if store.project()["study_type"] != "maxdiff":
            raise ValidationFailed("MaxDiff reports require a MaxDiff project.", {"study_type": store.project()["study_type"]})
        model_event = require_model_event(store, model)
        diagnostics = read_artifact_json(store, model_event["path"], "diagnostics.json")
        ranking = diagnostics.get("ranking") or sorted(read_artifact_json(store, model_event["path"], "coefficients.parquet")["coefficients"], key=lambda row: -row["estimate"])
        finish("green report maxdiff", store.root, {"model": model, "method": diagnostics.get("method"), "ranking": ranking, "contrasts": diagnostics.get("contrasts", []), "n_tasks": diagnostics.get("n_tasks"), "n_comparisons": diagnostics.get("n_comparisons"), "log_likelihood": diagnostics.get("log_likelihood")}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green report maxdiff", None, exc, opts.human)


@report_app.command("importance")
def report_importance(ctx: typer.Context, model: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        model_event = require_model_event(store, model)
        diagnostics = read_artifact_json(store, model_event["path"], "diagnostics.json")
        finish("green report importance", store.root, {"model": model, "coverage": diagnostics.get("coverage"), "identifiability": diagnostics.get("identifiability"), "terms_omitted": [], "importance": diagnostics.get("importance", [])}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green report importance", None, exc, opts.human)


@report_app.command("segments")
def report_segments(
    ctx: typer.Context,
    model: str,
    trait: str = typer.Option(..., "--trait"),
    attribute: str | None = typer.Option(None, "--attribute"),
    method: str = typer.Option("mnl", "--method", help="Per-segment fit method: mnl (default) or choice-counts."),
) -> None:
    opts = ctx_opts(ctx)
    try:
        if method not in {"mnl", "choice-counts"}:
            raise InvalidInput("Segment method must be mnl or choice-counts.", {"method": method})
        store = store_from_ctx(ctx)
        model_event = require_model_event(store, model)
        data_ref = model_event.get("data_ref") or {}
        data_name = data_ref.get("name")
        if not data_name:
            raise ValidationFailed("Model has no data reference.", {"model": model}, "Estimate the model from imported data.")
        data_event = require_data_event(store, data_name)
        design_ref = data_event.get("design_ref") or {}
        design_name = design_ref.get("name")
        if not design_name:
            raise ValidationFailed("Data set has no design reference.", {"data": data_name}, "Import conjoint data with `--design`.")
        design_event = store.require_design(design_name)
        traits_path = store.root / data_event["path"] / "agent_traits.parquet"
        if not traits_path.exists():
            raise NotFound("agent traits", str(traits_path))

        design_payload = read_artifact_json(store, design_event["path"], "design.parquet")
        responses_payload = read_artifact_json(store, data_event["path"], "responses.parquet")
        policy = (model_event.get("params") or {}).get("missing_choice_policy")
        responses_payload, _ = estimation_responses(store, data_event, responses_payload, policy if policy != "fail" else None)
        traits_payload = read_table_payload(traits_path, row_key="traits")
        respondent_ids_by_value: dict[str, set[str]] = {}
        for row in traits_payload.get("traits", []):
            if row.get("trait_name") != trait:
                continue
            respondent_ids_by_value.setdefault(str(row.get("trait_value")), set()).add(str(row.get("respondent_id")))
        if not respondent_ids_by_value:
            raise NotFound("trait", trait)

        interactions = store.state().get("interactions", {}) if method == "mnl" else None
        segments = []
        for trait_value, respondent_ids in sorted(respondent_ids_by_value.items()):
            filtered_responses = [
                row for row in responses_payload.get("responses", [])
                if str(row.get("respondent_id")) in respondent_ids
            ]
            if method == "mnl":
                analysis = fit_mnl(design_payload, {"responses": filtered_responses}, interactions=interactions)
            else:
                analysis = estimate_choice_counts(design_payload, {"responses": filtered_responses})
            partworths = analysis["coefficients"]
            if attribute:
                partworths = [row for row in partworths if row["dimension"] == attribute]
            segments.append({
                "trait_name": trait,
                "trait_value": trait_value,
                "n_respondents": len(respondent_ids),
                "n_response_rows": len(filtered_responses),
                "method": method,
                "importance": analysis["importance"],
                "partworths": partworths,
            })
        finish(
            "green report segments",
            store.root,
            {"model": model, "data": data_name, "trait": trait, "attribute": attribute, "method": method, "segments": segments},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green report segments", None, exc, opts.human)


def infer_price_dimension(dimensions: dict, requested: str | None) -> str:
    if requested:
        dimension = dimensions.get(requested)
        if not dimension:
            raise NotFound("dimension", requested)
        if dimension.get("type") != "continuous":
            raise InvalidInput("Price dimension must be continuous.", {"dimension": requested})
        return requested
    for preferred in ("price", "cost"):
        dimension = dimensions.get(preferred)
        if dimension and dimension.get("type") == "continuous":
            return preferred
    continuous = [name for name, dimension in dimensions.items() if dimension.get("type") == "continuous"]
    if len(continuous) == 1:
        return continuous[0]
    if not continuous:
        raise ValidationFailed("No continuous price dimension found.", {}, "Add a continuous price dimension or pass --price-dimension.")
    raise ValidationFailed("Multiple continuous dimensions found.", {"dimensions": continuous}, "Pass --price-dimension explicitly.")


def calculate_wtp(coefficients: list[dict], dimensions: dict, price_dimension: str, attribute: str | None = None) -> dict:
    price_rows = []
    for row in coefficients:
        if row.get("dimension") != price_dimension:
            continue
        try:
            price_rows.append((float(row["level"]), float(row["estimate"])))
        except (TypeError, ValueError) as exc:
            raise ValidationFailed("Price coefficients must have numeric levels and estimates.", {"row": row}) from exc
    if len(price_rows) < 2:
        raise ValidationFailed("WTP requires at least two price levels.", {"price_dimension": price_dimension})
    price_rows = sorted(price_rows)
    x_mean = sum(price for price, _ in price_rows) / len(price_rows)
    y_mean = sum(utility for _, utility in price_rows) / len(price_rows)
    denominator = sum((price - x_mean) ** 2 for price, _ in price_rows)
    if denominator == 0:
        raise ValidationFailed("Price levels do not vary.", {"price_dimension": price_dimension})
    slope = sum((price - x_mean) * (utility - y_mean) for price, utility in price_rows) / denominator
    if slope >= 0:
        raise ValidationFailed("Price utility slope must be negative to compute WTP.", {"price_dimension": price_dimension, "price_slope": slope}, "Check the price monotonicity constraint or model estimates.")

    rows = []
    for row in coefficients:
        dim = row.get("dimension")
        if dim == price_dimension or row.get("interaction"):
            continue
        if attribute and dim != attribute:
            continue
        if dimensions.get(str(dim), {}).get("type") == "continuous":
            continue
        estimate = float(row["estimate"])
        rows.append({
            "dimension": dim,
            "level": row.get("level"),
            "estimate": estimate,
            "wtp": -estimate / slope,
            "price_dimension": price_dimension,
            "price_slope": slope,
        })
    return {
        "price_dimension": price_dimension,
        "price_slope": slope,
        "price_levels": [{"price": price, "utility": utility} for price, utility in price_rows],
        "wtp": sorted(rows, key=lambda item: (str(item["dimension"]), str(item["level"]))),
    }


@report_app.command("wtp")
def report_wtp(
    ctx: typer.Context,
    model: str,
    price_dimension: str | None = typer.Option(None, "--price-dimension"),
    attribute: str | None = typer.Option(None, "--attribute"),
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        model_event = require_model_event(store, model)
        dimensions = store.state().get("dimensions", {})
        resolved_price_dimension = infer_price_dimension(dimensions, price_dimension)
        coefficients = read_artifact_json(store, model_event["path"], "coefficients.parquet")["coefficients"]
        payload = calculate_wtp(coefficients, dimensions, resolved_price_dimension, attribute)
        diagnostics = read_artifact_json(store, model_event["path"], "diagnostics.json")
        finish("green report wtp", store.root, {"model": model, "coverage": diagnostics.get("coverage"), "identifiability": diagnostics.get("identifiability"), "terms_omitted": [], **payload}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green report wtp", None, exc, opts.human)


def report_payload(store: Store, kind: str, input_name: str, attribute: str | None = None, *, threshold: float = 0.5, max_items: int = 3) -> dict:
    if kind in {"gabor-granger", "van-westendorp", "kano", "turf"}:
        data_event = require_data_event(store, input_name)
        rows = read_artifact_json(store, data_event["path"], "responses.parquet").get("responses", [])
        result = {
            "gabor-granger": lambda: analyze_gabor_granger(rows, threshold),
            "van-westendorp": lambda: analyze_van_westendorp(rows),
            "kano": lambda: analyze_kano(rows),
            "turf": lambda: analyze_turf(rows, max_items),
        }[kind]()
        return {"kind": kind, "input": input_name, "provenance": {"data_ref": {"name": input_name, "hash": data_event["artifact_hash"]}}, **result}
    model_event = require_model_event(store, input_name)
    diagnostics = read_artifact_json(store, model_event["path"], "diagnostics.json")
    provenance = {
        "model_ref": {"name": input_name, "hash": model_event["artifact_hash"]},
        "data_ref": model_event.get("data_ref"),
        "design_ref": model_event.get("design_ref"),
        "coverage": diagnostics.get("coverage") or model_event.get("coverage"),
        "identifiability": diagnostics.get("identifiability"),
        "terms_omitted": [],
    }
    if kind == "importance":
        return {"kind": kind, "input": input_name, "provenance": provenance, "importance": diagnostics.get("importance", [])}
    if kind == "maxdiff":
        if store.project()["study_type"] != "maxdiff":
            raise InvalidInput("MaxDiff reports require a MaxDiff project.", {"study_type": store.project()["study_type"]})
        return {"kind": kind, "input": input_name, "provenance": provenance, "ranking": diagnostics.get("ranking", []), "contrasts": diagnostics.get("contrasts", []), "n_tasks": diagnostics.get("n_tasks"), "n_comparisons": diagnostics.get("n_comparisons"), "log_likelihood": diagnostics.get("log_likelihood")}
    if kind == "partworths":
        coeffs = read_artifact_json(store, model_event["path"], "coefficients.parquet")["coefficients"]
        if attribute:
            coeffs = [row for row in coeffs if row["dimension"] == attribute]
        return {"kind": kind, "input": input_name, "attribute": attribute, "provenance": provenance, "partworths": coeffs}
    if kind == "wtp":
        dimensions = store.state().get("dimensions", {})
        price_dimension = infer_price_dimension(dimensions, None)
        coefficients = read_artifact_json(store, model_event["path"], "coefficients.parquet")["coefficients"]
        return {"kind": kind, "input": input_name, "attribute": attribute, "provenance": provenance, **calculate_wtp(coefficients, dimensions, price_dimension, attribute)}
    raise InvalidInput("Report kind is not implemented.", {"kind": kind}, "Use `importance`, `partworths`, `wtp`, or `maxdiff`.")


def _special_report(ctx: typer.Context, data: str, kind: str, *, threshold: float = 0.5, max_items: int = 3) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        expected = {"gabor-granger": "gabor-granger", "van-westendorp": "van-westendorp", "kano": "kano", "turf": "turf"}[kind]
        if store.project()["study_type"] != expected:
            raise InvalidInput(f"This report requires a {expected} project.", {"study_type": store.project()["study_type"]})
        event = require_data_event(store, data)
        rows = read_artifact_json(store, event["path"], "responses.parquet").get("responses", [])
        if kind == "gabor-granger":
            result = analyze_gabor_granger(rows, threshold)
        elif kind == "van-westendorp":
            result = analyze_van_westendorp(rows)
        elif kind == "kano":
            result = analyze_kano(rows)
        else:
            result = analyze_turf(rows, max_items)
        finish(f"green report {kind}", store.root, {"data": data, **result}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail(f"green report {kind}", None, exc, opts.human)


@report_app.command("gabor-granger")
def report_gabor_granger(ctx: typer.Context, data: str, threshold: float = typer.Option(0.5, "--threshold")) -> None:
    _special_report(ctx, data, "gabor-granger", threshold=threshold)


@report_app.command("van-westendorp")
def report_van_westendorp(ctx: typer.Context, data: str) -> None:
    _special_report(ctx, data, "van-westendorp")


@report_app.command("kano")
def report_kano(ctx: typer.Context, data: str) -> None:
    _special_report(ctx, data, "kano")


@report_app.command("turf")
def report_turf(ctx: typer.Context, data: str, max_items: int = typer.Option(3, "--max-items", min=1)) -> None:
    _special_report(ctx, data, "turf", max_items=max_items)


def render_report_markdown(payload: dict) -> str:
    def fmt_number(value: object) -> str:
        if value is None:
            return "-"
        if isinstance(value, int):
            return str(value)
        if isinstance(value, float):
            return f"{value:.4f}"
        return str(value)

    lines = [f"# green {payload['kind']} report", "", f"Input: `{payload['input']}`", ""]
    if payload["kind"] == "importance":
        lines.extend(["| Dimension | Importance | Range |", "|---|---:|---:|"])
        for row in payload.get("importance", []):
            lines.append(f"| {row['dimension']} | {row['importance']:.4f} | {row['range']:.4f} |")
    elif payload["kind"] == "partworths":
        lines.extend(["| Dimension | Level | Estimate | Choice rate | Shown | Chosen |", "|---|---|---:|---:|---:|---:|"])
        for row in payload.get("partworths", []):
            lines.append(
                f"| {row['dimension']} | {row['level']} | {fmt_number(row['estimate'])} | "
                f"{fmt_number(row.get('choice_rate'))} | {fmt_number(row.get('shown'))} | {fmt_number(row.get('chosen'))} |"
            )
    elif payload["kind"] == "wtp":
        lines.extend([f"Price dimension: `{payload['price_dimension']}`", f"Price slope: `{fmt_number(payload['price_slope'])}`", ""])
        lines.extend(["| Dimension | Level | Utility | WTP |", "|---|---|---:|---:|"])
        for row in payload.get("wtp", []):
            lines.append(f"| {row['dimension']} | {row['level']} | {fmt_number(row['estimate'])} | {fmt_number(row['wtp'])} |")
    elif payload["kind"] == "maxdiff":
        lines.extend(["| Rank | Item | Utility | SE | Preference share | Best − worst |", "|---:|---|---:|---:|---:|---:|"])
        for row in payload.get("ranking", []):
            lines.append(f"| {row['rank']} | {row.get('item_label') or row['level']} | {fmt_number(row['estimate'])} | {fmt_number(row.get('standard_error'))} | {100 * row.get('preference_share', 0):.1f}% | {row.get('best_minus_worst', 0)} |")
    else:
        lines.extend(["```json", json.dumps({key: value for key, value in payload.items() if key != "provenance"}, indent=2), "```"])
    lines.append("")
    return "\n".join(lines)


def render_report_svg(payload: dict) -> str:
    if payload["kind"] == "van-westendorp" and payload.get("curves"):
        return render_van_westendorp_svg(payload)
    if payload["kind"] == "maxdiff":
        rows = [{"label": row.get("item_label") or row["level"], "value": float(row["estimate"]), "se": float(row.get("standard_error") or 0)} for row in payload.get("ranking", [])]
        title = "MaxDiff utilities with 95% confidence intervals"
    elif payload["kind"] == "importance":
        rows = [{"label": row["dimension"], "value": float(row["importance"]), "se": 0.0} for row in payload.get("importance", [])]
        title = "Relative attribute importance"
    elif payload["kind"] == "partworths":
        rows = [{"label": f"{row['dimension']}: {row['level']}", "value": float(row["estimate"]), "se": float(row.get("standard_error") or 0)} for row in payload.get("partworths", []) if not row.get("interaction")]
        title = "Part-worth utilities"
    elif payload["kind"] == "wtp":
        rows = [{"label": f"{row['dimension']}: {row['level']}", "value": float(row["wtp"]), "se": 0.0} for row in payload.get("wtp", [])]
        title = "Willingness to pay"
    elif payload["kind"] == "gabor-granger":
        rows = [{"label": f"${row['price']:g}", "value": float(row["monotone_rate"]), "se": 0.0} for row in payload.get("curve", [])]
        title = "Purchase intent by price"
    elif payload["kind"] == "van-westendorp":
        rows = [{"label": key, "value": float(value["price"]), "se": 0.0} for key, value in payload.get("points", {}).items()]
        title = "Van Westendorp price points"
    elif payload["kind"] == "kano":
        rows = [{"label": row["feature_id"], "value": float(row.get("satisfaction") or 0), "se": 0.0} for row in payload.get("features", [])]
        title = "Kano satisfaction coefficients"
    else:
        rows = [{"label": "+".join(row["items"]), "value": float(row["reach_rate"]), "se": 0.0} for row in payload.get("solutions", [])[:10]]
        title = "TURF reach"
    width, left, right, top, row_height = 900, 300, 40, 64, 42
    height = top + max(1, len(rows)) * row_height + 58
    lows = [row["value"] - 1.96 * row["se"] for row in rows] + [0.0]
    highs = [row["value"] + 1.96 * row["se"] for row in rows] + [0.0]
    low, high = min(lows), max(highs)
    padding = max((high - low) * 0.08, 0.05)
    low, high = low - padding, high + padding
    scale = (width - left - right) / (high - low)
    xpos = lambda value: left + (value - low) * scale
    zero = xpos(0.0)
    pieces = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img">', '<style>text{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;fill:#1b211d}.ci{stroke:#36794e;stroke-width:3}.point{fill:#193d29}.zero{stroke:#8b978f;stroke-dasharray:4 4}.axis{stroke:#8b978f}</style>', f'<text x="20" y="30" font-size="20" font-weight="700">{html.escape(title)}</text>', f'<line class="zero" x1="{zero:.1f}" y1="45" x2="{zero:.1f}" y2="{height - 38}"/>']
    for index, row in enumerate(rows):
        y = top + index * row_height
        lo, hi, point = xpos(row["value"] - 1.96 * row["se"]), xpos(row["value"] + 1.96 * row["se"]), xpos(row["value"])
        pieces.extend([f'<text x="{left - 14}" y="{y + 5}" text-anchor="end" font-size="13">{html.escape(row["label"])}</text>', f'<line class="ci" x1="{lo:.1f}" y1="{y}" x2="{hi:.1f}" y2="{y}"/>', f'<circle class="point" cx="{point:.1f}" cy="{y}" r="5"/>'])
    pieces.extend([f'<line class="axis" x1="{left}" y1="{height - 35}" x2="{width - right}" y2="{height - 35}"/>', f'<text x="{left}" y="{height - 14}" font-size="11">{low:.2f}</text>', f'<text x="{width - right}" y="{height - 14}" text-anchor="end" font-size="11">{high:.2f}</text>', '</svg>'])
    return "\n".join(pieces) + "\n"


def render_van_westendorp_svg(payload: dict) -> str:
    curves = payload["curves"]
    width, height, left, right, top, bottom = 900, 520, 76, 30, 72, 66
    prices = [float(row["price"]) for row in curves]
    low, high = min(prices), max(prices)
    x = lambda price: left + (float(price) - low) * (width - left - right) / (high - low or 1)
    y = lambda share: top + (1 - float(share)) * (height - top - bottom)
    series = [
        ("too_cheap", "Too cheap", "#2f6f9f"),
        ("bargain", "Bargain", "#36794e"),
        ("expensive", "Expensive", "#b66b13"),
        ("too_expensive", "Too expensive", "#9b3d49"),
    ]
    pieces = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-labelledby="title desc">',
        '<title id="title">Van Westendorp price sensitivity curves</title>',
        '<desc id="desc">Four empirical price-perception curves with marginal cheapness and marginal expensiveness marking the acceptable range.</desc>',
        '<style>text{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;fill:#1b211d}.axis{stroke:#758078}.grid{stroke:#dbe5de}.range{fill:#edf6f0}.marker{stroke:#667168;stroke-dasharray:5 4}.label{font-size:12px}</style>',
        '<rect width="100%" height="100%" fill="white"/>',
        '<text x="24" y="32" font-size="20" font-weight="700">Van Westendorp price sensitivity meter</text>',
    ]
    points = payload.get("points", {})
    pmc = float(points.get("PMC", {}).get("price", low))
    pme = float(points.get("PME", {}).get("price", high))
    pieces.append(f'<rect class="range" x="{x(pmc):.1f}" y="{top}" width="{max(0, x(pme) - x(pmc)):.1f}" height="{height - top - bottom}"/>')
    for tick in (0, 0.25, 0.5, 0.75, 1):
        pieces.extend([f'<line class="grid" x1="{left}" y1="{y(tick):.1f}" x2="{width-right}" y2="{y(tick):.1f}"/>', f'<text x="{left-12}" y="{y(tick)+4:.1f}" text-anchor="end" font-size="11">{tick:.0%}</text>'])
    pieces.extend([f'<line class="axis" x1="{left}" y1="{top}" x2="{left}" y2="{height-bottom}"/>', f'<line class="axis" x1="{left}" y1="{height-bottom}" x2="{width-right}" y2="{height-bottom}"/>'])
    for price in sorted({low, pmc, pme, high}):
        pieces.append(f'<text x="{x(price):.1f}" y="{height-bottom+22}" text-anchor="middle" font-size="11">${price:g}</text>')
    for key, label, color in series:
        path = " ".join(("M" if index == 0 else "L") + f" {x(row['price']):.1f} {y(row[key]):.1f}" for index, row in enumerate(curves))
        pieces.append(f'<path d="{path}" fill="none" stroke="{color}" stroke-width="3" stroke-linejoin="round"/>')
    for key, anchor in (("PMC", "end"), ("PME", "start")):
        price = float(points.get(key, {}).get("price", low))
        offset = -6 if anchor == "end" else 6
        pieces.extend([f'<line class="marker" x1="{x(price):.1f}" y1="{top}" x2="{x(price):.1f}" y2="{height-bottom}"/>', f'<text x="{x(price)+offset:.1f}" y="{top+16}" text-anchor="{anchor}" font-size="11" font-weight="700">{key} ${price:g}</text>'])
    legend_x = left
    for index, (_, label, color) in enumerate(series):
        lx = legend_x + index * 190
        pieces.extend([f'<line x1="{lx}" y1="{height-20}" x2="{lx+25}" y2="{height-20}" stroke="{color}" stroke-width="3"/>', f'<text class="label" x="{lx+32}" y="{height-16}">{label}</text>'])
    pieces.append('</svg>')
    return "\n".join(pieces) + "\n"


def render_report_html(payload: dict, svg: str) -> str:
    provenance = html.escape(json.dumps(payload.get("provenance", {}), indent=2))
    return f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>green {html.escape(payload["kind"])} report</title><style>body{{max-width:960px;margin:40px auto;padding:0 24px;color:#1b211d;font:16px/1.6 system-ui,sans-serif}}h1{{font-family:Georgia,serif;color:#36794e}}svg{{max-width:100%;height:auto}}details{{margin-top:28px}}pre{{overflow:auto;background:#edf6f0;padding:16px}}</style></head><body><h1>green {html.escape(payload["kind"])} report</h1><p>Model: <code>{html.escape(payload["input"])}</code></p>{svg}<details><summary>Provenance</summary><pre>{provenance}</pre></details></body></html>\n'


@report_app.command("save")
def report_save(
    ctx: typer.Context,
    name: str = typer.Option(..., "--name"),
    kind: str = typer.Option(..., "--kind"),
    input_name: str = typer.Option(..., "--input"),
    attribute: str | None = typer.Option(None, "--attribute"),
    threshold: float = typer.Option(0.5, "--threshold", min=0, max=1),
    max_items: int = typer.Option(3, "--max-items", min=1),
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        validate_name(name, "report")
        if name in store.state()["reports"]:
            raise AlreadyExists("report", name)
        payload = report_payload(store, kind, input_name, attribute, threshold=threshold, max_items=max_items)
        rel_dir = Path(".green") / "reports" / name
        abs_dir = store.root / rel_dir
        abs_dir.mkdir(parents=True, exist_ok=True)
        write_json(abs_dir / "data.json", payload)
        (abs_dir / "report.md").write_text(render_report_markdown(payload), encoding="utf-8")
        svg = render_report_svg(payload)
        (abs_dir / "plot.svg").write_text(svg, encoding="utf-8")
        (abs_dir / "report.html").write_text(render_report_html(payload, svg), encoding="utf-8")
        artifact_hash = file_hash(abs_dir / "data.json")
        special = kind in {"gabor-granger", "van-westendorp", "kano", "turf"}
        input_hash = payload["provenance"]["data_ref"]["hash"] if special else payload["provenance"]["model_ref"]["hash"]
        meta = {
            "name": name,
            "kind": kind,
            "input_ref": input_name,
            "created_at": utc_now(),
            "artifact_hash": artifact_hash,
            "path": str(rel_dir),
            "input_hash": input_hash,
            "data_ref": payload["provenance"].get("data_ref"),
            "design_ref": payload["provenance"].get("design_ref"),
        }
        write_json(abs_dir / "meta.json", meta)
        event = store.append_event(
            "green report save",
            "report.generated",
            {"name": name, "kind": kind, "params": {"attribute": attribute, "threshold": threshold if kind == "gabor-granger" else None, "max_items": max_items if kind == "turf" else None}, "input_ref": input_name, "input_hash": meta["input_hash"], "data_ref": meta["data_ref"], "design_ref": meta["design_ref"], "artifact_hash": artifact_hash, "path": str(rel_dir)},
        )
        meta["created_by_event"] = event["seq"]
        write_json(abs_dir / "meta.json", meta)
        finish("green report save", store.root, {"report": meta, "data": payload}, artifacts={"report": str(abs_dir / "report.md"), "html": str(abs_dir / "report.html"), "plot": str(abs_dir / "plot.svg"), "data": str(abs_dir / "data.json")}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green report save", None, exc, opts.human)


def report_inventory(store: Store, required: list[str] | None = None) -> dict:
    state = store.state()
    source_events = {
        event.get("payload", {}).get("name"): event.get("seq")
        for event in store.read_events()
        if event.get("type") == "report.generated"
    }
    records = []
    issues = []
    for name, event in sorted(state.get("reports", {}).items()):
        data_path = store.root / event["path"] / "data.json"
        model = state.get("models", {}).get(event.get("input_ref"))
        direct_data = state.get("data", {}).get(event.get("input_ref")) if event.get("kind") in {"gabor-granger", "van-westendorp", "kano", "turf"} else None
        model_data_ref = (model or {}).get("data_ref") or {}
        model_design_ref = (model or {}).get("design_ref") or {}
        current_data = direct_data or state.get("data", {}).get(model_data_ref.get("name"))
        current_design = state.get("designs", {}).get(model_design_ref.get("name"))
        data_fresh = bool(direct_data) or bool(current_data and current_data.get("artifact_hash") == model_data_ref.get("hash"))
        design_fresh = bool(direct_data) or bool(current_design and current_design.get("artifact_hash") == model_design_ref.get("hash"))
        quality_valid = False
        if current_data:
            quality_path = store.root / current_data["path"] / "quality.json"
            if quality_path.exists():
                try:
                    quality_payload = json.loads(quality_path.read_text(encoding="utf-8"))
                    quality_valid = bool(quality_payload.get("valid") and quality_payload.get("data_hash") == current_data.get("artifact_hash"))
                except json.JSONDecodeError:
                    quality_valid = False
        model_converged = bool(direct_data)
        if model:
            diagnostics_path = store.root / model["path"] / "diagnostics.json"
            if diagnostics_path.exists():
                diagnostics = json.loads(diagnostics_path.read_text(encoding="utf-8"))
                model_converged = diagnostics.get("converged") is not False
        exists = data_path.exists()
        nonempty = exists and data_path.stat().st_size > 0
        observed_hash = file_hash(data_path) if nonempty else None
        integrity_ok = observed_hash == event.get("artifact_hash")
        fresh = bool((model and event.get("input_hash") == model.get("artifact_hash")) or (direct_data and event.get("input_hash") == direct_data.get("artifact_hash")))
        record = {
            "name": name,
            "kind": event.get("kind"),
            "estimation_run": event.get("input_ref"),
            "path": str(data_path.resolve()),
            "format": "json",
            "exists": exists,
            "nonempty": nonempty,
            "fresh": fresh,
            "data_fresh": data_fresh,
            "design_fresh": design_fresh,
            "quality_valid": quality_valid,
            "model_converged": model_converged,
            "integrity_ok": integrity_ok,
            "source_event": source_events.get(name),
            "content_hash": event.get("artifact_hash"),
            "observed_hash": observed_hash,
            "model_hash": event.get("input_hash"),
            "data_ref": event.get("data_ref"),
            "design_ref": event.get("design_ref"),
        }
        records.append(record)
        if not exists or not nonempty:
            issues.append({"code": "REPORT_MISSING_OR_EMPTY", "report": name, "path": str(data_path)})
        elif not integrity_ok:
            issues.append({"code": "REPORT_HASH_MISMATCH", "report": name, "expected": event.get("artifact_hash"), "observed": observed_hash})
        if not fresh:
            issues.append({"code": "REPORT_STALE", "report": name, "model": event.get("input_ref")})
        if not data_fresh:
            issues.append({"code": "REPORT_DATA_STALE", "report": name, "data_ref": model_data_ref})
        if not design_fresh:
            issues.append({"code": "REPORT_DESIGN_STALE", "report": name, "design_ref": model_design_ref})
        if not quality_valid:
            issues.append({"code": "REPORT_DATA_QUALITY_UNVERIFIED", "report": name, "data_ref": model_data_ref})
        if not model_converged:
            issues.append({"code": "REPORT_MODEL_NOT_CONVERGED", "report": name, "model": event.get("input_ref")})
    required_kinds = required or []
    valid_kinds = {row["kind"] for row in records if row["exists"] and row["nonempty"] and row["fresh"] and row["integrity_ok"] and row["data_fresh"] and row["design_fresh"] and row["quality_valid"] and row["model_converged"]}
    missing = [kind for kind in required_kinds if kind not in valid_kinds]
    issues.extend({"code": "REQUIRED_REPORT_MISSING", "kind": kind} for kind in missing)
    return {"valid": not issues, "reports": records, "required": required_kinds, "missing": missing, "issues": issues}


@report_app.command("list")
def report_list(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        inventory = report_inventory(store, required=required_report_kinds(store.state()))
        finish("green report list", store.root, inventory, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green report list", None, exc, opts.human)


@report_app.command("delete")
def report_delete(ctx: typer.Context, name: str, force: bool = typer.Option(False, "--force")) -> None:
    opts = ctx_opts(ctx)
    try:
        require_force(force, "Deleting a report")
        store = store_from_ctx(ctx)
        previous = store.state().get("reports", {}).get(name)
        if not previous:
            raise NotFound("report", name)
        event = store.append_event("green report delete", "artifact.deleted", {"kind": "report", "name": name, "previous": previous})
        finish("green report delete", store.root, {"event": event, "deleted": name}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green report delete", None, exc, opts.human)


@market_app.command("create")
def market_create(ctx: typer.Context, name: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        validate_name(name, "market")
        if name in store.state()["markets"]:
            raise AlreadyExists("market", name)
        rel_dir = Path(".green") / "markets" / name
        abs_dir = store.root / rel_dir
        abs_dir.mkdir(parents=True, exist_ok=True)
        definition = {"name": name, "products": {}}
        write_json(abs_dir / "definition.json", definition)
        event = store.append_event("green market create", "market.created", {"name": name})
        finish("green market create", store.root, {"market": definition, "event": event}, artifacts={"market": str(abs_dir / "definition.json")}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green market create", None, exc, opts.human)


@market_app.command("list")
def market_list(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        finish("green market list", store.root, {"markets": sorted(store.state()["markets"].values(), key=lambda item: item["name"])}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green market list", None, exc, opts.human)


@market_app.command("clone")
def market_clone(ctx: typer.Context, from_name: str, to_name: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        source = require_market_state(store, from_name)
        validate_name(to_name, "market")
        if to_name in store.state()["markets"]:
            raise AlreadyExists("market", to_name)
        event = store.append_event("green market clone", "market.cloned", {"from": from_name, "to": to_name, "products": source.get("products", {})})
        cloned = require_market_state(store, to_name)
        rel_dir = Path(".green") / "markets" / to_name
        write_json(store.root / rel_dir / "definition.json", cloned)
        finish("green market clone", store.root, {"event": event, "market": cloned}, artifacts={"market": str(store.root / rel_dir / "definition.json")}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green market clone", None, exc, opts.human)


@market_app.command("delete")
def market_delete(ctx: typer.Context, name: str, force: bool = typer.Option(False, "--force")) -> None:
    opts = ctx_opts(ctx)
    try:
        require_force(force, "Deleting a market")
        store = store_from_ctx(ctx)
        previous = require_market_state(store, name)
        event = store.append_event("green market delete", "market.deleted", {"name": name, "previous": previous})
        finish("green market delete", store.root, {"event": event, "deleted": name}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green market delete", None, exc, opts.human)


@market_app.command("add-product")
def market_add_product(ctx: typer.Context, market: str, product: str, values: list[str]) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        market_state = require_market_state(store, market)
        validate_name(product, "product")
        if product in market_state["products"]:
            raise AlreadyExists("product", product)
        parsed = parse_key_values(values, "Use e.g. brand=Dell ram=32GB.")
        store.append_event("green market add-product", "market.product.added", {"market": market, "product": product, "values": parsed})
        updated = require_market_state(store, market)
        rel_dir = Path(".green") / "markets" / market
        write_json(store.root / rel_dir / "definition.json", updated)
        finish("green market add-product", store.root, {"market": updated}, artifacts={"market": str(store.root / rel_dir / "definition.json")}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green market add-product", None, exc, opts.human)


@market_app.command("update-product")
def market_update_product(ctx: typer.Context, market: str, product: str, values: list[str]) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        market_state = require_market_state(store, market)
        if product not in market_state["products"]:
            raise NotFound("product", product)
        parsed = parse_key_values(values, "Use e.g. brand=Dell ram=32GB.")
        previous = dict(market_state["products"][product])
        store.append_event("green market update-product", "market.product.updated", {"market": market, "product": product, "values": parsed, "previous": previous})
        updated = require_market_state(store, market)
        rel_dir = Path(".green") / "markets" / market
        write_json(store.root / rel_dir / "definition.json", updated)
        finish("green market update-product", store.root, {"market": updated}, artifacts={"market": str(store.root / rel_dir / "definition.json")}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green market update-product", None, exc, opts.human)


@market_app.command("remove-product")
def market_remove_product(ctx: typer.Context, market: str, product: str, force: bool = typer.Option(False, "--force")) -> None:
    opts = ctx_opts(ctx)
    try:
        require_force(force, "Removing a market product")
        store = store_from_ctx(ctx)
        market_state = require_market_state(store, market)
        if product not in market_state["products"]:
            raise NotFound("product", product)
        previous = market_state["products"][product]
        store.append_event("green market remove-product", "market.product.removed", {"market": market, "product": product, "previous": previous})
        updated = require_market_state(store, market)
        rel_dir = Path(".green") / "markets" / market
        write_json(store.root / rel_dir / "definition.json", updated)
        finish("green market remove-product", store.root, {"market": updated}, artifacts={"market": str(store.root / rel_dir / "definition.json")}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green market remove-product", None, exc, opts.human)


@market_app.command("show")
def market_show(ctx: typer.Context, name: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        finish("green market show", store.root, {"market": require_market_state(store, name)}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green market show", None, exc, opts.human)


def parse_vary_ref(value: str) -> tuple[str, str]:
    if "." not in value:
        raise InvalidInput("Vary reference must be product.attribute.", {"vary": value}, "Use e.g. --vary dell.price.")
    product, attribute = value.split(".", 1)
    if not product or not attribute:
        raise InvalidInput("Vary reference must be product.attribute.", {"vary": value}, "Use e.g. --vary dell.price.")
    return product, attribute


def parse_range_values(value: str) -> list[float]:
    parts = value.split(":")
    if len(parts) != 3:
        raise InvalidInput("Range must use A:B:step syntax.", {"range": value})
    try:
        start, stop, step = [float(part) for part in parts]
    except ValueError as exc:
        raise InvalidInput("Range values must be numeric.", {"range": value}) from exc
    if step == 0:
        raise InvalidInput("Range step cannot be zero.", {"range": value})
    if (stop - start) * step < 0:
        raise InvalidInput("Range step direction does not reach stop.", {"range": value})
    values = []
    current = start
    epsilon = abs(step) / 1_000_000
    if step > 0:
        while current <= stop + epsilon:
            values.append(round(current, 10))
            current += step
    else:
        while current >= stop - epsilon:
            values.append(round(current, 10))
            current += step
    return values


def sensitivity_values(dimensions: dict, attribute: str, range_: str | None, values: str | None) -> list[object]:
    if range_ and values:
        raise InvalidInput("Use either --range or --values, not both.", {"range": range_, "values": values})
    dimension = dimensions.get(attribute)
    if not dimension:
        raise NotFound("dimension", attribute)
    if range_:
        return parse_range_values(range_)
    if values:
        raw_values = [item.strip() for item in values.split(",") if item.strip()]
        if not raw_values:
            raise InvalidInput("Values cannot be empty.", {"values": values})
        if dimension.get("type") == "continuous":
            return [float(item) for item in raw_values]
        return raw_values
    if dimension.get("type") == "continuous":
        return continuous_candidates(dimension)
    return [str(level) for level in dimension.get("levels", [])]


def candidate_values_for_attribute(dimensions: dict, attribute: str) -> list[object]:
    return sensitivity_values(dimensions, attribute, None, None)


def product_row_from_simulation(simulation: dict, product: str) -> dict | None:
    return next((row for row in simulation.get("products", []) if row.get("product") == product), None)


@market_app.command("simulate")
def market_simulate(
    ctx: typer.Context,
    model: str,
    market: str = typer.Option(..., "--market"),
    rule: str = typer.Option("share", "--rule"),
    draws: int | None = typer.Option(None, "--draws"),
    seed: int | None = typer.Option(None, "--seed"),
) -> None:
    opts = ctx_opts(ctx)
    try:
        if rule not in {"share", "first-choice", "rfc"}:
            raise InvalidInput("Unsupported market simulation rule.", {"rule": rule}, "Use share, first-choice, or rfc.")
        if draws is not None and draws < 1:
            raise InvalidInput("Draws must be positive.", {"draws": draws})
        store = store_from_ctx(ctx)
        model_event = require_model_event(store, model)
        market_state = require_market_state(store, market)
        coeffs = read_artifact_json(store, model_event["path"], "coefficients.parquet")
        dimensions = store.state().get("dimensions", {})
        result = simulate_market(coeffs, market_state, rule, draws=draws, seed=seed, dimensions=dimensions)
        finish("green market simulate", store.root, {"model": model, "simulation": result}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green market simulate", None, exc, opts.human)


@market_app.command("sensitivity")
def market_sensitivity(
    ctx: typer.Context,
    model: str,
    market: str = typer.Option(..., "--market"),
    vary: str = typer.Option(..., "--vary"),
    range_: str | None = typer.Option(None, "--range"),
    values: str | None = typer.Option(None, "--values"),
    rule: str = typer.Option("share", "--rule"),
) -> None:
    opts = ctx_opts(ctx)
    try:
        if rule not in {"share", "first-choice", "rfc"}:
            raise InvalidInput("Unsupported market simulation rule.", {"rule": rule}, "Use share, first-choice, or rfc.")
        store = store_from_ctx(ctx)
        product, attribute = parse_vary_ref(vary)
        model_event = require_model_event(store, model)
        market_state = require_market_state(store, market)
        if product not in market_state["products"]:
            raise NotFound("product", product)
        values_to_try = sensitivity_values(store.state().get("dimensions", {}), attribute, range_, values)
        if not values_to_try:
            raise ValidationFailed("No sensitivity values available.", {"attribute": attribute}, "Pass --values or --range.")
        coeffs = read_artifact_json(store, model_event["path"], "coefficients.parquet")
        dimensions = store.state().get("dimensions", {})
        rows = []
        baseline = simulate_market(coeffs, market_state, "share" if rule == "rfc" else rule, dimensions=dimensions)
        baseline_product = next((row for row in baseline.get("products", []) if row["product"] == product), None)
        baseline_share = baseline_product.get("share") if baseline_product else None
        for candidate in values_to_try:
            varied_market = json.loads(json.dumps(market_state))
            varied_market["products"][product][attribute] = candidate
            simulation = simulate_market(coeffs, varied_market, "share" if rule == "rfc" else rule, dimensions=dimensions)
            product_row = next((row for row in simulation.get("products", []) if row["product"] == product), None)
            rows.append({
                "product": product,
                "attribute": attribute,
                "value": candidate,
                "utility": product_row.get("utility") if product_row else None,
                "share": product_row.get("share") if product_row else None,
                "share_delta": (product_row.get("share") - baseline_share) if product_row and baseline_share is not None else None,
                "simulation": simulation,
            })
        result = {
            "market": market,
            "rule": rule,
            "vary": {"product": product, "attribute": attribute},
            "baseline_share": baseline_share,
            "values": rows,
        }
        finish("green market sensitivity", store.root, {"model": model, "sensitivity": result}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green market sensitivity", None, exc, opts.human)


@market_app.command("optimize")
def market_optimize(
    ctx: typer.Context,
    model: str,
    market: str = typer.Option(..., "--market"),
    product: str = typer.Option(..., "--product"),
    maximize: str = typer.Option("share", "--maximize"),
    method: str = typer.Option("grid", "--method"),
    attributes: str | None = typer.Option(None, "--attributes"),
    top: int = typer.Option(10, "--top"),
) -> None:
    opts = ctx_opts(ctx)
    try:
        if method != "grid":
            raise InvalidInput("Unsupported optimization method.", {"method": method}, "Use grid.")
        if maximize not in {"share", "revenue"}:
            raise InvalidInput("Unsupported objective.", {"maximize": maximize}, "Use share or revenue.")
        if top < 1:
            raise InvalidInput("Top must be positive.", {"top": top})
        store = store_from_ctx(ctx)
        state = store.state()
        dimensions = state.get("dimensions", {})
        model_event = require_model_event(store, model)
        market_state = require_market_state(store, market)
        if product not in market_state["products"]:
            raise NotFound("product", product)
        if attributes:
            optimize_attributes = [item.strip() for item in attributes.split(",") if item.strip()]
        else:
            optimize_attributes = sorted(dimensions)
        if not optimize_attributes:
            raise ValidationFailed("No attributes available to optimize.", {}, "Add dimensions or pass --attributes.")
        unknown = [attribute for attribute in optimize_attributes if attribute not in dimensions]
        if unknown:
            raise NotFound("dimension", ",".join(unknown))

        grids = []
        for attribute in optimize_attributes:
            values = candidate_values_for_attribute(dimensions, attribute)
            if not values:
                raise ValidationFailed("No candidate values available for attribute.", {"attribute": attribute})
            grids.append((attribute, values))

        price_dimension = infer_price_dimension(dimensions, None) if maximize == "revenue" else None
        coeffs = read_artifact_json(store, model_event["path"], "coefficients.parquet")
        baseline = simulate_market(coeffs, market_state, "share", dimensions=dimensions)
        baseline_row = product_row_from_simulation(baseline, product)
        candidates = []
        for combination in itertools.product(*[values for _, values in grids]):
            varied_market = json.loads(json.dumps(market_state))
            config = dict(varied_market["products"][product])
            for (attribute, _values), value in zip(grids, combination):
                config[attribute] = value
            varied_market["products"][product] = config
            simulation = simulate_market(coeffs, varied_market, "share", dimensions=dimensions)
            row = product_row_from_simulation(simulation, product)
            if not row:
                continue
            share = float(row.get("share", 0.0))
            if maximize == "revenue":
                try:
                    price = float(config[price_dimension])
                except (KeyError, TypeError, ValueError) as exc:
                    raise ValidationFailed("Revenue optimization requires a numeric price value.", {"price_dimension": price_dimension, "configuration": config}) from exc
                objective_value = share * price
            else:
                objective_value = share
            candidates.append({
                "configuration": config,
                "objective": maximize,
                "objective_value": objective_value,
                "share": share,
                "utility": row.get("utility"),
                **({"revenue": objective_value, "price_dimension": price_dimension} if maximize == "revenue" else {}),
                "simulation": simulation,
            })
        if not candidates:
            raise ValidationFailed("No candidate configurations were evaluated.", {"product": product})
        ranked = sorted(candidates, key=lambda row: row["objective_value"], reverse=True)
        result = {
            "market": market,
            "product": product,
            "method": method,
            "objective": maximize,
            "attributes": optimize_attributes,
            "n_evaluated": len(candidates),
            "baseline": baseline_row,
            "best": ranked[0],
            "top": ranked[:top],
        }
        finish("green market optimize", store.root, {"model": model, "optimization": result}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green market optimize", None, exc, opts.human)


@docs_app.command("list")
def docs_list(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    finish("green docs list", None, {"topics": [{"topic": k, "title": v["title"], "summary": v["summary"]} for k, v in DOCS.items()]}, human=opts.human)


@docs_app.command("show")
def docs_show(ctx: typer.Context, topic: str) -> None:
    opts = ctx_opts(ctx)
    try:
        if topic not in DOCS:
            raise NotFound("doc topic", topic)
        finish("green docs show", None, {"topic": topic, "markdown": load_doc(topic)}, human=opts.human, human_text=load_doc(topic))
    except Exception as exc:
        fail("green docs show", None, exc, opts.human)


@docs_app.command("search")
def docs_search(ctx: typer.Context, query: str) -> None:
    opts = ctx_opts(ctx)
    finish("green docs search", None, {"query": query, "matches": search_docs(query)}, human=opts.human)


@app.command("log")
def log(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        finish("green log", store.root, {"events": store.read_events()}, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green log", None, exc, opts.human)


@app.command("describe")
def describe(ctx: typer.Context, path: Path, depth: int = typer.Option(3, "--depth")) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        if not path.is_absolute():
            candidate = store.root / path
            path = candidate if candidate.exists() else path
        if not path.exists():
            raise NotFound("path", str(path))
        event = store.producing_event_for_path(path)
        payload = event.get("payload", {})
        artifact_path = store.root / payload.get("path", "")
        files = []
        if artifact_path.exists() and artifact_path.is_dir():
            files = [
                {
                    "path": str(item.relative_to(store.root)),
                    "hash": file_hash(item),
                }
                for item in sorted(artifact_path.iterdir())
                if item.is_file()
            ]
        references = {}
        for key in ["design_ref", "data_ref", "input_ref"]:
            if key in payload:
                references[key] = payload[key]
        data = {
            "path": str(path.resolve()),
            "depth": depth,
            "producing_event": event,
            "artifact": {
                "root": str(artifact_path),
                "hash": payload.get("artifact_hash"),
                "files": files,
            },
            "references": references,
        }
        finish("green describe", store.root, data, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green describe", None, exc, opts.human)


@app.command("diff")
def diff(ctx: typer.Context, from_seq: str, to_seq: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        a = parse_seq_ref(from_seq)
        b = parse_seq_ref(to_seq)
        if a is None or b is None:
            raise InvalidInput("Both diff arguments must be sequence references.", {"from": from_seq, "to": to_seq}, "Use e.g. green diff seq:2 seq:5.")
        before = store.state(until_seq=a)
        after = store.state(until_seq=b)
        collections = ["dimensions", "prohibitions", "constraints", "interactions", "reference_levels", "designs", "generated", "plans", "agent_lists", "data", "models", "markets", "reports"]
        changes = {
            collection: change
            for collection in collections
            if (change := collection_changes(before, after, collection)) != {"added": [], "removed": [], "changed": []}
        }
        data = {
            "from": state_summary(before),
            "to": state_summary(after),
            "changes": changes,
        }
        finish("green diff", store.root, data, next_steps=phase_state(store)["recommended_next_steps"], human=opts.human)
    except Exception as exc:
        fail("green diff", None, exc, opts.human)


@app.command("version")
def version(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    finish("green version", None, {"version": __version__}, human=opts.human, human_text=__version__)


app.add_typer(dimension_app, name="dimension")
app.add_typer(level_app, name="level")
app.add_typer(option_app, name="option")
app.add_typer(prohibit_app, name="prohibit")
app.add_typer(constraint_app, name="constraint")
app.add_typer(interaction_app, name="interaction")
app.add_typer(reference_levels_app, name="reference-levels")
app.add_typer(agent_list_app, name="agent-list")
app.add_typer(agent_app, name="agent")
app.add_typer(design_app, name="design")
app.add_typer(field_app, name="field")
app.add_typer(item_app, name="item")
app.add_typer(docs_app, name="docs")
app.add_typer(workflow_app, name="workflow")
app.add_typer(plan_app, name="plan")
app.add_typer(simulate_app, name="simulate")
app.add_typer(data_app, name="data")
app.add_typer(estimate_app, name="estimate")
app.add_typer(report_app, name="report")
app.add_typer(market_app, name="market")
app.add_typer(project_app, name="project")
app.add_typer(defaults_app, name="defaults")
app.add_typer(product_app, name="product")
app.add_typer(price_point_app, name="price-point")
app.add_typer(feature_app, name="feature")


def main() -> None:
    try:
        app()
    except GreenError as exc:
        from .output import emit_json, make_payload

        emit_json(make_payload("", "error", None, errors=[{"code": exc.code, "message": exc.message, "context": exc.context, "hint": exc.hint}]))
        sys.exit(exc.exit_code)


if __name__ == "__main__":
    main()
