"""Green reports commands."""

from __future__ import annotations

from ..inference import add_wtp_uncertainty, load_model_payload

from ..cli_core import (
    AlreadyExists,
    InvalidInput,
    NotFound,
    Path,
    ValidationFailed,
    _special_report,
    calculate_wtp,
    ctx_opts,
    estimate_choice_counts,
    estimation_responses,
    fail,
    file_hash,
    finish,
    fit_mnl,
    infer_price_dimension,
    phase_state,
    read_artifact_json,
    read_table_payload,
    render_report_html,
    render_report_markdown,
    render_report_svg,
    report_app,
    report_inventory,
    report_payload,
    require_data_event,
    require_force,
    require_model_event,
    required_report_kinds,
    store_from_ctx,
    typer,
    utc_now,
    validate_name,
    write_json,
)


@report_app.command("partworths")
def report_partworths(
    ctx: typer.Context,
    model: str,
    attribute: str | None = typer.Option(None, "--attribute"),
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        model_event = require_model_event(store, model)
        coeffs = read_artifact_json(store, model_event["path"], "coefficients.parquet")[
            "coefficients"
        ]
        if attribute:
            coeffs = [row for row in coeffs if row["dimension"] == attribute]
        diagnostics = read_artifact_json(store, model_event["path"], "diagnostics.json")
        finish(
            "green report partworths",
            store.root,
            {
                "model": model,
                "coverage": diagnostics.get("coverage"),
                "identifiability": diagnostics.get("identifiability"),
                "terms_omitted": [],
                "partworths": coeffs,
                "uncertainty": diagnostics.get("uncertainty", {"kind": "unavailable"}),
            },
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green report partworths", None, exc, opts.human)


@report_app.command("maxdiff")
def report_maxdiff(ctx: typer.Context, model: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        if store.project()["study_type"] != "maxdiff":
            raise ValidationFailed(
                "MaxDiff reports require a MaxDiff project.",
                {"study_type": store.project()["study_type"]},
            )
        model_event = require_model_event(store, model)
        diagnostics = read_artifact_json(store, model_event["path"], "diagnostics.json")
        ranking = diagnostics.get("ranking") or sorted(
            read_artifact_json(store, model_event["path"], "coefficients.parquet")[
                "coefficients"
            ],
            key=lambda row: -row["estimate"],
        )
        finish(
            "green report maxdiff",
            store.root,
            {
                "model": model,
                "method": diagnostics.get("method"),
                "ranking": ranking,
                "uncertainty": diagnostics.get("uncertainty", {"kind": "unavailable"}),
                "contrasts": diagnostics.get("contrasts", []),
                "n_tasks": diagnostics.get("n_tasks"),
                "n_comparisons": diagnostics.get("n_comparisons"),
                "log_likelihood": diagnostics.get("log_likelihood"),
            },
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green report maxdiff", None, exc, opts.human)


@report_app.command("importance")
def report_importance(ctx: typer.Context, model: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        model_event = require_model_event(store, model)
        diagnostics = read_artifact_json(store, model_event["path"], "diagnostics.json")
        finish(
            "green report importance",
            store.root,
            {
                "model": model,
                "coverage": diagnostics.get("coverage"),
                "identifiability": diagnostics.get("identifiability"),
                "terms_omitted": [],
                "importance": diagnostics.get("importance", []),
                "uncertainty": diagnostics.get("uncertainty", {"kind": "unavailable"}),
            },
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green report importance", None, exc, opts.human)


@report_app.command("segments")
def report_segments(
    ctx: typer.Context,
    model: str,
    trait: str = typer.Option(..., "--trait"),
    attribute: str | None = typer.Option(None, "--attribute"),
    method: str = typer.Option(
        "mnl",
        "--method",
        help="Per-segment fit method: mnl (default) or choice-counts.",
    ),
) -> None:
    opts = ctx_opts(ctx)
    try:
        if method not in {"mnl", "choice-counts"}:
            raise InvalidInput(
                "Segment method must be mnl or choice-counts.", {"method": method}
            )
        store = store_from_ctx(ctx)
        model_event = require_model_event(store, model)
        data_ref = model_event.get("data_ref") or {}
        data_name = data_ref.get("name")
        if not data_name:
            raise ValidationFailed(
                "Model has no data reference.",
                {"model": model},
                "Estimate the model from imported data.",
            )
        data_event = require_data_event(store, data_name)
        design_ref = data_event.get("design_ref") or {}
        design_name = design_ref.get("name")
        if not design_name:
            raise ValidationFailed(
                "Data set has no design reference.",
                {"data": data_name},
                "Import conjoint data with `--design`.",
            )
        design_event = store.require_design(design_name)
        traits_path = store.root / data_event["path"] / "agent_traits.parquet"
        if not traits_path.exists():
            raise NotFound("agent traits", str(traits_path))

        design_payload = read_artifact_json(
            store, design_event["path"], "design.parquet"
        )
        responses_payload = read_artifact_json(
            store, data_event["path"], "responses.parquet"
        )
        policy = (model_event.get("params") or {}).get("missing_choice_policy")
        responses_payload, _ = estimation_responses(
            store, data_event, responses_payload, policy if policy != "fail" else None
        )
        traits_payload = read_table_payload(traits_path, row_key="traits")
        respondent_ids_by_value: dict[str, set[str]] = {}
        for row in traits_payload.get("traits", []):
            if row.get("trait_name") != trait:
                continue
            respondent_ids_by_value.setdefault(str(row.get("trait_value")), set()).add(
                str(row.get("respondent_id"))
            )
        if not respondent_ids_by_value:
            raise NotFound("trait", trait)

        interactions = (
            store.state().get("interactions", {}) if method == "mnl" else None
        )
        segments = []
        for trait_value, respondent_ids in sorted(respondent_ids_by_value.items()):
            filtered_responses = [
                row
                for row in responses_payload.get("responses", [])
                if str(row.get("respondent_id")) in respondent_ids
            ]
            if method == "mnl":
                analysis = fit_mnl(
                    design_payload,
                    {"responses": filtered_responses},
                    interactions=interactions,
                )
            else:
                analysis = estimate_choice_counts(
                    design_payload, {"responses": filtered_responses}
                )
            partworths = analysis["coefficients"]
            if attribute:
                partworths = [
                    row for row in partworths if row["dimension"] == attribute
                ]
            segments.append(
                {
                    "trait_name": trait,
                    "trait_value": trait_value,
                    "n_respondents": len(respondent_ids),
                    "n_response_rows": len(filtered_responses),
                    "method": method,
                    "importance": analysis["importance"],
                    "partworths": partworths,
                }
            )
        finish(
            "green report segments",
            store.root,
            {
                "model": model,
                "data": data_name,
                "trait": trait,
                "attribute": attribute,
                "method": method,
                "segments": segments,
            },
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green report segments", None, exc, opts.human)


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
        dimensions = model_event.get("definition", {}).get(
            "dimensions", store.state().get("dimensions", {})
        )
        resolved_price_dimension = infer_price_dimension(dimensions, price_dimension)
        model_payload = load_model_payload(store, model_event)
        coefficients = model_payload["coefficients"]
        payload = calculate_wtp(
            coefficients, dimensions, resolved_price_dimension, attribute
        )
        add_wtp_uncertainty(payload, model_payload.get("posterior"), resolved_price_dimension)
        diagnostics = read_artifact_json(store, model_event["path"], "diagnostics.json")
        finish(
            "green report wtp",
            store.root,
            {
                "model": model,
                "coverage": diagnostics.get("coverage"),
                "identifiability": diagnostics.get("identifiability"),
                "terms_omitted": [],
                **payload,
            },
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green report wtp", None, exc, opts.human)


@report_app.command("gabor-granger")
def report_gabor_granger(
    ctx: typer.Context, data: str, threshold: float = typer.Option(0.5, "--threshold")
) -> None:
    _special_report(ctx, data, "gabor-granger", threshold=threshold)


@report_app.command("van-westendorp")
def report_van_westendorp(ctx: typer.Context, data: str) -> None:
    _special_report(ctx, data, "van-westendorp")


@report_app.command("kano")
def report_kano(ctx: typer.Context, data: str) -> None:
    _special_report(ctx, data, "kano")


@report_app.command("turf")
def report_turf(
    ctx: typer.Context,
    data: str,
    max_items: int = typer.Option(3, "--max-items", min=1),
) -> None:
    _special_report(ctx, data, "turf", max_items=max_items)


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
        payload = report_payload(
            store, kind, input_name, attribute, threshold=threshold, max_items=max_items
        )
        rel_dir = Path(".green") / "reports" / name
        abs_dir = store.root / rel_dir
        abs_dir.mkdir(parents=True, exist_ok=True)
        write_json(abs_dir / "data.json", payload)
        (abs_dir / "report.md").write_text(
            render_report_markdown(payload), encoding="utf-8"
        )
        svg = render_report_svg(payload)
        (abs_dir / "plot.svg").write_text(svg, encoding="utf-8")
        (abs_dir / "report.html").write_text(
            render_report_html(payload, svg), encoding="utf-8"
        )
        artifact_hash = file_hash(abs_dir / "data.json")
        special = kind in {"gabor-granger", "van-westendorp", "kano", "turf"}
        input_hash = (
            payload["provenance"]["data_ref"]["hash"]
            if special
            else payload["provenance"]["model_ref"]["hash"]
        )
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
            {
                "name": name,
                "kind": kind,
                "params": {
                    "attribute": attribute,
                    "threshold": threshold if kind == "gabor-granger" else None,
                    "max_items": max_items if kind == "turf" else None,
                },
                "input_ref": input_name,
                "input_hash": meta["input_hash"],
                "data_ref": meta["data_ref"],
                "design_ref": meta["design_ref"],
                "artifact_hash": artifact_hash,
                "path": str(rel_dir),
            },
        )
        meta["created_by_event"] = event["seq"]
        write_json(abs_dir / "meta.json", meta)
        finish(
            "green report save",
            store.root,
            {"report": meta, "data": payload},
            artifacts={
                "report": str(abs_dir / "report.md"),
                "html": str(abs_dir / "report.html"),
                "plot": str(abs_dir / "plot.svg"),
                "data": str(abs_dir / "data.json"),
            },
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green report save", None, exc, opts.human)


@report_app.command("list")
def report_list(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        inventory = report_inventory(
            store, required=required_report_kinds(store.state())
        )
        finish(
            "green report list",
            store.root,
            inventory,
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green report list", None, exc, opts.human)


@report_app.command("delete")
def report_delete(
    ctx: typer.Context, name: str, force: bool = typer.Option(False, "--force")
) -> None:
    opts = ctx_opts(ctx)
    try:
        require_force(force, "Deleting a report")
        store = store_from_ctx(ctx)
        previous = store.state().get("reports", {}).get(name)
        if not previous:
            raise NotFound("report", name)
        event = store.append_event(
            "green report delete",
            "artifact.deleted",
            {"kind": "report", "name": name, "previous": previous},
        )
        finish(
            "green report delete",
            store.root,
            {"event": event, "deleted": name},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green report delete", None, exc, opts.human)
