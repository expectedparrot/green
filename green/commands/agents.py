"""Green agents commands."""

from __future__ import annotations

from ..cli_core import (
    AlreadyExists,
    InvalidInput,
    NotFound,
    Path,
    _next_agent_id,
    agent_app,
    agent_list_app,
    agent_list_definition,
    ctx_opts,
    fail,
    finish,
    json,
    phase_state,
    require_agent_list_state,
    require_force,
    store_from_ctx,
    typer,
    validate_name,
    write_json,
)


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
        event = store.append_event(
            "green agent-list create", "agent-list.created", {"name": name}
        )
        finish(
            "green agent-list create",
            store.root,
            {"agent_list": definition, "event": event},
            artifacts={"agent_list": str(abs_dir / "definition.json")},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green agent-list create", None, exc, opts.human)


@agent_list_app.command("list")
def agent_list_list(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        lists = [
            agent_list_definition(value)
            for value in store.state()["agent_lists"].values()
        ]
        finish(
            "green agent-list list",
            store.root,
            {"agent_lists": lists},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green agent-list list", None, exc, opts.human)


@agent_list_app.command("show")
def agent_list_show(ctx: typer.Context, name: str) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        finish(
            "green agent-list show",
            store.root,
            {
                "agent_list": agent_list_definition(
                    require_agent_list_state(store, name)
                )
            },
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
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
        event = store.append_event(
            "green agent-list clone",
            "agent-list.cloned",
            {"from": from_name, "to": to_name, "agents": source.get("agents", {})},
        )
        rel_dir = Path(".green") / "agents" / to_name
        write_json(
            store.root / rel_dir / "definition.json",
            agent_list_definition(require_agent_list_state(store, to_name)),
        )
        finish(
            "green agent-list clone",
            store.root,
            {
                "event": event,
                "agent_list": agent_list_definition(
                    require_agent_list_state(store, to_name)
                ),
            },
            artifacts={"agent_list": str(store.root / rel_dir / "definition.json")},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green agent-list clone", None, exc, opts.human)


@agent_list_app.command("delete")
def agent_list_delete(
    ctx: typer.Context, name: str, force: bool = typer.Option(False, "--force")
) -> None:
    opts = ctx_opts(ctx)
    try:
        require_force(force, "Deleting an agent list")
        store = store_from_ctx(ctx)
        previous = require_agent_list_state(store, name)
        event = store.append_event(
            "green agent-list delete",
            "agent-list.deleted",
            {"name": name, "previous": previous},
        )
        finish(
            "green agent-list delete",
            store.root,
            {"event": event, "deleted": name},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green agent-list delete", None, exc, opts.human)


@agent_list_app.command("import")
def agent_list_import(
    ctx: typer.Context, name: str, from_json: Path = typer.Option(..., "--from-json")
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        validate_name(name, "agent-list")
        if name in store.state()["agent_lists"]:
            raise AlreadyExists("agent-list", name)
        try:
            raw = json.loads(from_json.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise InvalidInput(
                "AgentList import must be a readable JSON list.",
                {"path": str(from_json), "detail": str(exc)},
            ) from exc
        if not isinstance(raw, list) or any(
            not isinstance(item, dict) or not item.get("persona") for item in raw
        ):
            raise InvalidInput(
                "AgentList import must contain a list of {persona, id?, traits?} objects.",
                {"path": str(from_json)},
            )
        store.append_event(
            "green agent-list import", "agent-list.created", {"name": name}
        )
        seen_personas, seen_ids = set(), set()
        for index, item in enumerate(raw, 1):
            persona = str(item["persona"])
            agent_id = str(item.get("id") or f"r{index:03d}")
            if persona in seen_personas or agent_id in seen_ids:
                raise InvalidInput(
                    "Imported personas and agent ids must be unique.",
                    {"persona": persona, "id": agent_id},
                )
            seen_personas.add(persona)
            seen_ids.add(agent_id)
            traits = dict(item.get("traits") or {})
            traits.pop("persona", None)
            store.append_event(
                "green agent-list import",
                "agent.added",
                {"list": name, "persona": persona, "id": agent_id, "traits": traits},
            )
        definition = agent_list_definition(require_agent_list_state(store, name))
        rel_dir = Path(".green") / "agents" / name
        write_json(store.root / rel_dir / "definition.json", definition)
        finish(
            "green agent-list import",
            store.root,
            {
                "agent_list": definition,
                "n_imported": len(raw),
                "source": str(from_json),
            },
            artifacts={"agent_list": str(store.root / rel_dir / "definition.json")},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green agent-list import", None, exc, opts.human)


@agent_app.command("add")
def agent_add(
    ctx: typer.Context,
    list_name: str,
    persona: str = typer.Option(..., "--persona"),
    traits: list[str] = typer.Option(None, "--trait"),
    agent_id: str | None = typer.Option(
        None, "--id", help="Short respondent id (default: auto r001, r002, …)."
    ),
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
                raise InvalidInput(
                    "Agent traits must be key=value pairs.",
                    {"trait": item},
                    "Use e.g. --trait segment=budget.",
                )
            key, value = item.split("=", 1)
            parsed_traits[key] = value
        parsed_traits.pop("persona", None)
        short_id = agent_id or _next_agent_id(agent_list)
        store.append_event(
            "green agent add",
            "agent.added",
            {
                "list": list_name,
                "persona": persona,
                "id": short_id,
                "traits": parsed_traits,
            },
        )
        updated = agent_list_definition(require_agent_list_state(store, list_name))
        rel_dir = Path(".green") / "agents" / list_name
        write_json(store.root / rel_dir / "definition.json", updated)
        finish(
            "green agent add",
            store.root,
            {"agent_list": updated},
            artifacts={"agent_list": str(store.root / rel_dir / "definition.json")},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green agent add", None, exc, opts.human)


@agent_app.command("add-batch")
def agent_add_batch(
    ctx: typer.Context,
    list_name: str,
    from_json: Path = typer.Option(
        ...,
        "--from-json",
        help="Path to a JSON file containing a list of {persona, traits}.",
    ),
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        agent_list = require_agent_list_state(store, list_name)
        try:
            raw = json.loads(from_json.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise InvalidInput(
                f"File not found: {from_json}", {"path": str(from_json)}
            ) from exc
        except json.JSONDecodeError as exc:
            raise InvalidInput(
                f"File is not valid JSON: {from_json}",
                {"path": str(from_json), "detail": str(exc)},
            ) from exc
        if not isinstance(raw, list):
            raise InvalidInput(
                "Batch file must be a JSON list of agents.",
                {"path": str(from_json)},
                'Each item should be {"persona": "...", "traits": {"key": "value"}}.',
            )
        added = []
        warnings = []
        for index, item in enumerate(raw):
            if not isinstance(item, dict) or "persona" not in item:
                raise InvalidInput(
                    f"Batch entry #{index} is missing 'persona'.",
                    {"index": index, "item": item},
                )
            persona = str(item["persona"])
            traits = dict(item.get("traits") or {})
            traits.pop("persona", None)
            if persona in agent_list["agents"]:
                warnings.append(
                    {
                        "code": "NO_OP",
                        "message": f"Agent already exists: {persona}",
                        "index": index,
                    }
                )
                continue
            short_id = str(item.get("id") or _next_agent_id(agent_list))
            store.append_event(
                "green agent add-batch",
                "agent.added",
                {
                    "list": list_name,
                    "persona": persona,
                    "id": short_id,
                    "traits": traits,
                },
            )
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
def agent_remove(
    ctx: typer.Context, list_name: str, persona: str = typer.Option(..., "--persona")
) -> None:
    opts = ctx_opts(ctx)
    try:
        store = store_from_ctx(ctx)
        agent_list = require_agent_list_state(store, list_name)
        if persona not in agent_list["agents"]:
            raise NotFound("agent", persona)
        previous = agent_list["agents"][persona]
        store.append_event(
            "green agent remove",
            "agent.removed",
            {"list": list_name, "persona": persona, "previous": previous},
        )
        updated = agent_list_definition(require_agent_list_state(store, list_name))
        rel_dir = Path(".green") / "agents" / list_name
        write_json(store.root / rel_dir / "definition.json", updated)
        finish(
            "green agent remove",
            store.root,
            {"agent_list": updated},
            artifacts={"agent_list": str(store.root / rel_dir / "definition.json")},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green agent remove", None, exc, opts.human)
