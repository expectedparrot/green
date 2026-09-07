"""Green estimation commands."""

from __future__ import annotations

from ..cli_core import (
    AlreadyExists,
    InvalidInput,
    NotFound,
    Path,
    ValidationFailed,
    constraint_diagnostics,
    ctx_opts,
    estimate_app,
    estimate_choice_counts,
    estimation_responses,
    fail,
    file_hash,
    finish,
    fit_hb,
    fit_latent_class,
    fit_maxdiff_hb,
    fit_maxdiff_latent_class,
    fit_maxdiff_mnl,
    fit_mnl,
    json,
    phase_state,
    progress,
    read_artifact_json,
    read_table_payload,
    require_data_event,
    require_force,
    require_identifiable_design,
    require_model_event,
    respondent_ids_from_responses,
    store_from_ctx,
    typer,
    utc_now,
    validate_name,
    write_json,
    write_table_payload,
)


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
            raise InvalidInput(
                "MNL method must be mle or choice-counts.", {"method": method}
            )
        state = store.state()
        if name in state["models"]:
            raise AlreadyExists("model", name)
        data_event = require_data_event(store, data)
        design_ref = data_event.get("design_ref") or {}
        design_name = design_ref.get("name")
        if not design_name:
            raise ValidationFailed(
                "Data set has no design reference.",
                {"data": data},
                "Import conjoint data with `--design`.",
            )
        design_event = store.require_design(design_name)
        design_payload = read_artifact_json(
            store, design_event["path"], "design.parquet"
        )
        responses_payload = read_artifact_json(
            store, data_event["path"], "responses.parquet"
        )
        is_maxdiff = store.project()["study_type"] == "maxdiff"
        if is_maxdiff:
            responses_payload, coverage = estimation_responses(
                store, data_event, responses_payload, missing_choice_policy
            )
        else:
            responses_payload, coverage = estimation_responses(
                store, data_event, responses_payload, missing_choice_policy
            )
        realized_task_keys = {
            (int(row["version"]), int(row["task_id"]))
            for row in responses_payload.get("responses", [])
        }
        identifiability = require_identifiable_design(
            store,
            design_name,
            stage="MNL estimation",
            realized_task_keys=realized_task_keys,
        )
        current_state = store.state()
        analysis = (
            fit_maxdiff_mnl(design_payload, responses_payload)
            if is_maxdiff
            else (
                fit_mnl(
                    design_payload,
                    responses_payload,
                    current_state.get("interactions", {}),
                )
                if method == "mle"
                else estimate_choice_counts(
                    design_payload,
                    responses_payload,
                    current_state.get("interactions", {}),
                )
            )
        )
        if dry_run:
            finish(
                "green estimate mnl",
                store.root,
                {
                    "dry_run": True,
                    "method": analysis["method"],
                    "would_create": name,
                    "summary": {
                        **{k: analysis[k] for k in ["n_response_rows", "dimensions"]},
                        "coverage": coverage,
                        "identifiability": identifiability,
                    },
                },
                next_steps=phase_state(store)["recommended_next_steps"],
                human=opts.human,
            )
            return
        rel_dir = Path(".green") / "models" / name
        abs_dir = store.root / rel_dir
        abs_dir.mkdir(parents=True, exist_ok=True)
        write_table_payload(
            abs_dir / "coefficients.parquet",
            analysis["coefficients"],
            artifact_kind="model-coefficients",
            project=store.project(),
            schema="choice-counts-coefficients-v1",
            row_key="coefficients",
        )
        constraints = current_state.get("constraints", {})
        constraint_checks = (
            []
            if is_maxdiff
            else constraint_diagnostics(
                analysis["coefficients"],
                constraints,
                current_state.get("dimensions", {}),
            )
        )
        diagnostics = {
            "method": analysis["method"],
            "note": "Paired Bradley-Terry MNL from best/worst implied comparisons."
            if is_maxdiff
            else (
                "Maximum-likelihood MNL."
                if analysis["method"] == "mnl-mle"
                else "Diagnostic estimator: centered chosen rates by attribute level."
            ),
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
            "interactions": sorted(
                current_state.get("interactions", {}).values(),
                key=lambda item: item["dimensions"],
            ),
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
            {
                "name": name,
                "method": analysis["method"],
                "params": {
                    "method": method,
                    "missing_choice_policy": coverage["missing_choice_policy"],
                },
                "data_ref": meta["data_ref"],
                "design_ref": design_ref,
                "coverage": coverage,
                "artifact_hash": artifact_hash,
                "path": str(rel_dir),
            },
        )
        meta["created_by_event"] = event["seq"]
        write_json(abs_dir / "meta.json", meta)
        finish(
            "green estimate mnl",
            store.root,
            {"model": meta, "diagnostics": diagnostics},
            artifacts={"model": str(abs_dir)},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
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
            raise InvalidInput(
                "Iterations must be positive.", {"iterations": iterations}
            )
        state = store.state()
        if name in state["models"]:
            raise AlreadyExists("model", name)
        data_event = require_data_event(store, data)
        design_ref = data_event.get("design_ref") or {}
        design_name = design_ref.get("name")
        if not design_name:
            raise ValidationFailed(
                "Data set has no design reference.",
                {"data": data},
                "Import conjoint data with `--design`.",
            )
        design_event = store.require_design(design_name)
        design_payload = read_artifact_json(
            store, design_event["path"], "design.parquet"
        )
        responses_payload = read_artifact_json(
            store, data_event["path"], "responses.parquet"
        )
        responses_payload, coverage = estimation_responses(
            store, data_event, responses_payload, missing_choice_policy
        )
        realized_task_keys = {
            (int(row["version"]), int(row["task_id"]))
            for row in responses_payload.get("responses", [])
        }
        identifiability = require_identifiable_design(
            store,
            design_name,
            stage="HB estimation",
            realized_task_keys=realized_task_keys,
        )
        respondents = respondent_ids_from_responses(
            responses_payload.get("responses", [])
        )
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
                        "checkpoint_path": str(
                            Path(".green") / "models" / name / "checkpoint.json"
                        ),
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
        progress(
            opts,
            "green estimate hb",
            "start",
            "Fitting HB MAP estimator.",
            data=data,
            name=name,
            iterations=iterations,
            seed=seed,
        )
        rel_dir = Path(".green") / "models" / name
        abs_dir = store.root / rel_dir
        abs_dir.mkdir(parents=True, exist_ok=True)
        write_json(
            abs_dir / "checkpoint.json",
            {
                "name": name,
                "method": "hb-map",
                "data": data,
                "seed": seed,
                "requested_iterations": iterations,
                "completed_iterations": int(checkpoint.get("completed_iterations", 0)),
                "status": "running",
                "resumed_from": checkpoint or None,
                "updated_at": utc_now(),
            },
        )
        current_state = store.state()
        analysis = (
            fit_maxdiff_hb(
                design_payload, responses_payload, seed=seed, iterations=iterations
            )
            if is_maxdiff
            else fit_hb(
                design_payload,
                responses_payload,
                current_state.get("interactions", {}),
                seed=seed,
                iterations=iterations,
            )
        )
        progress(
            opts,
            "green estimate hb",
            "write",
            "Writing model artifacts.",
            respondents=analysis["n_respondents"],
        )
        write_table_payload(
            abs_dir / "coefficients.parquet",
            analysis["coefficients"],
            artifact_kind="model-coefficients",
            project=store.project(),
            schema="choice-counts-coefficients-v1",
            row_key="coefficients",
        )
        write_table_payload(
            abs_dir / "respondent_coefficients.parquet",
            analysis["respondent_coefficients"],
            artifact_kind="respondent-coefficients",
            project=store.project(),
            schema="respondent-coefficients-v1",
            row_key="respondent_coefficients",
        )
        constraints = current_state.get("constraints", {})
        constraint_checks = (
            []
            if is_maxdiff
            else constraint_diagnostics(
                analysis["coefficients"],
                constraints,
                current_state.get("dimensions", {}),
            )
        )
        diagnostics = {
            "method": analysis["method"],
            "note": "Empirical-Bayes MaxDiff MAP: respondent item utilities are shrunk toward pooled Bradley-Terry utilities."
            if is_maxdiff
            else "Empirical-Bayes HB MAP estimator: respondent utilities are shrunk toward pooled MNL utilities.",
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
            "interactions": sorted(
                current_state.get("interactions", {}).values(),
                key=lambda item: item["dimensions"],
            ),
            "reference_levels": current_state.get("reference_levels", {}),
            "resumed": bool(resume),
            "coverage": coverage,
            "identifiability": identifiability,
        }
        write_json(abs_dir / "diagnostics.json", diagnostics)
        artifact_hash = file_hash(abs_dir / "coefficients.parquet")
        write_json(
            abs_dir / "checkpoint.json",
            {
                "name": name,
                "method": "hb-map",
                "data": data,
                "seed": seed,
                "requested_iterations": iterations,
                "completed_iterations": iterations,
                "status": "complete",
                "artifact_hash": artifact_hash,
                "updated_at": utc_now(),
            },
        )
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
            {
                "name": name,
                "method": analysis["method"],
                "params": {
                    "iterations": iterations,
                    "seed": seed,
                    "resume": resume,
                    "missing_choice_policy": coverage["missing_choice_policy"],
                },
                "data_ref": meta["data_ref"],
                "design_ref": design_ref,
                "coverage": coverage,
                "seed": seed,
                "artifact_hash": artifact_hash,
                "path": str(rel_dir),
            },
        )
        meta["created_by_event"] = event["seq"]
        write_json(abs_dir / "meta.json", meta)
        progress(
            opts,
            "green estimate hb",
            "complete",
            "HB model estimated.",
            event_seq=event["seq"],
        )
        finish(
            "green estimate hb",
            store.root,
            {"model": meta, "diagnostics": diagnostics},
            artifacts={
                "model": str(abs_dir),
                "checkpoint": str(abs_dir / "checkpoint.json"),
            },
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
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
            raise InvalidInput(
                "Iterations must be positive.", {"iterations": iterations}
            )
        class_value: int | str
        if classes == "auto":
            class_value = "auto"
        else:
            try:
                class_value = int(classes)
            except ValueError as exc:
                raise InvalidInput(
                    "Classes must be a positive integer or auto.", {"classes": classes}
                ) from exc
            if class_value < 1:
                raise InvalidInput("Classes must be positive.", {"classes": classes})
        state = store.state()
        if name in state["models"]:
            raise AlreadyExists("model", name)
        data_event = require_data_event(store, data)
        design_ref = data_event.get("design_ref") or {}
        design_name = design_ref.get("name")
        if not design_name:
            raise ValidationFailed(
                "Data set has no design reference.",
                {"data": data},
                "Import conjoint data with `--design`.",
            )
        design_event = store.require_design(design_name)
        design_payload = read_artifact_json(
            store, design_event["path"], "design.parquet"
        )
        responses_payload = read_artifact_json(
            store, data_event["path"], "responses.parquet"
        )
        responses_payload, coverage = estimation_responses(
            store, data_event, responses_payload, missing_choice_policy
        )
        realized_task_keys = {
            (int(row["version"]), int(row["task_id"]))
            for row in responses_payload.get("responses", [])
        }
        identifiability = require_identifiable_design(
            store,
            design_name,
            stage="latent-class estimation",
            realized_task_keys=realized_task_keys,
        )
        respondents = respondent_ids_from_responses(
            responses_payload.get("responses", [])
        )
        covariate_names = [
            item.strip() for item in (covariates or "").split(",") if item.strip()
        ]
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
        progress(
            opts,
            "green estimate latent-class",
            "start",
            "Fitting latent-class MNL.",
            data=data,
            name=name,
            classes=classes,
            iterations=iterations,
            seed=seed,
        )
        current_state = store.state()
        analysis = (
            fit_maxdiff_latent_class(
                design_payload,
                responses_payload,
                classes=class_value,
                seed=seed,
                iterations=iterations,
            )
            if is_maxdiff
            else fit_latent_class(
                design_payload,
                responses_payload,
                current_state.get("interactions", {}),
                classes=class_value,
                seed=seed,
                iterations=iterations,
            )
        )
        rel_dir = Path(".green") / "models" / name
        abs_dir = store.root / rel_dir
        abs_dir.mkdir(parents=True, exist_ok=True)
        write_table_payload(
            abs_dir / "coefficients.parquet",
            analysis["coefficients"],
            artifact_kind="model-coefficients",
            project=store.project(),
            schema="choice-counts-coefficients-v1",
            row_key="coefficients",
        )
        write_table_payload(
            abs_dir / "class_coefficients.parquet",
            analysis["class_coefficients"],
            artifact_kind="class-coefficients",
            project=store.project(),
            schema="class-coefficients-v1",
            row_key="class_coefficients",
        )
        write_table_payload(
            abs_dir / "class_membership.parquet",
            analysis["class_membership"],
            artifact_kind="class-membership",
            project=store.project(),
            schema="class-membership-v1",
            row_key="class_membership",
        )
        constraint_checks = (
            []
            if is_maxdiff
            else constraint_diagnostics(
                analysis["coefficients"],
                current_state.get("constraints", {}),
                current_state.get("dimensions", {}),
            )
        )
        diagnostics = {
            "method": analysis["method"],
            "note": "Latent-class Bradley-Terry model fitted with EM over respondent-level membership."
            if is_maxdiff
            else "Latent-class MNL fitted with EM over respondent-level class membership.",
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
            "interactions": sorted(
                current_state.get("interactions", {}).values(),
                key=lambda item: item["dimensions"],
            ),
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
            {
                "name": name,
                "method": analysis["method"],
                "params": {
                    "classes": classes,
                    "iterations": iterations,
                    "seed": seed,
                    "covariates": covariate_names,
                    "missing_choice_policy": coverage["missing_choice_policy"],
                },
                "data_ref": meta["data_ref"],
                "design_ref": design_ref,
                "coverage": coverage,
                "seed": seed,
                "artifact_hash": artifact_hash,
                "path": str(rel_dir),
            },
        )
        meta["created_by_event"] = event["seq"]
        write_json(abs_dir / "meta.json", meta)
        progress(
            opts,
            "green estimate latent-class",
            "complete",
            "Latent-class model estimated.",
            event_seq=event["seq"],
            classes=analysis["n_classes"],
        )
        finish(
            "green estimate latent-class",
            store.root,
            {"model": meta, "diagnostics": diagnostics},
            artifacts={"model": str(abs_dir)},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green estimate latent-class", None, exc, opts.human)


@estimate_app.command("diagnose")
def estimate_diagnose(ctx: typer.Context, model: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        model_event = require_model_event(store, model)
        diagnostics = read_artifact_json(store, model_event["path"], "diagnostics.json")
        finish(
            "green estimate diagnose",
            store.root,
            {"model": model, "diagnostics": diagnostics},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green estimate diagnose", None, exc, opts.human)


@estimate_app.command("delete")
def estimate_delete(
    ctx: typer.Context, name: str, force: bool = typer.Option(False, "--force")
) -> None:
    opts = ctx_opts(ctx)
    try:
        require_force(force, "Deleting a model")
        store = store_from_ctx(ctx)
        previous = require_model_event(store, name)
        event = store.append_event(
            "green estimate delete",
            "artifact.deleted",
            {"kind": "model", "name": name, "previous": previous},
        )
        finish(
            "green estimate delete",
            store.root,
            {"event": event, "deleted": name},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green estimate delete", None, exc, opts.human)
