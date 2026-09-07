"""Green project commands."""

from __future__ import annotations

from ..cli_core import (
    InvalidInput,
    NotFound,
    Path,
    Store,
    ValidationFailed,
    __version__,
    _init_directory_warnings,
    active_resources,
    app,
    collection_changes,
    ctx_opts,
    design_identifiability_for,
    fail,
    file_hash,
    find_entity,
    finish,
    installation_info,
    parse_seq_ref,
    phase_state,
    project_app,
    report_inventory,
    state_summary,
    store_from_ctx,
    typer,
    validate_artifact_events,
    workflow_app,
    write_json,
)


@app.command("init")
def init(
    ctx: typer.Context,
    directory: Path | None = typer.Argument(None),
    study_type: str = typer.Option("generic-conjoint", "--type"),
    description: str | None = typer.Option(
        None,
        "--description",
        help="One-line description of the study subject (used in fielding prompts).",
    ),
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
    description: str = typer.Argument(
        ..., help="One-line description of the study subject."
    ),
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        project_path = store.path("project.json")
        project = store.project()
        previous = project.get("description")
        project["description"] = description
        write_json(project_path, project)
        event = store.append_event(
            "green project describe",
            "project.described",
            {"description": description, "previous": previous},
        )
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
        finish(
            "green project show",
            store.root,
            {"project": store.project()},
            human=opts.human,
        )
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
                "documentation": {
                    "tutorial": "docs/index.html",
                    "topics_command": "green docs list",
                },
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
            {
                "phase": workflow["phase"],
                "blockers": workflow.get("blockers", []),
                "recommended": actions[0] if actions else None,
                "action": actions[0] if actions else None,
                "checklist": workflow["checklist"],
            },
            next_steps=actions[:1],
            human=opts.human,
        )
    except Exception as exc:
        fail("green next", None, exc, opts.human)


@app.command("show")
def show(
    ctx: typer.Context,
    name: str | None = typer.Argument(None),
    at: str | None = typer.Option(None, "--at"),
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        seq = parse_seq_ref(at)
        state = store.state(until_seq=seq)
        data = {"state": state, "as_of": seq}
        if name:
            data = {"entity": find_entity(state, name), "as_of": seq}
        finish(
            "green show",
            store.root,
            data,
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green show", None, exc, opts.human)


@app.command("validate")
def validate(
    ctx: typer.Context,
    require_report: list[str] = typer.Option(None, "--require-report"),
) -> None:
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
                if design_name == active_resources(store.state())["design_name"]:
                    design_identifiability_issues.extend(
                        {**issue, "design": design_name}
                        for issue in diagnostics["blocking_issues"]
                    )
        report_check = (
            report_inventory(store, required=require_report or [])
            if require_report
            else None
        )
        report_issues = report_check["issues"] if report_check else []
        issues = (
            chain_issues
            + definition_issues
            + artifact_issues
            + design_identifiability_issues
            + report_issues
        )
        warnings = []
        for name, design in store.state()["designs"].items():
            meta_path = store.root / design["path"] / "meta.json"
            if not meta_path.exists():
                warnings.append(
                    {
                        "code": "MISSING_DESIGN_META",
                        "message": f"Missing meta for design {name}.",
                    }
                )
        warnings.extend(artifact_warnings)
        if design_identifiability_issues:
            raise ValidationFailed(
                "One or more designs are not identifiable.",
                {
                    "designs": design_identifiability_checks,
                    "blocking_issues": design_identifiability_issues,
                },
                "Regenerate choice sets before fielding or estimation.",
            )
        if report_issues:
            raise ValidationFailed(
                "Required report verification failed.",
                {"reports": report_check, "issues": report_issues},
                "Run `green report list`, regenerate missing or stale reports, and retry validation.",
            )
        if require_report and issues:
            raise ValidationFailed("Analysis verification failed.", {"issues": issues})
        if require_report:
            store.append_event(
                "green validate",
                "analysis.verified",
                {
                    "verified_head": store.state()["head_seq"],
                    "required_reports": require_report,
                },
            )
        finish(
            "green validate",
            store.root,
            {
                "valid": not issues,
                "issues": issues,
                "checks": {
                    "event_chain": {"valid": not chain_issues, "issues": chain_issues},
                    "definition": {
                        "valid": not definition_issues,
                        "issues": definition_issues,
                    },
                    "artifacts": {
                        "valid": not artifact_issues,
                        "issues": artifact_issues,
                    },
                    "design_identifiability": {
                        "valid": not design_identifiability_issues,
                        "issues": design_identifiability_issues,
                        "designs": design_identifiability_checks,
                    },
                    "reports": report_check
                    or {"valid": True, "issues": [], "required": []},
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
        finish(
            "green workflow phase",
            store.root if store else None,
            data,
            next_steps=data["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green workflow phase", None, exc, opts.human)


@workflow_app.command("checklist")
def workflow_checklist(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx, require=False)
        data = phase_state(store)
        finish(
            "green workflow checklist",
            store.root if store else None,
            {"checklist": data["checklist"], "phase": data["phase"]},
            next_steps=data["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green workflow checklist", None, exc, opts.human)


@app.command("log")
def log(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        finish(
            "green log",
            store.root,
            {"events": store.read_events()},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green log", None, exc, opts.human)


@app.command("describe")
def describe(
    ctx: typer.Context, path: Path, depth: int = typer.Option(3, "--depth")
) -> None:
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
        finish(
            "green describe",
            store.root,
            data,
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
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
            raise InvalidInput(
                "Both diff arguments must be sequence references.",
                {"from": from_seq, "to": to_seq},
                "Use e.g. green diff seq:2 seq:5.",
            )
        before = store.state(until_seq=a)
        after = store.state(until_seq=b)
        collections = [
            "dimensions",
            "prohibitions",
            "constraints",
            "interactions",
            "reference_levels",
            "designs",
            "generated",
            "plans",
            "agent_lists",
            "data",
            "models",
            "markets",
            "reports",
        ]
        changes = {
            collection: change
            for collection in collections
            if (change := collection_changes(before, after, collection))
            != {"added": [], "removed": [], "changed": []}
        }
        data = {
            "from": state_summary(before),
            "to": state_summary(after),
            "changes": changes,
        }
        finish(
            "green diff",
            store.root,
            data,
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green diff", None, exc, opts.human)


@app.command("version")
def version(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    finish(
        "green version",
        None,
        {"version": __version__},
        human=opts.human,
        human_text=__version__,
    )


@app.command("doctor")
def doctor(ctx: typer.Context) -> None:
    data, warnings = installation_info()
    finish("green doctor", None, data, warnings=warnings, human=ctx_opts(ctx).human)
