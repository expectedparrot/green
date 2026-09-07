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


from .cli_errors import JSONGroup


from .diagnostics import installation_info


from .study_spec import EXAMPLE, validate_spec


from . import __version__


from .analysis import (
    constraint_diagnostics,
    estimate_choice_counts,
    fit_hb,
    fit_latent_class,
    fit_maxdiff_hb,
    fit_maxdiff_latent_class,
    fit_maxdiff_mnl,
    fit_mnl,
    simulate_market,
)


from .codegen.edsl import build_design_payload_for_codegen


from .design_optimal import build_bayesian_d_optimal_rows


from .docs import DOCS, load_doc, search_docs


from .errors import AlreadyExists, GreenError, InvalidInput, NotFound, ValidationFailed


from .fielding import (
    build_edsl_artifacts,
    build_special_edsl_artifacts,
    normalize_results,
)


from .identifiability import design_identifiability


from .output import fail, finish


from .quality import (
    apply_missing_choice_policy,
    evaluate_choice_quality,
    evaluate_maxdiff_quality,
)


from .schemas import read_table_payload, write_table_payload
from .inference import add_wtp_uncertainty, load_model_payload, verify_model_artifacts


from .store import Store, file_hash, sha256_bytes, utc_now, validate_name, write_json


from .special_studies import (
    analyze_gabor_granger,
    analyze_kano,
    analyze_turf,
    analyze_van_westendorp,
)


from .workflow import active_resources, phase_state, required_report_kinds


app = typer.Typer(no_args_is_help=True, add_completion=False, cls=JSONGroup)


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


study_app = typer.Typer(no_args_is_help=True)


METHOD_DEFAULTS = {
    "design.method": {
        "value": "bayesian-d-optimal",
        "reason": "Maximizes expected Fisher information; zero coefficient means are used when no priors file is supplied.",
    },
    "design.tasks_per_respondent": {
        "value": 12,
        "reason": "A practical CBC burden that usually identifies main effects without exhausting respondents.",
    },
    "design.alternatives": {
        "value": 3,
        "reason": "Three alternatives create useful contrasts while remaining readable.",
    },
    "design.versions": {
        "value": 1,
        "reason": "One version is sufficient for small studies; add versions to broaden coverage.",
    },
    "estimate.hb.iterations": {
        "value": 1000,
        "reason": "Milestone empirical-Bayes MAP iteration budget.",
    },
    "estimate.latent_class.classes": {
        "value": "auto",
        "reason": "Select one to four classes by BIC.",
    },
    "maxdiff.items_per_task": {
        "value": 4,
        "reason": "Four-item best/worst tasks balance information and respondent burden.",
    },
}


class CliContext:
    def __init__(
        self,
        project_dir: Path | None,
        human: bool,
        quiet: bool,
        jsonl_progress: bool,
        config: Path | None = None,
    ):
        self.project_dir = project_dir
        self.human = human
        self.quiet = quiet
        self.jsonl_progress = jsonl_progress
        self.config = config


