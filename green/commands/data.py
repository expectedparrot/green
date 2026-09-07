"""Green data commands."""

from __future__ import annotations

from ..cli_core import (
    AlreadyExists,
    InvalidInput,
    NotFound,
    Path,
    ValidationFailed,
    _import_special_rows,
    csv,
    ctx_opts,
    data_app,
    fail,
    file_hash,
    finish,
    io,
    json,
    normalize_results,
    phase_state,
    quality_for_data,
    random,
    read_artifact_json,
    require_data_event,
    require_force,
    sha256_bytes,
    simulate_app,
    store_from_ctx,
    typer,
    utc_now,
    validate_name,
    write_json,
    write_response_data_artifact,
    write_table_payload,
)


@simulate_app.command("stub")
def simulate_stub(
    ctx: typer.Context,
    design: str = typer.Option(..., "--design"),
    name: str = typer.Option(..., "--name"),
    seed: int = typer.Option(..., "--seed"),
    respondents: int = typer.Option(3, "--respondents"),
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        validate_name(name, "data")
        if name in store.state()["data"]:
            raise AlreadyExists("data", name)
        design_event = store.require_design(design)
        design_payload = read_artifact_json(
            store, design_event["path"], "design.parquet"
        )
        rows_by_task: dict[tuple[int, int], list[dict]] = {}
        for row in design_payload.get("rows", []):
            rows_by_task.setdefault(
                (int(row["version"]), int(row["task_id"])), []
            ).append(row)
        rng = random.Random(seed)
        responses = []
        for respondent_index in range(1, respondents + 1):
            respondent_id = f"stub_{respondent_index:04d}"
            for (version, task_id), alternatives in sorted(rows_by_task.items()):
                if store.project()["study_type"] == "maxdiff":
                    best, worst = rng.sample(alternatives, 2)
                    for item in sorted(
                        alternatives, key=lambda value: int(value["item_position"])
                    ):
                        responses.append(
                            {
                                "respondent_id": respondent_id,
                                "version": version,
                                "task_id": task_id,
                                "item_id": item["item_id"],
                                "best": item["item_id"] == best["item_id"],
                                "worst": item["item_id"] == worst["item_id"],
                            }
                        )
                    continue
                chosen = rng.choice(alternatives)
                for alternative in sorted(
                    alternatives, key=lambda item: int(item["alternative_id"])
                ):
                    responses.append(
                        {
                            "respondent_id": respondent_id,
                            "version": version,
                            "task_id": task_id,
                            "alternative_id": int(alternative["alternative_id"]),
                            "choice": alternative["alternative_id"]
                            == chosen["alternative_id"],
                        }
                    )
        source_payload = {
            "design_hash": design_event["artifact_hash"],
            "responses": responses,
            "seed": seed,
            "stub": True,
        }
        source_hash = sha256_bytes(
            json.dumps(source_payload, sort_keys=True).encode("utf-8")
        )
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
        finish(
            "green simulate stub",
            store.root,
            {"data": written["meta"]},
            artifacts={"data": str(written["path"])},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green simulate stub", None, exc, opts.human)


@data_app.command("import")
def data_import(
    ctx: typer.Context,
    file: Path,
    design: str = typer.Option(..., "--design"),
    name: str = typer.Option(..., "--name"),
) -> None:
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
            raise InvalidInput(
                "Data import expects JSON for this milestone.", {"path": str(file)}
            ) from exc
        observed_hash = parsed.get("design_hash")
        if observed_hash and observed_hash != design_event["artifact_hash"]:
            raise ValidationFailed(
                "Imported data does not match the referenced design.",
                {"expected": design_event["artifact_hash"], "observed": observed_hash},
                "Import data with the design that generated it.",
            )
        responses = parsed.get("responses")
        if not isinstance(responses, list):
            raise InvalidInput(
                "Data import JSON must contain a responses list.", {"path": str(file)}
            )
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
            {"n_agent_traits": 0, "assignments": parsed.get("assignments")},
        )
        finish(
            "green data import",
            store.root,
            {"data": written["meta"]},
            artifacts={"data": str(written["path"])},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green data import", None, exc, opts.human)


@data_app.command("import-edsl")
def data_import_edsl(
    ctx: typer.Context,
    results_file: Path,
    design: str | None = typer.Option(None, "--design"),
    name: str = typer.Option(..., "--name"),
    job_name: str | None = typer.Option(None, "--job-name"),
    assignments: Path | None = typer.Option(
        None,
        "--assignments",
        help="Design-bound JSON ledger of expected respondent tasks.",
    ),
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        study_type = store.project()["study_type"]
        special = study_type in {"gabor-granger", "van-westendorp", "kano", "turf"}
        if not special and not design:
            raise InvalidInput(
                "Choice-based results require --design.", {"study_type": study_type}
            )
        design_event = store.require_design(design) if design else None
        if name in store.state()["data"]:
            raise AlreadyExists("data", name)
        if not results_file.is_absolute():
            candidate = store.root / results_file
            results_file = candidate if candidate.exists() else results_file
        if not results_file.exists():
            raise NotFound("results file", str(results_file))
        native_ep = results_file.suffix == ".ep" or results_file.is_dir()
        assignment_source = None
        if assignments is not None:
            if not native_ep or study_type != "generic-conjoint":
                raise InvalidInput(
                    "--assignments requires native conjoint Results.", {}
                )
            candidate = store.root / assignments
            assignments = candidate if candidate.exists() else assignments
            assignment_source = json.loads(assignments.read_text(encoding="utf-8"))
            if assignment_source.get("design_hash") != design_event["artifact_hash"]:
                raise ValidationFailed(
                    "Assignment ledger does not match the design.", {}
                )
            from ..quality import evaluate_choice_quality

            ledger = assignment_source.get("assignments")
            if not isinstance(ledger, dict) or not ledger:
                raise InvalidInput(
                    "Assignment ledger must contain a nonempty assignments map.", {}
                )
            # Validate IDs and task references before creating any data artifacts.
            evaluate_choice_quality(
                read_artifact_json(store, design_event["path"], "design.parquet"),
                [],
                ledger,
            )
        if native_ep:
            resolved_job = job_name or design or study_type
            generated = store.state()["generated"].get(resolved_job)
            if not generated:
                raise NotFound("fielding job", resolved_job)
            if design_event and (
                generated.get("params", {}).get("design") != design
                or generated.get("input_hash") != design_event["artifact_hash"]
            ):
                raise ValidationFailed(
                    "Fielding job does not match the referenced design.",
                    {"job": resolved_job, "design": design},
                )
            package_root = store.root / Path(
                generated.get("copied_to") or generated["path"]
            )
            mapping_path = package_root / "question-map.json"
            if not mapping_path.exists():
                raise NotFound("fielding question map", str(mapping_path))
            parsed = normalize_results(
                results_file, json.loads(mapping_path.read_text(encoding="utf-8"))
            )
            parsed["assignments"] = (
                generated.get("assignments")
                if resolved_job not in store.state().get("fieldings", {})
                else None
            )
            if assignment_source is not None:
                parsed["assignments"] = assignment_source["assignments"]
                expected = {
                    (rid, *task)
                    for rid, tasks in parsed["assignments"].items()
                    for task in tasks
                }
                # Only omit unanswered, explicitly unassigned questions. Keep unexpected
                # answers so quality checks flag them rather than silently losing data.
                parsed["responses"] = [
                    row
                    for row in parsed["responses"]
                    if (row["respondent_id"], row["version"], row["task_id"])
                    in expected
                    or row.get("answer_text") is not None
                    or row["respondent_id"] not in parsed["assignments"]
                ]
            parsed.update(
                {
                    "design_hash": design_event["artifact_hash"]
                    if design_event
                    else None,
                    "source_results": str(results_file),
                }
            )
            raw = json.dumps(parsed, indent=2) + "\n"
        else:
            raw = results_file.read_text(encoding="utf-8")
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise InvalidInput(
                    "EDSL results must be a Results `.ep` package or legacy normalized JSON.",
                    {"path": str(results_file)},
                ) from exc
        observed_hash = parsed.get("design_hash")
        if (
            observed_hash
            and design_event
            and observed_hash != design_event["artifact_hash"]
        ):
            raise ValidationFailed(
                "The EDSL results do not match the referenced design.",
                {"expected": design_event["artifact_hash"], "observed": observed_hash},
                "Import with the design used to build the fielding Jobs package.",
            )
        rel_dir = Path(".green") / "data" / name
        abs_dir = store.root / rel_dir
        abs_dir.mkdir(parents=True, exist_ok=True)
        (abs_dir / "normalized-source.json").write_text(
            raw.rstrip() + "\n", encoding="utf-8"
        )
        responses = parsed.get("responses", [])
        respondent_ids = sorted(
            {
                str(row.get("respondent_id"))
                for row in responses
                if isinstance(row, dict) and row.get("respondent_id")
            }
        )
        write_table_payload(
            abs_dir / "responses.parquet",
            responses,
            artifact_kind="data",
            project=store.project(),
            schema="edsl-responses-v1",
            row_key="responses",
        )
        agent_traits = []
        for agent in parsed.get("agents", []):
            respondent_id = str(agent.get("id"))
            trait_rows = dict(agent.get("traits") or {})
            persona_text = agent.get("persona")
            if persona_text and "persona" not in trait_rows:
                trait_rows["persona"] = persona_text
            for trait_name, trait_value in trait_rows.items():
                agent_traits.append(
                    {
                        "respondent_id": respondent_id,
                        "trait_name": trait_name,
                        "trait_value": str(trait_value),
                        "trait_type": type(trait_value).__name__,
                    }
                )
        if agent_traits:
            write_table_payload(
                abs_dir / "agent_traits.parquet",
                agent_traits,
                artifact_kind="agent-traits",
                project=store.project(),
                schema="agent-traits-v1",
                row_key="traits",
            )
        source_hash = file_hash(results_file)
        artifact_hash = file_hash(abs_dir / "responses.parquet")
        meta = {
            "name": name,
            "kind": "data",
            "source": str(results_file),
            "source_hash": source_hash,
            "design_ref": {
                "name": design,
                "hash": design_event["artifact_hash"] if design_event else None,
            },
            "n_respondents": len(respondent_ids),
            "n_response_rows": len(responses),
            "n_agent_traits": len(agent_traits),
            "imported_at": utc_now(),
            "schema": "edsl-responses-v1",
            "source_format": "results.ep" if native_ep else "legacy-json",
            "fielding_job": job_name or design if native_ep else job_name,
            "artifact_hash": artifact_hash,
        }
        meta["assignments"] = parsed.get("assignments")
        if assignment_source is not None:
            write_json(abs_dir / "assignments-source.json", assignment_source)
            meta["assignment_source"] = str(assignments)
            meta["assignment_source_hash"] = file_hash(assignments)
        write_json(abs_dir / "meta.json", meta)
        event = store.append_event(
            "green data import-edsl",
            "data.imported",
            {
                "name": name,
                "source": str(results_file),
                "n_respondents": len(respondent_ids),
                "design_ref": meta["design_ref"],
                "source_hash": source_hash,
                "artifact_hash": artifact_hash,
                "path": str(rel_dir),
                "assignments": meta["assignments"],
                **(
                    {
                        "assignment_source": meta["assignment_source"],
                        "assignment_source_hash": meta["assignment_source_hash"],
                    }
                    if assignment_source is not None
                    else {}
                ),
            },
        )
        meta["created_by_event"] = event["seq"]
        write_json(abs_dir / "meta.json", meta)
        artifacts = {"data": str(abs_dir)}
        if agent_traits:
            artifacts["agent_traits"] = str(abs_dir / "agent_traits.parquet")
        finish(
            "green data import-edsl",
            store.root,
            {"data": meta},
            artifacts=artifacts,
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green data import-edsl", None, exc, opts.human)


@data_app.command("import-gg")
def data_import_gg(
    ctx: typer.Context, file: Path, name: str = typer.Option(..., "--name")
) -> None:
    _import_special_rows(
        ctx,
        file,
        name,
        "gabor-granger",
        {"respondent_id", "price", "purchase"},
        "green data import-gg",
    )


@data_app.command("import-vw")
def data_import_vw(
    ctx: typer.Context, file: Path, name: str = typer.Option(..., "--name")
) -> None:
    _import_special_rows(
        ctx,
        file,
        name,
        "van-westendorp",
        {"respondent_id", "too_cheap", "bargain", "expensive", "too_expensive"},
        "green data import-vw",
    )


@data_app.command("import-kano")
def data_import_kano(
    ctx: typer.Context, file: Path, name: str = typer.Option(..., "--name")
) -> None:
    _import_special_rows(
        ctx,
        file,
        name,
        "kano",
        {"respondent_id", "feature_id", "functional", "dysfunctional"},
        "green data import-kano",
    )


@data_app.command("import-turf")
def data_import_turf(
    ctx: typer.Context, file: Path, name: str = typer.Option(..., "--name")
) -> None:
    _import_special_rows(
        ctx,
        file,
        name,
        "turf",
        {"respondent_id", "item_id", "selected"},
        "green data import-turf",
    )


@data_app.command("quality")
def data_quality(ctx: typer.Context, name: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        data_event = require_data_event(store, name)
        summary = quality_for_data(store, data_event)
        quality_path = store.root / data_event["path"] / "quality.json"
        write_json(
            quality_path,
            {
                **summary,
                "data_hash": data_event["artifact_hash"],
                "checked_at": utc_now(),
            },
        )
        finish(
            "green data quality",
            store.root,
            summary,
            artifacts={"quality": str(quality_path)},
            warnings=summary["warnings"],
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green data quality", None, exc, opts.human)


@data_app.command("export")
def data_export(
    ctx: typer.Context, name: str, format_: str = typer.Option("csv", "--format")
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        data_event = require_data_event(store, name)
        payload = read_artifact_json(store, data_event["path"], "responses.parquet")
        responses = payload.get("responses", [])
        if format_ == "csv":
            fieldnames = sorted(
                {key for row in responses if isinstance(row, dict) for key in row}
            )
            buffer = io.StringIO()
            writer = csv.DictWriter(buffer, fieldnames=fieldnames)
            writer.writeheader()
            for row in responses:
                writer.writerow(row)
            data = {
                "name": name,
                "format": "csv",
                "content": buffer.getvalue(),
                "n_response_rows": len(responses),
            }
        elif format_ == "parquet":
            data = {
                "name": name,
                "format": "parquet",
                "milestone": True,
                "payload": payload,
                "n_response_rows": len(responses),
            }
        else:
            raise InvalidInput(
                "Unsupported export format.", {"format": format_}, "Use csv or parquet."
            )
        finish(
            "green data export",
            store.root,
            data,
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green data export", None, exc, opts.human)


@data_app.command("delete")
def data_delete(
    ctx: typer.Context, name: str, force: bool = typer.Option(False, "--force")
) -> None:
    opts = ctx_opts(ctx)
    try:
        require_force(force, "Deleting a data set")
        store = store_from_ctx(ctx)
        previous = require_data_event(store, name)
        event = store.append_event(
            "green data delete",
            "artifact.deleted",
            {"kind": "data", "name": name, "previous": previous},
        )
        finish(
            "green data delete",
            store.root,
            {"event": event, "deleted": name},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green data delete", None, exc, opts.human)
