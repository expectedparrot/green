"""Green definition commands."""

from __future__ import annotations

from ..cli_core import (
    AlreadyExists,
    InvalidInput,
    NotFound,
    ValidationFailed,
    constraint_app,
    ctx_opts,
    dimension_app,
    fail,
    feature_app,
    finish,
    interaction_app,
    item_app,
    level_app,
    option_app,
    parse_csv_values,
    parse_key_values,
    parse_numeric_range,
    phase_state,
    price_point_app,
    product_app,
    prohibit_app,
    reference_levels_app,
    require_maxdiff,
    store_from_ctx,
    typer,
    validate_name,
)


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
    label: str | None = typer.Option(
        None, "--label", help="Human-readable display label used in fielding prompts."
    ),
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        validate_name(name, "dimension")
        state = store.state()
        if name in state["dimensions"]:
            raise AlreadyExists("dimension", name)
        if dim_type not in {"categorical", "continuous"}:
            raise InvalidInput(
                "Dimension type must be categorical or continuous.", {"type": dim_type}
            )
        if dim_type == "continuous" and not range_:
            raise InvalidInput(
                "Continuous dimensions require --range A:B.", {"dimension": name}
            )
        if role == "price" and (
            dim_type != "continuous"
            or any(dim.get("role") == "price" for dim in state["dimensions"].values())
        ):
            raise InvalidInput(
                "Price must be continuous and only one dimension may have the price role.",
                {"dimension": name},
            )
        if utility and utility not in {"linear", "partworth"}:
            raise InvalidInput(
                "Utility must be linear or partworth.", {"utility": utility}
            )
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
                raise InvalidInput(
                    "--grid-count must be at least 2.", {"grid_count": grid_count}
                )
            payload["grid_count"] = grid_count
        if label:
            payload["label"] = label
        event = store.append_event(
            f"green dimension add {name}", "dimension.added", payload
        )
        finish(
            "green dimension add",
            store.root,
            {"event": event, "dimension": payload},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green dimension add", None, exc, opts.human)


@dimension_app.command("list")
def dimension_list(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        finish(
            "green dimension list",
            store.root,
            {"dimensions": store.state()["dimensions"]},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green dimension list", None, exc, opts.human)


@dimension_app.command("set-role")
def dimension_set_role(
    ctx: typer.Context,
    name: str,
    role: str = typer.Option(..., "--role"),
    unit: str | None = typer.Option(None, "--unit"),
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        dimension = store.require_dimension(name)
        if role not in {"price", "attribute"}:
            raise InvalidInput("Role must be price or attribute.", {"role": role})
        if role == "price" and (
            dimension["type"] != "continuous"
            or any(
                key != name and dim.get("role") == "price"
                for key, dim in store.state()["dimensions"].items()
            )
        ):
            raise InvalidInput(
                "Price must be continuous and only one dimension may have the price role.",
                {"dimension": name},
            )
        event = store.append_event(
            "green dimension set-role",
            "dimension.role.set",
            {"name": name, "role": role, "unit": unit or dimension.get("unit")},
        )
        finish(
            "green dimension set-role",
            store.root,
            {"event": event},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green dimension set-role", None, exc, opts.human)


@dimension_app.command("label")
def dimension_label(
    ctx: typer.Context,
    name: str,
    label: str = typer.Argument(
        ..., help="Human-readable label used in fielding prompts."
    ),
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
    ordered: bool = typer.Option(
        True, "--ordered/--unordered", help="Whether levels have a meaningful order."
    ),
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        dimension = store.require_dimension(name)
        if dimension.get("type") != "categorical":
            raise InvalidInput(
                "Only categorical dimensions have an order setting.",
                {"dimension": name, "type": dimension.get("type")},
            )
        previous = bool(dimension.get("ordered"))
        if previous == ordered:
            finish(
                "green dimension set-ordered",
                store.root,
                {"dimension": name, "ordered": ordered},
                warnings=[
                    {
                        "code": "NO_OP",
                        "message": f"Dimension '{name}' is already ordered={ordered}.",
                    }
                ],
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
        event = store.append_event(
            "green dimension remove",
            "dimension.removed",
            {"name": name, "previous": previous},
        )
        finish(
            "green dimension remove",
            store.root,
            {"event": event, "removed": name},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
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
                raise InvalidInput(
                    "`level add` is valid for continuous dimensions only when --utility partworth.",
                    {"dimension": dim},
                )
            event_type = "level.added"
        events = []
        warnings = []
        existing = set(dimension.get("levels", []))
        for level in levels:
            if level in existing:
                warnings.append(
                    {"code": "NO_OP", "message": f"Level already exists: {level}"}
                )
                continue
            events.append(
                store.append_event(
                    f"green level add {dim} {level}",
                    event_type,
                    {"dimension": dim, "level": level},
                )
            )
            existing.add(level)
        finish(
            "green level add",
            store.root,
            {"events": events},
            warnings=warnings,
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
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
        event = store.append_event(
            "green level remove", "level.removed", {"dimension": dim, "level": level}
        )
        finish(
            "green level remove",
            store.root,
            {"event": event, "dimension": dim, "removed": level},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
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
        event = store.append_event(
            "green level rename",
            "level.renamed",
            {"dimension": dim, "from": from_level, "to": to_level},
        )
        finish(
            "green level rename",
            store.root,
            {"event": event, "dimension": dim, "from": from_level, "to": to_level},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green level rename", None, exc, opts.human)


@level_app.command("list")
def level_list(ctx: typer.Context, dim: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        dimension = store.require_dimension(dim)
        finish(
            "green level list",
            store.root,
            {"dimension": dim, "levels": dimension.get("levels", [])},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green level list", None, exc, opts.human)


@option_app.command("none")
def option_none(
    ctx: typer.Context,
    enable: bool = typer.Option(False, "--enable"),
    disable: bool = typer.Option(False, "--disable"),
) -> None:
    opts = ctx_opts(ctx)
    try:
        if enable == disable:
            raise InvalidInput(
                "Specify exactly one of --enable or --disable.",
                {"enable": enable, "disable": disable},
            )
        store = store_from_ctx(ctx)
        state = store.state()
        enabled = enable and not disable
        previous = bool(state.get("option_none"))
        if previous == enabled:
            finish(
                "green option none",
                store.root,
                {"enabled": enabled},
                warnings=[
                    {
                        "code": "NO_OP",
                        "message": "Option-none setting is already in the requested state.",
                    }
                ],
                next_steps=phase_state(store)["recommended_next_steps"],
                human=opts.human,
            )
            return
        event = store.append_event(
            "green option none",
            "option.none.set",
            {"enabled": enabled, "previous": previous},
        )
        finish(
            "green option none",
            store.root,
            {"event": event, "enabled": enabled},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green option none", None, exc, opts.human)


@prohibit_app.command("add")
def prohibit_add(
    ctx: typer.Context, when: list[str] = typer.Option(..., "--when")
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        parsed = parse_key_values(when, "Use --when key=value for each condition.")
        state = store.state()
        for key in parsed:
            if key not in state["dimensions"]:
                raise NotFound("dimension", key)
        next_id = f"p{len(state.get('prohibitions', {})) + 1:03d}"
        event = store.append_event(
            "green prohibit add", "prohibition.added", {"id": next_id, "when": parsed}
        )
        finish(
            "green prohibit add",
            store.root,
            {"event": event, "prohibition": {"id": next_id, "when": parsed}},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green prohibit add", None, exc, opts.human)


@prohibit_app.command("list")
def prohibit_list(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        prohibitions = sorted(
            store.state().get("prohibitions", {}).values(), key=lambda item: item["id"]
        )
        finish(
            "green prohibit list",
            store.root,
            {"prohibitions": prohibitions},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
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
        event = store.append_event(
            "green prohibit remove",
            "prohibition.removed",
            {"id": prohibition_id, "previous": previous},
        )
        finish(
            "green prohibit remove",
            store.root,
            {"event": event, "removed": prohibition_id},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green prohibit remove", None, exc, opts.human)


@constraint_app.command("add")
def constraint_add(
    ctx: typer.Context, dim: str, monotone: str = typer.Option(..., "--monotone")
) -> None:
    opts = ctx_opts(ctx)
    try:
        if monotone not in {"increasing", "decreasing"}:
            raise InvalidInput(
                "--monotone must be increasing or decreasing.", {"monotone": monotone}
            )
        store = store_from_ctx(ctx)
        dimension = store.require_dimension(dim)
        if dimension.get("type") != "continuous" and not dimension.get("ordered"):
            raise InvalidInput(
                "Monotone constraints require a continuous or ordered categorical dimension.",
                {"dimension": dim},
            )
        previous = store.state().get("constraints", {}).get(dim)
        event = store.append_event(
            "green constraint add",
            "constraint.added",
            {"dimension": dim, "kind": monotone, "previous": previous},
        )
        finish(
            "green constraint add",
            store.root,
            {"event": event, "constraint": {"dimension": dim, "kind": monotone}},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green constraint add", None, exc, opts.human)


@constraint_app.command("list")
def constraint_list(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        constraints = sorted(
            store.state().get("constraints", {}).values(),
            key=lambda item: item["dimension"],
        )
        finish(
            "green constraint list",
            store.root,
            {"constraints": constraints},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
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
        event = store.append_event(
            "green constraint remove",
            "constraint.removed",
            {"dimension": dim, "previous": previous},
        )
        finish(
            "green constraint remove",
            store.root,
            {"event": event, "removed": dim},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green constraint remove", None, exc, opts.human)


@interaction_app.command("add")
def interaction_add(ctx: typer.Context, dim_a: str, dim_b: str) -> None:
    opts = ctx_opts(ctx)
    try:
        if dim_a == dim_b:
            raise InvalidInput(
                "Interaction dimensions must differ.", {"dimensions": [dim_a, dim_b]}
            )
        store = store_from_ctx(ctx)
        store.require_dimension(dim_a)
        store.require_dimension(dim_b)
        dims = sorted([dim_a, dim_b])
        key = ":".join(dims)
        if key in store.state().get("interactions", {}):
            raise AlreadyExists("interaction", key)
        event = store.append_event(
            "green interaction add", "interaction.added", {"dimensions": dims}
        )
        finish(
            "green interaction add",
            store.root,
            {"event": event, "interaction": {"dimensions": dims}},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green interaction add", None, exc, opts.human)


@interaction_app.command("list")
def interaction_list(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        interactions = sorted(
            store.state().get("interactions", {}).values(),
            key=lambda item: item["dimensions"],
        )
        finish(
            "green interaction list",
            store.root,
            {"interactions": interactions},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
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
        event = store.append_event(
            "green interaction remove",
            "interaction.removed",
            {"dimensions": dims, "previous": previous},
        )
        finish(
            "green interaction remove",
            store.root,
            {"event": event, "removed": previous},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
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
        event = store.append_event(
            "green reference-levels set",
            "reference-levels.set",
            {"dimension": dim, "values": values, "previous": previous},
        )
        finish(
            "green reference-levels set",
            store.root,
            {"event": event, "dimension": dim, "values": values},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green reference-levels set", None, exc, opts.human)


@product_app.command("describe")
def product_describe(
    ctx: typer.Context,
    name: str,
    description: str = typer.Option(..., "--description"),
    unit: str | None = typer.Option(None, "--unit"),
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        study_type = store.project()["study_type"]
        if study_type not in {"gabor-granger", "van-westendorp", "kano"}:
            raise ValidationFailed(
                "Product commands require a pricing or Kano study.",
                {"study_type": study_type},
            )
        validate_name(name, "product")
        event = store.append_event(
            "green product describe",
            "product.described",
            {"name": name, "description": description, "unit": unit or "USD"},
        )
        finish(
            "green product describe",
            store.root,
            {"product": event["payload"], "event": event},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green product describe", None, exc, opts.human)


@product_app.command("show")
def product_show(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        product = store.state().get("product")
        if not product:
            raise NotFound("product", "current")
        finish(
            "green product show",
            store.root,
            {"product": product, "study_context": store.project().get("description")},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green product show", None, exc, opts.human)


@price_point_app.command("add")
def price_point_add(
    ctx: typer.Context, prices: list[float] = typer.Argument(...)
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        if store.project()["study_type"] != "gabor-granger":
            raise ValidationFailed("Price points require a Gabor-Granger study.", {})
        if any(price <= 0 for price in prices):
            raise InvalidInput("Price points must be positive.", {"prices": prices})
        for price in prices:
            store.append_event(
                "green price-point add", "price-point.added", {"price": float(price)}
            )
        finish(
            "green price-point add",
            store.root,
            {"price_points": store.state()["price_points"]},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green price-point add", None, exc, opts.human)


@price_point_app.command("list")
def price_point_list(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        finish(
            "green price-point list",
            store.root,
            {"price_points": store.state()["price_points"]},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green price-point list", None, exc, opts.human)


@feature_app.command("add")
def feature_add(
    ctx: typer.Context,
    feature_id: str,
    label: str = typer.Option(..., "--label"),
    description: str | None = typer.Option(None, "--description"),
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        if store.project()["study_type"] != "kano":
            raise ValidationFailed("Feature commands require a Kano study.", {})
        validate_name(feature_id, "feature")
        if feature_id in store.state()["features"]:
            raise AlreadyExists("feature", feature_id)
        event = store.append_event(
            "green feature add",
            "feature.added",
            {"id": feature_id, "label": label, "description": description},
        )
        finish(
            "green feature add",
            store.root,
            {"feature": event["payload"]},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green feature add", None, exc, opts.human)


@feature_app.command("list")
def feature_list(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        finish(
            "green feature list",
            store.root,
            {"features": list(store.state()["features"].values())},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green feature list", None, exc, opts.human)


@item_app.command("add")
def item_add(
    ctx: typer.Context,
    list_name: str,
    items: list[str] = typer.Argument(...),
    label: list[str] = typer.Option(
        None, "--label", help="Optional item_id=Display label."
    ),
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
        events = [
            store.append_event(
                "green item add",
                "item.added",
                {"list": list_name, "item": item, "label": labels.get(item) or item},
            )
            for item in items
        ]
        finish(
            "green item add",
            store.root,
            {
                "list": list_name,
                "items": list(store.state()["item_lists"][list_name].values()),
                "events": events,
            },
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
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
        event = store.append_event(
            "green item remove",
            "item.removed",
            {"list": list_name, "item": item, "previous": existing[item]},
        )
        finish(
            "green item remove",
            store.root,
            {"event": event},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green item remove", None, exc, opts.human)


@item_app.command("list")
def item_list(ctx: typer.Context, list_name: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        require_maxdiff(store)
        items = list(store.state().get("item_lists", {}).get(list_name, {}).values())
        finish(
            "green item list",
            store.root,
            {"list": list_name, "items": items, "count": len(items)},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green item list", None, exc, opts.human)