@app.callback()
def callback(
    ctx: typer.Context,
    project_dir: Path | None = typer.Option(
        None, "--project-dir", help="Override project directory."
    ),
    human: bool = typer.Option(
        False, "--human", help="Use human-readable output instead of JSON."
    ),
    quiet: bool = typer.Option(
        False, "--quiet", help="Suppress successful human output."
    ),
    jsonl_progress: bool = typer.Option(
        False, "--jsonl-progress", help="Emit progress events as JSON Lines on stderr."
    ),
    config: Path | None = typer.Option(
        None,
        "--config",
        help="YAML/JSON command defaults; explicit flags override config values.",
    ),
) -> None:
    if config is not None:
        try:
            loaded = yaml.safe_load(config.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            raise typer.BadParameter(f"Cannot read config {config}: {exc}") from exc
        if not isinstance(loaded, dict):
            raise typer.BadParameter(
                "Config must be a mapping of command names to option defaults."
            )
        ctx.default_map = loaded.get("commands", loaded)
    ctx.obj = CliContext(project_dir, human, quiet, jsonl_progress, config)


def ctx_opts(ctx: typer.Context) -> CliContext:
    return ctx.obj or CliContext(None, False, False, False)


def store_from_ctx(ctx: typer.Context, require: bool = True) -> Store | None:
    return Store.discover(ctx_opts(ctx).project_dir, require=require)


def command_name(ctx: typer.Context) -> str:
    return (
        "green "
        + ctx.command_path.replace(ctx.find_root().info_name or "green", "").strip()
    )


def progress(
    opts: CliContext, command: str, stage: str, message: str, **data: object
) -> None:
    if not opts.jsonl_progress:
        return
    print(
        json.dumps(
            {"command": command, "stage": stage, "message": message, **data},
            sort_keys=True,
        ),
        file=sys.stderr,
    )


def parse_seq_ref(value: str | None) -> int | None:
    if value is None:
        return None
    raw = value[4:] if value.startswith("seq:") else value
    try:
        seq = int(raw)
    except ValueError as exc:
        raise InvalidInput(
            "Sequence references must be integers or seq:N.",
            {"value": value},
            "Use e.g. --at seq:4.",
        ) from exc
    if seq < 0:
        raise InvalidInput(
            "Sequence references cannot be negative.",
            {"value": value},
            "Use seq:0 or a later event sequence.",
        )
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
        name
        for name in before_items.keys() & after_items.keys()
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
            issues.append(
                {
                    "code": "MISSING_ARTIFACT",
                    "message": f"Artifact for event {event['seq']} is missing.",
                    "event_seq": event["seq"],
                    "path": str(artifact_file),
                }
            )
            continue
        observed = file_hash(artifact_file)
        expected = payload["artifact_hash"]
        if observed != expected:
            issues.append(
                {
                    "code": "ARTIFACT_HASH_MISMATCH",
                    "message": f"Artifact hash mismatch for event {event['seq']}.",
                    "event_seq": event["seq"],
                    "path": str(artifact_file),
                    "expected": expected,
                    "observed": observed,
                }
            )
        if event.get("type") == "code.generated":
            warnings.extend(validate_generated_manifest(store, event))
        if event.get("type") == "model.estimated":
            for filename, expected_hash in payload.get("artifact_hashes", {}).items():
                auxiliary = store.root / payload["path"] / filename
                if not auxiliary.exists() or file_hash(auxiliary) != expected_hash:
                    issues.append({"code": "MODEL_INFERENCE_HASH_MISMATCH", "event_seq": event["seq"],
                                   "message": "A model coefficient or inference artifact is missing or changed.",
                                   "path": str(auxiliary)})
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
        return [
            {
                "code": "GENERATED_MANIFEST_INVALID",
                "message": "Generated manifest is not valid JSON.",
                "path": str(manifest_path),
            }
        ]
    generated_root = manifest_path.parent
    for file_entry in manifest.get("files", []):
        rel_file = file_entry.get("path")
        if not rel_file:
            continue
        generated_file = generated_root / rel_file
        expected_hash = file_entry.get("sha256")
        if not generated_file.exists():
            warnings.append(
                {
                    "code": "GENERATED_FILE_MISSING",
                    "message": "Generated file listed in manifest is missing.",
                    "path": str(generated_file),
                }
            )
        elif expected_hash and file_hash(generated_file) != expected_hash:
            warnings.append(
                {
                    "code": "GENERATED_FILE_DRIFT",
                    "message": "Generated file no longer matches manifest.",
                    "path": str(generated_file),
                }
            )
        copied_to = file_entry.get("copied_to")
        if copied_to:
            copied_file = store.root / copied_to
            if not copied_file.exists():
                warnings.append(
                    {
                        "code": "WORKING_COPY_MISSING",
                        "message": "Generated working copy is missing.",
                        "path": str(copied_file),
                    }
                )
            elif expected_hash and file_hash(copied_file) != expected_hash:
                warnings.append(
                    {
                        "code": "WORKING_COPY_DRIFT",
                        "message": "Generated working copy differs from the manifest.",
                        "path": str(copied_file),
                    }
                )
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
        raise InvalidInput(
            "Continuous ranges must use A:B.", {"dimension": dim, "range": value}
        )
    start_raw, end_raw = value.split(":", 1)
    try:
        start = float(start_raw)
        end = float(end_raw)
    except ValueError as exc:
        raise InvalidInput(
            "Continuous range endpoints must be numeric.",
            {"dimension": dim, "range": value},
        ) from exc
    if start == end:
        raise InvalidInput(
            "Continuous range endpoints must differ.",
            {"dimension": dim, "range": value},
        )
    return start, end


def continuous_candidates(dim: dict) -> list[float]:
    if dim.get("candidate_values"):
        return [float(value) for value in dim["candidate_values"]]
    start, end = parse_numeric_range(dim["range"], dim["name"])
    count = int(dim.get("grid_count") or 5)
    if count < 2:
        raise InvalidInput(
            "Continuous dimensions require grid-count >= 2.",
            {"dimension": dim["name"], "grid_count": count},
        )
    step = (end - start) / (count - 1)
    return [round(start + step * idx, 10) for idx in range(count)]


def normalized_match(left: object, right: object) -> bool:
    if left == right:
        return True
    return str(left) == str(right)


def violates_prohibition(combo: dict, prohibition: dict) -> bool:
    conditions = prohibition.get("when", {})
    return bool(conditions) and all(
        normalized_match(combo.get(key), value) for key, value in conditions.items()
    )


def require_force(force: bool, action: str) -> None:
    if not force:
        raise InvalidInput(
            f"{action} requires --force.",
            {"force": force},
            "Pass --force only after confirming this tombstone operation is intended.",
        )


def _init_directory_warnings(root: Path) -> list[dict]:
    warnings = []
    if not root.exists():
        return warnings
    code_suffixes = {
        ".py",
        ".js",
        ".ts",
        ".tsx",
        ".jsx",
        ".go",
        ".rs",
        ".rb",
        ".java",
        ".c",
        ".cpp",
        ".h",
        ".sh",
    }
    code_files = []
    for entry in root.iterdir():
        if entry.name.startswith(".") or entry.name == "__pycache__":
            continue
        if entry.is_file() and entry.suffix in code_suffixes:
            code_files.append(entry.name)
    if code_files:
        warnings.append(
            {
                "code": "INIT_IN_CODE_DIR",
                "message": f"Directory contains source files ({len(code_files)} found); `.green` will be created here anyway.",
                "hint": "If this is the wrong place, `rm -rf .green` and re-run `green init` in a trial-run subdirectory.",
                "sample_files": sorted(code_files)[:5],
            }
        )
    return warnings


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
        raise ValidationFailed(
            "Item commands require a MaxDiff or TURF study.",
            {"study_type": store.project()["study_type"]},
            "Initialize with `green init --type maxdiff` or `--type turf`.",
        )


def _next_agent_id(agent_list: dict) -> str:
    count = len(agent_list.get("agents", {}))
    return f"r{count + 1:03d}"


def _partition_profiles(
    combos: list[dict], alternatives: int, seed: int
) -> list[list[dict]]:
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
        groups = [
            shuffled[index : index + alternatives]
            for index in range(0, len(shuffled), alternatives)
        ]
        if groups and len(groups[-1]) < alternatives:
            used = {tuple(sorted(item.items())) for item in groups[-1]}
            fillers = [
                item for item in shuffled if tuple(sorted(item.items())) not in used
            ]
            groups[-1].extend(fillers[: alternatives - len(groups[-1])])
        varying_counts = [
            sum(len({str(row.get(name)) for row in group}) > 1 for name in names)
            for group in groups
        ]
        distinct_contrasts = sum(
            sum(len({str(row.get(name)) for row in group}) - 1 for name in names)
            for group in groups
        )
        duplicate_penalty = sum(
            len(group) - len({tuple(sorted(row.items())) for row in group})
            for group in groups
        )
        score = (
            min(varying_counts, default=0),
            sum(varying_counts),
            distinct_contrasts,
            -duplicate_penalty,
        )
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
        combo
        for combo in (
            dict(zip(names, values)) for values in itertools.product(*candidate_sets)
        )
        if not any(
            violates_prohibition(combo, prohibition) for prohibition in prohibitions
        )
    ]


