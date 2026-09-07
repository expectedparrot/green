"""Green markets commands."""

from __future__ import annotations

from ..inference import load_model_payload

from ..cli_core import (
    AlreadyExists,
    InvalidInput,
    NotFound,
    Path,
    ValidationFailed,
    candidate_values_for_attribute,
    ctx_opts,
    fail,
    finish,
    infer_price_dimension,
    itertools,
    json,
    market_app,
    parse_key_values,
    parse_vary_ref,
    phase_state,
    product_row_from_simulation,
    read_artifact_json,
    require_force,
    require_market_state,
    require_model_event,
    sensitivity_values,
    simulate_market,
    store_from_ctx,
    typer,
    validate_name,
    write_json,
)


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
        event = store.append_event(
            "green market create", "market.created", {"name": name}
        )
        finish(
            "green market create",
            store.root,
            {"market": definition, "event": event},
            artifacts={"market": str(abs_dir / "definition.json")},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green market create", None, exc, opts.human)


@market_app.command("list")
def market_list(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        finish(
            "green market list",
            store.root,
            {
                "markets": sorted(
                    store.state()["markets"].values(), key=lambda item: item["name"]
                )
            },
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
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
        event = store.append_event(
            "green market clone",
            "market.cloned",
            {"from": from_name, "to": to_name, "products": source.get("products", {})},
        )
        cloned = require_market_state(store, to_name)
        rel_dir = Path(".green") / "markets" / to_name
        write_json(store.root / rel_dir / "definition.json", cloned)
        finish(
            "green market clone",
            store.root,
            {"event": event, "market": cloned},
            artifacts={"market": str(store.root / rel_dir / "definition.json")},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green market clone", None, exc, opts.human)


@market_app.command("delete")
def market_delete(
    ctx: typer.Context, name: str, force: bool = typer.Option(False, "--force")
) -> None:
    opts = ctx_opts(ctx)
    try:
        require_force(force, "Deleting a market")
        store = store_from_ctx(ctx)
        previous = require_market_state(store, name)
        event = store.append_event(
            "green market delete",
            "market.deleted",
            {"name": name, "previous": previous},
        )
        finish(
            "green market delete",
            store.root,
            {"event": event, "deleted": name},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green market delete", None, exc, opts.human)


@market_app.command("add-product")
def market_add_product(
    ctx: typer.Context, market: str, product: str, values: list[str]
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        market_state = require_market_state(store, market)
        validate_name(product, "product")
        if product in market_state["products"]:
            raise AlreadyExists("product", product)
        parsed = parse_key_values(values, "Use e.g. brand=Dell ram=32GB.")
        store.append_event(
            "green market add-product",
            "market.product.added",
            {"market": market, "product": product, "values": parsed},
        )
        updated = require_market_state(store, market)
        rel_dir = Path(".green") / "markets" / market
        write_json(store.root / rel_dir / "definition.json", updated)
        finish(
            "green market add-product",
            store.root,
            {"market": updated},
            artifacts={"market": str(store.root / rel_dir / "definition.json")},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green market add-product", None, exc, opts.human)


@market_app.command("update-product")
def market_update_product(
    ctx: typer.Context, market: str, product: str, values: list[str]
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        market_state = require_market_state(store, market)
        if product not in market_state["products"]:
            raise NotFound("product", product)
        parsed = parse_key_values(values, "Use e.g. brand=Dell ram=32GB.")
        previous = dict(market_state["products"][product])
        store.append_event(
            "green market update-product",
            "market.product.updated",
            {
                "market": market,
                "product": product,
                "values": parsed,
                "previous": previous,
            },
        )
        updated = require_market_state(store, market)
        rel_dir = Path(".green") / "markets" / market
        write_json(store.root / rel_dir / "definition.json", updated)
        finish(
            "green market update-product",
            store.root,
            {"market": updated},
            artifacts={"market": str(store.root / rel_dir / "definition.json")},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green market update-product", None, exc, opts.human)


@market_app.command("remove-product")
def market_remove_product(
    ctx: typer.Context,
    market: str,
    product: str,
    force: bool = typer.Option(False, "--force"),
) -> None:
    opts = ctx_opts(ctx)
    try:
        require_force(force, "Removing a market product")
        store = store_from_ctx(ctx)
        market_state = require_market_state(store, market)
        if product not in market_state["products"]:
            raise NotFound("product", product)
        previous = market_state["products"][product]
        store.append_event(
            "green market remove-product",
            "market.product.removed",
            {"market": market, "product": product, "previous": previous},
        )
        updated = require_market_state(store, market)
        rel_dir = Path(".green") / "markets" / market
        write_json(store.root / rel_dir / "definition.json", updated)
        finish(
            "green market remove-product",
            store.root,
            {"market": updated},
            artifacts={"market": str(store.root / rel_dir / "definition.json")},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green market remove-product", None, exc, opts.human)


@market_app.command("show")
def market_show(ctx: typer.Context, name: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        finish(
            "green market show",
            store.root,
            {"market": require_market_state(store, name)},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green market show", None, exc, opts.human)


@market_app.command("simulate")
def market_simulate(
    ctx: typer.Context,
    model: str,
    market: str = typer.Option(..., "--market"),
    rule: str = typer.Option("share", "--rule"),
    draws: int | None = typer.Option(None, "--draws"),
    seed: int | None = typer.Option(None, "--seed"),
    attribute_scale: float = typer.Option(1.0, "--attribute-scale"),
    product_scale: float = typer.Option(0.0, "--product-scale"),
    uncertainty_draws: int = typer.Option(200, "--uncertainty-draws"),
) -> None:
    opts = ctx_opts(ctx)
    try:
        if rule not in {"share", "first-choice", "rfc"}:
            raise InvalidInput(
                "Unsupported market simulation rule.",
                {"rule": rule},
                "Use share, first-choice, or rfc.",
            )
        if draws is not None and draws < 1:
            raise InvalidInput("Draws must be positive.", {"draws": draws})
        store = store_from_ctx(ctx)
        model_event = require_model_event(store, model)
        market_state = require_market_state(store, market)
        coeffs = load_model_payload(store, model_event)
        dimensions = model_event.get("definition", {}).get("dimensions", store.state().get("dimensions", {}))
        result = simulate_market(
            coeffs, market_state, rule, draws=draws, seed=seed, dimensions=dimensions,
            attribute_scale=attribute_scale, product_scale=product_scale, uncertainty_draws=uncertainty_draws,
        )
        finish(
            "green market simulate",
            store.root,
            {"model": model, "simulation": result},
            warnings=[{"code": "INFERENCE_WARNING", "message": message} for message in result.get("warnings", [])],
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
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
    draws: int = typer.Option(1000, "--draws"),
    seed: int = typer.Option(0, "--seed"),
    attribute_scale: float = typer.Option(1.0, "--attribute-scale"),
    product_scale: float = typer.Option(0.0, "--product-scale"),
    uncertainty_draws: int = typer.Option(200, "--uncertainty-draws"),
) -> None:
    opts = ctx_opts(ctx)
    try:
        if rule not in {"share", "first-choice", "rfc"}:
            raise InvalidInput(
                "Unsupported market simulation rule.",
                {"rule": rule},
                "Use share, first-choice, or rfc.",
            )
        store = store_from_ctx(ctx)
        product, attribute = parse_vary_ref(vary)
        model_event = require_model_event(store, model)
        market_state = require_market_state(store, market)
        if product not in market_state["products"]:
            raise NotFound("product", product)
        dimensions = model_event.get("definition", {}).get("dimensions", store.state().get("dimensions", {}))
        values_to_try = sensitivity_values(
            dimensions, attribute, range_, values
        )
        if not values_to_try:
            raise ValidationFailed(
                "No sensitivity values available.",
                {"attribute": attribute},
                "Pass --values or --range.",
            )
        coeffs = load_model_payload(store, model_event)
        dimensions = model_event.get("definition", {}).get("dimensions", store.state().get("dimensions", {}))
        rows = []
        baseline = simulate_market(
            coeffs,
            market_state,
            rule, draws=draws, seed=seed, attribute_scale=attribute_scale, product_scale=product_scale,
            dimensions=dimensions, uncertainty_draws=uncertainty_draws,
        )
        baseline_product = next(
            (row for row in baseline.get("products", []) if row["product"] == product),
            None,
        )
        baseline_share = baseline_product.get("share") if baseline_product else None
        for candidate in values_to_try:
            varied_market = json.loads(json.dumps(market_state))
            varied_market["products"][product][attribute] = candidate
            simulation = simulate_market(
                coeffs,
                varied_market,
                rule, draws=draws, seed=seed, attribute_scale=attribute_scale, product_scale=product_scale,
                dimensions=dimensions, uncertainty_draws=uncertainty_draws,
            )
            product_row = next(
                (
                    row
                    for row in simulation.get("products", [])
                    if row["product"] == product
                ),
                None,
            )
            rows.append(
                {
                    "product": product,
                    "attribute": attribute,
                    "value": candidate,
                    "utility": product_row.get("utility") if product_row else None,
                    "share": product_row.get("share") if product_row else None,
                    "share_delta": (product_row.get("share") - baseline_share)
                    if product_row and baseline_share is not None
                    else None,
                    "simulation": simulation,
                }
            )
        result = {
            "market": market,
            "rule": rule,
            "vary": {"product": product, "attribute": attribute},
            "baseline_share": baseline_share,
            "values": rows,
        }
        finish(
            "green market sensitivity",
            store.root,
            {"model": model, "sensitivity": result},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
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
            raise InvalidInput(
                "Unsupported optimization method.", {"method": method}, "Use grid."
            )
        if maximize not in {"share", "revenue"}:
            raise InvalidInput(
                "Unsupported objective.",
                {"maximize": maximize},
                "Use share or revenue.",
            )
        if top < 1:
            raise InvalidInput("Top must be positive.", {"top": top})
        store = store_from_ctx(ctx)
        state = store.state()
        dimensions = state.get("dimensions", {})
        model_event = require_model_event(store, model)
        dimensions = model_event.get("definition", {}).get("dimensions", dimensions)
        market_state = require_market_state(store, market)
        if product not in market_state["products"]:
            raise NotFound("product", product)
        if attributes:
            optimize_attributes = [
                item.strip() for item in attributes.split(",") if item.strip()
            ]
        else:
            optimize_attributes = sorted(dimensions)
        if not optimize_attributes:
            raise ValidationFailed(
                "No attributes available to optimize.",
                {},
                "Add dimensions or pass --attributes.",
            )
        unknown = [
            attribute
            for attribute in optimize_attributes
            if attribute not in dimensions
        ]
        if unknown:
            raise NotFound("dimension", ",".join(unknown))

        grids = []
        for attribute in optimize_attributes:
            values = candidate_values_for_attribute(dimensions, attribute)
            if not values:
                raise ValidationFailed(
                    "No candidate values available for attribute.",
                    {"attribute": attribute},
                )
            grids.append((attribute, values))

        price_dimension = (
            infer_price_dimension(dimensions, None) if maximize == "revenue" else None
        )
        coeffs = load_model_payload(store, model_event)
        baseline = simulate_market(coeffs, market_state, "share", dimensions=dimensions)
        baseline_row = product_row_from_simulation(baseline, product)
        candidates = []
        for combination in itertools.product(*[values for _, values in grids]):
            varied_market = json.loads(json.dumps(market_state))
            config = dict(varied_market["products"][product])
            for (attribute, _values), value in zip(grids, combination):
                config[attribute] = value
            varied_market["products"][product] = config
            simulation = simulate_market(
                coeffs, varied_market, "share", dimensions=dimensions
            )
            row = product_row_from_simulation(simulation, product)
            if not row:
                continue
            share = float(row.get("share", 0.0))
            if maximize == "revenue":
                try:
                    price = float(config[price_dimension])
                except (KeyError, TypeError, ValueError) as exc:
                    raise ValidationFailed(
                        "Revenue optimization requires a numeric price value.",
                        {"price_dimension": price_dimension, "configuration": config},
                    ) from exc
                objective_value = share * price
            else:
                objective_value = share
            candidates.append(
                {
                    "configuration": config,
                    "objective": maximize,
                    "objective_value": objective_value,
                    "share": share,
                    "utility": row.get("utility"),
                    **(
                        {"revenue": objective_value, "price_dimension": price_dimension}
                        if maximize == "revenue"
                        else {}
                    ),
                    "simulation": simulation,
                }
            )
        if not candidates:
            raise ValidationFailed(
                "No candidate configurations were evaluated.", {"product": product}
            )
        ranked = sorted(
            candidates, key=lambda row: row["objective_value"], reverse=True
        )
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
        finish(
            "green market optimize",
            store.root,
            {"model": model, "optimization": result},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green market optimize", None, exc, opts.human)
