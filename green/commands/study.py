"""Green study commands."""

from __future__ import annotations

from ..cli_core import (
    AlreadyExists,
    EXAMPLE,
    Path,
    Store,
    ctx_opts,
    fail,
    file_hash,
    finish,
    load_study_spec,
    phase_state,
    study_app,
    typer,
)


@study_app.command("example")
def study_example(ctx: typer.Context) -> None:
    finish(
        "green study example",
        None,
        {"specification": EXAMPLE},
        human=ctx_opts(ctx).human,
    )


@study_app.command("validate")
def study_validate(ctx: typer.Context, file: Path) -> None:
    opts = ctx_opts(ctx)
    try:
        definition = load_study_spec(file)
        finish(
            "green study validate",
            None,
            {"valid": True, "definition": definition},
            human=opts.human,
        )
    except Exception as exc:
        fail("green study validate", None, exc, opts.human)


@study_app.command("import")
def study_import(
    ctx: typer.Context, file: Path, dry_run: bool = typer.Option(False, "--dry-run")
) -> None:
    opts = ctx_opts(ctx)
    try:
        definition = load_study_spec(file)
        store = Store(opts.project_dir or Path.cwd())
        if store.exists():
            raise AlreadyExists("project", str(store.root))
        if dry_run:
            finish(
                "green study import",
                store.root,
                {"dry_run": True, "definition": definition},
                human=opts.human,
            )
            return
        store.init(definition["study_type"], definition["description"])
        event = store.append_event(
            "green study import",
            "study.defined",
            {
                "definition": definition["state"],
                "source_hash": file_hash(file),
                "source": str(file.resolve()),
            },
        )
        finish(
            "green study import",
            store.root,
            {"event": event},
            next_steps=phase_state(store)["recommended_next_steps"],
            human=opts.human,
        )
    except Exception as exc:
        fail("green study import", None, exc, opts.human)