def build_design_rows(
    state: dict,
    alternatives: int,
    versions: int,
    tasks_per_respondent: int | None = None,
    seed: int | None = None,
) -> tuple[list[dict], dict]:
    dims = list(state["dimensions"].values())
    names = [dim["name"] for dim in dims]
    combos = candidate_profiles(state)
    full_factorial_tasks = (
        max(1, (len(combos) + alternatives - 1) // alternatives) if combos else 0
    )
    info = {
        "full_factorial_tasks": full_factorial_tasks,
        "profiles_available": len(combos),
    }
    if not combos:
        info["actual_tasks_per_respondent"] = 0
        return [], info
    if (
        tasks_per_respondent is not None
        and tasks_per_respondent > 0
        and tasks_per_respondent < full_factorial_tasks
    ):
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
                rows.append(
                    {
                        "design_id": "main",
                        "version": version,
                        "task_id": task_id,
                        "alternative_id": alt,
                        "profile_id": f"p{profile_seq + 1:04d}",
                        "is_none": False,
                        **combo,
                    }
                )
                profile_seq += 1
            if state.get("option_none"):
                rows.append(
                    {
                        "design_id": "main",
                        "version": version,
                        "task_id": task_id,
                        "alternative_id": alternatives + 1,
                        "profile_id": f"none_v{version}_t{task_id}",
                        "is_none": True,
                        **{name: None for name in names},
                    }
                )
    return rows, info


def build_maxdiff_design_rows(
    state: dict,
    items_per_task: int,
    versions: int,
    tasks_per_respondent: int,
    seed: int,
) -> tuple[list[dict], dict]:
    lists = state.get("item_lists", {})
    items = list(next(iter(lists.values())).values()) if len(lists) == 1 else []
    if items_per_task < 3 or items_per_task > len(items):
        raise InvalidInput(
            "MaxDiff items per task must be between 3 and the item count.",
            {"items_per_task": items_per_task, "item_count": len(items)},
        )
    rng = random.Random(seed)
    rows = []
    exposure = {item["id"]: 0 for item in items}
    pairs = {
        tuple(sorted((a["id"], b["id"]))): 0
        for a, b in itertools.combinations(items, 2)
    }
    candidates = list(itertools.combinations(items, items_per_task))
    for version in range(1, versions + 1):
        for task_id in range(1, tasks_per_respondent + 1):
            scored = []
            for candidate in candidates:
                ids = [item["id"] for item in candidate]
                score = (
                    sum(exposure[item_id] for item_id in ids),
                    sum(
                        pairs[tuple(sorted(pair))]
                        for pair in itertools.combinations(ids, 2)
                    ),
                    rng.random(),
                )
                scored.append((score, candidate))
            _, selected = min(scored, key=lambda value: value[0])
            selected = list(selected)
            rng.shuffle(selected)
            for position, item in enumerate(selected, start=1):
                rows.append(
                    {
                        "design_id": "main",
                        "version": version,
                        "task_id": task_id,
                        "item_position": position,
                        "item_id": item["id"],
                        "item_label": item["label"],
                    }
                )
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
    return rows, {
        "actual_tasks_per_respondent": tasks_per_respondent,
        "items_per_task": items_per_task,
        "item_count": len(items),
        "balance": diagnostics,
    }


def design_identifiability_for(
    store: Store, name: str, realized_task_keys: set[tuple[int, int]] | None = None
) -> dict:
    design = store.require_design(name)
    if store.project()["study_type"] == "maxdiff":
        meta = json.loads(
            (store.root / design["path"] / "meta.json").read_text(encoding="utf-8")
        )
        return meta["identifiability"]
    payload = read_artifact_json(store, design["path"], "design.parquet")
    return design_identifiability(
        payload,
        store.state().get("interactions", {}),
        realized_task_keys=realized_task_keys,
    )


def require_identifiable_design(
    store: Store,
    name: str,
    *,
    stage: str,
    realized_task_keys: set[tuple[int, int]] | None = None,
) -> dict:
    diagnostics = design_identifiability_for(store, name, realized_task_keys)
    if not diagnostics["identifiable"]:
        raise ValidationFailed(
            f"Design `{name}` is not identifiable for {stage}.",
            {"design": name, "stage": stage, "identifiability": diagnostics},
            "Regenerate choice sets so every requested term varies within tasks and the conditional design matrix is full rank.",
        )
    return diagnostics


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
            raise InvalidInput(
                "Choice-based fielding requires --design.", {"study_type": study_type}
            )
        design_event = store.require_design(design) if design else None
        if design:
            require_identifiable_design(
                store, design, stage="fielding artifact construction"
            )
        agents = None
        agent_list_hash = None
        if agent_list:
            agent_definition = agent_list_definition(
                require_agent_list_state(store, agent_list)
            )
            agents = agent_definition["agents"]
            agent_list_hash = sha256_bytes(
                json.dumps(agent_definition, sort_keys=True).encode("utf-8")
            )
        job = validate_name(job_name or design or study_type, "job_name")
        generation_id = "gen_" + utc_now().replace("-", "").replace(":", "").replace(
            ".", ""
        )
        gen_rel = Path(".green") / "generated" / generation_id
        gen_abs = store.root / gen_rel
        work_abs = (
            output_dir.resolve()
            if output_dir.is_absolute()
            else (Path.cwd() / output_dir).resolve()
        )
        try:
            work_ref = work_abs.relative_to(store.root)
        except ValueError:
            work_ref = work_abs
        public = lambda name: str(
            (output_dir / name) if output_dir != Path(".") else Path(name)
        )
        design_payload = (
            read_artifact_json(store, design_event["path"], "design.parquet")
            if design_event
            else {"study_type": study_type, "state": store.state()}
        )
        codegen_payload = (
            design_payload
            if special or store.project()["study_type"] == "maxdiff"
            else build_design_payload_for_codegen(design_payload)
        )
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
            "design": {
                "name": design,
                "artifact_hash": design_event["artifact_hash"]
                if design_event
                else None,
                "payload_hash": payload_hash,
            },
            "agent_list": {"name": agent_list, "hash": agent_list_hash}
            if agent_list
            else None,
            "suggested_model": model,
            "files": [],
            "handoff": {
                "protocol": "green-edsl-handoff-v2",
                "inspect": {
                    "argv": ["ep", "inspect", jobs_rel],
                    "requires_user_approval": False,
                },
                "cost": {
                    "argv": ["ep", "jobs", "cost", jobs_rel],
                    "requires_user_approval": False,
                    "may_spend_money": False,
                },
                "execute": {
                    "argv": [
                        "ep",
                        "run",
                        jobs_rel,
                        "--model",
                        model,
                        "--output",
                        results_rel,
                    ],
                    "expected_outputs": [results_rel],
                    "requires_user_approval": True,
                },
                "import": {
                    "argv": [
                        "green",
                        "--project-dir",
                        str(store.root),
                        "data",
                        "import-edsl",
                        results_rel,
                        *(["--design", design] if design else []),
                        "--job-name",
                        job,
                        "--name",
                        "field_run_1",
                    ],
                    "expected_event": "data.imported",
                },
            },
            "humanize": {
                "preview": {
                    "argv": ["ep", "humanize", "preview", "--survey", survey_rel]
                },
                "create": {
                    "argv": [
                        "ep",
                        "humanize",
                        "create",
                        "--survey",
                        survey_rel,
                        "--schema",
                        schema_rel,
                        "--name",
                        f"Green {study_type} — {job}",
                    ],
                    "requires_user_approval": True,
                },
                "register": {
                    "argv": [
                        "green",
                        "--project-dir",
                        str(store.root),
                        "field",
                        "register",
                        job,
                        "--human-survey",
                        "<uuid>",
                    ]
                },
                "responses": {
                    "argv": [
                        "ep",
                        "humanize",
                        "responses",
                        "<uuid>",
                        "--output",
                        results_rel,
                    ]
                },
            },
            "record_after": {
                "command": f"green data import-edsl {results_rel}{f' --design {design}' if design else ''} --job-name {job} --name field_run_1"
            },
        }
        if dry_run:
            finish(
                command,
                store.root,
                {"dry_run": True, "manifest": manifest},
                next_steps=phase_state(store)["recommended_next_steps"],
                human=opts.human,
            )
            return
        gen_abs.mkdir(parents=True, exist_ok=True)
        write_json(gen_abs / "design_payload.json", codegen_payload)
        built = (
            build_special_edsl_artifacts(
                study_type=study_type,
                state=store.state(),
                agents=agents,
                directory=gen_abs,
                job_name=job,
            )
            if special
            else build_edsl_artifacts(
                design_payload=design_payload,
                dimension_meta=dimension_meta,
                study_description=study_description,
                agents=agents,
                directory=gen_abs,
                design_name=str(design),
            )
        )
        manifest["edsl"] = {
            "commits": built["commits"],
            "question_map": built["question_map"],
        }
        assignments = None
        if agents and not special:
            tasks = sorted(
                {
                    (int(row["version"]), int(row["task_id"]))
                    for row in design_payload["rows"]
                }
            )
            assignments = {
                str(agent["id"]): [list(task) for task in tasks] for agent in agents
            }
        manifest["assignments"] = assignments
        manifest["files"] = [
            {
                "path": name,
                "kind": kind,
                "copied_to": str(work_ref / name) if copy_working else None,
            }
            for kind, name in (
                ("survey", "survey.ep"),
                ("jobs", "jobs.ep"),
                ("schema", "humanize-schema.json"),
                ("mapping", "question-map.json"),
                ("design", "design_payload.json"),
            )
            if (gen_abs / name).exists()
        ]
        if (gen_abs / "agent_list.ep").exists():
            manifest["files"].append({"path": "agent_list.ep", "kind": "agent_list"})
        write_json(gen_abs / "manifest.json", manifest)
        if copy_working:
            public_names = [entry["path"] for entry in manifest["files"]] + [
                "manifest.json"
            ]
            existing = [
                str(work_abs / name)
                for name in public_names
                if (work_abs / name).exists()
            ]
            if existing and not replace_generated:
                raise AlreadyExists("fielding artifact", existing[0])
            work_abs.mkdir(parents=True, exist_ok=True)
            for name in public_names:
                shutil.copy2(gen_abs / name, work_abs / name)
        artifact_hash = file_hash(gen_abs / "manifest.json")
        store.append_event(
            command,
            "code.generated",
            {
                "name": job,
                "kind": "edsl-fielding-packages",
                "params": {
                    "model": model,
                    "design": design,
                    "agent_list": agent_list,
                    "output_dir": str(work_ref),
                },
                "input_hash": design_event["artifact_hash"]
                if design_event
                else store.state()["head_hash"],
                "artifact_hash": artifact_hash,
                "path": str(gen_rel),
                "copied_to": str(work_ref) if copy_working else None,
                "assignments": assignments,
            },
        )
        warnings = (
            [
                {
                    "code": "DEPRECATED_COMMAND",
                    "message": "Use `green field build` for new workflows.",
                }
            ]
            if command == "green design codegen"
            else []
        )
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
        finish(
            command,
            store.root,
            {"manifest": manifest},
            artifacts=artifacts,
            warnings=warnings,
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail(command, None, exc, opts.human)


def plan_timestamp() -> str:
    return utc_now().replace("-", "").replace(":", "").replace(".", "")


def write_plan_artifact(
    store: Store, command: str, name: str, kind: str, params: dict, plan: dict
) -> tuple[dict, Path]:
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
        "avg_alternatives": (sum(alternatives.values()) / len(alternatives))
        if alternatives
        else 0,
    }


