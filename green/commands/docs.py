"""Green docs commands."""

from __future__ import annotations

from ..cli_core import (
    DOCS,
    METHOD_DEFAULTS,
    NotFound,
    ctx_opts,
    defaults_app,
    docs_app,
    fail,
    finish,
    load_doc,
    search_docs,
    typer,
)


@defaults_app.command("show")
def defaults_show(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    finish(
        "green defaults show",
        None,
        {
            "defaults": {name: item["value"] for name, item in METHOD_DEFAULTS.items()},
            "config": str(opts.config) if opts.config else None,
        },
        human=opts.human,
    )


@defaults_app.command("explain")
def defaults_explain(ctx: typer.Context, name: str) -> None:
    opts = ctx_opts(ctx)
    try:
        if name not in METHOD_DEFAULTS:
            raise NotFound("default", name)
        finish(
            "green defaults explain",
            None,
            {"name": name, **METHOD_DEFAULTS[name]},
            human=opts.human,
        )
    except Exception as exc:
        fail("green defaults explain", None, exc, opts.human)


@docs_app.command("list")
def docs_list(ctx: typer.Context) -> None:
    opts = ctx_opts(ctx)
    finish(
        "green docs list",
        None,
        {
            "topics": [
                {"topic": k, "title": v["title"], "summary": v["summary"]}
                for k, v in DOCS.items()
            ]
        },
        human=opts.human,
    )


@docs_app.command("show")
def docs_show(ctx: typer.Context, topic: str) -> None:
    opts = ctx_opts(ctx)
    try:
        if topic not in DOCS:
            raise NotFound("doc topic", topic)
        finish(
            "green docs show",
            None,
            {"topic": topic, "markdown": load_doc(topic)},
            human=opts.human,
            human_text=load_doc(topic),
        )
    except Exception as exc:
        fail("green docs show", None, exc, opts.human)


@docs_app.command("search")
def docs_search(ctx: typer.Context, query: str) -> None:
    opts = ctx_opts(ctx)
    finish(
        "green docs search",
        None,
        {"query": query, "matches": search_docs(query)},
        human=opts.human,
    )
