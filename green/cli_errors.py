"""Structured parser errors, including failures before a command callback."""

from contextvars import ContextVar
import sys

try:
    from typer._click.exceptions import ClickException
except ImportError:  # Typer releases before Click was vendored.
    from click import ClickException
from typer.core import TyperGroup

invocation_argv = ContextVar("green_invocation_argv", default=None)


class JSONGroup(TyperGroup):
    def main(self, args=None, prog_name=None, **kwargs):
        from .output import emit_json, make_payload, should_emit_json

        argv = list(sys.argv[1:] if args is None else args)
        token = invocation_argv.set(argv)
        standalone = kwargs.pop("standalone_mode", True)
        try:
            try:
                result = super().main(
                    args=argv, prog_name=prog_name, standalone_mode=False, **kwargs
                )
            except ClickException as exc:
                if not should_emit_json("--human" in argv):
                    exc.show()
                else:
                    path = (
                        exc.ctx.command_path if getattr(exc, "ctx", None) else "green"
                    )
                    hint = f"Run {path} --help for accepted arguments."
                    if "--min" in argv or "--max" in argv:
                        hint = "Use --range A:B, for example --range 10:50."
                    emit_json(
                        make_payload(
                            path,
                            "error",
                            None,
                            errors=[
                                {
                                    "code": "CLI_USAGE_ERROR",
                                    "message": exc.format_message(),
                                    "context": {"command": path},
                                    "hint": hint,
                                }
                            ],
                        )
                    )
                result = exc.exit_code
            if standalone:
                raise SystemExit(result if isinstance(result, int) else 0)
            return result
        finally:
            invocation_argv.reset(token)