def require_data_event(store: Store, name: str) -> dict:
    state = store.state()
    if name not in state["data"]:
        raise NotFound("data", name)
    return state["data"][name]


def require_model_event(store: Store, name: str) -> dict:
    state = store.state()
    if name not in state["models"]:
        raise NotFound("model", name)
    event = state["models"][name]
    verify_model_artifacts(store, event)
    return event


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
    return sorted(
        {
            str(row.get("respondent_id"))
            for row in responses
            if isinstance(row, dict) and row.get("respondent_id")
        }
    )


def quality_for_data(store: Store, data_event: dict) -> dict:
    study_type = store.project()["study_type"]
    if study_type in {"gabor-granger", "van-westendorp", "kano", "turf"}:
        rows = read_artifact_json(store, data_event["path"], "responses.parquet").get(
            "responses", []
        )
        issues = []
        warnings = []
        metrics = {}
        if not rows:
            issues.append(
                {
                    "code": "NO_RESPONSES",
                    "message": "The data set contains no responses.",
                }
            )
        if study_type == "van-westendorp":
            inversions = sum(
                not (
                    float(r["too_cheap"])
                    <= float(r["bargain"])
                    <= float(r["expensive"])
                    <= float(r["too_expensive"])
                )
                for r in rows
            )
            metrics = {
                "inversions": inversions,
                "inversion_rate": inversions / len(rows) if rows else None,
            }
            if inversions:
                warnings.append(
                    {
                        "code": "PRICE_ORDER_INVERSIONS",
                        "message": f"{inversions} respondents gave price thresholds out of order.",
                    }
                )
        return {
            "valid": not issues,
            "blocking_issues": issues,
            "warnings": warnings,
            "n_response_rows": len(rows),
            **metrics,
        }
    design_name = (data_event.get("design_ref") or {}).get("name")
    if not design_name:
        raise ValidationFailed(
            "Data set has no design reference.", {"data": data_event.get("name")}
        )
    design_event = store.require_design(design_name)
    design_payload = read_artifact_json(store, design_event["path"], "design.parquet")
    responses = read_artifact_json(store, data_event["path"], "responses.parquet").get(
        "responses", []
    )
    assignments = data_event.get("assignments")
    return (
        evaluate_maxdiff_quality(design_payload, responses, assignments)
        if store.project()["study_type"] == "maxdiff"
        else evaluate_choice_quality(design_payload, responses, assignments)
    )


def estimation_responses(
    store: Store, data_event: dict, responses_payload: dict, policy: str | None
) -> tuple[dict, dict]:
    quality = quality_for_data(store, data_event)
    filtered, coverage = apply_missing_choice_policy(
        responses_payload.get("responses", []), quality, policy
    )
    return {**responses_payload, "responses": filtered}, coverage


def write_response_data_artifact(
    store: Store,
    name: str,
    responses: list[dict],
    source: str,
    source_hash: str,
    design: str,
    design_hash: str,
    command: str,
    event_type: str,
    extra_meta: dict | None = None,
) -> dict:
    rel_dir = Path(".green") / "data" / name
    abs_dir = store.root / rel_dir
    abs_dir.mkdir(parents=True, exist_ok=True)
    write_table_payload(
        abs_dir / "responses.parquet",
        responses,
        artifact_kind="data",
        project=store.project(),
        schema="edsl-responses-v1",
        row_key="responses",
    )
    (abs_dir / "raw.jsonl").write_text(
        json.dumps({"responses": responses}, sort_keys=True) + "\n", encoding="utf-8"
    )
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
            "assignments": meta.get("assignments"),
        },
    )
    meta["created_by_event"] = event["seq"]
    write_json(abs_dir / "meta.json", meta)
    return {"meta": meta, "event": event, "path": abs_dir}


