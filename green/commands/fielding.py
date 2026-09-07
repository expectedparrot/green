"""Green fielding commands."""

from __future__ import annotations

from ..cli_core import (
    AlreadyExists,
    InvalidInput,
    NotFound,
    Path,
    ValidationFailed,
    _field_build,
    agent_list_definition,
    build_bayesian_d_optimal_rows,
    build_design_rows,
    build_maxdiff_design_rows,
    candidate_profiles,
    ctx_opts,
    design_app,
    design_identifiability,
    design_task_summary,
    fail,
    field_app,
    file_hash,
    finish,
    json,
    phase_state,
    plan_app,
    progress,
    quality_for_data,
    read_artifact_json,
    require_agent_list_state,
    require_data_event,
    require_force,
    require_identifiable_design,
    respondent_ids_from_responses,
    store_from_ctx,
    typer,
    utc_now,
    validate_name,
    write_json,
    write_plan_artifact,
    write_table_payload,
)


@design_app.command("generate")
def design_generate(
    ctx: typer.Context,
    name: str = typer.Option(..., "--name"),
    method: str = typer.Option("bayesian-d-optimal", "--method"),
    tasks_per_respondent: int = typer.Option(12, "--tasks-per-respondent"),
    alternatives: int = typer.Option(3, "--alternatives"),
    versions: int = typer.Option(1, "--versions"),
    seed: int = typer.Option(..., "--seed"),
    priors: Path | None = typer.Option(
        None, "--priors", help="JSON coefficient priors for Bayesian D-optimal design."
    ),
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
            raise InvalidInput(
                "This study type does not use generated choice designs.",
                {"study_type": state["project"]["study_type"]},
                "Run `green next` to build its method-specific fielding package.",
            )
        is_maxdiff = state["project"]["study_type"] == "maxdiff"
        if is_maxdiff and method != "balanced":
            raise InvalidInput(
                "MaxDiff design method must be balanced.",
                {"method": method},
                "Use `--method balanced`.",
            )
        if not is_maxdiff and method not in {"full-factorial", "bayesian-d-optimal"}:
            raise InvalidInput(
                "CBC design method must be bayesian-d-optimal or full-factorial.",
                {"method": method},
            )
        if priors is not None and (is_maxdiff or method != "bayesian-d-optimal"):
            raise InvalidInput(
                "--priors is supported only with --method bayesian-d-optimal.",
                {"method": method},
            )
        if is_maxdiff:
            rows, design_info = build_maxdiff_design_rows(
                state, alternatives, versions, tasks_per_respondent, seed
            )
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
            rows, design_info = build_design_rows(
                state,
                alternatives,
                versions,
                tasks_per_respondent=tasks_per_respondent,
                seed=seed,
            )
        identifiability = (
            {
                "identifiable": design_info["balance"]["valid"],
                "blocking_issues": []
                if design_info["balance"]["valid"]
                else [
                    {
                        "code": "MAXDIFF_EXPOSURE_IMBALANCE",
                        "message": "Item exposure differs by more than one.",
                    }
                ],
                "balance": design_info["balance"],
            }
            if is_maxdiff
            else design_identifiability({"rows": rows}, state.get("interactions", {}))
        )
        warnings = []
        actual_tasks = design_info.get("actual_tasks_per_respondent", 0)
        full_factorial = design_info.get("full_factorial_tasks", 0)
        if not is_maxdiff and actual_tasks < tasks_per_respondent:
            warnings.append(
                {
                    "code": "TASKS_CAPPED",
                    "message": f"Profile space has only {design_info['profiles_available']} combos; generated {actual_tasks} tasks (requested {tasks_per_respondent}).",
                    "full_factorial_tasks": full_factorial,
                    "actual_tasks_per_respondent": actual_tasks,
                }
            )
        elif not is_maxdiff and design_info.get("sampled"):
            warnings.append(
                {
                    "code": "TASKS_SUBSAMPLED",
                    "message": f"Full-factorial would require {full_factorial} tasks; sampled {actual_tasks} as requested (seed={seed}).",
                    "full_factorial_tasks": full_factorial,
                    "actual_tasks_per_respondent": actual_tasks,
                }
            )
        if not identifiability["identifiable"]:
            warnings.append(
                {
                    "code": "DESIGN_NOT_IDENTIFIABLE",
                    "message": "Generated choice sets do not identify every requested effect; fielding and estimation will be blocked.",
                    "blocking_issues": identifiability["blocking_issues"],
                }
            )
        rel_dir = Path(".green") / "designs" / name
        abs_dir = store.root / rel_dir
        abs_dir.mkdir(parents=True, exist_ok=True)
        design_path = abs_dir / "design.parquet"
        design_schema = "maxdiff-design-v1" if is_maxdiff else "cbc-design-v1"
        write_table_payload(
            design_path,
            rows,
            artifact_kind="design",
            project=state["project"],
            schema=design_schema,
            row_key="rows",
        )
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
            {
                "name": name,
                "method": method,
                "params": meta["params"],
                "seed": seed,
                "input_hash": state["head_hash"],
                "identifiable": identifiability["identifiable"],
                "artifact_hash": artifact_hash,
                "path": str(rel_dir),
            },
        )
        meta["created_by_event"] = event["seq"]
        write_json(abs_dir / "meta.json", meta)
        finish(
            "green design generate",
            store.root,
            {"design": meta, "n_rows": len(rows), "identifiability": identifiability},
            artifacts={"design": str(design_path), "meta": str(abs_dir / "meta.json")},
            warnings=warnings,
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green design generate", None, exc, opts.human)


@design_app.command("inspect")
def design_inspect(ctx: typer.Context, name: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        design = store.require_design(name)
        meta = json.loads(
            (store.root / design["path"] / "meta.json").read_text(encoding="utf-8")
        )
        payload = read_artifact_json(store, design["path"], "design.parquet")
        diagnostics = (
            meta.get("identifiability")
            if store.project()["study_type"] == "maxdiff"
            else design_identifiability(payload, store.state().get("interactions", {}))
        )
        finish(
            "green design inspect",
            store.root,
            {
                "meta": meta,
                "preview": payload["rows"][:10],
                "n_rows": len(payload["rows"]),
                "identifiability": diagnostics,
            },
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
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
            diagnostics = json.loads(
                (store.root / design["path"] / "meta.json").read_text(encoding="utf-8")
            ).get("identifiability")
        else:
            diagnostics = (
                design_identifiability(
                    read_artifact_json(store, design["path"], "design.parquet"),
                    store.state().get("interactions", {}),
                )
                if path.exists()
                else None
            )
        issues = (
            []
            if integrity_ok
            else [
                {
                    "code": "HASH_MISMATCH",
                    "message": "Design artifact hash does not match event payload.",
                }
            ]
        )
        if diagnostics:
            issues.extend(diagnostics["blocking_issues"])
        finish(
            "green design validate",
            store.root,
            {
                "valid": integrity_ok
                and bool(diagnostics and diagnostics["identifiable"]),
                "issues": issues,
                "identifiability": diagnostics,
            },
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green design validate", None, exc, opts.human)


@design_app.command("delete")
def design_delete(
    ctx: typer.Context, name: str, force: bool = typer.Option(False, "--force")
) -> None:
    opts = ctx_opts(ctx)
    try:
        require_force(force, "Deleting a design")
        store = store_from_ctx(ctx)
        previous = store.require_design(name)
        event = store.append_event(
            "green design delete",
            "artifact.deleted",
            {"kind": "design", "name": name, "previous": previous},
        )
        finish(
            "green design delete",
            store.root,
            {"event": event, "deleted": name},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green design delete", None, exc, opts.human)


@design_app.command("codegen")
def design_codegen(
    ctx: typer.Context,
    name: str,
    agent_list: str | None = typer.Option(None, "--agent-list"),
    job_name: str | None = typer.Option(None, "--job-name"),
    model: str = typer.Option("gpt-5.4-mini", "--model"),
    output_dir: Path = typer.Option(
        Path("."),
        "--output-dir",
        help="Public artifact directory; defaults to the current working directory.",
    ),
    copy_working: bool = typer.Option(True, "--copy-working/--no-copy-working"),
    replace_generated: bool = typer.Option(
        False,
        "--replace",
        "--replace-generated",
        help="Replace existing files in the selected output directory.",
    ),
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
    output_dir: Path = typer.Option(
        Path("."),
        "--output-dir",
        help="Public artifact directory; defaults to the current working directory.",
    ),
    replace_generated: bool = typer.Option(
        False,
        "--replace",
        "--replace-generated",
        help="Replace existing files in the selected output directory.",
    ),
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
        event = store.append_event(
            "green field register", "fielding.registered", remote
        )
        finish(
            "green field register",
            store.root,
            {"remote": remote, "event": event},
            artifacts={"remote": str(remote_path)},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green field register", None, exc, opts.human)


@plan_app.command("field")
def plan_field(
    ctx: typer.Context,
    design: str | None = typer.Option(None, "--design"),
    job_name: str | None = typer.Option(None, "--job-name"),
) -> None:
    opts = ctx_opts(ctx)
    try:
        progress(
            opts,
            "green plan field",
            "start",
            "Preparing fielding plan.",
            design=design,
            job_name=job_name or design,
        )
        store = store_from_ctx(ctx)
        special = store.project()["study_type"] in {
            "gabor-granger",
            "van-westendorp",
            "kano",
            "turf",
        }
        if not special and not design:
            raise InvalidInput(
                "Choice-based fielding plans require --design.",
                {"study_type": store.project()["study_type"]},
            )
        if design:
            require_identifiable_design(store, design, stage="fielding planning")
        job = job_name or design or store.project()["study_type"]
        if design:
            summary = design_task_summary(store, design)
        else:
            generated_item = store.state()["generated"].get(job)
            if not generated_item:
                raise NotFound("fielding job", job)
            package_root = store.root / Path(
                generated_item.get("copied_to") or generated_item["path"]
            )
            question_map = json.loads(
                (package_root / "question-map.json").read_text(encoding="utf-8")
            )
            summary = {"n_tasks": len(question_map), "n_rows": len(question_map)}
        name = f"field_{job}"
        generated_params = store.state()["generated"].get(job, {}).get("params", {})
        generated_item = store.state()["generated"].get(job, {})
        package_ref = Path(
            generated_item.get("copied_to") or generated_item.get("path", ".")
        )
        jobs_path = str(package_ref / "jobs.ep")
        results_path = str(package_ref / "results.ep")
        expected_interviews = (
            len(
                agent_list_definition(
                    require_agent_list_state(store, generated_params.get("agent_list"))
                )["agents"]
            )
            if generated_params.get("agent_list")
            else 3
        )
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
                {
                    "stage": "inspect",
                    "cwd": ".",
                    "argv": ["ep", "inspect", jobs_path],
                    "expected_outputs": [],
                    "requires_user_approval": False,
                },
                {
                    "stage": "cost",
                    "cwd": ".",
                    "argv": ["ep", "jobs", "cost", jobs_path],
                    "expected_outputs": [],
                    "requires_user_approval": False,
                    "may_spend_money": False,
                },
                {
                    "stage": "execute",
                    "cwd": ".",
                    "argv": [
                        "ep",
                        "run",
                        jobs_path,
                        "--model",
                        suggested_model,
                        "--output",
                        results_path,
                    ],
                    "expected_outputs": [results_path],
                    "requires_user_approval": True,
                },
                {
                    "stage": "import",
                    "cwd": ".",
                    "argv": [
                        "green",
                        "--project-dir",
                        str(store.root),
                        "data",
                        "import-edsl",
                        results_path,
                        *(["--design", design] if design else []),
                        "--job-name",
                        job,
                        "--name",
                        "field_run_1",
                    ],
                    "expected_event": "data.imported",
                    "requires_user_approval": False,
                },
            ],
            "record_after": {
                "command": f"green data import-edsl {results_path}{f' --design {design}' if design else ''} --job-name {job} --name field_run_1"
            },
        }
        progress(
            opts,
            "green plan field",
            "write",
            "Writing durable plan artifact.",
            name=name,
        )
        plan["ready_for_execution"] = bool(generated_item)
        if not generated_item:
            plan["commands"] = [
                {
                    "stage": "build",
                    "cwd": str(store.root),
                    "argv": [
                        "green",
                        "--project-dir",
                        str(store.root),
                        "field",
                        "build",
                        "--design",
                        design,
                        "--job-name",
                        job,
                    ],
                    "requires_user_approval": False,
                }
            ]
        for action in plan["commands"]:
            action["cwd"] = str(store.root)
        event, abs_path = write_plan_artifact(
            store,
            "green plan field",
            name,
            "field",
            {
                "design": design,
                "job_name": job,
                "generation_hash": generated_item.get("artifact_hash"),
            },
            plan,
        )
        progress(
            opts,
            "green plan field",
            "complete",
            "Plan created.",
            path=str(abs_path),
            event_seq=event["seq"],
        )
        finish(
            "green plan field",
            store.root,
            {"plan": plan, "event": event},
            artifacts={"plan": str(abs_path)},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green plan field", None, exc, opts.human)


@plan_app.command("estimate")
def plan_estimate(
    ctx: typer.Context,
    data: str = typer.Option(..., "--data"),
    method: str = typer.Option(..., "--method"),
    name: str = typer.Option(..., "--name"),
    missing_choice_policy: str | None = typer.Option(None, "--missing-choice-policy"),
) -> None:
    opts = ctx_opts(ctx)
    try:
        progress(
            opts,
            "green plan estimate",
            "start",
            "Preparing estimation plan.",
            data=data,
            method=method,
            name=name,
        )
        if method not in {"mnl", "hb", "latent-class"}:
            raise InvalidInput(
                "Estimate method must be mnl, hb, or latent-class.", {"method": method}
            )
        store = store_from_ctx(ctx)
        validate_name(name, "model")
        data_event = require_data_event(store, data)
        quality = quality_for_data(store, data_event)
        if not quality["valid"] and missing_choice_policy != "drop-task":
            raise ValidationFailed(
                "Cannot plan estimation for data with blocking quality issues.",
                {"blocking_issues": quality["blocking_issues"]},
                "Correct the data or invoke an estimator with an explicit missing-choice policy.",
            )
        if missing_choice_policy not in {None, "drop-task"}:
            raise InvalidInput(
                "Missing-choice policy must be drop-task when provided.",
                {"missing_choice_policy": missing_choice_policy},
            )
        responses = read_artifact_json(
            store, data_event["path"], "responses.parquet"
        ).get("responses", [])
        respondent_ids = respondent_ids_from_responses(responses)
        task_keys = {
            (row.get("respondent_id"), row.get("version"), row.get("task_id"))
            for row in responses
        }
        design_ref = data_event.get("design_ref", {})
        n_parameters = (
            (
                sum(
                    len(items) for items in store.state().get("item_lists", {}).values()
                )
                - 1
            )
            if store.project()["study_type"] == "maxdiff"
            else len(store.state().get("dimensions", {}))
        )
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
            "approval_reason": "Expensive or long-running estimation should be reviewed before execution."
            if requires_approval
            else "MNL milestone estimation is local and inexpensive.",
            "method": method,
            "inputs": {
                "data": data,
                "design": design_ref,
                "missing_choice_policy": missing_choice_policy,
            },
            "estimates": {
                "respondents": len(respondent_ids),
                "respondent_tasks": len(task_keys),
                "response_rows": len(responses),
                "parameters_lower_bound": n_parameters,
                "rough_runtime_seconds": max(1, len(responses) // 100)
                if method == "mnl"
                else max(60, len(responses) * 2),
                "checkpoint_path": str(
                    Path(".green") / "models" / name / "checkpoint.json"
                )
                if method in {"hb", "latent-class"}
                else None,
            },
            "commands": [{"cwd": ".", "argv": command.split()}],
            "record_after": {"command": "green estimate diagnose " + name},
        }
        progress(
            opts,
            "green plan estimate",
            "write",
            "Writing durable plan artifact.",
            name=plan["name"],
        )
        event, abs_path = write_plan_artifact(
            store,
            "green plan estimate",
            plan["name"],
            "estimate",
            {"data": data, "method": method, "name": name},
            plan,
        )
        progress(
            opts,
            "green plan estimate",
            "complete",
            "Plan created.",
            path=str(abs_path),
            event_seq=event["seq"],
        )
        finish(
            "green plan estimate",
            store.root,
            {"plan": plan, "event": event},
            artifacts={"plan": str(abs_path)},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green plan estimate", None, exc, opts.human)
