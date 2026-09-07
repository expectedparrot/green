"""Green docs commands."""

from __future__ import annotations

from pathlib import Path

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


@docs_app.command("manual")
def docs_manual(
    ctx: typer.Context,
    output_dir: Path = typer.Option(
        ...,
        "--output-dir",
        help="New directory for the manual and isolated teaching study.",
    ),
    pdf: bool = typer.Option(
        False, "--pdf", help="Compile with an installed pdflatex; no shell escape."
    ),
    sources_only: bool = typer.Option(
        False,
        "--sources-only",
        help="Export packaged sources without running the example.",
    ),
    respondents: int = typer.Option(
        120, "--respondents", min=24, help="Number of fictional respondents."
    ),
    with_hb: bool = typer.Option(
        False,
        "--with-hb",
        help="Add full HB, two-class fits, and 200-respondent-bootstrap inference exercises (slower).",
    ),
) -> None:
    """Build the executable robot-housekeeper conjoint manual, entirely offline."""
    opts = ctx_opts(ctx)
    try:
        from ..manual import build_manual

        result = build_manual(
            output_dir,
            pdf=pdf,
            sources_only=sources_only,
            respondents=respondents,
            with_hb=with_hb,
        )
        warnings = [
            {
                "code": "SYNTHETIC_TEACHING_EXAMPLE",
                "message": "All example responses are synthetic; no EP calls or real-demand estimates.",
            }
        ]
        if result["hb_converged"] is False:
            warnings.append(
                {
                    "code": "MCMC_NOT_CONVERGED",
                    "message": "The optional HB run failed convergence checks. Its summaries are provisional and its reports have not been certified.",
                }
            )
        finish(
            "green docs manual",
            None,
            result,
            artifacts={
                key: result[key]
                for key in ("directory", "manifest", "pdf")
                if result[key]
            },
            warnings=warnings,
            human=opts.human,
        )
    except Exception as exc:
        fail("green docs manual", None, exc, opts.human)