def _import_special_rows(
    ctx: typer.Context,
    file: Path,
    name: str,
    expected_type: str,
    required: set[str],
    command: str,
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        actual_type = store.project()["study_type"]
        if actual_type != expected_type:
            raise InvalidInput(
                f"This command requires a {expected_type} project.",
                {"study_type": actual_type},
            )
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
            rows = (
                parsed.get("responses", parsed) if isinstance(parsed, dict) else parsed
            )
        if not isinstance(rows, list):
            raise InvalidInput(
                "Import data must be a CSV or a JSON response list.",
                {"path": str(file)},
            )
        missing = sorted(required - set(rows[0] if rows else {}))
        if missing:
            raise InvalidInput(
                "Import data is missing required columns.",
                {"missing": missing, "required": sorted(required)},
            )
        written = write_response_data_artifact(
            store,
            name,
            rows,
            str(file),
            file_hash(file),
            "",
            "",
            command,
            "data.imported",
            {"study_type": expected_type, "schema": f"{expected_type}-responses-v1"},
        )
        finish(
            command,
            store.root,
            {"data": written["meta"]},
            artifacts={"data": str(written["path"])},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail(command, None, exc, opts.human)


def infer_price_dimension(dimensions: dict, requested: str | None) -> str:
    if requested:
        dimension = dimensions.get(requested)
        if not dimension:
            raise NotFound("dimension", requested)
        if dimension.get("type") != "continuous":
            raise InvalidInput(
                "Price dimension must be continuous.", {"dimension": requested}
            )
        return requested
    prices = [
        name
        for name, dimension in dimensions.items()
        if dimension.get("type") == "continuous" and dimension.get("role") == "price"
    ]
    if len(prices) == 1:
        return prices[0]
    raise ValidationFailed(
        "WTP requires an explicitly declared price dimension.",
        {"price_dimensions": prices},
        "Use dimension set-role NAME --role price --unit USD before fitting, or pass --price-dimension for a legacy model.",
    )


def calculate_wtp(
    coefficients: list[dict],
    dimensions: dict,
    price_dimension: str,
    attribute: str | None = None,
) -> dict:
    price_rows = []
    for row in coefficients:
        if row.get("dimension") != price_dimension:
            continue
        try:
            price_rows.append((float(row["level"]), float(row["estimate"])))
        except (TypeError, ValueError) as exc:
            raise ValidationFailed(
                "Price coefficients must have numeric levels and estimates.",
                {"row": row},
            ) from exc
    if len(price_rows) < 2:
        raise ValidationFailed(
            "WTP requires at least two price levels.",
            {"price_dimension": price_dimension},
        )
    price_rows = sorted(price_rows)
    x_mean = sum(price for price, _ in price_rows) / len(price_rows)
    y_mean = sum(utility for _, utility in price_rows) / len(price_rows)
    denominator = sum((price - x_mean) ** 2 for price, _ in price_rows)
    if denominator == 0:
        raise ValidationFailed(
            "Price levels do not vary.", {"price_dimension": price_dimension}
        )
    slope = (
        sum((price - x_mean) * (utility - y_mean) for price, utility in price_rows)
        / denominator
    )
    if slope >= 0:
        raise ValidationFailed(
            "Price utility slope must be negative to compute WTP.",
            {"price_dimension": price_dimension, "price_slope": slope},
            "Check the price monotonicity constraint or model estimates.",
        )

    rows = []
    for row in coefficients:
        dim = row.get("dimension")
        if dim == price_dimension or dim == "__none__" or row.get("interaction"):
            continue
        if attribute and dim != attribute:
            continue
        if dimensions.get(str(dim), {}).get("type") == "continuous":
            continue
        estimate = float(row["estimate"])
        rows.append(
            {
                "dimension": dim,
                "level": row.get("level"),
                "estimate": estimate,
                "wtp": -estimate / slope,
                "price_dimension": price_dimension,
                "price_slope": slope,
            }
        )
    return {
        "price_dimension": price_dimension,
        "currency": dimensions[price_dimension].get("unit"),
        "price_slope": slope,
        "price_levels": [
            {"price": price, "utility": utility} for price, utility in price_rows
        ],
        "wtp": sorted(
            rows, key=lambda item: (str(item["dimension"]), str(item["level"]))
        ),
    }


def report_payload(
    store: Store,
    kind: str,
    input_name: str,
    attribute: str | None = None,
    *,
    threshold: float = 0.5,
    max_items: int = 3,
) -> dict:
    if kind in {"gabor-granger", "van-westendorp", "kano", "turf"}:
        data_event = require_data_event(store, input_name)
        rows = read_artifact_json(store, data_event["path"], "responses.parquet").get(
            "responses", []
        )
        result = {
            "gabor-granger": lambda: analyze_gabor_granger(rows, threshold),
            "van-westendorp": lambda: analyze_van_westendorp(rows),
            "kano": lambda: analyze_kano(rows),
            "turf": lambda: analyze_turf(rows, max_items),
        }[kind]()
        return {
            "kind": kind,
            "input": input_name,
            "provenance": {
                "data_ref": {"name": input_name, "hash": data_event["artifact_hash"]}
            },
            **result,
        }
    model_event = require_model_event(store, input_name)
    diagnostics = read_artifact_json(store, model_event["path"], "diagnostics.json")
    provenance = {
        "model_ref": {"name": input_name, "hash": model_event["artifact_hash"],
                      "inference_hashes": model_event.get("artifact_hashes", {})},
        "data_ref": model_event.get("data_ref"),
        "design_ref": model_event.get("design_ref"),
        "coverage": diagnostics.get("coverage") or model_event.get("coverage"),
        "identifiability": diagnostics.get("identifiability"),
        "terms_omitted": [],
        "uncertainty": diagnostics.get("uncertainty", {"kind": "unavailable"}),
        "sampling_diagnostics": diagnostics.get("sampling_diagnostics"),
    }
    if kind == "importance":
        return {
            "kind": kind,
            "input": input_name,
            "provenance": provenance,
            "importance": diagnostics.get("importance", []),
        }
    if kind == "maxdiff":
        if store.project()["study_type"] != "maxdiff":
            raise InvalidInput(
                "MaxDiff reports require a MaxDiff project.",
                {"study_type": store.project()["study_type"]},
            )
        return {
            "kind": kind,
            "input": input_name,
            "provenance": provenance,
            "ranking": diagnostics.get("ranking", []),
            "contrasts": diagnostics.get("contrasts", []),
            "n_tasks": diagnostics.get("n_tasks"),
            "n_comparisons": diagnostics.get("n_comparisons"),
            "log_likelihood": diagnostics.get("log_likelihood"),
        }
    if kind == "partworths":
        coeffs = read_artifact_json(store, model_event["path"], "coefficients.parquet")[
            "coefficients"
        ]
        if attribute:
            coeffs = [row for row in coeffs if row["dimension"] == attribute]
        return {
            "kind": kind,
            "input": input_name,
            "attribute": attribute,
            "provenance": provenance,
            "partworths": coeffs,
        }
    if kind == "wtp":
        dimensions = model_event.get("definition", {}).get(
            "dimensions", store.state().get("dimensions", {})
        )
        price_dimension = infer_price_dimension(dimensions, None)
        model_payload = load_model_payload(store, model_event)
        coefficients = model_payload["coefficients"]
        return {
            "kind": kind,
            "input": input_name,
            "attribute": attribute,
            "provenance": provenance,
            **add_wtp_uncertainty(calculate_wtp(coefficients, dimensions, price_dimension, attribute),
                                  model_payload.get("posterior"), price_dimension),
        }
    raise InvalidInput(
        "Report kind is not implemented.",
        {"kind": kind},
        "Use `importance`, `partworths`, `wtp`, or `maxdiff`.",
    )


def _special_report(
    ctx: typer.Context,
    data: str,
    kind: str,
    *,
    threshold: float = 0.5,
    max_items: int = 3,
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        expected = {
            "gabor-granger": "gabor-granger",
            "van-westendorp": "van-westendorp",
            "kano": "kano",
            "turf": "turf",
        }[kind]
        if store.project()["study_type"] != expected:
            raise InvalidInput(
                f"This report requires a {expected} project.",
                {"study_type": store.project()["study_type"]},
            )
        event = require_data_event(store, data)
        rows = read_artifact_json(store, event["path"], "responses.parquet").get(
            "responses", []
        )
        if kind == "gabor-granger":
            result = analyze_gabor_granger(rows, threshold)
        elif kind == "van-westendorp":
            result = analyze_van_westendorp(rows)
        elif kind == "kano":
            result = analyze_kano(rows)
        else:
            result = analyze_turf(rows, max_items)
        finish(
            f"green report {kind}",
            store.root,
            {"data": data, **result},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail(f"green report {kind}", None, exc, opts.human)


def render_report_markdown(payload: dict) -> str:
    def fmt_number(value: object) -> str:
        if value is None:
            return "-"
        if isinstance(value, int):
            return str(value)
        if isinstance(value, float):
            return f"{value:.4f}"
        return str(value)

    lines = [
        f"# green {payload['kind']} report",
        "",
        f"Input: `{payload['input']}`",
        "",
    ]
    uncertainty = payload.get("uncertainty") or payload.get("provenance", {}).get("uncertainty", {})
    if uncertainty:
        lines.extend([f"Uncertainty: {uncertainty.get('kind', 'unavailable')}. Intervals, where available, are 95% marginal intervals.", ""])
        if uncertainty.get("converged") is False:
            lines.extend(["WARNING: MCMC diagnostics did not pass; posterior summaries are provisional.", ""])
        if uncertainty.get("warning"):
            lines.extend([f"WARNING: {uncertainty['warning']}", ""])
    if payload["kind"] == "importance":
        lines.extend(["| Dimension | Importance | Range |", "|---|---:|---:|"])
        for row in payload.get("importance", []):
            lines.append(
                f"| {row['dimension']} | {row['importance']:.4f} | {row['range']:.4f} |"
            )
    elif payload["kind"] == "partworths":
        lines.extend(
            [
                "| Dimension | Level | Estimate | Choice rate | Shown | Chosen |",
                "|---|---|---:|---:|---:|---:|",
            ]
        )
        for row in payload.get("partworths", []):
            lines.append(
                f"| {row['dimension']} | {row['level']} | {fmt_number(row['estimate'])} | "
                f"{fmt_number(row.get('choice_rate'))} | {fmt_number(row.get('shown'))} | {fmt_number(row.get('chosen'))} |"
            )
    elif payload["kind"] == "wtp":
        lines.extend(
            [
                f"Price dimension: `{payload['price_dimension']}`",
                f"Price slope: `{fmt_number(payload['price_slope'])}`",
                "",
            ]
        )
        lines.extend(["| Dimension | Level | Utility | WTP |", "|---|---|---:|---:|"])
        for row in payload.get("wtp", []):
            lines.append(
                f"| {row['dimension']} | {row['level']} | {fmt_number(row['estimate'])} | {fmt_number(row['wtp'])} |"
            )
    elif payload["kind"] == "maxdiff":
        lines.extend(
            [
                "| Rank | Item | Utility | SE | Preference share | Best − worst |",
                "|---:|---|---:|---:|---:|---:|",
            ]
        )
        for row in payload.get("ranking", []):
            lines.append(
                f"| {row['rank']} | {row.get('item_label') or row['level']} | {fmt_number(row['estimate'])} | {fmt_number(row.get('standard_error'))} | {100 * row.get('preference_share', 0):.1f}% | {row.get('best_minus_worst', 0)} |"
            )
    else:
        lines.extend(
            [
                "```json",
                json.dumps(
                    {
                        key: value
                        for key, value in payload.items()
                        if key != "provenance"
                    },
                    indent=2,
                ),
                "```",
            ]
        )
    interval_rows = payload.get({"partworths": "partworths", "importance": "importance", "maxdiff": "ranking", "wtp": "wtp"}.get(payload["kind"], ""), [])
    if any(row.get("ci_lower") is not None for row in interval_rows):
        lines.extend(["", "## Uncertainty intervals", "", "| Term | Lower | Upper | Kind |", "|---|---:|---:|---|"])
        for row in interval_rows:
            lines.append(f"| {row.get('dimension', '')}: {row.get('level', '')} | {fmt_number(row.get('ci_lower'))} | {fmt_number(row.get('ci_upper'))} | {row.get('interval_kind', 'asymptotic')} |")
    lines.append("")
    return "\n".join(lines)


def render_report_svg(payload: dict) -> str:
    if payload["kind"] == "van-westendorp" and payload.get("curves"):
        return render_van_westendorp_svg(payload)
    if payload["kind"] == "maxdiff":
        rows = [
            {
                "label": row.get("item_label") or row["level"],
                "value": float(row["estimate"]),
                "se": float(row.get("standard_error") or 0),
                "lower": row.get("ci_lower"), "upper": row.get("ci_upper"),
            }
            for row in payload.get("ranking", [])
        ]
        interval_label = "credible" if any(row.get("interval_kind") == "credible" for row in payload.get("ranking", [])) else "confidence"
        title = f"MaxDiff utilities with 95% {interval_label} intervals" if any(row.get("ci_lower") is not None for row in payload.get("ranking", [])) else "MaxDiff utilities (point estimates)"
    elif payload["kind"] == "importance":
        rows = [
            {"label": row["dimension"], "value": float(row["importance"]), "se": 0.0,
             "lower": row.get("ci_lower"), "upper": row.get("ci_upper")}
            for row in payload.get("importance", [])
        ]
        title = "Relative attribute importance"
    elif payload["kind"] == "partworths":
        rows = [
            {
                "label": f"{row['dimension']}: {row['level']}",
                "value": float(row["estimate"]),
                "se": float(row.get("standard_error") or 0),
                "lower": row.get("ci_lower"), "upper": row.get("ci_upper"),
            }
            for row in payload.get("partworths", [])
            if not row.get("interaction")
        ]
        title = "Part-worth utilities"
    elif payload["kind"] == "wtp":
        rows = [
            {
                "label": f"{row['dimension']}: {row['level']}",
                "value": float(row["wtp"]),
                "se": 0.0,
                "lower": row.get("ci_lower"), "upper": row.get("ci_upper"),
            }
            for row in payload.get("wtp", [])
        ]
        title = "Willingness to pay"
    elif payload["kind"] == "gabor-granger":
        rows = [
            {
                "label": f"${row['price']:g}",
                "value": float(row["monotone_rate"]),
                "se": 0.0,
            }
            for row in payload.get("curve", [])
        ]
        title = "Purchase intent by price"
    elif payload["kind"] == "van-westendorp":
        rows = [
            {"label": key, "value": float(value["price"]), "se": 0.0}
            for key, value in payload.get("points", {}).items()
        ]
        title = "Van Westendorp price points"
    elif payload["kind"] == "kano":
        rows = [
            {
                "label": row["feature_id"],
                "value": float(row.get("satisfaction") or 0),
                "se": 0.0,
            }
            for row in payload.get("features", [])
        ]
        title = "Kano satisfaction coefficients"
    else:
        rows = [
            {
                "label": "+".join(row["items"]),
                "value": float(row["reach_rate"]),
                "se": 0.0,
            }
            for row in payload.get("solutions", [])[:10]
        ]
        title = "TURF reach"
    width, left, right, top, row_height = 900, 300, 40, 64, 42
    height = top + max(1, len(rows)) * row_height + 58
    for row in rows:
        row["lower"] = row.get("lower") if row.get("lower") is not None else row["value"] - 1.96 * row["se"]
        row["upper"] = row.get("upper") if row.get("upper") is not None else row["value"] + 1.96 * row["se"]
    lows = [min(row["lower"], row["value"]) for row in rows] + [0.0]
    highs = [max(row["upper"], row["value"]) for row in rows] + [0.0]
    low, high = min(lows), max(highs)
    padding = max((high - low) * 0.08, 0.05)
    low, high = low - padding, high + padding
    scale = (width - left - right) / (high - low)
    xpos = lambda value: left + (value - low) * scale
    zero = xpos(0.0)
    pieces = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img">',
        '<style>text{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;fill:#1b211d}.ci{stroke:#36794e;stroke-width:3}.point{fill:#193d29}.zero{stroke:#8b978f;stroke-dasharray:4 4}.axis{stroke:#8b978f}</style>',
        f'<text x="20" y="30" font-size="20" font-weight="700">{html.escape(title)}</text>',
        f'<line class="zero" x1="{zero:.1f}" y1="45" x2="{zero:.1f}" y2="{height - 38}"/>',
    ]
    for index, row in enumerate(rows):
        y = top + index * row_height
        lo, hi, point = (
            xpos(row["lower"]),
            xpos(row["upper"]),
            xpos(row["value"]),
        )
        pieces.extend(
            [
                f'<text x="{left - 14}" y="{y + 5}" text-anchor="end" font-size="13">{html.escape(row["label"])}</text>',
                f'<line class="ci" x1="{lo:.1f}" y1="{y}" x2="{hi:.1f}" y2="{y}"/>',
                f'<circle class="point" cx="{point:.1f}" cy="{y}" r="5"/>',
            ]
        )
    pieces.extend(
        [
            f'<line class="axis" x1="{left}" y1="{height - 35}" x2="{width - right}" y2="{height - 35}"/>',
            f'<text x="{left}" y="{height - 14}" font-size="11">{low:.2f}</text>',
            f'<text x="{width - right}" y="{height - 14}" text-anchor="end" font-size="11">{high:.2f}</text>',
            "</svg>",
        ]
    )
    return "\n".join(pieces) + "\n"


def render_van_westendorp_svg(payload: dict) -> str:
    curves = payload["curves"]
    width, height, left, right, top, bottom = 900, 520, 76, 30, 72, 66
    prices = [float(row["price"]) for row in curves]
    low, high = min(prices), max(prices)
    x = lambda price: left + (float(price) - low) * (width - left - right) / (
        high - low or 1
    )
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
    pieces.append(
        f'<rect class="range" x="{x(pmc):.1f}" y="{top}" width="{max(0, x(pme) - x(pmc)):.1f}" height="{height - top - bottom}"/>'
    )
    for tick in (0, 0.25, 0.5, 0.75, 1):
        pieces.extend(
            [
                f'<line class="grid" x1="{left}" y1="{y(tick):.1f}" x2="{width - right}" y2="{y(tick):.1f}"/>',
                f'<text x="{left - 12}" y="{y(tick) + 4:.1f}" text-anchor="end" font-size="11">{tick:.0%}</text>',
            ]
        )
    pieces.extend(
        [
            f'<line class="axis" x1="{left}" y1="{top}" x2="{left}" y2="{height - bottom}"/>',
            f'<line class="axis" x1="{left}" y1="{height - bottom}" x2="{width - right}" y2="{height - bottom}"/>',
        ]
    )
    for price in sorted({low, pmc, pme, high}):
        pieces.append(
            f'<text x="{x(price):.1f}" y="{height - bottom + 22}" text-anchor="middle" font-size="11">${price:g}</text>'
        )
    for key, label, color in series:
        path = " ".join(
            ("M" if index == 0 else "L") + f" {x(row['price']):.1f} {y(row[key]):.1f}"
            for index, row in enumerate(curves)
        )
        pieces.append(
            f'<path d="{path}" fill="none" stroke="{color}" stroke-width="3" stroke-linejoin="round"/>'
        )
    for key, anchor in (("PMC", "end"), ("PME", "start")):
        price = float(points.get(key, {}).get("price", low))
        offset = -6 if anchor == "end" else 6
        pieces.extend(
            [
                f'<line class="marker" x1="{x(price):.1f}" y1="{top}" x2="{x(price):.1f}" y2="{height - bottom}"/>',
                f'<text x="{x(price) + offset:.1f}" y="{top + 16}" text-anchor="{anchor}" font-size="11" font-weight="700">{key} ${price:g}</text>',
            ]
        )
    legend_x = left
    for index, (_, label, color) in enumerate(series):
        lx = legend_x + index * 190
        pieces.extend(
            [
                f'<line x1="{lx}" y1="{height - 20}" x2="{lx + 25}" y2="{height - 20}" stroke="{color}" stroke-width="3"/>',
                f'<text class="label" x="{lx + 32}" y="{height - 16}">{label}</text>',
            ]
        )
    pieces.append("</svg>")
    return "\n".join(pieces) + "\n"


def render_report_html(payload: dict, svg: str) -> str:
    provenance = html.escape(json.dumps(payload.get("provenance", {}), indent=2))
    uncertainty = payload.get("uncertainty") or payload.get("provenance", {}).get("uncertainty", {})
    if uncertainty:
        notice = f"Uncertainty: {uncertainty.get('kind', 'unavailable')}; available intervals are 95% marginal intervals."
        if uncertainty.get("converged") is False:
            notice += " WARNING: MCMC diagnostics did not pass; posterior summaries are provisional."
        if uncertainty.get("warning"):
            notice += " " + uncertainty["warning"]
        svg = f"<p>{html.escape(notice)}</p>" + svg
    return f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>green {html.escape(payload["kind"])} report</title><style>body{{max-width:960px;margin:40px auto;padding:0 24px;color:#1b211d;font:16px/1.6 system-ui,sans-serif}}h1{{font-family:Georgia,serif;color:#36794e}}svg{{max-width:100%;height:auto}}details{{margin-top:28px}}pre{{overflow:auto;background:#edf6f0;padding:16px}}</style></head><body><h1>green {html.escape(payload["kind"])} report</h1><p>Model: <code>{html.escape(payload["input"])}</code></p>{svg}<details><summary>Provenance</summary><pre>{provenance}</pre></details></body></html>\n'


def report_inventory(store: Store, required: list[str] | None = None) -> dict:
    state = store.state()
    active = active_resources(state)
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
        direct_data = (
            state.get("data", {}).get(event.get("input_ref"))
            if event.get("kind") in {"gabor-granger", "van-westendorp", "kano", "turf"}
            else None
        )
        model_data_ref = (model or {}).get("data_ref") or {}
        model_design_ref = (model or {}).get("design_ref") or {}
        current_data = direct_data or state.get("data", {}).get(
            model_data_ref.get("name")
        )
        current_design = state.get("designs", {}).get(model_design_ref.get("name"))
        data_fresh = bool(direct_data) or bool(
            current_data
            and current_data.get("artifact_hash") == model_data_ref.get("hash")
        )
        design_fresh = bool(direct_data) or bool(
            current_design
            and current_design.get("artifact_hash") == model_design_ref.get("hash")
        )
        quality_valid = False
        if current_data:
            quality_path = store.root / current_data["path"] / "quality.json"
            if quality_path.exists():
                try:
                    quality_payload = json.loads(
                        quality_path.read_text(encoding="utf-8")
                    )
                    quality_valid = bool(
                        quality_payload.get("valid")
                        and quality_payload.get("data_hash")
                        == current_data.get("artifact_hash")
                    )
                    if (
                        not quality_valid
                        and model
                        and model.get("coverage", {}).get("missing_choice_policy")
                        == "drop-task"
                    ):
                        try:
                            responses = read_artifact_json(
                                store, current_data["path"], "responses.parquet"
                            )["responses"]
                            _, coverage = apply_missing_choice_policy(
                                responses,
                                quality_for_data(store, current_data),
                                "drop-task",
                            )
                            quality_valid = coverage == model.get(
                                "coverage"
                            ) and quality_payload.get("data_hash") == current_data.get(
                                "artifact_hash"
                            )
                        except ValidationFailed:
                            quality_valid = False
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
        fresh = bool(
            (model and event.get("input_hash") == model.get("artifact_hash"))
            or (
                direct_data
                and event.get("input_hash") == direct_data.get("artifact_hash")
            )
        )
        record = {
            "name": name,
            "current_analysis": event.get("input_ref")
            == (active["data_name"] if direct_data else active["model_name"]),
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
            issues.append(
                {
                    "code": "REPORT_MISSING_OR_EMPTY",
                    "report": name,
                    "path": str(data_path),
                }
            )
        elif not integrity_ok:
            issues.append(
                {
                    "code": "REPORT_HASH_MISMATCH",
                    "report": name,
                    "expected": event.get("artifact_hash"),
                    "observed": observed_hash,
                }
            )
        if not fresh:
            issues.append(
                {
                    "code": "REPORT_STALE",
                    "report": name,
                    "model": event.get("input_ref"),
                }
            )
        if not data_fresh:
            issues.append(
                {
                    "code": "REPORT_DATA_STALE",
                    "report": name,
                    "data_ref": model_data_ref,
                }
            )
        if not design_fresh:
            issues.append(
                {
                    "code": "REPORT_DESIGN_STALE",
                    "report": name,
                    "design_ref": model_design_ref,
                }
            )
        if not quality_valid:
            issues.append(
                {
                    "code": "REPORT_DATA_QUALITY_UNVERIFIED",
                    "report": name,
                    "data_ref": model_data_ref,
                }
            )
        if not model_converged:
            issues.append(
                {
                    "code": "REPORT_MODEL_NOT_CONVERGED",
                    "report": name,
                    "model": event.get("input_ref"),
                }
            )
    required_kinds = required or []
    valid_kinds = {
        row["kind"]
        for row in records
        if row["current_analysis"]
        and row["exists"]
        and row["nonempty"]
        and row["fresh"]
        and row["integrity_ok"]
        and row["data_fresh"]
        and row["design_fresh"]
        and row["quality_valid"]
        and row["model_converged"]
    }
    missing = [kind for kind in required_kinds if kind not in valid_kinds]
    issues.extend({"code": "REQUIRED_REPORT_MISSING", "kind": kind} for kind in missing)
    return {
        "valid": not issues,
        "reports": records,
        "required": required_kinds,
        "missing": missing,
        "issues": issues,
    }


def parse_vary_ref(value: str) -> tuple[str, str]:
    if "." not in value:
        raise InvalidInput(
            "Vary reference must be product.attribute.",
            {"vary": value},
            "Use e.g. --vary dell.price.",
        )
    product, attribute = value.split(".", 1)
    if not product or not attribute:
        raise InvalidInput(
            "Vary reference must be product.attribute.",
            {"vary": value},
            "Use e.g. --vary dell.price.",
        )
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
        raise InvalidInput(
            "Range step direction does not reach stop.", {"range": value}
        )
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


def sensitivity_values(
    dimensions: dict, attribute: str, range_: str | None, values: str | None
) -> list[object]:
    if range_ and values:
        raise InvalidInput(
            "Use either --range or --values, not both.",
            {"range": range_, "values": values},
        )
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
    return next(
        (
            row
            for row in simulation.get("products", [])
            if row.get("product") == product
        ),
        None,
    )


def load_study_spec(file: Path) -> dict:
    try:
        return validate_spec(yaml.safe_load(file.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError) as exc:
        raise InvalidInput(
            "Cannot read study specification.", {"path": str(file), "reason": str(exc)}
        ) from exc
